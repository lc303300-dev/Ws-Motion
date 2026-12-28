"""End-to-end checks of the board's source links, without contacting a generator."""
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from PIL import Image

from motionforge.schema import read_spec
from motionforge.studio import review_thread, server, story_api, story_episode
from tests import test_story as canvas
from tests import test_story_drama as episode_tests

NAME = episode_tests.NAME


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class OriginalSubmissions(unittest.TestCase):
    stamp = canvas.StoryTests.stamp
    local_request = staticmethod(canvas.StoryTests.local_request)
    save = episode_tests.EpisodeRoutes.save

    def setUp(self):
        canvas.StoryTests.setUp(self)
        work = self.tasks / "demo/02-work"
        self.folder = work / "film"
        self.folder.mkdir(parents=True)
        self.asset = self.path.parent / "a.mp4"
        self.asset.write_bytes(b"retimed timeline video")
        self.image = self.folder / "小叶.正面.png"
        Image.new("RGB", (16, 10), "#233344").save(self.image)
        self.sound = self.folder / "旁白.wav"
        self.sound.write_bytes(b"fixture")
        for k in ("A", "B"):
            (self.folder / (k+".mp4")).write_bytes(b"output")
            canvas.atomic_json(self.folder / (k+".json"), dict(
                node="output-"+k, submit="submit-"+k, src=["node_2", "node_1"],
                prompt=k+" 用 {{node:node_1}} 作画面，{{node:node_2}} 作音色。"))
        self.file = work / "story-links.json"
        self.links = dict(schema=1, references=[
            dict(file="02-work/film/"+self.image.name, sha256=sha(self.image), node="node_1", category="character"),
            dict(file="02-work/film/"+self.sound.name, sha256=sha(self.sound), node="node_2"),
        ], clips=[dict(sha256=sha(self.asset), size=self.asset.stat().st_size, submissions=["submit-B", "submit-A"])])
        canvas.atomic_json(self.file, self.links)

    def sources(self):
        return self.get()["shots"][0]["takes"][0].get("submissions", [])

    def test_preserves_submission_order_and_never_uses_a_draft(self):
        before = self.stamp()
        rows = self.sources()
        self.assertEqual([r["taskId"] for r in rows], ["submit-B", "submit-A"])
        self.assertTrue(rows[0]["prompt"].startswith("B 用 {{node:node_1}}"))
        self.assertEqual([r["kind"] for r in rows[0]["refs"]], ["audio", "image"])
        img = rows[0]["refs"][1]
        self.assertEqual(self.routes["submitted_reference"]("demo", img["key"]).path, self.image)
        thumb = self.routes["story_thumbnail"]("demo", reference=img["key"])
        self.assertEqual(thumb.media_type, "image/jpeg")
        self.assertTrue(thumb.body.startswith(b"\xff\xd8"))
        self.assertEqual(self.stamp(), before)
        # A different take can use the same timeline file with its own task identifier.
        self.assertNotIn("submissions", self.get()["shots"][1]["takes"][0])
        self.asset.write_bytes(b"changed video")
        self.assertEqual(self.sources(), [])

    def test_missing_or_changed_ref_keeps_the_record_but_cannot_preview(self):
        key = self.sources()[0]["refs"][1]["key"]
        self.image.write_bytes(b"changed image")
        self.assertTrue(self.sources()[0]["refs"][1]["missing"])
        with self.assertRaises(HTTPException):
            self.routes["submitted_reference"]("demo", key)
        with self.assertRaises(HTTPException):
            self.save(dict(op="storyCard", card={}, fromReference=key))

    def test_replaced_reference_with_original_timestamp_is_rechecked(self):
        self.assertNotIn("missing", self.sources()[0]["refs"][1])
        stamp = self.image.stat()
        other = self.folder / "replacement.png"
        other.write_bytes(b"x" * stamp.st_size)
        os.utime(other, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        other.replace(self.image)
        self.assertTrue(self.sources()[0]["refs"][1]["missing"])

    def test_untrusted_paths_do_not_resolve_outside_this_project_family(self):
        original = dict(self.links["references"][0])
        for change in (dict(file="../demo/02-work/film/"+self.image.name),
                       dict(file=str(self.image)), dict(task="another-project"), dict(task=None)):
            self.links["references"][0] = original | change
            canvas.atomic_json(self.file, self.links)
            self.assertTrue(self.sources()[0]["refs"][1]["missing"])

    def test_only_explicit_link_adds_a_card_and_the_operation_is_undoable(self):
        image = self.sources()[0]["refs"][1]
        before = self.stamp()
        cmd = dict(op="storyCard", fromReference=image["key"], card=dict(name="小叶"))
        self.save(cmd, dry=True)
        self.assertEqual(self.stamp(), before)
        self.assertFalse((self.path.parent / "assets/story").exists())
        self.save(cmd)
        doc = read_spec(self.path)
        card = story_episode.detail(doc, NAME)["materials"][0]
        self.assertEqual(card["name"], "小叶")
        self.assertEqual(card["kind"], "character")
        self.assertEqual(sha(self.path.parent / doc["assets"][card["assetId"]]["src"]), sha(self.image))
        self.assertEqual(doc["compositions"], self.doc["compositions"])
        with self.assertRaises(HTTPException):
            self.save(cmd)
        self.routes["undo"](server.Revision(**self.get()), "demo")
        self.assertEqual(self.stamp(), before | dict(revision=self.stamp()["revision"]))

    @patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
    @patch.object(review_thread, "queue_message")
    def test_feedback_binds_exact_file_and_respects_disabled_cards(self, queue):
        review_thread.bind(self.tasks, "demo")
        key = self.sources()[0]["refs"][1]["key"]

        def send(link, request_id="a", source="submit-A"):
            data = self.get()
            msg = story_api.Message(requestId=request_id*32, seconds=0, fingerprint=data["fingerprint"],
                destination=data["destination"], shot="door", takeId=data["shots"][0]["takes"][0]["id"],
                text="请对照 @参考图", mentions=[dict(token="@参考图", key=link)], sourceTask=source)
            return self.routes["story_message"](self.local_request(), "demo", msg)

        for params in (dict(link="bad-key"), dict(link=key, source="another")):
            with self.assertRaises(HTTPException):
                send(**params)
        queue.assert_not_called()
        note = review_thread.receipt(self.tasks, "demo", send(key)["receipt"])
        self.assertEqual(note["submission"]["taskId"], "submit-A")
        self.assertEqual(note["mentions"][0]["reference"], str(self.image))
        self.save(dict(op="storyCard", fromReference=key, card=dict(disabled=True)))
        with self.assertRaisesRegex(HTTPException, "停用"):
            send(key, "b")
        card_id = "linked-" + key
        self.save(dict(op="storyCard", card=dict(id=card_id, disabled=False, assetId="ref")))
        with self.assertRaisesRegex(HTTPException, "停用"):
            send(key, "c")
        self.assertEqual(queue.call_count, 1)
        original = self.sources()[0]["refs"][1]["originalAssetId"]
        self.save(dict(op="storyCard", card=dict(id=card_id, assetId=original)))
        send(key, "d")
        self.assertEqual(queue.call_count, 2)
