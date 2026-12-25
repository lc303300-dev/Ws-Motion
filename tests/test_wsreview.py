import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from motionforge import wsreview as w
from motionforge.studio.mcp_server import _call_tool


class Boards(unittest.TestCase):
    def setUp(self):
        cache = w.ROOT / "tasks/_cache"
        cache.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.object(w, "STORE", self.root / "boards"))
        self.enterContext(patch.object(w, "ensure_service"))
        self.enterContext(patch.object(w, "fetch"))
        opener = self.enterContext(patch.object(w, "build_opener"))
        opener.return_value.open.return_value.__enter__.return_value.read.return_value = b"wsreview.js"
        self.source = self.root / "素材"
        self.source.mkdir()
        self.image = self.source / "S02-01.png"
        Image.new("RGB", (30, 20)).save(self.image)

    def test_workflow(self):
        board = _call_tool("wsmotion_review_create", dict(source=str(self.source), groupBy="shot"))["board"]
        path = w.location(board)
        item = w.read(path)["items"][0]
        self.assertEqual(item["group"], "S02")
        self.assertTrue(path.with_name(item["id"] + ".jpg").exists())
        change = w.Feedback(revision=1, selected=[item["id"]], notes={item["id"]: "保留"}, confirmed=True)
        w.save(path, change)
        with self.assertRaises(ValueError):
            w.save(path, change)
        self.assertTrue(path.with_name("confirmed-2.json").exists())
        same = w.execute("update", board, source=str(self.source))
        self.assertTrue(same["confirmed"])
        Image.new("RGB", (12, 32)).save(self.source / "S01-01.png")
        added = w.execute("update", board, source=str(self.source))
        self.assertEqual(added["available"], 2)
        self.assertFalse(added["confirmed"])
        result = w.execute("results", board)["feedback"][0]
        self.assertEqual((result["number"], result["note"]), (1, "保留"))
        self.image.write_bytes(b"replaced")
        self.assertEqual(w.execute("status", board)["available"], 1)
        with self.assertRaises(ValueError):
            w.save(path, change.model_copy(update={"revision":3}))

    def test_incomplete(self):
        second = self.source / "missing.png"
        second.write_bytes(b"broken")
        result = w.execute("create", source=str(self.source), selection="single")
        self.assertEqual(len(result["issues"]), 1)
        board = result["board"]
        second.write_bytes(self.image.read_bytes())
        self.assertEqual(w.execute("update", board, source=str(self.source))["available"], 2)
        path = w.location(board)
        for picks in (["bogus"], [i["id"] for i in w.read(path)["items"]]):
            with self.assertRaises(ValueError):
                w.save(path, w.Feedback(revision=2, selected=picks, notes={}, confirmed=True))

    def test_bounds(self):
        for file in ("../out.png", "AGENTS.md", str(self.image)):
            with self.assertRaises(ValueError):
                w.execute("create", template="video-selection", items=[dict(file=file)])
        with self.assertRaises(ValueError):
            w.execute("status", "../bad")

    def test_film(self):
        with patch("motionforge.__main__.ensure_studio", return_value=dict(projectId="p", url="/?project=p")), \
                patch("motionforge.__main__.studio_ready", return_value=True), \
                patch("motionforge.__main__._http_json", return_value=(200, dict(notes=[{"text":"意见"}]))):
            self.assertEqual(w.execute("create", template="film", project="p")["url"], "/?project=p&review=1")
            self.assertEqual(w.execute("results", project="p")["notes"][0]["text"], "意见")
