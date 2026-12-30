import json
import subprocess
import tempfile
import time
import unittest
import wave
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
import skia
from py_aep import parse

from motionforge.ae.direct import export_direct
from motionforge.ae.spec2ae import Compiler
from motionforge.core.render_plan import continuous_plate
from motionforge.export.ffmpeg_pipe import _stream_frames, alpha_snapshot, render_project
from motionforge.export.verify import verify
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import load_project
from motionforge.studio.server import Export, Patch, create_app, export_canvas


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

    def _fixture(self):
        size = {"width": 256, "height": 160}
        return self._write_spec({
            "schemaVersion": "1.0",
            "meta": {"title": "Export", "designCanvas": size, "renderCanvas": size,
                     "fps": 30, "duration": 2.0},
            "assets": {"img": {"type": "image", "src": "assets/card.png"},
                       "clip": {"type": "video", "src": "assets/clip.mp4"}},
            "compositions": {"main": {**size, "duration": 2.0, "layers": [
                {"id": "card", "type": "image", "assetId": "img"},
                {"id": "film", "type": "video", "assetId": "clip", "out": .4},
                {"id": "ink", "type": "solid", "width": 65, "height": 80, "fill": "#F0123A",
                 "transform": {"opacity": 55, "x": {"k": [{"t": .5, "v": 0}, {"t": 1.4, "v": 220}]}}},
            ]}},
        })

    def test_shared_slots_preserve_order_bgra_alpha_and_held_tail(self):
        project = load_project(self._fixture())
        for workers, alpha in ((1, False), (2, True)):
            with Renderer(project, self.root) as reference:
                writes = []
                start = 11 if workers > 1 else 0

                class Pipe:
                    def write(self, data):
                        expected = reference._pixels((start + len(writes)) / 30, alpha=alpha, scale=1.0,
                                                     destination=None, premul=alpha)
                        rgba = np.frombuffer(expected, np.uint8).reshape(-1, 4)
                        writes.append(bytes(data) == rgba[:, [2, 1, 0, 3]].tobytes())

                _stream_frames(project, self.root, Pipe(), 59-start, workers, alpha, None, None, first_frame=start)
                self.assertEqual(writes, [True] * (59-start))

    def test_video_destination_and_letterbox_keep_exact_pixels(self):
        project = load_project(self._fixture())
        comp = project.compositions["main"]
        card, film, ink = comp.layers
        film.out = 2
        film.fit = "contain"
        comp.layers = [film, card]
        project.assets["clip"].fps = project.meta.fps
        self.assertTrue(continuous_plate(project))
        comp.layers.append(ink)
        self.assertFalse(continuous_plate(project))
        comp.layers.pop()
        for fit in ("contain", "cover", "stretch"):
            film.fit = fit
            with Renderer(project, self.root) as target, Renderer(project, self.root) as reference:
                with patch.object(reference, "_video_covers", return_value=False):
                    for t in (0, .23, .7, .1):
                        raw = bytearray(b"\x95" * (256 * 160 * 4))
                        target.write_bgra(t, raw)
                        rgba = np.frombuffer(reference.rgba(t), np.uint8).reshape(-1, 4)
                        self.assertTrue(raw == rgba[:, [2, 1, 0, 3]].tobytes(), (fit, t))

    def test_named_export_location_and_collision(self):
        from fastapi import HTTPException
        from motionforge.studio.export_destination import DEFAULT_PREFIX, export_name
        spec = self._fixture()
        app = create_app(spec, tasks=self.root)
        api = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
        initial = api["/api/project"]()
        self.assertEqual(initial["outputName"], f"{DEFAULT_PREFIX}Export")
        self.assertEqual(export_name(f"{DEFAULT_PREFIX}Export"), f"{DEFAULT_PREFIX}Export")
        self.assertEqual(export_name("   "), f"{DEFAULT_PREFIX}未命名工程")
        self.assertEqual(export_name("NUL"), f"{DEFAULT_PREFIX}项目-NUL")
        self.assertEqual(Path(initial["outputDirectory"]), self.root / "04-deliver")
        default_job = api["/api/export"](Export(format="mp4"))
        for _ in range(500):
            default_state = api["/api/export/{job_id}"](default_job["jobId"])
            if default_state["status"] in ("done", "failed"):
                break
            time.sleep(.05)
        self.assertEqual(default_state["status"], "done", default_state)
        self.assertEqual(Path(default_state["render"]["output"]), self.root / "04-deliver" / f"{DEFAULT_PREFIX}Export.mp4")
        folder = self.root / "交付 副本"
        folder.mkdir()
        with patch("motionforge.studio.server.pick_folder", return_value=str(folder)):
            selected = api["/api/exports/pick-folder"]()["directory"]
        for name in ("../clip", "NUL", " ", "x:y"):
            with self.assertRaises(HTTPException):
                api["/api/export"](Export(format="mp4", outputName=name))
        old = folder / "中文成片.mp4"
        old.write_bytes(b"keep")
        job = api["/api/export"](Export(format="mp4", outputName=old.name, outputDirectory=selected))
        for _ in range(500):
            state = api["/api/export/{job_id}"](job["jobId"])
            if state["status"] in ("done", "failed"):
                break
            time.sleep(.05)
        self.assertEqual(state["status"], "done", state)
        self.assertEqual(old.read_bytes(), b"keep")
        result = folder / "中文成片(1).mp4"
        self.assertEqual(Path(state["render"]["output"]), result)
        self.assertEqual(api["/api/exports"]()["exports"][0]["path"], str(result))
        self.assertTrue(result.with_suffix(".verify.json").is_file())

    def test_handoff_excludes_video_and_rebinds_lut(self):
        import zipfile
        from scripts.jianying_handoff import payload, digest

        folder = self.root / "draft"
        folder.mkdir()
        cube = self.root / "camera.cube"
        cube.write_bytes(b"color")
        cube.with_suffix(".jpeg").write_bytes(b"preview")
        (folder / "draft_cover.jpg").write_bytes(b"cover")
        material = dict(texts=[], videos=[dict(path=str(self.root / "raw.mp4"))], audios=[],
                        effects=[dict(type="lut", path=str(cube)+";bundle", value=.52)])
        content = folder / "draft_content.json"
        content.write_text(json.dumps(dict(id="1", materials=material)), encoding="utf-8")
        (folder / "draft_meta_info.json").write_text(
            json.dumps(dict(draft_id="1", draft_materials=[])), encoding="utf-8")
        receipt = dict(folder=str(folder), mode="originals", verified=True, id="1", contentSha256=digest(content))
        (self.root / "verified.json").write_text(json.dumps(receipt), encoding="utf-8")
        (self.root / "LutImportCfg.json").write_text(json.dumps([dict(path=str(cube))]), encoding="utf-8")
        output = self.root / "payload.zip"
        payload(folder, output, self.root)
        with zipfile.ZipFile(output) as archive:
            self.assertFalse(any(n.endswith(".mp4") for n in archive.namelist()))
            self.assertEqual(archive.read("Resources/LUT/look-0.cube"), b"color")
            fx = json.loads(archive.read("draft_content.json"))["materials"]["effects"][0]
            self.assertEqual((fx["path"], fx["value"]), ("@PATH0@", .52))

    def test_local_lut_registration_matches_bytes_not_name(self):
        from motionforge.export.native_grade import bind_local_luts
        library = self.root / "JianyingPro/User Data/Resources/Lut"
        library.mkdir(parents=True)
        source = self.root / "look-0.cube"
        source.write_bytes(b"camera A")
        wrong = library / source.name
        wrong.write_bytes(b"camera B")
        registered = library / "camera.cube"
        registered.write_bytes(source.read_bytes())
        cfg = library / "LutImportCfg.json"
        effects = [dict(type="lut", name=source.name, path=source.as_posix()+";bundle", value=.8)
                   for _ in range(2)]
        data = {"materials": {"effects": effects}}
        with patch.dict("os.environ", LOCALAPPDATA=str(self.root)), \
                patch("motionforge.studio.local_apps.permission", return_value="synthetic-grant"):
            self.assertEqual(bind_local_luts(data), 0)
            entries = [dict(path=str(wrong)), dict(path=str(source)), dict(path=str(library/"missing.cube"))]
            cfg.write_text(json.dumps(entries), encoding="utf-8")
            self.assertEqual(bind_local_luts(data), 0)
            self.assertEqual(effects[0]["path"], source.as_posix()+";bundle")
            entries.append(dict(path=registered.as_posix(), title="camera.cube"))
            cfg.write_text(json.dumps(entries), encoding="utf-8")
            missing = dict(type="lut", path=(self.root / "missing.cube").as_posix())
            data["materials"]["effects"] = effects + [missing, dict(type="lut", path=None)]
            self.assertEqual(bind_local_luts(data), 2)
            self.assertEqual(missing["path"], (self.root / "missing.cube").as_posix())
            for effect in effects:
                self.assertEqual(effect["name"], "camera.cube")
                self.assertEqual(effect["path"], registered.as_posix()+";bundle")
                self.assertEqual(effect["value"], .8)

    def test_originals_native_grades_and_pr(self):
        import importlib.util
        import xml.etree.ElementTree as ET
        from motionforge.export.premiere import export_xml
        size = dict(width=160,height=90)
        shot = dict(type="video",assetId="clip",fit="cover",**size)
        lut = "assets/color.cube"
        (self.root/lut).write_text("LUT_3D_SIZE 2\n"+"1 0 0\n"*8,encoding="utf-8")
        spec = self._write_spec({
            "schemaVersion":"1.0", "meta":dict(title="Native", designCanvas=size,renderCanvas=size,fps=10,duration=.4),
            "assets":{"clip":dict(type="video",src="assets/clip.mp4")},
            "compositions":{"main":dict(**size,duration=.4,layers=[
                dict(shot,id="a",mediaStart=.1,out=.2,playbackRate=.5,grade=dict(inputLut=lut,contrast=30)),
                dict(shot,id="b",mediaStart=.2,out=.4,grade=dict(inputLut=lut,enabled=False),**{"in":.2})])}})
        project = load_project(spec)
        target = self.root/"edit.xml"
        export_xml(spec, project, target, lambda:None,lambda:None)
        tree = ET.parse(target)
        self.assertEqual(len(tree.findall(".//pathurl")),1)
        self.assertEqual(tree.findtext(".//effect[effectid='timeremap']/parameter[parameterid='speed']/value"),"50.0")
        if not importlib.util.find_spec("pyJianYingDraft"):
            self.skipTest("optional Jianying dependency")
        from motionforge.export.jianying import create_draft
        result = create_draft(spec,delivery=self.root/"out")
        folder = Path(result["folder"])
        data = json.loads((folder/"draft_content.json").read_text(encoding="utf-8"))
        a,b = data["tracks"][0]["segments"]
        self.assertEqual(a["material_id"],b["material_id"])
        self.assertEqual(a["source_timerange"],dict(start=100000,duration=100000))
        self.assertEqual(a["target_timerange"]["duration"],200000)
        self.assertEqual(a["speed"],.5)
        self.assertTrue(a["enable_adjust"] and a["enable_lut"])
        self.assertFalse(b["enable_adjust"] or b["enable_lut"])
        effects = {e["type"]:e for e in data["materials"]["effects"] if e["id"] in a["extra_material_refs"]}
        self.assertEqual(effects["contrast"]["value"],.3)
        self.assertIn("color.cube",effects["lut"]["path"])
        meta = json.loads((folder/"draft_meta_info.json").read_text(encoding="utf-8"))
        self.assertEqual(len(meta["draft_materials"][0]["value"]),1)

    def test_portable_draft_uses_snapshot_and_relative_media(self):
        import importlib.util
        import zipfile
        if not importlib.util.find_spec("pyJianYingDraft"):
            self.skipTest("optional Jianying dependency")
        size = dict(width=160, height=90)
        spec = self._write_spec({
            "schemaVersion": "1.0",
            "meta": dict(title="Delivery", designCanvas=size, renderCanvas=size, fps=10, duration=.4),
            "assets": {"clip": dict(type="video", src="assets/clip.mp4")},
            "adjustments": [dict(id="ai", kind="neural", start=0, end=.4, settings={})],
            "compositions": {"main": dict(**size, duration=.4, layers=[
                dict(id="shot", type="video", assetId="clip", fit="cover", **size, out=.4)])},
        })
        app = create_app(spec, tasks=self.root)
        api = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
        from fastapi import HTTPException
        for kind in ("jianying", "premiere"):
            with self.assertRaises(HTTPException) as error:
                api["/api/export"](Export(format=kind, neural=False))
            self.assertEqual(error.exception.status_code, 422)
            before = spec.read_bytes()
            with self.assertRaises(HTTPException) as stale:
                api["/api/export"](Export(format=kind, originalsOnly=True, fingerprint="stale"))
            self.assertEqual(stale.exception.status_code, 409)
            job = api["/api/export"](Export(format=kind, originalsOnly=True, outputName="未增强交接"))
            for _ in range(300):
                state = api["/api/export/{job_id}"](job["jobId"])
                if state["status"] in ("done", "failed"):
                    break
                time.sleep(.02)
            self.assertEqual(state["status"], "done", state)
            self.assertEqual(spec.read_bytes(), before)
            self.assertEqual(api["/api/project"]()["revision"], 0)
            result = state["render"]
            notes = result["neuralSettings"]
            if kind == "jianying":
                with zipfile.ZipFile(result["output"]) as archive:
                    settings = json.loads(archive.read(notes))
            else:
                settings = json.loads((Path(result["resources"]) / notes).read_text(encoding="utf-8"))
            self.assertTrue(settings["adjustments"][0]["enabled"])
            self.assertEqual(settings["adjustments"][0]["id"], "ai")
        with self.assertRaises(HTTPException):
            api["/api/export"](Export(format="premiere", originalsOnly=True, includeMedia=False))
        job = api["/api/export"](Export(format="jianying", originalsOnly=True, includeMedia=False,
                                        outputName="轻量交接"))
        for _ in range(300):
            state = api["/api/export/{job_id}"](job["jobId"])
            if state["status"] in ("done", "failed"):
                break
            time.sleep(.02)
        self.assertEqual(state["status"], "done", state)
        self.assertEqual(state["render"]["requiresRelink"], 1)
        with zipfile.ZipFile(state["render"]["output"]) as z:
            self.assertFalse(any(n.endswith(".mp4") for n in z.namelist()))
            self.assertTrue(json.loads(z.read("media-manifest.json"))["neuralSettingsOnly"])
        self.assertEqual(spec.read_bytes(), before)
        api["/api/spec/patch"](Patch(revision=0,operations=[dict(op="add",path="/adjustments/0/enabled",value=False)]))
        job = api["/api/export"](Export(format="jianying", outputName="交接包"))
        for _ in range(300):
            state = api["/api/export/{job_id}"](job["jobId"])
            if state["status"] in ("done", "failed"):
                break
            time.sleep(.05)
        self.assertEqual(state["status"], "done", state)
        self.assertEqual(state["render"]["neuralShots"], 0)
        self.assertEqual(Path(state["render"]["output"]).name, "交接包.zip")
        self.assertFalse(load_project(spec).adjustments[0].enabled)
        self.assertTrue(any(e["format"] == "jianying" for e in api["/api/exports"]()["exports"]))
        with zipfile.ZipFile(state["render"]["output"]) as z:
            name = next(n for n in z.namelist() if n.endswith("/draft_content.json"))
            src = json.loads(z.read(name))["materials"]["videos"][0]["path"]
            self.assertTrue(src.startswith("Resources/"))
            self.assertIn(name.split("/")[0] + "/" + src, z.namelist())

    def test_studio_reuses_only_intact_verified_exports(self):
        spec = self._fixture()
        app = create_app(spec, tasks=self.root)
        endpoints = {route.path: route.endpoint for route in app.routes if hasattr(route, "endpoint")}

        def export(rate=25, fps=None):
            job = endpoints["/api/export"](Export(format="mp4", bitrateMbps=rate, fps=fps))
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                state = endpoints["/api/export/{job_id}"](job["jobId"])
                if state["status"] in {"done", "failed"}:
                    self.assertEqual(state["status"], "done", state)
                    return state["render"]
                time.sleep(.01)
            self.fail("Studio export timed out")

        result = export()
        self.assertFalse(result.get("reused"))
        self.assertTrue(export()["reused"])
        changed = export(fps=25)
        self.assertFalse(changed.get("reused"))
        self.assertEqual(changed["frames"], 50)
        with av.open(changed["output"]) as video:
            self.assertEqual(video.streams.video[0].average_rate, 25)
        self.assertEqual(load_project(spec).meta.fps, 30)
        self.assertTrue(export(fps=25)["reused"])
        self.assertFalse(export().get("reused"))
        self.assertFalse(export(30).get("reused"))
        _write_png(self.assets / "card.png", 170, 90)
        latest = export(30)
        self.assertFalse(latest.get("reused"))
        Path(latest["output"]).write_bytes(b"replaced")
        latest = export(30)
        self.assertFalse(latest.get("reused"))
        Path(latest["output"]).with_suffix(".verify.json").unlink()
        self.assertFalse(export(30).get("reused"))

    def test_export_sampling_and_software_bitrate(self):
        source = load_project(self._fixture())
        for fps, numerator in ((23.976, 24000), (29.97, 30000), (59.94, 60000)):
            resized = export_canvas(source, "720", fps)
            self.assertEqual(resized.meta.fps, numerator / 1001)
            self.assertEqual(resized.meta.renderCanvas.height, 720)
            self.assertEqual(resized.meta.duration, source.meta.duration)
        self.assertEqual(source.meta.fps, 30)
        self.assertEqual(source.meta.renderCanvas.height, 160)
        project = export_canvas(source, "native", 29.97)
        for rate in (4, 12):
            output = self.root / f"test-{rate}.mp4"
            render_project(project, self.root, output, bitrate_mbps=rate, use_nvenc=False)
            with av.open(str(output)) as video:
                stream = video.streams.video[0]
                self.assertEqual(stream.average_rate, Fraction(30000, 1001))
                self.assertAlmostEqual(stream.bit_rate / 1e6, rate, delta=rate * .15)
            self.assertTrue(verify(output, project)["pass"])

    def test_batch_queues_one_per_input_and_keeps_prior_deliveries(self):
        from motionforge.export.batch_runner import batch

        doc = json.loads(self._fixture().read_text(encoding="utf-8"))
        first = self.root / "spec.json"
        second = self._write_spec(doc, "spec.v-two.json")
        target = self.root / "batch"
        one = batch([first], target)
        self.assertTrue(one["pass"], one)
        old = Path(one["jobs"][0]["render"]["output"])
        saved = old.read_bytes()
        two = batch([first, second, first], target, workers=2)
        self.assertTrue(two["pass"], two)
        self.assertEqual(two["clips"], 2)
        self.assertEqual(old.read_bytes(), saved)
        self.assertEqual(len(list(target.glob("*.mp4"))), 3)
        for item in two["jobs"]:
            path = Path(item["render"]["output"])
            self.assertNotEqual(old, path)
            self.assertEqual(item["verification"]["path"], str(path))
            self.assertTrue(path.with_suffix(".verify.json").is_file())
        with patch("motionforge.export.batch_runner.verify", return_value={
                "pass": False, "playable": False, "issues": ["音轨损坏"]}):
            bad = batch([first], target)
            self.assertFalse(bad["pass"])
            self.assertIn("音轨损坏", bad["jobs"][0]["error"])
        self.assertEqual(len(list(target.glob("*.mp4"))), 3)
        self.assertFalse(list(target.glob(".batch-*")))

    def test_audio_sample_clock_handles_non_packet_boundary_and_opus_padding(self):
        from motionforge.export.verify import probe

        doc = json.loads(self._fixture().read_text(encoding="utf-8"))
        doc["assets"]["sound"] = dict(type="audio", src="assets/tone.wav")
        doc["audio"] = dict(tracks=[dict(id="sfx", assetId="sound", group="SFX", dur=1.5, start=.23)])
        doc["meta"]["fps"] = 120
        doc["meta"]["duration"] = doc["compositions"]["main"]["duration"] = .991
        doc["compositions"]["main"]["layers"].pop()
        project = load_project(self._write_spec(doc))
        for ext in (".mp4", ".webm", ".mov"):
            path = self.root / ("sound" + ext)
            render_project(project, self.root, path)
            with patch("motionforge.export.verify.probe", side_effect=AssertionError("duplicate probe")):
                report = verify(path, project)
            self.assertTrue(report["playable"], report)
            self.assertLess(report["audio"]["durationDelta"], .002)
            metadata = probe(path)["streams"]
            video = next(s for s in metadata if s["codec_type"] == "video")
            sound = next(s for s in metadata if s["codec_type"] == "audio")
            self.assertEqual(report["audio"]["codec"], sound["codec_name"])
            for field, key in [("codec", "codec_name"), ("width", "width"), ("height", "height"),
                               ("pixelFormat", "pix_fmt"), ("colorSpace", "color_space"),
                               ("colorPrimaries", "color_primaries"), ("colorTransfer", "color_transfer"),
                               ("sampleAspectRatio", "sample_aspect_ratio"), ("colorRange", "color_range")]:
                self.assertEqual(report["video"][field], video.get(key), (ext, field))
            self.assertAlmostEqual(report["video"]["bitrateMbps"], int(video.get("bit_rate", 0)) / 1e6)

    def test_webm_alpha_round_trip_frames_and_opus_duration(self):
        from motionforge.core.media_video import VideoClip, generate_alpha_web_proxy, needs_web_proxy, video_clock

        doc = json.loads(self._fixture().read_text(encoding="utf-8"))
        doc["assets"]["sound"] = dict(type="audio", src="assets/tone.wav")
        doc["audio"] = dict(tracks=[dict(id="sfx", assetId="sound", group="SFX", dur=1.5, start=.23)])
        for layer in doc["compositions"]["main"]["layers"][:2]:
            layer["excludeFromAlpha"] = True
        project = load_project(self._write_spec(doc))
        path = self.root / "test.webm"
        render_project(project, self.root, path)
        result = verify(path, project)
        self.assertTrue(result["pass"], result)
        self.assertEqual(result["video"]["maxKeyframeGapFrames"], 15)
        self.assertEqual(result["alpha"]["framesWithTransparency"], 60)
        self.assertEqual(result["audio"]["codec"], "opus")
        self.assertEqual(video_clock(path)[1], 2)
        self.assertFalse(needs_web_proxy(path))
        self.assertEqual(generate_alpha_web_proxy(path, self.root / "proxies"), path)
        video = VideoClip(path)
        try:
            with Renderer(alpha_snapshot(project), self.root) as renderer:
                for i in (39, 19, 20, 21, 25, 31, 38, 16, 35):
                    expected = np.frombuffer(renderer.rgba(i / 30, alpha=True), np.uint8).reshape(160, 256, 4)
                    actual = video.at(i / 30).toarray()
                    diff = np.abs(expected[:, :, 3].astype(int) - actual[:, :, 3])
                    self.assertLessEqual(int(diff.max()), 2, (i, diff.mean()))
        finally:
            video.close()

    def test_auto_encoder_recovers_after_successful_probe_without_masking_other_failures(self):
        project = load_project(self._fixture())
        output = self.root / "resilient.mp4"
        start = subprocess.Popen
        attempts, progress = [], []

        def unavailable(cmd, *args, **kwargs):
            if "-c:v" in cmd:
                codec = cmd[cmd.index("-c:v") + 1]
                attempts.append(codec)
                if codec == "h264_nvenc":
                    cmd = [x if x != codec else codec + "_unavailable" for x in cmd]
            return start(cmd, *args, **kwargs)

        with patch("motionforge.export.ffmpeg_pipe._nvenc_available", return_value=True), \
                patch("subprocess.Popen", side_effect=unavailable):
            result = render_project(project, self.root, output, progress=lambda i, n: progress.append(i))
            self.assertEqual(attempts, ["h264_nvenc", "libx264"])
            self.assertTrue(result["encoderFallback"])
            self.assertEqual(result["encoder"], "libx264")
            self.assertEqual(progress, sorted(set(progress)))
            self.assertEqual(progress[-1], 60)
            delivered = output.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "h264_nvenc_unavailable"):
                render_project(project, self.root, output, use_nvenc=True)
            self.assertEqual(attempts[-1], "h264_nvenc")
            self.assertEqual(delivered, output.read_bytes())
        self.assertTrue(verify(output, project)["pass"])
        with patch("motionforge.export.ffmpeg_pipe._nvenc_available", return_value=True), \
                patch("motionforge.export.ffmpeg_pipe._encode", return_value="h264_nvenc: No space left") as attempt:
            with self.assertRaisesRegex(RuntimeError, "No space left"):
                render_project(project, self.root, output)
            self.assertEqual(attempt.call_count, 1)
        self.assertFalse(list(self.root.glob(".*.tmp.mp4")))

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
        for report in (report_auto, report_x264):
            video = report["video"]
            self.assertEqual(video["sampleAspectRatio"], "1:1")
            self.assertEqual(video["colorRange"], "tv")
            for key in ("colorSpace", "colorTransfer", "colorPrimaries"):
                self.assertEqual(video[key], "bt709", key)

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
        self.assertEqual(anim_entry["t"], "video")
        self.assertTrue(anim_entry["premulAlpha"])
        self.assertTrue(anim_entry["src"].endswith(".mov"))
        self.assertEqual(anim_entry["inF"], 30)
        self.assertEqual(anim_entry["outF"], 60)
        self.assertAlmostEqual(anim_entry["sourceDuration"], 1.0, places=5)
        self.assertTrue((out_dir / anim_entry["src"]).is_file())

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
        result = export_direct(project, self.root, progress=lambda *_: None, editable=False)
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
        result = export_direct(project, self.root, progress=lambda *_: None, editable=False)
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
        result = export_direct(project, self.root, progress=lambda *_: None, editable=False)
        self.assertEqual(result["bakedLayers"], [])
        parsed = parse(Path(result["aep"])).project
        main_comp = next(c for c in parsed.compositions if c.name == "主画面")
        vid = next(layer for layer in main_comp.layers if layer.name == "retimed-vid")
        self.assertAlmostEqual(vid.stretch, 80.0, places=2)


if __name__ == "__main__":
    unittest.main()
