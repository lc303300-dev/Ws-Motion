import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from motionforge.importers import video_backgrounds as bg


class VideoPromptTests(unittest.TestCase):
    def test_note_is_added_once(self):
        expected = "海浪拍岸。\n备注：仅生成音效，不生成音乐"
        self.assertEqual(bg.video_prompt("海浪拍岸。"), expected)
        self.assertEqual(bg.video_prompt(expected), expected)
        self.assertEqual(bg.video_prompt("海浪拍岸。\r\n备注-仅生成音效,不生成音乐。"), expected)
        self.assertEqual(bg.video_prompt(expected, sound_effects=False),
                         "海浪拍岸。\n备注：不生成音效，不生成音乐")
        with self.assertRaises(ValueError):
            bg.video_prompt("备注：仅生成音效，不生成音乐")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.plan = {"confirmed": True, "videoBackground": True, "duration": 5, "ratio": "16:9",
                     "audio": {"musicProvided": False, "generateMusic": True, "generateSoundEffects": True},
                     "shots": {"p01": {"mode": "generate", "prompt": "海浪拍岸。"}}}

    def test_final_length_is_checked_before_upload(self):
        self.plan["shots"]["p01"]["prompt"] = "水" * 3400
        path = self.root / "intake.json"
        bg.save_json(path, self.plan)
        with self.assertRaisesRegex(ValueError, "3400"):
            bg.read_approval(path)

    @patch.object(bg, "run_json", return_value={"confirmationRequired": True, "totalMaxCredits": 10})
    def test_quote_and_resume(self, cli):
        folder = self.root / "gfx" / "p01"
        folder.mkdir(parents=True)
        bg.save_json(folder / "gfx.json", {})
        (folder / "bg_pure.png").write_bytes(b"plate")

        def generate():
            return bg.generate(self.plan, folder.parent, self.root, "test", 5, 30, 60)["shots"]["p01"]

        first = generate()
        self.assertEqual(first["status"], "needs-credit")
        args, = [call.args[0] for call in cli.call_args_list if "--prompt" in call.args[0]]
        self.assertTrue(args[args.index("--prompt") + 1].endswith("海浪拍岸。\n备注：仅生成音效，不生成音乐"))
        cli.reset_mock()
        self.assertEqual(generate(), first)
        self.plan["audio"]["generateSoundEffects"] = False
        self.assertEqual(generate()["status"], "fallback")
        self.plan["audio"]["generateSoundEffects"] = True

        # Quotes from before the audio rule must retain their original submission ID.
        path = self.root / "video-backgrounds" / "p01.json"
        state = bg.read_json(path)
        state.pop("audioNote")
        original = json.dumps([bg.MODEL, "16:9", 5, "海浪拍岸。"], ensure_ascii=False)
        state["input"] = hashlib.sha256(b"plate" + original.encode("utf-8")).hexdigest()
        bg.save_json(path, state)
        self.assertEqual(generate(), first)
        cli.assert_not_called()
