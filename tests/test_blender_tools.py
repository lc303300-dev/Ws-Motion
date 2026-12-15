import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np
from PIL import Image

from motionforge.blender import native, critique


class Helpers(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1]/"tasks/_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_critique(self):
        data = np.zeros((30, 30, 4), np.uint8)
        data[:, :, :3] = 255
        data[1:10, 1:10] = [2, 2, 2, 255]
        path = self.root/"sample.png"
        Image.fromarray(data).save(path)
        a = dict(frame=1, image=path.name, camera={"bounds": [[0,0,-.3], [0,0,1]]})
        b = dict(frame=1, image=path.name, camera={"bounds": [[0,0,.0002], [0,0,1]]})
        critique.evaluate(a, self.root, 0)
        data[1:10, 1:10, :3] = 250
        Image.fromarray(data).save(path)
        critique.evaluate(b, self.root, 0)
        self.assertEqual(critique.changes(a, b), dict(frame=1, appeared=["bright"],
                                                     cleared=["below","dark"], remaining=[]))

    def test_layout(self):
        params = (4.2, 2.1, (1., .5, .4), .01)
        blocks = list(native.masonry(*params))
        self.assertEqual(blocks, list(native.masonry(*params)))
        self.assertGreater(len(set(b[2] for b in blocks)), 5)
        for (x, _, z), (w, _, h), _ in blocks:
            self.assertTrue(0 <= x-w/2 < x+w/2 <= params[0])
            self.assertTrue(0 <= z-h/2 < z+h/2 <= params[1])
        with self.assertRaises(ValueError):
            list(native.masonry(*params[:-1], -.1))

    def test_tiles(self):
        bounds = {i: ((i,0,0),(i+1,1,1)) for i in (0, 5, 10, 20)}
        desired = native.tile_levels(bounds, [(0,0,0),(10,0,0)], [2,8])
        self.assertEqual(desired, {0:0, 5:1, 10:0})
        active = {0:(0,"keep"), 5:(0,"replace"), 20:(0,"old")}
        removed = []
        native.sync_tiles(active, desired, lambda k,l: k, removed.append)
        self.assertEqual(removed, ["replace", "old"])
        self.assertEqual(active, {0:(0,"keep"), 5:(1,5), 10:(0,10)})

    def test_resume(self):
        def render(n, path):
            path.write_bytes(bytes([n]))
        def stop(n, path):
            render(n, path)
            if n == 2:
                raise RuntimeError("cancel")
        def run(callback, revision="1"):
            return native.resume_frames(range(4), self.root, revision, callback, suffix=".bin")
        with self.assertRaises(RuntimeError):
            run(stop)
        self.assertFalse((self.root/"000002.bin").exists())
        self.assertEqual(run(render)["skipped"], [0,1])
        (self.root/"000003.bin").write_bytes(b"bad")
        self.assertEqual(run(render)["rendered"], [3])
        with self.assertRaises(ValueError):
            run(render, "2")
        with self.assertRaises(ValueError):
            native.resume_frames([4], self.root, "1", render, suffix=".bin", validate=lambda p: False)
        self.assertFalse((self.root/"000004.bin").exists())

    @unittest.skipUnless(all(importlib.util.find_spec(m) for m in (
        "pyproj","rasterio","shapely","laspy","lazrs","defusedxml")), "Optional geo and lidar extras")
    def test_point_cloud(self):
        import laspy
        from pyproj import CRS
        from motionforge.blender.rawgeo import prepare
        las = laspy.create(point_format=3, file_version="1.2")
        las.header.add_crs(CRS.from_epsg(3857))
        x, y = np.meshgrid(np.arange(4), np.arange(4))
        las.x = np.tile(x.ravel(), 2)
        las.y = np.tile(y.ravel(), 2)
        las.z = np.repeat([3., 12.], 16)
        labels = np.repeat([2,6], 16)
        labels[5] = 7
        las.classification = labels
        osm = self.root/"test.osm"
        osm.write_text('<osm><node id="1" lat="0" lon="0"/><node id="2" lat="0" lon="0.00003"/>'
                       '<node id="3" lat="0.00003" lon="0.00003"/><node id="4" lat="0.00003" lon="0"/>'
                       '<way id="42"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/>'
                       '<tag k="building" v="yes"/></way></osm>', encoding="utf-8")
        for ext, fill in (("las",0), ("laz",2)):
            points = self.root/("points."+ext)
            las.write(points)
            args = SimpleNamespace(output=self.root/ext, source=osm, points=points, cell=1., fill=fill)
            report = prepare(args)
            self.assertEqual(report["measuredGround"], 15)
            self.assertEqual(report["interpolated"], int(bool(fill)))
            data = json.loads(Path(report["report"]).read_text(encoding="utf-8"))
            self.assertTrue(all(Path(p).is_file() for p in data["sources"]))
            self.assertEqual(data["records"][0]["heightMedian"], 9)
            self.assertEqual(data["records"][0]["status"], "ok" if fill else "partial")
            with self.assertRaises(ValueError):
                prepare(args)
