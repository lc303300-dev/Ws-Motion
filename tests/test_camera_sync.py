"""Snapshot integrity checks independent of an installed AE."""
import tempfile
import unittest
from pathlib import Path

from py_aep import parse

from motionforge.ae.direct import export_direct
from motionforge.core.camera_sync import Capture, Header, publish
from motionforge.schema.project import Project
from tests.test_export_perf import _write_mp4


class CameraSnapshotTests(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1]/"tasks/_cache"
        cache.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(folder.cleanup)
        self.movie = Path(folder.name)/"plate.mov"
        self.movie.write_bytes(b"original")
        self.plan = dict(width=100,height=50,fps=24)
        self.header = Header(version=1,frame=0,data=dict(
            matrixWorld=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,5,1],
            projectionMatrix=[1,0,0,0,0,2,0,0,0,0,-1.1,-1,0,0,-.2,0],
            points=[dict(id="origin",world=[0,0,0],screen=[50,25],visible=True)]))

    def test_binding(self):
        path = publish(self.movie,self.plan,[self.header])
        def read():
            return Capture.load(path,self.movie,100,50,24,1)
        self.assertEqual(read().samples,[self.header])
        original = path.read_bytes()
        path.write_bytes(original+b" ")
        with self.assertRaises(ValueError):
            read()
        path.write_bytes(original)
        self.movie.write_bytes(b"replacement")
        with self.assertRaises(ValueError):
            read()

    def test_frame_identity(self):
        with self.assertRaises(ValueError):
            publish(self.movie,self.plan,[self.header,self.header])
        other = self.header.model_copy(deep=True)
        other.frame = 1
        other.data.points[0].id = "different"
        with self.assertRaises(ValueError):
            publish(self.movie,self.plan,[self.header,other])

    def test_unsupported_projection(self):
        for field,index,value in (("projectionMatrix",8,.1),("matrixWorld",0,-1),("matrixWorld",0,2)):
            sample = self.header.model_copy(deep=True)
            getattr(sample.data,field)[index] = value
            with self.assertRaises(ValueError):
                publish(self.movie,self.plan,[sample])

    def test_direct_overlapping_shots(self):
        movie = self.movie.with_suffix(".mp4")
        _write_mp4(movie,100,50)
        samples = []
        for i in range(4):
            sample = self.header.model_copy(deep=True)
            sample.frame = i
            sample.data.matrixWorld[12] = i/10
            sample.data.points[0].world[0] = i/10
            samples.append(sample)
        path = publish(movie,{**self.plan,"fps":10},samples)
        size = dict(width=100,height=50)
        plate = dict(type="video",assetId="plate",fit="stretch")
        project = Project.model_validate(dict(
            schemaVersion="1.0",meta=dict(designCanvas=size,renderCanvas=size,duration=.4,fps=10),
            assets={"plate":dict(type="video",src=movie.name,cameraSync=path.name,duration=.4,fps=10)},
            compositions={"main":dict(**size,duration=.4,layers=[
                dict(plate,id="first"),dict(plate,id="second",playbackRate=-1)])}))
        result = export_direct(project,movie.parent,progress=lambda *_:None)
        self.assertFalse(result["bakedLayers"])
        self.assertEqual(result["media"],1)
        file = Path(result["aep"])
        self.assertEqual((file.parent/"assets"/path.name).read_bytes(),path.read_bytes())
        comps = parse(file).project.compositions
        shots = [c for c in comps if c.camera_layers]
        self.assertEqual(len(shots),2)
        for shot in shots:
            node, camera, plate_layer = shot.layers
            self.assertFalse(plate_layer.is_3d)
            self.assertTrue(node.is_3d and node.null_layer)
            self.assertEqual(node.transform.position.keyframes[-1].value,[80,25,0])
            self.assertEqual(camera.transform.position.keyframes[-1].value,[80,25,-500])
            self.assertEqual(camera.transform.property("ADBE Anchor Point").keyframes[-1].value,[80,25,-400])
            zoom = camera.property("ADBE Camera Options Group").property("ADBE Camera Zoom")
            self.assertEqual(zoom.keyframes[-1].value,50)
        reverse = next(l for c in comps for l in c.layers if l.name=="second")
        remap = reverse.property("ADBE Time Remapping")
        self.assertEqual([k.value for k in remap.keyframes],[.3,.2,.1,0])
