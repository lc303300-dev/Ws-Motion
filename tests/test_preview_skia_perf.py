import json
import tempfile
import unittest
from pathlib import Path

import skia

from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import load_project
from motionforge.studio.server import Viewport, changed_time_intervals


def _write_large_png(path: Path, width: int = 2400, height: int = 1600):
    surface = skia.Surface(width, height)
    canvas = surface.getCanvas()
    canvas.clear(skia.ColorSetARGB(255, 45, 110, 190))
    data = surface.makeImageSnapshot().encodeToData(skia.kPNG, 85)
    path.write_bytes(bytes(data))


class PreviewSkiaPerfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mf-skia-perf-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project_dir = self.root / "project"
        self.assets_dir = self.project_dir / "assets"
        self.assets_dir.mkdir(parents=True)
        _write_large_png(self.assets_dir / "big.png", 2400, 1600)

        self.spec = {
            "schemaVersion": "1.0",
            "meta": {
                "title": "Skia Perf Test",
                "designCanvas": {"width": 2560, "height": 1440},
                "renderCanvas": {"width": 2560, "height": 1440},
                "fps": 30,
                "duration": 4.0,
                "backgroundColor": "#101820",
                "transparent": False,
            },
            "fonts": {"ui": {"family": "Arial"}},
            "assets": {"big": {"type": "image", "src": "assets/big.png"}},
            "compositions": {
                "main": {
                    "width": 2560,
                    "height": 1440,
                    "duration": 4.0,
                    "layers": [
                        {
                            "id": "bg-card",
                            "type": "image",
                            "assetId": "big",
                            "in": 0.0,
                            "out": 2.0,
                        },
                        {
                            "id": "tail-solid",
                            "type": "solid",
                            "fill": "#38BDF8",
                            "width": 400,
                            "height": 200,
                            "in": 2.0,
                            "out": 4.0,
                        },
                        {
                            "id": "child-solid",
                            "type": "solid",
                            "parent": "bg-card",
                            "fill": "#F472B6",
                            "width": 100,
                            "height": 100,
                            "in": 0.5,
                            "out": 1.5,
                        },
                    ],
                }
            },
        }
        self.spec_path = self.project_dir / "spec.json"
        self.spec_path.write_text(json.dumps(self.spec, indent=2), encoding="utf-8")

    def _project_from_spec(self, spec_dict):
        self.spec_path.write_text(json.dumps(spec_dict, indent=2), encoding="utf-8")
        return load_project(self.spec_path)

    def test_preview_image_downscales_in_preview_mode_only(self):
        project = load_project(self.spec_path)
        with Renderer(project, self.project_dir, preview=True, playback_edge=480) as preview_r:
            img, original = preview_r.preview_image("big", 480)
            self.assertEqual(original, (2400, 1600))
            self.assertLess(max(img.width(), img.height()), 2400)
            self.assertEqual(max(img.width(), img.height()), 512)

        with Renderer(project, self.project_dir, preview=False) as export_r:
            img, original = export_r.preview_image("big", 480)
            self.assertEqual(original, (2400, 1600))
            self.assertEqual((img.width(), img.height()), (2400, 1600))

    def test_changed_time_intervals(self):
        base = load_project(self.spec_path)

        title_only = json.loads(json.dumps(self.spec))
        title_only["meta"]["title"] = "Renamed"
        self.assertEqual(changed_time_intervals(base, self._project_from_spec(title_only)), [])

        tail_edit = json.loads(json.dumps(self.spec))
        tail_edit["compositions"]["main"]["layers"][1]["fill"] = "#22C55E"
        intervals = changed_time_intervals(base, self._project_from_spec(tail_edit))
        self.assertEqual(intervals, [(2.0, 4.0)])

        parent_edit = json.loads(json.dumps(self.spec))
        parent_edit["compositions"]["main"]["layers"][0]["transform"] = {"x": 50}
        parent_intervals = changed_time_intervals(base, self._project_from_spec(parent_edit))
        self.assertEqual(parent_intervals, [(0.0, 2.0)])

        extended_child = json.loads(json.dumps(parent_edit))
        extended_child["compositions"]["main"]["layers"][2]["out"] = 2.8
        self.assertEqual(changed_time_intervals(base, self._project_from_spec(extended_child)), [(0.0, 2.8)])

        fps_change = json.loads(json.dumps(self.spec))
        fps_change["meta"]["fps"] = 24
        self.assertIsNone(changed_time_intervals(base, self._project_from_spec(fps_change)))

    def test_viewport_ram_batch_and_partial_invalidation(self):
        base = load_project(self.spec_path)
        viewport = Viewport(self.project_dir, {})
        self.addCleanup(viewport.close)

        # Render early frames (0..4 at t=0..0.13s) and late frames (70..74 at t=2.33..2.43s)
        early = viewport.ram_batch(base, 1, 0, 4, "quarter")
        late = viewport.ram_batch(base, 1, 70, 74, "quarter")
        self.assertEqual(len(early), 4)
        self.assertEqual(len(late), 4)
        self.assertEqual([m["frameIndex"] for m, _ in early], [0, 1, 2, 3])
        self.assertEqual([m["frameIndex"] for m, _ in late], [70, 71, 72, 73])

        # Edit only tail-solid (2.0s..4.0s) -> frames 0..3 stay cached, frames 70..73 invalidated
        tail_edit = json.loads(json.dumps(self.spec))
        tail_edit["compositions"]["main"]["layers"][1]["fill"] = "#EF4444"
        updated = self._project_from_spec(tail_edit)
        reused = viewport.ram_batch(updated, 2, 0, 4, "quarter")
        self.assertTrue(all(meta["serverMs"] == 0.0 and meta["revision"] == 2 for meta, _ in reused))
        rebuilt = viewport.ram_batch(updated, 2, 70, 74, "quarter")
        self.assertTrue(all(meta["revision"] == 2 for meta, _ in rebuilt))

    def test_settled_encoding_and_max_edge(self):
        opaque_proj = load_project(self.spec_path)
        viewport = Viewport(self.project_dir, {})
        self.addCleanup(viewport.close)

        meta, binary = viewport.frame(opaque_proj, 1, 0.5, 1.0, max_edge=1280)
        self.assertEqual(meta["mime"], "image/jpeg")
        self.assertTrue(meta["settled"])
        self.assertEqual((meta["width"], meta["height"]), (1280, 720))
        self.assertTrue(binary.startswith(b"\xff\xd8\xff"))

        trans_spec = json.loads(json.dumps(self.spec))
        trans_spec["meta"]["transparent"] = True
        trans_proj = self._project_from_spec(trans_spec)
        t_meta, t_binary = viewport.frame(trans_proj, 2, 0.5, 1.0, max_edge=1280)
        self.assertEqual(t_meta["mime"], "image/png")
        self.assertTrue(t_meta["settled"])
        self.assertTrue(t_binary.startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
