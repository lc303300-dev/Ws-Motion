"""Targeted review positions are advisory. No external queue or production project."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from motionforge.io import atomic_json, read_spec
from motionforge.studio import review
from motionforge.studio.cut_brief import review_page
from motionforge.studio.state import ProjectStore
from tests.test_story import example


class ReviewIntervals(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / "tasks" / "_cache"
        base.mkdir(parents=True, exist_ok=True)
        self.tasks = Path(self.enterContext(TemporaryDirectory(dir=base))).resolve()
        self.spec = self.tasks / "demo/project/spec.json"
        self.doc = example()
        self.doc["assets"]["voice"] = dict(type="audio", src="narration.wav", duration=4)
        self.doc["audio"] = dict(tracks=[dict(id="line", assetId="voice", start=1, dur=2, group="SFX")])
        atomic_json(self.spec, self.doc)
        for asset in self.doc["assets"].values():
            (self.spec.parent / asset["src"]).write_bytes(b"sample")
        self.store = ProjectStore(self.spec)
        self.path = review.review_path(self.spec, self.tasks, "demo")

    def get(self):
        return review.review(self.store, self.tasks, "demo")

    def change(self, action="add", *, sheet=None, ident="interval1", **options):
        sheet = self.get() if sheet is None else sheet
        body = review.Change(revision=sheet["revision"], fingerprint=sheet["fingerprint"], action=action,
                             id=ident, **options)
        return review.review(self.store, self.tasks, "demo", body)

    def add(self):
        return self.change(frame=50, endFrame=100, target="layer:two", text="铭牌被遮挡")

    def test_half_open_interval_moves_without_rewriting_history_and_keeps_status(self):
        before = self.spec.read_bytes()
        first = self.add()
        note = first["notes"][0]
        self.assertEqual((note["frame"], note["endFrame"], note["duration"]), (50, 100, 6))
        self.assertEqual(note["relocation"], dict(state="original", frame=50, endFrame=100))
        self.assertNotIn("anchor", note)
        self.assertEqual(self.spec.read_bytes(), before)
        stored = self.path.read_bytes()
        self.doc["compositions"]["main"]["layers"][0].update({"in": 4, "out": 6})
        self.doc["compositions"]["main"]["layers"].reverse()
        atomic_json(self.spec, self.doc)
        self.store = ProjectStore(self.spec)
        second = self.get()
        self.assertEqual(second["notes"][0]["relocation"], dict(state="moved", frame=100, endFrame=150))
        self.assertEqual(self.path.read_bytes(), stored)
        self.assertEqual(read_spec(self.path)["notes"][0]["frame"], 50)
        self.assertNotIn("relocation", read_spec(self.path)["notes"][0])
        with self.assertRaises(HTTPException) as stale:
            self.change("resolve", sheet=first)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(self.change("resolve")["notes"][0]["status"], "resolved")
        self.assertEqual(self.change("reopen")["notes"][0]["status"], "pending")
        updated = self.change("edit", text="新版意见")["notes"][0]
        self.assertEqual((updated["frame"], updated["endFrame"], updated["target"]), (50, 100, "layer:two"))
        self.assertEqual(self.store.undo, [])

    def test_no_guess_for_replacement_retiming_trim_subframes_fps_or_missing_target(self):
        self.add()
        for change, reason in [
                ({"assetId": "b"}, "sourceChanged"),
                ({"out": 3}, "timingChanged"),
                ({"playbackRate": 0.5}, "timingChanged"),
                ({"in": 2.02, "out": 4.02}, "subframeMove"),
                ({"id": "other"}, "targetMissing")]:
            with self.subTest(change=change):
                doc = deepcopy(self.doc)
                doc["compositions"]["main"]["layers"][0].update(change)
                atomic_json(self.spec, doc)
                self.assertEqual(self.get()["notes"][0]["relocation"], dict(state="ambiguous", reason=reason))
        doc = deepcopy(self.doc)
        doc["meta"]["fps"] = 30
        atomic_json(self.spec, doc)
        self.assertEqual(self.get()["notes"][0]["relocation"]["reason"], "fpsChanged")
        atomic_json(self.spec, self.doc)
        (self.spec.parent / "a.mp4").write_bytes(b"local-replacement")
        self.assertEqual(self.get()["notes"][0]["relocation"]["reason"], "sourceChanged")

    def test_targetless_and_single_frame_numbers_fractional_fps_and_archived_round(self):
        self.doc["meta"]["fps"] = 29.97
        atomic_json(self.spec, self.doc)
        self.change(frame=14, endFrame=16, text="时间段")
        self.change(frame=59, ident="point001", target="audio:line", text="旁白停顿")
        sheet = read_spec(self.path)
        sheet["rounds"] = [dict(id="old", state="received", createdAt="2027-01-01T00:00:00Z",
                                fingerprint="test", notes=sheet["notes"])]
        atomic_json(self.path, sheet)
        self.doc["audio"]["tracks"][0]["start"] += 30 / 29.97
        atomic_json(self.spec, self.doc)
        page = review_page(self.get(), {"key": "old"})
        self.assertEqual(page["notes"][0]["relocation"], dict(state="ambiguous", reason="noTarget"))
        self.assertEqual(page["notes"][1]["relocation"], dict(state="moved", frame=89, endFrame=90))
        self.assertEqual(review_page(self.get(), {"key": "old", "since": page["cursor"]}), {"unchanged": True})
        offline = review.sheet_view(review.read_sheet(self.path, "demo"), None, self.spec)
        self.assertEqual(offline["notes"], page["notes"])

    def test_invalid_ranges_import_and_posthoc_rebinding_are_rejected(self):
        original = self.get()
        for args in (dict(frame=49, endFrame=52, target="layer:two"), dict(frame=50, endFrame=101, target="layer:two"),
                     dict(frame=100, target="layer:two"), dict(frame=100, endFrame=151),
                     dict(frame=1, endFrame=1), dict(frame=1, target="layer:missing"),
                     dict(frame=1, target="one"), dict(frame=1, target="audio:line"), dict(endFrame=4),
                     dict(action="import", endFrame=4), dict(action="import", target="layer:one")):
            with self.subTest(args=args), self.assertRaises(HTTPException):
                self.change(text="校验", **args)
        for end in (True, 1.2, -1):
            with self.assertRaises(ValidationError):
                self.change(frame=0, endFrame=end, text="校验")
        self.assertEqual(self.get(), original)
        self.add()
        for action in ("edit", "resolve", "reopen", "delete"):
            with self.subTest(action=action), self.assertRaises(HTTPException):
                self.change(action, text="校验", target="layer:one")
        self.assertEqual(self.get()["notes"][0]["status"], "pending")

    def test_legacy_wire_and_unframed_chat_require_no_relocation_or_spec_read(self):
        self.change(frame=1, text="原始单帧批注")
        data = self.change("import", ident="fromchat", text="来自聊天")
        disk = read_spec(self.path)
        self.assertEqual(data["notes"], disk["notes"])
        self.assertIsNone(data["notes"][1]["frame"])
        for note in data["notes"]:
            self.assertFalse(note.keys() & {"target", "endFrame", "anchor", "relocation"})
        with patch("motionforge.io.read_spec", side_effect=AssertionError("no document read")):
            self.assertEqual(review.sheet_view(review.read_sheet(self.path, "demo"), None, self.spec), disk)

    def test_offline_workspace_review_guide_query(self):
        from motionforge import workspace
        from motionforge.studio import cut_agent, server

        self.add()
        self.doc["compositions"]["main"]["layers"][0].update({"in": 3, "out": 5})
        atomic_json(self.spec, self.doc)
        before = self.path.read_bytes()
        fields = ["id", "frame", "endFrame", "target", "relocation"]
        with patch.object(server, "TASKS", self.tasks), patch.object(cut_agent, "Studio", side_effect=AssertionError):
            page = workspace.inspect("review", "demo", path="notes", fields=fields)
        self.assertEqual(page["data"], [dict(id="interval1", frame=50, endFrame=100, target="layer:two",
                                             relocation=dict(state="moved", frame=75, endFrame=125))])
        self.assertEqual(self.path.read_bytes(), before)
