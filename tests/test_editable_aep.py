import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from py_aep import FootageItem, parse

from motionforge.ae.direct import export_direct
from motionforge.schema import Project


def keys(a, b, ease="linear"):
    return {"k": [{"t": 0, "v": a, "ease": ease}, {"t": .5, "v": b}]}


def example(layers, nested=False):
    size = dict(width=640, height=360)
    comp = dict(**size, duration=1, layers=layers)
    compositions = {"main": comp}
    if nested:
        compositions = {"scene": comp, "main": dict(**size, duration=1, layers=[
            dict(id="scene", type="precomp", compId="scene", effects=[dict(type="blur", radius=2)],
                 masks=[dict(path="M0 0 H400 V200 H0 Z")], playbackRate=0, mediaStart=.2),
            dict(id="caption", type="text", text="副标题", fontId="ui", fontSize=30),
        ])}
    return Project.model_validate(dict(
        schemaVersion="1.0", meta=dict(title="分层工程", designCanvas=size, renderCanvas=dict(width=1280, height=720),
                                      fps=24, duration=1, transparent=True),
        fonts={"ui": dict(family="Microsoft YaHei", fallbacks=["Arial"])},
        assets={"card": dict(type="image", src="card.png")}, compositions=compositions))


def layers():
    return [
        dict(id="back", type="solid", fill="#121212"),
        dict(id="image", type="image", assetId="card", width=250, height=250, fit="cover",
             masks=[dict(path="M10 20 H240 V200 H10 Z")],
             effects=[dict(type="drop_shadow", blur=6, distance=4), dict(type="blur", radius=keys(0, 5)),
                      dict(type="tint", color="#cc9900", opacity=.3), dict(type="hue_saturation", hue=47)]),
        dict(id="line", type="shape", path="M0 0 C15 10 100 50 120 40 L120 100 Z", fill="#3f99dc80",
             stroke=dict(width=4, color="#ffffff", dash=[10, 20], cap="round"),
             trim=dict(end=keys(0, 100, "ease-in"))),
        dict(id="parent", type="null", transform=dict(x=keys(0, 20, "bounce"), skew=10)),
        dict(id="title", type="text", text="测试", fontId="ui", fontSize=48, group="片头",
             parent="parent", textAnimator={"stagger": .1, "from": dict(x=2, y=6, opacity=0, rotation=3)},
             transform=dict(y=keys(100, 130, "ease-out"), opacity=keys(0, 100))),
        dict(id="other", type="text", text="More", fontId="ui", fontSize=42, group="片头",
             effects=[dict(type="ramp", color="#fffcee", color2="#cafe77")]),
    ]


class EditableAepTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        Image.new("RGB", (120, 80), "blue").save(self.root / "card.png")

    def export(self, project):
        result = export_direct(project, self.root, progress=lambda *_: None)
        self.assertEqual(result["bakedLayers"], [])
        path = Path(result["aep"])
        self.assertFalse(list((path.parent / "assets").glob("baked-*")))
        self.assertTrue((path.parent / "export-report.json").is_file())
        return {comp.name: comp for comp in parse(path).project.compositions}

    def test_color_curves_are_editable_per_layer_and_separate_from_complex_looks(self):
        shot = dict(type="image", assetId="card", name="")
        p = example([
            dict(shot, id="master", grade=dict(curves={"rgb": [[0, 0], [.47, .55], [1, 1]]})),
            dict(shot, id="channels", grade=dict(curves={"r": [[0, 0], [.5, .6], [1, 1]]})),
            dict(shot, id="mix", grade=dict(saturation=-60)),
            dict(shot, id="complex", grade=dict(highlights=-75, shadows=25)),
            dict(shot, id="original"),
        ])
        result = export_direct(p, self.root, progress=lambda *_: None)
        self.assertEqual(result["nativeCurves"], ["master", "channels"])
        self.assertEqual(result["nativeMixers"], ["mix"])
        self.assertEqual(result["bakedLayers"], [])
        aep = Path(result["aep"])
        handoff = json.loads((aep.parent / result["colorSidecar"]).read_text(encoding="utf-8"))
        rows = {e["layer"]: e for e in handoff["layers"]}
        self.assertTrue(rows["master"]["nativeCurves"])
        self.assertLessEqual(rows["channels"]["maxChannelError8bit"], 1.5)
        self.assertNotIn("nativeCurves", rows["complex"])
        self.assertNotIn("nativeMixer", rows["complex"])
        self.assertTrue(rows["mix"]["nativeMixer"])
        self.assertLessEqual(rows["mix"]["maxChannelError8bit"], 1)
        for row in rows.values():
            self.assertTrue((aep.parent / "assets/color" / row["lut"]).is_file())
        comp, = parse(aep).project.compositions
        saved = {layer.name: layer for layer in comp.layers}
        self.assertEqual(saved["original"].effects.num_properties, 0)
        self.assertEqual(saved["complex"].effects.num_properties, 0)
        effect = saved["mix"].effects.property("ADBE CHANNEL MIXER")
        self.assertAlmostEqual(effect.property("ADBE CHANNEL MIXER-0002").value, .7152 * 60, delta=.01)
        for key, changed in (("master", "rgb"), ("channels", "red")):
            effect = saved[key].effects.property("ADBE CurvesCustom")
            value = effect.property("ADBE CurvesCustom-0001").value
            self.assertTrue(value.uses_points)
            self.assertEqual([name for name, ch in value.channels.items() if not ch.is_identity], [changed])
            self.assertGreaterEqual(len(value.channels[changed].points), 3)
            self.assertEqual(len(value.channels[changed].map), 256)

    def test_mixer_applies_only_if_every_visible_interval_is_representable(self):
        def write_cube(name, channel):
            rows = [f"{channel(r, g)} {b} {r}" for b in (0, 1) for g in (0, 1) for r in (0, 1)]
            (self.root / name).write_text("LUT_3D_SIZE 2\n" + "\n".join(rows), encoding="utf-8")

        write_cube("swap.cube", lambda r, g: g)
        write_cube("multiply.cube", lambda r, g: r * g)
        shot = dict(type="image", assetId="card")
        data = example([dict(shot, id="short", out=.5), dict(shot, id="full")]).model_dump()
        data["adjustments"] = [
            dict(id="first", kind="lut", lut="swap.cube", start=2 / 24, end=5.1 / 24),
            dict(id="second", kind="lut", lut="multiply.cube", start=.5, end=.75),
        ]
        result = export_direct(Project.model_validate(data), self.root, progress=lambda *_: None)
        self.assertEqual(result["nativeMixers"], ["short"])
        self.assertEqual(result["bakedLayers"], [])
        aep = Path(result["aep"])
        handoff = json.loads((aep.parent / result["colorSidecar"]).read_text(encoding="utf-8"))
        self.assertEqual([r.get("nativeMixer", False) for r in handoff["layers"] if r["layer"] == "full"],
                         [False, False])
        comp, = parse(aep).project.compositions
        saved = {layer.name: layer for layer in comp.layers}
        self.assertEqual(saved["full"].effects.num_properties, 0)
        effect = saved["short"].effects.property("ADBE CHANNEL MIXER")
        frames = effect.property("ADBE CHANNEL MIXER-0002").keyframes
        self.assertEqual([(round(f.time * 24), round(f.value)) for f in frames], [(0, 0), (2, 100), (6, 0)])

    def test_collected_original_is_private_deduplicated_and_verified_on_reuse(self):
        original = self.root / "card.png"
        p = example([dict(id=name, type="image", assetId="card") for name in ("left", "right")])
        p.assets["alias"] = p.assets["card"].model_copy()
        p.compositions["main"].layers[1].assetId = "alias"

        def write():
            result = export_direct(p, self.root, progress=lambda *_: None)
            self.assertEqual(result["media"], 1)
            saved = parse(Path(result["aep"])).project
            refs = [Path(item.file) for item in saved.items.values() if isinstance(item, FootageItem) and item.file]
            self.assertEqual(len(refs), 1)
            self.assertEqual(refs[0].read_bytes(), original.read_bytes())
            self.assertFalse(refs[0].samefile(original))
            return refs[0]

        first = write()
        self.assertEqual(write(), first)
        corrupt = bytes(first.stat().st_size)
        first.write_bytes(corrupt)
        second = write()
        self.assertNotEqual(second, first)
        self.assertEqual(first.read_bytes(), corrupt)

    def test_failed_aep_commit_rolls_back_new_assets_and_reports(self):
        p = example([dict(id="card", type="image", assetId="card")])
        result = export_direct(p, self.root, progress=lambda *_: None)
        path = Path(result["aep"])
        folder = path.parent

        def files():
            return {f.relative_to(folder): f.read_bytes() for f in folder.rglob("*") if f.is_file()}

        before = files()
        Image.new("RGB", (120, 80), "red").save(self.root / "card.png")
        replace = os.replace

        def locked(src, dest):
            if Path(dest) == path:
                raise PermissionError("locked by viewer")
            return replace(src, dest)

        with patch("motionforge.io.os.replace", side_effect=locked), self.assertRaises(PermissionError):
            export_direct(p, self.root, progress=lambda *_: None)
        self.assertEqual(files(), before)
        with self.assertRaises(FileExistsError):
            export_direct(p, self.root, progress=lambda *_: None, output_dir=folder, exclusive=True)
        self.assertEqual(files(), before)
        self.assertEqual(json.loads((folder / "export-report.json").read_text(encoding="utf-8"))["media"], 1)

    def test_flat_timeline_roundtrips_native_properties(self):
        comps = self.export(example(layers()))
        self.assertEqual(set(comps), {"分层工程", "文字 · other"})
        comp = comps["分层工程"]
        self.assertEqual((comp.width, comp.height), (1280, 720))
        by_name = {layer.name: layer for layer in comp.layers}
        self.assertEqual([layer.name for layer in comp.text_layers], ["title"])
        self.assertEqual(by_name["other"].source.text_layers[0].text.property("ADBE Text Document").value.text, "More")
        self.assertIn("双击编辑文字", by_name["other"].comment)
        title = by_name["title"]
        value = title.text.property("ADBE Text Document").value
        self.assertEqual((value.text, value.font_size), ("测试", 48))
        self.assertEqual(title.text.property("ADBE Text Animators").num_properties, 2)
        self.assertEqual(len(title.transform.opacity.keyframes), 2)
        self.assertEqual(title.parent.name, "parent")
        self.assertEqual(by_name["back"].parent.name, "画布缩放")
        self.assertEqual(by_name["back"].parent.transform.scale.value[:2], [200, 200])
        self.assertEqual(by_name["image"].masks.num_properties, 2)
        effects = by_name["image"].effects
        self.assertEqual(effects.num_properties, 4)
        self.assertEqual(effects.property("ADBE Color Balance (HLS)").property("ADBE Color Balance (HLS)-0001").value, 47)
        blur = effects.property("ADBE Gaussian Blur 2")
        self.assertEqual([k.value for k in blur.property("ADBE Gaussian Blur 2-0001").keyframes], [0, 5])
        group = by_name["line"].property("ADBE Root Vectors Group").property(0).property("ADBE Vectors Group")
        self.assertEqual(group.property("ADBE Vector Graphic - Stroke").property("ADBE Vector Stroke Width").value, 4)
        self.assertEqual(len(group.property("ADBE Vector Filter - Trim").property("ADBE Vector Trim End").keyframes), 2)
        path = group.property("ADBE Vector Shape - Group").property("ADBE Vector Shape").value
        self.assertEqual(len(path.vertices), 3)
        self.assertAlmostEqual(path.out_tangents[0][0], 15, places=3)

    def test_editable_caption_uses_real_shaped_line_breaks_and_recovers_installed_face(self):
        from motionforge.core.font_registry import FontRegistry, font_info
        from motionforge.core.text_shaper import TextShaper

        p = example([dict(id="title", type="text", text="第一行 ABC 第二行", fontId="ui",
                          fontSize=24, maxWidth=80, align="center")])
        p.fonts["ui"].aePostScriptName = "Missing-Postscript-Face-For-Test"
        registry = FontRegistry(p, self.root)
        face = registry.selection("ui", p.compositions["main"].layers[0].text)[0][0]
        expected = TextShaper(registry).layout(p.compositions["main"].layers[0]).lines
        self.assertGreater(len(expected), 1)
        comp = self.export(p)["分层工程"]
        title, = comp.text_layers
        doc = title.text.property("ADBE Text Document").value
        self.assertEqual(doc.text.splitlines(), list(expected))
        self.assertEqual(doc.font, font_info(face)[1])

    def test_system_font_index_lifetime_and_replaced_project_fonts(self):
        from motionforge.ae import native
        from motionforge.core.font_registry import Face, font_bytes
        from py_aep.svg import fonts

        font = self.root / "replace.ttf"
        font.write_bytes(b"before")
        old = Face(font, ae_name="Test", version="v1")
        self.assertEqual(font_bytes(old), b"before")
        font.write_bytes(b"after")
        self.assertEqual(font_bytes(Face(font, ae_name="Test")), b"after")
        with patch.object(fonts, "_ps_index", None):
            with self.assertRaisesRegex(ValueError, "stop"):
                with native.font_index([old]):
                    self.assertEqual(fonts.font_version_string("Test"), "v1")
                    raise ValueError("stop")
            self.assertIsNone(fonts._ps_index)

    def test_effect_on_precomp_and_freeze_preserve_children(self):
        comps = self.export(example(layers(), nested=True))
        self.assertEqual(set(comps), {"分层工程", "scene", "文字 · other"})
        self.assertEqual(len(comps["scene"].text_layers), 1)
        self.assertEqual(len(comps["文字 · other"].text_layers), 1)
        shot = next(layer for layer in comps["分层工程"].layers if layer.name == "scene")
        self.assertEqual(shot.source.id, comps["scene"].id)
        self.assertEqual(shot.effects.num_properties, 1)
        self.assertEqual(shot.masks.num_properties, 1)
        self.assertAlmostEqual(shot.property("ADBE Time Remapping").keyframes[0].value, .2, places=5)

    def test_mixed_rate_holds_and_unwrapped_loops_have_native_controls(self):
        from scripts.test_ae_timing import timing_fixture

        project = timing_fixture(self.root, 30, 24)
        layers = project.compositions["main"].layers
        for layer in layers:
            layer.name = layer.id
        layers.append(layers[9].model_copy(update={"id": "double", "name": "double", "loop": True}))
        layers.append(layers[7].model_copy(update={"id": "negative", "name": "negative", "playbackRate": -2}))
        comps = self.export(project)
        by_name = {layer.name: layer for layer in comps["MixedClock"].layers}
        self.assertFalse(by_name["normal"].time_remap_enabled)
        self.assertAlmostEqual(by_name["half"].stretch, 200)
        for name in ("faster", "reverse", "remapComp", "stretch"):
            remap = by_name[name].property("ADBE Time Remapping")
            self.assertIn("value", remap.expression)
            self.assertGreaterEqual(len(remap.keyframes), 2)
            self.assertTrue(all(k.value >= 0 for k in remap.keyframes))
        for name in ("loop", "loopComp", "negative", "double"):
            layer = by_name[name]
            label = "MotionForge Source Seconds" if name == "double" else "MotionForge Loop Rate"
            self.assertEqual(layer.effects.property(0).name, label)
            self.assertIn(label, layer.property("ADBE Time Remapping").expression)

    def test_animation_stays_on_text_paths_and_masks(self):
        box = keys("M0 0 H100 V100 H0 Z", "M0 0 H200 V50 H0 Z", "ease-in")
        project = example([
            dict(id="animated", type="solid", fill=keys("#102030", "#ffffff")),
            dict(id="graphic", type="shape", path=box, fill=keys("#99110030", "#ffeecc"),
                 stroke=dict(width=keys(2, 5), color=keys("#FFFFFF", "#0000FF"), dash=keys([2, 3], [5, 10]))),
            dict(id="movie", type="image", assetId="card", masks=[dict(path=box)],
                 effects=[dict(type="ramp", color=keys("#eeeeee", "#ffffff"),
                               start=keys([0, 0], [100, 0]))]),
            dict(id="glint", type="text", text="动态标题", fontId="ui", fontSize=keys(34, 38),
                 fill=keys("#919191", "#ffcc00"), letterSpacing=keys(0, 5),
                 shimmer=dict(width=keys(50, 60), progress=keys(0, 1)), transform=dict(
                     anchor=keys([4, 6], [12, 16]), x={**keys(20, 60), "loop": "pingpong"})),
        ])
        comp = self.export(project)["分层工程"]
        by_name = {layer.name: layer for layer in comp.layers}
        glint = by_name["glint"]
        self.assertIn("setFontSize", glint.text.property("ADBE Text Document").expression)
        self.assertEqual(glint.transform.anchor_point.keyframes[-1].value[:2], [12, 16])
        self.assertEqual(glint.transform.position.get_separation_follower(0).keyframes[-1].value, 20)
        self.assertTrue(by_name["扫光 · glint"].has_track_matte)
        self.assertEqual(len(by_name["movie"].masks.property(0).property("ADBE Mask Shape").keyframes), 13)
        group = by_name["graphic"].property("ADBE Root Vectors Group").property(0).property("ADBE Vectors Group")
        path = group.property("ADBE Vector Shape - Group").property("ADBE Vector Shape")
        self.assertEqual(len(path.keyframes), 13)
        self.assertAlmostEqual(path.keyframes[-1].value.vertices[1][0], 200, places=3)
        self.assertEqual(len(group.property("ADBE Vector Graphic - Stroke").property("ADBE Vector Stroke Width").keyframes), 2)
