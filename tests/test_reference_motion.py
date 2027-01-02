"""In-memory, lossless synthetic shapes. No external reference clips or movie outputs."""

import json
import tempfile
import unittest
import wave
from copy import deepcopy
from fractions import Fraction
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import av
import numpy as np

from motionforge.studio import reference_motion


def sample(t, width, height, delay=0, mode="move"):
    u = min(1,max(0,(t-.2-delay)/.6))
    x = .12 + .54 * u*u*(3-2*u)
    if mode == "still":
        x = .12
    image = np.zeros((height,width), dtype=np.uint8)
    if mode == "cut":
        return image + (220 if t >= .6 else 0)
    if mode == "pan":
        return np.roll(np.random.default_rng(7).integers(0,150,(height,width),dtype=np.uint8),
                       round(x*width),axis=1)
    image[round(.35*height):round(.55*height), round(x*width):round((x+.12)*width)] = 240
    if mode == "duel":
        image[round(.7*height):round(.9*height), round((.8-x)*width):round((.92-x)*width)] = 240
    return image


def source(rate, width, *, delay=0, mode="move", jitter=False, length=1.3):
    buffer = BytesIO()
    with av.open(buffer, mode="w", format="matroska") as media:
        stream = media.add_stream("ffv1", rate=rate)
        stream.width, stream.height, stream.pix_fmt = width, width*3//5, "gray"
        stream.codec_context.time_base = Fraction(1,1000)
        for i in range(round(rate*length)):
            ms = round(i*1000/rate) + (6 if jitter and i%2 else 0)
            frame = av.VideoFrame.from_ndarray(sample(ms/1000,width,stream.height,delay,mode), format="gray")
            frame.time_base = Fraction(1,1000)
            frame.pts = ms+2000
            media.mux(stream.encode(frame))
        media.mux(stream.encode())
    return buffer.getvalue()


class MotionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))).resolve()
        self.path = self.root / "spec.json"
        size = dict(width=240, height=144)
        layer = dict(id="mark", type="solid", width=29, height=29, fill="#FFFFFF",
                     transform=dict(x=dict(k=[dict(t=.33,v=29,ease="cubic(0.333333333,0,0.666666667,1)"),
                                              dict(t=.93,v=158)]), y=50))
        self.doc = dict(schemaVersion="1.0", meta=dict(designCanvas=size,renderCanvas=size,duration=5,fps=30),
                        compositions=dict(main=dict(**size, duration=5, layers=[layer])),
                        assets={k:dict(type="video", src=k+".mkv") for k in ("a","b")})
        self.ref = dict(assetId="a", start=0, end=1.2, roi=[0,0,1,1])
        self.timeline = dict(layer="layer:mark", start=0, end=1.2, roi=[0,0,1,1])
        self.media = {"a.mkv":source(24,160)}
        for asset in self.doc["assets"].values():
            (self.root / asset["src"]).touch()
        self.original_open = av.open

    def run_report(self, **options):
        before = deepcopy(self.doc)
        def open_clip(path, **kwargs):
            return self.original_open(BytesIO(self.media[Path(path).name]))
        with patch.object(reference_motion.av, "open", side_effect=open_clip):
            result = reference_motion.report(self.path, self.doc, options)
        self.assertEqual(self.doc, before)
        self.assertLess(len(json.dumps(result, allow_nan=False)), 6000)
        self.assertFalse(self.path.exists())
        return result

    def test_mixed_resolution_rate_and_pts_origin(self):
        self.media["b.mkv"] = source(60,320, jitter=True)
        result = self.run_report(reference=self.ref, target=dict(self.ref, assetId="b"))
        self.assertEqual(result["status"], "compared", result)
        a,b = result["reference"],result["target"]
        self.assertEqual(a["clock"]["originPts"], 2000)
        self.assertGreater(b["clock"]["maxStepMs"], b["clock"]["medianStepMs"])
        self.assertAlmostEqual(a["displacement"][0], .54, delta=.025)
        np.testing.assert_allclose(a["displacement"],b["displacement"],atol=.03)
        self.assertAlmostEqual(a["peakSpeed"], b["peakSpeed"], delta=.25)
        self.assertAlmostEqual(a["events"]["peak"]["seconds"],.5,delta=.065)
        self.assertEqual(result["comparison"]["peak"]["timing"],"unresolved")
        self.assertLess(abs(result["comparison"]["settled"]["deltaMs"]), 65)

    def test_shifted_material_and_different_window_origins(self):
        self.media["b.mkv"] = source(30,240,delay=.24,length=1.6)
        later = dict(self.ref,assetId="b",start=.1,end=1.3)
        result = self.run_report(reference=self.ref,target=later)
        self.assertEqual(result["status"],"compared",result)
        self.assertAlmostEqual(result["comparison"]["settled"]["deltaMs"],140,delta=65)
        self.assertEqual(result["comparison"]["settled"]["timing"],"later")
        reversed_result = self.run_report(reference=later,target=self.ref)
        self.assertEqual(reversed_result["comparison"]["onset"]["timing"],"earlier")

    def test_timeline_measurement_and_visibility(self):
        result = self.run_report(reference=self.ref,target=self.timeline)
        self.assertEqual(result["status"],"compared",result)
        self.assertEqual(result["target"]["clock"]["kind"],"timelineFrame")
        self.assertAlmostEqual(result["comparison"]["settled"]["deltaMs"],130,delta=65)
        self.assertEqual(result["comparison"]["onset"]["timing"],"later")
        self.doc["compositions"]["main"]["layers"].append(dict(id="cover",type="solid",fill="#202020"))
        covered = self.run_report(reference=self.ref,target=self.timeline)
        self.assertEqual(covered["status"], "inconclusive")
        self.assertEqual(covered["target"]["code"],"occluded")
        self.assertNotIn("comparison",covered)

    def test_single_optional_audio_hit_on_timeline(self):
        path = self.root / "pulse.wav"
        signal = np.zeros(48000*2, dtype="<i2")
        signal[43200:43440] = 12000
        with wave.open(str(path),"wb") as f:
            f.setparams((1,2,48000,0,"NONE",""))
            f.writeframes(signal.tobytes())
        self.doc["assets"]["p"] = dict(type="audio",src=path.name)
        self.doc["audio"] = dict(tracks=[dict(id="p",group="SFX",assetId="p",dur=2)])
        result = self.run_report(reference=self.ref,target=dict(self.timeline, audio="audio:p"))
        self.assertEqual(result["status"],"compared", result)
        match = result["target"]["audioTiming"]["matches"]["settled"]
        self.assertAlmostEqual(match["onset"],.9,delta=.011)
        self.assertLess(abs(match["visualMinusAudioMs"]),80)

    def test_static_cut_camera_pan_and_ambiguous_subjects(self):
        for mode in ("still","cut","pan","duel"):
            self.media["a.mkv"] = source(30,240,mode=mode)
            result = self.run_report(reference=self.ref,target=self.timeline)
            self.assertEqual(result["status"],"inconclusive",(mode,result))
            self.assertNotIn("comparison",result)
            self.assertNotIn("events",result["reference"])

    def test_roi_excludes_outside_subject_and_retains_original_pts(self):
        self.media["a.mkv"] = source(30,240,mode="duel")
        result = self.run_report(reference=dict(self.ref,roi=[0,.2,1,.42]))
        self.assertEqual(result["status"],"measured",result)
        ref = result["reference"]
        self.assertEqual(ref["clock"]["timeBase"], [1,1000])
        a, b = ref["events"]["peak"]["ticks"]
        self.assertTrue(a < 2500 < b)

    def test_clipped_window_omits_unobserved_events(self):
        result = self.run_report(reference=dict(self.ref,start=.32,end=.66))
        self.assertEqual(result["status"],"measured",result)
        events = result["reference"]["events"]
        self.assertIsNone(events["onset"])
        self.assertIsNone(events["settled"])
        self.assertIsNone(result["reference"]["overshootRatio"])

    def test_rejects_sparse_and_duplicated_pts(self):
        times = np.arange(30)/25
        for index, code in (([0,1,2,2,3], "nonMonotonicPts"), ([0,1,2,3,4,5,6,7,8], "sparsePts")):
            frames = [(i, float(times[i]), sample(times[i], 160, 96)) for i in index]
            with patch.object(reference_motion,"_asset_frames",return_value=(row for row in frames)):
                result = self.run_report(reference=self.ref)
            self.assertEqual(result["reference"]["code"],code)

    def test_transition_rejected_and_original_resolved_by_id(self):
        self.doc["assets"]["a"]["sourceKey"] = "a"*24
        window = SimpleNamespace(left="other",right="mark",start=12,end=18)
        with patch("motionforge.core.cut_color.original",return_value=self.root/"a.mkv") as original, \
                patch("motionforge.schema.temporal.transition_windows",return_value=[window]):
            result = self.run_report(reference=self.ref,target=self.timeline)
        original.assert_called_once()
        self.assertEqual(result["reference"]["clock"]["source"],"linkedOriginal")
        self.assertEqual(result["target"]["code"],"transition")
        self.assertNotIn("comparison",result)

    def test_offline_cut_entry_uses_only_specified_asset(self):
        from motionforge.studio import cut_agent
        with patch("motionforge.__main__.resolve_studio_target",return_value=(self.path,"test",self.root)), \
                patch("motionforge.versions.Library",return_value=SimpleNamespace(trashed=set())), \
                patch("motionforge.versions.task_projects",return_value=[]), \
                patch("motionforge.io.read_spec",return_value=self.doc), \
                patch.object(reference_motion.av, "open", side_effect=lambda *_a, **_k:
                             self.original_open(BytesIO(self.media["a.mkv"]))) as opened:
            result = cut_agent.execute("test",dict(action="referenceMotion",options=dict(reference=self.ref)))
        opened.assert_called_once()
        self.assertEqual(result["status"],"measured")
        self.assertNotIn(str(self.root),json.dumps(result))

    def test_guards_before_media_io(self):
        with patch.object(reference_motion.av, "open", side_effect=AssertionError("unexpected IO")):
            for patch_data in (dict(assetId="path/to/clip"),dict(roi=[0,0,0,1]),dict(roi=[.5,0,.6,1]),
                               dict(roi=[0,0,1,True]),dict(start=-1),dict(end=4.1),dict(end=.1),
                               dict(path="file"),dict(layer="layer:mark")):
                with self.assertRaises(ValueError):
                    reference_motion.report(self.path,self.doc,dict(reference=dict(self.ref,**patch_data)))
            self.doc["meta"]["fps"] = 60
            with self.assertRaisesRegex(ValueError,"120"):
                reference_motion.report(self.path,self.doc,dict(reference=self.ref,target=dict(self.timeline,end=3)))
