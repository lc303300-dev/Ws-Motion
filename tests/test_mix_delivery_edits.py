"""Sample-level checks for local envelopes, dialogue ducking and linked varispeed."""
import tempfile
import unittest
import wave
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import numpy as np

from motionforge.core.animation import source_time
from motionforge.export import audio_mix, audio_sync
from motionforge.schema import Project
from motionforge.studio.cut_edits import compile_edits


RATE = audio_mix.RATE


def fixture():
    size = dict(width=32, height=32)
    layer = dict(id="camera", type="video", assetId="v", mediaStart=.4, out=1.2, **{"in":.2})
    return dict(schemaVersion="1.0", meta=dict(designCanvas=size, renderCanvas=size, fps=30, duration=2),
                assets=dict(v=dict(type="video", src="not-read.mp4", duration=5),
                            bed=dict(type="audio", src="bed.wav", duration=2),
                            voice=dict(type="audio", src="voice.wav", duration=3)),
                compositions=dict(main=dict(**size, duration=2, layers=[layer])),
                audio=dict(tracks=[dict(id="bed", group="BGM", assetId="bed", start=0, dur=2,
                                        gainDb=-2, gainEnvelope=[dict(t=.1,db=-1), dict(t=1.5,db=-8)],
                                        fadeIn=.25, fadeOut=.35),
                                   dict(id="voice", group="SFX", assetId="voice", start=.2, dur=1,
                                        mediaStart=.1)]))


class MixEditTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))).resolve()
        self.doc = fixture()
        self.write("bed", np.full(2*RATE, 8192))
        self.link = dict(op="syncAudio", target="audio:voice", layer="layer:camera")
        self.duck = dict(op="duckAudio", target="audio:bed", voices=["audio:voice"], depthDb=9,
                         attack=.12, release=.2, hold=.1)

    def write(self, name, data, rate=RATE):
        with wave.open(str(self.root / (name+".wav")), "wb") as f:
            f.setparams((2, 2, rate, 0, "NONE", ""))
            f.writeframes(np.column_stack((data,-data)).astype("<i2").tobytes())

    def decode(self, project, i, start=0., end=2.):
        return audio_mix.decode_window(project, project.audio.tracks[i], self.root, start, end, rate=RATE)

    def test_duck_keeps_hand_drawn_curve_and_reads_opposite_phase_speech(self):
        signal = np.zeros(3*RATE)
        signal[int(.3*RATE):int(.5*RATE)] = 15000
        signal[int(.6*RATE):int(.7*RATE)] = 12000
        self.write("voice", signal)
        before = deepcopy(self.doc)
        doc, _, touched, _ = compile_edits(self.doc, [self.duck], root=self.root)
        self.assertEqual(touched, ["audio:bed"])
        self.assertEqual(self.doc, before)
        tr = doc["audio"]["tracks"][0]
        self.assertEqual(tr["gainEnvelope"], self.doc["audio"]["tracks"][0]["gainEnvelope"])
        project = Project.model_validate(doc)
        track = project.audio.tracks[0]
        self.assertEqual(audio_mix.envelope_db(track.duckEnvelope, .55), -9.)
        self.assertEqual(audio_mix.envelope_db(track.duckEnvelope, .65), -9.)
        self.assertEqual(audio_mix.envelope_db(track.duckEnvelope, 1.3), 0.)
        full = self.decode(project, 0)
        for index in (1221, 19033, 28000, 45217, 70581, 85012):
            gain = audio_mix.gain_at(track, index/RATE)
            np.testing.assert_allclose(full[index], [.25*gain, -.25*gain], atol=1e-6)
        window = self.decode(project, 0, .122, 1.89)
        np.testing.assert_allclose(window, full[round(.122*RATE):round(1.89*RATE)], atol=1e-6)

    def test_no_dialogue_and_invalid_targets(self):
        self.write("voice", np.zeros(3*RATE))
        doc, ops, touched, _ = compile_edits(self.doc, [self.duck], root=self.root)
        self.assertEqual((doc, ops, touched), (self.doc, [], []))
        for kwargs in (dict(voices=[]), dict(voices=["audio:bed"]), dict(voices=["voice"]),
                       dict(target={"track":"music"}), dict(depthDb=-10), dict(release=0)):
            with self.assertRaises(ValueError):
                compile_edits(self.doc, [{**self.duck, **kwargs}], root=self.root)

    def test_trim_split_and_large_gain_curves_use_original_clip_time(self):
        self.doc["audio"]["tracks"][0]["duckEnvelope"] = [dict(t=i/500,db=-2*(i%2)) for i in range(1001)]
        project = Project.model_validate(self.doc)
        full = self.decode(project, 0)
        self.assertFalse(list(self.root.glob(".mix-*")))
        edited, _, _, _ = compile_edits(self.doc, [dict(op="trim", target="audio:bed", start=.5, end=1.5)])
        excerpt = self.decode(Project.model_validate(edited), 0, .5, 1.5)
        np.testing.assert_allclose(excerpt, full[RATE//2:RATE*3//2], atol=1e-6)
        edited, _, _, _ = compile_edits(self.doc, [dict(op="split", target="audio:bed", at=1, id="part")])
        second = self.decode(Project.model_validate(edited), 1, 1, 2)
        np.testing.assert_allclose(second, full[RATE:], atol=1e-6)

    def test_sync_constant_ramp_and_range_with_known_impulses(self):
        expected = np.array([240, 8966, 23993, 24000+90, 30111, 47210])
        for spec in (dict(rate=1.5), dict(points=[[0,.5],[.5,1.9],[1,.8]]), dict(rate=1.234567)):
            edits = [self.link, dict(op="speed", target="layer:camera", lock=True, **spec)]
            doc, *_ = compile_edits(self.doc, edits)
            self.assertEqual(doc["audio"]["tracks"][0], self.doc["audio"]["tracks"][0])
            project = Project.model_validate(doc)
            layer = project.compositions["main"].layers[0]
            source = np.zeros(3*RATE)
            for point in expected:
                where = source_time(layer, .2+point/RATE, 5, 30) - .4 + .1
                center = round(where*RATE)
                source[center-9:center+10] = 20000*np.exp(-(np.arange(-9,10)/3)**2)
            self.write("voice", source)
            full = self.decode(project, 1, .2, 1.2)
            errors = [int(np.argmax(np.abs(full[n-25:n+26,0])))-25 for n in expected]
            self.assertLessEqual(max(map(abs,errors)), 2, (spec, errors))
            self.assertGreater(np.abs(full[expected,0]).min(), .34)
            window = self.decode(project, 1, .35778, 1.19991)
            np.testing.assert_allclose(window, full[round(.35778*RATE)-9600:round(1.19991*RATE)-9600],
                                       atol=1e-6)
            self.assertFalse(list(self.root.glob(".sync-*")))

    def test_explicit_link_only_and_unlock(self):
        speed = dict(op="speed", target="layer:camera", rate=2)
        plain, *_ = compile_edits(self.doc, [speed])
        self.assertEqual(plain["audio"], self.doc["audio"])
        linked, _, touched, _ = compile_edits(self.doc, [self.link, speed])
        self.assertEqual(set(touched), {"audio:voice", "layer:camera"})
        self.assertEqual(linked["audio"]["tracks"][1]["dur"], .5)
        detached, *_ = compile_edits(linked, [{**self.link, "layer":None}, {**speed, "rate":1}])
        self.assertNotIn("syncLayerId", detached["audio"]["tracks"][1])
        self.assertEqual(detached["audio"]["tracks"][1]["dur"], .5)
        for change in (dict(target="audio:bed"), dict(layer="layer:missing")):
            with self.assertRaises(ValueError):
                compile_edits(self.doc, [{**self.link, **change}])

    def test_curve_window_44100_preserves_trim_fades_and_automation(self):
        self.write("voice", np.full(3*44100, 8192), 44100)
        values = dict(fadeIn=.3, fadeOut=.4, gainEnvelope=[dict(t=0,db=-6),dict(t=.6,db=-1)],
                      duckEnvelope=[dict(t=.35,db=0),dict(t=.45,db=-9),dict(t=.55,db=0)])
        edits = [self.link, dict(op="set", target="audio:voice", values=values),
                 dict(op="speed", target="layer:camera", points=[[0,.5],[.5,1.9],[1,.8]])]
        doc, *_ = compile_edits(self.doc, edits)
        project = Project.model_validate(doc)
        full = self.decode(project, 1, .2, 1.2)
        part = self.decode(project, 1, .32, 1.03)
        np.testing.assert_allclose(part, full[round(.12*RATE):round(.83*RATE)], atol=1e-6)
        for n in (7011, 19003, 27894, 36788):
            gain = audio_mix.gain_at(project.audio.tracks[1], n/RATE)
            np.testing.assert_allclose(full[n], [.25*gain, -.25*gain], atol=1e-5)

    def test_linked_curve_trim_both_orders_and_conflicts(self):
        speed = dict(op="speed", target="layer:camera", points=[[0,.5],[.5,1.5],[1,1.]])
        picture = dict(op="trim", target="layer:camera", start=.4, end=1.)
        sound = dict(picture, target="audio:voice")
        expected = None
        for trims in ([picture], [sound,picture], [picture,sound],
                      [dict(op="left", target=["audio:voice", "layer:camera"], at=.4),
                       dict(op="right", target="layer:camera", at=1.), dict(op="right", target="audio:voice", at=1.)]):
            doc, *_ = compile_edits(self.doc, [self.link,speed,*trims])
            track = doc["audio"]["tracks"][1]
            self.assertEqual(track["start"], .4)
            self.assertEqual(track["dur"], .6)
            self.assertAlmostEqual(track["mediaStart"], .24, places=7)
            self.assertEqual(track, expected or track)
            expected = track
        with self.assertRaisesRegex(ValueError, "冲突"):
            compile_edits(self.doc, [self.link, speed, sound, dict(picture, start=.5)])
        with self.assertRaisesRegex(ValueError, "解除绑定"):
            compile_edits(self.doc, [self.link, dict(op="split", target="layer:camera", at=.6)])

    def test_roll_tracks_both_source_offsets(self):
        layers = self.doc["compositions"]["main"]["layers"]
        layers.append({**layers[0], "id":"next", "in":1.2, "out":1.9, "playbackRate":2})
        self.doc["audio"]["tracks"].append(dict(id="next", group="SFX", assetId="voice",
                                                     start=1.2, dur=.7, mediaStart=.3))
        edits = [self.link, dict(self.link, target="audio:next", layer="layer:next"),
                 dict(op="roll", target="layer:camera", at=1.1)]
        doc, *_ = compile_edits(self.doc, edits)
        first, second = doc["audio"]["tracks"][1:]
        self.assertEqual((first["start"],first["dur"],first["mediaStart"]), (.2,.9,.1))
        self.assertEqual((second["start"],second["dur"],second["mediaStart"]), (1.1,.8,.1))

    def test_invalid_envelopes_and_unsupported_sync_fail_explicitly(self):
        for values in (dict(gainEnvelope=[dict(t=.4, db=0),dict(t=.4, db=1)]),
                       dict(duckEnvelope=[dict(t=0, db=1)]), dict(gainEnvelope=[dict(t=2.1, db=0)])):
            with self.assertRaises(ValueError):
                compile_edits(self.doc, [dict(op="set", target="audio:bed", values=values)])
        for values in (dict(loop=True), dict(playbackRate=-1), dict(playbackRate=0), dict(playbackRate=4),
                       dict(mediaStart=0, timeRemap=dict(k=[dict(t=.2, v=.3),dict(t=1.2, v=.1)])),
                       dict(mediaStart=0, timeRemap=dict(k=[dict(t=.2,v=0,ease="hold"),dict(t=1.2,v=1)]))):
            with self.assertRaisesRegex(ValueError, "同期声"):
                compile_edits(self.doc, [self.link, dict(op="set", target="layer:camera", values=values)])

    def test_cancel_cleans_remapped_pcm(self):
        self.write("voice", np.zeros(3*RATE))
        doc, *_ = compile_edits(self.doc, [self.link, dict(op="speed", target="layer:camera", rate=1.1234567)])
        with patch.object(audio_sync, "_write", side_effect=RuntimeError("cancel")), self.assertRaisesRegex(RuntimeError, "cancel"):
            self.decode(Project.model_validate(doc), 1)
        self.assertFalse(list(self.root.glob(".sync-*")))

    def test_shorter_replacement_cannot_silently_pad_bound_sound(self):
        self.write("voice", np.zeros(RATE//2))
        edits = [self.link, dict(op="speed", target="layer:camera", rate=1.5, lock=True)]
        doc, *_ = compile_edits(self.doc, edits)
        with self.assertRaisesRegex(ValueError, "同期声音源时长不足"):
            self.decode(Project.model_validate(doc), 1)
        self.assertFalse(list(self.root.glob(".sync-*")))
