import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile
from unittest.mock import Mock, patch

from fastapi import HTTPException
from PIL import Image
from pydantic import ValidationError

from motionforge.io import atomic_json
from motionforge.studio import review, server
from motionforge.studio.review_images import plain_feedback, wechat_format, wechat_messages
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

    def test_text_only_feedback_and_shares(self):
        for text in ["甲\r\n2026年12月26日  0:32\r\n修改字幕", "[链接]", "[视频号] 标题",
                     "分享 https://xhslink.com/a/1", "https://www.xiaohongshu.com/discovery/item/test",
                     "https://b23.tv/test", "https://www.bilibili.com/video/test"]:
            self.assertEqual(plain_feedback(text)["text"], text.replace("\r", ""))
        self.assertIsNone(plain_feedback("普通文字"))
        self.assertIsNone(plain_feedback("https://b23.tv.invalid/video"))
        self.assertIsNone(plain_feedback("Motion 微信反馈 · 示例\nhttps://b23.tv/test"))
        for ordinary in ["单条文字", "这里有[链接]占位符", "安排在2026年12月26日  0:32", "https://example.org"]:
            self.assertIsNone(plain_feedback(ordinary))

    def test_video_with_shares_and_unavailable_files(self):
        path = self.tasks.parent / "xwechat_files/user/temp/RWTemp/test.mp4"
        path.parent.mkdir(parents=True)
        raw = b"\0\0\0\x18ftypisom" + bytes(32)
        path.write_bytes(raw)
        prefix = "甲\n2026年12月26日  0:27\n"
        items = [{"text": prefix + "[视频] 微信视频.mp4", "file": str(path)}]
        items.extend({"text": prefix + value} for value in [
            "[链接] 标题 https://www.xiaohongshu.com/test", "[视频号] 作品", "[链接]", "调整细节"])
        data = wechat_messages(items, [str(path)])
        ticket, = data["videos"]
        self.assertEqual(data["text"].count(prefix), 5)
        self.assertIn("[视频 1]", data["text"])
        self.assertNotIn(str(path), str(data))
        self.assertEqual(self.routes["preview_chat_video"](ticket).path, path)
        copy = self.routes["copy_chat_videos"]
        self.assertEqual(copy("demo", []), [])
        with self.assertRaises(HTTPException):
            copy("demo", [str(path)])
        saved, = copy("demo", [ticket])
        path.unlink()
        self.assertEqual(Path(saved).read_bytes(), raw)
        self.assertFalse(self.path.exists())
        with self.assertRaises(HTTPException):
            self.routes["preview_chat_video"](ticket)
        result = wechat_messages(items, [str(path)])
        self.assertIn("视频未附带", result["text"])
        self.assertIn("调整细节", result["text"])

    def test_document_previews_and_originals(self):
        import pymupdf
        root = self.tasks.parent / "xwechat_files/user/temp/RWTemp"
        root.mkdir(parents=True)
        pdf = root / "样稿.pdf"
        with pymupdf.open() as doc:
            doc.new_page()
            doc.new_page()
            doc.save(pdf)
        parts = {
            "docx": ("word/document.xml", "<p><r><t>正文</t></r></p>"),
            "pptx": ("ppt/slides/slide1.xml", "<p><r><t>标题</t></r></p>"),
            "xlsx": ("xl/worksheets/sheet1.xml", '<row><c t="inlineStr"><is><t>表格</t></is></c></row>'),
        }
        files = [pdf]
        for ext, (name, content) in parts.items():
            path = root / ("附件." + ext)
            with ZipFile(path, "w") as archive:
                archive.writestr(name, '<doc xmlns="urn:test">' + content + '</doc>')
            files.append(path)
        messages = [{"text": "甲\n2026年12月26日  0:27\n[文件] " + f.name, "file": str(f)} for f in files]
        data = wechat_messages(messages, list(map(str, files)))
        tickets = [d["ticket"] for d in data["documents"]]
        self.assertEqual(len(tickets), 4)
        self.assertIn("[文档 4]", data["text"])
        preview = self.routes["preview_chat_document"]
        self.assertEqual(preview(tickets[0], 2)["pages"], 2)
        with self.assertRaises(HTTPException):
            preview(tickets[0], 3)
        self.assertEqual([preview(t)["text"] for t in tickets[1:]], ["正文", "标题", "表格"])
        with self.assertRaises(HTTPException):
            self.routes["preview_chat_video"](tickets[0])
        copied = self.routes["copy_chat_documents"]("demo", [tickets[1]])
        self.assertEqual(len(copied), 1)
        self.assertEqual(Path(copied[0]).read_bytes(), files[1].read_bytes())
        self.assertFalse(self.path.exists())

    def test_chat_attachments(self):
        tmp = self.tasks.parent / "xwechat_files/user/temp/RWTemp/image.jpg"
        tmp.parent.mkdir(parents=True)
        Image.new("RGB", (3, 4)).save(tmp)
        raw = tmp.read_bytes()
        messages = [{"text": "甲\n[图片] a.dat", "file": str(tmp)}, {"text": "甲\n这里多停一会"}]
        missing = wechat_messages(messages, [])
        self.assertIn("未附带", missing["text"])
        self.assertIn("这里多停一会", missing["text"])
        self.assertFalse(missing["images"])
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
