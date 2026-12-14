"""The golden fixture is available to local regression tools only."""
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
        for name in ("golden", "_archive/2026-12/golden", "draft"):
            spec = self.tasks / name / "project/spec.json"
            spec.parent.mkdir(parents=True)
            spec.write_bytes(data)
        self.golden = self.tasks / "golden/project/spec.json"
        self.draft = self.tasks / "draft/project/spec.json"

    def test_discovery_and_explicit_paths(self):
        self.assertEqual(server.task_projects(self.tasks), {"draft": self.draft})
        self.assertEqual(handoff("golden", self.tasks)["result"], "not_found")
        with patch.object(server, "TASKS", self.tasks):
            self.assertEqual(resolve_studio_target()[0], self.draft)
            self.assertEqual(resolve_studio_target("golden", for_test=True)[0], self.golden)
            for target in ("golden", self.golden, self.golden.parent):
                with self.assertRaises(ValueError):
                    resolve_studio_target(target)
        with self.assertRaises(ValueError):
            server.create_app(self.golden, tasks=self.tasks)

    def test_studio_routes(self):
        app = server.create_app(self.draft, tasks=self.tasks)
        routes = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
        self.assertEqual([p["id"] for p in routes["/api/projects"]()["projects"]], ["draft"])
        with patch.object(server.shutil, "rmtree") as remove:
            for key in ("golden", "GOLDEN", "_archive/2026-12/golden", "../golden"):
                with self.assertRaises(HTTPException) as exc:
                    routes["/api/project"](project=key)
                self.assertEqual(exc.exception.status_code, 404)
                with self.assertRaises(HTTPException) as exc:
                    routes["/api/projects/delete"](server.DeleteProject(projectId=key))
                self.assertIn(exc.exception.status_code, (403, 404))
            remove.assert_not_called()
        self.assertTrue(self.golden.is_file())

