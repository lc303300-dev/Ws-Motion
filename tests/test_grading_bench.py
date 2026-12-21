"""Checks for the locked edit and the exact shader used by Studio."""

import tempfile
import unittest
from pathlib import Path

import av
import numpy as np
from fastapi import HTTPException
from pydantic import ValidationError

from motionforge.grading import bench
from motionforge.grading.neural_mix import Mix
from motionforge.io import atomic_json
from motionforge.studio import grade


def plate(y, u=512, v=512):
    f = av.VideoFrame(64, 36, "yuv420p10le")
    for p, value in zip(f.planes, [y, u, v], strict=True):
        np.frombuffer(p, dtype="<u2")[:] = value
    return f


class Workbench(unittest.TestCase):
    def test_shot_strip_uses_edit_frames_and_exclusive_out(self):
        for first, stop, expected in [
            (0, 1, 0),
            (25, 30, 27),
            (137, 139, 138),
            (4181, 4298, 4239),
        ]:
            shot = {"start": first / 25, "end": stop / 25}
            self.assertEqual(grade.shot_middle(shot), expected / 25)
        with self.assertRaises(ValueError):
            grade.shot_middle({"start": 5.0, "end": 5.0})

    def test_controls_and_profile(self):
        for invalid in (
            {"skin": -1},
            {"skin": 101},
            {"light": True},
            {"detail": 1.2},
            {"path": "test"},
        ):
            with self.assertRaises(ValidationError):
                Mix(**invalid)
        self.assertEqual(
            bench.material_profile().model_dump(),
            {
                "flow": "High",
                "passes": 1,
                "profile": "b",
                "style": 0,
                "structure": 1,
                "strength": 1,
                "tone": 0.15,
                "original": 0,
            },
        )

    def test_suggestions_are_bounded_and_mask_aware(self):
        mask = np.zeros((144, 256, 3), np.uint8)
        pair = [plate(250), plate(610)]
        auto, stat = bench.suggest(pair, mask)
        self.assertIsNone(stat["skinP90"])
        self.assertEqual(auto["highlights"], 85)
        mask[:, :, 0] = 255
        protect, _ = bench.suggest(pair, mask)
        self.assertGreater(protect["skin"], auto["skin"])
        Mix.model_validate(protect)

    def test_store_rejects_stale_save_changed_doc_and_wrong_target(self):
        cache = Path(__file__).resolve().parents[1] / "tasks" / "_cache"
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as temp:
            spec = Path(temp) / "project" / "spec.v-source.json"
            spec.parent.mkdir()
            atomic_json(spec, {})
            path = bench.folder(spec) / "plan.json"
            path.parent.mkdir(parents=True)
            plan = {
                "schema": bench.SCHEMA,
                "spec": spec.name,
                "projectHash": bench.stamp({}),
                "assets": {"a": {"mix": Mix().model_dump()}},
            }
            atomic_json(path, plan)
            with self.assertRaises(ValueError):
                bench.validate_target(spec, path)
            with self.assertRaises(HTTPException):
                grade.save(spec, grade.Save(revision=bench.stamp(plan), mixes={}))
            change = grade.Save(revision=bench.stamp(plan), mixes={"a": Mix(skin=99)})
            after = grade.save(spec, change)
            self.assertNotEqual(after["revision"], change.revision)
            self.assertEqual(bench.read_spec(path)["assets"]["a"]["mix"]["skin"], 99)
            with self.assertRaises(HTTPException):
                grade.save(spec, change)
            atomic_json(spec, {"unexpected": True})
            with self.assertRaises(HTTPException):
                grade.load(spec)

    def test_gpu_tone_and_chroma(self):
        try:
            ctx = bench.finish.get_context()
        except Exception as error:  # noqa: BLE001 - standalone GL driver errors vary by host
            self.skipTest(f"OpenGL 4.3 is optional: {error}")
        ctx.release()
        mask = np.zeros((144, 256, 3), np.uint8)
        pure = Mix(detail=100, light=100, color=100, skin=0, highlights=0, shadows=0)
        grade_only = Mix(detail=0, light=0, color=0)
        pair = [plate(850, 400, 700), plate(910, 500, 650)]

        # Explicit planes avoid relying on identity of successive PyAV plane wrappers.
        def values(mix):
            y, uv = bench.single(pair, mask, mix).planes
            return [
                int(np.frombuffer(y, "<u2")[0]) >> 6,
                *(np.frombuffer(uv, "<u2")[:2] >> 6).tolist(),
            ]

        self.assertEqual(values(pure), [910, 500, 650])
        wave, vector = grade.instruments(bench.single(pair, mask, pure))
        self.assertGreater(len(wave), len(vector))
        self.assertEqual(values(grade_only), [850, 400, 700])
        self.assertLess(values(pure.model_copy(update={"highlights": 100}))[0], 880)
        pair.reverse()
        self.assertEqual(values(pure.model_copy(update={"highlights": 100}))[0], 850)
        mask[:, :, 0] = 255
        self.assertEqual(values(pure.model_copy(update={"skin": 100}))[0], 850)
        self.assertEqual(values(pure.model_copy(update={"skinTone": 100}))[0], 910)
        pair[:] = [plate(90), plate(65)]
        self.assertGreater(values(pure.model_copy(update={"shadows": 100}))[0], 85)
