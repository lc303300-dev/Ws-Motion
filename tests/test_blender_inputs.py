"""Numerical fixtures only. No .blend creation or rendering."""
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from motionforge.blender import passes
from motionforge.export import dlss5


class Inputs(unittest.TestCase):
    def setUp(self):
        parent = Path(__file__).resolve().parents[1]/"tasks/_cache"
        parent.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_depth_motion_wire(self):
        z = np.array([[1, 2, 10, np.inf, 0]], np.float32)
        x, y = np.ones_like(z)*3, np.ones_like(z)*-7
        depth, motion = passes.convert(z, x, y, near=1, far=10, projection="PERSP", reset=False)
        np.testing.assert_allclose(depth, [[1, 4/9, 0, 0, 0]])
        np.testing.assert_array_equal(motion[0, 2], [3, 7])
        rgba = np.full((1, 5, 4), 99, dtype=np.uint8)
        rgba[0, 0, 3] = 0
        pipe = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(bytes(20)), kill=lambda: None)
        frames = dlss5.Frames(pipe, io.BytesIO(), 5, 1, passes=True)
        out = np.frombuffer(frames.apply_passes(rgba, depth, motion), dtype=np.uint8).reshape(rgba.shape)
        self.assertEqual(pipe.stdin.getvalue(), rgba.tobytes()+depth.tobytes()+motion.tobytes())
        np.testing.assert_array_equal(out[..., 3], rgba[..., 3])
        np.testing.assert_array_equal(out[0, 0], rgba[0, 0])
        depth, motion = passes.convert(z, x, y, near=1, far=10, projection="ORTHO", reset=True)
        np.testing.assert_allclose(depth, [[1, 8/9, 0, 0, 0]])
        self.assertFalse(motion.any())
        with self.assertRaises(ValueError):
            passes.convert(z, x*np.nan, y, near=1, far=10, projection="PERSP", reset=False)

    def test_sequence_validation(self):
        self.assertEqual(passes.shots([4, 5, 6, 7], [6]), [range(4, 6), range(6, 8)])
        with self.assertRaises(ValueError):
            passes.shots([3, 5], [])
        with self.assertRaises(ValueError):
            passes.shots([5, 6], [7])
        for name in ("A01.png", "B1.png"):
            (self.root/name).touch()
        with self.assertRaises(ValueError):
            passes.indexed(self.root, ".png")

    def test_optional_modules_absent(self):
        from motionforge.blender.geo import analyze
        with patch.dict(sys.modules, {"OpenEXR": None, "rasterio": None, "pyproj": None, "shapely": None}):
            with self.assertRaisesRegex(ValueError, "geo"):
                analyze(None)
            with self.assertRaisesRegex(ValueError, "OpenEXR"):
                passes.read_planes(None, None, None)
            self.assertFalse(dlss5.settings(128, 128, enabled=False)["dlss5"])

    def data(self):
        import OpenEXR
        rng = np.random.default_rng(158)
        signal = rng.integers(0, 256, (128, 128, 4), dtype=np.uint8)
        dy, dx = np.mgrid[:128, :128].astype(np.float32)
        for i in range(4):
            arrays = {"ViewLayer.Depth.Z": 1+dx+i, "ViewLayer.Vector.X": dx*.05,
                      "ViewLayer.Vector.Y": dy*.02, "ViewLayer.Vector.Z": dy, "ViewLayer.Vector.W": dx}
            OpenEXR.File({}, arrays).write(str(self.root/f"test{i}.exr"))
            Image.fromarray(np.roll(signal, i, axis=1)).save(self.root/f"test{i}.png")
        return SimpleNamespace(color=self.root, exr=self.root, layer="ViewLayer", cuts=[2],
                               projection="PERSP", near=.1, far=200, output=None)

    @unittest.skipUnless(importlib.util.find_spec("OpenEXR"), "Optional passes extra")
    def test_exr_cpu_preflight(self):
        args = self.data()
        with patch.object(dlss5, "_runtime", side_effect=AssertionError("unexpected GPU lookup")):
            report = passes.process(args)
            self.assertEqual(report["shotStarts"], [0, 2])
            self.assertEqual(report["framesWithMotion"], 2)
            self.assertEqual(report["framesWithDepth"], 4)
            args.layer = "Missing"
            with self.assertRaisesRegex(ValueError, "Depth.Z"):
                passes.process(args)
            args.layer = "ViewLayer"
            args.far = .5
            with self.assertRaisesRegex(ValueError, "有效深度"):
                passes.process(args)
            (self.root/"test3.exr").unlink()
            with self.assertRaisesRegex(ValueError, "帧号不一致"):
                passes.process(args)

    @unittest.skipUnless(os.getenv("WSMOTION_TEST_PASSES") == "1", "Opt-in legacy GPU test")
    def test_existing_rgb_gpu(self):
        plan = dict(width=128, height=128, frames=2, **dlss5.settings(128, 128, True, strict=True))
        rng = np.random.default_rng(19)
        with dlss5.session(plan) as worker:
            for _ in range(2):
                rgb = rng.bytes(128 * 128 * 3)
                out = worker.apply(rgb, channels=3)
                self.assertEqual(len(out), len(rgb))
                self.assertNotEqual(out, rgb)

    @unittest.skipUnless(os.getenv("WSMOTION_TEST_PASSES") == "1", "Opt-in D3D12 numerical test")
    def test_gpu(self):
        args = self.data()
        args.output = self.root/"out"
        report = passes.process(args)
        self.assertEqual(report["frames"], 4)
        for i in range(4):
            name = f"test{i}.png"
            with Image.open(self.root/name) as a, Image.open(args.output/name) as b:
                expected, actual = np.asarray(a), np.asarray(b)
            np.testing.assert_array_equal(expected[..., 3], actual[..., 3])
            self.assertTrue(np.any(expected != actual))
        with self.assertRaises(ValueError):
            passes.process(args)

    @unittest.skipUnless(all(importlib.util.find_spec(m) for m in ("rasterio","pyproj","shapely")), "Optional geo extra")
    def test_metric_sampling(self):
        import rasterio
        from pyproj import Transformer
        from motionforge.blender.geo import analyze
        terrain = np.arange(16, dtype=np.float32).reshape(4, 4)
        paths = [self.root/"dtm.tif", self.root/"dsm.tif"]
        for path, array in zip(paths, [terrain, terrain+7]):
            with rasterio.open(path, "w", driver="GTiff", width=4, height=4, count=1,
                               transform=rasterio.transform.from_origin(0, 4, 1, 1),
                               crs="EPSG:3857", dtype="float32") as geo:
                geo.write(array, 1)
        inv = Transformer.from_crs(3857, 4326, always_xy=True)
        features = []
        for offset in (0, 2, 8):
            coords = [inv.transform(x+offset, y) for x, y in [(.1,.1), (3.9,.1), (3.9,3.9), (.1,3.9), (.1,.1)]]
            features.append(dict(type="Feature", geometry=dict(type="Polygon", coordinates=[coords])))
        source, output = self.root/"input.geojson", self.root/"report.json"
        source.write_text(json.dumps(dict(type="FeatureCollection", features=features)), encoding="utf-8")
        args = SimpleNamespace(source=source, output=output, dtm=paths[0], dsm=paths[1])
        analyze(args)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertFalse(report["verticalDatumVerified"])
        rows = report["records"]
        self.assertEqual([r["status"] for r in rows], ["ok","partial","no_data"])
        self.assertEqual(rows[0]["heightP95"], 7)
        self.assertAlmostEqual(rows[0]["slopeDegrees"], np.degrees(np.arctan(np.sqrt(17))))
        self.assertEqual(rows[1]["coverage"], .5)
        args.output = self.root/"another.json"
        args.dsm = args.dtm
        with self.assertRaisesRegex(ValueError, "同一文件"):
            analyze(args)
        args.dsm = paths[1]
        with rasterio.open(paths[1], "r+") as doc:
            doc.transform = rasterio.transform.from_origin(1, 4, 1, 1)
        with self.assertRaisesRegex(ValueError, "配准"):
            analyze(args)
        self.assertFalse(args.output.exists())
