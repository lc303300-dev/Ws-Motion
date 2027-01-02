import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import reference_camera as camera, reference_study as study
from tests.test_camera_analysis import video


class ReferenceCameraTests(unittest.TestCase):
    def setUp(self):
        temp = study.ROOT / "outputs/camera-study/batch"
        temp.mkdir(parents=True, exist_ok=True)
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=temp)))
        self.enterContext(patch.object(study, "ROOT", root))
        self.source = root / "素材"
        self.source.mkdir()
        self.clip = self.source / "a 参考.mkv"
        video(self.clip)
        self.folder = root / "outputs/reference-studies/B02"
        self.request = self.folder / "camera-windows.json"
        self.target = self.folder / "camera-results/B02-0001.json"
        self.items = {"B02-0001": [dict(start=0, end=1.2)]}

    def prepare(self, source=None):
        study.run("scan", "B02", source or self.source)
        study.run("freeze", "B02")
        self.save()

    def save(self):
        study.save({self.request: dict(version=1, batch="B02", items=self.items)})

    def cli(self, *args, code=0):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            status = camera.main(["B02", *args])
        result = json.loads(stdout.getvalue())
        self.assertEqual(status, code, result)
        self.assertTrue(all(type(x) is int for x in result.values()))
        self.assertNotIn("B02", stdout.getvalue())
        return result

    def test_real_gateway_cache_selected_once_and_invalidation(self):
        (self.source / "b.mp4").write_bytes(b"other")
        self.items["B02-0002"] = [dict(start=0, end=1)]
        windows = self.items["B02-0001"]
        windows[0].update(subject=[.4, .4, .2, .2], exclude=[0, 0, .1, .1], focalWidth=1.2)
        windows.append(dict(start=.2, end=.9))
        self.prepare()
        before = {f: f.read_bytes() for parent in (self.source, self.folder) for f in parent.iterdir()}
        with patch.object(camera, "file_digest", wraps=camera.file_digest) as digest, \
                patch.object(camera.camera_analysis, "report", wraps=camera.camera_analysis.report) as report:
            args = ("--only", "B02-0001")
            self.assertEqual(self.cli(*args), dict(clips=1, measured=2, failed=0, inconclusive=0, reused=0))
            digest.assert_called_once_with(self.clip)
            result = study.read(self.target, "B02")
            first = result["windows"][0]["result"]
            self.assertEqual(first["clock"]["ticks"], list(range(0, 1200, 40)))
            self.assertEqual(first["subjectBox"], windows[0]["subject"])
            self.assertIn("geometry", first)
            self.assertNotIn(self.clip.name, self.target.read_text(encoding="utf-8"))
            self.assertEqual(before, {f: f.read_bytes() for parent in (self.source, self.folder)
                                      for f in parent.iterdir() if f.is_file()})
            self.assertEqual(self.cli(*args)["reused"], 2)
            self.assertEqual(report.call_count, 2)
            windows[1]["end"] = .8
            self.save()
            self.assertEqual(self.cli(*args)["reused"], 1)
            self.assertEqual(report.call_count, 3)
            with patch.object(camera, "engine", return_value=dict(camera_motion="new")):
                self.assertEqual(self.cli(*args)["reused"], 0)
            self.assertEqual(report.call_count, 5)

    def test_uncertainty_failure_and_content_change_even_on_cache_hit(self):
        self.items["B02-0001"].extend([dict(start=0, end=2), dict(start=0, end=16)])
        self.prepare(self.clip)
        counts = self.cli(code=1)
        self.assertEqual((counts["measured"], counts["inconclusive"], counts["failed"]), (1, 1, 1))
        records = study.read(self.target, "B02")["windows"]
        self.assertEqual(records[1]["result"]["code"], "sparsePts")
        self.assertEqual(records[2]["result"]["code"], "invalidWindow")
        old = self.clip.stat()
        self.clip.write_bytes(bytes(old.st_size))
        os.utime(self.clip, ns=(old.st_atime_ns, old.st_mtime_ns))
        with patch.object(camera.camera_analysis, "report") as report:
            self.assertEqual(self.cli(code=1)["failed"], 3)
            report.assert_not_called()

    def test_bad_selection_untrusted_options_freeze_and_foreign_output(self):
        self.prepare()
        with patch.object(camera, "file_digest") as digest:
            self.cli("--only", "B02-0002", code=2)
            self.cli("--only", "B02-0001", "B02-0001", code=2)
            for key in ("assetId", "timeline", "source", "target"):
                self.items["B02-0001"] = [dict(start=0, end=1, **{key: "../elsewhere"})]
                self.save()
                self.cli(code=2)
            self.items["B02-0001"] = [dict(start=0, end=1)]
            self.save()
            self.target.parent.mkdir()
            self.target.write_text("保留", encoding="utf-8")
            self.cli(code=2)
            self.assertEqual(self.target.read_text(encoding="utf-8"), "保留")
            self.target.unlink()
            plan = self.folder / "plan.json"
            study.save({plan: dict(study.read(plan, "B02"), updated=True)})
            self.cli(code=2)
            digest.assert_not_called()

    def test_paths_cannot_escape_even_with_a_resealed_manifest(self):
        self.prepare()
        manifest = self.folder / "manifest.json"
        data = study.read(manifest, "B02")
        plan = study.read(self.folder / "plan.json", "B02")
        with patch.object(camera, "file_digest") as digest:
            for name in ("../outside.mp4", "//server/media/video.mp4", "https://example.com/a.mkv", "C:/a.mkv"):
                data["items"][0]["paths"] = [name]
                study.save({manifest: data, self.folder / "freeze.json": study.seal(data, plan)})
                self.assertEqual(self.cli(code=1)["failed"], 1)
            digest.assert_not_called()
            with self.assertRaises(ValueError):
                camera.run("../B02")

    def test_links_blocked_on_input_and_output(self):
        self.prepare()
        elsewhere = self.source.parent / "outside.mkv"
        elsewhere.hardlink_to(self.clip)
        self.assertEqual(self.cli(code=1)["failed"], 1)
        elsewhere.unlink()
        self.target.unlink()
        try:
            self.target.symlink_to(elsewhere)
        except OSError as exc:
            self.skipTest(f"symlink unavailable ({exc.errno})")
        self.cli(code=2)
        self.assertFalse(elsewhere.exists())
