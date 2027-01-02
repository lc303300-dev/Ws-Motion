"""Known ground truth, independent of the development study or camera gear."""
import json
import math
import unittest

import cv2
import numpy as np

from motionforge.core.camera_motion import estimate, measure, compare
from motionforge.core.camera_path import summarize


def texture(seed=17, h=180, w=320):
    img = np.random.default_rng(seed).integers(0, 256, (h,w), np.uint8)
    return cv2.GaussianBlur(img, (5,5), .9)


def view(a, dx=0, dy=0, roll=0, scale=1):
    h,w = a.shape
    m = cv2.getRotationMatrix2D(((w-1)/2,(h-1)/2), -roll, scale)
    m[:,2] += np.array([dx*w,dy*h])
    return cv2.warpAffine(a, m, (w,h), borderMode=cv2.BORDER_REFLECT)


def known(dx=0,dy=0,zoom=0,roll=0):
    return dict(status="ok", dx=dx,dy=dy,zoom=zoom,roll=roll,support=.94,inliers=108,coverage=.9)


class TestCameraMotion(unittest.TestCase):
    def test_similarity_units_on_both_orientations(self):
        for a in (texture(), texture().T.copy()):
            for sign in (1,-1):
                b = view(a,.013*sign,-.012*sign,1.7*sign,1.021**sign)
                measured = estimate(a,b)
                self.assertEqual(measured["status"],"ok")
                self.assertAlmostEqual(measured["dx"],.013*sign,delta=.0006)
                self.assertAlmostEqual(measured["dy"],-.012*sign,delta=.0006)
                self.assertAlmostEqual(measured["roll"],1.7*sign,delta=.04)
                self.assertAlmostEqual(measured["zoom"],sign*math.log(1.021),delta=.0009)
                json.dumps(measured, allow_nan=False)

    def test_composition_not_simple_addition(self):
        times = np.arange(5,dtype=float)*.04 + 2
        # right by .1 screen, then zoom 2x and rotate the translation clockwise into y
        o = summarize(times,[known(.1),known(zoom=math.log(2)),known(roll=90),known()],aspect=2)
        self.assertAlmostEqual(o["screen"]["dy"],.4)
        self.assertAlmostEqual(o["screen"]["dx"],0)
        self.assertAlmostEqual(o["screen"]["scale"],2)
        self.assertAlmostEqual(o["screen"]["rollDeg"],90)

    def test_ease_in_out_vfr_and_compound(self):
        a = texture()
        def run(ts):
            def frames():
                for t in ts:
                    p = np.clip((t-.2)/.6,0,1)
                    s = (3.-2.*p)*p*p
                    yield 5.+t,view(a,.045*s,-.035*s,3*s,1.+.072*s)
            return measure(frames())
        x = run(np.linspace(0,1,32))
        y = run(np.linspace(0,1,51)**1.2)
        for m in (x,y):
            self.assertEqual(m["status"],"measured")
            self.assertIn("right",m["axes"])
            self.assertIn("grow",m["axes"])
            self.assertIn("cw",m["axes"])
            self.assertGreater(m["overlap"],.35)
            self.assertAlmostEqual(m["phase"][1],.5,delta=.09)
            self.assertAlmostEqual(m["phase"][2],.8,delta=.1)
            self.assertAlmostEqual(m["phase"][0],.2,delta=.09)
            self.assertAlmostEqual(m["screen"]["dx"],.045,delta=.003)
            self.assertAlmostEqual(m["screen"]["scale"],1.072,delta=.004)
            self.assertAlmostEqual(m["screen"]["rollDeg"],3,delta=.1)
            self.assertNotIn("samples",m)
        c = compare(x,y)
        self.assertEqual(c["status"],"compared")
        self.assertLess(max(c["curveRmse"][:3]),.004)
        self.assertLess(c["curveRmse"][3],.1)
        json.dumps([c,x,y],allow_nan=False)

    def test_postage_stamp_is_not_global_motion(self):
        a = np.zeros((180,320),np.uint8)
        a[55:105,90:145] = texture(h=50,w=55)
        self.assertNotEqual(estimate(a,view(a,.01))["status"],"ok")
        with self.assertRaises(ValueError):
            estimate(a,a,exclude=[0,0,1.1,.5])

    def test_hold_is_distinct_from_flat_or_missing(self):
        a = texture()
        o = measure(((i/30,a) for i in range(20)),detail=True)
        self.assertEqual(o["status"],"measured")
        self.assertEqual(o["travel"],0)
        self.assertEqual(o["axes"],[])
        self.assertEqual(o["phase"],[None]*3)
        self.assertEqual(len(o["samples"]),20)
        self.assertNotIn("travelRatio",compare(o,o))
        for seq in ([],[(i/25,a*0) for i in range(10)],[(t,a) for t in (1,1,2,3)]):
            r = measure(seq)
            self.assertEqual(r["status"],"inconclusive")
            self.assertEqual(compare(o,r)["status"],"inconclusive")

    def test_no_bridge_across_cut_or_clock_gap(self):
        a = texture()
        b = texture(52)//3
        for ts,frames,reason in ((np.arange(10)*.04,[a]*5+[b]*5,"cut"),
                                 (np.r_[np.arange(5)*.04,1+np.arange(5)*.04],[a]*10,"gap")):
            m = measure(zip(ts,frames))
            self.assertEqual(m["reason"],reason)
            self.assertNotIn("screen",m)
            self.assertEqual(len(m["rangesSec"]),2)

    def test_subject_vs_moving_background(self):
        a = texture(66)
        b = texture(5,60,80)
        def frames(lock):
            for i in range(13):
                f=view(a,-i/320)
                x=100 if lock else 100+i*2
                f[50:110,x:x+80]=b
                yield i/24,f
        for lock in (True,False):
            m=measure(frames(lock),exclude=[0,.83,1,.17],subject=[.33,.31,.20,.24])
            self.assertAlmostEqual(m["screen"]["dx"],-12/320,delta=.002)
            s=m["subject"]
            self.assertEqual(s["status"],"tracked")
            self.assertAlmostEqual(s["maxDrift"],0 if lock else 24/320,delta=.002)
            self.assertAlmostEqual(s["vsBackground"][0],(12 if lock else 36)/320,delta=.003)
        m=measure(frames(False),subject=[.8,.8,.015,.015])
        self.assertEqual(m["subject"]["status"],"inconclusive")
        self.assertNotIn("screenDelta",m["subject"])

    def test_return_and_delayed_axes(self):
        steps=[known(.01)]*10+[known()]*5+[known(-.01)]*10+[known(zoom=.01)]*10
        t=np.arange(len(steps)+1)*.04+90
        m=summarize(t,steps,aspect=1)
        self.assertEqual(m["turns"][0][1:],("x","left"))
        self.assertAlmostEqual(m["screen"]["dx"],0)
        self.assertGreater(m["travel"],.21)
        self.assertLess(m["overlap"],.15)
        x=summarize(t,[known(.01)]*len(steps),aspect=1.77)
        result=compare(m,x)
        self.assertIn("differentFraming",result["flags"])
        self.assertIn("differentAxes",result["flags"])
        self.assertAlmostEqual(result["endDelta"][0],.35)

    def test_budget_shape_and_finite_values(self):
        a=texture()
        self.assertEqual(measure([(0,a),(1,a.T)])["reason"],"dimensions")
        self.assertRaises(ValueError,measure,[(0,a)],subject=[.3,np.nan,0,0])
        self.assertRaises(ValueError,estimate,a,a.astype(np.float64))
        self.assertRaises(ValueError,measure,[(i/120,a*0) for i in range(241)])
        self.assertRaises(ValueError,summarize,[0,1,2,float("nan")],[known()]*3,aspect=1)

    def test_lattice_can_reverse_optical_flow(self):
        a = texture(217,192,320)
        for period, step in ((16,13),(20,16),(32,27)):
            grid = np.tile(a[:,:period],(1,320//period))
            m = measure((i/10,np.roll(grid,i*step,axis=1)) for i in range(10))
            self.assertEqual(m["status"],"inconclusive",m)
            self.assertNotIn("axes",m)
            self.assertEqual(m["reason"],"repeated_texture")

    def test_wide_matches_respect_subject_area(self):
        a = texture(217,192,320)
        base = cv2.GaussianBlur(a,(5,5),2)
        frames = []
        for i in range(12):
            img = base.copy()
            img[32:160,72:200] = np.roll(a[32:160,72:200],3*i,axis=1)
            frames.append((i/12,img))
        m = measure(frames,subject=[72/320,32/192,128/320,128/192],detail=True)
        self.assertEqual(m["status"],"measured",m)
        self.assertAlmostEqual(m["screen"]["dx"],0,delta=.002)
        self.assertNotIn("driftOrLayers",m["flags"])
        self.assertEqual(len(m["checkpoints"]["at"]),5)

    def test_separated_match_flags_disagreement(self):
        from motionforge.core.camera_evidence import crosscheck
        a = texture()
        images = [view(a,dx=.02*i) for i in range(5)]
        strong = crosscheck(images,[[.02*i,0,0,0] for i in range(5)])
        self.assertEqual(strong["code"],"strong")
        bad = crosscheck(images,[[0,0,0,0]]*5)
        self.assertEqual(bad["code"],"disagree")
