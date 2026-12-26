"""Regression coverage for timeline edits, render caches and AE sequence isolation."""
import json
import tempfile
import unittest
from pathlib import Path

import av
import skia
from PIL import Image
from pydantic import ValidationError

from motionforge.ae.precomp import _key_times, _shift_layer
from motionforge.ae.spec2ae import Compiler
from motionforge.core.animation import needs_sampling, source_time
from motionforge.core.easing import value_at
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import Composition, Layer, Project
from motionforge.studio.state import apply_patch

ROOT = Path(__file__).resolve().parents[1]
SIZE = dict(width=64, height=64)


def project(*layers, children=None, **extra):
    return Project(schemaVersion="1.0", meta=dict(designCanvas=SIZE, renderCanvas=SIZE, fps=4, duration=2),
                   compositions=dict(main=dict(**SIZE, duration=2, layers=layers), **(children or {})), **extra)


def curve(a, b, start=0):
    return dict(k=[dict(t=start, v=a), dict(t=start + 1, v=b)])


def solid(**attrs):
    return Layer(id="s", type="solid", **attrs)


class AnimationTests(unittest.TestCase):
    def setUp(self):
        cache = ROOT / "tasks/_cache"
        cache.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_motion_recipe_and_retimed_render_match_readback(self):
        from motionforge.studio.cut_edits import compile_edits
        doc = project(solid(width=8)).model_dump(mode="json", by_alias=True, exclude_none=True)
        edit = dict(op="animate", target="layer:s", path="transform.x",
                    expression="distance*smooth(u)", params={"distance":32}, end=1)
        doc = compile_edits(doc, [edit])[0]
        doc = compile_edits(doc, [dict(op="animate", target="layer:s", path="transform.x", end=2)])[0]
        p = Project.model_validate_json(json.dumps(doc))
        with Renderer(p, self.root) as renderer:
            for t, x in ((0,0), (.5,5), (1,16), (1.5,27)):
                rgba = renderer.rgba(t, alpha=True)
                self.assertEqual(Image.frombytes("RGBA", (64,64), bytes(rgba)).getbbox(), (x,0,x+8,64))

    def test_windows_are_checks_only(self):
        p = project(solid(fill="#000000", effects=[dict(type="tint", color="#FFFFFF", opacity=curve(0, 1, .5))]))
        p.meta.stillWindows = [(1, 2)]
        with Renderer(p, self.root) as r, Renderer(p, self.root, preview=True) as preview:
            for t, expected in ((1, 128), (1.25, 191), (1.5, 255), (1, 128)):
                self.assertEqual(r.rgba(t)[0], expected)
                self.assertEqual(r.rgba(t), preview.rgba(t))

    def test_subframe_in(self):
        for start in (.10, .25, .2501):
            p = project(solid(start=start, aeFallback="bake_png"))
            c = Compiler(p, self.root, self.root)
            comp = c.project.compositions["main"]
            record = c.layer(comp.layers[0], comp, "main", [])
            self.assertEqual(record["inF"], 1 if start <= .25 else 2)
            with Image.open(self.root / record["dir"] / "f_00000.png") as im:
                self.assertEqual(im.convert("RGBA").getpixel((0, 0)), (255, 255, 255, 255))

    def test_sibling_comp_bakes_are_disjoint(self):
        def child(x):
            return Composition(**SIZE, duration=2, layers=[
                Layer(id="parent", type="null", transform=dict(x=x)),
                solid(width=10, parent="parent", aeFallback="bake_png")])

        p = project(*(Layer(id=i, type="precomp", compId=i) for i in "ab"), children={"a": child(0), "b": child(32)})
        manifest = Compiler(p, self.root, self.root).compile()
        boxes = {}
        for item in manifest["comps"]:
            if item["cid"] in ("a", "b"):
                entry = json.loads((self.root / item["file"]).read_text(encoding="utf-8"))["layers"][-1]
                with Image.open(self.root / entry["dir"] / "f_00000.png") as im:
                    boxes[item["cid"]] = im.getbbox()
        self.assertEqual(boxes, {"a": (0, 0, 10, 64), "b": (32, 0, 42, 64)})

    def test_trim_preserves_source(self):
        for options in (dict(timeRemap=curve(.75, 0)), dict(playbackRate=-1),
                        dict(playbackRate=-2, mediaStart=.5), dict(playbackRate=-1, loop=True)):
            layer = Layer(id="v", type="video", assetId="a", **options)
            p = project(layer, assets={"a": dict(type="video", src="a.mkv")})
            fields = ["in"] if layer.timeRemap else ["in", "reverseTrim"]
            ops = [dict(op="add", path="/compositions/main/layers/0/" + name, value=.25) for name in fields]
            q = Project.model_validate(apply_patch(p.model_dump(mode="json", by_alias=True), ops))
            edited = q.compositions["main"].layers[0]
            for t in (.25, .5, .75, 1):
                self.assertEqual(source_time(layer, t, 1, 4), source_time(edited, t, 1, 4))

    def test_morph_retime_and_bake(self):
        shape = Layer(id="s", type="shape", path=curve("M0 10L40 10", "M0 40L40 40", .25),
                      stroke=dict(color=curve("#FF0000", "#0000FF", .25), width=curve(2, 8, .25),
                                  dash=curve([4, 2], [8, 2], .25), dashOffset=curve(0, 3, .25)),
                      masks=[dict(path=curve("M0 0H32V64H0Z", "M0 0H60V64H0Z", .25))],
                      transform=dict(anchor=curve([0, 0], [-10, 0], .25)))
        self.assertTrue(needs_sampling(shape))
        self.assertEqual(len(_key_times(shape)), 14)
        shifted = _shift_layer(shape, .25, 2, 1.75, ())
        self.assertEqual(set(_key_times(shifted)), {0, 1})
        p = project(shifted)
        c = Compiler(p, self.root, self.root)
        comp = c.project.compositions["main"]
        rec = c.layer(comp.layers[0], comp, "main", [])
        self.assertTrue(rec["premulAlpha"])
        self.assertEqual(rec["vdur"], 2)
        self.assertEqual(rec["timeRemap"]["k"], [[0, [0]], [4, [1]]])
        with av.open(str(self.root / rec["src"])) as video:
            baked = [f.to_ndarray(format="rgba").tobytes() for f in video.decode(video=0)]
        self.assertEqual(len(baked), 5)
        info = skia.ImageInfo.Make(64, 64, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType)
        with Renderer(p, self.root) as r:
            frames = []
            for n in range(8):
                surface, _ = r.render(n / 4, alpha=True)
                data = bytearray(64*64*4)
                self.assertTrue(surface.readPixels(info, data, 64*4))
                self.assertEqual(baked[min(n, 4)], bytes(data))
                frames.append(bytes(data))
            self.assertEqual(len(set(frames)), 5)
            self.assertEqual(frames[-1], frames[4])

    def test_color_gradient_and_cache(self):
        layer = solid(fill=curve("#000000", "#FFFFFF80"))
        self.assertEqual(value_at(layer.fill, .5), "#808080c0")
        p = project(layer)
        with Renderer(p, self.root) as r:
            self.assertEqual(r.rgba(.5, alpha=True)[3], 192)
            r.replace_project(project(solid(effects=[dict(type="ramp", start=curve([0, 0], [0, 25]),
                end=curve([64, 0], [0, 64]), color=curve("#FF0000", "#0000FF"),
                color2=curve("#FFFFFF", "#00FF00"))])))
            self.assertEqual(len({bytes(r.rgba(t)) for t in (0, .5, 1)}), 3)

    def test_text_layout_and_shimmer(self):
        text = Layer(id="t", type="text", fontId="a", text="AB\nCD", transform=dict(y=20),
                     fontSize=curve(10, 19), letterSpacing=curve(0, 4), lineHeight=curve(1, 1.6),
                     shimmer=dict(angle=curve(0, 60), width=curve(5, 20), color=curve("#FFFFFF", "#FF0000"),
                                  opacity=curve(0, 1), progress=.5))
        with Renderer(project(text, fonts={"a": dict(family="Arial")}), self.root) as r:
            images = [bytes(r.rgba(t)) for t in (0, .5, 1, 0)]
            self.assertEqual(len(set(images)), 3)
            self.assertEqual(images[0], images[-1])

    def test_bad_topology_and_hold(self):
        path = curve("M0 0L20 10", "M0 0L5 5L20 10")
        with self.assertRaises(ValidationError):
            Layer(id="s", type="shape", path=path)
        path["k"][0]["ease"] = "hold"
        shape = Layer(id="s", type="shape", path=path)
        self.assertEqual(value_at(shape.path, .75), "M0 0L20 10")
        with self.assertRaises(ValidationError):
            solid(stroke=dict(color="#000000", dash=curve([1, 2], [3])))

    def test_animated_null_parent_moves_child_only_once(self):
        parent = Layer(id="p", type="null", transform=dict(anchor=curve([0, 0], [-20, 0])))
        p = project(parent, solid(width=10, parent="p"))
        compiler = Compiler(p, self.root, self.root)
        comp = compiler.project.compositions["main"]
        nodes = []
        self.assertIsNone(compiler.layer(comp.layers[0], comp, "main", nodes))
        rec = compiler.layer(comp.layers[1], comp, "main", nodes)
        self.assertFalse(rec.get("parent"))
        with av.open(str(self.root / rec["src"])) as video:
            frames = [f.to_ndarray(format="rgba") for f in video.decode(video=0)]
        self.assertEqual(Image.fromarray(frames[2]).getbbox(), (10, 0, 20, 64))

    def test_loop_never_uses_static_tail(self):
        fill = dict(**curve("#000000", "#FFFFFF"), loop="pingpong")
        p = project(solid(fill=fill))
        p.meta.stillWindows = [(1, 2)]
        with Renderer(p, self.root) as renderer:
            self.assertIsNone(renderer.tail_start)
            self.assertEqual([renderer.rgba(t)[0] for t in (0, .5, 1, 1.5)], [0, 128, 255, 128])
