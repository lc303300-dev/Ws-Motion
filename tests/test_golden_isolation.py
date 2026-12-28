"""Tracked acceptance projects are available to local regression tools only."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from motionforge.__main__ import resolve_studio_target
from motionforge.handoff import handoff
from motionforge.studio import server


class GoldenIsolation(unittest.TestCase):
    def setUp(self):
        cache = server.TASKS / "_cache"
        cache.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(tmp.cleanup)
        self.tasks = Path(tmp.name).resolve()
        data = (server.TASKS / "golden/project/alpha.spec.json").read_bytes()
        self.keys = ("golden", "20261204-0745-handoff")
        self.archived = tuple("_archive/2026-12/" + name for name in self.keys)
        for name in (*self.keys, *self.archived, "draft"):
            spec = self.tasks / name / "project/spec.json"
            spec.parent.mkdir(parents=True)
            spec.write_bytes(data)
        self.draft = self.tasks / "draft/project/spec.json"

    def test_discovery_and_explicit_paths(self):
        self.assertEqual(server.task_projects(self.tasks), {"draft": self.draft})
        with patch.object(server, "TASKS", self.tasks):
            self.assertEqual(resolve_studio_target()[0], self.draft)
            for key in self.keys:
                self.assertEqual(handoff(key, self.tasks)["result"], "not_found")
                spec = self.tasks / key / "project/spec.json"
                self.assertEqual(resolve_studio_target(key, for_test=True)[:2], (spec, key))
                for target in (key, spec, spec.parent):
                    with self.assertRaises(ValueError):
                        resolve_studio_target(target)
                with self.assertRaises(ValueError):
                    server.create_app(spec, tasks=self.tasks)

    def test_studio_routes(self):
        app = server.create_app(self.draft, tasks=self.tasks)
        routes = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
        self.assertEqual([p["id"] for p in routes["/api/projects"]()["projects"]], ["draft"])
        with patch("motionforge.studio.project_trash.shutil.rmtree") as remove:
            for key in (*self.keys, *self.archived, "GOLDEN", "../golden", "20261204-0745-handoff/versions/试剪"):
                with self.assertRaises(HTTPException):
                    routes["/api/projects/cover"](key)
                with self.assertRaises(HTTPException):
                    routes["/api/spec/patch"](server.Patch(revision=0, operations=[]), key)
                with self.assertRaises(HTTPException) as exc:
                    routes["/api/project"](project=key)
                self.assertEqual(exc.exception.status_code, 404)
                with self.assertRaises(HTTPException) as exc:
                    routes["/api/projects/delete"](server.DeleteProject(projectId=key))
                self.assertIn(exc.exception.status_code, (403, 404))
                with self.assertRaises(HTTPException):
                    routes["/api/projects/trash"](server.DeleteProject(projectId=key))
            remove.assert_not_called()
        for key in self.keys:
            self.assertTrue((self.tasks / key / "project/spec.json").is_file())

