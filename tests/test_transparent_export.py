import json
import os
import tempfile
import unittest
from pathlib import Path

from motionforge.export.ffmpeg_pipe import render_project
from motionforge.export.verify import verify
from motionforge.schema.project import Project
from motionforge.studio.server import publish_movie


class TransparentExportTests(unittest.TestCase):
    def test_only_explicit_plates_are_hidden_and_snapshot_is_private(self):
        canvas = {"width": 128, "height": 64}
        project = Project.model_validate({
            "schemaVersion": "1.0",
            "meta": {"title": "Plate", "designCanvas": canvas, "renderCanvas": canvas,
                     "fps": 10, "duration": .3, "backgroundColor": "#FFFFFF"},
            "assets": {},
            "compositions": {"main": {**canvas, "duration": .3, "layers": [
                {**canvas, "id": "plate", "type": "solid", "fill": "#FFFFFF", "excludeFromAlpha": True},
                {"id": "ink", "type": "solid", "width": 32, "height": 32, "fill": "#000000",
                 "transform": {"opacity": 50}},
            ]}},
        })
        plate = project.compositions["main"].layers[0]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.mov"
            render_project(project, path.parent, path)
            self.assertTrue(plate.enabled)
            report = verify(path, project)
            self.assertTrue(report["pass"])
            alpha = report["alpha"]
            self.assertTrue(alpha["channel"])
            self.assertEqual(alpha["framesWithTransparency"], 3)
            self.assertEqual(alpha["min"], 0)
            self.assertAlmostEqual(alpha["max"], 128, delta=2)
            plate.excludeFromAlpha = False
            render_project(project, path.parent, path)
            self.assertEqual(verify(path, project)["alpha"], {
                "channel": True, "framesWithTransparency": 0, "min": 255, "max": 255,
            })

    @unittest.skipUnless(os.name == "nt", "Windows open-file replacement semantics")
    def test_windows_locked_movie_keeps_old_file_and_publishes_new_pair(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "studio.mov"
            target.write_bytes(b"original")
            pending = Path(folder) / "pending.mov"
            pending.write_bytes(b"new")
            report = target.with_suffix(".verify.json")
            report.write_text("{}", encoding="utf-8")
            with target.open("rb") as locked:
                path, warnings = publish_movie(pending, target, {"path": str(pending)})
                self.assertEqual(locked.read(), b"original")
            self.assertEqual(target.read_bytes(), b"original")
            self.assertEqual(report.read_text(encoding="utf-8"), "{}")
            self.assertNotEqual(target, path)
            self.assertEqual(path.parent, target.parent)
            self.assertEqual(path.read_bytes(), b"new")
            self.assertIn(path.name, warnings[0])
            saved = json.loads(path.with_suffix(".verify.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["path"], str(path))

