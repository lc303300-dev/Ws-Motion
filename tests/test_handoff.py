import json
import tempfile
import unittest
from pathlib import Path

from motionforge.handoff import handoff, quick_handoff


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class HandoffTests(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1] / "tasks/_cache"
        cache.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(prefix="handoff-", dir=cache)
        self.addCleanup(directory.cleanup)
        self.tasks = Path(directory.name)

    def test_lookup_active_and_archived_tasks_and_report_ambiguity(self):
        active = self.tasks / "active"
        archived = self.tasks / "_archive/2026-12/old"
        write_json(active / "task.json", {"title": "狮山金茂府｜何以自成单品 · 第二篇"})
        write_json(archived / "task.json", {"title": "狮山金茂府 · 第三篇", "aliases": ["第三篇"]})
        write_json(self.tasks / "_cache/copy/task.json", {"title": "第三篇"})
        (self.tasks / "TASKS.local.md").write_text(
            "| 已交付 | 狮山金茂府 · 第二篇 | [active](active/00-brief.md) | 巡检 |\n",
            encoding="utf-8",
        )

        self.assertEqual(handoff("狮山金茂府 第二篇", self.tasks)["task"]["key"], "active")
        self.assertEqual(handoff("第三篇", self.tasks)["task"]["key"], "_archive/2026-12/old")
        self.assertEqual(handoff("狮山金茂府", self.tasks)["result"], "ambiguous")
        self.assertEqual(handoff("不存在", self.tasks)["result"], "not_found")

    def test_context_reads_current_files(self):
        task = self.tasks / "active"
        write_json(task / "task.json", {"title": "观澜", "history": [{"note": "加快书写"}]})
        write_json(task / "02-work/intake.json", {"confirmed": True, "ratio": "9:16", "duration": 8})
        spec = {
            "meta": {"title": "Studio 工程名", "duration": 8},
            "compositions": {"main": {"layers": [
                {"id": "first", "group": "书写/上行", "in": 1, "out": 3},
                {"id": "second", "group": "书写/下行", "in": 2},
            ]}},
        }
        write_json(task / "project/spec.json", spec)
        (task / "00-brief.md").write_text("# 观澜\n\n## 当前接手状态\n加快书写", encoding="utf-8")

        context = handoff("Studio 工程名", self.tasks)
        self.assertIsNone(context["shotPlan"]["path"])
        write_json(task / "02-work/shot-plan.json", [])
        self.assertEqual(quick_handoff("active", tasks=self.tasks)["shotPlan"]["path"], "02-work/shot-plan.json")
        self.assertEqual(context["confirmedIntake"]["ratio"], "9:16")
        self.assertEqual(context["recentHistory"], [{"note": "加快书写"}])
        self.assertIn("当前接手状态", context["brief"])
        self.assertEqual(context["project"]["timeline"], [
            {"group": "书写", "start": 1, "end": 8, "exampleLayerIds": ["first", "second"]},
        ])

        spec["meta"]["duration"] = 9
        write_json(task / "project/spec.json", spec)
        self.assertEqual(handoff("active", self.tasks)["project"]["duration"], 9)
