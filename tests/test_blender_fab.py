"""Fab support is offline and optional. No Launcher, account, or Blender required."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from motionforge.blender import fab, fab_native


class FabTests(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1]/"tasks/_cache"
        cache.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.library = self.root/"library"
        self.folder = self.library/"Example"/"fbx"/"mid"
        self.folder.mkdir(parents=True)
        self.enterContext(patch.object(fab,"CACHE",self.root/"index"))
        self.meta = dict(isQuixel=True,listing=dict(title="Sunflower",uid="test"),entitlementUid="private")
        (self.folder/"metadata").write_text(json.dumps(self.meta),encoding="utf-16")
        self.out = self.root/"out"
        self.files = self.folder/"pack_extracted"
        self.files.mkdir()
        for name in ["Test_VarA_LOD0.fbx","Test_VarB_LOD0.fbx","Test_VarB_LOD1.fbx",
                     "Test_2K_BaseColor.jpg","Test_2K_Opacity.jpg","Test_2K_Billboard_BaseColor.jpg"]:
            (self.files/name).write_bytes(b"data")

    def test_find_and_copy(self):
        doc = fab.index(self.library)
        self.assertNotIn("private",json.dumps(doc))
        hit = fab.search(doc,"向日葵",10)["results"][0]
        self.assertEqual(hit["variants"],["A","B"])
        self.assertEqual(hit["lods"],[0,1])
        item = doc["entries"][0]
        with self.assertRaises(ValueError):
            fab.stage(self.library,item,self.out)
        pkg = fab.stage(self.library,item,self.out,"b",1)
        data, files = fab_native.read(pkg["manifest"])
        self.assertEqual(len(files),3)
        self.assertTrue(data["model"]["file"].endswith("VarB_LOD1.fbx"))
        self.assertFalse(any("Billboard" in p for p in files))
        with self.assertRaises(ValueError):
            fab.stage(self.library,item,self.out,"b",1)
        files[data["maps"]["color"]].write_bytes(b"other")
        with self.assertRaises(ValueError):
            fab_native.read(pkg["manifest"])
        self.assertEqual((self.files/"Test_2K_BaseColor.jpg").read_bytes(),b"data")

    def test_gltf_dependencies(self):
        path = self.files/"file.gltf"
        (self.folder/"mesh.bin").write_bytes(b"mesh")
        item = dict(format="gltf", folder="Example/fbx/mid", maps={}, conflicts=[],
                    models=[dict(file="pack_extracted/file.gltf")],key="g",url="",name="g",
                    scanArea=None,id="g",invertedNormal=None)
        for uri in ("../../outside.bin","https://example.org/mesh.bin","../metadata"):
            path.write_text(json.dumps(dict(buffers=[dict(uri=uri)])),encoding="utf-8")
            with self.assertRaises(ValueError):
                fab.stage(self.library,item,self.out)
            self.assertFalse(self.out.exists())
        path.write_text(json.dumps(dict(buffers=[dict(uri="../mesh.bin")])),encoding="utf-8")
        pkg = fab.stage(self.library,item,self.out)
        self.assertEqual(len(fab_native.read(pkg["manifest"])[1]),2)

    def test_conflicts_and_missing(self):
        with self.assertRaises(ValueError):
            fab.library(self.root/"missing")
        (self.files/"Second_BaseColor.jpg").write_bytes(b"x")
        item = fab.index(self.library)["entries"][0]
        with self.assertRaises(ValueError):
            fab.stage(self.library,item,self.out,"A",0)
        (self.folder/"metadata").write_bytes(b"partial")
        self.assertEqual(len(fab.index(self.library)["warnings"]),1)
