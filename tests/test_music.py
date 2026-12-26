import io
import json
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from motionforge.importers import music
from motionforge.io import atomic_json


class MusicTest(unittest.TestCase):
    def setUp(self):
        cache = Path("tasks/_cache")
        cache.mkdir(parents=True, exist_ok=True)
        self.task = Path(self.enterContext(tempfile.TemporaryDirectory(dir=cache)))
        self.intake = self.task / "02-work/intake.json"
        self.intake.parent.mkdir()
        self.plan = dict(confirmed=True, duration=15, ratio="16:9", videoBackground=False,
                         audio=dict(generateMusic=True, musicProvided=False, generateSoundEffects=False))
        atomic_json(self.intake, self.plan)
        self.settings = self.enterContext(patch.object(music, "APISettings"))
        self.settings.return_value.atlas_audio_key.return_value.get_secret_value.return_value = "secret"

    def test_approval(self):
        for confirmed, generate, provided in [(False, True, False), (True, False, False), (True, True, True)]:
            self.plan["confirmed"] = confirmed
            self.plan["audio"].update(generateMusic=generate, musicProvided=provided)
            atomic_json(self.intake, self.plan)
            with self.assertRaises(ValueError):
                music.generate(self.task, "钢琴")
        self.settings.assert_not_called()

    def test_sound_default_without_provider_calls(self):
        with patch.object(music, "_api", side_effect=AssertionError):
            result = music.generate(self.task, "钢琴")
            self.assertFalse(result["submitted"])
            self.assertEqual(result["provider"], "sound")
            self.assertEqual(result["arguments"]["seconds"], 15)
            self.assertIn("钢琴", result["arguments"]["caption"]["description"])
            with self.assertRaises(ValueError):
                music.generate(self.task, "歌唱", instrumental=False)
            self.plan["duration"] = 203
            atomic_json(self.intake, self.plan)
            long = music.generate(self.task, "钢琴")
            self.assertNotIn("arguments", long)
            self.assertEqual(long["seconds"], 203)
        self.settings.assert_not_called()

    def test_cli_hands_off_to_sound_without_submitting(self):
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "motionforge", "music",
                                 str(self.task), "--prompt", "轻柔钢琴"], check=True,
                                capture_output=True, encoding="utf-8")
        job = json.loads(result.stdout)
        self.assertEqual(job["status"], "agent_required")
        self.assertEqual(job["tool"], "generate_audio")
        self.assertFalse(job["submitted"])
        self.assertFalse((self.intake.parent / "music").exists())

    def test_submit_resume_and_reuse(self):
        opener = self.enterContext(patch.object(music, "build_opener")).return_value.open
        urls = ["https://example.org/1", "https://example.org/2"]
        opener.side_effect = [io.BytesIO(json.dumps({"data": data}).encode("utf-8")) for data in
                              [{"id": "abc"}, {"status": "processing"}, {"status": "completed", "outputs": urls}]]
        audio = io.BytesIO()
        with wave.open(audio, "wb") as output:
            output.setparams((1, 2, 8000, 0, "NONE", ""))
            output.writeframes(bytes(1600))
        download = self.enterContext(patch.object(music, "urlopen", side_effect=[io.BytesIO(audio.getvalue()) for _ in urls]))
        with self.assertRaises(TimeoutError):
            music.generate(self.task, "钢琴", model="suno/chirp-v5", wait=0)
        job = music.generate(self.task, "钢琴", model="suno/chirp-v5")
        self.assertEqual(music.generate(self.task, "钢琴", model="suno/chirp-v5"), job)
        requests = [call.args[0] for call in opener.call_args_list]
        self.assertEqual([r.get_method() for r in requests], ["POST", "GET", "GET"])
        self.assertEqual(json.loads(requests[0].data), dict(prompt="钢琴", model="suno/chirp-v5",
                                                            custom=False, instrumental=True))
        self.assertEqual([call.args[0] for call in download.call_args_list], urls)
        self.assertNotIn("secret", str(job))
        self.assertEqual(len(job["files"]), 2)

    def test_uncertain_submission_does_not_repeat(self):
        with patch.object(music, "_api", side_effect=TimeoutError) as api:
            with self.assertRaises(TimeoutError):
                music.generate(self.task, "piano", model="suno/chirp-v4-5-plus")
            with self.assertRaises(RuntimeError):
                music.generate(self.task, "piano", model="suno/chirp-v4-5-plus")
            api.assert_called_once()
            self.assertEqual(api.call_args.args[2]["model"], "suno/chirp-v4-5-plus")

    def test_vocal_option_preserves_default_instrumental(self):
        with patch.object(music, "_api", side_effect=TimeoutError) as api:
            with self.assertRaises(TimeoutError):
                music.generate(self.task, "流行人声副歌", model="suno/chirp-v5", instrumental=False)
            self.assertFalse(api.call_args.args[2]["instrumental"])
        with self.assertRaises(ValueError):
            music.generate(self.task, "钢琴", instrumental="no")
