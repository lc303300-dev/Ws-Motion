import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import video_index as vi


class VideoIndexTest(unittest.TestCase):
    def setUp(self):
        vi.BASE.parent.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=vi.BASE.parent)
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "素材"
        self.root.mkdir()
        self.clip = self.root / "测试.MP4"
        self.clip.write_bytes(b"video")
        self.enterContext(patch.object(vi, "BASE", base / "libraries"))
        self.probe = self.enterContext(patch.object(vi, "probe", return_value=dict(
            duration=21.5, fps="30000/1001", size=[1920, 1080], codec="h264", audioTracks=1)))
        self.lib = vi.library("甲")

    def cli(self, *args):
        with patch.object(sys, "argv", ["video_index", *map(str, args)]):
            return vi.main()

    def test_edit_intake_is_read_only_and_reuses_existing_library(self):
        first = self.cli("intake", self.root, "--name", "素材库")
        self.assertEqual((first["state"], first["newFiles"]), ("index", 1))
        self.assertIn(str(self.root), first["handoff"])
        self.assertIn("素材库", first["handoff"])
        self.assertFalse(vi.BASE.exists())
        self.probe.assert_not_called()
        self.cli("scan", "素材库", self.root)
        self.assertEqual(self.cli("intake", self.root)["pendingWindows"], 2)
        batch = vi.library("素材库") / "batch.json"
        vi.save(batch, [dict(key=w["key"], segments=[dict(
            start=w["start"], end=w["end"], picture="reviewed", visual="窗户",
            sound="reviewed", audio="风声", tags=["窗户"], evidence=["video", "audio"])])
            for w in self.cli("next", "素材库")])
        self.cli("submit", "素材库", batch)
        with patch.object(vi, "save", side_effect=AssertionError("只读检查不能落盘")):
            ready = self.cli("intake", self.root)
            self.assertEqual((ready["library"], ready["state"]), ("素材库", "ready"))
            self.assertNotIn("handoff", ready)
            self.clip.write_bytes(b"changed")
            delta = self.cli("intake", self.root)
            self.assertEqual((delta["state"], delta["changedOrFailedFiles"]), ("index", 1))
            self.assertEqual(delta["currentWindows"], 0)
            self.clip.unlink()
            self.assertEqual(self.cli("intake", self.root)["state"], "empty")
        self.probe.assert_called_once()

    def test_coverage_and_resume(self):
        self.cli("scan", "甲", self.root)
        self.cli("scan", "乙", self.root)
        a, b = self.cli("next", "甲")
        self.assertEqual((a["start"], a["end"], b["start"], b["end"]), (0, 20, 20, 21.5))
        row = dict(start=0, end=20, visual="园林", tags=["树木"], picture="reviewed", sound="pending",
                   evidence=["frames"], step=0.5, missing="未听原声")
        batch = self.lib / "batch.json"
        def submit():
            vi.save(batch, [{"key": a["key"], "segments": [row]}])
            return self.cli("submit", "甲", batch)
        self.assertEqual(submit()["pending"], 2)
        self.assertEqual([r["key"] for r in self.cli("next", "甲", "--fresh")], [b["key"]])
        row.pop("missing")
        row.update(sound="reviewed", audio="风声", evidence=["frames", "audio"])
        self.assertEqual(submit()["pending"], 1)
        self.assertEqual([x["library"] for x in self.cli("find", "ALL", "树木", "风声")], ["甲"])
        for field, value in [("start", 1), ("end", 19), ("end", 21), ("sound", "none")]:
            with self.subTest(field=field), patch.dict(row, {field: value}), self.assertRaises(ValueError):
                submit()
        self.assertEqual(self.cli("scan", "甲", self.root)["pending"], 1)
        self.assertEqual(self.probe.call_count, 2)
        self.clip.write_bytes(b"changed")
        self.assertEqual(self.cli("scan", "甲", self.root)["pending"], 2)
        self.assertEqual(self.cli("find", "ALL", "树木"), [])
        with self.assertRaises(KeyError):
            submit()

    def test_factual_fields_and_verbatim_speech(self):
        self.cli("scan", "甲", self.root)
        w = self.cli("next", "甲")[0]
        quote = dict(start=1, end=3, speaker="说话人1", text="我建议用这个镜头。")
        row = dict(start=0, end=20, visual="一人说话", tags=["人物"], picture="reviewed",
                   sound="reviewed", audio="人声", evidence=["video", "audio"], speech=[quote])
        note = dict(key=w["key"], segments=[row])
        vi.validate(w, note)
        for change in ({"use": "开场"}, {"usable": [1, 2]}, {"quality": "高"}, {"score": 1},
                       {"visual": "建议用这个镜头"}, {"tags": ["震撼"]}, {"motion": "适合做转场"},
                       {"evidence": ["audio"]}, {"evidence": ["frames", "audio"]},
                       {"speech": [{**quote, "use": "开场"}]}, {"speech": [{**quote, "end": 21}]}):
            with self.subTest(change=change), patch.dict(row, change), self.assertRaises(ValueError):
                vi.validate(w, note)
        with self.assertRaises(ValueError):
            vi.validate(w, {**note, "rating": 5})

    def test_sidecars_and_role_isolation(self):
        self.clip.with_suffix(".LRF").touch()
        self.clip.with_suffix(".SRT").touch()
        (self.root / "无原片.LRF").touch()
        refs = self.root / "参考视频"
        refs.mkdir()
        (refs / self.clip.name).write_bytes(b"video")
        status = self.cli("scan", "甲", self.root)
        self.assertEqual(status["possibleDuplicateGroups"], 1)
        self.assertEqual(len(self.cli("next", "甲", "--role", "source")[0]["sidecars"]), 2)
        self.assertEqual({x["role"] for x in self.cli("find", "甲")}, {"source"})
        self.assertEqual({x["role"] for x in self.cli("find", "甲", "--role", "all")},
                         {"reference", "source", "proxy"})
