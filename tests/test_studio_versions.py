import os
import shutil
import stat
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from PIL import Image

from motionforge.__main__ import resolve_studio_target
from motionforge.handoff import handoff
from motionforge.io import atomic_json
from motionforge.studio import project_trash, server
from motionforge.versions import create_version, delivery_for, library_roots


class StudioVersions(unittest.TestCase):
    def setUp(self):
        cache = server.TASKS / "_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.tasks = Path(tmp.name).resolve()
        self.spec = self.tasks / "cut/project/spec.json"
        self.spec.parent.mkdir(parents=True)
        self.spec.write_bytes((server.TASKS / "_template/project/spec.json").read_bytes())
        self.routes = self.endpoints(self.spec)

    def endpoints(self, spec):
        app = server.create_app(spec, tasks=self.tasks)
        return {(route.path, next(iter(route.methods))): route.endpoint
                for route in app.routes if getattr(route, "methods", None)}

    def test_covers_follow_versions_and_changed_media_without_opening_editors(self):
        cover = self.routes["/api/projects/cover", "GET"]
        self.assertEqual(cover("cut").status_code, 204)
        sample = delivery_for(self.spec) / "sample.jpg"
        sample.parent.mkdir()
        Image.new("RGB", (800, 400), "green").save(sample)
        self.assertEqual(Image.open(BytesIO(cover("cut").body)).size, (640, 320))
        art = self.spec.parent / "art.png"
        Image.new("RGB", (128,128), "red").save(art)
        data = server.read_spec(self.spec)
        data["assets"] = {"art": {"type": "image", "src": art.name}}
        data["compositions"]["main"]["layers"] = [{"id": "img", "type": "image", "assetId": "art"}]
        create_version(self.spec, "封面", document=data)
        key = "cut/versions/封面"
        with patch.object(server, "StudioProject", side_effect=AssertionError("editor opened")):
            first = cover(key)
            self.assertEqual(first.media_type, "image/jpeg")
            self.assertEqual(Image.open(BytesIO(first.body)).size, (640, 360))
            with patch("motionforge.studio.covers.render_cover", side_effect=AssertionError("cache miss")):
                self.assertEqual(first.body, cover(key).body)
            Image.new("RGB", (256,128), "blue").save(art)
            self.assertNotEqual(first.body, cover(key).body)
        self.routes["/api/versions/delete", "POST"](server.VersionTarget(versionId=key), "cut")
        for target in (key, "cut/versions/../other", "missing"):
            with self.assertRaises(HTTPException):
                cover(target)

    def test_edit_undo_reopen_and_handoff(self):
        original = self.spec.read_bytes()
        make = self.routes["/api/versions", "POST"]
        key = make(server.NewVersion(name="更快 + 1", revision=0))["id"]
        alternate = self.spec.with_name("spec.v-更快 + 1.json")
        self.assertEqual(key, "cut/versions/更快 + 1")
        get = self.routes["/api/project", "GET"]
        self.assertEqual(get(key)["outputName"], get("cut")["outputName"] + " - 更快 + 1")
        versions = self.routes["/api/versions", "GET"](key)["versions"]
        self.assertEqual(versions[1]["id"], key)
        for version in versions:
            self.assertEqual(version["mtime"], Path(version["path"]).stat().st_mtime)
        self.assertEqual(len(self.routes["/api/projects", "GET"]()["projects"]), 1)
        edit = server.Patch(revision=0, operations=[{"op": "replace", "path": "/meta/title", "value": "试剪"}])
        self.routes["/api/spec/patch", "POST"](edit, key)
        self.assertEqual(handoff(key, self.tasks)["paths"]["spec"], str(alternate))
        self.assertEqual(handoff("cut", self.tasks)["versions"][1]["id"], key)
        self.assertEqual(self.spec.read_bytes(), original)
        child = make(server.NewVersion(name="再试", revision=1), key)["id"]
        self.routes["/api/undo", "POST"](server.Revision(revision=1), key)
        self.assertFalse(self.routes["/api/project", "GET"]("cut")["canUndo"])
        self.assertEqual(self.routes["/api/project", "GET"](child)["spec"]["meta"]["title"], "试剪")
        reopened = self.endpoints(alternate)
        self.assertEqual(reopened["/api/project", "GET"]()["projectId"], key)
        self.assertEqual(reopened["/api/projects", "GET"]()["initial"], key)
        with patch.object(server, "TASKS", self.tasks):
            self.assertEqual(resolve_studio_target(key)[0], alternate)
            self.assertEqual(resolve_studio_target(alternate)[1], key)
        self.assertEqual(self.spec.read_bytes(), original)

    def test_duplicate_invalid_and_stale(self):
        create_version(self.spec, "Jazz")
        with self.assertRaises(FileExistsError):
            create_version(self.spec, "jazz")
        for name in ("../switch", "主版本", "a/b", "a\\b", "", "name.", "bad:stream"):
            with self.assertRaises(ValueError):
                create_version(self.spec, name)
        with self.assertRaises(HTTPException) as error:
            self.routes["/api/versions", "POST"](server.NewVersion(name="过期", revision=42))
        self.assertEqual(error.exception.status_code, 409)
        for key in ("cut/versions/", "cut/versions/../other", "cut/versions/unknown"):
            with self.assertRaises(HTTPException):
                self.routes["/api/project", "GET"](key)
        self.assertEqual(len(list(self.spec.parent.iterdir())), 2)

    def test_project_recycle_across_restart_restores_group_without_overwriting(self):
        old = "_archive/2025/old"
        for key in (old, "keep"):
            file = self.tasks / key / "project/spec.json"
            file.parent.mkdir(parents=True)
            file.write_bytes(self.spec.read_bytes())
        atomic_json(self.tasks / old / "task.json", {"sourceTask": "cut"})
        create_version(self.spec, "长版")
        file = self.tasks / "cut/04-deliver/master.mp4"
        file.parent.mkdir()
        file.write_bytes(b"existing")
        delete = self.routes["/api/projects/trash", "POST"]
        with self.assertRaises(HTTPException):
            delete(server.DeleteProject(projectId="cut", taskIds=["cut"]))
        result = delete(server.DeleteProject(projectId="cut", taskIds=["cut", old]))
        self.assertEqual(result["nextProjectId"], "keep")
        self.assertFalse(file.exists())
        after = self.endpoints(self.tasks / "keep/project/spec.json")
        row, = after["/api/projects/trash", "GET"]()["projects"]
        self.assertEqual(row["versions"], 3)
        self.assertEqual(row["token"], result["token"])
        selection = project_trash.TrashSelection(**row)
        restore = after["/api/projects/restore", "POST"]
        with self.assertRaises(HTTPException):
            restore(selection.model_copy(update=dict(taskIds=["cut"])))
        self.spec.parent.mkdir(parents=True)
        self.spec.write_bytes(b"new")
        with self.assertRaises(HTTPException):
            restore(selection)
        self.assertEqual(self.spec.read_bytes(), b"new")
        self.assertFalse((self.tasks / old).exists())
        self.spec.unlink()
        self.spec.parent.rmdir()
        self.spec.parent.parent.rmdir()
        restore(selection)
        self.assertEqual(file.read_bytes(), b"existing")
        self.assertTrue((self.tasks / old / "project/spec.json").is_file())
        self.assertTrue((self.spec.parent / "spec.v-长版.json").is_file())
        self.assertFalse(after["/api/projects/trash", "GET"]()["projects"])
        with self.assertRaises(HTTPException):
            after["/api/projects/purge", "POST"](selection)
        self.assertTrue(file.exists())

    def test_recycle_blocks_unsafe_receipts_and_only_purges_members(self):
        trash = project_trash.ProjectTrash(self.tasks)
        choice = trash.put("试剪", ["cut"])
        folder = trash.root / choice.token
        receipt = folder / "receipt.json"
        original = receipt.read_bytes()
        other = folder / "items/not-confirmed"
        other.mkdir()
        for key in ["../keep", "golden", "_archive/year/..", "C:/work", "."]:
            atomic_json(receipt, dict(title="test", token=choice.token, taskIds=[key], deletedAt=0))
            self.assertFalse(trash.entries())
            with self.assertRaises(HTTPException):
                trash.purge(choice.model_copy(update={"taskIds":[key]}))
        receipt.write_bytes(original)
        trash.purge(choice)
        self.assertTrue(other.is_dir())
        self.assertFalse((folder / "items/cut").exists())
        self.assertEqual(trash.entries(), [])

    def test_recycle_legacy_interruption_can_restore(self):
        folder = self.tasks / ("_deleting-" + "1"*32)
        folder.mkdir()
        self.spec.parent.parent.rename(folder / "cut")
        before = (folder / "cut/project/spec.json").read_bytes()
        trash = project_trash.ProjectTrash(self.tasks)
        row, = trash.entries()
        self.assertTrue(row["interrupted"])
        choice = project_trash.TrashSelection(**row)
        self.assertFalse(self.spec.exists())
        self.assertEqual(trash.restore(choice), ["cut"])
        self.assertEqual(self.spec.read_bytes(), before)
        self.assertFalse(folder.exists())

    def test_legacy_purge_only_removes_confirmed_directories(self):
        folder = self.tasks / ("_deleting-" + "2"*32)
        folder.mkdir()
        self.spec.parent.parent.rename(folder / "cut")
        # A newer project at the original location must survive the purge.
        self.spec.parent.mkdir(parents=True)
        self.spec.write_bytes(b"new")
        other = folder / "unrelated.txt"
        other.write_bytes(b"keep")
        listing = self.routes["/api/projects/trash", "GET"]
        purge = self.routes["/api/projects/purge", "POST"]
        row, = listing()["projects"]
        choice = project_trash.TrashSelection(**row)
        with self.assertRaises(HTTPException):
            purge(choice.model_copy(update={"taskIds":["another"]}))
        self.assertTrue((folder / "cut/project/spec.json").is_file())
        self.assertEqual(purge(choice), {"purged":["cut"]})
        self.assertFalse((folder / "cut").exists())
        self.assertEqual(self.spec.read_bytes(), b"new")
        self.assertEqual(other.read_bytes(), b"keep")
        self.assertFalse(listing()["projects"])

    def test_legacy_purge_failure_leaves_retryable_receipt(self):
        folder = self.tasks / ("_deleting-" + "3"*32)
        folder.mkdir()
        self.spec.parent.parent.rename(folder / "cut")
        trash = project_trash.ProjectTrash(self.tasks)
        choice = project_trash.TrashSelection(**trash.entries()[0])

        def interrupted(path, **kwargs):
            (path / "project/spec.json").unlink(missing_ok=True)
            raise PermissionError("locked")

        with (patch.object(project_trash.shutil, "rmtree", interrupted),
              patch.object(project_trash.time, "sleep"), patch.object(project_trash.gc, "collect"),
              self.assertRaises(HTTPException)):
            trash.purge(choice)
        row, = trash.entries()
        self.assertTrue(row["blocked"])
        self.assertEqual(row["taskIds"], ["cut"])
        self.assertFalse(row["interrupted"])
        trash.purge(project_trash.TrashSelection(**row))
        self.assertFalse(trash.entries())
        self.assertFalse(folder.exists())

    @unittest.skipUnless(os.name == "nt", "Windows read-only attribute")
    def test_delete_project_with_readonly_reference(self):
        ref = self.tasks / "cut/01-ref/只读文案.docx"
        ref.parent.mkdir()
        ref.write_bytes(b"sample")
        ref.chmod(stat.S_IREAD)
        delete = self.routes["/api/projects/delete", "POST"]
        result = delete(server.DeleteProject(projectId="cut"))
        self.assertEqual(result["deleted"], "cut")
        self.assertFalse((self.tasks / "cut").exists())
        self.assertFalse(list(self.tasks.glob("_deleting-*")))

    @unittest.skipUnless(os.name == "nt", "Windows read-only attribute")
    def test_readonly_retry_preserves_shared_file(self):
        original = self.tasks / "shared.docx"
        original.write_bytes(b"shared")
        ref = self.tasks / "cut/shared.docx"
        os.link(original, ref)
        original.chmod(stat.S_IREAD)
        try:
            with self.assertRaises(PermissionError):
                shutil.rmtree(self.tasks / "cut", onerror=project_trash._retry_readonly_unlink)
            self.assertFalse(original.stat().st_mode & stat.S_IWRITE)
            self.assertEqual(original.read_bytes(), b"shared")
        finally:
            original.chmod(stat.S_IWRITE)

    def test_delete_group_requires_current_members_and_preserves_unrelated_tasks(self):
        old = "_archive/2025/old"
        for key in (old, "keep"):
            spec = self.tasks / key / "project/spec.json"
            spec.parent.mkdir(parents=True)
            spec.write_bytes(self.spec.read_bytes())
        atomic_json(self.tasks / old / "task.json", {"sourceTask": "cut"})
        routes = self.endpoints(self.tasks / old / "project/spec.json")
        listing = routes["/api/projects", "GET"]()["projects"]
        card = next(item for item in listing if item["id"] == "cut")
        self.assertTrue(card["canDelete"])
        self.assertEqual(card["taskIds"], [old, "cut"])
        delete = routes["/api/projects/delete", "POST"]
        for key, ids in [("cut", None), ("cut", ["cut", "keep"]), (old, [old])]:
            with self.assertRaises(HTTPException) as error:
                delete(server.DeleteProject(projectId=key, taskIds=ids))
            self.assertEqual(error.exception.status_code, 409)
        request = server.DeleteProject(projectId="cut", taskIds=card["taskIds"])
        rename = Path.rename

        def locked(path, target):
            if path == self.tasks / "cut":
                raise PermissionError("locked")
            return rename(path, target)

        with patch.object(Path, "rename", locked), self.assertRaises(HTTPException):
            delete(request)
        self.assertFalse(list(self.tasks.glob("_deleting-*")))
        self.assertTrue((self.tasks / old / "project/spec.json").is_file())
        self.assertTrue(self.spec.is_file())
        self.assertEqual(delete(request)["nextProjectId"], "keep")
        self.assertFalse((self.tasks / old).exists())
        self.assertFalse((self.tasks / "cut").exists())
        self.assertTrue((self.tasks / "keep/project/spec.json").is_file())

    def test_legacy_versions_share_one_entry_and_do_not_load_sibling_specs(self):
        legacy = self.tasks / "old/project/spec.json"
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(self.spec.read_bytes())
        atomic_json(self.tasks / "old/task.json", {"title": "旧剪辑", "sourceTask": "cut"})
        atomic_json(self.tasks / "cut/task.json", {"title": "短片"})
        atomic_json(self.tasks / "project-groups.json", {"labels": {"old": "快剪"}})
        routes = self.endpoints(self.spec)
        with patch("motionforge.versions.read_spec", side_effect=AssertionError("unexpected spec read")):
            listing = routes["/api/projects", "GET"]()["projects"]
            self.assertEqual([item["title"] for item in listing], ["短片"])
            self.assertEqual(routes["/api/versions", "GET"]("cut")["versions"], listing[0]["versions"])
        self.assertEqual(routes["/api/project", "GET"]("old")["versionName"], "快剪")
        self.assertEqual(handoff("old", self.tasks)["currentVersion"], "快剪")
        key = routes["/api/versions", "POST"](server.NewVersion(name="新配乐"), "old")["id"]
        self.assertEqual(routes["/api/project", "GET"](key)["groupId"], "cut")
        self.assertEqual(len(routes["/api/versions", "GET"]("cut")["versions"]), 3)
        with self.assertRaises(HTTPException):
            routes["/api/versions", "POST"](server.NewVersion(name="新配乐"), "cut")

    def test_project_references_are_shared_with_edits_and_prioritize_the_reference(self):
        edit = self.tasks / "edit/project/spec.json"
        edit.parent.mkdir(parents=True)
        edit.write_bytes(self.spec.read_bytes())
        atomic_json(self.tasks / "edit/task.json", {"sourceTask": "cut"})
        base_ref, edit_ref = self.tasks / "cut/01-ref", self.tasks / "edit/01-ref"
        base_ref.mkdir()
        edit_ref.mkdir()
        for file in (base_ref / "参考视频.mp4", base_ref / "BGM.mp4", edit_ref / "BGM.mp4", edit_ref / "补充.mov"):
            file.write_bytes(b"test")
        create_version(edit, "剪辑")
        routes = self.endpoints(edit)
        with patch("motionforge.studio.project_references.needs_proxy", return_value=True):
            for version in ("edit", "edit/versions/剪辑"):
                items = routes["/api/references", "GET"](project=version)["projectReferences"]
                self.assertEqual([i["title_zh"] for i in items], ["参考视频", "BGM", "补充"])
                self.assertTrue(items[0]["preview"]["original"].endswith("?project=cut"))
                self.assertTrue(items[0]["preview"]["playback"].endswith("&compatible=true"))
        serve = routes["/project-reference/{name}", "GET"]
        self.assertEqual(serve("参考视频.mp4", "cut").path, base_ref / "参考视频.mp4")
        with self.assertRaises(HTTPException):
            serve("../../cut/01-ref/参考视频.mp4", "edit")

    def test_export_history_and_library_grouping(self):
        alternate = create_version(self.spec, "鼓点")
        for path, name in ((self.spec, "original.mp4"), (alternate, "faster.mp4")):
            directory = delivery_for(path)
            directory.mkdir(parents=True)
            (directory / name).touch()
        get = self.routes["/api/exports", "GET"]
        self.assertEqual([x["name"] for x in get("cut")["exports"]], ["original.mp4"])
        self.assertEqual([x["name"] for x in get("cut/versions/鼓点")["exports"]], ["faster.mp4"])
        paths = {key: self.tasks / key / "project/spec.json" for key in ("cut", "two", "three", "four")}
        atomic_json(self.tasks / "two/task.json", {"sourceTask": "cut"})
        atomic_json(self.tasks / "project-groups.json", {"three": "two"})
        self.assertEqual(library_roots(self.tasks, paths), {"cut": "cut", "two": "cut", "three": "cut", "four": "four"})

    def test_delete_restore_active_and_legacy_versions(self):
        legacy = self.tasks / "old/project/spec.json"
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(self.spec.read_bytes())
        atomic_json(self.tasks / "old/task.json", {"title": "试剪", "sourceTask": "cut"})
        child = create_version(legacy, "鼓点")
        files = {p: p.read_bytes() for p in (self.spec, legacy, child)}
        routes = self.endpoints(legacy)
        remove = routes["/api/versions/delete", "POST"]
        old = server.VersionTarget(versionId="old")
        self.assertEqual(remove(old, "old")["nextProjectId"], "cut")
        self.assertEqual(routes["/api/project", "GET"]()["projectId"], "cut")
        self.assertEqual(routes["/api/project", "GET"]("old/versions/鼓点")["versionName"], "鼓点")
        with self.assertRaises(HTTPException) as gone:
            routes["/api/project", "GET"]("old")
        self.assertEqual(gone.exception.status_code, 410)
        remove(server.VersionTarget(versionId="old/versions/鼓点"), "cut")
        routes = self.endpoints(child)
        listing = routes["/api/versions", "GET"]()
        self.assertEqual([v["id"] for v in listing["versions"]], ["cut"])
        self.assertFalse(listing["versions"][0]["canDelete"])
        self.assertEqual(len(listing["deleted"]), 2)
        self.assertEqual(len(routes["/api/projects", "GET"]()["projects"][0]["versions"]), 1)
        for entry in listing["deleted"]:
            routes["/api/versions/restore", "POST"](server.VersionTarget(versionId=entry["id"]), "cut")
        self.assertEqual(len(routes["/api/versions", "GET"]()["versions"]), 3)
        self.assertEqual(files, {p: p.read_bytes() for p in files})

    def test_never_delete_main_or_another_project(self):
        other = self.tasks / "other/project/spec.json"
        other.parent.mkdir(parents=True)
        other.write_bytes(self.spec.read_bytes())
        create_version(other, "试版")
        routes = self.endpoints(self.spec)
        for target in ("cut", "other", "other/versions/试版", "../cut", "cut/versions/missing"):
            with self.assertRaises(HTTPException):
                routes["/api/versions/delete", "POST"](server.VersionTarget(versionId=target), "cut")
        self.assertEqual(list(self.tasks.rglob(".deleted-versions.json")), [])
