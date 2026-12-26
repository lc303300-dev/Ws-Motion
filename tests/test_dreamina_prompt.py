import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from motionforge.__main__ import main
from motionforge.importers import video_backgrounds as bg

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "knowledge/guides/dreamina-courtyard.json"


class DreaminaPromptTests(unittest.TestCase):
    def setUp(self):
        self.prompt = bg.read_json(EXAMPLE)
        self.plan = {
            "confirmed": True, "videoBackground": True, "ratio": "16:9", "duration": 5,
            "audio": {"musicProvided": False, "generateMusic": False, "generateSoundEffects": False},
            "shots": {"p01": {"mode": "generate", "prompt": self.prompt}},
        }
        cache = ROOT / "tasks/_cache"
        cache.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_studio_skill_routes_existing_packs_before_review(self):
        local = ROOT / ".agents/skills/wsmotion-studio/SKILL.md"
        plugin = ROOT / ".agents/plugins/wsmotion/skills/wsmotion-studio/SKILL.md"
        text = local.read_text(encoding="utf-8")
        self.assertEqual(text, plugin.read_text(encoding="utf-8"))
        self.assertEqual(text, (ROOT / "dsh/skills/wsmotion-studio/SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("逐镜提示词", text.split("---", 2)[1])
        self.assertIn("dreamina-guides ad", text.split("## 生成式 AI 提示词")[0])

    @patch.object(bg, "run_json")
    def test_guides_are_current_complete_and_never_submit_ready(self, cli):
        for sections in (["ad"], ["drama", "pickup"], ["ad", "drama", "ad"]):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["dreamina-guides", *sections]), 0)
            names = dict.fromkeys(["prompts", *sections])
            expected = "\n".join(EXAMPLE.with_name(f"dreamina-{name}.md").read_text(
                encoding="utf-8-sig") for name in names)
            self.assertEqual(output.getvalue(), expected + "\n")
            for value in (expected, bg.MarkdownPrompt(expected)):
                with self.assertRaisesRegex(ValueError, "Agent 模板"):
                    bg.video_prompt(value)
        cli.assert_not_called()

    def test_editable_file_matches_preview(self):
        path = self.root / "intake.json"
        self.plan["shots"]["p01"] = {"mode": "generate", "promptFile": "广告.md"}
        bg.save_json(path, self.plan)
        source = self.root / "广告.md"
        source.write_bytes((EXAMPLE.parent / "examples/dreamina-ad.md").read_bytes())
        plan = bg.read_approval(path)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["dreamina-prompt", str(source), "--duration", "6", "--silent"]), 0)
        text = bg.shot_prompt(plan, "p01", 6)
        self.assertEqual(text, output.getvalue().strip())
        self.assertNotIn("# 广告", text)
        self.assertNotIn("音效｜", text)
        self.assertIn("【素材用途】", text)
        self.assertTrue(text.endswith("【声音】\n备注：不生成音效，不生成音乐"))
        with self.assertRaisesRegex(ValueError, "p01.*超出"):
            bg.shot_prompt(plan, "p01", 5)
        source.write_text("【动作】\n她放下杯子。\n音效｜轻响。", encoding="utf-8")
        self.assertIn("她放下杯子", bg.shot_prompt(bg.read_approval(path), "p01"))

    def test_agent_templates_stay_out_of_prompts(self):
        for name in ("prompts", "drama", "ad", "pickup"):
            body = EXAMPLE.with_name(f"dreamina-{name}.md").read_text(encoding="utf-8")
            for prompt in (body, bg.MarkdownPrompt(body)):
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Agent 模板"):
                    bg.video_prompt(prompt)

    def test_reject_ambiguous_and_external_files(self):
        path = self.root / "intake.json"
        for fields in ({"prompt": "正文", "promptFile": "a.md"}, {"promptFile": "../a.md"},
                       {"promptFile": "a.py"}, {"promptFile": str(EXAMPLE.with_suffix(".md"))}):
            self.plan["shots"]["p01"] = {"mode": "generate", **fields}
            bg.save_json(path, self.plan)
            with self.assertRaisesRegex(ValueError, "p01"):
                bg.read_approval(path)

    def test_drama_subtext_survives_sound_changes_and_editing(self):
        source = self.root / "人物.md"
        original = (EXAMPLE.parent / "examples/dreamina-drama.md").read_text(encoding="utf-8")
        self.plan["shots"]["p01"] = {"mode": "generate", "promptFile": source.name}
        self.plan["duration"] = 8
        intake = self.root / "intake.json"
        for motive in ("她巴不得这趟车再慢一点。", "她舍不得这一路的安静。"):
            source.write_text(original.replace("她巴不得这趟车再慢一点。", motive), encoding="utf-8")
            for effects in (True, False):
                self.plan["audio"]["generateSoundEffects"] = effects
                bg.save_json(intake, self.plan)
                text = bg.shot_prompt(bg.read_approval(intake), "p01", 8)
                self.assertEqual(text.count(motive), 1)
                self.assertLess(text.index(motive), text.index("这趟车可真慢。"))
                self.assertLess(text.index("父亲听出了这句抱怨里的挽留"), text.index("那就坐到底。"))
                self.assertIn("这回被他看穿", text)
                self.assertEqual("伞柄触到座椅" in text, effects)

    def test_structured_silent_shot_keeps_emotional_continuity(self):
        shot = dict(intent="他还在为昨天的争执后悔。", opening="两人在门口碰面。",
                    camera="双人中景。", ending="两人一起进门。",
                    beats=[dict(action="她替他留着门。", reaction="他明白她愿意和好。",
                                sound="门轴轻响。")])
        text = bg.video_prompt(shot, sound_effects=False)
        self.assertIn(shot["intent"], text)
        self.assertIn(shot["beats"][0]["reaction"], text)
        self.assertNotIn(shot["beats"][0]["sound"], text)

    def test_five_structure_examples_preview(self):
        cases = [
            ("drama", 8, "镜头三", False),
            ("ad", 6, "切轮组特写", True),
            ("window", 6, "一镜到底", True),
            ("hallway", 12, "一镜到底", False),
            ("tracking", 5, "侧向跟拍", False),
        ]
        for name, duration, cue, timed in cases:
            with self.subTest(name=name):
                source = EXAMPLE.parent / "examples" / f"dreamina-{name}.md"
                output = io.StringIO()
                with redirect_stdout(output), patch.object(bg, "run_json") as cli:
                    self.assertEqual(main(["dreamina-prompt", str(source),
                                           "--duration", str(duration)]), 0)
                cli.assert_not_called()
                body = output.getvalue()
                self.assertIn(cue, body)
                self.assertTrue(body.startswith("【"))
                self.assertEqual(body.count("【声音】"), 1)
                self.assertLess(body.index("【声音】"), body.index("备注："))
                self.assertNotRegex(body, r"\bT[1-5]\b|^# ")
                self.assertEqual(body.count("备注："), 1)
                self.assertEqual(body.splitlines()[-1], "备注：仅生成音效，不生成音乐")
                ranges = [line for line in body.splitlines() if line.startswith("[")]
                self.assertEqual(bool(ranges), timed)
                if timed:
                    self.assertIn(f"–{duration}秒｜", ranges[-1])

    def test_markdown_timing(self):
        for timing in ("[1–2秒]", "[0–1秒]\n[0–3秒]", "[0-2]"):
            with self.assertRaisesRegex(ValueError, "行"):
                bg.video_prompt(bg.MarkdownPrompt(timing + "\n画面停住。"))

    def test_preview(self):
        for silent in (True, False):
            output = io.StringIO()
            args = ["dreamina-prompt", str(EXAMPLE), "--duration", "5"]
            with redirect_stdout(output), patch.object(bg, "run_json") as cli:
                self.assertEqual(main(args + (["--silent"] if silent else [])), 0)
            cli.assert_not_called()
            text = output.getvalue().strip()
            self.assertIn("[1.5–4 秒]", text)
            self.assertIn("水面弹起一颗小水珠", text)
            self.assertEqual("滴答" in text, not silent)
            self.assertEqual(text.count("备注"), 1)
            self.assertTrue(text.endswith("不生成音效，不生成音乐" if silent else "仅生成音效，不生成音乐"))

    def test_untimed(self):
        self.prompt["beats"] = [{"action": "她松手。", "reaction": "他才握紧钥匙。"}]
        text = bg.video_prompt(self.prompt)
        self.assertIn("她松手。 他才握紧钥匙。", text)
        self.assertNotIn("秒]", text)

    def test_invalid_fields_names_and_timings_are_located(self):
        intake = self.root / "intake.json"
        for changes in ({"camera": "   "}, {"cameraa": "固定"}, {"intent": "雾" * 3400},
                        {"beats": []}, {"beats": [{"action": "停住。", "end": True}]},
                        {"beats": [{"action": "抬头。", "end": 2}, {"action": "转身。"}]},
                        {"beats": [{"action": "抬头。", "end": 2}, {"action": "转身。", "end": 2}]}):
            with self.subTest(field=next(iter(changes))):
                self.plan["shots"]["p01"]["prompt"] = self.prompt | changes
                bg.save_json(intake, self.plan)
                with self.assertRaisesRegex(ValueError, "p01"):
                    bg.read_approval(intake)

    @patch.object(bg, "run_json")
    def test_late_page_overrun_stops_all_uploads(self, cli):
        self.plan["duration"] = 8
        self.plan["shots"]["p02"] = self.plan["shots"]["p01"]
        self.plan["shots"]["p01"] = {"mode": "generate", "prompt": "浪花拍岸。"}
        with self.assertRaisesRegex(ValueError, "p02.*第 3 拍"):
            bg.generate(self.plan, self.root, self.root, "preview", 4, 30, 60)
        cli.assert_not_called()

    @patch.object(bg, "run_json", return_value={"confirmationRequired": True, "totalMaxCredits": 101})
    @patch.object(bg.APISettings, "dreamina_command", side_effect=lambda args, **kw: (["cli", *args], "test-key"))
    def test_compiled_prompt_is_submitted_and_resumable(self, command, cli):
        intake = self.root / "intake.json"
        self.plan["shots"]["p01"]["lastFrame"] = "end.jpg"
        bg.save_json(intake, self.plan)
        plan = bg.read_approval(intake)
        folder = self.root / "p01"
        folder.mkdir()
        bg.save_json(folder / "gfx.json", {})
        (folder / "bg_pure.png").write_bytes(b"plate")
        (folder / "end.jpg").write_bytes(b"end")

        def generate():
            return bg.generate(plan, self.root, self.root, "test", 5, 30, 60)["shots"]["p01"]

        first = generate()
        self.assertEqual(first["status"], "needs-credit")
        args, = [call.args[0] for call in cli.call_args_list if "--prompt" in call.args[0]]
        text = args[args.index("--prompt") + 1]
        self.assertIn("为首帧。", text)
        self.assertIn("为尾帧。\n", text)
        self.assertTrue(text.endswith(bg.video_prompt(self.prompt, sound_effects=False, duration=5)))
        self.assertEqual(args[args.index("--model") + 1], "seedance_2.6_flash")
        self.assertEqual(args[args.index("--resolution") + 1], "720p")
        cli.reset_mock()
        self.assertEqual(generate(), first)
        plan["shots"]["p01"]["prompt"]["camera"] = "改为固定机位。"
        self.assertEqual(generate()["status"], "fallback")
        cli.assert_not_called()

    def test_director_guide_stays_lean_and_visual(self):
        prompts = EXAMPLE.with_name("dreamina-prompts.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(prompts), 2800)
        self.assertIn("正向描写优先", prompts)
        for token in ("m2v", "first_last_frame", "t2v", "备注：仅生成音效，不生成音乐"):
            self.assertIn(token, prompts)
        self.assertNotRegex(prompts, r"T1[–-]T5")
