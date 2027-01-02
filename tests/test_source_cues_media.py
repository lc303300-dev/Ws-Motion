"""Bounded content checks and cross-machine relinking on synthetic bytes."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from motionforge.export.bundle import (
    BUNDLE_FORMAT, _rewrite_source_keys, head_tail_sha256, relink_project, source_key_for, unpack_bundle,
)
from motionforge.io import atomic_json, read_spec
from motionforge.schema import Project
from motionforge.studio.cut_edits import compile_edits
from motionforge.studio.source_cues import report
from tests.test_source_cues import bind, cue, document, register, rows, video


_CUT = dict(mode="map", source="talk", decisions=[dict(entry="line", action="remove", confirmed=True)])


def replace_middle(path):
    before = path.stat()
    with path.open("r+b") as stream:
        stream.seek(before.st_size // 2)
        stream.write(b"Z")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert path.stat().st_mtime_ns == before.st_mtime_ns


class CheckedSources(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1] / "tasks" / "_cache"
        cache.mkdir(exist_ok=True, parents=True)
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(dir=cache)))
        self.task = self.base / "talk"
        self.root = self.task / "project"
        self.root.mkdir(parents=True)
        self.spec = self.root / "spec.json"
        self.work = self.task / "02-work"
        self.alt = self.root / "spec.v-alt.json"

    def linked(self, *, key=None, check=True):
        doc = document(video("A", 0, 4))
        if key:
            doc["assets"]["camera"]["sourceKey"] = key
        source = register(cue(start=1, end=3, text="嗯……", status="checked"), checkMedia=check)
        return compile_edits(doc, [source, bind("layer:A")], root=self.root)[0]

    def camera_cards(self, size=650):
        before, after = self.base / "before" / "camera.mp4", self.base / "after" / "camera.mp4"
        for path in (before, after):
            path.parent.mkdir()
            path.write_bytes(b"A" * size)
        atomic_json(self.work / "source-library.json", dict(root=str(before.parent)))
        key = source_key_for(before)
        linked = self.linked(key=key)
        for spec in (self.spec, self.alt):
            atomic_json(spec, linked)
        original = dict(sourceKey=key, name=before.name, relative=before.name, size=size,
                        headSha256=head_tail_sha256(before))
        manifest = dict(format=BUNDLE_FORMAT, originals=[original])
        atomic_json(self.work / "bundle-manifest.json", manifest)
        return linked, before, after

    def test_without_digest_is_offline_and_never_claims_a_match(self):
        with patch("motionforge.core.cue_media.original_check", side_effect=AssertionError):
            doc = self.linked(check=False)
            answer = report(None, doc, _CUT)
            self.assertEqual(answer["mediaCheck"]["status"], "notRecorded")
            self.assertIn("warning", answer)
            with self.assertRaisesRegex(ValueError, "未登记内容摘要"):
                report(self.spec, doc, dict(source="talk", checkMedia=True))

    def test_local_cut_route_reads_only_the_selected_version_and_no_service(self):
        from motionforge.studio import cut_agent
        self.camera_cards()
        before = self.alt.read_bytes()
        with patch("motionforge.studio.runtime.tasks_root", return_value=self.base), \
                patch.object(cut_agent, "Studio", side_effect=AssertionError("offline only")):
            answer = cut_agent.execute("talk/versions/alt", dict(action="cues", options=_CUT, limit=1))
        self.assertEqual(answer["mediaCheck"]["status"], "matched")
        self.assertEqual(answer["removed"]["items"], [[1, 3]])
        self.assertEqual(answer["kept"]["nextOffset"], 1)
        self.assertEqual(answer["modelCalls"], 0)
        self.assertEqual(self.alt.read_bytes(), before)

    def test_ordinary_read_does_not_touch_media_but_a_removal_rechecks_it(self):
        original = self.root / "camera.mp4"
        original.write_bytes(b"tiny sample")
        doc = self.linked()
        check = dict(source="talk", checkMedia=True)
        self.assertEqual(report(str(self.spec), doc, check)["mediaCheck"],
                         dict(method="full", status="matched", bytesRead=11))
        replace_middle(original)
        with patch("motionforge.core.cue_media.original_check", side_effect=AssertionError):
            self.assertTrue(report(None, doc, {})["items"][0]["hasMediaCheck"])
            for mode in ("entries", "plan", "map"):
                result = report(None, doc, dict(mode=mode, source="talk"))
                self.assertEqual(result["mediaCheck"]["status"], "notChecked")
        for options in (check, _CUT):
            with self.assertRaisesRegex(ValueError, "原片内容不一致"):
                report(self.spec, doc, options)
        with self.assertRaisesRegex(ValueError, "原片"):
            report(self.base / "offline.json", doc, _CUT)

    def test_verified_relink_keeps_version_words_rows_and_content_check(self):
        doc, before, after = self.camera_cards()
        previous = doc["cueSources"]["talk"]
        previous_stamp = previous.pop("assetStamp")
        with self.assertRaisesRegex(ValueError, "未核实"):
            _rewrite_source_keys(self.task, {source_key_for(before): source_key_for(after)})
        info = relink_project(self.task, after.parent)
        self.assertEqual(info["updatedSpecs"], [self.spec.name, self.alt.name])
        for spec_file in (self.spec, self.alt):
            relinked = read_spec(spec_file)
            project = Project.model_validate(relinked)
            self.assertEqual(project.assets["camera"].sourceKey, source_key_for(after))
            self.assertEqual(rows(relinked), rows(doc))
            self.assertEqual(report(spec_file, project, _CUT)["mediaCheck"]["status"], "matched")
            current = relinked["cueSources"]["talk"]
            self.assertNotEqual(current.pop("assetStamp"), previous_stamp)
            self.assertEqual(current, previous)
        self.assertEqual(relink_project(self.task, after.parent)["updatedSpecs"], [])

    def test_stale_variant_stops_relink_before_changing_any_project(self):
        doc, _, after = self.camera_cards()
        doc["assets"]["camera"]["fps"] = 29
        atomic_json(self.alt, doc)
        files = (self.spec, self.alt, self.work / "source-library.json", self.work / "bundle-manifest.json")
        snapshot = [path.read_bytes() for path in files]
        with self.assertRaisesRegex(ValueError, "素材版本"):
            relink_project(self.task, after.parent)
        self.assertEqual(snapshot, [path.read_bytes() for path in files])

    def test_sub_megabyte_sample_catches_changed_middle_beyond_manifest_checks(self):
        doc, before, after = self.camera_cards(size=3 * 1024**2)
        check = report(self.spec, doc, _CUT)["mediaCheck"]
        self.assertEqual(check, dict(status="matched", method="sample-v1", bytesRead=15 * 65536))
        replace_middle(after)
        self.assertEqual(head_tail_sha256(before), head_tail_sha256(after))
        with self.assertRaisesRegex(ValueError, "原片内容不一致"):
            relink_project(self.task, after.parent)
        self.assertEqual(read_spec(self.spec), doc)
        self.assertEqual(report(self.spec, doc, _CUT)["mediaCheck"], check)

    def test_full_unpack_uses_staged_bytes_and_final_key(self):
        doc, before, _ = self.camera_cards()
        manifest = read_spec(self.work / "bundle-manifest.json")
        manifest.update(mode="full", taskId="talk", specs=[dict(path="project/spec.json")])
        manifest["originals"][0]["bundledPath"] = "originals/camera.mp4"
        archive = self.base / "test.zip"
        with ZipFile(archive, "w") as package:
            package.writestr("bundle-manifest.json", json.dumps(manifest))
            package.writestr("project/spec.json", json.dumps(doc))
            package.write(before, "originals/camera.mp4")
        result = unpack_bundle(archive, dest_root=self.base / "moved")
        destination = Path(result["taskDir"])
        spec = destination / "project" / "spec.json"
        restored = read_spec(spec)
        self.assertEqual(restored["assets"]["camera"]["sourceKey"],
                         source_key_for(destination / "originals" / "camera.mp4"))
        self.assertEqual(rows(restored), rows(doc))
        self.assertEqual(report(spec, restored, _CUT)["mediaCheck"]["status"], "matched")
