import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException
from PIL import Image
from pydantic import ValidationError

from motionforge.io import atomic_json
from motionforge.studio import review, server
from motionforge.studio.review_images import wechat_format, wechat_messages
from motionforge.versions import create_version


class ReviewTests(unittest.TestCase):
    def setUp(self):
        cache = server.TASKS / "_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.tasks = Path(tmp.name).resolve() / "tasks"
        self.spec = self.tasks / "demo/project/spec.json"
        self.doc = server.read_spec(server.TASKS / "_template/project/spec.json")
        self.doc["meta"].update(fps=50, duration=43.02)
        self.doc["compositions"]["main"]["duration"] = 43.02
        atomic_json(self.spec, self.doc)
        self.path = self.tasks / "demo/02-work/review/spec.json"
        self.routes = self.open()

    def open(self, spec=None):
        app = server.create_app(spec or self.spec, tasks=self.tasks)
        return {route.endpoint.__name__: route.endpoint for route in app.routes if hasattr(route, "endpoint")}

    def get(self, key="demo"):
        return self.routes["get_review"](key)

    @staticmethod
    def change(sheet, action="add", id="review01", **fields):
        return review.Change(revision=sheet["revision"], fingerprint=sheet["fingerprint"],
                             action=action, id=id, **fields)

    def send(self, sheet, *args, **kwargs):
        return self.routes["change_review"](self.change(sheet, *args, **kwargs), sheet["projectId"])

    def test_frames_restart_plain_text_and_history(self):
        project = self.routes["get_project"]
        original = self.spec.read_bytes()
        before = project("demo")
        sheet = self.get()
        self.assertFalse(self.path.exists())
        self.assertEqual(before["fingerprint"], sheet["fingerprint"])
        for i, frame in enumerate([1572, 1590, 2150, 0, 1572]):
            sheet = self.send(sheet, id=f"review-{i}", frame=frame, text="  中文\n<b>✎</b>  ")
        self.assertEqual([n["seconds"] for n in sheet["notes"]], [0, 31.44, 31.44, 31.8, 43])
        self.assertEqual(sheet["path"], "tasks/demo/02-work/review/spec.json")
        self.assertEqual(sheet["notes"][1]["text"], "中文\n<b>✎</b>")
        self.assertEqual(sheet, self.open()["get_review"]("demo"))
        sheet = self.send(sheet, "edit", "review-0", text="修订")
        sheet = self.send(sheet, "resolve", "review-0")
        self.assertEqual(sheet["notes"][1]["status"], "resolved")
        sheet = self.send(sheet, "reopen", "review-0")
        self.assertEqual(sheet["notes"][1]["status"], "pending")
        sheet = self.send(sheet, "delete", "review-0")
        self.assertEqual(sheet["revision"], 9)
        self.assertEqual(len(sheet["notes"]), 4)
        self.assertEqual(self.spec.read_bytes(), original)
        self.assertEqual(before, project("demo"))
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["notes"], sheet["notes"])

    def test_version_and_legacy_isolation(self):
        atomic_json(self.tasks / "old/project/spec.json", self.doc)
        atomic_json(self.tasks / "old/task.json", {"sourceTask": "demo"})
        create_version(self.spec, "新 版本")
        self.routes = self.open()
        self.assertEqual(self.routes["get_project"]("old")["groupId"], "demo")
        keys = ["demo", "demo/versions/新 版本", "old"]
        for i, key in enumerate(keys):
            self.assertFalse(self.get(key)["notes"])
            result = self.send(self.get(key), frame=i, text=key)
            self.assertEqual(result["path"], "tasks/" + key.split("/")[0] + "/02-work/review/" +
                             ("spec.v-新 版本.json" if i == 1 else "spec.json"))
        for i, key in enumerate(keys):
            self.assertEqual([note["text"] for note in self.get(key)["notes"]], [key])

    def test_clipboard_probe_does_not_read_content(self):
        cb = Mock(spec=["RegisterClipboardFormat", "IsClipboardFormatAvailable"])
        cb.RegisterClipboardFormat.side_effect = lambda name: name
        for formats, expected in [
            ([], None), (["UnicodeText"], None), (["image/png"], None),
            (["WeChatScreenshotFormat"], None),
            (["WeChatScreenshotFormat", "image/png"], "screenshot"),
            (["x-xwechat-multiselect-copy", "FileDrop"], "messages"),
        ]:
            cb.IsClipboardFormatAvailable.side_effect = formats.__contains__
            self.assertEqual(wechat_format(cb)[0], expected)
        probe = self.routes["paste_wechat"]
        req = Mock()
        req.client.host = req.url.hostname = "127.0.0.1"
        req.base_url = "http://127.0.0.1:8765/"
        req.headers = {"origin": req.base_url[:-1], "sec-fetch-site": "same-origin"}
        with patch.object(server.review_images, "wechat_clipboard", return_value=None) as check:
            self.assertIsNone(probe(req, "demo"))
            req.headers["sec-fetch-site"] = "cross-site"
            with self.assertRaises(HTTPException):
                probe(req, "demo")
            check.assert_called_once()

    def test_chat_attachments(self):
        tmp = self.tasks.parent / "xwechat_files/user/temp/RWTemp/image.jpg"
        tmp.parent.mkdir(parents=True)
        Image.new("RGB", (3, 4)).save(tmp)
        raw = tmp.read_bytes()
        messages = [{"text": "甲\n[图片] a.dat", "file": str(tmp)}, {"text": "甲\n这里多停一会"}]
        with self.assertRaises(HTTPException):
            wechat_messages(messages, [])
        data = wechat_messages(messages, [str(tmp)])
        self.assertEqual(data["text"], "甲\n[图 1]\n\n甲\n这里多停一会")
        tmp.unlink()
        sheet = self.get()
        clipboard = self.routes["clipboard_images"]
        files = clipboard("demo", data["images"])
        self.assertEqual(Path(files[0]).read_bytes(), raw)
        self.assertEqual(files, clipboard("demo", data["images"]))
        self.assertFalse(self.path.parent.exists())
        self.assertEqual(self.get(), sheet)
        with self.assertRaises(HTTPException):
            clipboard("demo", ["bad"])
        with self.assertRaises(HTTPException):
            self.send(sheet, "import", images=data["images"] + ["bad"])
        with patch.object(review, "atomic_json", side_effect=OSError), self.assertRaises(HTTPException):
            self.send(sheet, "import", **data)
        self.assertFalse(list(self.path.parent.rglob("*.jpg")))
        self.assertEqual(sheet, self.get())
        sheet = self.send(sheet, "import", **data)
        sheet = self.send(sheet, id="normal01", frame=0, text="开场")
        saved = self.path.read_bytes()
        self.assertEqual(files, clipboard("demo", data["images"]))
        self.assertEqual(saved, self.path.read_bytes())
        note = sheet["notes"][1]
        self.assertIsNone(note["seconds"])
        self.assertIsNone(note["frame"])
        name, = note["images"]
        path = self.routes["review_image"]("demo", name).path
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(sheet, self.open()["get_review"]("demo"))
        with self.assertRaises(HTTPException):
            self.routes["review_image"]("demo", "../spec.json")
        sheet = self.send(sheet, "edit", text="延长")
        sheet = self.send(sheet, "resolve")
        self.assertEqual(sheet["notes"][1]["images"], [name])
        self.send(sheet, "delete")
        self.assertFalse(path.exists())

    def test_concurrent_writers_and_failure(self):
        sheet = self.get()
        routes = [self.routes, self.open()]

        def write(i):
            try:
                routes[i]["change_review"](self.change(sheet, frame=i, text=str(i)), "demo")
                return 200
            except HTTPException as e:
                return e.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(write, [0, 1])), [200, 409])
        saved = self.get()
        with patch.object(review, "atomic_json", side_effect=PermissionError), self.assertRaises(HTTPException) as exc:
            self.send(saved, "edit", text="保存失败")
        self.assertEqual(exc.exception.status_code, 503)
        self.assertEqual(saved, self.get())
        with self.assertRaises(HTTPException):
            self.send(saved, frame=1, text="重复 ID")
        self.assertEqual(len(self.get()["notes"]), 1)

    def test_external_change_and_fractional_fps(self):
        before = self.send(self.get(), frame=2150, text="片尾")
        self.doc["meta"].update(fps=29.97, duration=10)
        self.doc["compositions"]["main"]["duration"] = 10
        atomic_json(self.spec, self.doc)
        with self.assertRaises(HTTPException) as exc:
            self.send(before, id="review02", frame=1, text="旧页面")
        self.assertEqual(exc.exception.status_code, 409)
        new = self.get()
        self.assertEqual(before["notes"], new["notes"])
        self.assertNotEqual(before["fingerprint"], new["fingerprint"])
        result = self.send(new, id="review02", frame=299, text="新片尾")
        self.assertAlmostEqual(result["notes"][0]["seconds"], 299 / 29.97)
        self.assertEqual(result["notes"][1]["seconds"], 43)

    def test_invalid_inputs_and_paths(self):
        sheet = self.get()
        for fields in (dict(text=" "), dict(frame=2151, text="超界"), dict(text="缺帧号")):
            with self.assertRaises(HTTPException):
                self.send(sheet, **fields)
        for fields in (dict(frame=-1), dict(frame=1.2), dict(frame=True), dict(path="../spec.json"),
                       dict(action="unknown")):
            with self.assertRaises(ValidationError):
                self.change(sheet, **fields)
        for key in ("../demo", "demo/versions/../demo", "golden", "20261204-0745-handoff"):
            with self.assertRaises(HTTPException):
                self.get(key)
        temp = self.tasks.parent / "project/spec.json"
        atomic_json(temp, self.doc)
        with self.assertRaises(HTTPException) as exc:
            self.open(temp)["get_review"](".")
        self.assertEqual(exc.exception.status_code, 403)
        self.assertFalse(self.path.exists())
        for key in ("golden", "_archive/2026-11/20261204-0745-handoff"):
            with self.assertRaises(HTTPException):
                review.review_path(self.tasks / key / "project/spec.json", self.tasks, key)
