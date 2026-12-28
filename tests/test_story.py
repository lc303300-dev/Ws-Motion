"""Story, timeline and feedback share the same stable IDs and project revision."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException
from motionforge.io import atomic_json
from motionforge.schema import Project, read_spec
from motionforge.studio import review_thread, server, story, story_api
from motionforge.studio.cut_agent import dry_run_preview
from motionforge.studio.cut_edits import compile_edits
from motionforge.studio.state import apply_patch
from motionforge.versions import create_version
from motionforge.workspace import project_data


def example():
    doc = read_spec(server.TASKS / "_template/project/spec.json")
    doc["meta"].update(title="潮汐之旅", duration=6, fps=25)
    doc["compositions"]["main"].update(duration=6, layers=[
        {"id": "two", "type": "video", "in": 2, "out": 4, "assetId": "a", "name": "第二镜"},
        {"id": "one", "type": "video", "in": 0, "out": 2, "assetId": "a", "name": "第一镜"},
    ])
    doc["assets"] = {k: dict(type="video", src=k+".mp4", duration=2, fps=25) for k in "abc"}
    doc["assets"]["ref"] = dict(type="image", src="ref.webp")
    return doc


def plan():
    return [dict(op="storyShot", id="door", title="门外", layerId="one", summary="沿着雨后的街道向前。"),
            dict(op="storyShot", id="open", title="推门", layerId="two", scene="走廊", characters=["小叶"]),
            dict(op="storyShot", id="back", title="回头"),
            dict(op="storyTake", shot="open", take=dict(id="A", assetId="a", prompt="侧面", taskId="task1")),
            dict(op="storyTake", shot="open", take=dict(id="B", assetId="b", prompt="背面", taskId="task2",
                 refs=[dict(assetId="ref", label="场景")])),
            dict(op="storyTake", shot="back", take=dict(id="C", status="generating", progress=17, taskId="task3"))]


class StoryTests(unittest.TestCase):
    def setUp(self):
        cache = server.TASKS / "_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.tasks = Path(tmp.name).resolve() / "tasks"
        self.path = self.tasks / "demo/project/spec.json"
        self.original = example()
        self.doc, ops, changed, _ = compile_edits(self.original, plan())
        self.assertEqual(apply_patch(self.original, ops), self.doc)
        self.assertEqual(len(dry_run_preview(self.doc, plan(), changed)["story"]), 3)
        atomic_json(self.path, self.doc)
        for asset in self.doc["assets"].values():
            (self.path.parent / asset["src"]).touch()
        self.routes = {r.endpoint.__name__:r.endpoint for r in server.create_app(
            self.path, tasks=self.tasks).routes if hasattr(r, "endpoint")}
        self.get = self.routes["get_story"]
        self.assertEqual(self.get()["project"], "demo")

    def decide(self, op, take, dry=False, state=None):
        now = state or self.get()
        return self.routes["decide_story"](story_api.Decision(
            op=op, shot="open", takeId=take, revision=now["revision"],
            fingerprint=now["fingerprint"], dryRun=dry), "demo")

    def test_automatic_order_then_async_completion(self):
        self.assertEqual([s["layerId"] for s in story.board(self.original)], ["one", "two"])
        self.assertNotIn("story", self.original)
        self.decide("storyPick", "B")
        doc = read_spec(self.path)
        new, *_ = compile_edits(doc, [dict(op="storyTake", shot="back", take=dict(
            id="C", status="ready", assetId="c", progress=100))])
        atomic_json(self.path, new)
        shots = self.get()["shots"]
        self.assertEqual([s["id"] for s in shots], ["door", "open", "back"])
        self.assertEqual(shots[1]["selected"], "B")
        self.assertIsNone(shots[2]["selected"])
        self.assertEqual(shots[2]["takes"][0]["taskId"], "task3")
        self.assertEqual(project_data("story", self.path, "demo", self.tasks)["back"], shots[2])
        ordered, *_ = compile_edits(new, [dict(op="storyOrder", ids=["back","door","open"])])
        self.assertEqual(ordered["story"][0]["id"], "back")

    def test_selection_sync_conflict_version_and_undo(self):
        before = self.get()
        self.assertTrue(self.get(since=before["cursor"])["unchanged"])
        self.assertEqual(self.decide("storyPick", "B", dry=True)["selected"], "B")
        self.assertEqual(self.get(), before)
        self.decide("storyPick", "B")
        self.assertEqual(self.get()["shots"][1]["clip"]["assetId"], "a")
        with self.assertRaises(HTTPException) as err:
            self.decide("storyPick", "A", state=before)
        self.assertEqual(err.exception.status_code, 409)
        create_version(self.path, "保留")
        self.assertEqual(self.decide("storySync", "B")["changed"], ["layer:two"])
        self.assertEqual(read_spec(self.path)["compositions"]["main"]["layers"][0]["assetId"], "b")
        self.assertEqual(self.get("demo/versions/保留")["shots"][1]["clip"]["assetId"], "a")
        now = self.get()
        self.routes["undo"](server.Revision(**now), "demo")
        self.assertEqual(self.get()["shots"][1]["clip"]["assetId"], "a")
        self.assertEqual(self.get()["shots"][1]["selected"], "B")

    def test_invalid_and_missing_material(self):
        for e in [dict(op="storyTake", shot="open", take=dict(id="B",assetId="c")),
                  dict(op="storyTake", shot="open", take=dict(id="extra",taskId="task1",assetId="b")),
                  dict(op="storyTake", shot="open", take=dict(id="extra",assetId="missing")),
                  dict(op="storyPick", shot="back", takeId="C"),
                  dict(op="storySync", shot="open", takeId="B"),
                  dict(op="storyOrder", ids=["door","back","back"])]:
            with self.subTest(e=e), self.assertRaises(ValueError):
                compile_edits(self.doc, [e])
        self.doc["assets"]["b"]["duration"] = 1
        atomic_json(self.path, self.doc)
        self.decide("storyPick", "B")
        with self.assertRaisesRegex(HTTPException, "原片余量不足"):
            self.decide("storySync", "B")
        self.assertEqual(self.get()["shots"][1]["clip"]["assetId"], "a")

    def test_auto_board_keeps_following_cut_after_pick(self):
        first = story.board(self.original)[0]
        picked, *_ = compile_edits(self.original, [dict(op="storyPick", shot=first["id"],
                                                       takeId=first["takes"][0]["id"])])
        layers = picked["compositions"]["main"]["layers"]
        layers[1]["name"] = "改名"
        layers.append({"id":"tail", "type":"video", "assetId":"b", "in":4, "out":6})
        shots = story.board(picked)
        self.assertEqual(shots[0]["title"], "改名")
        self.assertEqual(shots[0]["selected"], first["takes"][0]["id"])
        self.assertEqual(shots[2]["layerId"], "tail")
        layers.pop(1)
        self.assertIsNone(story.board(picked)[-1]["clip"])

    def test_task_result_and_assembly(self):
        self.original["compositions"]["main"]["layers"] = []
        self.original["audio"] = {"tracks":[]}
        self.original["adjustments"] = []
        edits = [dict(op="storyShot", id="first", title="第一镜"),
                 dict(op="storyShot", id="second", title="第二镜"),
                 dict(op="storyTake", shot="first", take=dict(id="A", status="generating", taskId="t1")),
                 dict(op="storyTake", shot="second", take=dict(id="A", status="pending", taskId="t2")),
                 dict(op="storyResult", taskId="t2", assetId="ref"),
                 dict(op="storyResult", taskId="t1", assetId="a"),
                 dict(op="storyPick", shot="first", takeId="A"),
                 dict(op="storyPick", shot="second", takeId="A")]
        doc, *_ = compile_edits(self.original, edits)
        self.assertTrue(story.can_assemble(doc))
        self.assertFalse(compile_edits(doc, [edits[4]])[1])
        atomic_json(self.path, doc)
        state = self.get()
        args = dict(op="storyAssemble", shot="", takeId=None, revision=state["revision"],
                    fingerprint=state["fingerprint"])
        action = self.routes["decide_story"]
        self.assertEqual(action(story_api.Decision(**args), "demo")["duration"], 5)
        self.assertTrue(self.get()["canAssemble"])
        action(story_api.Decision(**args, dryRun=False), "demo")
        result = self.get()
        self.assertFalse(result["canAssemble"])
        self.assertEqual([s["clip"]["assetId"] for s in result["shots"]], ["a", "ref"])
        self.assertEqual(result["shots"][1]["clip"]["start"], 2)
        with self.assertRaises(ValueError):
            compile_edits(read_spec(self.path), [dict(op="storyAssemble")])

    @staticmethod
    def local_request():
        request = Mock(base_url="http://127.0.0.1:8775/", headers={
            "origin":"http://127.0.0.1:8775", "sec-fetch-site":"same-origin"})
        request.client.host = request.url.hostname = "127.0.0.1"
        return request

    @patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
    @patch.object(review_thread, "queue_message", side_effect=RuntimeError("投递失败"))
    def test_failed_message_preserves_feedback_and_checks_context(self, queue):
        review_thread.bind(self.tasks, "demo")
        state = self.get()
        payload = story_api.Message(shot="open", takeId="A", requestId="b"*32, seconds=1,
            text="保留手势", destination=state["destination"], fingerprint=state["fingerprint"])
        send = self.routes["story_message"]
        foreign = self.local_request()
        foreign.headers["sec-fetch-site"] = "cross-site"
        with self.assertRaises(HTTPException) as err:
            send(foreign, "demo", payload)
        self.assertEqual(err.exception.status_code, 403)
        for delta in [dict(destination="stale"), dict(seconds=5), dict(fingerprint="stale"),dict(takeId="gone")]:
            with self.assertRaises(HTTPException):
                send(self.local_request(), "demo", payload.model_copy(update=delta))
        self.assertFalse(self.get()["rounds"])
        queue.assert_not_called()
        with self.assertRaises(HTTPException) as err:
            send(self.local_request(), "demo", payload)
        self.assertEqual(err.exception.status_code, 503)
        item, = self.get()["rounds"]
        self.assertEqual((item["text"], item["state"], item["reply"]), ("保留手势", "failed", "投递失败"))

    @patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
    @patch.object(review_thread, "queue_message")
    def test_receipt_stays_with_source(self, queue):
        request = self.local_request()
        review_thread.bind(self.tasks, "demo")
        self.decide("storyPick", "B")
        state = self.get()
        payload = story_api.Message(shot="open", takeId="B", requestId="a"*32, seconds=1.8,
            text="这里慢一点", destination=state["destination"], fingerprint=state["fingerprint"])
        send = self.routes["story_message"]
        item = send(request, "demo", payload)["receipt"]
        self.assertNotIn(payload.text, queue.call_args.args[1])
        self.assertIn("剧情画布", queue.call_args.args[1])
        with self.assertRaises(HTTPException):
            send(request, "demo", payload)
        self.assertEqual(queue.call_count, 1)
        self.decide("storyPick", "A")
        self.assertEqual(self.get()["rounds"][0]["state"], "queued")
        snap = review_thread.receipt(self.tasks, "demo", item)
        self.assertEqual(snap["frame"], 45)
        self.assertEqual(snap["take"]["prompt"], "背面")
        self.assertEqual(snap["take"]["refs"][0]["assetId"], "ref")
        self.assertTrue(self.get()["rounds"][0]["acknowledged"])
        review_thread.receipt(self.tasks, "demo", item, "测试收到")
        self.assertEqual(self.get()["rounds"][0]["reply"], "测试收到")
        self.assertEqual(len(self.routes["get_review"]("demo")["rounds"]), 1)
        self.assertEqual(self.get()["shots"][1]["selected"], "A")

    def stamp(self):
        state = self.get()
        return dict(fingerprint=state["fingerprint"], revision=state["revision"])

    def test_plan_preserves_automatic_timeline(self):
        from motionforge.drama import HEADER
        atomic_json(self.path,self.original)
        before = self.get()
        append = self.routes["append_story_plan"]
        payload = story_api.Plan(mode="shots",content="新的镜头\n\n尾声",requestId="9"*32,**self.stamp())
        preview = append(self.local_request(),"demo",payload)
        self.assertEqual(preview["count"],2)
        self.assertEqual(before,self.get())
        append(self.local_request(),"demo",payload.model_copy(update={"dryRun":False}))
        self.assertEqual(before["shots"],self.get()["shots"][:2])
        self.assertEqual(preview["first"],self.get()["shots"][2]["id"])
        script = "| " + " | ".join(HEADER) + " |\n| T01 | 1-3 | 8s | 卧室 | 1 | 全景 | 否 | - | 3 | 2 | 通过 |"
        drama=story_api.Plan(mode="drama",content=script,episode="第二集",requestId="e"*32,**self.stamp())
        self.assertEqual(append(self.local_request(),"demo",drama)["count"],1)
        append(self.local_request(),"demo",drama.model_copy(update={"dryRun":False}))
        self.assertEqual(self.get()["shots"][-1]["scene"],"卧室")
        with self.assertRaises(HTTPException):
            append(self.local_request(),"demo",drama.model_copy(update=self.stamp()))
        self.assertEqual(before["shots"],self.get()["shots"][:2])

    @patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
    @patch.object(review_thread, "queue_message")
    def test_segment_notes_and_boundaries(self, queue):
        review_thread.bind(self.tasks, "demo")
        one = dict(start=0, end=.5, id="one", title="走到门口")
        two = dict(start=.5, end=1.25, id="two", title="推开门")
        three = dict(start=1.25, end=2, id="three", title="转身")
        parts = [one, two, three]
        payload = story_api.Decision(op="storySegments", shot="open", takeId="B",
                                     segments=parts, trim=dict(start=.5,end=1.25), **self.stamp())
        action = self.routes["decide_story"]
        action(payload,"demo")
        self.assertFalse(self.get()["shots"][1]["takes"][1]["segments"])
        action(payload.model_copy(update=dict(dryRun=False)),"demo")
        current = self.get()
        shot = current["shots"][1]
        self.assertEqual(shot["takes"][1]["segments"],parts)
        self.assertEqual(shot["clip"]["assetId"],"a")
        self.assertEqual(shot["takes"][1]["trim"],dict(start=.5,end=1.25))
        for invalid in [[one,one],[two,one],[one,dict(two,start=.3)],[one,dict(two,end=3)]]:
            with self.assertRaises(ValueError):
                compile_edits(self.doc, [dict(op="storySegments",shot="open",takeId="B",segments=invalid)])
        note = story_api.Message(shot="open",takeId="B",requestId="d"*32,seconds=.75,
            text="停顿一下",segment=two,destination=current["destination"],fingerprint=current["fingerprint"])
        send = self.routes["story_message"]
        for bad in (dict(seconds=1.75),dict(takeId="A"),dict(segment=dict(two,title="错误"))):
            with self.assertRaises(HTTPException):
                send(self.local_request(),"demo",story_api.Message(**{**note.model_dump(),**bad}))
        queue.assert_not_called()
        item = send(self.local_request(),"demo",note)["receipt"]
        context = review_thread.receipt(self.tasks,"demo",item)
        self.assertEqual(context["segment"],two)
        self.assertEqual(self.get()["rounds"][0]["segment"],two)
        self.assertNotIn("takes",context["shot"])
        self.assertNotIn("resources",context["shot"])

    def test_trim_only_affects_new_assembly(self):
        doc = self.original
        doc["compositions"]["main"]["layers"] = []
        doc.update(audio={"tracks":[]},adjustments=[])
        edits = [dict(op="storyShot",id="first",title="第一镜"),
                 dict(op="storyTake",shot="first",take=dict(id="A",assetId="a")),
                 dict(op="storySegments",shot="first",takeId="A",trim=dict(start=.4,end=1.6)),
                 dict(op="storyPick",shot="first",takeId="A"),dict(op="storyAssemble")]
        made, *_ = compile_edits(doc, edits)
        item = made["compositions"]["main"]["layers"][0]
        self.assertAlmostEqual(item["mediaStart"],.4)
        self.assertAlmostEqual(item["out"],1.2)
        self.assertEqual(made["assets"]["a"]["duration"],2)

    @patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
    @patch.object(review_thread, "queue_message")
    def test_batch_one_delivery_many_images(self,queue):
        review_thread.bind(self.tasks,"demo")
        self.decide("storyPick","A")
        params = dict(requestId="3"*32,shots=["door","open"],count=2,batch="冬日",
                      ratio="16:9",prompt="统一用柔和的晨光",destination=self.get()["destination"],**self.stamp())
        action = self.routes["request_story_images"]
        def build(**extra):
            return story_api.ImageRequest(**{**params,**extra})
        trial = action(self.local_request(),"demo",build(send=True))
        self.assertEqual(len(trial["taskIds"]),4)
        self.assertFalse(self.get()["shots"][0]["resources"])
        with self.assertRaises(HTTPException):
            action(self.local_request(),"demo",build(send=True,dryRun=False,destination="wrong"))
        queue.assert_not_called()
        sent = action(self.local_request(),"demo",build(send=True,dryRun=False))
        self.assertTrue(sent["queued"])
        self.assertEqual(sent["taskIds"],trial["taskIds"])
        self.assertEqual(queue.call_count,1)
        self.assertNotIn(params["prompt"],queue.call_args.args[1])
        self.assertIn("storyFiles",queue.call_args.args[1])
        after = self.get()
        self.assertEqual(after["batches"][0]["taskIds"],sent["taskIds"])
        self.assertEqual(after["shots"][1]["resources"][1]["refs"][0]["assetId"],"a")
        self.assertEqual(after["shots"][1]["resources"][1]["originProject"],"demo")
        create_version(self.path,"保留原版")
        fork=self.get("demo/versions/保留原版")
        self.assertEqual(fork["versionName"],"保留原版")
        self.assertEqual(fork["shots"][1]["resources"][1]["originProject"],"demo")
        self.assertFalse(fork["batches"])
        self.assertEqual(after["shots"][1]["selected"],"A")
        self.assertEqual(after["rounds"],[])
        with self.assertRaises(HTTPException):
            action(self.local_request(),"demo",build(send=True,dryRun=False))
        result = action(self.local_request(),"demo",build(dryRun=False,requestId="4"*32,**self.stamp()))
        self.assertFalse(result["queued"])
        self.assertEqual(queue.call_count,1)
        self.assertEqual(len(self.get()["shots"][0]["resources"]),4)
        snap = review_thread.receipt(self.tasks,"demo",sent["receipt"])
        self.assertEqual(snap["taskIds"],sent["taskIds"])

    def test_drama_groups_checked_before_import(self):
        from motionforge.drama import BLOCKS, HEADER
        script = "| " + " | ".join(HEADER) + " |\n| T01 | 1-3 | 8s | 卧室 | 1 | 全景 | 否 | - | 3 | 2 | 通过 |"
        shots = "\n".join(["镜头一（0-2秒）：全景 @图片1 对视","镜头二（2-6秒）：特写，转身","镜头三（6-8秒）：关门"])
        fields = dict.fromkeys(BLOCKS,"内容")
        fields.update(镜头=shots,画面内容="人物进入房间后抬头。"*160)
        prompts = "===T01===\n"+"\n".join("【"+k+"】\n"+v for k,v in fields.items())+"\n【声音】关门声"
        edit = dict(op="storyDrama",episode="第一集",characters=["小明"],script=script,prompts=prompts)
        doc,*_ = compile_edits(self.doc,[edit])
        shot = story.board(doc)[-1]
        self.assertEqual((shot["episode"],shot["scene"],shot["characters"]),("第一集","卧室",["小明"]))
        take = shot["takes"][0]
        self.assertEqual(take["status"],"pending")
        self.assertEqual(take["segments"][1],dict(id="S002",title="特写，转身",start=2,end=6))
        with self.assertRaises(ValueError):
            compile_edits(self.doc,[dict(edit,script=script.replace("1-3","2-4"))])
        with self.assertRaises(ValueError):
            compile_edits(self.doc,[dict(edit,prompts=prompts.replace("6-8","6-10"))])

    def history_fixture(self):
        import av
        import numpy as np
        folder = self.tasks / "demo/02-work/film"
        folder.mkdir(parents=True)
        record = dict(submit="tasks-008",node="local-node",name="当年原片",prompt="柔和晨光")
        atomic_json(folder/"archive.json",record)
        atomic_json(folder/"unrelated.json",dict(submit="ignored"))
        atomic_json(folder/"missing.json",dict(record,submit="no-file"))
        with av.open(str(folder/"archive.mp4"),mode="w") as container:
            stream=container.add_stream("mpeg4",rate=25)
            stream.width,stream.height,stream.pix_fmt=96,64,"yuv420p"
            for n in range(200):
                pixels=np.full((64,96,3),20 if n<50 else 220 if n<150 else 70,dtype=np.uint8)
                for packet in stream.encode(av.VideoFrame.from_ndarray(pixels,format="rgb24")):
                    container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)
        listing = self.routes["story_library_index"]("demo")
        self.assertTrue(self.routes["story_library_index"]("demo",listing["cursor"])["unchanged"])
        archive, = listing["history"]
        self.assertEqual(archive["taskId"],record["submit"])
        self.assertEqual(archive["prompt"],record["prompt"])
        self.assertNotIn("path",archive)
        return folder,archive,record

    def test_board_still_shares_existing_proxy_and_rejects_stale_revision(self):
        from motionforge.core.media_video import generate_proxy
        from scripts.clock_cards import clock_cards

        source = clock_cards(self.path.parent / "a.mp4", 50, fps=25)
        generate_proxy(source, self.path.parent / ".cache/proxy")
        state = self.get()
        render = self.routes["story_frame"]
        with patch.object(server, "encode_preview", wraps=server.encode_preview) as encoder:
            with patch("motionforge.renderer.skia_engine.Renderer", wraps=server.Renderer) as renderer:
                first = render("demo", "door", state["revision"])
                again = render("demo", "door", state["revision"])
                self.assertTrue(first.body.startswith(b"\xff\xd8"))
                self.assertEqual(first.body, again.body)
                self.assertEqual(encoder.call_count, 1)
                self.assertIn("a", renderer.call_args.kwargs["proxy_paths"])
        stamp = source.stat()
        other = source.with_name("replacement.mp4")
        other.write_bytes(source.read_bytes())
        os.utime(other, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        other.replace(source)
        with self.assertRaises(HTTPException) as stale:
            render("demo", "door", state["revision"])
        self.assertEqual(stale.exception.status_code, 409)
        self.assertNotEqual(self.get()["mediaGeneration"], state["mediaGeneration"])

    def test_history_detects_equal_size_replacements_and_refreshes_the_cursor(self):
        folder, original, receipt = self.history_fixture()
        index = self.routes["story_library_index"]
        state = index("demo")
        media = folder / "archive.mp4"
        replacement = folder / "new.mp4"
        stat = media.stat()
        replacement.write_bytes(media.read_bytes())
        os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        replacement.replace(media)
        with self.assertRaises(HTTPException):
            self.routes["historical_media"]("demo", original["key"])
        fresh = index("demo", since=state["cursor"])
        self.assertEqual(fresh["history"][0]["key"], original["key"])
        self.assertNotEqual(fresh["history"][0]["sourceRevision"], original["sourceRevision"])
        for route in ("historical_media", "story_thumbnail"):
            with self.assertRaises(HTTPException):
                self.routes[route]("demo", original["key"], sourceRevision=original["sourceRevision"])
        with self.assertRaises(HTTPException) as stale:
            self.routes["detect_story"]("demo", key=original["key"], fingerprint=self.stamp()["fingerprint"],
                                       sourceRevision=original["sourceRevision"])
        self.assertEqual(stale.exception.status_code, 409)
        record = folder / "archive.json"
        stat = record.stat()
        atomic_json(record, dict(receipt, prompt="雨后阳光"))
        self.assertEqual(stat.st_size, record.stat().st_size)
        os.utime(record, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        latest = index("demo", since=fresh["cursor"])
        self.assertEqual(latest["history"][0]["prompt"], "雨后阳光")
        self.assertNotEqual(fresh["history"][0]["sourceRevision"], latest["history"][0]["sourceRevision"])
        payload = story_api.Attachment(shot="back", key=original["key"], **self.stamp(), dryRun=False,
                                       sourceRevision=fresh["history"][0]["sourceRevision"])
        with self.assertRaises(HTTPException) as stale:
            self.routes["attach_story"]("demo", payload, self.local_request())
        self.assertEqual(stale.exception.status_code, 409)
        self.assertFalse((self.path.parent/"assets/story").exists())

    def test_registration_reuses_source_read_but_checks_copy_and_late_collisions(self):
        from motionforge.studio import story_library
        folder, archive, _ = self.history_fixture()
        payload = story_api.Attachment(shot="back", key=archive["key"], **self.stamp(),
                                       sourceRevision=archive["sourceRevision"])
        attach = self.routes["attach_story"]
        with patch.object(story_library, "file_digest", wraps=story_library.file_digest) as digest:
            attach("demo", payload, self.local_request())
            attach("demo", payload.model_copy(update={"dryRun": False}), self.local_request())
            paths = [call.args[0] for call in digest.call_args_list]
            self.assertEqual(paths.count(folder/"archive.mp4"), 1)
            self.assertEqual(sum(p.suffix == ".part" for p in paths), 1)
        destination = folder / "claimed.png"
        source = folder / "archive.mp4"
        copies = {destination: (source, story_library.fingerprint(source))}

        def arrive(temp, target):
            target.write_bytes(b"unrelated")
            raise FileExistsError

        with patch.object(story_library, "publish_new", side_effect=arrive):
            with self.assertRaises(ValueError):
                story_library.copy_results(copies)
        self.assertEqual(destination.read_bytes(), b"unrelated")
        self.assertFalse(list(folder.glob("*.part")))

    def test_source_link_is_exact_without_registering_a_take(self):
        from motionforge.studio.cut_agent import Studio
        _, original, record = self.history_fixture()
        studio = Mock(key="demo", port=8765)
        studio.state = dict(projectId="demo", spec=self.doc, canUndo=False, canRedo=False, **self.stamp())
        studio.call.return_value = self.routes["story_library_index"]("demo")
        for key in (record["submit"], original["key"]):
            found = Studio.run(studio, dict(action="storyInbox", mode="dreamina", key=key))
            self.assertEqual(found["total"], 1)
            self.assertIn("source=" + original["key"], found["url"])
        missing = Studio.run(studio, dict(action="storyInbox", mode="dreamina", key="missing"))
        self.assertEqual(missing["items"], [])
        self.assertNotIn("source=", missing["url"])
        self.assertEqual(read_spec(self.path), self.doc)

    def test_unplanned_timeline_pick_is_reversible(self):
        _, original, _ = self.history_fixture()
        atomic_json(self.path, self.original)
        before = self.get()
        chosen = before["shots"][1]
        payload = story_api.Attachment(shot=chosen["id"], key=original["key"], adopt=True, **self.stamp())
        attach = self.routes["attach_story"]
        attach("demo", payload, self.local_request())
        self.assertEqual(self.get(), before)
        result = attach("demo", payload.model_copy(update=dict(dryRun=False)), self.local_request())
        after = self.get()
        self.assertFalse(after["planned"])
        self.assertEqual(after["shots"][1]["selected"], result["takeId"])
        self.assertEqual(after["shots"][1]["clip"], chosen["clip"])
        self.assertEqual(after["shots"][0], before["shots"][0])
        self.routes["undo"](server.Revision(**after), "demo")
        self.assertEqual(read_spec(self.path), self.original)

    def test_historical_video_detection_registration_and_undo(self):
        folder,archive,record=self.history_fixture()
        serve=self.routes["historical_media"]
        self.assertEqual(serve("demo",archive["key"]).media_type,"video/mp4")
        with self.assertRaises(HTTPException):
            serve("demo","../archive.mp4")
        payload=story_api.Attachment(shot="back",key=archive["key"],**self.stamp())
        attach=self.routes["attach_story"]
        trial=attach("demo",payload,self.local_request())
        self.assertFalse((self.path.parent/"assets/story").exists())
        result=attach("demo",payload.model_copy(update=dict(dryRun=False)),self.local_request())
        self.assertEqual(result["takeId"],trial["takeId"])
        now=self.get()
        take=now["shots"][2]["takes"][-1]
        self.assertEqual(take["kind"],"video")
        self.assertEqual(take["provider"],"即梦")
        self.assertEqual(take["duration"],8)
        self.assertIsNone(now["shots"][2]["selected"])
        result=self.routes["detect_story"]("demo","back",take["id"],now["fingerprint"])
        self.assertEqual(result["cuts"],[2,6])
        self.routes["undo"](server.Revision(**now),"demo")
        self.assertEqual(self.get()["shots"][2]["takes"][-1]["id"],"C")
        self.assertTrue((folder/"archive.mp4").exists())
        known, *_ = compile_edits(self.doc,[dict(op="storyTake",shot="back",take=dict(
            id="C",submitId=record["submit"],provider="即梦"))])
        atomic_json(self.path,known)
        payload=payload.model_copy(update={"dryRun":False,**self.stamp()})
        result=attach("demo",payload,self.local_request())
        self.assertEqual(result["takeId"],"C")
        take,=self.get()["shots"][2]["takes"]
        self.assertEqual((take["taskId"],take["status"]),("task3","ready"))

    @patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
    @patch.object(review_thread, "queue_message")
    def test_original_feedback_before_assigning_shot(self,queue):
        folder,archive,record=self.history_fixture()
        review_thread.bind(self.tasks,"demo")
        before=self.get()
        preview=self.routes["story_thumbnail"]
        self.assertTrue(preview("demo",archive["key"]).body.startswith(b"\xff\xd8"))
        with self.assertRaises(HTTPException):
            preview("demo","../file")
        detection=self.routes["detect_story"]("demo",key=archive["key"],fingerprint=before["fingerprint"])
        self.assertEqual(detection["cuts"],[2,6])
        send=self.routes["story_message"]
        args=dict(sourceKey=archive["key"],seconds=3.2,segment=dict(id="b",title="第二镜",start=2,end=6),
                  text="慢一点",protect="保留原声",requestId="e"*32,
                  destination=before["destination"],fingerprint=before["fingerprint"])
        for delta in (dict(seconds=1),dict(seconds=12),dict(sourceKey="0"*24),dict(destination="other"),
                      dict(sourceRevision="0"*24)):
            with self.assertRaises(HTTPException):
                send(self.local_request(),"demo",story_api.SourceMessage(**{**args,**delta}))
        queue.assert_not_called()
        body=story_api.SourceMessage(**args)
        result=send(self.local_request(),"demo",body)
        note=review_thread.receipt(self.tasks,"demo",result["receipt"])
        self.assertIsNone(note["shot"])
        self.assertEqual((note["take"]["taskId"],note["frame"],note["sourceKey"]),(record["submit"],80,archive["key"]))
        self.assertEqual(note["segment"]["title"],"第二镜")
        with self.assertRaises(HTTPException):
            send(self.local_request(),"demo",body)
        self.assertEqual(queue.call_count,1)
        self.assertEqual(self.get()["rounds"][0]["sourceKey"],archive["key"])
        self.assertEqual(self.get()["fingerprint"],before["fingerprint"])
        self.assertFalse((self.path.parent/"assets/story").exists())
        (folder/"archive.mp4").unlink()
        with self.assertRaises(HTTPException):
            send(self.local_request(),"demo",body.model_copy(update={"requestId":"a"*32}))

    def test_one_step_adopt_original_and_segments(self):
        _,archive,_=self.history_fixture()
        attach=self.routes["attach_story"]
        args=dict(shot="back",key=archive["key"],adopt=True,**self.stamp(),
                  segments=[dict(id="second",title="第二镜",start=2,end=6)],trim=dict(start=2,end=6))
        with self.assertRaises(HTTPException):
            attach("demo",story_api.Attachment(**args,purpose="reference"),self.local_request())
        trial=attach("demo",story_api.Attachment(**args),self.local_request())
        self.assertFalse((self.path.parent/"assets/story").exists())
        original=read_spec(self.path)
        answer=attach("demo",story_api.Attachment(**args,dryRun=False),self.local_request())
        self.assertEqual(answer["takeId"],trial["takeId"])
        after=self.get()
        result=after["shots"][2]
        self.assertEqual(result["selected"],answer["takeId"])
        self.assertEqual(result["takes"][-1]["trim"],args["trim"])
        self.assertEqual(result["takes"][-1]["segments"],args["segments"])
        self.assertEqual(read_spec(self.path)["compositions"],original["compositions"])
        self.routes["undo"](server.Revision(**after),"demo")
        self.assertEqual(read_spec(self.path),original)

    def test_c12_trace_original_branch_from_delivery_and_reject_replacements(self):
        from motionforge.versions import delivery_for
        from motionforge.studio.story_trace import capture
        doc=self.doc
        doc["meta"].update(fps=60,duration=20)
        doc["compositions"]["main"]["duration"]=20
        atomic_json(self.path,doc)
        branch=create_version(self.path,"原帧版3")
        doc["meta"]["duration"]=doc["compositions"]["main"]["duration"]=15.5
        doc["assets"]["fx"]=dict(type="audio",src="fx.wav",duration=5)
        doc["audio"]=dict(tracks=[dict(id=f"s{n}",assetId="fx",start=n,dur=1,group="SFX") for n in range(6)])
        doc["audio"]["tracks"].append(dict(id="music",assetId="fx",dur=1,group="BGM",enabled=False))
        atomic_json(branch,doc)
        key="demo/versions/原帧版3"
        digest=self.get(key)["fingerprint"]
        file=delivery_for(branch)/"无音乐-2K.mp4"
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_bytes(b"sample")
        verification={"pass":True,"fullDecode":{"frames":930}}
        verification["storyOrigin"]=capture(Project.model_validate(doc),key,3,digest,file,verification)
        atomic_json(file.with_suffix(".verify.json"),verification)
        lookup=self.routes["story_deliveries"]
        item,=lookup("demo",file.name)["items"]
        self.assertEqual(item["state"],"verified")
        self.assertEqual((item["owner"],item["duration"],item["frames"],item["revision"]),(key,15.5,930,3))
        self.assertEqual((item["effects"],item["music"],len(item["tracks"])),(6,0,6))
        self.assertEqual(read_spec(self.path)["meta"]["duration"],20)
        file.write_bytes(b"other!")
        self.assertEqual(lookup("demo",item["key"])["items"][0]["state"],"changed")
        file.unlink()
        self.assertEqual(lookup("demo",item["key"])["items"][0]["state"],"missing")
        self.assertFalse(lookup("demo","unknown.mp4")["items"])

    def test_preview_only_resolves_current_family_and_current_files(self):
        from motionforge.versions import delivery_for
        branch=create_version(self.path,"B01")
        folder=delivery_for(branch)
        folder.mkdir(parents=True,exist_ok=True)
        film=folder/"对照 1.m4v"
        film.write_bytes(b"example")
        (folder/"_working.mp4").write_bytes(b"private")
        (folder/"unrelated.txt").write_bytes(b"ignore")
        (folder/"assets").mkdir()
        (folder/"assets"/"title.mov").write_bytes(b"private")
        lookup=self.routes["story_deliveries"]
        movie=self.routes["story_movie"]
        item,=lookup("demo")["items"]
        self.assertEqual((item["state"],item["owner"]),("unverified","demo/versions/B01"))
        with patch("motionforge.studio.story_trace._files", side_effect=AssertionError):
            response=movie("demo",item["preview"])
            self.assertEqual(movie("demo/versions/B01",item["preview"]).path, film)
        self.assertEqual(response.path,film)
        self.assertEqual(response.media_type,"video/mp4")
        self.assertEqual(response.headers["X-Content-Type-Options"],"nosniff")
        film.write_bytes(b"replaced")
        for key in (str(film),film.name,item["key"],item["preview"],"../other.mp4"):
            with self.assertRaises(HTTPException) as exc:
                movie("demo",key)
            self.assertEqual(exc.exception.status_code,404)
        new,=lookup("demo")["items"]
        self.assertNotEqual(new["preview"],item["preview"])
        self.assertEqual(new["key"],item["key"])
        # Direct links still work after restart, but access is tied to the current version.
        from motionforge.studio.story_trace import PreviewFiles
        from motionforge.versions import Library, task_projects
        catalog = Library(self.tasks, task_projects(self.tasks))
        preview = PreviewFiles()
        self.assertEqual(preview.resolve(catalog, "demo", new["preview"]), film)
        catalog.set_deleted("demo/versions/B01", True)
        self.assertIsNone(preview.resolve(catalog, "demo", new["preview"]))
        catalog.set_deleted("demo/versions/B01", False)
        branch.unlink()
        self.assertIsNone(preview.resolve(catalog, "demo", new["preview"]))

    def test_sync_trim_respects_source_and_neighbors(self):
        self.doc["assets"]["b"]["duration"]=8
        parts=[dict(id="middle",title="抬头",start=2,end=6)]
        edits=[dict(op="storySegments",shot="open",takeId="B",segments=parts,trim=dict(start=2,end=6)),
               dict(op="storyPick",shot="open",takeId="B"),
               dict(op="storySync",shot="open",takeId="B",useTrim=True)]
        result,*_=compile_edits(self.doc,edits)
        item,neighbor=result["compositions"]["main"]["layers"]
        self.assertEqual((item["mediaStart"],item["in"],item["out"],item["assetId"]),(2,2,4,"b"))
        self.assertEqual(neighbor,self.doc["compositions"]["main"]["layers"][1])
        edits[0]["trim"]["end"]=3
        with self.assertRaisesRegex(ValueError,"短于现有剪辑"):
            compile_edits(self.doc,edits)

    def test_c15_plan_and_preserved_sound_context(self):
        self.doc["assets"]["fx"]=dict(type="audio",src="fx.wav",duration=2)
        self.doc["audio"]=dict(tracks=[
            dict(id=f"fx-{n}",assetId="fx",start=2,dur=1.5,group="SFX") for n in range(8)])
        self.doc["audio"]["tracks"].append(dict(id="mx",assetId="fx",start=2,dur=2,group="BGM",enabled=False))
        direction=dict(id="p04",goal="人物完整亮相再让相机入画",evidence="已有合格表演，仅出现顺序不对",
                       needs=["edit","graphics"],proposed="motion",covered=True,check="卡点时先人后相机",
                       borrow="节拍",exclude="参考中无关的飞鸟",protect="保留表演及八条音效")
        updated,*_=compile_edits(self.doc,[dict(op="storyDirection",shot="open",direction=direction)])
        rows=story.board(updated)
        shot=rows[1]
        self.assertEqual(shot["route"]["route"],"reuse")
        self.assertNotIn("review",shot["route"])
        self.assertEqual(shot["direction"]["exclude"],direction["exclude"])
        self.assertEqual(updated["compositions"],self.doc["compositions"])
        self.assertEqual(updated["audio"],self.doc["audio"])
        ctx=story.edit_context(updated,rows,shot,shot["takes"][0],1)
        self.assertEqual(ctx["sequenceTime"],3)
        self.assertEqual([ctx["before"]["id"],ctx["after"]["id"]],["door","back"])
        self.assertEqual(len(ctx["tracks"]),8)
        self.assertTrue(all(v["atNote"] and v["group"]=="SFX" for v in ctx["tracks"]))
        self.assertIsNone(story.edit_context(updated,rows,shot,shot["takes"][1],1)["sequenceTime"])
        direction.update(covered=False,needs=["performance","interaction","graphics"],proposed="dreamina",
                         goal="落地之后受惊起飞",evidence="只有两张静图",check="先落爪，再起飞")
        updated,*_=compile_edits(updated,[dict(op="storyDirection",shot="open",direction=direction)])
        route=story.board(updated)[1]["route"]
        self.assertEqual(route["route"],"dreamina")
        self.assertTrue(route["post"])

    def test_shortlist_and_rerun_scope(self):
        shots=[dict(op="storyShot", id=str(n),title="镜头"+str(n)) for n in range(1,17)]
        for n in range(52):
            shots.append(dict(op="storyTake",shot=str(n%16+1),take=dict(id=str(n),assetId="a",taskId=f"job-{n}")))
        for n in range(15):
            shots.append(dict(op="storyPick",shot=str(n+1),takeId=str(n)))
        shots.append(dict(op="storyBackup",shot="8",takeId="23",backup=True))
        result,*_=compile_edits(self.original,shots)
        rows=story.board(result)
        choices=[(s["id"],t["id"]) for s in rows for t in s["takes"] if t["backup"] or t["id"]==s["selected"]]
        self.assertEqual(len(choices),16)
        self.assertIn(("8","23"),choices)
        self.assertEqual(rows[7]["selected"],"7")
        self.assertEqual(sum(len(s["takes"]) for s in rows),52)
        self.assertEqual(result["compositions"],self.original["compositions"])
        selected=[str(i) for i in range(3,13)]
        batch=story_api.ImageRequest(requestId="1"*32,shots=selected,count=1,prompt="",ratio="9:16",
          fingerprint="fixture",revision=0,destination="",batch="修改",instructions={i:"只改 "+i for i in selected})
        from motionforge.studio.story_images import build
        jobs=build(result,batch)["jobs"]
        self.assertEqual([j["shot"] for j in jobs],selected)
        self.assertEqual(jobs[-1]["take"]["prompt"],"只改 12")
