import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from motionforge import antigravity as cli


class GeminiTests(unittest.TestCase):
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
