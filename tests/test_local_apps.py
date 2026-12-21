import json
import subprocess
import unittest
from argparse import Namespace
from unittest.mock import patch

from motionforge.studio.local_apps import check_app, ensure_live, live_command


class LocalAppsTest(unittest.TestCase):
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
