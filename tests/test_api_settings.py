import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from motionforge.studio.api_settings import APISettings, DREAMINA_ID, SettingsError


class APISettingsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "settings.sqlite3"
        self.settings = APISettings(self.path)

    def enable(self, key, enabled=True):
        return self.settings.execute({"action": "toggle", "id": key, "enabled": enabled}, studio=True)

    @patch("motionforge.studio.api_settings.dreamina_executable", return_value="dreamina-canvas")
    def test_agent_cannot_authorize_or_probe_disabled_provider(self, cli):
        with self.assertRaises(SettingsError):
            self.settings.dreamina_command()
        with self.assertRaises(SettingsError):
            self.settings.execute({"action": "toggle", "id": DREAMINA_ID, "enabled": True})
        with self.assertRaises(SettingsError):
            self.settings.execute({"action": "test", "id": DREAMINA_ID})
        self.enable(DREAMINA_ID)
        self.assertEqual(self.settings.dreamina_command(), cli.return_value)
        self.enable(DREAMINA_ID, False)
        with self.assertRaises(SettingsError):
            self.settings.dreamina_command()

    def test_migrate_and_revoke(self):
        form = {"action": "save", "name": "Atlas", "kind": "atlas", "categories": ["audio", "video"]}
        a, b, c = [self.settings.execute({**form, "apiKey": key})["changedId"] for key in ("a", "b", "c")]
        db = self.settings._connect()
        self.addCleanup(db.close)
        with db:
            doc = self.settings._load(db)
            del doc["enabled"]
            doc["selected"] = {"video": b, "image": None, "audio": a}
            db.execute("UPDATE settings SET document=? WHERE id=1", (json.dumps(doc),))
        rows = {r["id"]: r["enabled"] for r in self.settings.read()["pool"]}
        self.assertEqual([rows[a], rows[b], rows[c]], [True, True, False])
        self.assertEqual(self.settings.atlas_audio_key().get_secret_value(), "a")
        self.enable(a, False)
        self.assertEqual(self.settings.atlas_audio_key().get_secret_value(), "b")
        self.enable(b, False)
        with self.assertRaises(SettingsError):
            self.settings.atlas_audio_key()

    def test_shared_selection_and_credential_redaction(self):
        form = {"action": "save", "name": "Audio", "kind": "atlas", "categories": ["audio"]}
        saved = self.settings.execute({**form, "apiKey": "dummy-key"})
        provider_id = saved["changedId"]
        reader = APISettings(self.path)
        readback = reader.read()
        provider = next(row for row in readback["pool"] if row["id"] == provider_id)
        self.assertTrue(provider["hasStoredKey"])
        self.assertNotIn("dummy-key", json.dumps(saved))
        self.assertNotIn("apiKey", provider)
        with self.assertRaises(SettingsError):
            reader.execute({"action": "select", "category": "image", "id": provider_id})

        self.enable(provider_id)
        updated = self.settings.execute({**form, "id": provider_id, "categories": ["image"]})
        self.assertTrue(next(r for r in updated["pool"] if r["id"] == provider_id)["enabled"])
        self.assertTrue(next(row for row in updated["pool"] if row["id"] == provider_id)["hasStoredKey"])

        removed = self.settings.execute({"action": "delete", "id": provider_id})
        self.assertNotIn(provider_id, [row["id"] for row in removed["pool"]])

    def test_discovered_dreamina_selection_recovers_when_cli_returns(self):
        with patch("motionforge.studio.api_settings.dreamina_executable", return_value="dreamina-canvas"):
            self.assertEqual(self.settings.read()["pool"][0]["id"], DREAMINA_ID)
            self.enable(DREAMINA_ID)
        with patch("motionforge.studio.api_settings.dreamina_executable", return_value=None):
            offline = self.settings.read()
            self.assertFalse(offline["pool"][0]["available"])
            self.assertTrue(offline["pool"][0]["enabled"])
        with patch("motionforge.studio.api_settings.dreamina_executable", return_value="dreamina-canvas"):
            self.assertTrue(self.settings.read()["pool"][0]["available"])

    def test_audio_credentials_follow_selected_provider(self):
        form = {"action": "save", "name": "Atlas", "kind": "atlas", "categories": ["audio"]}
        first = self.settings.execute({**form, "apiKey": "atlas-first"})["changedId"]
        second = self.settings.execute({**form, "apiKey": "atlas-second"})["changedId"]
        with self.assertRaises(SettingsError):
            self.settings.atlas_audio_key()
        for provider, expected in ((second, "atlas-second"), (first, "atlas-first")):
            self.enable(provider)
            credential = self.settings.atlas_audio_key()
            self.assertEqual(credential.get_secret_value(), expected)
            self.assertNotIn(expected, repr(credential))

    @patch("motionforge.studio.api_settings.build_opener")
    def test_probe_uses_get_and_does_not_return_credentials(self, build_opener):
        response = build_opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        form = {"action": "save", "name": "Test", "kind": "http", "categories": ["image"],
                "baseUrl": "https://example.com/v1", "testPath": "/models", "apiKey": "dummy-key"}
        provider_id = self.settings.execute(form)["changedId"]
        result = self.settings.execute({"action": "test", "id": provider_id}, studio=True)
        request = build_opener.return_value.open.call_args.args[0]
        self.assertEqual((request.get_method(), request.full_url), ("GET", "https://example.com/v1/models"))
        self.assertEqual(request.get_header("Authorization"), "Bearer dummy-key")
        self.assertTrue(result["ok"])
        self.assertNotIn("dummy-key", json.dumps(result))
        with self.assertRaises(SettingsError):
            self.settings.execute({**form, "id": provider_id, "baseUrl": "https://other.example"})

    @patch("motionforge.studio.api_settings.build_opener")
    def test_atlas_probe_supplies_client_identity_and_required_usage_dates(self, build_opener):
        response = build_opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        saved = self.settings.execute({"action": "save", "kind": "atlas", "name": "Atlas",
                                       "categories": ["audio"], "apiKey": "apikey-test"})
        self.assertTrue(self.settings.execute({"action": "test", "id": saved["changedId"]}, studio=True)["ok"])
        request = build_opener.return_value.open.call_args.args[0]
        url = urlsplit(request.full_url)
        self.assertEqual((request.get_method(), url.hostname, url.path),
                         ("GET", "api.atlascloud.ai", "/public/v1/model-usage"))
        self.assertTrue(request.get_header("User-agent").startswith("MotionForge/"))
        params = parse_qs(url.query)
        self.assertEqual(params["scope"], ["self"])
        start = date.fromisoformat(params["start_date"][0])
        end = date.fromisoformat(params["end_date"][0])
        self.assertEqual(end - start, timedelta(days=1))
