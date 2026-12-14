"""Policy, cache separation and pipe invariants without an NVIDIA dependency."""
import io
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from motionforge.__main__ import parser
from motionforge.export import dlss5
from motionforge.schema.project import Project
from motionforge.studio.three import recipe
from tests.test_three import sample


class DLSS5Tests(unittest.TestCase):
    def test_switches(self):
        cli = parser()
        for entry in ("cinema", "render-3d"):
            args = [entry, "scene", "--duration", "1", "-o", "out.mp4"]
            self.assertIsNone(cli.parse_args(args).dlss5)
            self.assertTrue(cli.parse_args(args + ["--dlss5"]).dlss5)
            self.assertFalse(cli.parse_args(args + ["--no-dlss5"]).dlss5)

    @patch.object(dlss5, "_runtime", side_effect=ValueError("missing"))
    def test_unavailable_and_off(self, probe):
        off = dlss5.settings(1920, 1080, False)
        with dlss5.session(off) as processor:
            self.assertIsNone(processor)
        probe.assert_not_called()
        self.assertIn("跳过", dlss5.settings(1920, 1080)["dlss5Status"])
        with self.assertRaisesRegex(ValueError, "missing"):
            dlss5.settings(1920, 1080, True, strict=True)
        with self.assertRaisesRegex(ValueError, "4096"):
            dlss5.settings(6000, 1080, True, strict=True)

    @patch.object(dlss5, "_runtime", return_value=("worker", "dll", "driver", "test"))
    @patch.object(dlss5.subprocess, "run")
    def test_incompatible_gpu_and_probe_errors(self, run, runtime):
        self.addCleanup(dlss5._probe.cache_clear)
        project = Project.model_validate(sample())
        scene = project.scenes3d["a"]
        for outcome in (SimpleNamespace(returncode=2, stdout=b""),
                        SimpleNamespace(returncode=0, stdout=b"short"),
                        OSError("worker"), subprocess.TimeoutExpired("worker", 20)):
            dlss5._probe.cache_clear()
            run.reset_mock()
            run.side_effect = [outcome]
            plan = recipe(project, scene)
            self.assertFalse(plan["dlss5"])
            self.assertTrue(scene.dlss5)
            self.assertIn("跳过", plan["dlss5Status"])
            with self.assertRaisesRegex(ValueError, "不可用"):
                dlss5.settings(1920, 1080, True, strict=True)
            run.assert_called_once()
            self.assertEqual(plan["key"], recipe(project, scene.model_copy(update={"dlss5":False}))["key"])

    @patch.object(dlss5, "_probe", return_value=None)
    @patch.object(dlss5, "_runtime", return_value=("worker", "dll", "driver", "v1"))
    def test_old_scenes_and_cache_keys(self, probe, _):
        project = Project.model_validate(sample())
        scene = project.scenes3d["a"]
        self.assertTrue(scene.dlss5)
        on = recipe(project, scene)
        self.assertTrue(on["dlss5"])
        scene.dlss5 = False
        off = recipe(project, scene)
        self.assertFalse(off["dlss5"])
        self.assertNotEqual(on["key"], off["key"])
        scene.dlss5 = True
        self.assertEqual(on, recipe(project, scene))
        probe.return_value = ("worker", "dll", "driver", "v2")
        self.assertNotEqual(on["key"], recipe(project, scene)["key"])
        with self.assertRaisesRegex(ValueError, "变化"), dlss5.session(on):
            self.fail("stale runtime should not be launched")

    def test_preserves_alpha_and_sends_one_frame_at_a_time(self):
        w, h = 128, 72
        pixels = np.zeros((h, w, 4), dtype=np.uint8)
        pixels[:, :, 3] = np.arange(w)*2
        expected = np.full_like(pixels, 143)
        proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(expected.tobytes()*2), kill=lambda: None)
        frames = dlss5.Frames(proc, io.BytesIO(), w, h)
        rgba = frames.apply(pixels.tobytes())
        result = np.frombuffer(rgba, np.uint8).reshape(h, w, 4)
        np.testing.assert_array_equal(result[:, :, 3], pixels[:, :, 3])
        np.testing.assert_array_equal(result[:, 0], pixels[:, 0])
        self.assertTrue(np.all(result[:, 1:, :3] == 143))
        self.assertEqual(frames.apply(pixels[:, :, :3].tobytes(), 3), expected[:, :, :3].tobytes())
        self.assertEqual(frames.count, 2)
        self.assertEqual(proc.stdin.tell(), w*h*12*2)
        with self.assertRaisesRegex(ValueError, "第 3 帧"):
            frames.apply(pixels.tobytes())
        with self.assertRaisesRegex(ValueError, "格式"):
            frames.apply(b"bad")
