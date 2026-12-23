import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import numpy as np
from scipy.io import wavfile
from wsmusic import production, sampler, live
from wsmusic.build import digest
from wsmusic.score import read, save

E = Path(__file__).resolve().parents[1] / "examples/atrium"


class Delivery(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = self.root / "jobs.json"
        for dest, src in [("brief", "pilot-brief"), ("score", "pilot"), ("template", "template")]:
            save(self.root / (dest + ".json"), read(E / (src + ".json")))
        self.job = dict(id="one", brief="brief.json", score="score.json")
        self.conf = dict(version=1, template="template.json", versions=[self.job])
        save(self.plan, self.conf)

    def test_preflight_and_batch_rollback(self):
        out = self.root / "delivery"
        self.conf["versions"].append(dict(self.job, id="ONE"))
        save(self.plan, self.conf)
        with self.assertRaises(ValueError):
            production.produce(self.plan, out)
        self.conf["versions"][1]["id"] = "two"
        save(self.plan, self.conf)
        with (
            patch.object(
                production,
                "render",
                side_effect=[
                    dict(
                        seconds=1,
                        cache_hits=[],
                        integrated_lufs=-17,
                        true_peak_dbtp=-2,
                        decoded_samples=480000,
                    ),
                    ValueError("second item"),
                ],
            ),
            patch.object(production, "digest", return_value="unused"),
        ):
            with self.assertRaisesRegex(ValueError, "second item"):
                production.produce(self.plan, out)
        self.assertFalse(out.exists())
        out.mkdir()
        with self.assertRaises(FileExistsError):
            production.produce(self.plan, out)

    def test_invalid_paths(self):
        self.job["id"] = "../one"
        save(self.plan, self.conf)
        with self.assertRaises(ValueError):
            production.prepare(self.plan)
        self.job.update(id="test", score=str((E / "pilot.json").resolve()))
        save(self.plan, self.conf)
        with self.assertRaises(ValueError):
            production.prepare(self.plan)

    def test_sample_checksum_and_layers(self):
        file = self.root / "note.wav"
        t = np.arange(44100) / 44100
        wavfile.write(file, 44100, (np.sin(t * 2 * np.pi * 440) * 23000).astype("int16"))
        row = dict(file=file.name, voice="piano", root=69, layer=1, sha256=digest(file))
        save(self.root / "bank.json", dict(samples=[row, dict(row, layer=3)]))
        track = {"notes": [[0, 1, 69, 44], [1, 1, 81, 100]]}
        with patch.dict(os.environ, WSMUSIC_BANK=str(self.root)):
            bank = sampler.Sampler(dict(sample="piano"), track)
            self.assertEqual(bank.choices[69, 44][0]["layer"], 1)
            self.assertEqual(bank.choices[81, 100][0]["layer"], 3)
            signal = bank.sample(81, 100, 0.35, 24000, 48000)
            self.assertEqual(signal.shape, (24000, 2))
            self.assertAlmostEqual(2 * np.argmax(abs(np.fft.rfft(signal[:, 0]))), 880, delta=2)
            file.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "checksum"):
                sampler.Sampler(dict(sample="piano"), track)

    def test_osc_readback_and_target(self):
        expected = [[57, 0.25, 1.5, 80, False]]
        self.assertEqual(live.compare_notes(expected, expected)["notes"], 1)
        with self.assertRaises(ValueError):
            live.compare_notes(expected, [[57, 0.25, 1.5, 79, False]])
        with self.assertRaises(ValueError):
            live.compare_notes(expected, [[57, 0.28, 1.5, 80, False]])
        with self.assertRaises(ValueError):
            live.target_value(str(self.plan))

    def test_no_overdub(self):
        class Client:
            def call(self, op, **kwargs):
                if op != "status":
                    raise AssertionError("attempted a write")
                return dict(
                    protocol=2,
                    version=[12, 4],
                    playing=False,
                    tracks=[dict(name="keys", session=[0], arrangement=[])],
                )

        with self.assertRaises(ValueError):
            live.apply_plan(Client(), "scratch", {}, {})

    def test_mapping_single_audible_source(self):
        with patch.object(live, "check"), patch.object(Path, "resolve", lambda p, **kw: p):
            plan = live.make_plan(self.root, "hybrid", {"keys": {"active": True}})
            self.assertEqual([t["mute"] for t in plan["parts"]], [False, True])
            muted = live.make_plan(self.root)
            self.assertEqual([t["mute"] for t in muted["parts"]], [True, False])
