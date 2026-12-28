"""Regression checks for export listing, stale settings and non-destructive delete/undo."""
import json
import os
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from motionforge import __main__ as cli
from motionforge.core.encoding import fast_start
from motionforge.export.delivery import publish_movie
from motionforge.io import atomic_json, replace_file
from motionforge.studio import export_catalog, server
from motionforge.versions import delivery_for
from tests.test_export_perf import _write_mp4


class CatalogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.spec = self.root / "demo/project/spec.json"
        size = dict(width=256, height=128)
        atomic_json(self.spec, dict(schemaVersion="1.0",
            meta=dict(title="样例", designCanvas=size, renderCanvas=size, fps=30, duration=1),
            assets={"clip": dict(type="video", src="clip.mp4")},
            compositions=dict(main=dict(**size, duration=1, layers=[
                dict(id="parent", type="video", assetId="clip", aeFallback="bake_png"),
                dict(id="title", type="solid", parent="parent", name="标题", aeFallback="bake_png")]))))
        _write_mp4(self.spec.parent / "clip.mp4")
        self.folder = delivery_for(self.spec)
        self.folder.mkdir(parents=True, exist_ok=True)

    def test_options_do_not_probe_media_and_respect_exact_bake_scope(self):
        app = server.create_app(self.spec, tasks=self.root)
        get = next(r.endpoint for r in app.routes if r.path == "/api/exports/options")
        with patch.object(server, "probe_video_metadata") as probe:
            result = get("demo")
            probe.assert_not_called()
        self.assertNotIn("assets", result["spec"])
        first, second = result["spec"]["compositions"]["main"]["layers"]
        self.assertNotIn("bake", first)
        self.assertTrue(second["bake"])
        self.assertEqual(second["name"], "标题")

    def test_cli_checks_file_and_catalog_ignores_changed_media(self):
        path = self.folder / "交片.MP4"
        path.write_bytes(b"existing")
        with patch.object(cli, "report") as out:
            self.assertEqual(cli.main(["render", str(self.spec), "-o", str(path)]), 0)
        rendered = out.call_args.args[0]
        self.assertTrue(rendered["pass"])
        self.assertEqual(path.read_bytes(), b"existing")
        movie = Path(rendered["output"])
        self.assertNotEqual(path, movie)
        self.assertTrue(rendered["video"]["fastStart"])
        self.assertTrue(rendered["video"]["shortGop"])
        self.assertEqual(rendered["video"]["pixelFormat"], "yuv420p")
        report = Path(rendered["report"])
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(Path(data["path"]), movie)
        data["storyOrigin"] = {"private": "hidden"}
        atomic_json(report, data)
        with patch.object(export_catalog, "_index_summary", side_effect=AssertionError):
            quality = export_catalog.inspect_movie(movie)
            self.assertTrue(quality["pass"])
            self.assertEqual(quality["maxKeyframeGapSeconds"], .5)
            self.assertNotIn("storyOrigin", quality)
            items = {e["name"]: e for e in export_catalog.list_exports(self.spec)}
            self.assertEqual(items[movie.name]["quality"], quality)
            self.assertNotIn("quality", items[path.name])
        same = movie.with_suffix(".partial")
        info = movie.stat()
        same.write_bytes(bytes(info.st_size))
        os.utime(same, ns=(info.st_atime_ns, info.st_mtime_ns))
        same.replace(movie)
        self.assertEqual(export_catalog.movie_report(movie), (None, None))
        self.assertNotIn("quality", next(e for e in export_catalog.list_exports(self.spec)
                                         if e["name"] == movie.name))
        movie.write_bytes(b"replacement")
        self.assertEqual(export_catalog.movie_report(movie), (None, None))
        with self.assertRaises(HTTPException) as raised:
            export_catalog.inspect_movie(movie)
        self.assertEqual(raised.exception.status_code, 422)

    def test_same_size_and_mtime_replacement_invalidates_open_copy_inspect_and_trash(self):
        app = server.create_app(self.spec, tasks=self.root)
        routes = {r.path: r.endpoint for r in app.routes if r.path.startswith("/api/exports")}
        movie = self.folder / "原版.mp4"
        movie.write_bytes(b"old")
        first, = routes["/api/exports"]("demo")["exports"]
        arg = {k: first[k] for k in ("relPath", "mtime", "fileVersion")}
        stamp = movie.stat()
        other = self.folder / "new.tmp"
        other.write_bytes(b"new")
        os.utime(other, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        replace_file(other, movie)
        current, = routes["/api/exports"]("demo")["exports"]
        self.assertNotEqual(current["fileVersion"], first["fileVersion"])
        self.assertEqual(current["mtime"], first["mtime"])
        media = routes["/api/exports/media"]
        for name, version, code in ((first["relPath"], first["fileVersion"], 409),
                                    ("../project/clip.mp4", current["fileVersion"], 404)):
            for frame in (None, 0):
                with self.assertRaises(HTTPException) as stale:
                    media(name, version, "demo", frame)
                self.assertEqual(stale.exception.status_code, code)
        with patch.object(server, "open_local_target", return_value=str(movie)) as opener:
            for name, params in (("open", server.OpenExport(**arg)),
                                 ("seek-copy", server.SeekCopy(**arg, mode="encode")),
                                 ("inspect", server.ExportSelection(**arg)),
                                 ("delete", server.ExportSelection(**arg))):
                with self.subTest(action=name), self.assertRaises(HTTPException) as stale:
                    routes["/api/exports/" + name](params, "demo")
                self.assertEqual(stale.exception.status_code, 409)
            opener.assert_not_called()
            self.assertEqual(movie.read_bytes(), b"new")
            routes["/api/exports/open"](server.OpenExport(**current, action="file"), "demo")
            opener.assert_called_once_with(movie, "file")

    def test_old_file_index_read_is_scoped_lazy_and_not_a_verification(self):
        movie = self.folder / "old.mp4"
        movie.write_bytes((self.spec.parent / "clip.mp4").read_bytes())
        app = server.create_app(self.spec, tasks=self.root)
        call = next(r.endpoint for r in app.routes if r.path == "/api/exports/inspect")
        body = server.ExportSelection(relPath=movie.name, mtime=movie.stat().st_mtime)
        with patch.object(export_catalog, "_index_summary", wraps=export_catalog._index_summary) as read:
            item, = export_catalog.list_exports(self.spec)
            self.assertNotIn("quality", item)
            read.assert_not_called()
            result = call(body, "demo")
            self.assertEqual(result["width"], 160)
            self.assertGreater(result["keyframes"], 0)
            self.assertNotIn("pass", result)
            media = next(r.endpoint for r in app.routes if r.path == "/api/exports/media")
            params = item["relPath"], item["fileVersion"], "demo"
            stream = media(*params)
            self.assertEqual(stream.headers["accept-ranges"], "bytes")
            self.assertEqual(stream.headers["cross-origin-resource-policy"], "same-origin")
            still = media(*params, 0)
            self.assertTrue(still.body.startswith(b"\x89PNG"))
            for index in (-1, result["frames"]):
                with self.assertRaises(HTTPException) as outside:
                    media(*params, index)
                self.assertEqual(outside.exception.status_code, 416)
        for rel, status in (("../project/clip.mp4", 404), (movie.name, 409)):
            with self.assertRaises(HTTPException) as raised:
                call(server.ExportSelection(relPath=rel, mtime=0), "demo")
            self.assertEqual(raised.exception.status_code, status)

    def test_decline_mp4_with_bad_index_and_detect_large_atoms(self):
        pending = self.folder / ".pending.mp4"
        target = self.folder / "final.mp4"
        index = struct.pack(">I4s", 8, b"moov")
        frames = struct.pack(">I4s", 8, b"mdat")
        large = struct.pack(">I4sQ", 1, b"free", 16)
        for prefix in (b"", large):
            pending.write_bytes(prefix + index + frames)
            self.assertTrue(fast_start(pending))
            pending.write_bytes(prefix + frames + index)
            self.assertFalse(fast_start(pending))
        for blob in (large[:12], large[:-1] + b"\x03", b"\x00" * 8, b"bad"):
            pending.write_bytes(blob)
            self.assertFalse(fast_start(pending))
        for key, bad in (("shortGop", False), ("fastStart", False), ("pixelFormat", "yuv444p")):
            video = dict(shortGop=True, fastStart=True, pixelFormat="yuv420p", codec="h264")
            video[key] = bad
            with self.assertRaisesRegex(ValueError, "MP4"):
                publish_movie(pending, target, {"pass": True, "video": video})
            self.assertFalse(target.exists() or target.with_suffix(".verify.json").exists())

    def test_undo_is_scoped_and_never_overwrites_late_movie_or_report(self):
        movie = self.folder / "剧情.mp4"
        movie.write_bytes(b"original")
        report = movie.with_suffix(".verify.json")
        atomic_json(report, {"video": {}, "fullDecode": {}, "path": str(movie)})
        original = report.read_bytes()
        trash = export_catalog.ExportTrash()
        location = trash.move(self.folder, "demo", movie)
        token = trash.latest("demo")["token"]
        self.assertEqual(location.read_bytes(), b"original")
        with self.assertRaises(HTTPException):
            trash.restore(self.folder, "demo/versions/b", token)
        for late in (movie, report):
            late.write_bytes(b"late")
            with self.assertRaises(HTTPException):
                trash.restore(self.folder, "demo", token)
            self.assertEqual(late.read_bytes(), b"late")
            late.unlink()
            self.assertFalse(movie.exists() or report.exists())
        trash.restore(self.folder, "demo", token)
        self.assertEqual(report.read_bytes(), original)
        self.assertIsNone(trash.latest("demo"))
        self.assertFalse(location.parent.exists())
        with self.assertRaises(HTTPException):
            trash.restore(self.folder, "demo", token)

    def test_mismatched_report_survives_and_second_move_failure_rolls_back(self):
        movie = self.folder / "film.mov"
        movie.write_bytes(b"new")
        report = movie.with_suffix(".verify.json")
        atomic_json(report, {"video": {}, "fullDecode": {}, "path": str(movie.with_suffix(".mp4"))})
        trash = export_catalog.ExportTrash()
        trash.move(self.folder, "demo", movie)
        self.assertTrue(report.is_file())
        trash.restore(self.folder, "demo", trash.latest("demo")["token"])
        atomic_json(report, {"video": {}, "fullDecode": {}, "path": str(movie)})
        publish = export_catalog.publish_new

        def fail(src, dst):
            if src == report:
                raise PermissionError("in use")
            publish(src, dst)

        with patch.object(export_catalog, "publish_new", side_effect=fail), self.assertRaises(PermissionError):
            trash.move(self.folder, "demo", movie)
        self.assertEqual(movie.read_bytes(), b"new")
        self.assertTrue(report.is_file())
        self.assertIsNone(trash.latest("demo"))

    def test_zip_listing_cached_by_file_and_bad_archives_skipped(self):
        path = self.folder / "project.zip"
        tmp = self.folder / "pending"
        (self.folder / "other.zip").write_bytes(b"unrelated file")
        for mode in ("light", "full"):
            with zipfile.ZipFile(tmp, "w") as archive:
                archive.writestr("bundle-manifest.json", json.dumps(dict(format="motionforge-bundle", mode=mode)))
            os.replace(tmp, path)
            with patch.object(zipfile, "ZipFile", wraps=zipfile.ZipFile) as probe:
                for _ in range(4):
                    item, = export_catalog.list_exports(self.spec)
                    self.assertEqual(item["format"], "bundle_" + mode)
                self.assertEqual(sum(c.args[0] == path for c in probe.call_args_list), 1)
