"""Numerical verification. No Blender scenes or renders."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from motionforge.blender import landmarks, performance, reference, optics, workflow
from motionforge.__main__ import parser


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1]/"tasks/_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = self.root/"plan.json"
        self.steps = [dict(id=k, script=k+".py",output=k+".bin") for k in ("a","b")]
        for step in self.steps:
            (self.root/step["script"]).write_text("# test", encoding="utf-8")
        self.args = parser().parse_args(["blender","workflow",str(self.plan),"--work",str(self.root/"runs")])
        self.calls = []

    def save(self):
        self.plan.write_text(json.dumps(dict(revision="v1",steps=self.steps)), encoding="utf-8")

    def fake(self,root,native,expected,*,timeout):
        data = json.loads(native[-1])
        self.calls.append(data["output"])
        folder = root/str(len(self.calls))
        folder.mkdir()
        (folder/data["output"]).write_bytes(b"test")
        return dict(log=str(folder/"blender.log"))

    def test_resume(self):
        self.save()
        with patch.object(workflow.bridge,"launch",self.fake):
            first = workflow.execute(self.args)
            self.assertEqual(workflow.execute(self.args)["reused"], ["a","b"])
            Path(first["artifacts"]["b"]).write_bytes(b"broken")
            self.assertEqual(workflow.execute(self.args)["reused"], ["a"])
            (self.root/"a.py").write_text("# change",encoding="utf-8")
            self.assertFalse(workflow.execute(self.args)["reused"])
            self.args.status = True
            self.assertEqual(workflow.execute(self.args)["status"], "done")
            self.assertEqual(self.calls,["a.bin","b.bin","b.bin","a.bin","b.bin"])

    def test_gate(self):
        self.steps[0].update(output="test.blend",review=dict(frames=[1]))
        self.save()
        with patch.object(workflow.bridge,"launch",self.fake), patch("motionforge.blender.review.analyze",
                return_value=dict(report="review.json",checks=[dict(issue="empty")])):
            with self.assertRaisesRegex(ValueError,"empty"):
                workflow.execute(self.args)
        self.assertEqual(self.calls,["test.blend"])
        self.args.status = True
        state = workflow.execute(self.args)
        self.assertEqual(state["status"],"stopped")
        self.assertEqual(state["steps"]["a"]["report"],"review.json")

    def test_variant_reuses_original_only_after_content_check(self):
        def run(light):
            self.steps[0]["params"] = {"light": light}
            self.save()
            return workflow.execute(self.args)

        with patch.object(workflow.bridge, "launch", self.fake):
            first = run("day")
            second = run("night")
            again = run("day")
            self.assertEqual(again["reused"], ["a", "b"])
            self.assertEqual(again["artifacts"], first["artifacts"])
            self.assertEqual(len(self.calls), 4)
            Path(second["artifacts"]["b"]).write_bytes(b"changed")
            self.assertEqual(run("night")["reused"], ["a"])
            self.assertEqual(len(self.calls), 5)

    def test_retry(self):
        self.steps[0]["retries"] = 1
        self.save()
        with patch.object(workflow.bridge,"launch",side_effect=RuntimeError("stop")) as launch:
            with self.assertRaisesRegex(RuntimeError,"stop"):
                workflow.execute(self.args)
            self.assertEqual(launch.call_count,2)
        self.steps[0]["output"] = "../outside"
        self.save()
        with self.assertRaises(ValueError):
            workflow.execute(self.args)

    def test_camera(self):
        world = np.random.default_rng(8).uniform(-2,2,(20,3))
        image = world[:,:2]*900/(world[:,2:]+10)+[640,360]
        image[3] += 80
        data = dict(size=[1280,720],world=world.tolist(),pixels=image.tolist(), focalPx=900,
                    measure=[[640,360],[820,360]],plane=[0,0,1,0])
        fit = reference.solve(data)
        self.assertEqual(fit["excluded"],[3])
        self.assertLess(fit["rmsPx"],1e-4)
        np.testing.assert_allclose(np.array(fit["matrixWorld"])[:3,3], [0,0,-10],atol=1e-5)
        self.assertAlmostEqual(fit["segments"][0],2,places=5)
        data["plane"] = [1,0,0,1]
        with self.assertRaises(ValueError):
            reference.solve(data)
        data["world"] = [[i,0,0] for i in range(20)]
        with self.assertRaises(ValueError):
            reference.solve(data)
        self.assertEqual(optics.exposure_offset(.09),1)

    def test_tracking(self):
        gray = np.random.default_rng(91).integers(0,256,(200,200),dtype=np.uint8)
        xy, valid = landmarks.follow(gray,np.roll(gray,3,axis=0),[[80,80],[100,90]])
        self.assertTrue(valid.all())
        np.testing.assert_allclose(xy,[[80,83],[100,93]],atol=.1)
        zero = np.zeros_like(gray)
        self.assertFalse(landmarks.follow(zero,zero,[[80,80]])[1].any())
        dirs = performance.directions({"a":[2,3],"b":[2,6]}, {"arm":("a","b")})
        self.assertEqual(dirs["arm"],(0,0,-1))
        with self.assertRaises(ValueError):
            performance.directions({"a":[2,3]}, {"arm":("a","a")})

    def test_triangulation(self):
        controls = np.random.default_rng(82).uniform(-2,2,(12,3))
        targets = np.array([[.1,.8,1.4],[1.2,-1.,.4]])
        views = []
        for offset in (-2,2):
            def pixel(p):
                return ((p[:,:2]-[offset,0])*900/(p[:,2:]+10)+[640,360]).tolist()
            views.append(dict(world=controls.tolist(),pixels=pixel(controls),size=[1280,720],
                              focalPx=900,landmarks=pixel(targets)))
        np.testing.assert_allclose(reference.triangulate(views)["measured"],targets,atol=1e-5)
        with self.assertRaisesRegex(ValueError,"基线"):
            reference.triangulate([views[0],views[0]])
        views[1]["landmarks"][1][1] += 80
        with self.assertRaisesRegex(ValueError,"交会"):
            reference.triangulate(views)

    def test_crowd(self):
        start = [(0,0),(2,0),(0,4)]
        paths = list(performance.walk(start,[(2,0),(0,0),(2,4)],dt=1,speed=4,radius=.25,steps=2))
        self.assertEqual(paths[0]["stopped"],[0,1])
        self.assertEqual(paths[1]["positions"],[(0,0),(2,0),(2,4)])
        self.assertEqual(performance.wind(1,1,0,wavelength=2,speed=2),
                         performance.wind(3,1,1,wavelength=2,speed=2))

    @unittest.skipUnless(os.environ.get("WSMOTION_TEST_JOBS"), "Opt-in background Blender script")
    def test_native(self):
        for step in self.steps:
            (self.root/step["script"]).write_text(
                'import json, os, sys\nfrom pathlib import Path\n'
                'p = json.loads(sys.argv[sys.argv.index("--")+1])\n'
                'out = Path(os.environ["MOTIONFORGE_RUN"])/p["output"]\n'
                'out.write_bytes(bytes([len(p["artifacts"])]))\n',encoding="utf-8")
        self.save()
        first = workflow.execute(self.args)
        self.assertEqual(Path(first["artifacts"]["b"]).read_bytes(), bytes([1]))
        self.assertEqual(workflow.execute(self.args)["reused"], ["a","b"])
