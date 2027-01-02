import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from motionforge.shot_plan import review_plan, review_shot, summarize_plan


class ShotPlanTests(unittest.TestCase):
    def test_documented_cli(self):
        root = Path(__file__).resolve().parents[1]
        guide = (root / "knowledge/guides/shot-plan.md").read_text(encoding="utf-8")
        sample = json.loads(guide.split("```json")[1].split("```")[0])
        with tempfile.TemporaryDirectory(dir=root / "tasks") as tmp:
            path = Path(tmp) / "plan.json"
            for proposed, expected in (("dreamina", 0), ("motion", 1)):
                sample[0]["proposed"] = proposed
                path.write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")
                run = subprocess.run([sys.executable, "-m", "motionforge", "shot-plan", str(path)],
                                     cwd=root, capture_output=True, encoding="utf-8")
                self.assertEqual(run.returncode, expected, run.stderr)
                result = json.loads(run.stdout)
                self.assertEqual(result["shots"][0]["route"], "dreamina")
                self.assertEqual(result["needsReview"], ["p02"] if expected else [])

    shot = dict(id="p02", goal="双狮惊起群鸽", evidence="只有静图", check="落爪后起飞",
                covered=False, needs=["interaction", "graphics"], proposed="motion")

    def test_scene_and_post(self):
        result = review_shot(self.shot)
        self.assertEqual(result["route"], "dreamina")
        self.assertTrue(result["post"])
        self.assertIn("review", result)
        self.assertNotIn("review", review_shot(dict(self.shot, override="用户指定剪纸动画")))

    def test_routes(self):
        for need, route in (("material", "dreamina"), ("change", "dreamina"), ("space", "dreamina"),
                            ("performance", "dreamina"), ("graphics", "motion"), ("edit", "motion"),
                            ("geometry", "three")):
            shot = dict(self.shot, needs=[need])
            self.assertEqual(review_shot(shot)["route"], route)
            self.assertEqual(review_shot(dict(shot, covered=True))["route"], "reuse")

    def test_native_geometry_first_even_with_blender_and_no_disabled_override(self):
        from unittest.mock import patch
        shot = dict(self.shot, needs=["geometry", "graphics"], proposed="three")
        for permission in ("", "granted"):
            with patch("motionforge.studio.local_apps.permission", return_value=permission):
                native = review_shot(shot)
                self.assertEqual(native["route"], "three")
                self.assertNotIn("review", native)
                old = review_shot(dict(shot, proposed="blender", override="已有 .blend"))
                self.assertEqual("review" in old, not permission)
                self.assertEqual("override" in old, bool(permission))

    def test_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            path.write_text(json.dumps([self.shot]), encoding="utf-8")
            result = review_plan(path)
            self.assertEqual(result["needsReview"], ["p02"])
            self.assertEqual(result["overridden"], [])
            overridden = dict(self.shot, override="用户指定剪纸动画")
            path.write_text(json.dumps([overridden]), encoding="utf-8")
            result = review_plan(path)
            self.assertEqual(result["needsReview"], [])
            self.assertEqual(result["overridden"], ["p02"])
            for invalid in ([], [self.shot]*2, [dict(self.shot, needs=["unknown"])],
                            [dict(self.shot, covered="false")], [dict(self.shot, evidence="")]):
                path.write_text(json.dumps(invalid), encoding="utf-8")
                with self.assertRaises(ValueError):
                    review_plan(path)

    def test_summary_keeps_all_review_gates_and_selected_detail(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(dir=root / "tasks/_cache") as tmp:
            path = Path(tmp) / "plan.json"
            rows = [dict(self.shot, id=f"s{i}", proposed="dreamina") for i in range(80)]
            rows += [self.shot, dict(self.shot, id="p03", override="用户要求手绘效果")]
            path.write_text(json.dumps(rows), encoding="utf-8")
            full = review_plan(path)
            result = summarize_plan(full)
            self.assertEqual(result["total"], 82)
            self.assertEqual(result["needsReview"], ["p02"])
            self.assertEqual(result["overridden"], ["p03"])
            self.assertEqual(result["groups"][0]["post"], full["shots"][0]["post"])
            self.assertEqual(result["groups"][1]["review"], full["shots"][-2]["review"])
            self.assertLess(len(json.dumps(result)), len(json.dumps(full)) // 5)
            with self.assertRaisesRegex(ValueError, "找不到"):
                summarize_plan(full, ["bad"])
            run = subprocess.run([sys.executable, "-X", "utf8", "-m", "motionforge", "shot-plan",
                                  str(path), "--summary", "--shot", "p03"], cwd=root,
                                 capture_output=True, encoding="utf-8")
            self.assertEqual(run.returncode, 1, run.stderr)
            selected = json.loads(run.stdout)
            self.assertEqual(selected["needsReview"], ["p02"])
            self.assertEqual(selected["shots"], [full["shots"][-1]])
            again = subprocess.run([sys.executable, "-X", "utf8", "-m", "motionforge", "shot-plan",
                                    str(path), "--since", selected["cursor"], "--shot", "p03"], cwd=root,
                                    capture_output=True, encoding="utf-8")
            self.assertEqual(again.returncode, 1, again.stderr)
            repeat = json.loads(again.stdout)
            self.assertTrue(repeat["unchanged"])
            self.assertEqual(repeat["needsReview"], ["p02"])
            self.assertEqual(repeat["overridden"], ["p03"])
            self.assertNotIn("groups", repeat)
            self.assertNotIn("unchanged", review_plan(path, since=repeat["cursor"]))
            rows[0]["goal"] = "新目标但选型不变"
            path.write_text(json.dumps(rows), encoding="utf-8")
            self.assertNotIn("unchanged", review_plan(path, since=repeat["cursor"], selected=["p03"]))

    def test_covered_graphics_allows_motion_without_false_review(self):
        existing_clip = dict(
            id="p03", goal="已有实拍庭院视频仅更换标题", evidence="01-ref/yard.mp4 0-5s",
            check="原画面不变，新标题位置准确", covered=True, needs=["graphics"], proposed="motion",
        )
        result = review_shot(existing_clip)
        self.assertEqual(result["route"], "reuse")
        self.assertNotIn("review", result)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            path.write_text(json.dumps([existing_clip]), encoding="utf-8")
            plan = review_plan(path)
            self.assertEqual(plan["needsReview"], [])
            self.assertEqual(plan["overridden"], [])

        covered_scene = dict(existing_clip, needs=["interaction"], proposed="dreamina")
        self.assertIn("review", review_shot(covered_scene))
