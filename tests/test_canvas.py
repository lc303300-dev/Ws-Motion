import json
import tempfile
import unittest
from pathlib import Path

from motionforge.core.canvas import LONG_EDGE, even_sides, fit_long_edge, plan, render_canvas
from motionforge.export.ffmpeg_pipe import render_project
from motionforge.importers.common import project_doc
from motionforge.schema import load_project


class CanvasPlanTests(unittest.TestCase):
    def test_portrait_three_by_four(self):
        self.assertEqual(fit_long_edge(1080, 1440), (1440, 1920))

    def test_cli_defaults_and_explicit_fps(self):
        from motionforge.__main__ import parser
        cli = parser()
        for command in (["extract", "ai"], ["extract", "pdf"], ["render-3d"], ["cinema"]):
            args = command + ["source", "-o", "output", "--duration", "1"]
            opts = cli.parse_args(args)
            self.assertEqual(opts.fps, 25)
            self.assertEqual(cli.parse_args(args + ["--fps", "50"]).fps, 50)
            if command[0] == "extract":
                self.assertEqual(opts.long_edge, 1920)
            else:
                self.assertEqual((opts.width, opts.height), (1920, 1080))

    def test_vertical_artboard_keeps_long_edge_1920_and_even_sides(self):
        self.assertEqual(fit_long_edge(1125, 2000), (1080, 1920))

    def test_horizontal_artboard_keeps_long_edge_1920(self):
        self.assertEqual(fit_long_edge(1920, 1080), (1920, 1080))

    def test_square_artboard_encodes_even(self):
        self.assertEqual(fit_long_edge(500, 500), (1920, 1920))

    def test_odd_artboard_never_yields_odd_render_sides(self):
        for width, height in ((1125, 2000), (1081, 1921), (401, 601), (7, 3)):
            rendered = fit_long_edge(width, height)
            self.assertEqual([side % 2 for side in rendered], [0, 0], f"{width}x{height} -> {rendered}")

    def test_very_small_artboard_scales_up_to_the_standard(self):
        self.assertEqual(max(fit_long_edge(10, 20)), LONG_EDGE)

    def test_explicit_width_override_is_even_and_keeps_aspect(self):
        self.assertEqual(render_canvas(1125, 2000, width_override=1440), (1440, 2560))
        self.assertEqual(render_canvas(1920, 1080, width_override=721), (722, 406))
    def test_even_sides_rounds_up(self):
        self.assertEqual(even_sides(1125, 2000), (1126, 2000))

    def test_invalid_values_are_rejected(self):
        for width, height in ((0, 100), (-2, 100), (float("inf"), 10), (float("nan"), 10)):
            with self.assertRaises(ValueError):
                fit_long_edge(width, height)
        with self.assertRaises(ValueError):
            fit_long_edge(100, 100, 1)
        with self.assertRaises(ValueError):
            fit_long_edge(100, 100, 16385)

    def test_plan_reports_the_mapping(self):
        result = plan({"width": 1125, "height": 2000})
        self.assertEqual(result["render"], {"width": 1080, "height": 1920})
        self.assertTrue(result["even"])
        self.assertAlmostEqual(result["factor"], 1080 / 1125)


class ImportedProjectTests(unittest.TestCase):
    def test_import_defaults_to_the_standard_long_edge(self):
        document = project_doc("test", (1125, 2000), render_canvas(1125, 2000), 30, 6, [], {}, {})
        self.assertEqual(document["meta"]["designCanvas"], {"width": 1125, "height": 2000})
        self.assertEqual(document["meta"]["renderCanvas"], {"width": 1080, "height": 1920})
        self.assertEqual(document["compositions"]["main"]["width"], 1125)

    def test_import_keeps_artboard_coordinates(self):
        document = project_doc("test", (1125, 2000), render_canvas(1125, 2000), 30, 6, [], {}, {})
        self.assertEqual(document["meta"]["designCanvas"], {"width": 1125, "height": 2000})
        self.assertEqual(document["meta"]["renderCanvas"], {"width": 1080, "height": 1920})

    def test_import_honours_a_long_edge_request(self):
        document = project_doc("test", (1125, 2000), render_canvas(1125, 2000, long_edge=1080), 30, 6, [], {}, {})
        self.assertEqual(document["meta"]["renderCanvas"], {"width": 608, "height": 1080})

    def test_import_honours_an_explicit_width(self):
        document = project_doc("test", (1125, 2000), render_canvas(1125, 2000, width_override=2560), 30, 6, [], {}, {})
        self.assertEqual(document["meta"]["renderCanvas"], {"width": 2560, "height": 4552})


class ExportGuardTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="canvas-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "assets").mkdir()

    def write(self, width, height, name="spec.json"):
        spec = {"schemaVersion": "1.0",
                "meta": {"title": "odd", "designCanvas": {"width": width, "height": height},
                         "renderCanvas": {"width": width, "height": height}, "fps": 30, "duration": 0.1,
                         "backgroundColor": "#000000"},
                "compositions": {"main": {"width": width, "height": height, "duration": 0.1, "layers": []}}}
        path = self.root / name
        path.write_text(json.dumps(spec), encoding="utf-8")
        return path

    def test_odd_canvas_names_the_offending_side_and_the_fix(self):
        project = load_project(self.write(1125, 2000))
        with self.assertRaises(ValueError) as raised:
            render_project(project, self.root, self.root / "out.mp4")
        message = str(raised.exception)
        self.assertIn("width=1125", message)
        self.assertNotIn("height=2000", message)
        self.assertIn("motionforge canvas", message)

    def test_even_canvas_passes_the_guard(self):
        project = load_project(self.write(1080, 1920))
        self.assertEqual((project.meta.renderCanvas.width, project.meta.renderCanvas.height), (1080, 1920))


class TemplateTests(unittest.TestCase):
    """The task template seeds every new project, so it must follow the standard."""

    def test_template_is_a_standard_landscape_canvas(self):
        project = load_project(Path(__file__).resolve().parents[1] / "tasks/_template/project/spec.json")
        render, design = project.meta.renderCanvas, project.meta.designCanvas
        self.assertEqual(project.meta.fps, 25)
        self.assertEqual((render.width, render.height), (1920, 1080))
        self.assertEqual((design.width, design.height), (1920, 1080))
        self.assertEqual([render.width % 2, render.height % 2], [0, 0])
        self.assertEqual(max(render.width, render.height), LONG_EDGE)
        self.assertGreater(design.width, design.height, "the template stays landscape")


if __name__ == "__main__":
    unittest.main()
