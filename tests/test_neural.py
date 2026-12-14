"""NR settings, bounded pipeline and reversible, per-layer application."""
import json
import tempfile
import unittest
from pathlib import Path

from motionforge.export.neural import check_plan, preset
from motionforge.schema.project import NeuralSettings
from motionforge.studio.state import Conflict, ProjectStore


class NeuralTests(unittest.TestCase):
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
