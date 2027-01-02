"""Blender is optional. All tests run on machines without Blender or bpy."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from motionforge import __main__ as cli
from motionforge.blender import bridge
from motionforge.studio import server

ROOT = Path(__file__).resolve().parents[1]


class BlenderTests(unittest.TestCase):
    def setUp(self):
        cache = ROOT/"tasks/_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.enterContext(patch("motionforge.studio.local_apps.APP_DIR", self.work))
        (self.work / "blender").touch()
        self.spec = self.work/"project/spec.json"
        self.spec.parent.mkdir()
        shutil.copyfile(ROOT/"tasks/_template/project/spec.json", self.spec)
        self.enterContext(patch.dict(os.environ, MOTIONFORGE_BLENDER=str(self.work/"missing.exe")))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.err = self.enterContext(redirect_stderr(io.StringIO()))

    def test_cli_and_studio_when_integration_absent(self):
        with patch.dict(sys.modules, {"motionforge.blender": None, "motionforge.blender.bridge": None, "bpy": None}):
            self.assertEqual(cli.main(["validate", str(self.spec)]), 0)
            self.assertEqual(cli.main(["contact-sheet", str(self.spec), "--count", "1", "--scale", ".1"]), 0)
            self.assertTrue((self.spec.parent/".cache/agent-contact-sheet.jpg").is_file())
            app = server.create_app(self.spec, tasks=self.work)
            api = next(route.endpoint for route in app.routes if getattr(route, "path", "") == "/api/project")
            self.assertEqual(api()["spec"], json.loads(self.spec.read_text(encoding="utf-8")))
            self.assertEqual(cli.main(["blender", "doctor"]), 1)
            self.assertIn("可选 Blender 模块", self.err.getvalue())

    def test_receive_checks_existing_content_and_rejects_stale_source(self):
        src = self.work / "source.mov"
        src.write_bytes(b"original")
        verified = bridge.signature(src)
        dest, _ = bridge.copy_media(src, self.spec.parent, False, verified)
        dest.write_bytes(b"replaced")
        movie, _ = bridge.copy_media(src, self.spec.parent, False, verified)
        self.assertEqual(movie.read_bytes(), b"original")
        src.write_bytes(b"new file")
        with self.assertRaisesRegex(ValueError, "重新验收"):
            bridge.copy_media(src, self.spec.parent, False, verified)
        self.assertEqual(movie.read_bytes(), b"original")

    def test_missing_installation_is_local_to_blender(self):
        with patch.object(bridge, "executable", wraps=bridge.executable) as lookup:
            self.assertEqual(cli.main(["validate", str(self.spec)]), 0)
            lookup.assert_not_called()
            self.assertEqual(cli.main(["blender", "doctor"]), 1)
            self.assertIn("MOTIONFORGE_BLENDER", self.err.getvalue())
            self.assertEqual(cli.main(["validate", str(self.spec)]), 0)
            lookup.assert_called_once()

    def test_exact_native_argument_order_and_stale_result(self):
        native = ["-b", "带 空格.blend", "-P", "制作.py", "--", "--custom", "细节"]
        args = cli.parser().parse_args(["blender", "run", "--work", str(self.work), "--", *native])
        with patch.object(bridge, "executable", return_value="blender"), patch.object(subprocess, "Popen") as popen:
            popen.return_value.wait.return_value = 0
            popen.return_value.pid = 123
            self.assertEqual(args.handler(args), 0)
            self.assertEqual(popen.call_args.args[0], ["blender", "--python-exit-code", "1", *native])
            self.assertEqual(popen.call_args.kwargs["cwd"], self.work)
            self.assertFalse(popen.call_args.kwargs.get("shell"))
            self.assertIn("MOTIONFORGE_RUN", popen.call_args.kwargs["env"])
            with self.assertRaisesRegex(ValueError, "未生成"):
                bridge.launch(self.work, native, [self.spec])
            popen.return_value.wait.return_value = 19
            with self.assertRaisesRegex(RuntimeError, "19"):
                bridge.launch(self.work, native, [])
            self.assertEqual(len(list(self.work.glob("run-*/status.json"))), 3)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_receive_without_blender_audio_reimport_and_conflicts(self):
        source = self.work/"原生 剪辑.mov"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=s=64x48:r=8:d=1",
                        "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "png", "-c:a", "pcm_s16le", str(source)],
                       check=True, capture_output=True, encoding="utf-8")
        args = ["blender", "receive", str(source), "--project", str(self.spec), "--shot", "A"]
        with patch.object(bridge, "executable", side_effect=AssertionError("unexpected lookup")):
            self.assertEqual(cli.main(args), 0)
            doc = json.loads(self.spec.read_text(encoding="utf-8"))
            self.assertNotIn("scenes3d", doc)
            self.assertEqual(len(doc["audio"]["tracks"]), 1)
            layer = doc["compositions"]["main"]["layers"][0]
            movie = self.spec.parent/doc["assets"][layer["assetId"]]["src"]
            self.assertEqual(movie.read_bytes(), source.read_bytes())
            layer["transform"] = {"rotation": 17}
            self.spec.write_text(json.dumps(doc), encoding="utf-8")
            with patch.object(bridge.shutil, "copyfile", side_effect=AssertionError("redundant movie copy")):
                self.assertEqual(cli.main([*args, "--at", "5.5", "--mute"]), 0)
            again = json.loads(self.spec.read_text(encoding="utf-8"))
            self.assertEqual(again["audio"]["tracks"], [])
            self.assertEqual(len(again["assets"]), 1)
            only, = again["compositions"]["main"]["layers"]
            self.assertEqual((only["transform"]["rotation"], only["in"], only["out"]), (17, 5.5, 6))
            from motionforge.studio.state import Conflict, ProjectStore
            store = ProjectStore(self.spec)
            again["meta"]["title"] = "external edit"
            self.spec.write_text(json.dumps(again), encoding="utf-8")
            with self.assertRaises(Conflict):
                bridge.attach(store, source, False, 0, "A", bridge.signature(source))
            source.write_bytes(b"not a video")
            self.assertEqual(cli.main(args), 1)
            self.assertEqual(json.loads(self.spec.read_text(encoding="utf-8")), again)
            self.assertEqual(cli.main(["validate", str(self.spec)]), 0)
