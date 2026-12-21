import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from motionforge.grading import lighting, match, scenes, workflow
from motionforge.io import atomic_json
from motionforge.schema import Project, read_spec

TASKS = Path(__file__).resolve().parents[1] / "tasks"


class SceneTests(unittest.TestCase):
    @staticmethod
    def portrait(background, face):
        rgb = np.full((64, 96, 3), background / 255, np.float32)
        rgb[12:32, 32:56] = face / 255
        return match.Sample(0, rgb, [[32, 12, 56, 32]])

    def test_darker_room_and_brighter_face_are_rejected(self):
        src = self.portrait(35, 145)
        ref = self.portrait(80, 135)
        wrong = self.portrait(29, 151)
        self.assertTrue(match.safe(match.drift(src, wrong.rgb)))
        report = lighting.review(
            [lighting.profile([src])], [lighting.profile([wrong])], lighting.profile([ref])
        )
        self.assertIn("excessSeparation", report["violations"])
        self.assertIn("darkFraction", report["violations"])
        self.assertNotIn("faceP50", lighting.measure(src.rgb, []))
        self.assertNotIn("faceP90", lighting.measure(src.rgb, []))

    def test_scene_fit_uses_one_response_and_requires_validation_faces(self):
        ref = [self.portrait(80, 135)]
        inputs = {
            "a": [self.portrait(35, 155) for _ in range(4)],
            "b": [self.portrait(36, 152) for _ in range(3)],
        }
        args = (inputs, match.signature(ref), lighting.profile(ref), True)
        trial = scenes.joint_fit(*args)
        self.assertGreater(trial["strength"], 0)
        self.assertGreater(trial["params"]["shadowLift"], 0)
        self.assertLess(trial["params"]["highlightTrim"], 0)
        self.assertEqual(set(trial["validation"]["members"]), {"a", "b"})
        inputs["b"][1].boxes = []
        self.assertEqual(scenes.joint_fit(*args)["strength"], 0)

    def test_bad_scene_routes(self):
        route = scenes.Routing(
            version=1, scenes=[scenes.Scene(id="cam", assets=["a"], times=[1.0], requireFaces=True)]
        )
        with self.assertRaisesRegex(ValueError, "face-model"):
            route.check(["a"], None)
        with self.assertRaisesRegex(ValueError, "unknown"):
            route.check(["b"], "model")
        route.scenes[0].assets.append("a")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            route.check(["a"], "model")


class Matching(unittest.TestCase):
    def test_yellow_key_preserves_gray_blue_and_brightness(self):
        colors = np.float32([[[0.4, 0.4, 0.4], [0.2, 0.4, 0.75], [0.7, 0.68, 0.36]]])
        corrected = match.balance_yellows(colors, 0.8)
        np.testing.assert_allclose(corrected[:, :2], colors[:, :2])
        np.testing.assert_allclose(corrected @ match.LUMA_W, colors @ match.LUMA_W, atol=1e-6)
        self.assertGreater(corrected[0, 2, 2], colors[0, 2, 2])

    def test_red_wrap_and_protection(self):
        def solid(rgb):
            return match.Sample(0, np.tile(np.float32(rgb), (12, 12, 1)), [])

        red = match.signature([solid([1, 0.1, 0]), solid([1, 0, 0.1])])
        hue = red["hue_mid"]
        self.assertLess(min(hue, 1 - hue), 0.01)
        frame = solid([0.4, 0.3, 0.2])
        frame.boxes = [[0, 0, 3, 3]]
        result = frame.rgb.copy()
        result[:3, :3, 0] += 0.06
        self.assertFalse(match.safe(match.drift(frame, result)))
        result[6:] = 1
        self.assertFalse(match.safe(match.drift(frame, result)))

    def test_held_out_face_vetoes_good_training_fit(self):
        x = np.full((12, 12, 3), 0.3, np.float32)
        y = x.copy()
        y[..., 0] += 0.08
        train = match.Sample(0, x, [])
        check = match.Sample(1, x, [[0, 0, 12, 12]])
        ref = match.signature([match.Sample(2, y, [])])
        with (
            patch.object(match, "fit", return_value={}),
            patch.object(match, "transform", side_effect=lambda rgb, p, k: x + k * (y - x)),
        ):
            choice = match.propose([train, check], ref)
        self.assertEqual(choice["reason"], "validation veto")
        self.assertEqual(choice["strength"], 0)


@unittest.skipUnless(shutil.which("ffmpeg"), "needs FFmpeg")
class GradeWorkflow(unittest.TestCase):
    def setUp(self):
        cache = TASKS / "_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.spec = Path(tmp.name).resolve() / "project/spec.v-测试.json"
        self.source = self.spec.parent / "assets/source.mp4"
        self.source.parent.mkdir(parents=True)
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=0x605040:s=128x72:r=25:d=2",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=d=2",
                "-c:a",
                "aac",
                "-c:v",
                "libx264",
                "-colorspace",
                "bt709",
                str(self.source),
            ],
            check=True,
            encoding="utf-8",
        )
        doc = read_spec(TASKS / "_template/project/spec.json")
        doc["assets"] = {"clip": {"type": "video", "src": "assets/source.mp4"}}
        doc["compositions"]["main"]["layers"] = [
            {
                "id": "one",
                "type": "video",
                "assetId": "clip",
                "start": 1,
                "out": 2,
                "mediaStart": 0.8,
            }
        ]
        atomic_json(self.spec, doc)
        self.original = self.spec.read_bytes()
        self.plan = Path(workflow.plan(self.spec, self.source, [0.2])["plan"])
        self.assertEqual(self.spec.read_bytes(), self.original)
        data = read_spec(self.plan)
        item = data["assets"]["clip"]
        self.assertEqual(item["strength"], 0)
        self.assertEqual(item["times"], [1.0, 1.28, 1.56])
        item["strength"] = 1
        item["params"].update(c2=0.37)
        atomic_json(self.plan, data)

    def test_apply_once_preserves_layout(self):
        result = workflow.apply(self.spec, self.plan)
        self.assertEqual(result["applied"], 1)
        doc = read_spec(self.spec)
        Project.model_validate(doc)
        path = self.spec.parent / doc["assets"]["clip"]["src"]
        self.assertNotEqual(path, self.source)
        workflow.check_streams(self.source, path)
        self.assertGreater(
            read_spec(Path(result["report"]))["assets"]["clip"]["checks"][0]["lumaChange"], 1
        )
        with self.assertRaisesRegex(ValueError, "Stale"):
            workflow.apply(self.spec, self.plan)

    def test_audit_supports_camera_plan(self):
        doc = read_spec(self.plan)
        doc["schema"] = "sony-finish-v1"
        doc["config"] = {"assets": {"clip": {"look": "interview"}}}
        item = doc["assets"]["clip"]
        item["hash"] = item.pop("sourceHash")
        item["target"] = doc.pop("scenes")["clip"]["light"]
        atomic_json(self.plan, doc)
        result = workflow.audit(self.spec, self.plan)
        self.assertFalse(result["violations"])
        self.assertEqual(read_spec(Path(result["audit"]))["assets"]["clip"]["scene"], "interview")

    def test_audit_reuses_samples_and_rejects_a_recut(self):
        result = workflow.audit(self.spec, self.plan)
        self.assertFalse(result["violations"])
        self.assertEqual(self.original, self.spec.read_bytes())
        doc = read_spec(self.spec)
        doc["compositions"]["main"]["layers"][0]["mediaStart"] = 0.25
        atomic_json(self.spec, doc)
        with self.assertRaisesRegex(ValueError, "same video edit"):
            workflow.audit(self.spec, self.plan)

    def test_scene_rejection_does_not_publish_its_other_members(self):
        doc = read_spec(self.spec)
        for key in ("two", "excluded"):
            doc["assets"][key] = doc["assets"]["clip"]
            doc["compositions"]["main"]["layers"].append(
                {"id": key, "assetId": key, "type": "video", "out": 1}
            )
        atomic_json(self.spec, doc)
        route = self.plan.parent / "routing.json"
        atomic_json(
            route,
            {"version": 1, "scenes": [{"id": "cam", "assets": ["clip", "two"], "times": [0.2]}]},
        )
        result = workflow.plan(self.spec, self.source, scenes=route)
        self.assertEqual(result["skipped"], ["excluded"])
        path = Path(result["plan"])
        data = read_spec(path)
        data["assets"]["clip"]["strength"] = 1
        atomic_json(path, data)
        with self.assertRaisesRegex(ValueError, "same parameters"):
            workflow.apply(self.spec, path)
        data["assets"]["two"]["strength"] = 1
        atomic_json(path, data)
        sample = match.Sample(0, np.full((12, 12, 3), 0.4, np.float32), [])
        results = [({"accepted": accepted}, sample, sample) for accepted in (True, False)]
        with patch.object(workflow, "verify", side_effect=results):
            applied = workflow.apply(self.spec, path)
        self.assertEqual(applied["applied"], 0)
        self.assertEqual(doc, read_spec(self.spec))
        self.assertFalse(list(self.source.parent.glob("grade-*.mp4")))

    def test_guard_main_and_stale_media(self):
        with self.assertRaisesRegex(ValueError, "named version"):
            workflow.apply(self.spec.with_name("spec.json"), self.plan)
        self.source.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Source changed"):
            workflow.apply(self.spec, self.plan)
        self.assertEqual(self.spec.read_bytes(), self.original)

    def test_render_failure_does_not_replace_version(self):
        with (
            patch.object(workflow, "encode", side_effect=ValueError("failed")),
            self.assertRaisesRegex(ValueError, "failed"),
        ):
            workflow.apply(self.spec, self.plan)
        self.assertEqual(self.spec.read_bytes(), self.original)

    def test_invalid_and_rejected_plans(self):
        data = read_spec(self.plan)
        item = data["assets"]["clip"]
        item["params"]["yellowBalance"] = 2
        atomic_json(self.plan, data)
        with self.assertRaisesRegex(ValueError, "yellowBalance"):
            workflow.apply(self.spec, self.plan)
        item["params"].update(yellowBalance=0.5, c1=0.85, c2=0.9)
        atomic_json(self.plan, data)
        result = workflow.apply(self.spec, self.plan)
        self.assertEqual(result["unchanged"], ["clip"])
        self.assertEqual(self.spec.read_bytes(), self.original)
