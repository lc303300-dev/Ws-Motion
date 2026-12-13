"""Server invariants for isolated Three.js scene bakes."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi import WebSocketDisconnect
from pydantic import ValidationError

from motionforge.schema.project import Project
from motionforge.studio.state import Conflict, ProjectStore
from motionforge.studio.three import Bake, attach, encode, recipe, valid_movie


def sample():
    size = {"width":128, "height":72}
    scene = dict(name="Spin", start=0, duration=1,
                 camera=dict(yaw=0,pitch=0,fov=40,orbit=0,distance=5,target=[0,0,0]),
                 lighting=dict(direction=25,strength=2,environment=1,color="#ffffff",exposure=1),
                 objects=[dict(kind="sphere", name="test", color="#00dddd", metalness=.1, roughness=.2,
                               position=[0,0,0],rotation=[0,0,0],scale=1,spin=[0,5,0])])
    return dict(schemaVersion="1.0", meta=dict(designCanvas=size,renderCanvas=size,duration=3,fps=4),
                compositions={"main":dict(**size,duration=3,layers=[])}, scenes3d={"a":scene})


class ThreeServerTests(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1]/"tasks/_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        source = self.root/"spec.json"
        source.write_text(json.dumps(sample()),encoding="utf-8")
        self.item = SimpleNamespace(root=self.root,store=ProjectStore(source))
        self.project, _ = self.item.store.snapshot()
        self.scene = self.project.scenes3d["a"]
        self.plan = recipe(self.project,self.scene)

    def test_dependency_hash(self):
        self.scene.name="Changed"
        self.scene.start=1
        self.project.meta.title="2D"
        self.assertEqual(self.plan,recipe(self.project,self.scene))
        self.scene.camera.fov=41
        self.assertNotEqual(self.plan["key"],recipe(self.project,self.scene)["key"])
        self.scene.camera.fov=40
        self.project.meta.fps=24
        self.assertNotEqual(self.plan["key"],recipe(self.project,self.scene)["key"])

    def test_bad_models_and_track_bounds(self):
        doc = sample()
        obj = doc["scenes3d"]["a"]["objects"][0]
        obj.update(kind="glb",model="../model.glb")
        with self.assertRaises(ValidationError):
            Project.model_validate(doc)
        self.scene.start=2.1
        with self.assertRaises(ValueError):
            recipe(self.project,self.scene)

    def test_undo_and_revision_conflict(self):
        path = self.root/"assets/three/renders/first.mov"
        path.parent.mkdir(parents=True)
        path.touch()
        store = self.item.store
        request = Bake(scene="a",revision=0)
        attach(self.item,request,self.scene,self.plan,path)
        self.assertEqual(len(store.project.compositions["main"].layers),1)
        with self.assertRaises(Conflict):
            attach(self.item,request,self.scene,self.plan,path)
        store.restore(backwards=True,revision=1)
        self.assertFalse(store.project.assets)
        self.assertFalse(store.project.compositions["main"].layers)

    def test_disconnect_and_invalid_frame_keep_old_movie(self):
        class Connection:
            async def send_json(self,payload):
                pass

            async def receive_bytes(self):
                if self.abort:
                    raise WebSocketDisconnect()
                return b"bad"

        path = self.root/"previous.mov"
        path.write_bytes(b"old")
        self.assertFalse(valid_movie(path,self.plan))
        ws = Connection()
        for ws.abort, expected in [(False,ValueError),(True,WebSocketDisconnect)]:
            with self.assertRaises(expected):
                asyncio.run(encode(ws,self.plan,path))
            self.assertEqual(path.read_bytes(),b"old")
            self.assertFalse(list(self.root.glob("*.tmp.mov")))
