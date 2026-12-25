import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi import HTTPException

from motionforge.core import cut_color
from motionforge.studio import lut_library as lib


class LutLibrary(unittest.TestCase):
    def setUp(self):
        cache = lib.PACK.parents[2] / "tasks" / "_cache"
        cache.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        home = patch.object(lib, "HOME", self.root / "shared")
        home.start()
        self.addCleanup(home.stop)

    def test_curated_pack_roundtrip(self):
        self.assertEqual(len(lib.bundled()), 46)
        self.assertEqual(len({i["group"] for i in lib.bundled().values()}), 7)
        for key in lib.bundled():
            path = lib.materialize(self.root, key)["path"]
            table = cut_color.read_cube(*cut_color.cube_path(self.root, path))
            self.assertEqual(table.shape, (33,33,33,3))
            expected = np.rint(table[::2,::2,::2].clip(0,1)*255).astype("uint8").tobytes()
            self.assertEqual(lib.read(key, ".rgb"), expected)

    def test_groups_import_duplicate_and_portability(self):
        lib.new_group(" 城市 ")
        self.assertIn("城市",lib.catalog()["groups"])
        with self.assertRaises(HTTPException):
            lib.new_group("城市")
        with self.assertRaises(HTTPException):
            lib.store("城市","broken.cube",b"LUT_3D_SIZE 2")
        self.assertEqual(lib.catalog()["items"],[])
        body = b"LUT_3D_SIZE 2\n"+b"1 0 0\n"*8
        item = lib.store("城市","暖色.cube",body)
        self.assertTrue(lib.store("城市","other.cube",body)["duplicate"])
        key = item["id"]
        self.assertEqual(lib.read(key,".rgb"),bytes([255,0,0])*17**3)
        for project in ("a","b"):
            root = self.root / project
            path = lib.materialize(root,key)["path"]
            self.assertEqual((root / path).read_bytes(),body)
            self.assertEqual(lib.materialize(root,key)["path"], path)
        with self.assertRaises(HTTPException):
            lib.materialize(self.root,"../library")
