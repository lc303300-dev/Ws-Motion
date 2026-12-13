"""Run with python -m unittest scripts.test_ae_interop, without a live AE process."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import get_args

import av
from pydantic import ValidationError
import numpy as np

from motionforge.ae.spec2ae import Compiler, native_masks
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import Blend, Composition, Effect, Layer, Mask, Project

ROOT = Path(__file__).resolve().parents[1]
SIZE = dict(width=64, height=64)
JSX = (ROOT / "motionforge/ae/jsx/build.jsx").read_text(encoding="utf-8")


def project(*layers, children=None, **extra):
    return Project(schemaVersion="1.0", meta=dict(designCanvas=SIZE, renderCanvas=SIZE, fps=4, duration=2),
                   compositions=dict(main=dict(**SIZE, duration=2, layers=layers), **(children or {})), **extra)


def solid(**kwargs):
    return Layer(id="s", type="solid", **kwargs)


class Interop(unittest.TestCase):
    def setUp(self):
        cache = ROOT / "tasks/_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def compile_layer(self, p):
        c = Compiler(p, self.root, self.root)
        comp = c.project.compositions["main"]
        return c.layer(comp.layers[-1], comp, "main", [])

    def video(self, **options):
        with av.open(str(self.root / "four.mkv"), "w") as container:
            stream = container.add_stream("ffv1", rate=4)
            stream.width = stream.height = 64
            stream.pix_fmt = "gray"
            for i in (40, 90, 140, 190):
                for packet in stream.encode(av.VideoFrame.from_ndarray(np.full((64, 64), i, np.uint8), format="gray")):
                    container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)
        return project(Layer(type="video", id="v", assetId="clip", **options),
                       assets={"clip": dict(type="video", src="four.mkv")})

    def frames(self, p):
        with Renderer(p, self.root) as r:
            return [r.rgba(i / 4)[0] for i in range(8)]

    def test_reverse_loop(self):
        p = self.video(playbackRate=-1, loop=True)
        self.assertEqual(self.frames(p), [190, 140, 90, 40] * 2)
        p.compositions["main"].layers[0].loop = False
        self.assertEqual(self.frames(p), [190, 140, 90, 40] + [40]*4)
        p.compositions["main"].layers[0].mediaStart = .5
        self.assertEqual(self.frames(p), [140, 90, 40] + [40]*5)

    def test_time_remap(self):
        remap = dict(k=[dict(t=0, v=.75, ease="hold"), dict(t=.5, v=0), dict(t=1.25, v=.75)])
        p = self.video(timeRemap=remap)
        self.assertEqual(self.frames(p), [190, 190, 40, 90, 140, 190, 190, 190])
        c = Compiler(p, self.root, self.root)
        manifest = c.compile()
        main = next(comp for comp in manifest["comps"] if comp["cid"] == "main")
        rec = json.loads((self.root / main["file"]).read_text(encoding="utf-8"))["layers"][0]
        self.assertEqual(rec["timeRemap"]["k"][0], [0, [.75], {"hold": True}])
        with self.assertRaises(ValidationError):
            Layer(type="video", id="v", assetId="x", timeRemap=remap, playbackRate=2)

    def test_blends(self):
        bg = Layer(id="bg", type="solid", fill="#808080")
        for mode in get_args(Blend):
            with self.subTest(mode=mode):
                p = project(bg, solid(blend=mode, fill="#404040", width=32))
                self.assertEqual(self.compile_layer(p)["blend"], mode)
                with Renderer(p, self.root) as r:
                    pixels = r.rgba(0, alpha=True)
                    expected = {"normal": 64, "screen": 160, "multiply": 32, "add": 192,
                                "difference": 64, "subtract": 64, "linear-burn": 0}
                    if mode in expected:
                        self.assertAlmostEqual(pixels[0], expected[mode], delta=1)
                    if mode.startswith(("stencil-", "silhouette-")):
                        self.assertEqual(pixels[4*40+3], 0 if mode.startswith("stencil") else 255)
                        self.assertAlmostEqual(pixels[3], {"stencil-alpha": 255, "stencil-luma": 64,
                                               "silhouette-alpha": 0, "silhouette-luma": 191}[mode], delta=1)

    def test_effect_tracks_and_cache(self):
        keys = dict(k=[dict(t=0, v=0), dict(t=1, v=1)])
        p = project(Layer(type="solid", id="bg"), solid(fill="#000000", effects=[
            dict(type="tint", color="#FFFFFF", opacity=keys)]))
        self.assertEqual(self.frames(p), [0, 64, 128, 191, 255, 255, 255, 255])
        with self.assertRaises(ValidationError):
            Effect(type="blur", radius=dict(k=[dict(t=0, v=-1)]))
        with self.assertRaises(ValidationError):
            Effect(type="tint", opacity=dict(k=[dict(t=0, v=2)]))

    def test_animated_filters(self):
        def curve(end):
            return dict(k=[dict(t=0, v=0, ease="ease-in"), dict(t=1, v=end)])
        p = project(solid(width=24, fill="#FF0000", effects=[
            dict(type="blur", radius=curve(6)),
            dict(type="shadow", distance=curve(12), angle=curve(45), blur=curve(3), opacity=curve(.7)),
            dict(type="hue_saturation", saturation=curve(-.5), hue=curve(100))]))
        with Renderer(p, self.root) as r:
            start, middle, end = (bytes(r.rgba(t)) for t in (0, .5, 1))
            self.assertEqual(len({start, middle, end}), 3)
            self.assertEqual(start, bytes(r.rgba(0)))
        blur, shadow, hue = self.compile_layer(p)["motionEffects"]
        self.assertEqual(blur["radius"]["k"][1][1], [6])
        self.assertEqual(shadow["angle"]["k"][1][1], [135])
        self.assertEqual(hue["saturation"]["k"][1][1], [-50])

    def test_precomp_loop_and_stencil_isolation(self):
        sub = Composition(**SIZE, duration=1, layers=[
            Layer(type="solid", id="bg", fill="#808080"),
            solid(width=20, blend="stencil-alpha", out=.5)])
        p = project(Layer(type="solid", id="red", fill="#FF0000"),
                    Layer(type="precomp", id="clip", compId="child", mediaStart=.75, playbackRate=-1, loop=True),
                    children={"child": sub})
        with Renderer(p, self.root) as r:
            self.assertEqual([r.rgba(t / 4)[4*40] for t in range(8)], [128, 128, 255, 255]*2)

    def test_shifted_precomp(self):
        keys = dict(k=[dict(t=1, v=0), dict(t=1.5, v=.5, ease="bounce")])
        p = project(solid(group="scene", start=1, effects=[dict(type="blur", radius=keys)]),
                    Layer(type="precomp", id="sub", compId="child", group="scene", start=1, timeRemap=keys),
                    children={"child": Composition(**SIZE, duration=2, layers=[solid()])})
        record = Compiler(p, self.root, self.root).project
        child = record.compositions[record.compositions["main"].layers[0].compId]
        self.assertEqual([k.t for k in child.layers[0].effects[0].radius.k], [0, .5])
        self.assertEqual([k.t for k in child.layers[1].timeRemap.k], [0, .5])

    def test_multiple_filters(self):
        effects = [dict(type=kind, radius=i+1) for i, kind in enumerate(["blur", "shadow", "shadow", "blur", "glow"])]
        records = self.compile_layer(project(solid(effects=effects)))["motionEffects"]
        self.assertEqual([e["type"] for e in records], [e["type"] for e in effects])
        self.assertEqual([e["radius"]["v"][0] for e in records], [1, 1, 1.5, 4, 2.5])

    def test_mask_boundaries(self):
        path = "M0 0H10V10H0Z M20 0H30V10H20Z"
        for inverted in (True, False):
            record, = native_masks([Mask(path=path, inverted=inverted)])
            self.assertTrue(record["evenOdd"])
            self.assertEqual(record["inverted"], inverted)
            self.assertEqual(len(record["structure"]), 2)
        empty = native_masks([Mask(path=path), Mask(path="M40 0H60V10H40Z")])
        self.assertEqual(empty, [{"empty": True}])
        union, = native_masks([Mask(path="M0 0H20V20H0Z M5 5H10V10H5Z")])
        self.assertEqual(len(union["structure"]), 1)

    def test_text_ease(self):
        layer = Layer(type="text", id="title", fontId="a", text="AB C",
                      transform=dict(y=45), fontSize=18,
                      textAnimator=dict(by="word", stagger=.25, ease="ease", duration=.5,
                                        initial=dict(scale=(50, 60), rotation=30)))
        p = project(layer, fonts={"a": dict(family="Arial")})
        anim = self.compile_layer(p)["textAnimator"]
        self.assertEqual((anim["scale"], anim["rotation"]), ((50, 60), 30))
        with Renderer(p, self.root) as r:
            self.assertNotEqual(bytes(r.rgba(0)), bytes(r.rgba(1)))
        ranges = anim["ranges"]
        self.assertEqual([(r["first"], r["last"]) for r in ranges], [(0, 2), (2, 3)])
        self.assertEqual(ranges[1]["amount"]["k"][0], [1, [100], [(.25, .1, .25, 1)]])

    @unittest.skipUnless(shutil.which("cscript"), "Windows JScript host")
    def test_jsx(self):
        # Parse the complete builder without invoking the app, execute the timing and mask paths with doubles.
        test = self.root / "builder.js"
        funcs = JSX[JSX.index("    function motionMasks"):JSX.index("    function seqLayer")]
        subs = JSX[JSX.index("    function subsOf"):JSX.index("    function vsvgLayer")]
        data = native_masks([Mask(path="M0 0H10V10H0Z M20 0H30V10H20Z")])
        helpers = JSX[JSX.index("    function apply("):JSX.index("    function transform(")]
        blend = JSX[JSX.index("    function blendMode("):JSX.index("    var BLUR_K")]
        test.write_text("function parseOnly(){\n" + JSX + "\n}\n" + helpers + blend + funcs + subs +
                        "var masks=" + json.dumps(data) + ";\n" + """
        var FPS=4, prop={}, layer={property:function(){return prop;}};
        remapTime(layer,{rate:-1,inF:0,outF:8,loop:true},1,4);
        var time=1;
        if(eval(prop.expression)!==.75) throw Error("reverse modulo");
        function Shape(){}
        var MaskMode={ADD:1,DIFFERENCE:2,INTERSECT:3}, items=[];
        prop.numProperties=0;
        prop.addProperty=function(){var item={property:function(){return {setValue:function(){}};}};
          items.push(item);this.numProperties++;return item;};
        motionMasks(layer,{masks:masks});
        if(items[0].maskMode!==1 || items[1].maskMode!==2) throw Error("mask combination");
        var BlendingMode={SILHOUETE_ALPHA:1, LINEAR_DODGE:2};
        if(blendMode("silhouette-alpha")!==1 || blendMode("linear-dodge")!==2) throw Error("blend enum");
        var times=[0,2], PropertyValueType={OneD:1}, HOLD=3;
        prop={numKeys:2,expression:"",propertyValueType:1,
          setValueAtTime:function(t,v){times.push(t);this.numKeys++;},
          keyTime:function(i){return times[i-1];},
          removeKey:function(i){times.splice(i-1,1);this.numKeys--;},
          keyInInterpolationType:function(){return 1;},
          setInterpolationTypeAtKey:function(i,a,b){this.mode=b;},
          setValuesAtTimes:function(t,v){this.values=v;}};
        remapTime(layer,{inF:0,outF:8,timeRemap:{k:[[1,[.75],{hold:true}],[4,[0]]],e:true}},1,4);
        if(times.join()!=="0.25,1" || prop.mode!==3 || prop.values[0]!==.75) throw Error("time keys");
        var effects=[], group={canAddProperty:function(n){return n!=="ADBE Gaussian Blur 2";},
          addProperty:function(n){effects.push({name:n,property:function(k){
              if(!this[k]) this[k]={setValue:function(v){this.val=v;},setValuesAtTimes:function(t,v){this.val=v;}};
              return this[k];}});
            return {propertyIndex:effects.length};},
          property:function(i){return effects[i-1];}};
        prop=group;
        function log(s){}
        motionEffects(layer,{motionEffects:[{type:"blur",radius:{v:[6]}},{type:"blur",radius:{k:[[0,[2]],[4,[8]]]}}]});
        if(effects.length!==2 || effects[0]["ADBE Gaussian Blur-0001"].val!==6 ||
           effects[1]["ADBE Gaussian Blur-0001"].val.join()!=="2,8") throw Error("filter stack");
        """, encoding="utf-8")
        result = subprocess.run(["cscript", "//Nologo", str(test)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

