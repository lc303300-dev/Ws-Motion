"""Local dry/wet, window, handoff, and audio-only preview checks with non-musical test tones."""

import tempfile
import unittest
import wave
from copy import deepcopy
from pathlib import Path

import numpy as np

from motionforge.export import audio_mix
from motionforge.export.archives import SourceFiles
from motionforge.export.compatibility import unsupported
from motionforge.schema import Project
from motionforge.studio import audio_window
from motionforge.studio.cut_edits import compile_edits
from motionforge.studio.music_variants import MusicVariant, music_variants
from tests.test_mix_delivery_edits import fixture


RATE = audio_mix.RATE


class BandTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))).resolve()
        self.doc = fixture()
        self.duck = dict(op="duckAudio", target="audio:bed", voices=["audio:voice"], depthDb=12,
                         bandHz=[500,2500], attack=.08, release=.15, hold=.1)
        t = np.arange(2*RATE)/RATE
        left, right = (np.sin(2*np.pi*f*t) for f in (1000,6000))
        self.write("bed", left, right)
        pulse = left * ((t >= .3) & (t < .55))
        self.write("voice", pulse, -pulse)

    def write(self, name, left, right):
        with wave.open(str(self.root/(name+".wav")), "wb") as f:
            f.setparams((2,2,RATE,0,"NONE",""))
            f.writeframes(np.rint(12000*np.column_stack((left,right))).astype("<i2").tobytes())

    def decode(self, project, start=0, end=2, i=0):
        return audio_mix.decode_window(project, project.audio.tracks[i], self.root, start, end, rate=RATE)

    def test_only_selected_band_and_window_changes(self):
        before = deepcopy(self.doc)
        dry = self.decode(Project.model_validate(self.doc))
        edited, _, changed, _ = compile_edits(self.doc,[self.duck],root=self.root)
        self.assertEqual(self.doc,before)
        self.assertEqual(changed,["audio:bed"])
        self.assertNotIn("duckEnvelope",edited["audio"]["tracks"][0])
        project = Project.model_validate(edited)
        wet = self.decode(project)
        np.testing.assert_array_equal(dry[:12000],wet[:12000])
        np.testing.assert_array_equal(dry[RATE:],wet[RATE:])
        focus = slice(int(.43*RATE),int(.63*RATE))
        np.testing.assert_allclose(wet[focus,0], dry[focus,0]*10**(-12/20), atol=2e-5)
        np.testing.assert_allclose(wet[focus,1], dry[focus,1], atol=2e-5)
        np.testing.assert_allclose(self.decode(project,.34,.83),wet[round(.34*RATE):round(.83*RATE)],atol=1e-6)
        cleared, *_ = compile_edits(edited,[dict(op="set",target="audio:bed",values=dict(bandDuck=None))])
        np.testing.assert_array_equal(self.decode(Project.model_validate(cleared)),dry)

    def test_auto_uses_selected_stereo_voice_and_preserves_user_curves(self):
        self.doc["audio"]["tracks"][0]["duckEnvelope"] = [dict(t=.8,db=-2)]
        doc, *_ = compile_edits(self.doc,[dict(self.duck,bandHz="auto")],root=self.root)
        track = doc["audio"]["tracks"][0]
        band = track["bandDuck"]
        self.assertLess(band["lowHz"], 1000)
        self.assertGreater(band["highHz"],1000)
        self.assertLess(band["highHz"],2000)
        for field in ("gainEnvelope","duckEnvelope"):
            self.assertEqual(track[field],self.doc["audio"]["tracks"][0][field])
        trimmed, *_ = compile_edits(doc,[dict(op="trim",target="audio:bed",start=.5,end=1.5)])
        self.assertEqual(trimmed["audio"]["tracks"][0]["bandDuck"]["envelope"][0],dict(t=0,db=-12.))
        self.write("voice", np.zeros(2*RATE), np.zeros(2*RATE))
        silent,ops,*_ = compile_edits(self.doc,[dict(self.duck,bandHz="auto")],root=self.root)
        self.assertEqual((silent,ops),(self.doc,[]))

    def test_processed_preview_and_exchange_routes(self):
        doc, *_ = compile_edits(self.doc,[self.duck],root=self.root)
        project = Project.model_validate(doc)
        token = audio_window.media_token("bed.wav",audio_window.file_stamp(self.root/"bed.wav"))
        wav = audio_window.synchronized(project,self.root,"bed",token,0)
        np.testing.assert_array_equal(np.frombuffer(wav,dtype="<f4",offset=44).reshape(-1,2),self.decode(project))
        for route in ("ae","premiere","jianying"):
            self.assertTrue(unsupported(project,route))
        variant = MusicVariant(name="test",tracks=[dict(src="bed.wav",bandDuck=doc["audio"]["tracks"][0]["bandDuck"])])
        _, mix = music_variants(project,self.root,SourceFiles(),"demo",[variant],None)[0]
        self.assertEqual(mix.audio.tracks[-1].bandDuck,project.audio.tracks[0].bandDuck)

    def test_synced_band_window_uses_filter_guards(self):
        t = np.arange(3*RATE)/RATE
        self.write("voice",np.sin(2*np.pi*1000*t),np.sin(2*np.pi*6000*t))
        band = dict(lowHz=600,highHz=2300,envelope=[dict(t=0,db=-6),dict(t=.95,db=-9)])
        ops = [dict(op="syncAudio", target="audio:voice", layer="layer:camera"),
               dict(op="set",target="audio:voice",values=dict(bandDuck=band)),
               dict(op="speed",target="layer:camera",points=[[0,.8],[.4,1.4],[1,.7]])]
        project = Project.model_validate(compile_edits(self.doc,ops)[0])
        full = self.decode(project,.2,1.2,1)
        part = self.decode(project,.32,.98,1)
        np.testing.assert_allclose(part,full[round(.12*RATE):round(.78*RATE)],atol=2e-6)

    def test_invalid_band_rejected_before_decode(self):
        for band in ([0,3000], [600,700], [8000,500], [600,13000], True, "yes", [False,1000], None):
            with self.assertRaises(ValueError):
                compile_edits(self.doc,[dict(self.duck,bandHz=band)],root=self.root)
        for point in (dict(t=0,db=2), dict(t=3,db=-4)):
            with self.assertRaises(ValueError):
                compile_edits(self.doc,[dict(op="set",target="audio:bed",values=dict(
                    bandDuck=dict(lowHz=600,highHz=3000,envelope=[point])))])
