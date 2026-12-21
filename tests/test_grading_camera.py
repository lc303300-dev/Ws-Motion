import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np

from motionforge.core.media_video import needs_web_proxy
from motionforge.grading import finish, mattes, sony
from motionforge.io import atomic_json

TASKS = Path(__file__).resolve().parents[1] / "tasks"


class ColorMath(unittest.TestCase):
    def test_resume_requires_identical_settings_and_media(self):
        cache = TASKS / "_cache"
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            spec = Path(tmp).resolve() / "project/spec.v-check.json"
            root = finish.work_dir(spec)
            clip = root / "camera-1" / "clip.mp4"
            clip.parent.mkdir(parents=True)
            clip.write_bytes(b"media")
            plan = root / "1" / "plan.json"
            take = {"look": "a", "path": "file"}
            data = {
                "schema": finish.SCHEMA,
                "sha256": "spec",
                "modelHash": "model",
                "faceHash": "face",
                "referenceHash": "ref",
                "assets": {"clip": {}},
                "sources": {"file": "stamp"},
                "config": {"assets": {"clip": take}, "looks": {"a": {"grain": 1}}},
            }
            atomic_json(plan, data)
            report = clip.parent / "report.json"
            atomic_json(
                report,
                {
                    "plan": str(plan),
                    "published": False,
                    "assets": {
                        "clip": {
                            "technical": True,
                            "exposure": {"violations": []},
                            "file": clip.name,
                            "sha256": finish.digest(clip),
                        }
                    },
                },
            )
            self.assertEqual(finish.reusable(spec, data, report), {"clip": clip})
            data["config"]["looks"]["a"]["grain"] = 0
            self.assertEqual(finish.reusable(spec, data, report), {})
            data["config"]["looks"]["a"]["grain"] = 1
            clip.write_bytes(b"different")
            self.assertEqual(finish.reusable(spec, data, report), {})

    def test_slog3_code_values_and_white_point(self):
        np.testing.assert_allclose(
            sony.linearize([95, 171.2102946929, 420]), [0, 0.01125, 0.18], atol=1e-10
        )
        np.testing.assert_allclose(sony.CINE_TO_709 @ np.ones(3), np.ones(3), atol=1e-6)

    @unittest.skipUnless(importlib.util.find_spec("scipy"), "requires grading extra")
    def test_display_is_monotonic_and_finite(self):
        ramp = np.repeat(np.arange(1024)[:, None], 3, axis=1)
        result = sony.display(ramp, sony.Look(references=[1]))
        self.assertTrue(np.all(np.diff(result @ sony.LUMA_W) >= -1e-6))
        self.assertTrue(result.min() >= 0 and result.max() <= 1)
        self.assertAlmostEqual(float(result[420] @ sony.LUMA_W), 0.485, delta=0.01)
        self.assertLess(result[1023, 0] - result[900, 0], result[520, 0] - result[397, 0])

    def test_strict_recipe(self):
        with self.assertRaises(ValueError):
            sony.Look(references=[], exposure=1)
        with self.assertRaises(ValueError):
            sony.Look(references=[1], skin={"mids": float("nan")})
        with self.assertRaises(ValueError):
            sony.Take(path="a.mp4", first=-1, stride=3, look="default")

    def test_camera_stamp_detects_changes(self):
        cache = TASKS / "_cache"
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            path = Path(tmp) / "source"
            path.write_bytes(b"abc")
            before = finish.source_stamp(path)
            path.write_bytes(b"xyz")
            self.assertNotEqual(finish.source_stamp(path), before)

    def test_universal_web_proxy_for_main10(self):
        with patch("motionforge.core.media_video.av.open") as op:
            stream = op.return_value.__enter__.return_value.streams.video[0]
            stream.pix_fmt = "yuv420p10le"
            stream.metadata = {}
            stream.codec_context.name = "hevc"
            self.assertTrue(needs_web_proxy(Path("camera.mp4")))
            stream.codec_context.name = "h264"
            stream.pix_fmt = "yuv420p"
            self.assertFalse(needs_web_proxy(Path("proxy.mp4")))


class Masks(unittest.TestCase):
    def test_stationary_lamp_and_chair_can_be_excluded(self):
        mask = np.zeros((1, 144, 256, 3), np.uint8)
        mask[0, :, :, 0] = 255
        bounded = mattes.BoundedMasks(mask, (0.2, 0, 0.6, 1))
        np.testing.assert_array_equal(bounded[0][72, 120], [255, 0, 0])
        np.testing.assert_array_equal(bounded[0][72, 230], [0, 0, 255])
        self.assertGreater(int(bounded[0, 72, 157, 0]), 0)
        self.assertLess(int(bounded[0, 72, 157, 0]), 255)
        with self.assertRaises(ValueError):
            sony.Take(path="a.mp4", first=0, stride=2, look="one", peopleBounds=(0.6, 0, 0.1, 1))

    def test_class_assignment(self):
        from unittest.mock import MagicMock

        fake = MagicMock()
        for label, expected in ((0, 2), (2, 0), (3, 0), (4, 1)):
            logits = np.zeros((1, 256, 256, 6), np.float32)
            logits[..., label] = 20
            fake.run.return_value = [logits]
            matte = mattes.segment(fake, np.zeros((144, 256, 3), np.uint8))
            self.assertTrue(np.all(matte[..., expected] > 0.99))

    def test_cut_does_not_crossfade(self):
        dark = np.zeros((144, 256), np.uint8)
        white = dark + 255
        a = np.zeros((144, 256, 3), np.float32)
        b = a + 1
        middle = list(mattes.between(dark, white, a, b, 4))
        self.assertEqual(len(middle), 3)
        self.assertTrue(all(np.array_equal(x, a) or np.array_equal(x, b) for x in middle))

    def test_static_matte_does_not_flicker(self):
        image = np.zeros((144, 256), np.uint8)
        mask = np.zeros((144, 256, 3), np.float32)
        mask[30:90, 15:50, 0] = 1
        for sample in mattes.between(image, image, mask, mask, 4):
            np.testing.assert_allclose(sample, mask, atol=1e-6)


@unittest.skipUnless(
    importlib.util.find_spec("moderngl") and importlib.util.find_spec("scipy"),
    "requires grading extra",
)
class Hardware(unittest.TestCase):
    def test_p010_zone_isolation_and_range(self):
        import moderngl

        try:
            ctx = finish.get_context()
        except (moderngl.Error, OSError) as e:
            self.skipTest(str(e))
        self.addCleanup(ctx.release)
        frame = av.VideoFrame(256, 144, "yuv422p10le")
        for plane, val in zip(frame.planes, [420, 512, 512], strict=True):
            np.frombuffer(plane, np.uint16)[:] = val
        processor = finish.Processor(
            ctx, frame, sony.Look(references=[1], skin={"mids": 0.04}, clothes={"mids": -0.02})
        )
        self.addCleanup(processor.close)
        mask = np.zeros((144, 256, 3), np.uint8)
        mask[:, :80, 0] = 255
        mask[:, 80:160, 1] = 255
        mask[:, 160:, 2] = 255
        out = processor.render(frame, mask, 0)
        y = np.frombuffer(out.planes[0], np.uint16).reshape(144, -1)[:, :256]
        self.assertTrue(np.all(y % 64 == 0))
        codes = y >> 6
        self.assertGreater(int(codes[40, 10]) - int(codes[40, 230]), 30)
        self.assertLess(int(codes[40, 120]) - int(codes[40, 230]), -14)
        self.assertTrue(np.all((codes >= 64) & (codes <= 940)))
        self.assertAlmostEqual(int(codes[40, 230]), 64 + 0.485 * 876, delta=6)
