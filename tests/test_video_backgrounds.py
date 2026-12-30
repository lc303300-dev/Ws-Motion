import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from motionforge.importers import video_backgrounds as bg


def command_args(args=(), *, expected=None):
    return ["dreamina-canvas", "--non-interactive", "--profile", "work", *args], "work-key"


class VideoPromptTests(unittest.TestCase):
    def test_pending_generation_never_changes_project(self):
        for status in ("needs-credit", "fallback", "generated", None):
            entry = {"status": status, "submitId": "original"} if status else {}
            output = {"shots": {"p01": entry}}
            bg.apply_backgrounds(self.plan, output, self.root, 5)
            result = output["shots"]["p01"]
            self.assertEqual(result["applied"], "unchanged")
            self.assertEqual(result["status"], status if status in ("needs-credit", "fallback") else "blocked")
            if status:
                self.assertEqual(result["submitId"], "original")
            self.assertFalse((self.root / "p01").exists())

    @patch.object(bg.Project, "model_validate")
    def test_explicit_camera_only(self, validate):
        folder = self.root / "p01"
        folder.mkdir()
        path = folder / "spec.json"
        main = {"width": 100, "height": 100, "layers": [{"id": "bg", "type": "image"}]}
        bg.save_json(path, {"compositions": {"main": main}, "assets": {}})
        for mode in ("static", "camera", "generate"):
            output = {"shots": {}}
            if mode == "generate":
                source = self.root / "source.mp4"
                source.write_bytes(b"video")
                output["shots"]["p01"] = {"status": "generated", "file": str(source)}
            bg.apply_backgrounds({"shots": {"p01": {"mode": mode}}}, output, self.root, 5)
            layer = bg.read_json(path)["compositions"]["main"]["layers"][0]
            self.assertEqual(output["shots"]["p01"]["applied"], "video" if mode == "generate" else mode)
            if mode == "generate":
                self.assertEqual(layer["type"], "video")
            else:
                self.assertEqual("transform" in layer, mode == "camera")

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

    @patch.object(bg, "check_video")
    @patch.object(bg, "smooth_resource", return_value="derived")
    @patch.object(bg, "download_video")
    def test_slow_motion_requires_separate_interpolation_opt_in(self, download, smooth, check):
        folder = self.root / "gfx" / "p01"
        folder.mkdir(parents=True)
        bg.save_json(folder / "gfx.json", {})
        (folder / "bg_pure.png").write_bytes(b"plate")
        cache = self.root / "video-backgrounds"
        cache.mkdir()
        bg.save_json(cache / "canvas.json", {})
        shot = self.plan["shots"]["p01"]
        shot["slowMotion"] = True
        prompt = bg.shot_prompt(self.plan, "p01", 5)
        key = json.dumps([bg.MODEL, "16:9", 5, prompt], ensure_ascii=False)
        bg.save_json(cache / "p01.json", {"input": hashlib.sha256(b"plate" + key.encode()).hexdigest(),
                                        "submissionStarted": True, "submitId": "job", "resourceId": "original"})
        download.side_effect = lambda cli, project, resource, path: path.write_bytes(resource.encode())

        def generate():
            result = bg.generate(self.plan, folder.parent, self.root, "test", 5, 30, 60)
            return Path(result["shots"]["p01"]["file"]).read_bytes()

        self.assertEqual(generate(), b"original")
        smooth.assert_not_called()
        shot["interpolate60"] = True
        self.assertEqual(generate(), b"derived")
        shot["interpolate60"] = False
        self.assertEqual(generate(), b"original")
        smooth.assert_called_once()
        self.assertEqual(download.call_count, 2)

    def test_final_length_is_checked_before_upload(self):
        self.plan["shots"]["p01"]["prompt"] = "水" * 3400
        path = self.root / "intake.json"
        bg.save_json(path, self.plan)
        with self.assertRaisesRegex(ValueError, "3400"):
            bg.read_approval(path)

    def test_credit_limit_covers_whole_batch(self):
        items = [{"page": "p01", "minimumCreditCeiling": 75},
                 {"page": "p02", "minimumCreditCeiling": 25}]
        self.assertEqual(bg.batch_limits(items), {"p01": 75, "p02": 25})
        for price in (26, None, -1, True):
            items[1]["minimumCreditCeiling"] = price
            self.assertEqual(bg.batch_limits(items), {})

    def test_free_smoothing_uses_new_resource_and_recovers_without_resubmission(self):
        state = {"projectId": "project", "videoNodeId": "node", "resourceId": "original"}
        path = self.root / "state.json"
        source = {"resourceId": "original", "video": {"effectiveFps": 24}}
        node = {"nodeId": "node", "status": "success", "resources": [source]}
        result = "00000000-0000-0000-0000-000000000001"
        done = {"state": "succeeded", "resources": [{"resourceId": result}]}
        cli = Mock(side_effect=[{"nodes": [{"node": node}]}, {}, done, done])
        self.assertEqual(bg.smooth_resource(cli, state, path, 100), result)
        args = cli.call_args_list[1].args
        self.assertEqual(args[:3], ("node", "interpolate", "video"))
        self.assertEqual(args[args.index("--fps")+1], "60")
        self.assertNotIn("--credit-ceiling", args)
        self.assertEqual(bg.smooth_resource(cli, bg.read_json(path), path, 100), result)
        self.assertEqual(cli.call_args_list[-1].args[2], state["smoothSubmitId"])

    def test_skip_interpolation_at_sixty(self):
        state = {"projectId": "project", "videoNodeId": "node", "resourceId": "original"}
        source = {"resourceId": "original", "video": {"effectiveFps": 60}}
        node = {"nodeId": "node", "status": "success", "resources": [source]}
        cli = Mock(return_value={"nodes": [{"node": node}]})
        self.assertEqual(bg.smooth_resource(cli, state, self.root / "state.json", 100), "original")
        cli.assert_called_once()

    @patch.object(bg, "run_json", return_value={"confirmationRequired": False, "totalMaxCredits": 101})
    @patch.object(bg.APISettings, "dreamina_command", side_effect=command_args)
    def test_quote_and_resume(self, command, cli):
        folder = self.root / "gfx" / "p01"
        folder.mkdir(parents=True)
        bg.save_json(folder / "gfx.json", {})
        (folder / "bg_pure.png").write_bytes(b"plate")

        def generate():
            return bg.generate(self.plan, folder.parent, self.root, "test", 5, 30, 60)["shots"]["p01"]

        first = generate()
        self.assertEqual(first["status"], "needs-credit")
        self.assertEqual(bg.read_json(self.root / "video-backgrounds" / "canvas.json")["accountKey"], "work-key")
        self.assertTrue(all(call.kwargs["expected"] == "work-key" for call in command.call_args_list[1:]))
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

    @patch.object(bg.Project, "model_validate")
    def test_clears_auto_camera_and_preserves_custom_transform(self, validate):
        folder = self.root / "p01"
        folder.mkdir()
        path = folder / "spec.json"
        main = {"width": 100, "height": 100, "layers": [{"id": "bg", "type": "image"}]}
        bg.save_json(path, {"compositions": {"main": main}, "assets": {}})
        # Write auto camera transform first
        output = {"shots": {}}
        bg.apply_backgrounds({"shots": {"p01": {"mode": "camera", "zoom": 1.05}}}, output, self.root, 5)
        self.assertIn("transform", bg.read_json(path)["compositions"]["main"]["layers"][0])
        # Successful generate clears legacy auto-camera transform
        source = self.root / "ok.mp4"
        source.write_bytes(b"video")
        output = {"shots": {"p01": {"status": "generated", "file": str(source)}}}
        bg.apply_backgrounds({"shots": {"p01": {"mode": "generate"}}}, output, self.root, 5)
        self.assertNotIn("transform", bg.read_json(path)["compositions"]["main"]["layers"][0])
        self.assertTrue(output["shots"]["p01"]["clearedAutoCamera"])
        # Switching from auto-camera to static also clears it
        output = {"shots": {}}
        bg.apply_backgrounds({"shots": {"p01": {"mode": "camera"}}}, output, self.root, 5)
        output = {"shots": {}}
        bg.apply_backgrounds({"shots": {"p01": {"mode": "static"}}}, output, self.root, 5)
        self.assertNotIn("transform", bg.read_json(path)["compositions"]["main"]["layers"][0])
        self.assertTrue(output["shots"]["p01"]["clearedAutoCamera"])
        # Hand-tuned transform is preserved with a warning
        custom = {"anchor": [10, 20], "rotation": 5}
        spec = bg.read_json(path)
        spec["compositions"]["main"]["layers"][0]["transform"] = custom
        bg.save_json(path, spec)
        output = {"shots": {"p01": {"status": "generated", "file": str(source)}}}
        bg.apply_backgrounds({"shots": {"p01": {"mode": "generate"}}}, output, self.root, 5)
        self.assertEqual(bg.read_json(path)["compositions"]["main"]["layers"][0]["transform"], custom)
        self.assertIn("transformWarning", output["shots"]["p01"])

    @patch.object(bg.Project, "model_validate")
    def test_missing_footage_does_not_abort_batch(self, validate):
        for page in ("p01", "p02"):
            folder = self.root / page
            folder.mkdir()
            main = {"width": 100, "height": 100, "layers": [{"id": "bg", "type": "image"}]}
            bg.save_json(folder / "spec.json", {"compositions": {"main": main}, "assets": {}})
        good = self.root / "p02.mp4"
        good.write_bytes(b"video")
        output = {"shots": {
            "p01": {"status": "generated", "file": str(self.root / "gone.mp4"), "submitId": "s1"},
            "p02": {"status": "generated", "file": str(good), "submitId": "s2"},
        }}
        plan = {"shots": {"p01": {"mode": "generate"}, "p02": {"mode": "generate"}}}
        bg.apply_backgrounds(plan, output, self.root, 5)
        self.assertEqual(output["shots"]["p01"]["status"], "blocked")
        self.assertEqual(output["shots"]["p01"]["applied"], "unchanged")
        self.assertEqual(output["shots"]["p02"]["applied"], "video")

    @patch.object(bg.APISettings, "dreamina_command", side_effect=command_args)
    def test_node_run_error_is_persisted_for_retry(self, command):
        folder = self.root / "gfx" / "p01"
        folder.mkdir(parents=True)
        bg.save_json(folder / "gfx.json", {})
        (folder / "bg_pure.png").write_bytes(b"plate")
        cache = self.root / "video-backgrounds"
        cache.mkdir()
        bg.save_json(cache / "canvas.json", {})
        prompt = bg.shot_prompt(self.plan, "p01", 5)
        key = json.dumps([bg.MODEL, "16:9", 5, prompt], ensure_ascii=False)
        state_path = cache / "p01.json"
        bg.save_json(state_path, {
            "projectId": "proj", "videoNodeId": "node_1", "submitId": "sub_1",
            "input": hashlib.sha256(b"plate" + key.encode()).hexdigest(),
            "audioNote": prompt.rsplit("\n", 1)[-1],
            "creditPending": True, "minimumCreditCeiling": 20, "confirmationRequired": False,
        })

        def fake_run(args, deadline):
            if args[4:6] == ["node", "run"]:
                raise bg.BackgroundError("auth_unavailable")
            raise AssertionError(f"unexpected call: {args}")

        command.side_effect = bg.SettingsError("已切换账号")
        with patch.object(bg, "run_json") as blocked:
            stopped = bg.generate(self.plan, folder.parent, self.root, "test", 5, 30, 60)["shots"]["p01"]
        self.assertEqual(stopped["reason"], "已切换账号")
        blocked.assert_not_called()
        self.assertTrue(bg.read_json(state_path)["creditPending"])
        self.assertNotIn("submissionStarted", bg.read_json(state_path))
        command.side_effect = command_args
        with patch.object(bg, "run_json", side_effect=fake_run):
            first = bg.generate(self.plan, folder.parent, self.root, "test", 5, 30, 60)["shots"]["p01"]
        self.assertEqual(first["status"], "fallback")
        self.assertEqual(first["reason"], "auth_unavailable")
        self.assertEqual(bg.read_json(state_path)["submitError"], "auth_unavailable")

        with patch.object(bg, "run_json", side_effect=AssertionError("should not wait after submitError")):
            second = bg.generate(self.plan, folder.parent, self.root, "test", 5, 30, 60)["shots"]["p01"]
        self.assertEqual(second["status"], "fallback")
        self.assertEqual(second["reason"], "auth_unavailable")

    @patch.object(bg, "run_json", return_value={"confirmationRequired": False, "totalMaxCredits": 20})
    @patch.object(bg.APISettings, "dreamina_command", side_effect=command_args)
    def test_batch_fallback_blocks_without_asking_for_credits(self, command, cli):
        p01 = self.root / "gfx" / "p01"
        p01.mkdir(parents=True)
        bg.save_json(p01 / "gfx.json", {})
        (p01 / "bg_pure.png").write_bytes(b"plate")
        p02 = self.root / "gfx" / "p02"
        p02.mkdir(parents=True)
        bg.save_json(p02 / "gfx.json", {"mode": "single_layer_fallback"})
        plan = {**self.plan, "shots": {
            "p01": {"mode": "generate", "prompt": "海浪拍岸。"},
            "p02": {"mode": "generate", "prompt": "树叶摇动。"},
        }}
        result = bg.generate(plan, p01.parent, self.root, "test", 5, 30, 60)["shots"]
        self.assertEqual(result["p01"]["status"], "blocked")
        self.assertEqual(result["p01"]["reasonCode"], "batch-blocked")
        self.assertEqual(result["p01"]["minimumCreditCeiling"], 20)
        self.assertFalse(any("run" in call.args[0] for call in cli.call_args_list))
        self.assertEqual(result["p01"]["batchBlockedBy"], ["p02"])
        self.assertEqual(result["p02"]["status"], "fallback")

    @patch.object(bg, "run_json", return_value={"confirmationRequired": False, "totalMaxCredits": 101})
    @patch.object(bg.APISettings, "dreamina_command", side_effect=command_args)
    def test_m2v_generation_mode_and_validation(self, command, cli):
        path = self.root / "intake.json"
        self.plan["shots"]["p01"]["generationMode"] = "invalid_mode"
        bg.save_json(path, self.plan)
        with self.assertRaisesRegex(ValueError, "generationMode"):
            bg.read_approval(path)
        self.plan["shots"]["p01"]["generationMode"] = "m2v"
        bg.save_json(path, self.plan)
        plan = bg.read_approval(path)
        folder = self.root / "gfx" / "p01"
        folder.mkdir(parents=True)
        bg.save_json(folder / "gfx.json", {})
        (folder / "bg_pure.png").write_bytes(b"plate")
        first = bg.generate(plan, folder.parent, self.root, "test", 5, 30, 60)["shots"]["p01"]
        self.assertEqual(first["status"], "needs-credit")
        args, = [call.args[0] for call in cli.call_args_list if "--prompt" in call.args[0]]
        self.assertEqual(args[args.index("--mode") + 1], "m2v")
        prompt_text = args[args.index("--prompt") + 1]
        self.assertIn("参考 {{node:", prompt_text)
        self.assertNotIn("为首帧。", prompt_text)
        self.assertTrue(prompt_text.endswith("备注：仅生成音效，不生成音乐"))
        cli.reset_mock()
        plan["shots"]["p01"]["generationMode"] = "first_last_frame"
        self.assertEqual(bg.generate(plan, folder.parent, self.root, "test", 5, 30, 60)["shots"]["p01"]["status"],
                         "fallback")
        cli.assert_not_called()
