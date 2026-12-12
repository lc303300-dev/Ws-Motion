import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
import skia
from py_aep import parse

from motionforge.ae.direct import export_direct
from motionforge.ae.spec2ae import Compiler
from motionforge.export.ffmpeg_pipe import render_project
from motionforge.export.verify import verify
from motionforge.schema.project import load_project
from motionforge.studio.server import export_canvas


def _write_png(path: Path, width: int = 200, height: int = 120):
    surface = skia.Surface(width, height)
    canvas = surface.getCanvas()
    canvas.clear(skia.ColorSetARGB(255, 70, 160, 230))
    data = surface.makeImageSnapshot().encodeToData(skia.kPNG, 90)
    path.write_bytes(bytes(data))


def _write_wav(path: Path, seconds: float = 1.0, sample_rate: int = 48000):
    frames = int(seconds * sample_rate)
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(frames * 2))


def _write_mp4(path: Path, width: int = 160, height: int = 90):
    with av.open(str(path), mode="w") as container:
        stream = container.add_stream("libx264", rate=10)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        for i in range(4):
            arr = np.full((height, width, 3), 50 + i * 30, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


class ExportPerfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mf-export-perf-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.assets = self.root / "assets"
        self.assets.mkdir()
        _write_png(self.assets / "card.png")
        _write_wav(self.assets / "tone.wav", 1.0)
        _write_mp4(self.assets / "clip.mp4")

    def _write_spec(self, data: dict, name: str = "spec.json") -> Path:
        path = self.root / name
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return path

    def test_parallel_mp4_export_nvenc_and_libx264_pass_verify(self):
        spec = {
            "schemaVersion": "1.0",
            "meta": {
                "title": "Parallel MP4 Test",
                "designCanvas": {"width": 640, "height": 360},
                "renderCanvas": {"width": 640, "height": 360},
                "fps": 30,
                "duration": 1.2,
                "backgroundColor": "#0F172A",
                "motionWindows": [[0.0, 0.4]],
                "stillWindows": [[0.6, 0.9]],
            },
            "assets": {
                "card": {"type": "image", "src": "assets/card.png"},
                "tone": {"type": "audio", "src": "assets/tone.wav"},
            },
            "compositions": {
                "main": {
                    "width": 640,
                    "height": 360,
                    "duration": 1.2,
                    "layers": [
                        {
                            "id": "card",
                            "type": "image",
                            "assetId": "card",
                            "transform": {
                                "x": {"k": [{"t": 0.0, "v": 20, "ease": "ease-out"}, {"t": 0.45, "v": 320}]},
                                "y": 100,
                            },
                        }
                    ],
                }
            },
            "audio": {
                "tracks": [
                    {"id": "bgm", "group": "BGM", "assetId": "tone", "start": 0.0, "dur": 1.0},
                ]
            },
        }
        project = export_canvas(load_project(self._write_spec(spec)), "720")

        out_auto = self.root / "out_auto.mp4"
        with patch("motionforge.export.ffmpeg_pipe.os.cpu_count", return_value=8):
            render_project(project, self.root, out_auto)
        report_auto = verify(out_auto, project)
        self.assertTrue(report_auto["pass"], report_auto)

        out_x264 = self.root / "out_x264.mp4"
        with patch("motionforge.export.ffmpeg_pipe.os.cpu_count", return_value=8):
            render_project(project, self.root, out_x264, use_nvenc=False)
        report_x264 = verify(out_x264, project)
        self.assertTrue(report_x264["pass"], report_x264)

    def test_compiler_bake_static_single_png_and_active_range(self):
        spec = {
            "schemaVersion": "1.0",
            "meta": {
                "title": "Bake Range Test",
                "designCanvas": {"width": 640, "height": 360},
                "renderCanvas": {"width": 640, "height": 360},
                "fps": 30,
                "duration": 4.0,
            },
            "compositions": {
                "main": {
                    "width": 640,
                    "height": 360,
                    "duration": 4.0,
                    "layers": [
                        {
                            "id": "static-blur",
                            "type": "shape",
                            "path": "M 40 40 H 180 V 140 H 40 Z",
                            "fill": "#38BDF8",
                            "effects": [{"type": "blur", "radius": 6}],
                            "in": 0.0,
                            "out": 4.0,
                        },
                        {
                            "id": "trim-anim",
                            "type": "shape",
                            "path": "M 50 200 L 500 200",
                            "stroke": {"color": "#F59E0B", "width": 6},
                            "trim": {"end": {"k": [{"t": 1.0, "v": 0}, {"t": 2.0, "v": 100}]}},
                            "in": 1.0,
                            "out": 2.0,
                        },
                    ],
                }
            },
        }
        project = load_project(self._write_spec(spec))
        out_dir = self.root / "compiled"
        compiler = Compiler(project, self.root, out_dir)
        comp = compiler.project.compositions["main"]

        static_entry = compiler.bake(comp.layers[0], comp)
        self.assertEqual(static_entry["pngs"], 1)
        self.assertEqual(len(list((out_dir / static_entry["dir"]).glob("*.png"))), 1)

        anim_entry = compiler.bake(comp.layers[1], comp)
        self.assertEqual(anim_entry["pngs"], 30)
        self.assertEqual(anim_entry["startF"], 30)
        self.assertEqual(anim_entry["inF"], 30)
        self.assertEqual(anim_entry["outF"], 60)
        self.assertEqual(len(list((out_dir / anim_entry["dir"]).glob("*.png"))), 30)

    def test_direct_export_bakes_static_text_sprite_with_native_opacity_keys(self):
        spec = {
            "schemaVersion": "1.0",
            "meta": {
                "title": "Direct Sprite Test",
                "designCanvas": {"width": 640, "height": 360},
                "renderCanvas": {"width": 640, "height": 360},
                "fps": 30,
                "duration": 4.0,
            },
            "fonts": {"ui": {"family": "Arial", "fallbacks": ["Microsoft YaHei"]}},
            "assets": {"card": {"type": "image", "src": "assets/card.png"}},
            "compositions": {
                "main": {
                    "width": 640,
                    "height": 360,
                    "duration": 4.0,
                    "layers": [
                        {
                            "id": "card-blur",
                            "type": "image",
                            "assetId": "card",
                            "effects": [{"type": "drop_shadow", "blur": 8, "distance": 4, "opacity": 0.5}],
                            "in": 0.0,
                            "out": 4.0,
                        },
                        {
                            "id": "headline",
                            "type": "text",
                            "text": "Fast AE",
                            "fontId": "ui",
                            "fontSize": 48,
                            "fill": "#FFFFFF",
                            "transform": {
                                "x": 120,
                                "y": 160,
                                "opacity": {"k": [{"t": 0.5, "v": 0}, {"t": 1.0, "v": 100}]},
                            },
                            "in": 0.5,
                            "out": 4.0,
                        },
                    ],
                }
            },
        }
        project = load_project(self._write_spec(spec))
        result = export_direct(project, self.root, progress=lambda *_: None)
        self.assertEqual(result["bakedLayers"], ["card-blur", "headline"])
        baked_dirs = list((Path(result["aep"]).parent / "assets").glob("baked-*"))
        self.assertEqual(len(baked_dirs), 2)
        for directory in baked_dirs:
            self.assertEqual(len(list(directory.glob("*.png"))), 1)

        parsed = parse(Path(result["aep"])).project
        main_comp = next(c for c in parsed.compositions if c.name == "主画面")
        headline_layer = next(layer for layer in main_comp.layers if layer.name == "headline")
        self.assertEqual(len(headline_layer.transform.opacity.keyframes), 2)

    def test_direct_export_cover_native_and_basematrix_single_png(self):
        spec = {
            "schemaVersion": "1.0",
            "meta": {
                "title": "Cover and BaseMatrix Test",
                "designCanvas": {"width": 640, "height": 360},
                "renderCanvas": {"width": 640, "height": 360},
                "fps": 30,
                "duration": 2.0,
            },
            "assets": {"card": {"type": "image", "src": "assets/card.png"}},
            "compositions": {
                "main": {
                    "width": 640,
                    "height": 360,
                    "duration": 2.0,
                    "layers": [
                        {
                            "id": "cover-bg",
                            "type": "image",
                            "assetId": "card",
                            "fit": "cover",
                            "in": 0.0,
                            "out": 2.0,
                        },
                        {
                            "id": "tilted-card",
                            "type": "image",
                            "assetId": "card",
                            "baseMatrix": [1, 0.03, -0.13, 1, 0, 0],
                            "transform": {"x": 100, "y": 80, "anchor": [100, 60]},
                            "effects": [{"type": "drop_shadow", "blur": 8, "distance": 6, "opacity": 0.5}],
                            "in": 0.0,
                            "out": 2.0,
                        },
                        {
                            "id": "masked-slide",
                            "type": "image",
                            "assetId": "card",
                            "masks": [{"path": "M 20 10 H 120 V 90 H 20 Z"}],
                            "transform": {"x": {"k": [{"t": 0.0, "v": 10}, {"t": 1.0, "v": 200}]}, "y": 40},
                            "in": 0.0,
                            "out": 2.0,
                        },
                    ],
                }
            },
        }
        project = load_project(self._write_spec(spec))
        result = export_direct(project, self.root, progress=lambda *_: None)
        self.assertEqual(result["bakedLayers"], ["tilted-card", "masked-slide"])
        baked_dirs = list((Path(result["aep"]).parent / "assets").glob("baked-*"))
        self.assertEqual(len(baked_dirs), 2)
        for directory in baked_dirs:
            self.assertEqual(len(list(directory.glob("*.png"))), 1)

        parsed = parse(Path(result["aep"])).project
        main_comp = next(c for c in parsed.compositions if c.name == "主画面")
        tilted = next(layer for layer in main_comp.layers if layer.name == "tilted-card")
        self.assertIsNotNone(tilted.parent)
        self.assertIn("affine", tilted.parent.name)
        masked = next(layer for layer in main_comp.layers if layer.name == "masked-slide")
        self.assertEqual(len(masked.transform.position.get_separation_follower(0).keyframes), 2)
        cover = next(layer for layer in main_comp.layers if layer.name == "cover-bg")
        self.assertGreater(cover.transform.scale.value[0], 300)

    def test_direct_export_retimed_video_uses_native_stretch(self):
        spec = {
            "schemaVersion": "1.0",
            "meta": {
                "title": "Retimed Video Test",
                "designCanvas": {"width": 640, "height": 360},
                "renderCanvas": {"width": 640, "height": 360},
                "fps": 30,
                "duration": 2.0,
            },
            "assets": {"clip": {"type": "video", "src": "assets/clip.mp4", "fps": 10, "duration": 0.4}},
            "compositions": {
                "main": {
                    "width": 640,
                    "height": 360,
                    "duration": 2.0,
                    "layers": [
                        {
                            "id": "retimed-vid",
                            "type": "video",
                            "assetId": "clip",
                            "fit": "cover",
                            "playbackRate": 1.25,
                            "in": 0.2,
                            "out": 0.5,
                        }
                    ],
                }
            },
        }
        project = load_project(self._write_spec(spec))
        result = export_direct(project, self.root, progress=lambda *_: None)
        self.assertEqual(result["bakedLayers"], [])
        parsed = parse(Path(result["aep"])).project
        main_comp = next(c for c in parsed.compositions if c.name == "主画面")
        vid = next(layer for layer in main_comp.layers if layer.name == "retimed-vid")
        self.assertAlmostEqual(vid.stretch, 80.0, places=2)


if __name__ == "__main__":
    unittest.main()
