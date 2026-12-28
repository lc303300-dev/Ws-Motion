"""Optional real AE render check. Run python -m unittest scripts.test_ae_direct on Windows."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
import wave

import av
import numpy as np
from PIL import Image

from motionforge.ae.direct import export_direct
from motionforge.ae.runner import engine_lock, resolve_ae
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import Project


def fixture(root):
    with av.open(str(root / "levels.mp4"), "w") as media:
        stream = media.add_stream("libx264", rate=10)
        stream.width, stream.height = 160, 90
        for level in (32, 66, 100, 134, 168, 202):
            pixels = np.full((90, 160, 3), level, dtype=np.uint8)
            media.mux(stream.encode(av.VideoFrame.from_ndarray(pixels, format="rgb24")))
        media.mux(stream.encode())
    with wave.open(str(root / "silence.wav"), "wb") as audio:
        audio.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(96000))
    media = dict(type="video", width=160, height=90, fit="stretch", assetId="v")
    size = dict(width=480, height=200)
    return Project.model_validate(dict(
        schemaVersion="1.0", meta=dict(title="WsMotionCheck", fps=10, duration=.6,
                                      designCanvas=size, renderCanvas=size),
        assets=dict(v=dict(type="video", src="levels.mp4"), a=dict(type="audio", src="silence.wav")),
        fonts=dict(ui=dict(family="Microsoft YaHei", fallbacks=["Arial"])),
        audio=dict(tracks=[dict(id="sound", group="SFX", assetId="a", dur=.6, fadeIn=.15, fadeOut=.2)]),
        compositions=dict(main=dict(**size, duration=.6, layers=[
            dict(media, id="still", mediaStart=.2, playbackRate=0),
            dict(media, id="reverse", transform=dict(x=160), playbackRate=-1),
            dict(media, id="remap", transform=dict(x=320), timeRemap=dict(k=[dict(t=0,v=0),dict(t=.5,v=.5)])),
            dict(id="path", type="shape", fill="#00ff00", path="M20 120 L100 120 L100 180 L20 180 Z"),
            dict(id="text", type="text", text="文字 AE", fontId="ui", fontSize=38, fill="#ffffff",
                 transform=dict(x=180,y=160), effects=[dict(type="blur",radius=1)]),
            dict(id="wrap", type="text", text="T T", maxWidth=26, fontId="ui", fontSize=32,
                 fill="#ffffff", transform=dict(x=394, y=124),
                 textAnimator=dict(duration=.3, stagger=.1, **{"from": dict(y=22, opacity=100)})),
        ]))))


def color_fixture(root):
    y, x = np.indices((64, 256))
    pixels = np.stack([x, (y * 4 + 3 * x) % 256, (x * 13 - 7 * y) % 256], axis=-1).astype(np.uint8)
    Image.fromarray(pixels).save(root / "ramp.png")
    size = dict(width=256, height=512)
    grades = [None, dict(curves={"rgb": [(0, 0), (.43, .504), (1, 1)]}, highlights=-1),
              dict(curves={"r": [(0, .05), (.4, .55), (1, 1)], "b": [(0, 0), (.6, .48), (1, .97)]}),
              dict(curves={"rgb": [(0, 0), (.5, .45), (1, 1)]}, contrast=-15, temperature=10),
              dict(saturation=-60), dict(saturation=20),
              dict(exposure=.133, contrast=-15, saturation=-10, temperature=12, tint=-11),
              dict(exposure=-.23, contrast=30, saturation=15, temperature=-6, tint=3)]
    layers = [dict(id=f"grade{i}", type="image", assetId="ramp", grade=grade, transform=dict(y=i * 64))
              for i, grade in enumerate(grades)]
    return Project.model_validate(dict(schemaVersion="1.0",
        meta=dict(title="ColorCheck", fps=24, duration=1, designCanvas=size, renderCanvas=size),
        assets=dict(ramp=dict(type="image", src="ramp.png")),
        compositions=dict(main=dict(**size, duration=1, layers=layers))))


@unittest.skipUnless(sys.platform == "win32", "Windows After Effects required")
class DirectAERender(unittest.TestCase):
    def setUp(self):
        try:
            _, self.renderer = resolve_ae()
        except FileNotFoundError:
            self.skipTest("After Effects unavailable")
        if not self.renderer:
            self.skipTest("aerender unavailable")
        cache = Path(__file__).resolve().parents[1] / ".motionforge" / "tests"
        cache.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def tiff_frames(self, project, result, count):
        # AE 25.5's default AVI module changes the ungraded RGB plate by
        # up to two levels. Its TIFF module preserves all 256 values.
        template = os.environ.get("MOTIONFORGE_AE_TIFF", "带有 Alpha 的 TIFF 序列 ")
        with engine_lock():
            run = subprocess.run([str(self.renderer), "-project", result["aep"], "-comp", project.meta.title,
                                  "-s", "0", "-e", str(count - 1), "-OMtemplate", template,
                                  "-output", str(self.root / "check_[#####].tif")],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(run.returncode, 0, run.stdout.decode("utf-8", errors="replace")[-900:])
        files = sorted(self.root.glob("check_*.tif"))
        self.assertEqual(len(files), count)
        for path in files:
            with av.open(str(path)) as media:
                yield next(media.decode(video=0)).to_ndarray(format="rgb24")

    def test_native_rgb_curves_match_all_input_levels(self):
        root = self.root
        project = color_fixture(root)
        result = export_direct(project, root, progress=lambda *_: None)
        self.assertEqual(result["bakedLayers"], [])
        self.assertEqual(result["nativeCurves"], ["grade1", "grade2", "grade3"])
        self.assertEqual(result["nativeMixers"], ["grade4", "grade5", "grade6", "grade7"])
        with Renderer(project, root) as reference:
            expected = np.frombuffer(reference.rgba(0), np.uint8).reshape(512, 256, 4)[:, :, :3]
        actual, = self.tiff_frames(project, result, 1)
        difference = np.abs(expected.astype(int) - actual)
        self.assertLessEqual(difference[:256].max(), 1)
        self.assertLessEqual(difference[256:].max(), 4, difference.reshape(8, -1, 3).max(axis=1))
        self.assertLess(difference[256:].mean(), .5)
        self.assertEqual(difference[:64].max(), 0)

    def test_lut_cuts_on_stretched_and_reversed_layers(self):
        root, fps = self.root, 29.97
        plate = np.full((24, 128, 3), [223, 48, 110], dtype=np.uint8)
        with av.open(str(root / "color.mp4"), "w") as media:
            stream = media.add_stream("libx264", rate=24)
            stream.width, stream.height, stream.pix_fmt = 128, 24, "yuv420p"
            for _ in range(48):
                media.mux(stream.encode(av.VideoFrame.from_ndarray(plate, format="rgb24")))
            media.mux(stream.encode())
        rgb = np.indices((2, 2, 2), dtype=float)[::-1].reshape(3, -1).T
        for name, order in (("swap", [1, 2, 0]), ("blue", [2, 0, 1])):
            np.savetxt(root / f"{name}.cube", rgb[:, order], fmt="%.4f", header="LUT_3D_SIZE 2",
                       comments="", encoding="utf-8")
        size = dict(width=128, height=96)
        layers = [dict(id=f"v{i}", type="video", assetId="clip", fit="native", **{"in": i * .4 / fps},
                       transform=dict(y=i * 24), mediaStart=.025 * i, playbackRate=rate)
                  for i, rate in enumerate((1, .5, 1.2, -1.5))]
        project = Project.model_validate(dict(schemaVersion="1.0",
            meta=dict(title="CutMixer", designCanvas=size, renderCanvas=size, fps=fps, duration=12 / fps),
            assets=dict(clip=dict(type="video", src="color.mp4")),
            compositions=dict(main=dict(**size, layers=layers, duration=12 / fps)),
            adjustments=[dict(id="swap", kind="lut", lut="swap.cube", start=2 / fps, end=4.2 / fps),
                         dict(id="blue", kind="lut", lut="blue.cube", start=6.3 / fps, end=10 / fps)]))
        result = export_direct(project, root, progress=lambda *_: None)
        self.assertEqual(result["nativeMixers"], ["v0", "v1", "v2", "v3"])
        self.assertEqual(result["bakedLayers"], [])
        with Renderer(project, root) as ref:
            for i, actual in enumerate(self.tiff_frames(project, result, 12)):
                expected = np.frombuffer(ref.rgba(i / fps), np.uint8).reshape(96, 128, 4)
                np.testing.assert_allclose(actual[12::24, 64], expected[12::24, 64, :3],
                                           atol=4, err_msg=f"Frame {i}")

    def test_native_layers_render_the_right_frames(self):
        root, renderer = self.root, self.renderer
        project = fixture(root)
        result = export_direct(project, root, progress=lambda *_: None)
        self.assertEqual(result["bakedLayers"], [])
        self.assertEqual(result["audioTracks"], 1)
        # Also verify the collected footage survives delivery to a new
        # location. The original AEP and its absolute paths no longer exist.
        source = Path(result["aep"]).resolve()
        target = root / "交付 样例" / "试片"
        self.assertTrue(source.parent.is_relative_to(root.resolve()))
        self.assertNotEqual(source.parent, root.resolve())
        self.assertTrue(target.resolve().is_relative_to(root.resolve()))
        target.parent.mkdir()
        source.parent.rename(target)
        self.assertFalse(source.exists())
        moved = target / source.name
        with engine_lock():
            run = subprocess.run([str(renderer), "-project", str(moved), "-comp", project.meta.title,
                                  "-s", "0", "-e", "5", "-output", str(root/"check.avi")],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        log = run.stdout.decode("utf-8", errors="replace")[-1100:]
        self.assertEqual(run.returncode, 0, log)
        # AE may replace the extension according to the active output module.
        files = [p for p in root.glob("check.*") if p.stat().st_size]
        self.assertEqual(len(files), 1, log)
        with av.open(str(files[0])) as media:
            frames = np.stack([f.to_ndarray(format="rgb24") for f in media.decode(video=0)])
        self.assertEqual(frames.shape, (6, 200, 480, 3))
        levels = frames[:, 40, [80, 240, 400], :].mean(axis=2)
        expected = np.array([32, 66, 100, 134, 168, 202])
        np.testing.assert_allclose(levels[:, 0], 100, atol=12)
        np.testing.assert_allclose(levels[:, 1], expected[::-1], atol=12)
        np.testing.assert_allclose(levels[:, 2], expected, atol=12)
        self.assertGreater(frames[:,150,60,1].min(), 200)
        self.assertGreater((frames[0,100:,160:365,:].min(axis=2) > 160).sum(), 100)
        # Verify actual AE rendering, not just serialized animator values.
        caption = frames[:, 94:, 380:, :].min(axis=3) > 160
        rows = [np.where(frame.any(axis=1))[0] for frame in (caption[0], caption[-1])]
        self.assertGreater(rows[-1][-1] - rows[-1][0], 50)
        np.testing.assert_allclose(rows[0][[0, -1]] - rows[-1][[0, -1]], 22, atol=2)
