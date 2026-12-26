"""Motion authoring through the same commands used by the Agent."""
from copy import deepcopy
import json
import unittest

from motionforge.ae.spec2ae import transform_fields
from motionforge.core.easing import value_at
from motionforge.schema import Project
from motionforge.schema.project import Layer
from motionforge.studio.cut_agent import dry_run_preview, execute
from motionforge.studio.cut_edits import compile_edits, select
from motionforge.studio.motion_edits import report
from motionforge.studio.state import apply_patch
from tests.test_animation import project, solid, curve


class MotionEdits(unittest.TestCase):
    def setUp(self):
        self.doc = project(solid(out=1.5, transform=dict(x=curve(0, 10)), effects=[dict(type="blur")]),
                           Layer(id="b", type="solid")).model_dump(mode="json", by_alias=True, exclude_none=True)
        self.key = dict(op="keyframe", target="layer:s", path="transform.x")
        self.wave = dict(op="animate", target="layer:s", path="transform.y", end=1,
                         expression="base+amp*sin(tau*u)", params={"amp": 10})

    def edit(self, *edits, doc=None):
        original = self.doc if doc is None else doc
        before = deepcopy(original)
        new, patch, changed, _ = compile_edits(original, list(edits))
        self.assertEqual(before, original)
        self.assertEqual(apply_patch(before, patch), new)
        if changed:
            self.assertIn("motion", dry_run_preview(new, list(edits), changed))
        return json.loads(json.dumps(new, allow_nan=False))

    def layer(self, doc):
        return Project.model_validate(doc).compositions["main"].layers[0]

    def test_local_upsert_keeps_other_keys_ease_and_loop(self):
        x = select(self.doc)[0]["item"]["transform"]["x"]
        x["loop"] = "pingpong"
        x["k"][0]["ease"] = "ease-in"
        d = self.edit(dict(self.key, keys=[dict(t=0, v=5), dict(t=.5, v=8)]))
        track = self.layer(d).transform.x
        self.assertEqual(track.loop, "pingpong")
        self.assertEqual(track.k[0].ease, "ease-in")
        self.assertEqual([k.v for k in track.k], [5, 8, 10])
        d = self.edit(dict(self.key, remove=[.5], keys=[dict(t=1, ease="hold")]), doc=d)
        self.assertEqual([k.v for k in self.layer(d).transform.x.k], [5, 10])

    def test_vector_color_and_indexed_effect(self):
        d = self.edit(dict(self.key, path="transform.scale", keys=[dict(t=0,v=[100,100]),dict(t=1,v=[120,80])]),
                      dict(self.key, path="fill", keys=[dict(t=0,v="#000000"),dict(t=1,v="#FFFFFF")]),
                      dict(self.wave, path="effects.0.blur", expression="amp*u"))
        layer = self.layer(d)
        self.assertEqual(value_at(layer.transform.scale, .5), (110,90))
        self.assertEqual(value_at(layer.fill, .5), "#808080ff")
        self.assertEqual(value_at(layer.effects[0].blur, .5), 5)

    def test_formula_roundtrip_retune_and_ae(self):
        d = self.edit(dict(self.wave, path="transform.x", replace=True))
        op = dict(op="animate", target="layer:s", path="transform.x", params={"amp": 20})
        d = self.edit(op, doc=d)
        track = self.layer(d).transform.x
        self.assertEqual(value_at(track, .25), 22.5)
        self.assertEqual(self.layer(self.edit(op, doc=d)).transform.x, track)
        self.assertEqual(transform_fields(self.layer(d).transform, 4)["px"]["k"][1], [1,[22.5]])
        shifted = compile_edits(d, [dict(op="shift", target="layer:s", delta=.5)])[0]
        d = self.edit(dict(op, params={"amp": 12}), doc=shifted)
        self.assertEqual(value_at(self.layer(d).transform.x, .75), 14.5)

    def test_stagger_in_supplied_order(self):
        d = self.edit(dict(self.wave, target=["layer:b","layer:s"], stagger=.25, expression="amp*i+n*u"))
        layers = Project.model_validate(d).compositions["main"].layers
        self.assertEqual([(l.transform.y.k[0].t,l.transform.y.k[0].v) for l in layers], [(.25,10),(0,0)])

    def test_thirty_layers_deterministic_landing(self):
        d = deepcopy(self.doc)
        d["meta"]["fps"] = 25
        d["compositions"]["main"]["layers"] = [
            dict(id=f"card{i}", type="solid", group="cards", transform=dict(y=i)) for i in range(30)]
        edit = dict(self.wave, target={"group":"cards"}, stagger=.02,
                    expression="base+amp*(1-smooth(u))*(noise(t*3+i)+spring(u,6,2))")
        result = self.edit(edit, doc=d)
        self.assertEqual(self.edit(edit, doc=d), result)
        for i, layer in enumerate(Project.model_validate(result).compositions["main"].layers):
            self.assertEqual(layer.transform.y.k[-1].v, i)
            self.assertAlmostEqual(layer.transform.y.k[0].t, i*.02)

    def test_reference_is_snapshot_until_refreshed(self):
        ref = dict(target="layer:s", path="transform.x")
        op = dict(self.wave, reference=ref, target="layer:b",
                  expression="base+ref(time-lag)", params={"lag": .25})
        doc = self.edit(op, dict(self.key, keys=[dict(t=1,v=20)]))
        tune = dict(op="animate", target="layer:b", path="transform.y", params={"lag":.5})
        def read(d):
            return report(select(d, "layer:b")[0], "transform.y", 4, dict(times=[.5,1]))
        self.assertEqual(read(doc)["values"], [2.5,7.5])
        frozen = self.edit(tune, doc=doc)
        self.assertEqual(read(frozen)["values"], [0,5])
        self.assertEqual(read(frozen)["recipe"]["reference"], ref)
        refreshed = self.edit(dict(tune, reference=ref), doc=frozen)
        self.assertEqual(read(refreshed)["values"], [0,10])
        with self.assertRaises(ValueError):
            compile_edits(doc, [dict(tune, reference=None)])

    def test_retime_range_and_collision(self):
        d = self.edit(dict(self.key, keys=[dict(t=.5, v=3)]))
        op = dict(self.key, op="retimeKeys", start=.5, end=.5, origin=0, factor=.5)
        result = self.edit(op, doc=d)
        self.assertEqual([k.t for k in self.layer(result).transform.x.k], [0,.25,1])
        with self.assertRaises(ValueError):
            compile_edits(d, [dict(op, delta=.75)])

    def test_modified_guard(self):
        d = self.edit(self.wave)
        select(d)[0]["item"]["transform"]["y"]["k"][1]["v"] = 99
        info = report(select(d)[0], "transform.y", 4, {})
        self.assertTrue(info["modified"])
        key = dict(self.key, path="transform.y", keys=[dict(t=0,v=20)])
        for op in (self.wave, key):
            with self.assertRaises(ValueError):
                compile_edits(d, [op])
        edited = self.edit(dict(key, detach=True), doc=d)
        self.assertIsNone(self.layer(edited).transform.y.recipe)
        self.assertEqual(value_at(self.layer(edited).transform.y, .25), 99)

    def test_invalid_edits_atomic(self):
        before = deepcopy(self.doc)
        for op in [dict(self.key, path="id", keys=[dict(t=0,v=1)]),
                   dict(self.key, remove=[0,1]), dict(self.key, remove=[.5]),
                   dict(self.key, keys=[dict(t=.5,v=1),dict(t=.5,v=2)]),
                   dict(self.wave, path="transform.x"), dict(self.wave, path="transform.scale"),
                   dict(self.wave, end=2), dict(self.wave, target="audio:missing"),
                   dict(self.wave, params=dict(amp=1,typo=1)),
                   *[dict(self.wave, expression=e, params={}) for e in
                     ("open('file')","().__class__", "x[0]", "2**32", "1/0","1e999", "sqrt(-1)", "sin()")]]:
            with self.subTest(op=op), self.assertRaises(ValueError):
                compile_edits(self.doc, [dict(self.key, keys=[dict(t=1,v=12)]), op])
            self.assertEqual(before, self.doc)

    def test_analysis(self):
        d = self.edit(self.wave)
        row = select(d)[0]
        info = report(row,"transform.y",4,dict(times=[.25,.75]))
        self.assertEqual(info["values"], [10,-10])
        self.assertFalse(info["modified"])
        m = info["metrics"]
        self.assertEqual(m["reversalTimes"], [.25,.75])
        self.assertAlmostEqual(m["longestHold"], .5)
        self.assertAlmostEqual(m["peakSpeed"], 40)
        self.assertAlmostEqual(m["peakAcceleration"], 320)
        xy = report(row, "transform.position",4,dict(times=[.25]))
        self.assertEqual(xy["values"], [[2.5,10]])
        self.assertAlmostEqual(xy["metrics"]["peakSpeed"], (40**2+10**2)**.5)

    def test_discovery(self):
        for topic in ("animate","motion","keyframe","retimeKeys"):
            self.assertIn("usage", execute("", dict(action="describe",topic=topic)))
