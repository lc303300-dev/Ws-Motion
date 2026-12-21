"""NR settings, bounded pipeline and reversible, per-layer application."""
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import av
from PIL import Image

from motionforge.export.neural import check_plan, preset, process
from motionforge.schema.project import Layer, NeuralSettings
from motionforge.studio.neural import RequestNR, still_image
from motionforge.studio.state import Conflict, ProjectStore


class NeuralTests(unittest.TestCase):
    def test_live_preview_reuses_input_and_keeps_original_mix_local(self):
        cache = Path(__file__).resolve().parents[1] / "tasks/_cache"
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            root = Path(folder)
            def frame(path, color):
                with av.open(str(path), "w", format="matroska") as output:
                    stream = output.add_stream("ffv1", rate=50)
                    stream.width, stream.height, stream.pix_fmt = 64, 32, "bgr0"
                    for packet in stream.encode(av.VideoFrame.from_image(Image.new("RGB",(64,32),color))):
                        output.mux(packet)
                    for packet in stream.encode():
                        output.mux(packet)
            source = root/"in.mkv"
            frame(source, "red")
            calls = []
            def fake_run(cmd, stop, cwd):
                if cmd[0] == "ffmpeg":
                    calls.append("trim")
                    cmd[-1].write_bytes(source.read_bytes())
                elif cmd[-1] == "--dry-run":
                    return json.dumps(dict(ok=True,items=[dict(width=64,height=32,fps=50,
                                                               stages=["neural_model","export"])]))
                else:
                    calls.append("model")
                    frame(cmd[cmd.index("-o")+1], "blue")
                    return json.dumps(dict(ok=True,completed=1))

            def preview(**settings):
                req = RequestNR(mode="live",layer="v",time=0,revision=0,settings=settings)
                layer = Layer(type="video",id="v",assetId="original")
                return process(root,"original",SimpleNamespace(src=source.name),layer,req,Event(),lambda _: None)

            with patch("motionforge.export.neural.executable",return_value=source), \
                    patch("motionforge.export.neural.run",side_effect=fake_run), \
                    patch("motionforge.export.neural._live_input",None), \
                    patch("motionforge.export.neural._live_info",None):
                data, pair = preview(original=.8)
                self.assertFalse(data["cached"])
                with Image.open(pair) as image:
                    self.assertEqual(image.size,(128,32))
                    self.assertEqual(image.getpixel((8,8)),(255,0,0))
                    self.assertEqual(image.getpixel((72,8)),(0,0,255))
                self.assertTrue(preview(original=0)[0]["cached"])
                self.assertFalse(preview(strength=1.2)[0]["cached"])
                self.assertEqual(calls,["trim","model","model"])
                self.assertFalse((root/"assets").exists())

    def test_preview_png_and_trimmed_source(self):
        cache = Path(__file__).resolve().parents[1] / "tasks/_cache"
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            path = Path(folder) / "preview.mkv"
            with av.open(str(path), "w") as output:
                stream = output.add_stream("ffv1", rate=50)
                stream.width, stream.height, stream.pix_fmt = 64, 32, "bgr0"
                for color in ("red", "blue"):
                    picture = Image.new("RGB", (64, 32), color)
                    for packet in stream.encode(av.VideoFrame.from_image(picture)):
                        output.mux(packet)
                for packet in stream.encode():
                    output.mux(packet)
            compare = still_image(path)
            self.assertEqual(compare.media_type, "image/png")
            self.assertEqual(Image.open(BytesIO(compare.body)).convert("RGB").getpixel((8,8)), (255,0,0))
            layer = Layer(type="video", id="v", assetId="original", start=3, mediaStart=.02)
            source = still_image(path, layer, 3)
            self.assertEqual(Image.open(BytesIO(source.body)).convert("RGB").getpixel((8,8)), (0,0,255))

    def test_no_extra_effects(self):
        cfg = preset(NeuralSettings(passes=1, tone=0., structure=1., original=0.))
        self.assertEqual(cfg["settings"]["video_enabled_stages"], ["neural_model"])
        self.assertEqual(cfg["settings"]["nr_passes"], 1)
        self.assertEqual(cfg["settings"]["local_tone_strength"], 0)
        self.assertEqual(cfg["settings"]["local_structure_strength"], 1)
        item = dict(width=1920,height=1080,fps=60,stages=["neural_model","export"])
        check_plan(dict(ok=True,items=[item]),1920,1080,60)
        for bad in [dict(width=3840), dict(fps=120), dict(stages=["export"]),
                    dict(stages=["neural_model","upscale","export"])]:
            with self.assertRaises(ValueError):
                check_plan(dict(ok=True,items=[item | bad]),1920,1080,60)

    def test_limits(self):
        for bad in [dict(passes=0),dict(passes=5),dict(strength=2.1),dict(tone=1.1),
                    dict(structure=-.2),dict(original=1.),dict(style=5),dict(command="not allowed")]:
            with self.assertRaises(ValueError):
                NeuralSettings(**bad)

    def test_receipt_restore_and_conflict(self):
        cache = Path(__file__).resolve().parents[1]/"tasks/_cache"
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            path = Path(folder)/"spec.json"
            canvas = dict(width=1920, height=1080)
            spec = dict(schemaVersion="1.0",meta=dict(duration=1,designCanvas=canvas,renderCanvas=canvas),
                        assets=dict(src=dict(type="video",src="assets/in.mp4")),
                        compositions=dict(main=dict(**canvas,duration=1,layers=[
                            dict(id=key,type="video",assetId="src") for key in ("first","second")])))
            path.write_text(json.dumps(spec),encoding="utf-8")
            store = ProjectStore(path)
            result = dict(type="video",src="assets/out.mp4",
                          neural=dict(sourceId="src",settings=NeuralSettings().model_dump()))
            field = "/compositions/main/layers/0/assetId"
            ops = [dict(op="test",path=field,value="src"),dict(op="add",path="/assets/nr",value=result),
                   dict(op="replace",path=field,value="nr")]
            store.edit(ops, 0)
            self.assertEqual([l.assetId for l in store.project.compositions["main"].layers], ["nr","src"])
            with self.assertRaises(Conflict):
                store.edit(ops, 0)
            with self.assertRaises(ValueError):
                store.edit([dict(op="remove",path="/assets/src")],1)
            store.edit([dict(op="replace",path=field,value="src")],1)
            self.assertEqual(store.project.compositions["main"].layers[0].assetId,"src")
            store.restore(backwards=True,revision=2)
            self.assertEqual(store.project.compositions["main"].layers[0].assetId,"nr")
            store.restore(backwards=True,revision=3)
            self.assertEqual(store.document,spec)
