"""Optional offline renderer tests, including a real nested GPU pass when available."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
import numpy as np


@unittest.skipUnless(importlib.util.find_spec("moderngl"), "cinema extra unavailable")
class CinemaTests(unittest.TestCase):
    def test_uv_topology(self):
        from motionforge.cinema.render import grid
        uv, idx = grid(13, 9)
        self.assertEqual(uv.shape, (9, 13, 2))
        self.assertEqual(idx.shape, (12*8, 6))
        self.assertEqual(idx.max(), 116)
        with self.assertRaises(ValueError):
            grid(0, 2)

    def test_nested_sampling(self):
        from motionforge.cinema.render import Stage
        try:
            s = Stage(128, 72)
        except Exception as exc:
            if any(k in str(exc).lower() for k in ('display', 'cannot create context', 'glx', 'wgl')):
                self.skipTest(str(exc))
            raise
        self.addCleanup(s.close)
        scene = s.screen("""#version 430
            in vec2 uv;
            uniform sampler2D scene;
            out vec4 color;
            void main(){color = texture(scene, uv) * uv.y;}
        """)
        samples = []
        def draw(t):
            samples.append((t, *s.jitter))
            with s.nested("red") as inner:
                inner.frame.clear(1., 0., 0., 1.)
            self.assertIs(s.ctx.fbo, s.main.frame)
            inner.color.use(0)
            scene.render(vertices=3)

        a = s.frame(draw, 1., 60, 8)
        np.testing.assert_allclose(np.mean(samples, axis=0), [1., 0., 0.], atol=1e-12)
        self.assertEqual(a, s.frame(draw, 1., 60, 8))
        pixels = np.frombuffer(a, dtype='u1').reshape(72, 128, 3)
        self.assertGreater(pixels[0, 64, 0], pixels[-1, 64, 0])
        self.assertLess(pixels[:, :, 1:].max(), 4)
        self.assertEqual(s.ctx.error, 'GL_NO_ERROR')

    def test_reject_odd_canvas(self):
        from motionforge.__main__ import parser
        from motionforge.cinema.render import render
        args = parser().parse_args(["cinema","unused.py","-o","unused.mp4","--duration","1","--width","31"])
        with self.assertRaises(ValueError):
            render(args)


@unittest.skipUnless(all(importlib.util.find_spec(x) for x in ("scipy", "soundfile")), "audio extras unavailable")
class ScoreTests(unittest.TestCase):
    def test_stereo_voice_tail_and_fade(self):
        import soundfile as sf
        from motionforge.cinema.score import Score
        cache = Path(__file__).resolve().parents[1]/"tasks/_cache"
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            p = Path(folder)/'test.wav'
            s = Score(.5)
            s.note(-.05, 64, .4, .3, 'harp', -.7)
            s.swell(.1, .43, .12)
            s.room(.35)
            s.write(p, peak=.4, fade=.05)
            data, rate = sf.read(p)
            self.assertEqual(rate, 48000)
            self.assertEqual(data.shape, (24000, 2))
            self.assertAlmostEqual(np.abs(data).max(), .4, places=5)
            self.assertFalse(np.allclose(data[:, 0], data[:, 1]))
            self.assertLess(np.abs(data[-1]).max(), 1.e-6)
