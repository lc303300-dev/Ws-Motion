"""Audio-only preview encoding on synthetic pulses, never publishing a movie or changing a project."""

import json
import tempfile
import unittest
import wave
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from motionforge.export import audio_trial
from motionforge.export.audio_mix import RATE, apply_mix_gain
from motionforge.schema import Project
from motionforge.studio.cut_edits import compile_edits
from tests.test_mix_delivery_edits import fixture


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))).resolve()
        self.path = self.root / "spec.json"
        self.doc = fixture()
        self.doc["audio"]["tracks"] = [dict(id=name, group="BGM",assetId="bed",dur=2) for name in ("a","b")]
        self.doc["audio"]["tracks"].append(dict(id="inactive",group="SFX",assetId="voice",dur=2,enabled=False))
        self.project = Project.model_validate(self.doc)
        signal = np.zeros((2*RATE,2),dtype="<i2")
        signal[6000:6100] = 19660
        with wave.open(str(self.root/"bed.wav"),"wb") as f:
            f.setparams((2,2,RATE,0,"NONE",""))
            f.writeframes(signal.tobytes())

    def trial(self, **options):
        before = deepcopy(self.project)
        result = audio_trial.report(self.path,self.project,options)
        self.assertFalse(result["applied"])
        self.assertEqual(self.project,before)
        self.assertEqual([p.name for p in self.root.iterdir()],["bed.wav"])
        json.dumps(result,allow_nan=False)
        return result["variants"]

    def test_version_recommendations_isolate_float_and_aac(self):
        variants = [dict(name="quiet",tracks=["a"]),dict(name="sum",mixGainDb=-.5),dict(name="empty",tracks=[])]
        quiet, hot, absent = self.trial(bgmVariants=variants)
        self.assertEqual(quiet["status"],"withinTarget")
        self.assertNotIn("after",quiet)
        self.assertEqual(absent["status"],"noTrack")
        self.assertEqual(hot["status"],"suggested")
        self.assertNotIn("sets",hot)
        self.assertGreater(hot["before"]["floatMix"]["truePeakDbtp"],1)
        self.assertGreater(hot["before"]["aac"]["truePeakDbtp"],1)
        self.assertLessEqual(hot["after"]["floatMix"]["truePeakDbtp"],-1)
        self.assertLessEqual(hot["after"]["aac"]["truePeakDbtp"],-1)
        self.assertAlmostEqual(hot["suggestedMixGainDb"],-.5-hot["reductionDb"])
        revised = dict(variants[1],mixGainDb=hot["suggestedMixGainDb"])
        a, b = self.trial(bgmVariants=[revised,variants[0]])
        self.assertEqual(a["status"],"withinTarget")
        self.assertEqual(a["before"],hot["after"])
        self.assertEqual(b,quiet)

    def test_sets_apply_through_normal_edit_transaction_and_window_scope(self):
        row, = self.trial()
        self.assertEqual(set(row["sets"]),{"audio:a","audio:b"})
        edits = [dict(op="set",target=key,values=value) for key,value in row["sets"].items()]
        edited, ops, touched, _ = compile_edits(self.doc,edits)
        self.assertEqual(len(ops),1)
        self.assertEqual(set(touched),set(row["sets"]))
        trial = audio_trial.report(self.path,Project.model_validate(edited),{})["variants"][0]
        self.assertEqual(trial["before"],row["after"])
        quiet, = self.trial(firstFrame=30,lastFrame=59)
        self.assertEqual(quiet["status"],"silent")
        hot, = self.trial(firstFrame=0,lastFrame=14)
        self.assertEqual(hot["status"],"suggested")
        self.assertNotIn("sets",hot)

    def test_maximum_never_exceeded_and_no_suggestion_if_unresolved(self):
        limited, = self.trial(maxReductionDb=.5)
        self.assertEqual((limited["status"],limited["reductionDb"],limited["attempts"]),("limited",.5,1))
        self.assertNotIn("suggestedMixGainDb",limited)
        self.assertNotIn("sets",limited)
        measured, = self.trial(maxReductionDb=0)
        self.assertEqual(measured["attempts"],0)
        self.assertNotIn("after",measured)
        stuck = {key:dict(status="measured",truePeakDbtp=.5) for key in ("floatMix","aac")}
        with patch.object(audio_trial,"_measure",return_value=stuck) as measure:
            result, = self.trial()
        self.assertEqual(measure.call_count,3)
        self.assertEqual(result["status"],"unresolved")
        self.assertNotIn("suggestedMixGainDb",result)
        self.assertAlmostEqual(measure.call_args_list[2].args[0].audio.tracks[0].gainDb,-result["reductionDb"])

    def test_failed_version_does_not_leak_temp_files_or_hide_other_results(self):
        real = audio_trial._encode
        calls = 0

        def encode(*args):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("no trial encoder")
            return real(*args)

        with patch.object(audio_trial,"_encode",side_effect=encode):
            a,b = self.trial(bgmVariants=[dict(name="a"),dict(name="b",tracks=["b"])])
        self.assertEqual((a["status"],b["status"]),("failed","withinTarget"))

    def test_option_guards_and_no_positive_gain(self):
        for value in (1.,-60.1,float("nan"),True):
            with self.assertRaises(ValueError):
                apply_mix_gain(self.project,value)
        revised = apply_mix_gain(self.project,-3)
        self.assertEqual([t.gainDb for t in revised.audio.tracks],[-3,-3,0])
        for options in (dict(targetDbtp=2),dict(firstFrame=1),dict(maxReductionDb=-1),dict(bgmVariants=[]),
                        dict(bgmVariants=[dict(name="X",tracks=[dict(src="../outside.wav")])]),
                        dict(bgmVariants=[dict(name="X",mixGainDb=1)]), dict(filename="readonly.mp4")):
            with self.assertRaises(ValueError):
                self.trial(**options)

    def test_offline_entry_checks_fingerprint(self):
        from motionforge.studio import cut_agent
        from motionforge.studio.review import fingerprint
        request = dict(action="mixTrial",fingerprint=fingerprint(self.doc),options=dict(maxReductionDb=0))
        with patch("motionforge.__main__.resolve_studio_target",return_value=(self.path,"test",self.root)), \
                patch("motionforge.versions.Library",return_value=SimpleNamespace(trashed=set())), \
                patch("motionforge.versions.task_projects",return_value=[]), \
                patch("motionforge.io.read_spec",return_value=self.doc):
            result = cut_agent.execute("test",request)
            self.assertEqual(result["variants"][0]["attempts"],0)
            with self.assertRaisesRegex(ValueError,"最新版本"):
                cut_agent.execute("test",dict(request,fingerprint="stale"))
