import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

from scripts import clean_preview_cache as clean


class PreviewCache(TestCase):
    def setUp(self):
        base = clean.TASKS / "_cache"
        base.mkdir(exist_ok=True)
        self.tasks = Path(self.enterContext(TemporaryDirectory(dir=base))).resolve()
        self.project = self.tasks / "demo" / "project"
        self.cache = self.project / ".cache" / "proxy"
        self.cache.mkdir(parents=True)
        (self.project/"spec.json").write_bytes(b"{}")
        self.source = self.project/"assets"/"source.mp4"
        self.source.parent.mkdir()
        self.source.write_bytes(b"source")
        self.proxy = clean.proxy_target(self.source, self.cache)
        self.proxy.write_bytes(b"proxy")
        self.enterContext(patch.object(clean.shutil, "which", return_value="ffmpeg"))

    def old(self):
        self.enterContext(patch.object(clean.time, "time", return_value=time.time()+10*86400))

    def test_only_verified_old_previews(self):
        unknown = self.cache/("e"*24+".mp4")
        unknown.write_bytes(b"unknown")
        outside = self.cache.parent/self.proxy.name
        outside.write_bytes(b"other")
        self.assertEqual(clean.run(self.tasks)["count"], 0)
        self.old()
        preview = clean.run(self.tasks)
        self.assertEqual(preview["count"], 1)
        self.assertTrue(self.proxy.is_file())
        with patch.object(clean.shutil, "which", return_value=None), self.assertRaises(ValueError):
            clean.run(self.tasks, confirm=preview["token"])
        self.assertEqual(clean.run(self.tasks, confirm=preview["token"])["removedBytes"], 5)
        self.assertFalse(self.proxy.exists())
        self.assertEqual(self.source.read_bytes(), b"source")
        self.assertTrue(unknown.exists() and outside.exists())

    def test_replaced_source_and_hard_links_survive(self):
        self.old()
        token = clean.run(self.tasks)["token"]
        linked = self.cache.parent/"shared.mp4"
        os.link(self.proxy, linked)
        self.assertEqual(clean.run(self.tasks)["count"], 0)
        linked.unlink()
        self.source.write_bytes(b"modified source")
        with self.assertRaises(ValueError):
            clean.run(self.tasks, confirm=token)
        self.source.unlink()
        self.assertEqual(clean.run(self.tasks)["count"], 0)
        self.assertTrue(self.proxy.exists())
