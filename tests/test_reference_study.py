import contextlib
import hashlib
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import reference_study as study


class ReferenceStudyTests(unittest.TestCase):
    def setUp(self):
        outputs = study.ROOT / "outputs"
        outputs.mkdir(exist_ok=True)
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=outputs))
        root = Path(directory)
        self.enterContext(patch.object(study, "ROOT", root))
        self.source = root / "私有来源"
        self.source.mkdir()
        self.folder = root / "outputs" / "reference-studies" / "B01"
        self.plan = self.folder / "plan.json"
        self.manifest = self.folder / "manifest.json"

    def cli(self, action, *args, ok=True, batch="B01"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = study.main([action, batch, *map(str, args)])
        self.assertNotIn(self.source.name, out.getvalue())
        self.assertEqual(code, 0 if ok else 1, out.getvalue())
        result = json.loads(out.getvalue())
        self.assertEqual(result["ok"], ok)
        return result

    def read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def test_nested_duplicates_reordering_and_new_root(self):
        a = self.source / "A.MOV"
        a.write_bytes(b"one")
        b = self.source / "B.mp4"
        b.write_bytes(b"two")
        sub = self.source / "子目录"
        sub.mkdir()
        (sub / "副本.mkv").write_bytes(b"one")
        (sub / "ignored.txt").write_bytes(b"three")
        result = self.cli("scan", self.source)
        self.assertEqual((result["files"], result["unique"], result["duplicates"]), (3, 2, 1))
        first, second = self.read(self.manifest)["items"]
        self.assertEqual(first["sha256"], hashlib.sha256(b"one").hexdigest())
        self.assertEqual(first["paths"], ["A.MOV", "子目录/副本.mkv"])
        notes = self.read(self.plan)
        notes["questions"] = ["文案在哪一秒出现？"]
        notes["measurements"] = {"clock": "PTS"}
        notes["items"][first["id"]].update(reviewed=True, group="探索", similarityGroup="同源", note="保留")
        self.plan.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")
        before = self.plan.read_bytes()
        a.rename(self.source / "Z.MOV")
        moved = self.source.rename(self.source.parent / "改名后")
        self.cli("scan", moved)
        self.assertEqual(self.plan.read_bytes(), before)
        new_first, new_second = self.read(self.manifest)["items"]
        self.assertEqual(new_first["id"], first["id"])
        self.assertEqual(new_first["paths"], ["Z.MOV", "子目录/副本.mkv"])
        self.assertEqual(new_second, second)
        (moved / "0.mp4").write_bytes(b"new")
        self.cli("scan", moved)
        updated = self.read(self.plan)
        self.assertEqual(updated["items"].pop("B01-0003"), dict(reviewed=None, group="", similarityGroup=""))
        self.assertEqual(updated, notes)
        self.cli("check")

    def test_same_size_and_mtime_replacement_and_reappearance(self):
        video = self.source / "only.mp4"
        video.write_bytes(b"abc")
        self.cli("scan", video)
        original = video.stat()
        video.write_bytes(b"xyz")
        os.utime(video, ns=(original.st_atime_ns, original.st_mtime_ns))
        self.cli("check", ok=False)
        self.cli("freeze", ok=False)
        self.assertFalse((self.folder / "freeze.json").exists())
        self.assertEqual(self.cli("scan", video)["missing"], 1)
        first, second = self.read(self.manifest)["items"]
        self.assertEqual((first["id"], first["paths"]), ("B01-0001", []))
        self.assertEqual((second["id"], second["paths"]), ("B01-0002", [video.name]))
        (self.source / "restored.webm").write_bytes(b"abc")
        self.assertEqual(self.cli("scan", self.source)["missing"], 0)
        self.assertEqual(self.read(self.manifest)["items"][0]["paths"], ["restored.webm"])
        self.cli("check")

    def test_independent_batches_and_empty_rescan(self):
        video = self.source / "1.mp4"
        video.write_bytes(b"a")
        self.cli("scan", self.source)
        self.cli("freeze")
        self.cli("scan", self.source, batch="B02")
        second = self.folder.parent / "B02" / "manifest.json"
        self.assertEqual(self.read(second)["items"][0]["id"], "B02-0001")
        self.assertFalse(self.read(second)["frozen"])
        original = second.read_bytes()
        video.unlink()
        self.cli("scan", self.source, batch="B02", ok=False)
        self.assertEqual(second.read_bytes(), original)
        self.cli("check", ok=False)
        video.write_bytes(b"a")
        self.cli("check")
        self.cli("check", batch="B02")

    def test_freeze_idempotent_and_drift_read_only(self):
        video = self.source / "first.mp4"
        video.write_bytes(b"abc")
        self.cli("scan", self.source)
        self.assertTrue(self.cli("freeze")["frozen"])
        original = {p: p.read_bytes() for p in self.folder.iterdir()}
        self.assertEqual({p.name for p in original}, {"plan.json", "manifest.json", "freeze.json"})
        self.cli("freeze")
        self.cli("scan", self.source)
        self.cli("check")
        video.write_bytes(b"xyz")
        self.cli("check", ok=False)
        self.cli("scan", self.source, ok=False)
        self.cli("freeze", ok=False)
        video.write_bytes(b"abc")
        copy = self.source / "second.mov"
        copy.write_bytes(b"abc")
        self.cli("check", ok=False)
        copy.unlink()
        self.cli("scan", video, ok=False)
        self.assertEqual({p: p.read_bytes() for p in self.folder.iterdir()}, original)
        for path in (self.plan, self.manifest):
            self.assertTrue(path.exists())
            changed = {**self.read(path), "extra": True}
            path.write_text(json.dumps(changed), encoding="utf-8")
            self.cli("check", ok=False)
            self.cli("freeze", ok=False)
            path.write_bytes(original[path])
        (self.folder / "freeze.json").unlink()
        self.cli("scan", self.source, ok=False)

    def test_empty_invalid_and_unsafe_sources(self):
        self.cli("check", ok=False)
        self.cli("scan", self.source, ok=False)
        video = self.source / "video.mp4"
        video.write_bytes(b"a")
        for batch in ("..", "../escape", "C:other", "B/2"):
            self.cli("scan", video, batch=batch, ok=False)
        self.assertFalse(self.folder.parent.exists())
        self.cli("scan", video)
        snapshot = self.manifest.read_bytes()
        self.plan.write_text('{"version":1,"version":1}', encoding="utf-8")
        self.cli("scan", video, ok=False)
        self.assertEqual(self.manifest.read_bytes(), snapshot)
        self.assertTrue(study.linked(SimpleNamespace(st_mode=stat.S_IFDIR,
                                                    st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)))

    def test_human_edits_while_hashing_abort_scan_and_freeze(self):
        (self.source / "1.mp4").write_bytes(b"a")
        self.cli("scan", self.source)
        original = self.manifest.read_bytes()
        digest = hashlib.file_digest

        def edit_while_reading(stream, name):
            plan = self.read(self.plan)
            plan["questions"].append("正在修改")
            self.plan.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            return digest(stream, name)

        with patch.object(study.hashlib, "file_digest", side_effect=edit_while_reading):
            self.cli("freeze", ok=False)
            (self.source / "2.mp4").write_bytes(b"b")
            self.cli("scan", self.source, ok=False)
        self.assertEqual(self.read(self.plan)["questions"], ["正在修改"] * 3)
        self.assertEqual(self.manifest.read_bytes(), original)
        self.assertFalse((self.folder / "freeze.json").exists())
        self.cli("scan", self.source)
        self.assertEqual(self.read(self.plan)["questions"], ["正在修改"] * 3)

    def test_locked_plan_does_not_advance_inventory(self):
        (self.source / "1.mp4").write_bytes(b"a")
        self.cli("scan", self.source)
        original = {p: p.read_bytes() for p in self.folder.iterdir()}
        (self.source / "2.mp4").write_bytes(b"b")
        replace = Path.replace

        def locked(path, target):
            if target == self.plan:
                raise PermissionError
            return replace(path, target)

        with patch.object(Path, "replace", locked):
            self.cli("scan", self.source, ok=False)
        self.assertEqual({p: p.read_bytes() for p in self.folder.iterdir()}, original)
        self.assertEqual(self.cli("scan", self.source)["unique"], 2)

    def test_skip_links_and_reject_redirected_outputs(self):
        other = self.source.parent / "elsewhere"
        other.mkdir()
        (other / "other.mov").write_bytes(b"external")
        (self.source / "here.mov").write_bytes(b"local")
        alias = self.source / "alias"
        try:
            alias.symlink_to(other, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"symlink unavailable ({exc.errno})")
        (self.source / "copy.mov").symlink_to(other / "other.mov")
        self.assertEqual(self.cli("scan", self.source)["files"], 1)
        self.cli("scan", alias / "other.mov", ok=False)
        (self.folder.parent / "B02").symlink_to(other, target_is_directory=True)
        self.cli("scan", self.source, batch="B02", ok=False)
        self.assertFalse((other / "manifest.json").exists())
