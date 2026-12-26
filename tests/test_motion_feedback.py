"""Exercise real local audio decoding, integrated dynamics and rendered occlusion."""
import math
import subprocess
from pathlib import Path
import tempfile
import unittest
import wave

import numpy as np

from motionforge.core.motion import follow
from motionforge.core.easing import value_at
from motionforge.export.audio_mix import audio_args
from motionforge.schema import Project
from motionforge.schema.project import Layer, MotionDynamics
from motionforge.studio import motion_check, rhythm
from motionforge.studio.cut_edits import compile_edits
from tests.test_animation import project, solid, curve


def document(*layers):
    return project(*layers).model_dump(mode="json", by_alias=True, exclude_none=True)


class MotionFeedback(unittest.TestCase):
    def setUp(self):
        cache = Path("tasks/_cache")
        cache.mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=cache)))

    def test_spring_matches_closed_form_and_variable_step(self):
        for damping in (0,.7,1,1.2,10):
            dynamics = MotionDynamics(frequency=2, damping=damping)
            pos, velocity = follow(0,0,1,1,.25,dynamics)
            if damping == 0:
                self.assertAlmostEqual(pos,2)
            if damping == 1:
                self.assertAlmostEqual(pos,1-(1+math.pi)*math.exp(-math.pi))
            p,v = follow(0,0,1,1,.04,dynamics)
            p,v = follow(p,v,1,1,.21,dynamics)
            self.assertAlmostEqual(p,pos)
            self.assertAlmostEqual(v,velocity)
            p,v = follow(0,0,0,.4,.1,dynamics)
            p,v = follow(p,v,.4,1,.15,dynamics)
            whole = follow(0,0,0,1,.25,dynamics)
            self.assertAlmostEqual(p,whole[0])
            self.assertAlmostEqual(v,whole[1])

    def test_dynamics_roundtrip_and_undamped_removal(self):
        doc = document(solid())
        op = dict(op="animate",target="layer:s",path="transform.x")
        def apply(**kwargs):
            nonlocal doc
            doc = compile_edits(doc,[dict(op,**kwargs)])[0]
            return Project.model_validate(doc).compositions["main"].layers[0].transform.x
        x = apply(expression="20",dynamics=dict(frequency=2,damping=0,initial=0))
        self.assertAlmostEqual(value_at(x,.25),40)
        y = apply(dynamics=dict(damping=1))
        self.assertEqual(y.recipe.dynamics.frequency,2)
        self.assertLess(value_at(y,.25),20)
        with self.assertRaises(ValueError):
            apply(dynamics=dict(frequency=-1))
        self.assertEqual(value_at(apply(dynamics=None),0),20)

    def test_occlusion_partial_full_and_parent_translation(self):
        doc = document(Layer(id="parent",type="null",transform=dict(x=4)),solid(width=10,parent="parent"),
                       Layer(id="cover",type="solid",width=10,transform=dict(x=curve(4,24))))
        result = motion_check.analyze(doc,self.root,dict(target="layer:s",details=True))
        self.assertEqual(result["spans"]["hidden"],[[0,1]])
        self.assertEqual(result["spans"]["occluded"],[[1,2]])
        self.assertEqual(result["spans"]["unchanged"],[[3,8]])
        self.assertEqual(result["samples"][1]["visibleFraction"],.5)
        self.assertEqual(result["samples"][0]["bounds"],[4,0,14,64])

    def test_bounds_mask_and_transparency(self):
        doc = document(solid(width=20,transform=dict(x=curve(40,80)),masks=[dict(path="M0 0H10V64H0Z")]))
        result = motion_check.analyze(doc,self.root,dict(target="layer:s",details=True))
        self.assertEqual(result["samples"][0]["alphaPixels"],640)
        self.assertEqual(result["spans"]["clippedBounds"],[[1,3]])
        self.assertEqual(result["spans"]["outside"],[[3,8]])
        doc = document(solid(transform=dict(opacity=0)))
        self.assertEqual(motion_check.analyze(doc,self.root,dict(target="layer:s"))["spans"],{"noPixels":[[0,8]]})

    def test_special_blend_and_window_guard(self):
        doc = document(solid(),Layer(id="other",type="solid",blend="multiply"))
        result = motion_check.analyze(doc,self.root,dict(target="layer:s"))
        self.assertFalse(result["occlusionMeasured"])
        self.assertIn("warning",result)
        doc["meta"]["fps"] = 100
        with self.assertRaises(ValueError):
            motion_check.analyze(doc,self.root,dict(target="layer:s",end=2))

    def audio_doc(self):
        doc = document(solid(width=8))
        doc["meta"].update(fps=25,duration=3)
        doc["compositions"]["main"]["duration"] = 3
        doc["assets"] = dict(clicks=dict(type="audio",src="clicks.wav"))
        doc["audio"] = dict(tracks=[dict(id="clicks",assetId="clicks",group="SFX",dur=2.5,start=.2,mediaStart=.5)])
        signal = np.zeros((3*12000,2),dtype="<i2")
        for j in range(6):
            # Identical, phase-inverted stereo test impulses.
            signal[1200+j*6000:1440+j*6000] = [12000,-12000]
        with wave.open(str(self.root/"clicks.wav"),"wb") as stream:
            stream.setparams((2,2,12000,0,"NONE",""))
            stream.writeframes(signal.tobytes())
        return doc

    def test_timeline_audio_and_motion_snapshot(self):
        doc = self.audio_doc()
        result = rhythm.analyze(doc,self.root,dict(target="audio:clicks"))
        self.assertEqual([r["time"] for r in result["onsets"]],[.3,.8,1.3,1.8,2.3])
        self.assertEqual(result["regularPulseBpm"],120)
        for path in ("pulse","level"):
            op = dict(op="animate",target="layer:s",path="transform.x",expression="ref(time)*amp",
                      params={"amp":24},reference=dict(target="audio:clicks",path=path))
            d = compile_edits(doc,[op],root=self.root)[0]
            x = Project.model_validate(d).compositions["main"].layers[0].transform.x
            self.assertEqual(value_at(x,0),0)
            self.assertGreater(value_at(x,.8),23)
            self.assertLess(value_at(x,1.2),1)
            self.assertEqual(value_at(x,2.8),0)
            tuned = compile_edits(d,[dict(op="animate",target="layer:s",path="transform.x",params={"amp":12})])[0]
            track = Project.model_validate(tuned).compositions["main"].layers[0].transform.x
            self.assertAlmostEqual(value_at(track,.8),value_at(x,.8)/2)
        window = rhythm.analyze(doc,self.root,dict(target="audio:clicks",start=.6,end=1.5))
        self.assertEqual([r["time"] for r in window["onsets"]],[.8,1.3])
        self.assertIsNone(window["regularPulseBpm"])

    def test_audio_guards_and_silence(self):
        doc = self.audio_doc()
        level,hits,bpm = rhythm.detect(np.zeros((4800,2)))
        self.assertFalse(level.any())
        self.assertEqual(hits,[])
        self.assertIsNone(bpm)
        for target in ("layer:s","audio:missing"):
            with self.assertRaises(ValueError):
                rhythm.analyze(doc,self.root,dict(target=target))
        doc["audio"]["tracks"][0]["enabled"] = False
        with self.assertRaises(ValueError):
            rhythm.analyze(doc,self.root,dict(target="audio:clicks"))

    def test_spectral_changes_with_constant_energy(self):
        t = np.arange(2*rhythm.RATE)/rhythm.RATE
        hz = np.where((t>=.5)&(t<1),700,200)
        signal = np.sign(np.sin(2*math.pi*hz*t+.1))
        level,hits,_ = rhythm.detect(np.column_stack((signal,-signal)))
        self.assertTrue((level==1).all())
        self.assertEqual([j for j,_ in hits],[50,100])

    def test_measure_visual_lag_on_the_rendered_frames(self):
        doc = self.audio_doc()
        probe = dict(target="layer:s",audio="audio:clicks",start=.6,end=1.5)
        still = motion_check.analyze(doc,self.root,probe)
        self.assertTrue(all(m["peakFrame"] is None for m in still["sync"]))
        changed = compile_edits(doc,[dict(op="keyframe",target="layer:s",path="transform.x",
                                keys=[dict(t=0,v=0,ease="hold"),dict(t=.88,v=24)])])[0]
        moving = motion_check.analyze(changed,self.root,probe)
        self.assertEqual(moving["largestChangeFrame"],22)
        self.assertEqual(moving["sync"],[dict(onset=.8,peakFrame=22,offsetMs=80),
                                         dict(onset=1.3,peakFrame=None,offsetMs=None)])
        delta = -moving["sync"][0]["offsetMs"]/1000
        fixed = compile_edits(changed,[dict(op="retimeKeys",target="layer:s",path="transform.x",
                                           start=.88,end=.88,delta=delta)])[0]
        verified = motion_check.analyze(fixed,self.root,probe)
        self.assertEqual(verified["sync"][0],dict(onset=.8,peakFrame=20,offsetMs=0))
        old = changed["compositions"]["main"]["layers"][0]["transform"]["x"]["k"]
        new = fixed["compositions"]["main"]["layers"][0]["transform"]["x"]["k"]
        self.assertEqual(old[0],new[0])
        self.assertEqual(old[1]["t"],.88)

    def test_resampled_two_track_mix_preserves_time(self):
        doc = self.audio_doc()
        doc["audio"]["tracks"].append(dict(id="second",assetId="clicks",group="SFX",
                                           dur=2.5,start=.4,mediaStart=.5,gainDb=-6))
        p = Project.model_validate(doc)
        inputs, filters = audio_args(p.audio,p.assets,self.root,3,".mov")
        raw = subprocess.check_output(["ffmpeg","-nostdin","-v","error","-f","lavfi","-i",
                                       "anullsrc=d=0.01",*inputs,*filters[:-2],
                                       "-ar","48000","-ac","2","-f","f32le","pipe:1"])
        pcm = np.frombuffer(raw,dtype="<f4").reshape(-1,2)
        self.assertEqual(len(pcm),3*48000)
        for i in range(5):
            self.assertAlmostEqual(pcm[14880+i*24000,0],12000/32768,places=3)
            self.assertAlmostEqual(pcm[24480+i*24000,0],12000/32768*10**(-6/20),places=3)
