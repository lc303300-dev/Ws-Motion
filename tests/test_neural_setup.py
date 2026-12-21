import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from motionforge.studio import neural_setup as setup


class NeuralSetupTests(unittest.TestCase):
    def test_acceptance_follows_runtime(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(
                setup, "REPORT", Path(temp) / "verified.json") as report, patch.object(
                setup, "inventory", return_value=([], "current")) as inventory:
            self.assertEqual(setup.status()["state"], "verify")
            for text in ("{", "null", '{"fingerprint":"old"}'):
                report.write_text(text, encoding="utf-8")
                self.assertEqual(setup.status()["state"], "verify")
            report.write_text('{"fingerprint":"current"}', encoding="utf-8")
            self.assertEqual(setup.status()["state"], "verified")
            inventory.return_value = (["preview.exe"], "current")
            self.assertEqual(setup.status(), dict(state="missing", missing=["preview.exe"]))

    def test_legacy_install_needs_preview(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(
                setup.dlss5, "INSTALL", Path(temp)), patch.object(
                setup.dlss5, "_runtime", return_value=("worker",)), patch.object(
                setup.neural, "executable", return_value=Path(__file__)):
            self.assertTrue(any("preview.exe" in item for item in setup.inventory()[0]))
