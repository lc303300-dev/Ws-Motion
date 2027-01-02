"""Only tiny synthetic audio and simulated movie staging. No production media or video file."""
import json
import re
import subprocess
import tempfile
import unittest
import wave
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from motionforge.export import audio_delivery, audio_mix, verify
from motionforge.schema.project import Audio, Track
from motionforge.studio import movie_delivery


class MeterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))).resolve()

    def signal(self, data):
        path = self.root / "test.wav"
        with wave.open(str(path), "wb") as f:
            f.setparams((2, 2, 48000, 0, "NONE", ""))
            f.writeframes(np.repeat(np.asarray(data, dtype="<i2"), 2).tobytes())
        return path

    def measure(self, path):
        result = {}
        end, error = verify._decode_audio(path, Event(), result)
        self.assertIsNone(error)
        self.assertGreater(end, 0)
        json.dumps(result, allow_nan=False)
        return result

    def test_encoded_mix_overload_and_independent_ffmpeg_check(self):
        pulse = np.zeros(48000)
        pulse[6000:6100] = 19660
        source = self.signal(pulse)
        assets = {"p": SimpleNamespace(src=source.name)}
        for count in (1, 2):
            audio = Audio(tracks=[Track(id=str(i), group="SFX", assetId="p", dur=1) for i in range(count)])
            inputs, mix = audio_mix.audio_args(audio, assets, self.root, 1., ".mp4")
            target = self.root / f"{count}.m4a"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "anullsrc=d=0.01",
                            *inputs, *mix, target], check=True, capture_output=True, encoding="utf-8")
            result = self.measure(target)
            self.assertEqual(result["status"], "measured")
            self.assertEqual(result["overReference"], count == 2)
            self.assertEqual("advice" in result, count == 2)
            self.assertEqual(result["truePeakDbtp"] > 0, count == 2)
            log = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-i", target, "-vn",
                                  "-af", "ebur128=peak=true", "-f", "null", "-"],
                                 check=True, capture_output=True, encoding="utf-8", errors="replace").stderr
            peak = float(re.findall(r"Peak:\s+([-.\d]+) dBFS", log)[-1])
            lufs = float(re.findall(r"I:\s+([-.\d]+) LUFS", log)[-1])
            self.assertAlmostEqual(result["truePeakDbtp"], peak, delta=.11)
            self.assertAlmostEqual(result["integratedLufs"], lufs, delta=.11)

    def test_silence_quiet_and_short_tail(self):
        result = self.measure(self.signal(np.zeros(48000)))
        self.assertEqual(result["status"], "silent")
        self.assertIsNone(result["truePeakDbtp"])
        result = self.measure(self.signal(np.ones(48000)))
        self.assertEqual(result["status"], "belowGate")
        self.assertLess(result["truePeakDbtp"], -80)
        data = np.zeros(1201)
        data[-1] = 31000
        result = self.measure(self.signal(data))
        self.assertEqual(result["status"], "tooShort")
        self.assertIsNone(result["integratedLufs"])
        self.assertTrue(result["overReference"])

    def test_meter_unavailable_is_advisory_and_cached_reports_are_versioned(self):
        path = self.signal(np.full(48000, 4000))
        with patch.object(audio_delivery.AudioMeter, "_start", side_effect=RuntimeError("no ebur128")):
            result = self.measure(path)
        self.assertEqual(result["status"], "unavailable")
        inspection = {"audio":{"codec":"pcm_s16le", "delivery":{"version": -1}}, "pass":True}
        with patch.object(verify, "_decode_audio", wraps=verify._decode_audio) as decode:
            verify.refresh_audio_delivery(path, inspection, lambda: None)
            verify.refresh_audio_delivery(path, inspection, lambda: None)
        decode.assert_called_once()
        self.assertEqual(inspection["audio"]["delivery"]["version"], audio_delivery.VERSION)
        self.assertTrue(inspection["pass"])
        unknown = {"audio":{"codec":"aac"}}
        verify.refresh_audio_delivery(self.root / "missing", unknown, lambda: None)
        self.assertEqual(unknown["audio"]["delivery"]["status"], "failed")

    def test_verify_keeps_meter_distinct_from_decode_and_absence(self):
        stream = SimpleNamespace(codec_context=SimpleNamespace(), average_rate=1)
        container = SimpleNamespace(streams=SimpleNamespace(video=[stream]))
        video = dict(codec_name="prores", width=64, height=64, nb_frames=1)
        frame = SimpleNamespace(is_corrupt=False, key_frame=True, time=0.)
        for status, codec in (("noTrack", None), ("measured", "aac"), ("failed", "aac")):
            def mock_decode(path, stop, delivery):
                if status == "failed":
                    return None, "bad samples"
                delivery.update(audio_delivery.report(status, peak=2., lufs=-14.))
                return 1., None

            with patch.object(verify.av, "open", return_value=nullcontext(container)), \
                    patch.object(verify, "_stream_info", return_value=(video, dict(codec_name=codec) if codec else None)), \
                    patch.object(verify, "decode_video", return_value=[frame]), \
                    patch.object(verify, "_decode_audio", side_effect=mock_decode):
                inspection = verify.verify(self.root / "mock")
            self.assertEqual(inspection["audio"]["delivery"]["status"], status)
            self.assertEqual(inspection["pass"], status != "failed")
            self.assertEqual(inspection["playable"], status != "failed")

    def test_advice_does_not_redraw_or_block_other_mixes(self):
        history = Mock()
        history.find.return_value = (None, Mock())
        item = SimpleNamespace(root=self.root, verified_movies=history)
        project = SimpleNamespace(adjustments=[], audio=Audio())
        job = dict(projectId="p", revision=1, sourceFingerprint="source", format="mp4")
        key = SimpleNamespace(picture=None)
        checks = [{"pass":True, "playable":True, "issues":[],
                   "audio":{"delivery":audio_delivery.report("measured", peak=peak, lufs=-20)}}
                  for peak in (2., -5.)]
        with patch.object(movie_delivery, "movie_key", return_value=key), \
                patch.object(movie_delivery, "picture_plan", return_value=None), \
                patch.object(movie_delivery, "_render", return_value=dict(videoReused=True)) as render, \
                patch.object(movie_delivery, "remix", return_value={}) as remix, \
                patch.object(movie_delivery, "capture", return_value={}), \
                patch.object(movie_delivery, "verify", side_effect=checks), \
                patch.object(movie_delivery, "publish_movie", side_effect=lambda _, path, check: (path, [])):
            result = movie_delivery.deliver_movie(item, project, job, self.root, "test", 10, None,
                                                  Mock(), Mock(), Mock(), variants=[("A", project), ("B", project)])
        render.assert_called_once()
        remix.assert_called_once()
        history.remember.assert_called_once()
        self.assertEqual(result["status"], "done")
        self.assertEqual([r["audioDelivery"]["overReference"] for r in result["render"]["variants"]], [True, False])
