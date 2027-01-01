"""Native edit round-trips. No browser, model, or production project required."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from motionforge.io import atomic_json
from motionforge.schema import read_spec
from motionforge.studio import cut_agent, server
from motionforge.studio.cut_edits import compile_edits, select
from motionforge.studio.cut_retime import PRESETS, mean, read_speed
from motionforge.studio.state import apply_patch


class AgentCut(unittest.TestCase):
    def setUp(self):
        doc = read_spec(server.TASKS / "_template/project/spec.json")
        doc["meta"]["fps"] = 25
        doc["assets"] = dict(a=dict(type="video", src="a.mp4", duration=30),
                             b=dict(type="video", src="b.mp4", duration=10),
                             sound=dict(type="audio", src="music.wav"))
        doc["compositions"]["main"]["layers"] = [
            {"id": "one", "type": "video", "assetId": "a", "out": 2, "mediaStart": 3,
             "grade": {"exposure": .1}, "transform": {"scale": [120, 120]}},
            {"id": "two", "type": "video", "assetId": "a", "in": 2, "out": 6, "mediaStart": 12}]
        doc["audio"] = dict(tracks=[dict(id="bg", assetId="sound", dur=6, group="BGM")])
        self.original = doc

    def edit(self, *operations):
        before = deepcopy(self.original)
        result, patch_ops, _, _ = compile_edits(self.original, list(operations))
        self.assertEqual(self.original, before)
        self.assertEqual(apply_patch(before, patch_ops), result)
        return result

    def test_copy_grade_to_precomp_preserves_nested_layers(self):
        comps = self.original["compositions"]
        comps["shot"] = dict(width=320, height=240, duration=4, layers=[comps["main"]["layers"].pop()])
        comps["main"]["layers"].append({"id":"window", "type":"precomp", "compId":"shot", "in":2})
        doc = self.edit({"op":"copyGrade", "from":"layer:one", "target":"layer:window"})
        self.assertEqual(select(doc, "layer:window")[0]["item"]["grade"], {"exposure": .1})
        self.assertEqual(doc["compositions"]["shot"], comps["shot"])
        with self.assertRaises(ValueError):
            self.edit({"op":"copyGrade", "from":"layer:window", "target":"audio:bg"})

    def test_speed_and_following_gap(self):
        doc = self.edit(dict(op="speed", target="layer:one", rate=2))
        self.assertEqual(select(doc, {"at": 1.5, "track": "video"}), [])
        self.assertEqual(select(doc, "layer:two")[0]["start"], 2)
        self.assertEqual(doc["meta"]["duration"], 6)
        self.assertEqual(doc["audio"], self.original["audio"])
        with self.assertRaises(ValueError):
            self.edit(dict(op="speed", target="layer:one", rate=.5))

    def test_presets_and_inherited_source_range(self):
        for name, points in PRESETS.items():
            with self.subTest(name=name):
                doc = self.edit(dict(op="speed", target="layer:one", preset=name),
                                dict(op="replace", target="layer:one", asset="b", sourceIn=1),
                                dict(op="split", target="layer:one", at=.84, id="part"))
                a, b = [r["item"] for r in select(doc, ["layer:one", "layer:part"])]
                start, p = read_speed(a)
                split, q = read_speed(b)
                self.assertAlmostEqual(start+.84*mean(p), split)
                self.assertAlmostEqual(split+1.16*mean(q), 1+2*mean(points))
                self.assertEqual(b["transform"]["scale"], [120, 120])
                self.assertEqual(b["grade"]["exposure"], .1)

    def test_bounds_and_edit_order(self):
        doc = self.edit(dict(op="roll", target="layer:one", at=2.4),
                        dict(op="reorder", target="layer:two", to="layer:one"),
                        dict(op="trim", target="layer:one", start=4, end=5),
                        dict(op="move", target="layer:one", start=5))
        self.assertAlmostEqual(select(doc, "layer:two")[0]["item"]["mediaStart"], 12.4)
        self.assertEqual(select(doc, "layer:one")[0]["item"]["mediaStart"], 3.4)
        self.assertEqual(select(doc, {"before": 4})[0]["key"], "layer:two")

    def test_copy_grade_then_modify_and_patch(self):
        doc = self.edit({"op": "copyGrade", "from": "layer:one", "target": "layer:two"},
                        dict(op="set", target="layer:two", values={"grade": {"saturation": 12}}),
                        dict(op="patch", operations=[dict(op="add", path="/meta/title", value="试剪")]))
        self.assertEqual(select(doc, "layer:two")[0]["item"]["grade"], {"exposure": .1, "saturation": 12})
        self.assertEqual(select(doc, "layer:one")[0]["item"]["grade"], {"exposure": .1})
        self.assertEqual(doc["meta"]["title"], "试剪")

    def test_audio_fx_and_independent_cuts(self):
        doc = self.edit(dict(op="effect", kind="neural", id="ai", start=0, amount=.6),
                        dict(op="effect", kind="lut", id="look", start=0, lut="a.cube"),
                        dict(op="set", target="fx:ai", values={"settings": {"strength": .7}}),
                        dict(op="set", target={"track": "music"}, values={"gainDb": -4}),
                        dict(op="split", target=["audio:bg", "fx:ai"], at=1.5),
                        dict(op="left", target="layer:one", at=.5),
                        dict(op="right", target="layer:two", at=4))
        # Exactly half way between frames 37 and 38 at 25 fps, like Math.round in Studio.
        self.assertEqual(doc["audio"]["tracks"][1]["mediaStart"], 1.52)
        self.assertEqual(doc["adjustments"][1]["start"], 1.52)
        self.assertEqual(doc["audio"]["tracks"][1]["gainDb"], -4)
        self.assertEqual(doc["adjustments"][1]["settings"]["passes"], 1)
        self.assertEqual(doc["adjustments"][1]["settings"]["strength"], .7)
        self.assertEqual(select(doc, "layer:one")[0]["item"]["mediaStart"], 3.52)
        self.assertEqual(select(doc, "layer:two")[0]["end"], 4)

    def test_placement_and_source_overrun(self):
        with self.assertRaises(ValueError):
            self.edit(dict(op="replace", target="layer:one", asset="b", sourceIn=9))
        doc = self.edit(dict(op="replace", target="layer:one", asset="b", sourceIn=1, inherit=False),
                        dict(op="delete", target="layer:two"),
                        dict(op="insert", start=3, asset="a", sourceIn=1, sourceOut=3, id="extra"),
                        dict(op="pack"), dict(op="append", asset="a", sourceIn=0, sourceOut=2))
        self.assertNotIn("grade", select(doc, "layer:one")[0]["item"])
        self.assertEqual(select(doc, "layer:extra")[0]["start"], 2)
        self.assertEqual(doc["meta"]["duration"], 8)
        self.assertEqual(doc["compositions"]["main"]["duration"], 8)

    def test_native_transaction_conflict_and_undo(self):
        with tempfile.TemporaryDirectory(dir=server.TASKS / "_cache") as tmp:
            spec = Path(tmp) / "project/spec.json"
            atomic_json(spec, self.original)
            routes = {r.path: r.endpoint for r in server.create_app(spec).routes if hasattr(r, "endpoint")}

            def call(client, route, data=None, **query):
                if data is None:
                    return routes["/api/"+route](**query)
                if route == "export":
                    return server.Export(**data).model_dump()
                model = server.Patch if route == "spec/patch" else server.Revision
                return routes["/api/"+route](model(**data))

            with patch.object(cut_agent.Studio, "call", call), patch("motionforge.__main__._port_open", return_value=True):
                def run(action, **params):
                    return cut_agent.execute(str(spec), dict(action=action, **params))
                for options in [dict(format="mov", firstFrame=0, lastFrame=11, mute=True, neural=False,
                                     alphaOverrides={"main": {"one": True}}),
                                dict(format="mp4", hideText=True, hiddenLayers={"main": ["one"]}),
                                dict(format="mp4", bgmVariants=[dict(name="A", tracks=["bg"]),
                                                               dict(name="B", tracks=[])]),
                                dict(format="premiere", originalsOnly=True)]:
                    result = run("export", revision=0, options=options)
                    self.assertEqual(result["fingerprint"], routes["/api/project"]()["fingerprint"])
                    self.assertEqual({k: result[k] for k in options}, options)
                old = cut_agent.Studio(str(spec), 8765, scope="header")
                old.state.pop("movieOptions", None)
                for options in [dict(mute=True), dict(firstFrame=0, lastFrame=1), dict(hideText=True),
                                dict(bgmVariants=[dict(name="A")])]:
                    with self.assertRaisesRegex(ValueError, "新版 Studio"):
                        old.run(dict(action="export", revision=0, options={"format": "mp4", **options}))
                for bad in [[], {}, dict(format="mp4", revision=5), dict(format="mp4", fingerprint="bad")]:
                    with self.assertRaises(ValueError):
                        run("export", revision=0, options=bad)
                edits = [dict(op="speed", target="layer:one", rate=2),
                         dict(op="set", target="audio:bg", values={"enabled": False})]
                self.assertTrue(run("edit", edits=edits, revision=0, dryRun=True)["dryRun"])
                self.assertEqual(read_spec(spec), self.original)
                self.assertEqual(run("edit", edits=edits, revision=0)["revision"], 1)
                modified = read_spec(spec)
                self.assertFalse(modified["audio"]["tracks"][0]["enabled"])
                with self.assertRaises(ValueError):
                    run("edit", revision=0, edits=edits)
                with self.assertRaises(ValueError):
                    run("edit", revision=1, edits=[*edits, {"op": "delete", "target": "layer:missing"}])
                self.assertEqual(read_spec(spec), modified)
                self.assertEqual(run("undo", revision=1)["revision"], 2)
                self.assertEqual(read_spec(spec), self.original)
                run("redo", revision=2)
                self.assertEqual(read_spec(spec), modified)

