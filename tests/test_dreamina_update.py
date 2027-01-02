import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from motionforge.studio import dreamina_update as updater


class CreativeInstallTests(unittest.TestCase):
    def test_update_checks_actual_guidance_and_camera_without_a_project(self):
        with patch("motionforge.workspace.read_spec", side_effect=AssertionError("project access")), \
                patch("motionforge.studio.camera_analysis.report", side_effect=AssertionError("media scan")), \
                patch("socket.socket.connect", side_effect=AssertionError("network")):
            audit = updater.verify_creative_install()
        self.assertTrue(audit["ok"])
        self.assertGreaterEqual(audit["decisions"], 66)
        self.assertGreaterEqual(audit["camera"]["cases"], 81)

    def test_incomplete_update_is_not_reported_as_ready(self):
        with patch("motionforge.workspace.creative_advice", return_value={"data":None, "unavailable":True}):
            with self.assertRaisesRegex(ValueError, "入口不完整"):
                updater.verify_creative_install()


@unittest.skipUnless(os.name == "nt", "Windows CLI")
class UpdateTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(updater, "TOOLS", root))
        self.fetch = self.enterContext(patch.object(updater, "urlopen"))
        self.verify = self.enterContext(patch.object(updater, "verify"))
        self.git = self.enterContext(patch.object(updater.subprocess, "run"))
        self.git.return_value.stdout = "first"
        self.cli = str(root / "original.exe")
        self.path = root / "2.0.0" / updater.NAME
        self.fetch.side_effect = [
            io.BytesIO(b'{"version":"2.0.0"}'),
            io.BytesIO(f"$DefaultDownloadBase = '{updater.BASE}/2_0_0_123'".encode()),
            io.BytesIO(b"binary"),
            OSError("offline"),
        ]

    def test_pull_refreshes_and_offline_keeps_verified_binary(self):
        self.assertEqual(updater.latest(self.cli), str(self.path))
        self.assertEqual(updater.latest(self.cli), str(self.path))
        self.assertEqual(self.fetch.call_count, 3)
        self.git.return_value.stdout = "second"
        with patch("sys.stderr", new_callable=io.StringIO) as log:
            self.assertEqual(updater.latest(self.cli), str(self.path))
            self.assertIn("offline", log.getvalue())

    def test_failed_verification_never_publishes_download(self):
        self.verify.side_effect = ValueError("invalid signature")
        with patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(updater.latest(self.cli), self.cli)
        self.assertFalse(list(self.path.parent.iterdir()))
        self.assertFalse((updater.TOOLS / "current.json").exists())
