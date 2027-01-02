import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from argparse import Namespace
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from plugins.wsmj.controller import mj_status
from motionforge.studio.local_apps import check_app, ensure_live, live_command


class LocalAppsTest(unittest.TestCase):
    def test_mj_pause_blocks_network_without_disabling_plugin(self):
        from plugins.wsmj import controller
        home = self.apps / "mj"
        (home / ".local").mkdir(parents=True)
        (home / "enabled").touch()
        (home / ".local/network-paused").touch()
        with patch.object(controller, "HOME", home), patch.object(controller, "current", return_value=True), \
                patch.object(controller, "mj_status") as probe, patch.object(controller.subprocess, "run") as run:
            if os.name == "nt":
                self.assertEqual(controller.manage("start")["status"], "已暂停")
            for op in ("run", "call", "mcp", "prepare"):
                with self.assertRaisesRegex(ValueError, "已暂停"):
                    controller.execute(op, ["--upload"])
            self.assertTrue(controller.authorized())
            probe.assert_not_called()
            run.assert_not_called()

    def test_concurrent_settings_and_story_checks_share_one_probe_and_disable_wins(self):
        started, waiting, release = Event(), Event(), Event()

        def probe():
            started.set()
            self.assertTrue(release.wait(5))
            return "已就绪", "ok"

        class Observed(Future):
            def result(self, *args, **kwargs):
                waiting.set()
                return super().result(*args, **kwargs)

        with patch("motionforge.studio.local_apps.Future", Observed), \
                patch("motionforge.studio.local_apps.codex_status", side_effect=probe) as status, \
                ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(check_app, "codex", action="enable")
            try:
                self.assertTrue(started.wait(2))
                second = pool.submit(check_app, "codex")
                self.assertTrue(waiting.wait(2))
                disabled = pool.submit(check_app, "codex", action="disable").result(timeout=2)
                self.assertFalse(disabled["enabled"])
            finally:
                release.set()
            self.assertEqual(first.result(), disabled)
            self.assertEqual(second.result(), disabled)
            status.assert_called_once()
            self.assertEqual(check_app("codex", action="enable")["status"], "已就绪")
            self.assertEqual(status.call_count, 2)

    def test_codex_batch_check_is_explicit_isolated_and_never_generates(self):
        from motionforge.studio import codex_images as cli

        exe = self.apps / "codex.exe"
        exe.touch()
        with patch.object(cli.codex_queue, "executable") as find, \
                patch.object(cli.codex_queue, "CodexQueue") as client, \
                patch("motionforge.studio.api_settings.APISettings.catalog",
                      return_value={"policy": {"image":"default_agent_builtin"}}), \
                patch.object(cli.subprocess, "run") as login, patch.object(cli.subprocess, "Popen") as launch, \
                patch.dict(os.environ, OPENAI_API_KEY="never-forward", CODEX_THREAD_ID="private"):
            self.assertFalse(check_app("codex")["enabled"])
            with self.assertRaisesRegex(cli.ImageError,"AI 服务 → CLI"):
                cli.preflight()
            find.assert_not_called()
            find.return_value = None
            missing = check_app("codex",action="enable")
            self.assertEqual((missing["enabled"],missing["status"]),(True,"未安装"))
            login.assert_not_called()
            find.return_value = str(exe)
            login.return_value = Namespace(returncode=0,stdout="",stderr="Logged in using an API key secret")
            signed_out = check_app("codex")
            self.assertEqual(signed_out["status"],"未登录")
            self.assertNotIn("secret",str(signed_out))
            client.assert_not_called()
            login.return_value.stderr = "Logged in using ChatGPT"
            client.return_value.models.return_value = []
            self.assertEqual(check_app("codex")["status"],"未就绪")
            client.return_value.models.return_value = [
                dict(model="test-light",inputModalities=["image","text"],
                     supportedReasoningEfforts=[dict(reasoningEffort="low")])]
            ready = check_app("codex")
            self.assertEqual(ready["status"],"已就绪")
            self.assertIn("test-light", ready["detail"])
            self.assertIn(str(cli.PARALLEL), ready["detail"])
            env = login.call_args.kwargs["env"]
            self.assertNotIn("OPENAI_API_KEY",env)
            self.assertNotIn("CODEX_THREAD_ID",env)
            self.assertEqual(client.call_args.kwargs["model_probe"],(str(exe),env))
            self.assertTrue(all(c.args[0]==[str(exe),"login","status"] for c in login.call_args_list))
            self.assertEqual(client.return_value.close.call_count,2)
            self.assertFalse(check_app("codex",action="disable")["enabled"])
            launch.assert_not_called()

    def test_music_cli_priority(self):
        from motionforge.studio import local_apps

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "WsMotion"
            entry = "Scripts/wsmusic.exe" if os.name == "nt" else "bin/wsmusic"
            with patch.object(local_apps, "__file__", repo / "motionforge/studio/local_apps.py"), \
                    patch.object(local_apps.shutil, "which", return_value="on-path"):
                self.assertEqual(local_apps.music_cli(), "on-path")
                for base in (repo.parent, repo):
                    cli = base / "WsMusic/.venv" / entry
                    cli.parent.mkdir(parents=True)
                    cli.touch()
                    self.assertEqual(local_apps.music_cli(), cli)

    def setUp(self):
        cache = Path(__file__).resolve().parents[1] / "tasks/_cache"
        cache.mkdir(parents=True, exist_ok=True)
        self.apps = Path(self.enterContext(tempfile.TemporaryDirectory(dir=cache)))
        self.enterContext(patch("motionforge.studio.local_apps.APP_DIR", self.apps))
        for name in ("blender", "ableton"):
            (self.apps / name).touch()

    def test_fast_requires_separate_grant(self):
        from motionforge.studio.local_apps import app_permissions
        name = "wsmj-fast"
        self.assertFalse(app_permissions()[name])
        self.assertEqual(check_app(name)["status"], "仅 Relax")
        self.assertTrue(check_app(name, action="enable")["enabled"])
        self.assertTrue(app_permissions()[name])
        self.assertTrue(check_app(name)["enabled"])
        self.assertFalse(check_app(name, action="disable")["enabled"])
        self.assertFalse(app_permissions()[name])

    @patch("motionforge.studio.local_apps.subprocess.run")
    def test_switch_blocks_agent_and_status(self, run):
        from motionforge.blender.bridge import doctor
        for name in ("blender", "ableton"):
            self.assertFalse(check_app(name, action="disable")["enabled"])
            self.assertFalse(check_app(name, start=True)["enabled"])
        for call in (doctor, ensure_live, lambda: live_command(Namespace(operation="status", options=[]))):
            with self.assertRaisesRegex(ValueError, "允许 Agent"):
                call()
        run.assert_not_called()
        with patch("motionforge.studio.local_apps.blender_status", return_value=("可调用", "ok")):
            self.assertTrue(check_app("blender", action="enable")["enabled"])
            self.assertTrue(check_app("blender")["enabled"])

    @unittest.skipUnless(os.name == "nt", "Windows tray installer")
    def test_mj_installation_preserves_private_data_and_failed_update(self):
        from plugins.wsmj import install

        cache = Path(__file__).resolve().parents[1] / "tasks/_cache"
        cache.mkdir(parents=True, exist_ok=True)
        temp = self.enterContext(tempfile.TemporaryDirectory(dir=cache))
        home = Path(temp) / "插件"
        self.enterContext(patch.object(install, "HOME", home))

        def prepare(stage):
            for folder in (*install.FILES, "releases", "vendor", ".local"):
                (stage / folder).mkdir(parents=True)
            for file in ("bun.exe", "bunfig.toml", "tsconfig.json", install.TRAY):
                (stage / file).touch()

        with patch.object(install, "prepare", side_effect=prepare):
            install.configure(True)
            receipt = home / ".local/receipt"
            receipt.write_text("回执", encoding="utf-8")
            install.configure(True)
            self.assertEqual(receipt.read_text(encoding="utf-8"), "回执")
        with patch.object(install, "prepare", side_effect=ValueError("bad download")):
            with self.assertRaises(ValueError):
                install.configure(True)
            self.assertTrue((home / install.TRAY).exists())
            self.assertTrue((home / "enabled").exists())
            install.configure(False)
            self.assertFalse((home / "enabled").exists())
            self.assertEqual(receipt.read_text(encoding="utf-8"), "回执")

    @patch("plugins.wsmj.controller.subprocess.run")
    @patch("pathlib.Path.is_file", return_value=True)
    def test_mj_status_is_offline_and_private(self, exists, run):
        self.enterContext(patch("plugins.wsmj.controller.authorized", return_value=True))
        for code, output, expected in [
            (1, "running=False desktop=0 ready=False", "已就绪"),
            (0, "running=True visible=0 ready=True", "已连接"),
            (0, "running=True ready=False", "等待连接"),
            (1, "running=True ready=True", "检测失败"),
            (0, "private", "检测失败"),
        ]:
            run.reset_mock()
            run.return_value = subprocess.CompletedProcess([], code, output, "private")
            result = mj_status()
            self.assertEqual(result[0], expected)
            self.assertNotIn("private", str(result))
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][1:], ["--status"])
        exists.return_value = False
        run.reset_mock()
        self.assertEqual(mj_status(start=True)[0], "未找到")
        run.assert_not_called()

    @patch("pathlib.Path.is_file", return_value=True)
    @patch("plugins.wsmj.controller.subprocess.run")
    def test_mj_start_rechecks_endpoint(self, run, exists):
        self.enterContext(patch("plugins.wsmj.controller.authorized", return_value=True))
        run.side_effect = [
            subprocess.CompletedProcess([], 0),
            subprocess.CompletedProcess([], 0, "running=True ready=True"),
            subprocess.CompletedProcess([], 4),
            subprocess.CompletedProcess([], 5),
            subprocess.TimeoutExpired("tray", 45),
        ]
        self.assertEqual(mj_status(start=True)[0], "已连接")
        self.assertEqual([c.args[0][1] for c in run.call_args_list], ["--ensure", "--status"])
        for expected in ("端口占用", "连接超时"):
            self.assertEqual(mj_status(start=True)[0], expected)
        with patch("plugins.wsmj.controller.manage", side_effect=subprocess.TimeoutExpired("tray", 45)):
            self.assertEqual(check_app("wsmj", start=True)["status"], "检测超时")

    @patch("plugins.wsmj.controller.subprocess.run")
    @patch("plugins.wsmj.controller.configure")
    @patch("pathlib.Path.is_file", return_value=False)
    def test_disabled_mj_never_installs_or_starts(self, exists, configure, run):
        self.enterContext(patch("plugins.wsmj.controller.HOME", self.apps / "mj"))
        self.assertEqual(mj_status(start=True)[0], "未启用")
        for start in (False, True):
            self.assertIn(check_app("wsmj", start=start)["status"], ("未启用", "不支持"))
        configure.assert_not_called()
        run.assert_not_called()

    def test_missing_mj_does_not_affect_live(self):
        with patch.dict("sys.modules", {"plugins.wsmj.controller": None}), patch(
            "motionforge.studio.local_apps.live_status", return_value=("已连接", "ok")
        ):
            self.assertEqual(check_app("wsmj")["status"], "未安装")
            self.assertEqual(check_app("ableton")["status"], "已连接")

    @patch("motionforge.blender.bridge.doctor")
    def test_blender_requires_runtime(self, doctor):
        doctor.return_value = {"version": "5.3.1", "executable": "blender"}
        self.assertEqual(check_app("blender")["status"], "可调用")
        doctor.side_effect = subprocess.TimeoutExpired("blender", 90)
        self.assertEqual(check_app("blender")["status"], "检测超时")
        doctor.side_effect = ValueError("Blender 自检失败 private logs")
        self.assertNotIn("private", str(check_app("blender")))

    @patch("motionforge.studio.local_apps.shutil.which", return_value="wsmusic")
    @patch("motionforge.studio.local_apps.subprocess.run")
    def test_live_requires_verified_reply(self, run, which):
        for version, protocol, expected in [
            ([12, 4, 17], 2, "已连接"), ([11, 3], 2, "版本不兼容"),
            ([12, 4], 1, "版本不兼容"), ([], 2, "检测失败"),
        ]:
            reply = json.dumps(dict(version=version, protocol=protocol, tracks=["private"]))
            run.return_value = subprocess.CompletedProcess([], 0, reply)
            result = check_app("ableton")
            self.assertEqual(result["status"], expected)
            self.assertNotIn("private", str(result))
            self.assertEqual(run.call_args.args[0][1:], ["live", "status"])
        run.return_value = subprocess.CompletedProcess([], 1, "", "no verified response")
        with patch("motionforge.studio.local_apps.os") as system:
            system.name = "posix"
            self.assertEqual(check_app("ableton")["status"], "未连接")

    @patch("motionforge.studio.local_apps.subprocess.Popen")
    @patch("motionforge.studio.local_apps.live_status")
    def test_reuse_without_launch(self, status, popen):
        status.return_value = ("已连接", "ok")
        self.assertEqual(ensure_live(), ("已连接", "ok"))
        popen.assert_not_called()

    @patch("motionforge.studio.local_apps.music_cli", return_value="wsmusic")
    @patch("motionforge.studio.local_apps.ensure_live")
    @patch("motionforge.studio.local_apps.subprocess.run")
    def test_offline_and_failure_never_start_production(self, run, ensure, cli):
        for op in ("plan", "status", "stop"):
            live_command(Namespace(operation=op, options=[]))
        ensure.assert_not_called()
        run.reset_mock()
        ensure.return_value = ("连接超时", "timeout")
        with self.assertRaises(RuntimeError):
            live_command(Namespace(operation="build", options=[]))
        run.assert_not_called()
        ensure.return_value = ("已连接", "ok")
        live_command(Namespace(operation="inspect", options=["0"]))
        run.assert_called_once_with(["wsmusic", "live", "inspect", "0"], encoding="utf-8")
