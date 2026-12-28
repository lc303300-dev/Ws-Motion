import hashlib
import io
import os
import tempfile
import unittest
from unittest.mock import patch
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

    def test_source_lookup_reuses_names_but_rechecks_root_and_files(self):
        root = self.task / "camera"
        root.mkdir()
        config = self.task / "02-work/source-library.json"
        atomic_json(config, {"root": str(root)})

        def add(name):
            path = root / name
            path.touch()
            return path, hashlib.sha256(str(path).encode()).hexdigest()[:24]

        first, a = add("a.mp4")
        second, b = add("b.mp4")
        with patch.object(source_library, "_scan_sources", wraps=source_library._scan_sources) as scan:
            self.assertEqual(source_library.find_video(self.spec, a), first)
            self.assertEqual(source_library.find_video(self.spec, b), second)
            self.assertEqual(scan.call_count, 1)
            third, c = add("c.mov")
            self.assertEqual(source_library.find_video(self.spec, c), third)
            self.assertEqual(scan.call_count, 2)
            first.unlink()
            self.assertIsNone(source_library.find_video(self.spec, a))
            changed = self.task / "replacement"
            changed.mkdir()
            (changed / "b.mp4").touch()
            atomic_json(config, {"root": str(changed)})
            self.assertIsNone(source_library.find_video(self.spec, b))
            atomic_json(config, {"root": str(root)})
            self.assertEqual(source_library.find_video(self.spec, b), second)

    def test_source_frames_use_current_pts_and_validate_cached_catalog(self):
        from fastapi import HTTPException
        from motionforge.studio.server import create_app
        from tests.test_export_perf import _write_mp4

        root = self.task / "originals"
        root.mkdir()
        camera = root / "one.mp4"
        _write_mp4(camera)
        local = self.spec.parent / "local.mp4"
        _write_mp4(local)
        config = self.task / "02-work/source-library.json"
        atomic_json(config, {"root": str(root)})
        self.doc["assets"] = dict(clip=dict(type="video", src=local.name))
        self.doc["compositions"]["main"]["layers"] = [dict(id="cut", type="video", assetId="clip")]
        atomic_json(self.spec, self.doc)
        routes = {r.path: r.endpoint for r in create_app(self.spec, tasks=self.task).routes
                  if "GET" in getattr(r, "methods", [])}
        get = routes["/api/sources/{key}"]
        with patch.object(source_library, "_scan_sources", wraps=source_library._scan_sources) as scan:
            a, b = routes["/api/source-bin"]()["items"]
            self.assertEqual((a["name"], b["name"]), (camera.name, local.name))
            self.assertEqual(a["fps"], 10)
            self.assertEqual(get(b["id"], raw=True).path, local)
            for row in (a, b):
                for t, expected in ((.090, 50), (.10, 80), (.299, 110), (.399, 140)):
                    data = get(row["id"], t=t, thumb=True).body
                    with Image.open(io.BytesIO(data)) as frame:
                        self.assertAlmostEqual(frame.getpixel((1, 1))[0], expected, delta=5)
            self.assertEqual(scan.call_count, 1)
        stamp = camera.stat().st_mtime_ns
        replacement = root / "replacement.mp4"
        _write_mp4(replacement, 192, 108)
        os.utime(replacement, ns=(stamp, stamp))
        os.replace(replacement, camera)
        self.assertNotEqual(a["stamp"], routes["/api/sources"]()[0]["stamp"])
        with Image.open(io.BytesIO(get(a["id"], t=.10, thumb=True).body)) as frame:
            self.assertEqual(frame.size, (192, 108))
        config.unlink()
        with self.assertRaises(HTTPException) as missing:
            get(a["id"], t=.10, thumb=True)
        self.assertEqual(missing.exception.status_code, 404)
        self.doc["compositions"]["main"]["layers"] = []
        atomic_json(self.spec, self.doc)
        routes["/api/project"](brief=True)
        with self.assertRaises(HTTPException) as gone:
            get(b["id"], raw=True)
        self.assertEqual(gone.exception.status_code, 404)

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
        from motionforge.studio import source_bin
        key = rows[0]["id"]
        source_bin.organize(self.spec, dict(op="remove", key=key))
        self.assertEqual(len(source_bin.inventory(self.spec)["items"]), 1)
        self.assertIn(key, source_library.files(self.spec))
        source_bin.organize(self.spec, dict(op="restore", key=key))
        self.assertEqual(len(source_bin.inventory(self.spec)["items"]), 2)

    def test_bin_includes_referenced_videos_without_copying_or_reviving_removed_files(self):
        from motionforge.studio import source_bin
        from motionforge.studio.server import create_app
        from tests.test_export_perf import _write_mp4
        movie = self.spec.parent / "shot.mp4"
        _write_mp4(movie)
        self.doc["assets"] = {key: dict(type="video", src=movie.name) for key in ("a", "b")}
        self.doc["compositions"]["main"]["layers"] = [
            dict(id=str(i), type="video", assetId=key) for i,key in enumerate(("a","a","b"))]
        atomic_json(self.spec, self.doc)
        before = self.spec.read_bytes()
        app = create_app(self.spec, tasks=self.task)
        api = {r.path:r.endpoint for r in app.routes if "GET" in getattr(r,"methods",())}
        data = api["/api/source-bin"]()
        self.assertEqual(data, source_bin.inventory(self.spec))
        row, = data["items"]
        self.assertEqual(row["assetIds"], ["a","b"])
        self.assertEqual(row["src"], movie.name)
        self.assertEqual(row["folder"], "视频")
        self.assertEqual(row["duration"], .4)
        self.assertFalse(source_bin.manifest(self.spec).exists())
        key = row["id"]
        frame = api["/api/sources/{key}"]
        self.assertTrue(frame(key, thumb=True).body.startswith(b"\xff\xd8"))
        self.assertEqual(Path(frame(key, raw=True).path), movie)
        source_bin.organize(self.spec, dict(op="remove",key=key))
        self.assertEqual(api["/api/source-bin"]()["removed"], [row])
        self.assertEqual(api["/api/source-bin"]()["items"], [])
        source_bin.organize(self.spec, dict(op="restore",key=key))
        self.assertEqual(api["/api/source-bin"]()["items"], [row])
        self.assertEqual(self.spec.read_bytes(),before)
        self.assertFalse((self.spec.parent/"assets/bin").exists())

    def test_bin_collects_referenced_images_and_audio_without_import(self):
        import wave
        from motionforge.studio import source_bin
        Image.new("RGB", (16, 9)).save(self.spec.parent / "still.png")
        with wave.open(str(self.spec.parent / "sound.wav"), "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", ""))
            audio.writeframes(bytes(16000))
        self.doc["assets"] = dict(pic=dict(type="image",src="still.png"),
                                  unused=dict(type="image",src="other.png"),
                                  sound=dict(type="audio",src="sound.wav"))
        self.doc["compositions"]["main"]["layers"] = [
            dict(id=key,type="image",assetId="pic") for key in ("first","second")]
        self.doc["audio"] = dict(tracks=[dict(id="fx",group="SFX",assetId="sound",dur=1)])
        atomic_json(self.spec,self.doc)
        picture, audio = source_bin.inventory(self.spec)["items"]
        self.assertEqual((picture["kind"],picture["assetIds"]),("image",["pic"]))
        self.assertEqual((audio["kind"],audio["duration"]),("audio",1))
        self.assertFalse(source_bin.manifest(self.spec).exists())
        self.assertEqual([picture["folder"],audio["folder"]],["图片","音频"])
        source_bin.organize(self.spec, dict(op="rename",folder="图片",name="设计图"))
        self.assertEqual(source_bin.inventory(self.spec)["items"][0]["folder"],"设计图")
        source_bin.organize(self.spec, dict(op="move",key=picture["id"],folder=""))
        self.assertEqual(source_bin.inventory(self.spec)["items"][0]["folder"],"")

    def test_bin_prefers_registered_source_and_marks_missing_video_offline(self):
        from motionforge.studio import source_bin
        from tests.test_export_perf import _write_mp4
        root = self.task / "originals"
        root.mkdir()
        _write_mp4(root / "original.mp4")
        config = self.task / "02-work/source-library.json"
        config.parent.mkdir()
        atomic_json(config, {"root":str(root)})
        key, = source_library.original_files(self.spec)
        self.doc["assets"] = dict(v=dict(type="video",src="proxy.mp4",sourceKey=key),
                                  gone=dict(type="video",src="missing.mp4"))
        self.doc["compositions"]["main"]["layers"] = [
            dict(id="shot", type="video", assetId="v"),dict(id="lost",type="video",assetId="gone")]
        atomic_json(self.spec, self.doc)
        source, lost = source_bin.inventory(self.spec)["items"]
        self.assertEqual(source["id"],key)
        self.assertEqual(source["assetIds"],["v"])
        self.assertNotIn("src",source)
        self.assertTrue(lost["unavailable"])

    def test_source_bin_import_organize_and_reopen(self):
        import asyncio
        from fastapi import HTTPException, Request
        from motionforge.studio.server import create_app
        app = create_app(self.spec, tasks=self.task)
        api = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
        def upload(name, folder, data):
            async def receive():
                return {"type": "http.request", "body": data, "more_body": False}
            request = Request(dict(type="http", headers=[(b"content-type", b"application/octet-stream")]), receive)
            return asyncio.run(api["/api/source-bin/import"](request, name, folder))
        def edit(**values):
            return api["/api/source-bin"](values)
        read = next(r.endpoint for r in app.routes if r.path == "/api/source-bin" and "GET" in r.methods)
        path = self.task / "访谈.png"
        Image.new("RGB", (18, 12)).save(path)
        data = path.read_bytes()
        for name, folder, body in [("../bad.png","",data),("bad.png","../root",data),
                                   ("bad.png","",b""),("bad.exe","",data),("CON.png","",data)]:
            with self.assertRaises(HTTPException):
                upload(name, folder, body)
        key = upload(path.name,"花絮/场景",data)["id"]
        self.assertTrue(upload(path.name,"",data)["duplicate"])
        Image.new("RGB", (20, 12)).save(path)
        second = upload(path.name,"",path.read_bytes())["id"]
        self.assertNotEqual(key, second)
        self.assertEqual(read()["folders"], ["花絮","花絮/场景"])
        edit(op="rename",folder="花絮",name="走访")
        with self.assertRaises(HTTPException):
            edit(op="delete",folder="走访")
        edit(op="create",folder="",name="其他")
        edit(op="move",key=second,folder="其他")
        edit(op="move",key=second,folder="")
        edit(op="delete",folder="其他")
        from motionforge.studio.source_bin import inventory
        self.assertEqual(read(),inventory(self.spec.with_name("spec.v-副本.json")))
        self.assertEqual(next(r["folder"] for r in read()["items"] if r["id"]==key),"走访/场景")
        self.assertEqual(source_library.files(self.spec)[key][0].read_bytes(), data)
        self.assertEqual(read_spec(self.spec), self.doc)
        from tests.test_export_perf import _write_mp4
        from motionforge.studio.cut_edits import compile_edits
        movie = self.task / "演示.mp4"
        _write_mp4(movie)
        video = upload(movie.name,"走访",movie.read_bytes())["id"]
        row = next(r for r in read()["items"] if r["id"] == video)
        entry = dict(type="video", src=row["src"], duration=row["duration"], fps=row["fps"])
        updated, _, _, _ = compile_edits(self.doc, [dict(op="append", asset=video, sourceIn=0, sourceOut=.4)],
                                         bin_assets={video:entry})
        self.assertEqual(updated["compositions"]["main"]["layers"][-1]["assetId"], video)
        edit(op="remove",key=video)
        self.assertNotIn(video, {r["id"] for r in read()["items"]})
        self.assertEqual(inventory(self.spec.with_name("spec.v-副本.json"))["removed"], [row])
        edit(op="restore",key=video)
        self.assertIn(row, read()["items"])
        edit(op="remove",key=key)
        edit(op="delete",folder="走访/场景")
        self.assertFalse(upload(path.name,"新目录",data)["duplicate"])
        self.assertEqual(read()["removed"], [])
        self.assertEqual(next(r["folder"] for r in read()["items"] if r["id"]==key),"新目录")
        with self.assertRaises(HTTPException):
            edit(op="remove", key="../bad")
        self.assertEqual((self.spec.parent / updated["assets"][video]["src"]).read_bytes(),movie.read_bytes())
        self.assertEqual(read_spec(self.spec), self.doc)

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

