from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
import numpy as np
from scipy.io import wavfile
from wsmusic import live_io as io
from wsmusic.live_set import midi_data


class LiveIO(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "test.wav"
        self.samples = np.random.default_rng(4).normal(size=(12000, 2)) * .04
        io.pcm24(self.source, self.samples, 4000)
        self.rows = [{"mute": False, "name": "WSM:X-A", "file": str(self.source)}]

    def test_alignment_and_pcm(self):
        rate, data = wavfile.read(self.source)
        np.testing.assert_allclose(data / 2**31, self.samples, atol=1/2**24)
        raw = np.pad(self.samples, ((431, 133), (0, 0)))
        offset, anchors = io.locate(raw, rate, self.rows, len(self.samples))
        self.assertEqual(offset, 431)
        self.assertEqual(len(anchors), 3)

    def test_bad_audio_rejected(self):
        for bad in [np.zeros_like(self.samples), self.samples[:8888],
                    np.vstack([self.samples[:5600], np.zeros((60, 2)), self.samples[5600:]])]:
            with self.assertRaises(ValueError):
                io.locate(bad, 4000, self.rows, 12000)
        with self.assertRaises(ValueError):
            io.pcm24(self.root / "clip.wav", self.samples * 100, 4000)

    def test_set_boundaries(self):
        row = dict(id=0, name="WSM:X-A", mute=False, midi=False, devices=[],
                   session=[], arrangement=[["A", 0, 6]])
        state = dict(playing=False, path="", tracks=[row], version=[12, 4], patch=17, tempo=120)
        detail = dict(volume=.85, pan=0, arrangement=[[str(self.source), False]])
        client = Mock()
        client.call.side_effect = lambda op, **kw: state if op == "status" else detail
        with patch.object(io, "RUNS", self.root):
            data = io.snapshot(client, "scratch", "WSM:X-")
            self.assertEqual(data["tracks"][0]["sha256"], io.digest(self.source))
            for prefix in ("", "WSM:", "WSM:Other"):
                with self.assertRaises(ValueError):
                    io.snapshot(client, "scratch", prefix)
            detail["arrangement"][0][1] = True
            with self.assertRaises(ValueError):
                io.snapshot(client, "scratch", "WSM:X-")
            self.assertTrue(all(c.args[0] in ("status", "inspect") for c in client.call_args_list))

    def test_midi_replaces_template(self):
        clip = ET.fromstring("<MidiClip><Notes><KeyTracks><KeyTrack/></KeyTracks>"
                             "<PerNoteEventStore><EventLists/></PerNoteEventStore>"
                             "<NoteProbabilityGroups/><NoteIdGenerator><NextId Value='1'/>"
                             "</NoteIdGenerator></Notes></MidiClip>")
        midi_data(clip, [[64, 0, .5, 88, False], [64, 1, 1, 51, False]])
        self.assertEqual(len(clip.findall(".//KeyTrack")), 1)
        self.assertEqual([e.get("Velocity") for e in clip.iter("MidiNoteEvent")], ["88", "51"])
