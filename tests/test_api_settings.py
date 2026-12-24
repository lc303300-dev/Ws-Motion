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

    @patch("motionforge.studio.api_settings.dreamina_executable", return_value="dreamina-canvas")
    def test_pool_groups_and_model_persistence(self, _cli):
        saved = self.settings.execute({
            "action": "save", "name": "Atlas", "kind": "atlas",
            "categories": ["video", "image", "audio"], "apiKey": "secret-123",
        })
        pid = saved["changedId"]
        rows = {row["id"]: row for row in self.settings.read()["pool"]}
        self.assertEqual(rows[DREAMINA_ID]["group"], "cli")
        self.assertEqual(rows[pid]["group"], "api")
        self.assertEqual(rows[pid]["models"], [])

        with self.assertRaises(SettingsError):
            self.settings.execute({"action": "set_models", "id": pid, "models": ["a"]})
        with self.assertRaises(SettingsError):
            self.settings.execute({"action": "set_models", "id": DREAMINA_ID, "models": ["a"]}, studio=True)

        updated = self.settings.execute(
            {"action": "set_models", "id": pid, "models": ["kling/v2", " kling/v2 ", "suno/chirp"]},
            studio=True,
        )
        row = next(r for r in updated["pool"] if r["id"] == pid)
        self.assertEqual(row["models"], ["kling/v2", "suno/chirp"])

        # Editing provider without specifying models preserves selected models.
        resaved = self.settings.execute({
            "action": "save", "id": pid, "name": "Atlas Renamed", "kind": "atlas",
            "categories": ["video", "audio"],
        })
        row = next(r for r in resaved["pool"] if r["id"] == pid)
        self.assertEqual(row["models"], ["kling/v2", "suno/chirp"])

    @patch("motionforge.studio.api_settings.build_opener")
    def test_fetch_and_classify_atlas_and_http_models(self, build_opener):
        atlas_payload = {
            "code": 200,
            "data": [
                {"model": "kling/v3-pro", "type": "Video", "displayName": "Kling V3", "organization": "Kuaishou", "categories": ["TEXT-TO-VIDEO"]},
                {"model": "flux/dev", "type": "Image", "displayName": "Flux Dev", "organization": "BFL", "categories": ["TEXT-TO-IMAGE"]},
                {"model": "suno/chirp", "type": "Audio", "displayName": "Suno Chirp", "organization": "Suno", "categories": ["TEXT-TO-AUDIO"]},
                {"model": "google/gemini-2.5-flash", "type": "Text", "displayName": "Gemini Flash", "categories": ["LLM"]},
            ],
        }
        http_payload = {
            "data": [
                {"id": "dall-e-3", "owned_by": "openai", "supported_endpoint_types": ["image-generation", "openai"]},
                {"id": "gpt-4o", "owned_by": "openai", "supported_endpoint_types": ["openai"]},
                {"id": "text-embedding-3-small", "owned_by": "openai", "supported_endpoint_types": ["openai"]},
                {"id": "whisper-1", "owned_by": "openai", "supported_endpoint_types": ["openai"]},
            ],
        }

        def fake_open(req, timeout=8):
            resp = unittest.mock.MagicMock()
            resp.__enter__.return_value = resp
            if "atlascloud.ai" in req.full_url:
                resp.read.return_value = json.dumps(atlas_payload).encode("utf-8")
            else:
                resp.read.return_value = json.dumps(http_payload).encode("utf-8")
            return resp

        build_opener.return_value.open.side_effect = fake_open
        atlas_id = self.settings.execute({
            "action": "save", "name": "Atlas", "kind": "atlas", "categories": ["video"], "apiKey": "atlas-secret",
        })["changedId"]
        http_id = self.settings.execute({
            "action": "save", "name": "Custom", "kind": "http", "categories": ["image"],
            "baseUrl": "https://example.com/v1", "testPath": "/models", "apiKey": "http-secret",
        })["changedId"]

        atlas_res = self.settings.execute({"action": "models", "id": atlas_id}, studio=True)
        self.assertNotIn("atlas-secret", json.dumps(atlas_res))
        self.assertEqual(atlas_res["counts"], {"video": 1, "image": 1, "audio": 1, "text": 1, "other": 0})
        self.assertEqual([m["category"] for m in atlas_res["models"]], ["video", "image", "audio", "text"])

        http_res = self.settings.execute({"action": "models", "id": http_id}, studio=True)
        self.assertNotIn("http-secret", json.dumps(http_res))
        by_id = {m["id"]: m["category"] for m in http_res["models"]}
        self.assertEqual(by_id, {
            "dall-e-3": "image",
            "whisper-1": "audio",
            "gpt-4o": "text",
            "text-embedding-3-small": "other",
        })

        with self.assertRaises(SettingsError):
            self.settings.execute({"action": "models", "id": DREAMINA_ID}, studio=True)
        with self.assertRaises(SettingsError):
            self.settings.execute({"action": "models", "id": atlas_id})

    @patch("motionforge.studio.api_settings.dreamina_executable", return_value="dreamina-canvas")
    def test_catalog_auto_registers_checked_categories_and_models(self, _cli):
        enabled_id = self.settings.execute({
            "action": "save", "name": "Comfly", "kind": "http",
            "categories": ["image", "video"], "baseUrl": "https://example.com/v1",
            "testPath": "/models", "apiKey": "k1",
            "models": ["gpt-image-2", "nano-banana-3"],
        })["changedId"]
        disabled_id = self.settings.execute({
            "action": "save", "name": "OffAPI", "kind": "http",
            "categories": ["image"], "baseUrl": "https://off.example/v1",
            "testPath": "/models", "apiKey": "k2", "models": ["off-model"],
        })["changedId"]
        self.enable(enabled_id)
        self.enable(DREAMINA_ID)
        catalog = self.settings.catalog()
        self.assertEqual(catalog["policy"]["image"], "default_agent_builtin_fallback_api")
        img_entries = catalog["byCategory"]["image"]
        self.assertTrue(any(e["providerId"] == enabled_id and e["model"] == "gpt-image-2" and e.get("fallbackOnly") for e in img_entries))
        self.assertTrue(any(e["providerId"] == enabled_id and e["model"] == "nano-banana-3" and e.get("fallbackOnly") for e in img_entries))
        self.assertTrue(any(e["providerId"] == DREAMINA_ID and e["model"] is None and not e.get("fallbackOnly") for e in img_entries))
        self.assertFalse(any(e["providerId"] == disabled_id for e in img_entries))
        self.assertFalse(any(e["providerId"] == enabled_id for e in catalog["byCategory"]["audio"]))
        self.assertTrue(any(e["providerId"] == enabled_id and e["model"] == "gpt-image-2" and not e.get("fallbackOnly")
                            for e in catalog["byCategory"]["video"]))

    def test_resolve_api_enforces_category_enabled_and_model_allowlist(self):
        pid = self.settings.execute({
            "action": "save", "name": "Comfly", "kind": "http",
            "categories": ["image"], "baseUrl": "https://example.com/v1",
            "testPath": "/models", "apiKey": "k-secret",
            "models": ["gpt-image-2"],
        })["changedId"]
        with self.assertRaises(SettingsError):
            self.settings.resolve_api("image")
        self.enable(pid)
        pub, secret, model = self.settings.resolve_api("image")
        self.assertEqual((pub["id"], model, secret.get_secret_value()), (pid, "gpt-image-2", "k-secret"))
        self.assertNotIn("apiKey", pub)
        with self.assertRaises(SettingsError):
            self.settings.resolve_api("audio")
        with self.assertRaises(SettingsError):
            self.settings.resolve_api("image", provider_id=pid, model="not-allowed")

    def test_image_gen_uses_authorized_api_and_writes_png(self):
        import base64
        import io
        from PIL import Image
        from motionforge.importers import image_gen

        pid = self.settings.execute({
            "action": "save", "name": "Comfly", "kind": "http",
            "categories": ["image"], "baseUrl": "https://example.com/v1",
            "testPath": "/models", "apiKey": "k-img-secret",
            "models": ["gpt-image-2"],
        })["changedId"]
        self.enable(pid)

        buf = io.BytesIO()
        Image.new("RGB", (16, 12), (20, 40, 80)).save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        out_path = self.path.parent / "out.png"

        with patch("motionforge.importers.image_gen.APISettings", return_value=self.settings), \
                patch("motionforge.importers.image_gen.build_opener") as mock_opener:
            resp = unittest.mock.MagicMock()
            resp.__enter__.return_value = resp
            resp.read.return_value = json.dumps({"data": [{"b64_json": b64}]}).encode("utf-8")
            mock_opener.return_value.open.return_value = resp
            result = image_gen.generate(out_path, "test courtyard")

        self.assertTrue(result["ok"])
        self.assertEqual((result["model"], result["width"], result["height"]), ("gpt-image-2", 16, 12))
        self.assertEqual(result["endpoint"], "/images/generations")
        self.assertTrue(out_path.is_file())
        self.assertNotIn("k-img-secret", json.dumps(result))
