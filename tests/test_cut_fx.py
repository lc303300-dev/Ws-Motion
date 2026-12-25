"""Regression tests for the editable colour stack. No GPU or external media required."""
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

    def test_nonstandard_cube_and_missing_original_rejected(self):
        path = self.root/"bad.cube"
        path.write_text("LUT_3D_SIZE 2\n0 0 0",encoding="utf-8")
        with self.assertRaises(ValueError):
            cut_color.read_cube(path,0)
        self.doc["assets"]["a"]["sourceKey"] = "d"*24
        asset = Project.model_validate(self.doc).assets["a"]
        with self.assertRaises(ValueError):
            cut_color.original(self.root,asset)

