"""Brand presets use only local synthetic fixtures, never production artwork."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import wave

import numpy as np
from PIL import Image, ImageDraw

from motionforge.cinema.brand import PRESET, destinations, envelope, logo_distance, logo_mask


class Assets(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1] / "tasks/_cache"
        cache.mkdir(exist_ok=True, parents=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        mark = Image.new("RGBA", (80, 60))
        draw = ImageDraw.Draw(mark)
        draw.rectangle((10, 5, 69, 16), fill="black")
        draw.rectangle((10, 5, 22, 54), fill="black")
        mark.save(self.root/"mark.png")
        self.cards = ["red.png", "green.png"]
        for name, color in zip(self.cards, ("#ff0000", "#00ff00")):
            Image.new("RGB", (40, 80), color).save(self.root/name)
        with wave.open(str(self.root/"sound.wav"), "wb") as audio:
            audio.setparams((1, 2, 24000, 0, "NONE", ""))
            tone = 8192*np.sin(np.arange(12000)*.12)
            audio.writeframes(np.concatenate([np.zeros_like(tone), tone]).astype("<i2").tobytes())


class PresetTests(Assets):
    def test_schema(self):
        shot = PRESET.validate_python(dict(effect="metal", logo="mark.png", bpm=90, beats=6))
        self.assertEqual(shot.duration, 4)
        for invalid in [dict(effect="roll", cards=[]), dict(effect="assemble", cards=self.cards),
                        dict(effect="pulse", music="../sound.wav"), dict(effect="pulse", music="x", bpm=0),
                        dict(effect="roll", cards=self.cards, unexpected=42), dict(effect="other")]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                PRESET.validate_python(invalid)

    def test_silhouette_and_card_order(self):
        mask = logo_mask(self.root/"mark.png")
        self.assertEqual(mask.size, (60, 50))
        dist = logo_distance(mask)
        self.assertLess(dist[384, 120], 0)
        self.assertGreater(dist[384, 580], 0)
        vertices, grid = destinations(mask, .5, seed=73)
        self.assertEqual(grid, (120, 50))
        self.assertTrue((vertices[:, 1] < 0).mean() > .6)
        np.testing.assert_array_equal(destinations(mask, .5, 73)[0], vertices)
        np.testing.assert_array_equal(destinations(mask, .5, 42)[0][:, :2], vertices[:, :2])
        self.assertFalse(np.array_equal(destinations(mask, .5, 42)[0], vertices))
        with self.assertRaises(ValueError):
            logo_mask(self.root/"red.png")

    def test_audio_offset_and_padding(self):
        source = self.root/"sound.wav"
        data = envelope(source, .25, 1.)
        self.assertEqual(data.shape, (100,))
        self.assertAlmostEqual(float(data[:23].max()), 0.)
        self.assertGreater(data[27:73].mean(), .9)
        self.assertEqual(data[76:].max(), 0.)
        self.assertEqual(envelope(source, 0., .22).max(), 0.)
        with self.assertRaises(ValueError):
            envelope(source, 3., 1.)


@unittest.skipUnless(importlib.util.find_spec("moderngl"), "cinema extra unavailable")
class GpuTests(Assets):
    def stage(self, w, h):
        from motionforge.cinema.render import Stage
        try:
            s = Stage(w, h)
        except Exception as exc:
            if any(k in str(exc).lower() for k in ("display", "cannot create context", "glx", "wgl")):
                self.skipTest(str(exc))
            raise
        self.addCleanup(s.close)
        return s

    def scene(self, stage, **config):
        from motionforge.cinema.render import load_scene
        path = self.root/"shot.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        return load_scene(stage, path)

    def test_gpu_random_access_and_landing(self):
        stage = self.stage(192, 108)
        for shot in [
            dict(effect="metal", logo="mark.png"),
            dict(effect="pulse", music="sound.wav", background=self.cards[0]),
            dict(effect="roll", cards=self.cards, land=1),
            dict(effect="assemble", logo="mark.png", cards=self.cards),
        ]:
            with self.subTest(effect=shot["effect"]):
                draw = self.scene(stage, **shot)
                raw = stage.frame(draw, .65, 30, 2)
                final = stage.frame(draw, 3.98, 30, 2)
                self.assertNotEqual(raw, final)
                self.assertEqual(raw, stage.frame(draw, .65, 30, 2))
                pixels = np.frombuffer(final, dtype="u1").reshape(108, 192, 3)
                self.assertGreater(pixels.std(), 5)
                if shot["effect"] == "roll":
                    self.assertGreater(pixels[54, 96, 1], 200)
                    self.assertLess(pixels[54, 96, 0], 90)
                self.assertEqual(stage.ctx.error, "GL_NO_ERROR")
        with self.assertRaises(ValueError):
            self.scene(stage, effect="roll", cards=self.cards, land=2)

    def test_portrait_logo_orientation(self):
        stage = self.stage(108, 192)
        draw = self.scene(stage, effect="assemble", logo="mark.png", cards=self.cards)
        pixels = np.frombuffer(stage.frame(draw, 4., 30, 1), dtype="u1").reshape(192, 108, 3)
        self.assertGreater(pixels[70, 75, 0], 180)
        self.assertLess(pixels[120, 75, 0], 75)
        self.assertGreater(pixels[120, 24, 0], 180)
