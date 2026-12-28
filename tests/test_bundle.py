import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
from PIL import Image

from motionforge.core import cut_color
from motionforge.core.font_registry import FontRegistry
from motionforge.export.bundle import (
    BUNDLE_FORMAT,
    pack_bundle,
    relink_project,
    source_key_for,
    unpack_bundle,
)
from motionforge.io import atomic_json
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import load_project
from motionforge.studio import server
from motionforge.versions import create_version


def _make_tiny_mp4(path: Path, color: tuple[int, int, int] = (40, 120, 200), frames: int = 4):
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), mode="w") as container:
        stream = container.add_stream("libx264", rate=25)
        stream.width = 64
        stream.height = 64
        stream.pix_fmt = "yuv420p"
        for idx in range(frames):
            arr = np.zeros((64, 64, 3), dtype=np.uint8)
            arr[:, :] = (
                (color[0] + idx * 10) % 256,
                color[1],
                color[2],
            )
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def _make_tiny_wav(path: Path, duration_s: float = 0.2, rate: int = 16000):
    path.parent.mkdir(parents=True, exist_ok=True)
    count = int(duration_s * rate)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x00\x00" * count)


def _identity_cube(size: int = 2) -> str:
    lines = ["TITLE \"Identity\"", f"LUT_3D_SIZE {size}"]
    for b in range(size):
        for g in range(size):
            for r in range(size):
                lines.append(f"{r/(size-1):.4f} {g/(size-1):.4f} {b/(size-1):.4f}")
    return "\n".join(lines) + "\n"


def _find_system_ttf() -> Path | None:
    if os.name == "nt":
        fonts_dir = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for name in ("arial.ttf", "consola.ttf", "seguisym.ttf", "tahoma.ttf"):
            candidate = fonts_dir / name
            if candidate.is_file():
                return candidate
    for root in (Path("/usr/share/fonts"), Path("/Library/Fonts"), Path("/System/Library/Fonts")):
        if root.is_dir():
            for p in sorted(root.rglob("*.ttf")):
                return p
    return None


class BundleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.src_tasks = self.tmp / "src_tasks"
        self.dst_tasks = self.tmp / "dst_tasks"
        self.out_dir = self.tmp / "out"
        self.src_tasks.mkdir()
        self.dst_tasks.mkdir()
        self.out_dir.mkdir()

    def _build_full_task(self, task_name: str = "demo-film", with_external_originals: bool = False):
        task_dir = self.src_tasks / task_name
        project_dir = task_dir / "project"
        assets_dir = project_dir / "assets"
        assets_dir.mkdir(parents=True)

        # Create media assets inside project
        img = assets_dir / "bg.png"
        Image.new("RGB", (128, 128), (30, 80, 150)).save(img)
        vid = assets_dir / "proxy.mp4"
        _make_tiny_mp4(vid, color=(20, 150, 90))
        wav = assets_dir / "tone.wav"
        _make_tiny_wav(wav)
        lut = assets_dir / "look.cube"
        lut.write_text(_identity_cube(), encoding="utf-8")

        # External camera original (if requested)
        orig_root = self.tmp / "camera_card"
        orig_key = None
        orig_file = None
        if with_external_originals:
            orig_file = orig_root / "A001" / "clip01.mp4"
            _make_tiny_mp4(orig_file, color=(220, 80, 30), frames=6)
            orig_key = source_key_for(orig_file)
            atomic_json(task_dir / "02-work" / "source-library.json", {"root": str(orig_root.resolve())})
            atomic_json(task_dir / "02-work" / "source-bin.json", {
                "folders": ["A机"],
                "locations": {orig_key: "A机"},
                "imports": {},
                "removed": [],
            })

        # Reference an external font via FontRegistry.full_face mock or system font
        ext_font = _find_system_ttf()
        self.assertIsNotNone(ext_font, "expected at least one local .ttf font")
        fonts = {
            "titleFont": {
                "family": "ExternalTestFont",
                "aePostScriptName": "ExternalTestFont-Regular",
            }
        }

        asset_entries = {
            "bg": {"type": "image", "src": "assets/bg.png"},
            "clip": {"type": "video", "src": "assets/proxy.mp4", "inputLut": "assets/look.cube"},
            "sfx": {"type": "audio", "src": "assets/tone.wav"},
        }
        if orig_key:
            asset_entries["clip"]["sourceKey"] = orig_key

        spec_doc = {
            "schemaVersion": "1.0",
            "meta": {
                "title": "跨机测试片",
                "designCanvas": {"width": 320, "height": 180},
                "renderCanvas": {"width": 320, "height": 180},
                "fps": 25,
                "duration": 2.0,
            },
            "fonts": fonts,
            "assets": asset_entries,
            "compositions": {
                "main": {
                    "width": 320,
                    "height": 180,
                    "duration": 2.0,
                    "layers": [
                        {"id": "bg", "type": "image", "assetId": "bg", "in": 0, "out": 2.0},
                        {"id": "vid", "type": "video", "assetId": "clip", "in": 0, "out": 1.0},
                        {
                            "id": "title",
                            "type": "text",
                            "text": "HELLO",
                            "fontId": "titleFont",
                            "fontSize": 32,
                            "fill": "#FFFFFF",
                            "in": 0,
                            "out": 2.0,
                            "transform": {"x": 40, "y": 90},
                        },
                    ],
                }
            },
            "audio": {
                "tracks": [
                    {"id": "t1", "group": "SFX", "assetId": "sfx", "start": 0, "dur": 0.2}
                ]
            },
            "adjustments": [
                {"id": "adj1", "kind": "lut", "start": 0, "end": 2.0, "lut": "assets/look.cube", "amount": 0.5}
            ],
        }
        spec_path = project_dir / "spec.json"
        atomic_json(spec_path, spec_doc)

        # Named version
        short_doc = json.loads(json.dumps(spec_doc))
        short_doc["meta"]["title"] = "跨机测试片-短版"
        create_version(spec_path, "short", document=short_doc)

        # Task metadata
        (task_dir / "00-brief.md").write_text("# Brief\n", encoding="utf-8")
        atomic_json(task_dir / "task.json", {"title": "跨机测试片"})
        return task_dir, spec_path, orig_root, orig_file, orig_key, ext_font

    def test_full_pack_unpack_and_render_after_source_deleted(self):
        task_dir, spec_path, _, _, _, ext_font = self._build_full_task()
        from motionforge.core.font_registry import Face
        bundle_zip = self.out_dir / "full.zip"

        with patch.object(FontRegistry, "full_face", return_value=Face(ext_font, 0, "ExternalTestFont-Regular")):
            packed = pack_bundle(spec_path, bundle_zip, mode="full", all_versions=True)

        self.assertEqual(packed["mode"], "full")
        self.assertEqual(len(packed["specs"]), 2)
        self.assertEqual(packed["fontsCount"], 1)
        self.assertTrue(bundle_zip.is_file())

        # Remove source task completely to prove self-containment
        shutil.rmtree(task_dir)

        unpacked = unpack_bundle(bundle_zip, dest_root=self.dst_tasks)
        self.assertEqual(unpacked["mode"], "full")
        self.assertEqual(sorted(unpacked["specs"]), ["spec.json", "spec.v-short.json"])
        self.assertEqual(unpacked["missingOriginals"], [])

        new_spec = Path(unpacked["taskDir"]) / "project" / "spec.json"
        project = load_project(new_spec)
        self.assertTrue(project.fonts["titleFont"].file.startswith("assets/fonts/"))
        self.assertTrue((new_spec.parent / project.fonts["titleFont"].file).is_file())

        with Renderer(project, new_spec.parent) as renderer:
            self.assertEqual(renderer.registry.warnings(), [])
            image, _ = renderer.render(0.0, scale=0.5)
            self.assertGreater(image.width(), 0)

    def test_full_pack_remaps_external_source_key(self):
        task_dir, spec_path, orig_root, orig_file, old_key, ext_font = self._build_full_task(
            task_name="interview-full", with_external_originals=True
        )
        from motionforge.core.font_registry import Face
        bundle_zip = self.out_dir / "interview-full.zip"

        with patch.object(FontRegistry, "full_face", return_value=Face(ext_font, 0, "ExternalTestFont-Regular")):
            packed = pack_bundle(spec_path, bundle_zip, mode="full", all_versions=True)

        self.assertEqual(packed["originalsCount"], 1)
        self.assertEqual(packed["originalsBundled"], 1)

        # Delete both source task and external camera card
        shutil.rmtree(task_dir)
        shutil.rmtree(orig_root)

        unpacked = unpack_bundle(bundle_zip, dest_root=self.dst_tasks)
        self.assertEqual(unpacked["missingOriginals"], [])

        new_task = Path(unpacked["taskDir"])
        new_spec = new_task / "project" / "spec.json"
        project = load_project(new_spec)
        new_key = project.assets["clip"].sourceKey
        self.assertNotEqual(new_key, old_key)
        expected_orig = (new_task / "originals" / "A001" / "clip01.mp4").resolve()
        self.assertEqual(new_key, source_key_for(expected_orig))
        self.assertEqual(cut_color.original(new_spec.parent, project.assets["clip"]).resolve(), expected_orig)

        bin_data = json.loads((new_task / "02-work" / "source-bin.json").read_text(encoding="utf-8"))
        self.assertIn(new_key, bin_data["locations"])
        self.assertNotIn(old_key, bin_data["locations"])

    def test_light_pack_unpack_and_idempotent_relink(self):
        task_dir, spec_path, orig_root, orig_file, old_key, ext_font = self._build_full_task(
            task_name="interview-light", with_external_originals=True
        )
        from motionforge.core.font_registry import Face
        bundle_zip = self.out_dir / "interview-light.zip"

        with patch.object(FontRegistry, "full_face", return_value=Face(ext_font, 0, "ExternalTestFont-Regular")):
            packed = pack_bundle(spec_path, bundle_zip, mode="light", all_versions=True)

        self.assertEqual(packed["originalsCount"], 1)
        self.assertEqual(packed["originalsBundled"], 0)
        with zipfile.ZipFile(bundle_zip) as zf:
            names = zf.namelist()
            self.assertFalse(any(n.startswith("originals/") for n in names))
            self.assertIn("project/assets/proxy.mp4", names)
            self.assertIn("project/assets/look.cube", names)
            self.assertIn("bundle-manifest.json", names)

        # Unpack without relink -> original reported missing
        unpacked = unpack_bundle(bundle_zip, dest_root=self.dst_tasks)
        self.assertEqual(len(unpacked["missingOriginals"]), 1)

        # Move original to a completely new folder and rename subfolder
        moved_root = self.tmp / "new_drive_originals"
        moved_file = moved_root / "backup" / "clip01.mp4"
        moved_file.parent.mkdir(parents=True)
        shutil.move(str(orig_file), str(moved_file))
        shutil.rmtree(task_dir)

        new_task = Path(unpacked["taskDir"])
        relinked = relink_project(new_task, moved_root)
        self.assertEqual(len(relinked["matched"]), 1)
        self.assertEqual(relinked["missing"], [])

        new_spec = new_task / "project" / "spec.json"
        project = load_project(new_spec)
        expected_key = source_key_for(moved_file)
        self.assertEqual(project.assets["clip"].sourceKey, expected_key)
        self.assertEqual(cut_color.original(new_spec.parent, project.assets["clip"]).resolve(), moved_file.resolve())

        # Second relink must be idempotent
        relinked_again = relink_project(new_task, moved_root)
        self.assertEqual(len(relinked_again["matched"]), 1)
        self.assertEqual(relinked_again["matched"][0]["oldKey"], expected_key)
        self.assertEqual(relinked_again["matched"][0]["newKey"], expected_key)
        self.assertEqual(relinked_again["updatedSpecs"], [])

    def test_zip_slip_symlink_and_duplicate_names(self):
        # Zip-Slip archive
        slip_zip = self.out_dir / "slip.zip"
        with zipfile.ZipFile(slip_zip, "w") as zf:
            zf.writestr("bundle-manifest.json", json.dumps({
                "format": BUNDLE_FORMAT,
                "version": "1.0",
                "mode": "full",
                "taskId": "evil",
                "specs": [],
                "originals": [],
            }))
            zf.writestr("../escape.txt", "boom")
        with self.assertRaises(ValueError):
            unpack_bundle(slip_zip, dest_root=self.dst_tasks)

        # Symlink archive
        link_zip = self.out_dir / "link.zip"
        with zipfile.ZipFile(link_zip, "w") as zf:
            zf.writestr("bundle-manifest.json", json.dumps({
                "format": BUNDLE_FORMAT,
                "version": "1.0",
                "mode": "full",
                "taskId": "link",
                "specs": [],
                "originals": [],
            }))
            info = zipfile.ZipInfo("project/evil_link")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
        with self.assertRaises(ValueError):
            unpack_bundle(link_zip, dest_root=self.dst_tasks)

        for problem in ("invalid", "duplicate", "missing-version", "wrong-media"):
            broken = self.out_dir / f"{problem}.zip"
            with zipfile.ZipFile(broken, "w") as archive:
                manifest = dict(format=BUNDLE_FORMAT, version="1.0", mode="full",
                                taskId=problem, specs=[dict(path="project/spec.json")])
                if problem == "wrong-media":
                    manifest["originals"] = [dict(bundledPath="originals/test.mov", size=123)]
                    archive.writestr("originals/test.mov", b"invalid")
                if problem != "missing-version":
                    archive.writestr("project/spec.json", "{}")
                if problem == "duplicate":
                    archive.writestr("project/SPEC.json", "{}")
                archive.writestr("bundle-manifest.json", json.dumps(manifest))
            with self.assertRaises(ValueError):
                unpack_bundle(broken, dest_root=self.dst_tasks)
            self.assertFalse((self.dst_tasks / problem).exists())
        self.assertFalse(list(self.dst_tasks.glob(".mf-unpack-*")))

        # Duplicate name auto-numbering vs explicit name conflict
        _, spec_path, _, _, _, ext_font = self._build_full_task(task_name="dup-task")
        from motionforge.core.font_registry import Face
        bundle_zip = self.out_dir / "dup.zip"
        with patch.object(FontRegistry, "full_face", return_value=Face(ext_font, 0, "ExternalTestFont-Regular")):
            pack_bundle(spec_path, bundle_zip, mode="full")

        first = unpack_bundle(bundle_zip, dest_root=self.dst_tasks)
        second = unpack_bundle(bundle_zip, dest_root=self.dst_tasks)
        self.assertEqual(first["taskId"], "dup-task")
        self.assertEqual(second["taskId"], "dup-task-1")
        with self.assertRaises(FileExistsError):
            unpack_bundle(bundle_zip, dest_root=self.dst_tasks, name="dup-task")

    def test_cli_pack_unpack_relink_roundtrip(self):
        _, spec_path, orig_root, orig_file, _, _ = self._build_full_task(
            task_name="cli-task", with_external_originals=True
        )
        bundle_zip = self.out_dir / "cli-light.zip"
        cwd = Path(__file__).resolve().parents[1]

        res_pack = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "motionforge", "pack", str(spec_path),
             "--mode", "light", "-o", str(bundle_zip)],
            cwd=cwd, capture_output=True, encoding="utf-8", check=True,
        )
        pack_data = json.loads(res_pack.stdout)
        self.assertEqual(pack_data["mode"], "light")

        moved_root = self.tmp / "cli_moved"
        moved_file = moved_root / "A001" / "clip01.mp4"
        moved_file.parent.mkdir(parents=True)
        shutil.copy2(orig_file, moved_file)

        res_unpack = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "motionforge", "unpack", str(bundle_zip),
             "--dest", str(self.dst_tasks), "--name", "cli-unpacked"],
            cwd=cwd, capture_output=True, encoding="utf-8", check=True,
        )
        unpack_data = json.loads(res_unpack.stdout)
        self.assertEqual(unpack_data["taskId"], "cli-unpacked")
        self.assertEqual(len(unpack_data["missingOriginals"]), 1)

        res_relink = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "motionforge", "relink",
             unpack_data["taskDir"], "--source-root", str(moved_root)],
            cwd=cwd, capture_output=True, encoding="utf-8", check=True,
        )
        relink_data = json.loads(res_relink.stdout)
        self.assertEqual(len(relink_data["matched"]), 1)
        self.assertEqual(relink_data["missing"], [])

    def test_queued_export_keeps_main_and_named_revisions_and_detects_replacement(self):
        _, spec, *_ = self._build_full_task()
        short = spec.parent / "spec.v-short.json"
        routes = {route.path: route.endpoint for route in server.create_app(spec, tasks=self.src_tasks).routes
                  if getattr(route, "methods", None)}
        original = {p.name: json.loads(p.read_text(encoding="utf-8"))["meta"]["title"] for p in (spec, short)}
        with patch.object(server.ThreadPoolExecutor, "submit") as queue:
            ids = [routes["/api/export"](server.Export(format=fmt, revision=0), "demo-film")["jobId"]
                   for fmt in ("bundle_full", "bundle_light", "mp4", "jianying", "premiere", "aep")]
        for path in (spec, short):
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc["meta"]["title"] = "排队期间修改"
            atomic_json(path, doc)
        create_version(spec, "after")
        for i, job_id in enumerate(ids):
            if i == 1:
                (spec.parent / "assets" / "bg.png").write_bytes(b"replaced")
            call = queue.call_args_list[i]
            run, *args = call.args
            # Replay the same immutable snapshot and options the worker received.
            run(*args, **call.kwargs)
            state = routes["/api/export/{job_id}"](job_id, "demo-film")
            if i:
                self.assertEqual(state["status"], "failed")
                self.assertIn("素材已变化", state["error"])
                continue
            self.assertEqual(state["status"], "done", state.get("error"))
            with zipfile.ZipFile(state["render"]["output"]) as archive:
                self.assertNotIn("project/spec.v-after.json", archive.namelist())
                for file, title in original.items():
                    self.assertEqual(json.loads(archive.read(f"project/{file}"))["meta"]["title"], title)

    def test_pack_rejects_late_media_change_and_cleans_partial_output(self):
        _, spec, *_ = self._build_full_task()
        target = self.out_dir / "changed.zip"
        def replace(phase, *args):
            if phase == "finalizing":
                (spec.parent / "assets" / "proxy.mp4").write_bytes(b"replacement")
        with self.assertRaisesRegex(ValueError, "素材已变化"):
            pack_bundle(spec, target, progress=replace)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.out_dir.glob(".mf-bundle-*")))

    def test_local_original_with_a_proxy_survives_light_transfer(self):
        task, spec, *_ = self._build_full_task()
        key = "a" * 24
        clip = spec.parent / "assets" / "bin" / key / "local.mp4"
        clip.parent.mkdir(parents=True)
        _make_tiny_mp4(clip)
        atomic_json(task / "02-work" / "source-bin.json", {"imports": {key: clip.name}})
        doc = json.loads(spec.read_text(encoding="utf-8"))
        doc["assets"]["clip"]["sourceKey"] = key
        atomic_json(spec, doc)
        target = self.out_dir / "local.zip"
        result = pack_bundle(spec, target, mode="light", all_versions=False)
        self.assertFalse(any(key in w for w in result["warnings"]))
        restored = unpack_bundle(target, dest_root=self.dst_tasks)
        root = Path(restored["taskDir"]) / "project"
        asset = load_project(root / "spec.json").assets["clip"]
        self.assertEqual(cut_color.original(root, asset).read_bytes(), clip.read_bytes())
        self.assertEqual(restored["missingOriginals"], [])

    def test_studio_api_export_and_list_exports(self):
        _, spec_path, _, _, _, _ = self._build_full_task(task_name="studio-task")
        app = server.create_app(spec_path, tasks=self.src_tasks)
        routes = {(route.path, next(iter(route.methods))): route.endpoint
                  for route in app.routes if getattr(route, "methods", None)}

        submit = routes["/api/export", "POST"]
        status = routes["/api/export/{job_id}", "GET"]
        listing = routes["/api/exports", "GET"]

        for fmt, expected_suffix in (("bundle_full", "bundle_full"), ("bundle_light", "bundle_light")):
            resp = submit(server.Export(revision=0, format=fmt, outputName=f"pack-{fmt}"), "studio-task")
            job_id = resp["jobId"]
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                state = status(job_id, "studio-task")
                if state["status"] in ("done", "failed", "cancelled"):
                    break
                time.sleep(0.05)
            self.assertEqual(state["status"], "done", state.get("error"))
            self.assertEqual(state["verification"]["kind"], "bundle")
            self.assertTrue(Path(state["render"]["output"]).is_file())
            exports = listing("studio-task")["exports"]
            self.assertTrue(any(e["format"] == expected_suffix for e in exports))


if __name__ == "__main__":
    unittest.main()
