"""Short and large timelines share sample positions, gain, fades and cleanup."""
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from motionforge.export import audio_mix
from motionforge.schema.project import Audio, Track


class MixTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.assets = {}
        random = np.random.default_rng(123)
        for index, rate in enumerate((48000, 44100, 32000, 22050, 96000)):
            name = f"声音 #1;[甲], {index}'s.wav"
            self.assets[str(index)] = SimpleNamespace(src=name)
            with wave.open(str(self.root / name), "wb") as file:
                file.setparams((2, 2, rate, 0, "NONE", ""))
                file.writeframes(random.integers(-7000, 7000, size=rate, dtype="<i2").tobytes())

    def tracks(self, count):
        return Audio(tracks=[
            Track(id=f"fx{i}", assetId=str(i % 5), group="SFX",
                  start=.03739 * (i % 18), mediaStart=(i % 6) * .007139,
                  dur=.157928 + (i % 3) * .094381, fadeIn=.009827 if i % 2 else 0,
                  fadeOut=.0321 if i % 3 else 0, gainDb=7.5 if i % 6 == 0 else -9.9)
            for i in range(count)])

    def args(self, tracks, **options):
        return audio_mix.prepared_audio(tracks, self.assets, self.root, 1.17, ".mov", self.root, **options)

    def decode(self, args):
        inputs, mix = args
        raw = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                                      "anullsrc=d=0.01", *inputs, *mix[:-2],
                                      "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"])
        return np.frombuffer(raw, dtype="<f4").reshape(-1, 2)

    def test_long_graph_uses_file_and_keeps_float_samples(self):
        tracks = self.tracks(210)
        with patch.object(audio_mix, "resolve_asset", wraps=audio_mix.resolve_asset) as resolve:
            with self.args(tracks) as args:
                inputs, mix = args
                self.assertEqual(resolve.call_count, 5)
                self.assertEqual(mix[0], "-/filter_complex")
                file = Path(mix[1])
                self.assertGreater(len(file.read_bytes()), 32768)
                self.assertLess(len(subprocess.list2cmdline(inputs + mix)), 2000)
                pcm = self.decode(args)
        self.assertFalse(file.exists())
        self.assertEqual(len(pcm), round(1.17 * 48000))
        self.assertTrue(np.isfinite(pcm).all())
        self.assertGreater(np.max(np.abs(pcm)), 1.0)

    def test_multilevel_float_stems_match_native_mix_at_each_sample(self):
        tracks = self.tracks(31)
        direct = self.decode(audio_mix.audio_args(tracks, self.assets, self.root, 1.17, ".mov"))
        with patch.object(audio_mix, "MAX_INPUTS", 3):
            with self.args(tracks) as args:
                self.assertLessEqual(len(args[0]) // 2, 3)
                staged = self.decode(args)
        self.assertGreater(np.max(np.abs(direct)), 1.0)
        np.testing.assert_allclose(staged, direct, atol=1e-6, rtol=0)
        self.assertFalse(list(self.root.glob(".mix-*")))

    def test_region_inside_fades_matches_full_mix_sample_for_sample(self):
        tracks = self.tracks(31)
        with self.args(tracks) as args:
            full = self.decode(args)
        for limit in (64, 3):
            with patch.object(audio_mix, "MAX_INPUTS", limit):
                for start in (.038139, .303467, .782903):
                    with self.args(tracks, start=start) as args:
                        pcm = self.decode(args)
                    np.testing.assert_allclose(pcm, full[round(start*48000):], atol=1e-6, rtol=0)

    def test_cancel_and_out_of_window_inputs(self):
        tracks = self.tracks(8)
        with self.args(tracks, start=1.1) as args:
            self.assertEqual(args, ([], ["-an"]))

        def stop():
            raise RuntimeError("中止")

        with patch.object(audio_mix, "MAX_INPUTS", 3), self.assertRaisesRegex(RuntimeError, "中止"):
            with self.args(tracks, cancel=stop):
                self.fail("mix continued after cancellation")
        self.assertFalse(list(self.root.glob(".mix-*")))

    def test_abrupt_ends_at_fractional_sample_positions(self):
        tracks = Audio(tracks=[Track(id=str(i), assetId=str(i % 5), group="SFX",
                                    start=.121357 + .0051 * i, mediaStart=.00175 * i,
                                    dur=.10237 + i * .0031253) for i in range(19)])
        direct = self.decode(audio_mix.audio_args(tracks, self.assets, self.root, 1.17, ".mov"))
        with patch.object(audio_mix, "MAX_INPUTS", 2):
            with self.args(tracks) as args:
                staged = self.decode(args)
        np.testing.assert_allclose(staged, direct, atol=1e-6, rtol=0)
