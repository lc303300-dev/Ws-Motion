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
from motionforge.studio import review, review_rounds, review_thread, server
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

    def test_queue_bridge_fallback_and_lost_receipt(self):
        import subprocess
        from motionforge.studio.codex_queue import CodexQueue
        bridge = CodexQueue()
        thread = "12345678-1234-1234-1234-123456789abc"
        with patch.object(bridge, "_connect", return_value=True) as connect, \
                patch.object(bridge, "_request") as request, \
                patch.object(review_thread.subprocess, "run", return_value=Mock(returncode=0)) as run, \
                patch("shutil.which", return_value="codex.exe"), \
                patch.dict("os.environ", CODEX_APP_RUNTIME_CLI_PATH="codex.exe"):
            request.return_value = {"result": {"queuedSubmission": {"id": "ok"}}}
            review_thread.queue_message(thread, "测试", bridge)
            self.assertEqual(request.call_args.args[0], "thread/queue/add")
            self.assertEqual(request.call_args.args[1]["threadId"], thread)
            request.side_effect = BrokenPipeError()
            with self.assertRaises(subprocess.TimeoutExpired):
                review_thread.queue_message(thread, "不重发", bridge)
            run.assert_not_called()
            connect.return_value = False
            review_thread.queue_message(thread, "回退", bridge)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-1], "回退")

    def test_motion_message(self):
        request = Mock(base_url="http://127.0.0.1:8775/", headers={
            "origin": "http://127.0.0.1:8775", "sec-fetch-site": "same-origin"})
        request.client.host = request.url.hostname = "127.0.0.1"
        submit = self.routes["motion_message"]
        thread = "12345678-1234-1234-1234-123456789abc"
        with patch.dict("os.environ", CODEX_THREAD_ID=thread), patch.object(review_thread, "queue_message") as queue:
            review_thread.bind(self.tasks, "demo")
            body = server.MotionMessage(**self.routes["motion_destination"]("demo"),
                                        fingerprint=self.routes["get_project"]("demo")["fingerprint"],
                                        seconds=1.5, kind="canvas", text="  消息  ")
            for change, status in [({"text": " \n "}, 422), ({"destination": "other"}, 409),
                                   ({"fingerprint": "stale"}, 409), ({"kind": "layer", "clipId": "gone"}, 409)]:
                with self.assertRaises(HTTPException) as error:
                    submit(request, "demo", body.model_copy(update=change))
                self.assertEqual(error.exception.status_code, status)
            queue.assert_not_called()
            body.requestId = "1" * 32
            result = submit(request, "demo", body)
            self.assertTrue(result["queued"])
            token = result["receipt"]
            self.assertEqual(token, body.requestId)
            with self.assertRaises(HTTPException) as replay:
                submit(request, "demo", body)
            self.assertEqual(replay.exception.status_code, 409)
            history = self.get()
            self.assertEqual(history["notes"], [])
            self.assertEqual(len(history["rounds"]), 1)
            first = history["rounds"][0]
            self.assertEqual(first["id"], token)
            self.assertEqual(first["motion"]["kind"], "canvas")
            self.assertEqual(first["notes"][0]["text"], "消息")
            self.assertEqual(first["notes"][0]["frame"], 75)
            check = self.routes["motion_receipt"]
            self.assertFalse(check(token, "demo")["received"])
            queue.assert_called_once()
            self.assertEqual(queue.call_args.args[0], thread)
            self.assertIn("read ZGVtbw " + token, queue.call_args.args[1])
            with patch.dict("os.environ", CODEX_THREAD_ID="42345678-1234-1234-1234-123456789abc"):
                with self.assertRaises(ValueError):
                    review_thread.receipt(self.tasks, "demo", token)
            self.assertFalse(check(token, "demo")["received"])
            data = review_thread.receipt(self.tasks, "demo", token)
            self.assertEqual(data["frame"], 75)
            self.assertEqual(data["text"], "消息")
            self.assertTrue(check(token, "demo")["received"])
            self.assertTrue(self.get()["rounds"][0]["acknowledged"])
            review_thread.receipt(self.tasks, "demo", token, "已核对")
            recorded = self.get()
            self.assertEqual(recorded["rounds"][0]["reply"], "已核对")
            self.assertEqual(recorded["rounds"][0]["state"], "received")
            body.requestId = None  # Older clients let the server generate each receipt.
            other = submit(request, "demo", body)
            self.assertFalse(check(other["receipt"], "demo")["received"])
            self.assertEqual(len(self.get()["rounds"]), 2)
            cut = server.CutContext(selected=["layer:A", "audio:B"], source="候选素材 A")
            sent = submit(request, "demo", body.model_copy(update={"cut": cut, "text": "这里慢一点"}))
            self.assertIn("【WsMotion 剪辑】", queue.call_args.args[1])
            context = review_thread.receipt(self.tasks, "demo", sent["receipt"])
            self.assertEqual(context["cut"], cut.model_dump())
            self.assertEqual(context["text"], "这里慢一点")
            self.assertEqual(self.get()["rounds"][-1]["motion"]["cut"], cut.model_dump())
            queue.side_effect = RuntimeError("offline")
            with self.assertRaises(HTTPException):
                submit(request, "demo", body)
            self.assertEqual(self.get()["rounds"][-1]["state"], "failed")

    @patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
    @patch.object(review_thread, "queue_message")
    def test_creative_advice_is_read_only_and_scoped_to_a_live_message(self, queue):
        request = Mock(base_url="http://127.0.0.1:8775/", headers={
            "origin": "http://127.0.0.1:8775", "sec-fetch-site": "same-origin"})
        request.client.host = request.url.hostname = "127.0.0.1"
        review_thread.bind(self.tasks, "demo")
        original = self.spec.read_bytes()
        for cue, route in [("跟拍时人物别出画", "av-camera/follow"),
                           ("先听到脚步再见人，用声桥", "av-sound/bridge"),
                           ("只改标题错别字", None)]:
            body = server.MotionMessage(**self.routes["motion_destination"]("demo"),
                                        fingerprint=self.routes["get_project"]("demo")["fingerprint"],
                                        seconds=1.5, kind="canvas", text=cue)
            key = self.routes["motion_message"](request, "demo", body)["receipt"]
            self.assertNotIn(cue, queue.call_args.args[1])
            self.assertNotIn("av-camera/", queue.call_args.args[1])
            info = review_thread.receipt(self.tasks, "demo", key)
            self.assertEqual(info["text"], cue)
            self.assertEqual(info.get("experience", {}).get("id"), route)
            self.assertNotIn("experience", self.get()["rounds"][-1]["motion"])
            review_thread.receipt(self.tasks, "demo", key, "只读")
            self.assertNotIn("experience", review_thread.receipt(self.tasks, "demo", key))
        self.assertEqual(self.spec.read_bytes(), original)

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

    def queue_round(self, sheet, ids, site="same-origin", **options):
        req = Mock()
        req.client.host = req.url.hostname = "127.0.0.1"
        req.base_url = "http://127.0.0.1:8765/"
        req.headers = {"origin": req.base_url[:-1], "sec-fetch-site": site}
        payload = review_rounds.Submission(revision=sheet["revision"], fingerprint=sheet["fingerprint"],
                                          ids=ids, destination=sheet.get("destination", ""), **options)
        jobs = Mock()
        self.routes["send_review"](req, "demo", payload, jobs)
        return jobs.add_task.call_args.args

    def test_interrupted_write_after_restart_recovers_without_resubmission(self):
        thread = "11112222-3333-4444-8555-666677778888"
        with patch.object(review_thread, "current_thread", return_value=thread):
            review_thread.bind(self.tasks, "demo")
            sheet = self.send(self.get(), frame=0, text="中断请求")
            self.queue_round(sheet, ["review01"])
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            raw["rounds"][0]["createdAt"] = "2020-01-01T00:00:00+00:00"
            atomic_json(self.path, raw)
            reserved = self.path.read_bytes()
            self.routes = self.open()
            restored = self.get()
            self.assertEqual(self.path.read_bytes(), reserved)
            item, = restored["rounds"]
            self.assertTrue(item["deliveryUncertain"])
            self.assertEqual(item["state"], "failed")
            with self.assertRaises(HTTPException) as err:
                self.queue_round(restored, ["review01"])
            self.assertIn("核对接收对话", err.exception.detail)
            review_thread.receipt(self.tasks, "demo", item["id"], "迟到回执")
            final = self.get()
            answer, = final["rounds"]
            self.assertEqual(answer["state"], "received")
            self.assertFalse(answer["deliveryUncertain"])
            with self.assertRaises(HTTPException):
                self.queue_round(final, ["review01"], retryUnconfirmed=True)

    def test_direct_thread_queue_and_receipt(self):
        import uuid
        import os
        thread = str(uuid.uuid4())
        old = self.send(self.get(), frame=0, text="私有测试意见")
        with patch.dict(os.environ, CODEX_THREAD_ID=thread, CODEX_APP_RUNTIME_CLI_PATH=str(self.spec)):
            review_thread.bind(self.tasks, "demo")
            with self.assertRaises(HTTPException):
                self.queue_round(old, ["review01"])
            sheet = self.get()
            self.assertTrue(sheet["destination"])
            deliver, *args = self.queue_round(sheet, ["review01"])
            with patch.object(review_thread.subprocess, "run", side_effect=[
                Mock(returncode=0, stdout="--resume"), Mock(returncode=0, stderr="")
            ]) as run:
                deliver(*args)
            cmd = run.call_args.args[0]
            self.assertEqual(run.call_args_list[0].args[0][1:], ["queue", "--help"])
            self.assertEqual(cmd[1:4], ["queue", "--thread", thread])
            self.assertIn("--resume", cmd)
            self.assertNotIn("私有测试意见", cmd[-1])
            queued = self.get()
            item = queued["rounds"][0]
            self.assertEqual(item["state"], "queued")
            with self.assertRaises(HTTPException):
                self.queue_round(queued, ["review01"])
            with patch.dict(os.environ, CODEX_THREAD_ID=str(uuid.uuid4())), self.assertRaises(ValueError):
                review_thread.receipt(self.tasks, "demo", item["id"], "其他对话")
            self.assertFalse(item["acknowledged"])
            data = review_thread.receipt(self.tasks, "demo", item["id"])
            read = self.get()
            self.assertTrue(read["rounds"][0]["acknowledged"])
            self.assertEqual(read["rounds"][0]["state"], "queued")
            review_thread.receipt(self.tasks, "demo", item["id"])
            self.assertEqual(self.get()["revision"], read["revision"])
            self.assertEqual(data["notes"][0]["text"], "私有测试意见")
            review_thread.receipt(self.tasks, "demo", item["id"], "清单")
            self.assertEqual(self.get()["rounds"][0]["state"], "received")
            with self.assertRaises(ValueError):
                review_thread.receipt(self.tasks, "demo", item["id"], "覆盖")
            review_thread.bind(self.tasks, "demo", clear=True)
            self.assertFalse(self.get()["destination"])

    def test_round_snapshot_and_mixed_feedback(self):
        thread = "11112222-3333-4444-8555-666677778888"
        review_thread.set_binding(self.tasks, "demo", thread)
        before = self.spec.read_bytes()
        sheet = self.send(self.get(), frame=4, text="字幕")
        doc = self.path.parent / "original.txt"
        doc.write_text("测试文档", encoding="utf-8")
        token = server.review_images.issue_ticket(doc, doc.stat())
        sheet = self.send(sheet, "import", "chat0001", text="微信\n[文档 1]", documents=[token], messageCount=2)
        doc.unlink()
        ids = ["review01", "chat0001"]
        for bad in [[], ["missing"], ids + ids]:
            with self.assertRaises((HTTPException, ValidationError)):
                self.queue_round(sheet, bad)
        with self.assertRaises(HTTPException):
            self.queue_round(sheet, ids, "cross-site")
        deliver, *args = self.queue_round(sheet, ids)
        self.assertEqual(self.get()["rounds"][0]["state"], "sending")
        with self.assertRaises(HTTPException):
            self.queue_round(self.get(), ids)
        with patch.object(review_thread, "queue_message") as queue:
            item = deliver(*args)
            queue.assert_called_once()
            self.assertIn("只读核对", queue.call_args.args[1])
        with patch.object(review_thread, "current_thread", return_value=thread):
            review_thread.receipt(self.tasks, "demo", item.id, "1. 修改字幕，待确认。")
        review_thread.set_binding(self.tasks, "demo", None)
        received = self.open()["get_review"]("demo")
        first = received["rounds"][0]
        self.assertEqual(first["state"], "received")
        self.assertEqual(first["reply"], "1. 修改字幕，待确认。")
        self.assertEqual(first["notes"][1]["messageCount"], 2)
        review_thread.set_binding(self.tasks, "demo", thread)
        with self.assertRaises(HTTPException):
            self.queue_round(self.get(), ids)
        edited = self.send(self.get(), "edit", text="新意见")
        after = self.send(edited, "delete", "chat0001")
        self.assertEqual(after["rounds"][0], first)
        name = first["notes"][1]["documents"][0]
        self.assertIn("测试文档", str(self.routes["review_media"]("demo", name)))
        self.assertEqual(before, self.spec.read_bytes())

    def test_unbound_review_rejects_empty_forged_and_stale_destinations(self):
        sheet = self.send(self.get(), frame=20, text="离线保存")
        before = self.path.read_bytes()
        thread = "11112222-3333-4444-8555-666677778888"
        review_thread.set_binding(self.tasks, "demo", thread)
        connected = self.get()
        review_thread.set_binding(self.tasks, "demo", None)
        for snapshot in (sheet, dict(sheet, destination="other"), connected):
            with self.assertRaises(HTTPException) as err:
                self.queue_round(snapshot, ["review01"])
            self.assertEqual(err.exception.status_code, 409)
            self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.get()["rounds"], [])

    def test_disconnect_before_delivery_preserves_notes_and_allows_explicit_retry(self):
        thread = "11112222-3333-4444-8555-666677778888"
        review_thread.set_binding(self.tasks, "demo", thread)
        sheet = self.send(self.get(), frame=20, text="保留原文")
        deliver, *args = self.queue_round(sheet, ["review01"])
        review_thread.set_binding(self.tasks, "demo", None)
        with patch.object(review_thread, "queue_message") as queue:
            deliver(*args)
            queue.assert_not_called()
        failed = self.get()
        self.assertEqual(failed["rounds"][0]["state"], "failed")
        self.assertEqual(sheet["notes"], failed["notes"])
        review_thread.set_binding(self.tasks, "demo", thread)
        deliver, *args = self.queue_round(self.get(), ["review01"])
        with patch.object(review_thread, "queue_message") as queue:
            deliver(*args)
            queue.assert_called_once()
        self.assertEqual(self.get()["rounds"][1]["state"], "queued")

    def test_review_launch_failure_does_not_echo_feedback(self):
        review_thread.set_binding(self.tasks, "demo", "11112222-3333-4444-8555-666677778888")
        sheet = self.send(self.get(), frame=0, text="测试隐私文字")
        deliver, *args = self.queue_round(sheet, ["review01"])
        result = Mock(returncode=1, stderr="测试隐私文字")
        with patch.object(review_rounds.codex_queue, "executable", return_value="codex"), \
                patch.object(review_rounds.codex_queue, "supports_resume", return_value=False), \
                patch.object(review_rounds.subprocess, "run", return_value=result):
            deliver(*args)
        receipt = self.get()["rounds"][0]
        self.assertEqual(receipt["state"], "failed")
        self.assertIn("连接 Agent", receipt["reply"])
        self.assertNotIn("隐私", receipt["reply"])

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
