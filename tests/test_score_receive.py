import hashlib
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from motionforge.importers.score import receive
from motionforge.io import atomic_json
from motionforge.schema.project import read_spec
from motionforge.studio.state import Conflict


class FileMusic(unittest.TestCase):
    def setUp(self):
        cache = Path("tasks/_cache")
        cache.mkdir(parents=True, exist_ok=True)
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=cache)))
        self.pkg = root / "版本 一"
        self.pkg.mkdir()
        self.wav = self.pkg / "主 版.wav"
        self.spec = root / "样例 项目" / "spec.json"
        self.doc = read_spec(Path("tasks/_template/project/spec.json"))
        self.doc["assets"] = {"sfx": {"type": "audio", "src": "effect.wav"}}
        self.effect = dict(id="fx", group="SFX", assetId="sfx", dur=.01, gainDb=-3)
        self.doc["audio"] = {"tracks": [self.effect]}
        atomic_json(self.spec, self.doc)
        self.wav_data()
        (self.spec.parent / "effect.wav").write_bytes(self.wav.read_bytes())
        self.manifest()

    def wav_data(self, value=20):
        with wave.open(str(self.wav), "wb") as f:
            f.setparams((2, 3, 48000, 0, "NONE", ""))
            f.writeframes(bytes([0,0,value])*2*480)

    def manifest(self, **changes):
        row = dict(path=self.wav.name, role="master", sha256=hashlib.sha256(self.wav.read_bytes()).hexdigest())
        atomic_json(self.pkg / "manifest.json", dict(version=1, sample_rate=48000,
                                                   duration_samples=480, files=[dict(row, **changes)]))

    def reject(self):
        raw = self.spec.read_bytes()
        with self.assertRaises((ValueError, OSError)):
            receive(self.pkg, self.spec)
        self.assertEqual(raw, self.spec.read_bytes())
        self.assertFalse(list(self.spec.parent.glob("assets/score/*.wav")))

    def test_double_receive_and_revision(self):
        self.assertTrue(receive(self.pkg, self.spec)["changed"])
        self.assertFalse(receive(self.pkg, self.spec)["changed"])
        self.wav_data(29)
        self.manifest()
        self.assertTrue(receive(self.pkg, self.spec)["changed"])
        doc = read_spec(self.spec)
        self.assertEqual(len(doc["audio"]["tracks"]), 2)
        self.assertEqual(doc["audio"]["tracks"][0], self.effect)
        self.assertEqual(doc["audio"]["tracks"][1]["group"], "BGM")
        self.assertEqual(len(doc["assets"]), 2)

    def test_missing_and_corrupt(self):
        self.wav.unlink()
        self.reject()
        self.wav.write_bytes(b"bad")
        self.reject()
        self.manifest()
        self.reject()
        self.wav_data()
        self.wav.write_bytes(self.wav.read_bytes()[:-18])
        self.manifest()
        self.reject()

    def test_path_escape(self):
        for path in ("../outside.wav", "C:/outside.wav", "a/../b.wav"):
            self.manifest(path=path)
            self.reject()

    def test_conflicts(self):
        for track in [dict(self.effect,id="score-bgm"),dict(self.effect,group="BGM")]:
            self.doc["audio"]["tracks"]=[track]
            atomic_json(self.spec,self.doc)
            self.reject()

    def test_commit_failure(self):
        with patch("motionforge.importers.score.ProjectStore.edit",side_effect=Conflict("changed")):
            self.reject()

    def test_destination_collision(self):
        target=self.spec.parent/"assets/score"/(hashlib.sha256(self.wav.read_bytes()).hexdigest()+".wav")
        target.parent.mkdir(parents=True)
        target.write_bytes(b"untouched")
        raw=self.spec.read_bytes()
        with self.assertRaises(ValueError):
            receive(self.pkg,self.spec)
        self.assertEqual(target.read_bytes(),b"untouched")
        self.assertEqual(raw,self.spec.read_bytes())

    def test_cues_opt_in(self):
        with self.assertRaises(ValueError):
            receive(self.pkg,self.spec,with_cues=True)
        self.assertNotIn("cues",receive(self.pkg,self.spec))
