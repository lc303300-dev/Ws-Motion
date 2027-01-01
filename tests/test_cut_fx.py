"""Regression tests for the editable colour stack. No GPU or external media required."""
import gc
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np
import skia
from pydantic import ValidationError

from motionforge.core import cut_color
from motionforge.export.cut_fx import ranges
from motionforge.schema import Project, read_spec
from motionforge.schema.project import ClipGrade


class ColorPipeline(unittest.TestCase):
    def setUp(self):
        tasks = Path(__file__).resolve().parents[1] / "tasks"
        cache = tasks / "_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.doc = read_spec(tasks / "_template/project/spec.json")
        self.doc["meta"]["fps"] = 25
        self.doc["assets"] = {"a":dict(type="video",src="proxy.mp4")}
        self.doc["compositions"]["main"]["layers"] = [
            {"id":"left","type":"video","assetId":"a","out":2},
            {"id":"right","type":"video","assetId":"a","in":2,"out":5},
            {"id":"card","type":"solid","fill":"#ffffff","width":30,"height":30}]
        self.ai = dict(id="ai",kind="neural",start=1.96,end=2.08,settings={"passes":1})
        self.lut = dict(id="look",kind="lut",start=1,end=3,lut="test.cube")
        self.doc["adjustments"] = [self.ai,self.lut]

    def test_independent_neural_spans_exclude_graphics_and_end(self):
        p = Project.model_validate(self.doc)
        self.assertEqual([(l.id,a,b) for l,_,a,b in ranges(p)], [("left",49,50),("right",50,52)])
        self.assertEqual(list(ranges(p,52,53)), [])
        p.adjustments[0].enabled = False
        self.assertEqual(list(ranges(p)), [])

    def test_precomp_grade_is_per_instance_and_monitor_preserves_overlays(self):
        from motionforge.renderer.skia_engine import Renderer
        from motionforge.studio.cut_monitor import monitor
        main = self.doc["compositions"]["main"]
        main["layers"] = [
            dict(id="graded", type="precomp", compId="shot", out=2, grade={"saturation": -100}),
            {"id":"other", "type":"precomp", "compId":"shot", "in":2},
            dict(id="title", type="solid", width=80, height=80, fill="#00ff00"),
        ]
        self.doc["compositions"]["shot"] = dict(width=320, height=240, duration=5, layers=[
            dict(id="picture", type="solid", fill="#d03020")])
        self.doc["adjustments"] = [self.ai]
        project = Project.model_validate(self.doc)
        layer = project.compositions["main"].layers[0]
        with Renderer(project, self.root) as renderer:
            def pixels(t):
                surface, _ = renderer.render(t)
                return surface.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType)
            graded, original = pixels(1.96), pixels(2)
            self.assertLessEqual(np.ptp(graded[120,160,:3]), 1)
            self.assertGreater(np.ptp(original[120,160,:3]), 100)
            np.testing.assert_array_equal(graded[20,20], [0,255,0,255])
            np.testing.assert_array_equal(graded[300,400], original[300,400])
        result = monitor(project, self.root, layer, 49, True, edge=480, live=True)
        self.assertNotEqual(result["images"]["base"], result["images"]["raw"])
        self.assertEqual(set(result["scopes"]), {"base"})
        self.assertTrue(result["instruments"])
        self.assertFalse(result["cacheable"])
        layer.grade.enabled = False
        off = monitor(project, self.root, layer, 49, False, edge=480)
        self.assertEqual(off["images"]["base"], result["images"]["raw"])

    def test_still_lane_enhances_once_and_preserves_alpha_and_timing(self):
        from PIL import Image
        from motionforge.export.cut_fx import prepared
        from motionforge.renderer.skia_engine import Renderer
        self.doc["assets"]["photo"] = dict(type="image", src="photo.png")
        layers = self.doc["compositions"]["main"]["layers"]
        photo = dict(id="photo", type="image", assetId="photo")
        layers.append(photo)
        self.assertEqual(len(list(ranges(Project.model_validate(self.doc)))), 2)
        layers[:] = [photo]
        self.doc["adjustments"] = [self.ai]
        self.ai["settings"]["original"] = 0
        Image.new("RGBA", (64,64), (255,0,0,128)).save(self.root / "photo.png")
        project = Project.model_validate(self.doc)
        def green(pixels,*args):
            pixels[:] = (0,255,0,255)
            return pixels
        with patch("motionforge.studio.cut_live.render",side_effect=green) as render:
            with prepared(project,self.root) as plates, Renderer(project,self.root) as renderer:
                renderer.enhanced = plates
                start, end, path = plates["photo"][0]
                self.assertEqual((start,end),(1.96,2.08))
                with Image.open(path) as image:
                    self.assertEqual(image.getpixel((0,0)),(0,255,0,128))
                def sample(t):
                    surface,_ = renderer.render(t)
                    return surface.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType)[10,10,:3].argmax()
                self.assertEqual([sample(t) for t in (1.92,1.96,2,2.08)], [0,1,1,0])
            render.assert_called_once()

    def test_still_grade_and_timed_lut_feed_neural_once(self):
        from PIL import Image
        from motionforge.export.cut_fx import prepared
        from motionforge.renderer.skia_engine import Renderer
        self.doc["assets"] = {"a":dict(type="image",src="photo.png")}
        self.doc["compositions"]["main"]["layers"] = [
            dict(id="still",type="image",assetId="a",grade={"exposure":1})]
        self.ai.update(start=0,end=4)
        Image.new("RGB",(64,64),(32,32,32)).save(self.root/"photo.png")
        (self.root/"test.cube").write_text("LUT_3D_SIZE 2\n"+"1 0 0\n"*8,encoding="utf-8")
        p = Project.model_validate(self.doc)
        self.assertEqual([(a,b) for _,_,a,b in ranges(p)],[(0,25),(25,75),(75,100)])
        def samples(renderer):
            for t in (0,1,3,4):
                surface,_ = renderer.render(t,scale=.25)
                yield surface.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType)[4,4,:3].tolist()
        expected = [[64]*3,[255,0,0],[64]*3,[64]*3]
        with Renderer(p,self.root) as renderer:
            self.assertEqual(list(samples(renderer)),expected)
        with patch("motionforge.studio.cut_live.render",side_effect=lambda pixels,*args:pixels):
            with prepared(p,self.root) as plates, Renderer(p,self.root) as renderer:
                renderer.enhanced = plates
                self.assertEqual(list(samples(renderer)),expected)

    def test_dlss_uses_viewport_ratio_and_edge_limit(self):
        from motionforge.studio.cut_api import preview_edge
        from motionforge.studio.server import RAM_QUALITIES
        from types import SimpleNamespace
        for width, height, expected in [
                (2560, 1440, [240, 480, 960, 1440]),
                (720, 1280, [160, 320, 640, 1280])]:
            canvas = SimpleNamespace(width=width, height=height)
            self.assertEqual([preview_edge(canvas, RAM_QUALITIES[quality])
                              for quality in ("eighth", "quarter", "half", "sharp")], expected)

    def test_live_history_survives_batch_boundaries_not_cuts(self):
        from motionforge.studio.cut_live import sequence_key
        project = Project.model_validate(self.doc)
        left, right = project.compositions["main"].layers[:2]
        fx = project.adjustments[0]
        def key(layer, edge=960):
            return sequence_key(project, self.root, layer, fx, edge)
        self.assertEqual(key(left), key(left.model_copy(deep=True)))
        self.assertNotEqual(key(left), key(right))
        self.assertNotEqual(key(left), key(left, 480))
        self.assertNotEqual(key(left), key(left.model_copy(update={"mediaStart": 2})))

    def test_preview_applies_the_same_crop_to_raw_and_enhanced_plates(self):
        from motionforge.renderer.skia_engine import Renderer
        from motionforge.studio.cut_live import compose
        # Only the green center survives the 200% zoom in a square test frame.
        doc = self.doc
        doc["adjustments"] = []
        comp = doc["compositions"]["main"]
        comp.update(width=200,height=200)
        doc["meta"]["renderCanvas"] = dict(width=200,height=200)
        doc["meta"]["designCanvas"] = dict(width=200,height=200)
        comp["layers"] = comp["layers"][:1]
        comp["layers"][0].update(width=200,height=200,fit="cover",
                                  transform=dict(x=100,y=100,anchor=[100,100],scale=[200,200]))
        project = Project.model_validate(doc)
        layer = project.compositions["main"].layers[0]
        with Renderer(project,self.root,preview=True) as renderer:
            for channels in (3,4):
                pixels = np.zeros((200,200,channels),np.uint8)
                pixels[:,:,:3] = (255,0,0)
                pixels[45:155,45:155,:3] = (0,255,0)
                if channels==4:
                    pixels[:,:,3] = 255
                view = compose(renderer,layer,0,pixels,1)
                self.assertTrue((view[:,:,1]==255).all())

    def test_finish_parameters_are_shot_local_and_bounded(self):
        layers = self.doc["compositions"]["main"]["layers"]
        layers[0]["finishMix"] = {"detail":54}
        p = Project.model_validate(self.doc)
        left, right, _ = p.compositions["main"].layers
        self.assertEqual(left.finishMix.detail, 54)
        self.assertIsNone(right.finishMix)
        layers[0]["finishMix"] = {"skinTone":101}
        with self.assertRaises(ValidationError):
            Project.model_validate(self.doc)
        layers[0].pop("finishMix")
        layers[-1]["finishMix"] = {}
        with self.assertRaises(ValidationError):
            Project.model_validate(self.doc)

    def test_only_different_kinds_can_overlap(self):
        self.doc["adjustments"].append(dict(self.ai,id="ai2"))
        with self.assertRaises(ValidationError):
            Project.model_validate(self.doc)
        self.doc["adjustments"][-1].update(start=2.08,end=3)
        Project.model_validate(self.doc)

    def test_clip_curves(self):
        for points in ([], [[0,0],[0,1],[1,1]], [[0,0],[.9,1]], [[0,0],[1,2]]):
            with self.assertRaises(ValidationError):
                ClipGrade(curves={"g":points})
        self.assertFalse(cut_color.curve_key(ClipGrade(curves={"rgb":[[0,0],[1,1]]})))
        p = Project.model_validate(self.doc)
        layer = p.compositions["main"].layers[0]
        layer.grade = ClipGrade(curves={"r":[[0,0],[.75,.25],[1,1]],"rgb":[[0,0],[.5,.75],[1,1]]})
        table = cut_color.recipe(p,self.root,layer,0)[0]
        middle = len(table)//2
        self.assertEqual(table[middle-1:middle+2], bytes([64,191,191]))
        layer.grade.enabled = False
        self.assertIsNone(cut_color.recipe(p,self.root,layer,0))

    def test_curve_in_jianying_lut(self):
        from motionforge.export.native_grade import attach_grades
        (self.root/"test.cube").write_text("LUT_3D_SIZE 2\n"+"1 0 0\n"*8,encoding="utf-8")
        self.doc["adjustments"] = [dict(self.lut,start=0,end=5,amount=.25)]
        p = Project.model_validate(self.doc)
        shots = p.compositions["main"].layers[:2]
        for layer, y in zip(shots, [.25,.75]):
            layer.grade = ClipGrade(inputLut="test.cube",inputAmount=.5,curves={"rgb":[[0,0],[.5,y],[1,1]]})
        segments = [dict(material_id="a",extra_material_refs=[]) for _ in shots]
        data = dict(tracks=[dict(segments=segments)],materials=dict(videos=[dict(id="a",path="proxy.mp4")]))
        attach_grades(data,shots,p,self.root,self.root)
        for seg,layer in zip(segments,shots):
            fx = {e["type"]:e for e in data["materials"]["effects"] if e["id"] in seg["extra_material_refs"]}
            self.assertEqual(len(fx),8)
            self.assertEqual(fx["lut"]["value"],1)
            cube = cut_color.read_cube(*cut_color.cube_path(self.root,fx["lut"]["name"]))
            expected = cut_color.recipe(p,self.root,layer,layer.start)[0]
            np.testing.assert_allclose(cube.ravel()*255,np.frombuffer(expected,dtype=np.uint8),atol=.51)

    def test_clip_input_lut_bypass_and_amount(self):
        (self.root/"test.cube").write_text("LUT_3D_SIZE 2\n"+"1 0 0\n"*8,encoding="utf-8")
        p = Project.model_validate(self.doc)
        first, second = p.compositions["main"].layers[:2]
        first.grade = ClipGrade(inputLut="test.cube",enabled=False,inputAmount=.5)
        self.assertIsNone(cut_color.recipe(p,self.root,first,0))
        first.grade.enabled = True
        self.assertEqual(cut_color.recipe(p,self.root,first,0)[0][:3],bytes([128,0,0]))
        self.assertIsNone(cut_color.recipe(p,self.root,second,4))
        first.grade.enabled = False
        self.assertEqual(cut_color.recipe(p,self.root,first,1)[0][:3],bytes([255,0,0]))

    def test_cube_strength_exposure_alpha_and_disabled_effect(self):
        (self.root/"test.cube").write_text("LUT_3D_SIZE 2\n"+"1 0 0\n"*8,encoding="utf-8")
        p = Project.model_validate(self.doc)
        layer = p.compositions["main"].layers[0]
        self.assertIsNone(cut_color.recipe(p,self.root,layer,.96))
        layer.grade = ClipGrade(exposure=1)
        p.adjustments[1].amount = .5
        data = np.array([[[32,32,32,160]]],dtype=np.uint8)
        img = skia.Image.fromarray(data,colorType=skia.kRGBA_8888_ColorType,
                                   alphaType=skia.kUnpremul_AlphaType)
        def pixel():
            cube = cut_color.recipe(p,self.root,layer,1)
            self.assertEqual(len(cube[0]),33**3*3)
            graded = cut_color.grade_image(img,cube)
            return graded.toarray(colorType=skia.kRGBA_8888_ColorType,
                                  alphaType=skia.kUnpremul_AlphaType)[0,0]
        np.testing.assert_allclose(pixel(), [160,32,32,160],atol=2)
        p.adjustments[1].enabled = False
        np.testing.assert_allclose(pixel(), [64,64,64,160],atol=2)

    def test_full_frame_card_follows_timed_lut_but_overlays_do_not(self):
        from motionforge.renderer.skia_engine import Renderer
        (self.root/"test.cube").write_text("LUT_3D_SIZE 2\n"+"1 0 0\n"*8, encoding="utf-8")
        main = self.doc["compositions"]["main"]
        main["layers"][0]["out"] = .5
        main["layers"][1]["in"] = 3.5
        card = dict(id="rest", type="solid", fill="#00ff00", width=main["width"],
                    height=main["height"], out=3.5, **{"in": .5})
        main["layers"] = [dict(card, id="back", **{"in": 0}), *main["layers"][:2],
                          card, main["layers"][2]]
        project = Project.model_validate(self.doc)
        self.assertEqual(cut_color.solid_cards(project), {"rest"})
        for edge in [None, 480]:
            renderer = Renderer(project, self.root, playback_edge=edge)
            try:
                for t, expected in [(.96, [0,255,0]), (1, [255,0,0]), (3, [0,255,0])]:
                    surface, _ = renderer.render(t, scale=.2)
                    pixels = surface.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType)
                    h,w = pixels.shape[:2]
                    np.testing.assert_array_equal(pixels[h//2,w//2,:3], expected)
                    np.testing.assert_array_equal(pixels[2,2,:3], [255,255,255])
            finally:
                renderer.close()

    def test_card_lut_changes_in_live_renderer_and_static_tail(self):
        from motionforge.renderer.skia_engine import Renderer
        (self.root/"test.cube").write_text("LUT_3D_SIZE 2\n"+"1 0 0\n"*8,encoding="utf-8")
        self.doc["assets"] = {}
        self.doc["compositions"]["main"]["layers"] = [dict(id="paper",type="solid",fill="#0000ff")]
        self.doc["adjustments"] = []
        r = Renderer(Project.model_validate(self.doc), self.root)
        def rgb(t):
            return list(r.rgba(t, scale=.1)[:3])
        try:
            self.assertEqual(rgb(1), [0,0,255])
            for amount, enabled, expected in [(.5,True,[128,0,128]), (1,True,[255,0,0]),
                                              (0,True,[0,0,255]), (1,False,[0,0,255])]:
                self.doc["adjustments"] = [dict(self.lut, amount=amount, enabled=enabled)]
                r.replace_project(Project.model_validate(self.doc))
                self.assertEqual(rgb(.96), [0,0,255])
                self.assertEqual(rgb(1), expected)
                self.assertEqual(rgb(3), [0,0,255])
        finally:
            r.close()

    def test_lut_reads_padded_video_rows(self):
        data = np.zeros((3,7,4),dtype=np.uint8)
        data[:,:5] = [32,64,128,255]
        info = skia.ImageInfo.Make(5,3,skia.kBGRA_8888_ColorType,skia.kOpaque_AlphaType)
        # MakeRasterData borrows the buffer. Keep the padded array alive through grading.
        image = skia.Image.MakeRasterData(info, data, data.strides[0])
        cube = cut_color.build(None,(0,)*7,None,0)
        result = cut_color.grade_image(image,cube).toarray(colorType=skia.kBGRA_8888_ColorType)
        np.testing.assert_allclose(result,data[:,:5],atol=1)

    def test_grade_stream_lookup_exact_on_padded_frames_and_grade_changes(self):
        pixels = np.random.default_rng(8).integers(0, 256, (333, 523, 4), dtype=np.uint8)[:, :519]
        cube = cut_color.build(None, (.1, 4, -9, 8, 5, 3, 0), None, 0)
        other = cut_color.build(None, (.1, 4, -8, 8, 5, 3, 0), None, 0)
        lookup = cut_color.StreamLookup()
        for _ in range(3):
            self.assertIsNone(lookup.get(cube, 1 << 24))
        original = pixels.copy()
        expected = cut_color.grade_pixels(pixels, cube, opaque_bgra=True)
        got = cut_color.grade_pixels(pixels, cube, opaque_bgra=True, lookup=lookup)
        self.assertEqual(lookup.table.nbytes, 64 * 1024**2)
        np.testing.assert_array_equal(expected, got)
        np.testing.assert_array_equal(pixels, original)
        # Straight RGBA retains its alpha even while the opaque table is cached.
        np.testing.assert_array_equal(cut_color.grade_pixels(pixels, cube),
                                      cut_color.grade_pixels(pixels, cube, lookup=lookup))
        self.assertIsNone(lookup.get(other, 100))
        self.assertIsNone(lookup.table)

    def test_grade_paths_match_pillow_on_odd_padded_strips_and_alpha(self):
        from PIL import Image
        source = np.random.default_rng(99).integers(0, 256, (485, 1016, 4), dtype=np.uint8)
        pixels = source[:, :1011]
        curves = (("rgb", ((0, 0), (.33, .27), (.76, .82), (1, 1))),
                  ("b", ((0, .08), (.5, .65), (1, 1))))
        for saturation in (0, -35):
            cube = cut_color.build(None, (.1, 7, saturation, 8, 4, 0, 0), None, 0, 1, curves)
            self.assertEqual(cut_color._channel_maps(*cube) is None, bool(saturation))
            expected = np.asarray(Image.fromarray(pixels).filter(cube[1]))
            np.testing.assert_array_equal(cut_color.grade_pixels(pixels, cube), expected)
            np.testing.assert_array_equal(expected[..., 3], pixels[..., 3])
            bgra = cut_color.grade_pixels(pixels, cube, opaque_bgra=True)
            opaque = Image.fromarray(pixels[..., 2::-1]).filter(cube[1]).convert("RGBA")
            np.testing.assert_array_equal(bgra, np.asarray(opaque)[..., [2, 1, 0, 3]])

    def test_cpu_video_grades_survive_cache_eviction_and_release(self):
        rng = np.random.default_rng(717)
        cube = cut_color.build(None, (.05, 0, -20, 0, 0, 0, 0), None, 0)
        results = []
        for i in range(16):
            alpha = skia.kOpaque_AlphaType if i % 2 else skia.kUnpremul_AlphaType
            pixels = rng.integers(0, 256, (67, 101, 4), dtype=np.uint8)
            image = skia.Image.fromarray(pixels, colorType=skia.kBGRA_8888_ColorType, alphaType=alpha)
            saved = cut_color.grade_image(image, cube, cpu_raster=True)
            self.assertIs(saved, cut_color.grade_image(image, cube, cpu_raster=True))
            copied = cut_color.grade_image(image, cube)
            results.append((saved, np.array(copied)))
        del image, pixels, saved, copied
        gc.collect()
        for saved, expected in results:
            np.testing.assert_array_equal(np.asarray(saved), expected)

    def test_off_axis_lut_does_not_take_channel_shortcut(self):
        from PIL import ImageFilter
        n = cut_color.SIZE
        table = np.zeros((n, n, n, 3), np.uint8)
        for c, coords in enumerate(((0, 1, 2), (0, 2, 1), (1, 2, 0))):
            with self.subTest(channel=c):
                table.fill(0)
                table[(*coords, c)] = 1
                cube = ImageFilter.Color3DLUT(n, table.reshape(-1, 3).astype("f") / 255)
                self.assertIsNone(cut_color._channel_maps(table.tobytes(), cube))

    def test_nonstandard_cube_and_missing_original_rejected(self):
        path = self.root/"bad.cube"
        path.write_text("LUT_3D_SIZE 2\n0 0 0",encoding="utf-8")
        with self.assertRaises(ValueError):
            cut_color.read_cube(path,0)
        self.doc["assets"]["a"]["sourceKey"] = "d"*24
        asset = Project.model_validate(self.doc).assets["a"]
        with self.assertRaises(ValueError):
            cut_color.original(self.root,asset)

