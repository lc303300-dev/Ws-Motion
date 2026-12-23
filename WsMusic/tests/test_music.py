import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from fractions import Fraction
import numpy as np
import mido
from wsmusic import build, audio
from wsmusic.score import read, save, Clock, cues, picture, midi
from wsmusic.handoff import receive

EX = Path(__file__).resolve().parents[1] / "examples/atrium"


class Music(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "乐谱 副本"
        self.root.mkdir()
        self.b = read(EX / "brief.json")
        self.s = read(EX / "release-full.json")
        self.palette = read(EX / "release.json")

    def test_picture(self):
        self.assertEqual(self.b, picture(read(EX / "picture.json"), 96))
        marks = cues(self.b, self.s)
        self.assertEqual(
            [0, 480000, 960000, 1344000], [x["sample"] for x in marks if x["source"] == "picture"]
        )
        self.assertEqual(12, len([x for x in marks if x["role"] == "downbeat"]))
        self.assertEqual(1344000, Clock(self.b, self.s)(44.8))

    def test_ntsc_tempo_meter(self):
        self.b.update(fps=[30000, 1001], anchors=[{"role": "odd", "frame": 343}])
        self.s.update(
            tempo=[[0, 120], [4, 80], [6, 100]], meter=[[0, 4, 4], [4, 3, 8]], sections=[[0, "A"]]
        )
        clock = Clock(self.b, self.s)
        self.assertEqual(clock(7), 196800)
        events = cues(self.b, self.s)
        self.assertIn(5.5, [r["beat"] for r in events if r["role"] == "downbeat"])
        self.assertEqual(
            [r["sample"] for r in events if r["source"] == "picture"],
            [round(Fraction(343 * 48000 * 1001, 30000))],
        )
        midi(self.root, self.s, self.palette, 48)
        song = mido.MidiFile(self.root / "ensemble.mid")
        self.assertEqual(
            [m.tempo for m in song.tracks[0] if m.type == "set_tempo"], [500000, 750000, 600000]
        )
        self.assertEqual(8, len(song.tracks))

    def test_audio_cache_return_failure(self):
        b = read(EX / "pilot-brief.json")
        s = read(EX / "pilot.json")
        save(self.root / "brief.json", b)

        def publish(name):
            save(self.root / "edit.json", s)
            return build.render(
                self.root, self.root / name, "B", "full", self.root / "edit.json", EX / "template.json"
            )

        original = publish("一")
        repeat = publish("二")
        self.assertFalse(original["cache_hits"])
        self.assertEqual(repeat["cache_hits"], ["keys"])
        key = build.digest(self.root / "一/master.wav")
        self.assertEqual(key, build.digest(self.root / "二/master.wav"))
        s["tracks"][0]["notes"][0][2] += 5
        self.assertFalse(publish("三")["cache_hits"])
        self.assertNotEqual(key, build.digest(self.root / "三/master.wav"))
        with patch.object(audio, "mp3", side_effect=ValueError("encode error")):
            with self.assertRaises(ValueError):
                publish("失败")
        self.assertFalse((self.root / "失败").exists())
        self.assertEqual(key, build.digest(self.root / "一/master.wav"))
        receive(self.root / "一", self.root / "一/master.wav", self.root / "回传", "offline")
        self.assertEqual(key, build.digest(self.root / "回传/master.wav"))
        (self.root / "二/master.wav").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            build.check(self.root / "二")
        with self.assertRaises(FileExistsError):
            publish("一")

    def test_missing_and_invalid(self):
        save(self.root / "brief.json", self.b)
        with self.assertRaisesRegex(ValueError, "--score"):
            build.render(self.root, self.root / "new", "B", "full")
        for value in (np.nan, 1.0, np.inf):
            with self.assertRaises(ValueError):
                audio.write(self.root / "bad.wav", np.array([[value, 0]]), 48000)

    def test_cache_keys(self):
        s = read(EX / "pilot.json")
        b = read(EX / "pilot-brief.json")

        def run():
            return build.mixdown(b, s, self.palette, self.root)[1]

        self.assertFalse(run())
        self.assertTrue(run())
        s["tracks"][0]["cc"][0][2] = 0
        self.assertFalse(run())
        s["tempo"][0][1] = 98
        self.assertFalse(run())
        s["seed"] += 1
        self.assertFalse(run())
        self.palette["keys"]["send"] += 0.01
        self.assertFalse(run())
        for wav in self.root.glob("*.wav"):
            wav.write_bytes(b"broken cache")
        self.assertFalse(run())
