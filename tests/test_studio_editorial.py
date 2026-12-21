import hashlib
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from motionforge.io import atomic_json
from motionforge.schema import read_spec
from motionforge.studio import editorial, source_library
from motionforge.studio.state import ProjectStore
from motionforge.versions import delivery_for


class EditorialTests(unittest.TestCase):
    def setUp(self):
        tasks = Path(__file__).resolve().parents[1] / "tasks"
        cache = tasks / "_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.task = Path(tmp.name)
        self.spec = self.task / "project/spec.json"
        self.spec.parent.mkdir()
        self.doc = read_spec(tasks / "_template/project/spec.json")
        atomic_json(self.spec, self.doc)

    def test_bin_uses_all_source_folders_independently_of_timeline(self):
        root = self.task / "素材"
        for group in ("相机", "已粗剪"):
            (root / group).mkdir(parents=True)
            Image.new("RGB", (16, 9)).save(root / group / "same.jpg")
        Image.new("RGB", (16, 9)).save(self.spec.parent / "plate.jpg")
        self.assertEqual(source_library.inventory(self.spec), [])
        config = self.task / "02-work/source-library.json"
        config.parent.mkdir()
        atomic_json(config, {"root": str(root)})
        rows = source_library.inventory(self.spec)
        self.assertEqual({x["relative"] for x in rows}, {"相机/same.jpg", "已粗剪/same.jpg"})
        self.assertEqual(len({x["id"] for x in rows}), 2)
        self.assertEqual(rows, source_library.inventory(self.spec.with_name("spec.v-剪辑.json")))
        self.assertEqual(editorial.evidence(ProjectStore(self.spec))["sources"], {})

    def test_derived_media_cannot_supply_camera_time(self):
        self.doc["assets"] = {"plate": dict(type="video", src="plate.mp4")}
        self.doc["compositions"]["main"]["layers"] = [
            dict(type="video", id="v", name="插镜", assetId="plate", mediaStart=17.24, out=6)]
        atomic_json(self.spec, self.doc)
        store = ProjectStore(self.spec)
        delivery = delivery_for(self.spec)
        delivery.mkdir(parents=True, exist_ok=True)
        shot = dict(start=0, end=6, sourceIn=52.44, sourceOut=55.44, speed=.5, file="cam.mp4", reason="插镜")
        atomic_json(delivery / "edit.json", dict(duration=6, shots=[shot]))
        self.assertFalse(editorial.evidence(store)["sources"])
        atomic_json(delivery / "interview-audit.json", dict(ok=True, version="主版",
                    specSha256=hashlib.sha256(self.spec.read_bytes()).hexdigest()))
        self.assertEqual(editorial.evidence(store)["sources"]["v"]["sourceIn"], 52.44)
        store.edit([dict(op="replace", path="/compositions/main/layers/0/mediaStart", value=19)], 0)
        self.assertFalse(editorial.evidence(store)["sources"])
        store.restore(backwards=True, revision=1)
        self.assertTrue(editorial.evidence(store)["sources"])
        shot["end"] = 5
        atomic_json(delivery / "edit.json", dict(duration=6, shots=[shot]))
        self.assertFalse(editorial.evidence(store)["sources"])

