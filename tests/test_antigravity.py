import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from motionforge import antigravity as cli


class GeminiTests(unittest.TestCase):
    def test_cli_model_selection(self):
        from motionforge.studio import codex_images as images
        apps = cli.local_apps
        rows = [dict(model=name, inputModalities=inputs,
                     supportedReasoningEfforts=[dict(reasoningEffort="low")])
                for name, inputs in [("mini", ["text", "image"]), ("chosen", ["text", "image"]),
                                     ("text", ["text"])]]
        with tempfile.TemporaryDirectory() as folder, patch.object(apps, "APP_DIR", Path(folder)), \
                patch.object(images, "model_catalog", return_value=("codex", rows, "test")) as catalog, \
                patch.object(cli.shutil, "which", return_value="agy.exe"), patch.object(subprocess, "run") as run:
            with self.assertRaises(ValueError):
                apps.cli_models("codex")
            catalog.assert_not_called()
            for name in ("codex", "antigravity"):
                (apps.APP_DIR / name).touch()
            apps.cli_models("codex", "chosen")
            self.assertEqual(apps.cli_models("codex")["model"], "chosen")
            self.assertEqual(images.preflight().model, "chosen")
            apps.cli_models("codex", "text")
            with self.assertRaises(images.ImageError):
                images.preflight()
            apps.cli_models("codex", "")
            self.assertEqual(images.preflight().model, "mini")
            run.return_value = subprocess.CompletedProcess([], 0, "gemini-light\tGemini Light\nother\tOther")
            with self.assertRaises(ValueError):
                apps.cli_models("antigravity", "other")
            apps.cli_models("antigravity", "gemini-light")
            cli.invoke(prompt="问题")
            self.assertIn("gemini-light", run.call_args.args[0])
            self.assertEqual(apps.cli_model("codex"), "")

    @unittest.skipUnless(cli.os.name == "nt", "Windows login console")
    def test_login_only_on_explicit_enable_and_once(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(cli.local_apps, "APP_DIR", Path(folder)), \
                patch.object(cli, "_login_process", None), patch.object(cli.shutil, "which", return_value="agy.exe"), \
                patch.object(subprocess, "run") as run, patch.object(subprocess, "Popen") as launch:
            check = cli.local_apps.check_app
            run.return_value = subprocess.CompletedProcess([], 1, "", "Network failure")
            self.assertEqual(check("antigravity", action="enable")["status"], "未就绪")
            run.return_value.stderr = "Error: Please sign in to view available models."
            self.assertEqual(check("antigravity")["status"], "未登录")
            launch.assert_not_called()
            launch.return_value.poll.return_value = None
            for _ in range(2):
                self.assertEqual(check("antigravity", action="enable")["status"], "等待登录")
            launch.assert_called_once()
            self.assertEqual(launch.call_args.kwargs["creationflags"], subprocess.CREATE_NEW_CONSOLE)
            run.return_value = subprocess.CompletedProcess([], 0, "gemini-test")
            self.assertEqual(check("antigravity", action="enable")["status"], "已就绪")
            launch.assert_called_once()

    def test_switch_and_requests(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(cli.local_apps, "APP_DIR", Path(folder)), \
                patch.object(cli.shutil, "which") as find, patch.object(cli.subprocess, "run") as run:
            check = cli.local_apps.check_app
            self.assertFalse(check("antigravity")["enabled"])
            with self.assertRaises(ValueError):
                cli.invoke("gemini-test", "问题")
            find.assert_not_called()
            find.return_value = None
            self.assertEqual(check("antigravity", action="enable")["status"], "未安装")
            find.return_value = "agy.exe"
            run.return_value = subprocess.CompletedProcess([], 0, "gemini-test")
            self.assertEqual(check("antigravity")["status"], "已就绪")
            self.assertEqual(run.call_args.args[0][1:], ["models"])
            run.return_value.stdout = "答案"
            self.assertEqual(cli.invoke("gemini-test", "问题"), "答案")
            self.assertEqual(run.call_args.args[0][1:], ["--mode", "plan", "--model", "gemini-test", "-p", "问题"])
            run.return_value.returncode = 1
            self.assertEqual(check("antigravity")["status"], "未就绪")
            self.assertFalse(check("antigravity", action="disable")["enabled"])
            self.assertFalse(cli.local_apps.app_permissions()["antigravity"])
