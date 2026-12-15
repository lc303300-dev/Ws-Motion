"""Offline review invariants plus an opt-in real Blender test."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import av
import numpy as np
from PIL import Image

from motionforge.__main__ import parser
from motionforge.blender import bridge
from motionforge.blender.motion import diagnose, margins, proxy, transition
from motionforge.blender.review import analyze, compare, coverage

ROOT = Path(__file__).resolve().parents[1]


class ReviewTests(unittest.TestCase):
    def setUp(self):
        cache = ROOT/"tasks/_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.job = Path(tmp.name)
        self.cli = parser()

    def analyze(self, action, *args):
        return analyze(self.cli.parse_args(["blender", action, "--work", str(self.job), *args]))

    def test_alpha_measurements(self):
        path = self.job/"a.png"
        image = Image.new("RGBA", (100, 100))
        image.save(path)
        self.assertEqual(coverage(path), {"empty": True})
        image.paste("red", (0, 12, 91, 80))
        image.save(path)
        self.assertEqual(coverage(path), {"touchesEdge": True, "marginsLTRB": [0, .12, .09, .2]})
        image.paste("blue", (0, 0, 100, 100))
        image.save(path)
        self.assertTrue(coverage(path)["noClearBackground"])

    def test_compare_matches_view_and_frame(self):
        report = self.job/"review.json"
        record = dict(frame=12, view="front", image="old.png")
        report.write_text(json.dumps({"samples": [record]}), encoding="utf-8")
        for name, color in [("old", "red"), ("new", "blue")]:
            Image.new("RGB", (32, 32), color).save(self.job/(name+".png"))
        with self.assertRaises(ValueError):
            compare([{**record, "view": "top"}], self.job, report)
        result = compare([{**record, "image": "new.png"}], self.job, report)
        with Image.open(result["comparison"]) as ab:
            self.assertEqual(ab.getpixel((200, 100)), (255, 0, 0))
            self.assertEqual(ab.getpixel((600, 100)), (0, 0, 255))

    def test_motion_without_executable(self):
        path = self.job/"flash.mov"
        with av.open(str(path), "w") as media:
            stream = media.add_stream("png", rate=12)
            stream.width, stream.height, stream.pix_fmt = 64, 48, "rgb24"
            for level in [10, 10, 10, 255, 10, 10, 10, 180, 180, 180]:
                frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), level, np.uint8), format="rgb24")
                media.mux(stream.encode(frame))
            media.mux(stream.encode())
        with patch.object(bridge, "executable", side_effect=AssertionError("unexpected lookup")):
            results = self.analyze("motion", str(path), "--cuts", "7", "--loop")
        self.assertTrue(Path(results["sheet"]).is_file())
        data = json.loads(Path(results["report"]).read_text(encoding="utf-8"))
        self.assertEqual(len(data["transitions"]), 10)
        self.assertEqual(data["sheetFrames"], list(range(10)))
        found = [(f["kind"], f["frame"]) for f in data["findings"]]
        self.assertIn(("flash", 3), found)
        self.assertIn(("hold", 0), found)
        self.assertIn(("loopJump", 0), found)
        self.assertNotIn(("jump", 7), found)
        with self.assertRaises(ValueError):
            self.analyze("motion", str(path), "--cuts", "10")

    def test_transparency_and_optical_flow(self):
        a = np.zeros((96, 128, 4), np.uint8)
        b = a.copy()
        b[..., :3] = 255
        self.assertTrue(np.array_equal(*[proxy(av.VideoFrame.from_ndarray(x, format="rgba")) for x in (a, b)]))
        self.assertIsNone(margins(av.VideoFrame.from_ndarray(a, format="rgba")))
        b[5:80, 10:120, 3] = 255
        self.assertEqual(margins(av.VideoFrame.from_ndarray(b, format="rgba")), [10, 5, 8, 16])
        texture = np.random.default_rng(4).integers(0, 255, size=(96, 128, 3), dtype=np.uint8)
        other = np.roll(texture, 3, axis=1)
        forward = transition(texture, other)
        self.assertAlmostEqual(forward["drift"][0], 300/128, delta=.2)
        rows = [{"from": 0, "to": 1, **forward}, {"from": 1, "to": 2, **transition(other, texture)}]
        self.assertIn("reversal", [f["kind"] for f in diagnose(rows, set(), False)])

    def test_reject_bad_inputs_before_launch(self):
        scene = self.job/"a.blend"
        scene.touch()
        with patch("motionforge.blender.review.launch", side_effect=AssertionError("unexpected launch")):
            with self.assertRaises(ValueError):
                self.analyze("review", str(scene), "--size", "0")
            with self.assertRaises(ValueError):
                self.analyze("review", str(scene), "--frames", *map(str, range(49)))

    @unittest.skipUnless(os.environ.get("WSMOTION_TEST_BLEND"), "Set WSMOTION_TEST_BLEND to the helix probe")
    def test_real_blender(self):
        source = Path(os.environ["WSMOTION_TEST_BLEND"]).resolve()
        before = bridge.digest(source)
        api = self.analyze("api", "Camera.lens", "ShaderNodeBsdfPrincipled", "bpy.ops.render.render", "UnknownRNA")
        self.assertIn("inputs", api["api"]["ShaderNodeBsdfPrincipled"])
        self.assertIn("error", api["api"]["UnknownRNA"])
        self.assertIn("animation", api["api"]["bpy.ops.render.render"]["parameters"])
        info = self.analyze("inspect", str(source))
        self.assertEqual(info["frames"], [1, 8])
        self.assertEqual(info["instanceCount"], 128)
        args = [str(source), "--frames", "1", "4", "8", "--size", "240", "--subject", "Helix"]
        first = self.analyze("review", *args, "--views", "front", "side", "top", "iso")
        self.assertFalse(first["emptyFrames"] or first["edgeFrames"] or first["subjectCenterOutside"])
        result = self.analyze("review", *args, "--previous", first["report"])
        self.assertEqual(result["matched"], 3)
        self.assertGreater(result["minMargin"], 0)
        self.assertEqual(bridge.digest(source), before)
