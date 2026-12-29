import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from motionforge.io import atomic_json, file_digest
from motionforge.wsdata import archive, https, latest, outbox, upload
from scripts.wsdata_receiver import receiver
from scripts import wsdata_device


class Workstation(unittest.TestCase):
    def setUp(self):
        folder = archive.ROOT / "tasks" / "_cache"
        folder.mkdir(exist_ok=True)
        scratch = tempfile.TemporaryDirectory(dir=folder)
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.main = self.root / "tasks" / "one" / "project" / "spec.json"
        self.doc = {"meta": {"title": "demo", "fps": 24, "duration": 1,
                             "renderCanvas": {"width": 320, "height": 180}},
                    "assets": {}, "compositions": {"main": {"duration": 1, "layers": []}}}
        atomic_json(self.main, self.doc)
        self.worker = self.enterContext(patch.object(outbox, "start"))
        self.key = "1" * 64
        self.device = hashlib.sha256(self.key.encode()).hexdigest()
        self.box = self.root / "inbox"
        self.box.mkdir()
        self.enterContext(patch.object(receiver, "DATA", self.root))
        self.enterContext(patch.object(receiver, "DEVICES", self.root))
        self.enterContext(patch.object(receiver, "REGISTERED", self.root / "registered"))
        receiver.REGISTERED.mkdir()

    def test_team_auto_enrollment_and_revocation(self):
        from starlette.requests import Request
        invite = https.enrollment(self.root)
        invite.parent.mkdir(parents=True)
        invite.write_text(self.key, encoding="utf-8")
        (self.root / ("enroll-" + self.device)).touch()
        def request(key, sha=""):
            return Request(dict(type="http", headers=[(b"authorization", b"Bearer " + key.encode()),
                                                       (b"x-device-digest", sha.encode())]))
        def post(key, route, headers):
            self.assertEqual(route, "/register")
            return receiver.register(request(key, headers["X-Device-Digest"]))
        with self.assertRaises(receiver.HTTPException):
            receiver.device(request(self.key))
        with patch.object(https, "post", side_effect=RuntimeError("offline")):
            with self.assertRaises(RuntimeError):
                https.credential(self.root)
            self.assertEqual(outbox.status(self.root)["registration"], "pending")
        pending = invite.with_name("pending.key").read_text(encoding="utf-8")
        with patch.object(https, "post", side_effect=post):
            key = https.credential(self.root)
        self.assertFalse(invite.exists())
        self.assertEqual(key, pending)
        self.assertNotEqual(key, self.key)
        self.assertEqual(receiver.device(request(key))[:16], outbox.status(self.root)["device"])
        (self.root / ("blocked-" + outbox.status(self.root)["device"])).touch()
        with self.assertRaises(receiver.HTTPException):
            receiver.device(request(key))

    def test_team_update_preserves_registered_device(self):
        self.enterContext(patch.object(wsdata_device, "ROOT", self.root))
        self.enterContext(patch("builtins.print"))
        file = self.root / "team.wsdevice"
        file.write_text(self.key, encoding="utf-8")
        wsdata_device.updater(file)
        launcher = self.root / "outputs" / "WsData-Team-team.cmd"
        wsdata_device.activate(launcher)
        self.assertEqual(https.enrollment(self.root).read_text(encoding="utf-8"), self.key)
        https.enrollment(self.root).unlink()
        https.settings(self.root).write_text("8"*64, encoding="utf-8")
        wsdata_device.activate(launcher)
        self.assertFalse(https.enrollment(self.root).exists())
        self.assertEqual(https.credential(self.root), "8"*64)

    def test_public_upload_isolated_and_default_on(self):
        from starlette.requests import Request
        request = Request(dict(type="http", headers=[(b"x-device-digest", self.device.encode())]))
        with self.assertRaises(receiver.HTTPException):
            receiver.register(request)
        switch = self.root / "public-enrollment"
        switch.touch()
        https.activate(self.root)
        with patch.object(https.secrets, "token_hex", return_value=self.key), \
                patch.object(https, "post", return_value=receiver.register(request)) as post:
            https.register(self.root)
            post.assert_called_once_with(None, "/register", {"X-Device-Digest": self.device})
        self.assertEqual(https.credential(self.root), self.key)
        pkg = archive.process("one", create=True, root=self.root, structure_only=True)
        source = Path(pkg["package"])
        private = self.box / source.name
        private.write_bytes(b"operator")
        args = (self.device, "inbox", pkg["packageId"], pkg["sha256"], pkg["bytes"], 0, source.read_bytes())
        result = receiver.store(*args)
        self.assertEqual(result["remote"], "inbox/public/" + self.device[:16] + "/" + source.name)
        self.assertEqual(private.read_bytes(), b"operator")
        switch.unlink()
        with self.assertRaises(receiver.HTTPException):
            receiver.store(*args)
        # A leftover paused marker from an older build no longer disables uploads.
        https.settings(self.root).with_name("paused").write_text("paused", encoding="utf-8")
        with patch.object(outbox, "ROOT", self.root):
            outbox.resume()
            self.worker.assert_any_call("latest")
            self.assertEqual(latest.scan(self.root)["projects"][0]["state"], "existing")
            self.assertEqual(outbox.status(self.root)["startup"], "latest")
        self.assertEqual(https.credential(self.root), self.key)

    def test_group_selection(self):
        other = self.root / "tasks" / "two" / "project" / "spec.json"
        atomic_json(other, self.doc)
        atomic_json(other.parent.parent / "task.json", {"sourceTask": "one"})
        named = self.main.with_name("spec.v-draft.json")
        atomic_json(named, self.doc)
        for i, path in enumerate((self.main, other, named)):
            os.utime(path, (100+i, 100+i))
        self.assertEqual(list(latest.selected(self.root)), [("one", "one/versions/draft")])
        atomic_json(self.main.parent / ".deleted-versions.json", ["draft"])
        self.assertEqual(list(latest.selected(self.root)), [("one", "two")])

    def test_pair_and_start(self):
        keyfile = self.root / "pc.wsdevice"
        keyfile.write_text(self.key, encoding="utf-8")
        with patch.object(outbox, "ROOT", self.root):
            https.activate(self.root)
            outbox.resume()
            self.worker.assert_called_once_with("latest")
            self.assertTrue(https.public_invite(self.root))
            with patch.object(https, "post", return_value={"ok": True, "device": self.device[:16]}):
                https.pair(keyfile, self.root)
            self.assertFalse(https.enrollment(self.root).exists())
            outbox.resume()
        self.worker.assert_any_call("latest")
        self.assertNotIn(self.key, json.dumps(outbox.status(self.root)))

    def test_private(self):
        archive.process("one", create=True, root=self.root, structure_only=True, local_only=True)
        self.assertEqual(latest.scan(self.root)["projects"][0]["state"], "private")
        self.assertFalse(list(outbox.jobs(self.root)))

    def test_draft_and_dedup(self):
        self.assertEqual(latest.scan(self.root)["projects"][0]["state"], "structure")
        self.assertEqual(latest.scan(self.root)["projects"][0]["state"], "existing")
        self.assertEqual(len(list(outbox.jobs(self.root))), 1)

    def test_full_draft(self):
        self.doc["schemaVersion"] = "1.0"
        self.doc["meta"]["designCanvas"] = self.doc["meta"]["renderCanvas"]
        self.doc["compositions"]["main"].update(width=320, height=180)
        self.doc["compositions"]["main"]["layers"] = [
            {"type": "solid", "id": "draft", "name": "background", "width": 320,
             "height": 180, "fill": "#737373"}]
        atomic_json(self.main, self.doc)
        row = latest.scan(self.root)["projects"][0]
        self.assertEqual(row["state"], "created", row)
        package = self.root / "outputs" / "wsdata" / (row["packageId"] + ".wsdata")
        self.assertEqual(archive.verify(package, root=self.root)["media"]["frames"], 24)
        self.assertEqual(latest.scan(self.root)["projects"][0]["state"], "existing")

    def test_unauthorized(self):
        from starlette.requests import Request
        request = Request(dict(type="http", headers=[(b"authorization", b"Bearer " + self.key.encode())]))
        with self.assertRaises(receiver.HTTPException):
            receiver.device(request)
        (self.root / self.device).touch()
        self.assertEqual(receiver.device(request), self.device)

    def test_resume_and_refuse_conflict(self):
        package = archive.process("one", create=True, root=self.root, structure_only=True)
        src = Path(package["package"])
        sha = file_digest(src)
        ident = package["packageId"]
        receiver.store(self.device, "inbox", ident, sha, src.stat().st_size, 0, src.read_bytes()[:97])
        offsets = []

        def post(key, route, headers, body):
            offset = int(headers["X-Offset"])
            offsets.append(offset)
            self.assertEqual(route, "/inbox/" + ident)
            return receiver.store(self.device, "inbox", ident, headers["X-SHA256"],
                                  int(headers["X-Size"]), offset, body)

        https.settings(self.root).parent.mkdir(parents=True)
        https.settings(self.root).write_text(self.key, encoding="utf-8")
        with patch.object(https, "post", side_effect=post), patch.object(https, "CHUNK", 256):
            result = upload.upload(src, host=upload.HOST, root=self.root)
            self.assertEqual(result["action"], "uploaded")
            self.assertEqual(offsets[:2], [-1, 97])
            self.assertEqual(https.send(src, self.key, "inbox", ident, sha)["action"], "reused")
            with self.assertRaises(receiver.HTTPException) as err:
                https.send(src, self.key, "inbox", ident, "2"*64)
            self.assertEqual(err.exception.status_code, 409)
        self.assertEqual(file_digest(self.box / src.name), sha)
        with patch.object(https, "post", return_value={"readback": True}):
            with self.assertRaises(RuntimeError):
                https.send(src, self.key, "inbox", ident, sha)
