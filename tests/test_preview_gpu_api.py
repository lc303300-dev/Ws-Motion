import base64
import io
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import av
import numpy as np
import skia
import uvicorn
from PIL import Image

from motionforge.core.media_video import generate_alpha_web_proxy
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import load_project
from motionforge.studio.server import create_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _write_sample_png(path: Path, width: int = 120, height: int = 80):
    surface = skia.Surface(width, height)
    canvas = surface.getCanvas()
    canvas.clear(skia.ColorSetARGB(255, 40, 130, 220))
    data = surface.makeImageSnapshot().encodeToData(skia.kPNG, 90)
    path.write_bytes(bytes(data))


def _write_sample_mp4(path: Path, width: int = 160, height: int = 90):
    with av.open(str(path), mode="w") as container:
        stream = container.add_stream("libx264", rate=10)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        for i in range(4):
            arr = np.full((height, width, 3), 60 + i * 30, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def _write_sample_alpha_mov(path: Path, width: int = 120, height: int = 80):
    with av.open(str(path), mode="w") as container:
        stream = container.add_stream("qtrle", rate=10)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "argb"
        for i in range(3):
            arr = np.zeros((height, width, 4), dtype=np.uint8)
            arr[:, :, 0] = 200
            arr[10:60, 10:100, 1] = 220
            arr[10:60, 10:100, 2] = 170
            arr[10:60, 10:100, 3] = 50 + i * 40
            frame = av.VideoFrame.from_ndarray(arr, format="argb")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


class PreviewGpuApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mf-gpu-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project_dir = self.root / "project"
        self.assets_dir = self.project_dir / "assets"
        self.assets_dir.mkdir(parents=True)

        _write_sample_png(self.assets_dir / "card.png")
        _write_sample_mp4(self.assets_dir / "bg.mp4")
        _write_sample_alpha_mov(self.assets_dir / "stroke.mov")

        spec = {
            "schemaVersion": "1.0",
            "meta": {
                "title": "GPU Preview Test",
                "designCanvas": {"width": 1280, "height": 720},
                "renderCanvas": {"width": 1280, "height": 720},
                "fps": 30,
                "duration": 2.0,
                "backgroundColor": "#111827",
            },
            "fonts": {
                "ui": {"family": "Arial", "fallbacks": ["Microsoft YaHei"]},
            },
            "assets": {
                "card-img": {"type": "image", "src": "assets/card.png"},
                "bg-vid": {"type": "video", "src": "assets/bg.mp4", "fps": 10},
                "alpha-vid": {"type": "video", "src": "assets/stroke.mov", "fps": 10, "duration": 0.3},
            },
            "compositions": {
                "main": {
                    "width": 1280,
                    "height": 720,
                    "duration": 2.0,
                    "layers": [
                        {
                            "id": "bg",
                            "type": "video",
                            "assetId": "bg-vid",
                            "fit": "cover",
                            "in": 0,
                            "out": 2.0,
                        },
                        {
                            "id": "stroke", "type": "video", "assetId": "alpha-vid", "in": 0, "out": 0.3,
                        },
                        {
                            "id": "photo",
                            "type": "image",
                            "assetId": "card-img",
                            "in": 0,
                            "out": 2.0,
                            "effects": [{"type": "drop_shadow", "blur": 8, "distance": 4, "opacity": 0.6}],
                        },
                        {
                            "id": "headline",
                            "type": "text",
                            "text": "MotionForge",
                            "fontId": "ui",
                            "fontSize": 64,
                            "fill": "#FFFFFF",
                            "in": 0,
                            "out": 2.0,
                            "shimmer": {"enabled": True, "progress": 0.5},
                        },
                        {
                            "id": "animated-sub",
                            "type": "text",
                            "text": "Hello GPU",
                            "fontId": "ui",
                            "fontSize": 42,
                            "fill": "#76E3CE",
                            "in": 0,
                            "out": 2.0,
                            "textAnimator": {
                                "by": "char",
                                "stagger": 0.03,
                                "duration": 0.25,
                                "ease": "ease-out",
                                "from": {"y": 24, "opacity": 0},
                            },
                        },
                    ],
                }
            },
        }
        self.spec_path = self.project_dir / "spec.json"
        self.spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_renderer_bake_helpers(self):
        project = load_project(self.spec_path)
        with Renderer(project, self.project_dir, preview=True) as renderer:
            png, bounds = renderer.bake_layer_sprite("main", "headline", scale=1.0)
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(len(bounds), 4)
            self.assertLess(bounds[0], bounds[2])
            self.assertLess(bounds[1], bounds[3])

            photo_png, photo_bounds = renderer.bake_layer_sprite("main", "photo", scale=0.75)
            self.assertTrue(photo_png.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertLess(photo_bounds[0], 0)  # includes effect padding

            atlas_png, meta = renderer.bake_text_blocks("main", "animated-sub", scale=1.0)
            self.assertTrue(atlas_png.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(meta["maxBlock"], 7)  # "Hello GPU" has 8 non-space chars -> block 0..7
            self.assertEqual(len(meta["blocks"]), 8)

    def test_studio_gpu_bake_and_proxy_endpoints(self):
        port = _free_port()
        app = create_app(self.spec_path, tasks=self.root)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (setattr(server, "should_exit", True), thread.join(timeout=5)))

        base = f"http://127.0.0.1:{port}"
        for _ in range(50):
            try:
                with urllib.request.urlopen(f"{base}/api/health", timeout=1) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.05)

        with urllib.request.urlopen(f"{base}/api/project", timeout=5) as resp:
            project_data = json.loads(resp.read().decode("utf-8"))
        vid = project_data["assets"]["bg-vid"]
        self.assertIn("proxyUrl", vid)
        self.assertEqual((vid["width"], vid["height"]), (160, 90))
        self.assertAlmostEqual(vid["duration"], 0.4)
        for name, mode in (("bg-vid", "RGB"), ("alpha-vid", "RGBA")):
            strip = base + project_data["assets"][name]["url"].replace("/media/", "/api/timeline-strip/")
            with urllib.request.urlopen(strip + "&times=0.2,0,0.2", timeout=5) as resp:
                self.assertEqual(resp.headers["Cache-Control"], "no-store")
                frames = json.load(resp)["frames"]
            self.assertEqual(len(frames), 3)
            self.assertEqual(frames[0], frames[2])
            self.assertNotEqual(frames[0], frames[1])
            with Image.open(io.BytesIO(base64.b64decode(frames[0].split(",")[1]))) as image:
                self.assertEqual((image.mode, image.height), (mode, 76))
                if mode == "RGBA":
                    self.assertAlmostEqual(image.getpixel((40, 40))[3], 200, delta=1)
        for times in ("nan", "0,-1", "inf", "", "1,"*12 + "2"):
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(strip + "&times=" + times, timeout=5)
            self.assertEqual(error.exception.code, 422)
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(strip + "old&times=0", timeout=5)
        self.assertEqual(error.exception.code, 409)
        self.assertIsNone(project_data["spec"]["assets"]["bg-vid"].get("duration"))

        with urllib.request.urlopen(f"{base}{vid['proxyUrl']}", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn(resp.headers.get("X-Proxy-State"), ("source", "ready"))
            if resp.headers.get("X-Proxy-State") == "source":
                self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
            else:
                self.assertIn("max-age=300", resp.headers.get("Cache-Control", ""))
            self.assertGreater(len(resp.read()), 100)

        alpha_vid = project_data["assets"]["alpha-vid"]
        with urllib.request.urlopen(f"{base}{alpha_vid['proxyUrl']}", timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get_content_type(), "video/webm")
            self.assertEqual(resp.headers.get("X-Proxy-State"), "ready")
            self.assertIn("max-age=300", resp.headers.get("Cache-Control", ""))
            self.assertGreater(len(resp.read()), 100)

        generated = generate_alpha_web_proxy(self.assets_dir / "stroke.mov", self.project_dir / ".cache/proxy")
        self.assertIsNotNone(generated)
        self.assertTrue(generated.name.endswith(".alpha.webm"))

        with urllib.request.urlopen(f"{base}/api/preview/bake?comp=main&layer=headline&scale=1.0", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get_content_type(), "image/png")
            self.assertIsNotNone(resp.headers.get("X-Bake-Left"))
            first_png = resp.read()
            self.assertTrue(first_png.startswith(b"\x89PNG\r\n\x1a\n"))

        with urllib.request.urlopen(f"{base}/api/preview/bake?comp=main&layer=headline&scale=1.0", timeout=5) as resp:
            self.assertEqual(resp.read(), first_png)

        for route, layer in (("bake", "headline"), ("bake-blocks", "animated-sub")):
            with self.assertRaises(urllib.error.HTTPError) as stale:
                urllib.request.urlopen(f"{base}/api/preview/{route}?layer={layer}&revision=-1", timeout=5)
            self.assertEqual(stale.exception.code, 409)
            stale.exception.close()

        with urllib.request.urlopen(f"{base}/api/preview/bake-blocks?comp=main&layer=animated-sub&scale=1.0", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(payload["blocks"]), 8)
            self.assertTrue(payload["atlasDataUrl"].startswith("data:image/png;base64,"))
            decoded = base64.b64decode(payload["atlasDataUrl"].split(",", 1)[1])
            self.assertTrue(decoded.startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
