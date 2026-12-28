"""Protect manual navigation in both the file browser and workspace API."""
import re
from pathlib import Path
import unittest
from urllib.parse import unquote

from motionforge.workspace import guide

ROOT = Path(__file__).resolve().parents[1]


class DocumentationTests(unittest.TestCase):
    def test_navigation(self):
        pages = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"),
                 *(ROOT / "knowledge" / "guides").rglob("*.md")]
        failures = []
        for page in pages:
            prose = re.sub(r"^```.*?^```", "", page.read_text(encoding="utf-8-sig"),
                           flags=re.MULTILINE | re.DOTALL)
            for link in re.findall(r"\]\(([^#?)\s]+)[^)]*\)", prose):
                if ":" in link or link.startswith("/"):
                    continue
                target = (page.parent / unquote(link)).resolve()
                if not target.is_relative_to(ROOT) or not target.exists():
                    failures.append((str(page.relative_to(ROOT)), link))
        self.assertEqual(failures, [])

    def test_legacy_manual_ids_and_current_index(self):
        names = guide("")
        for name in ("BLENDER", "CINEMA", "VIDEO-INDEX", "docs", "performance", "ANIMATION-SUPPORT", "THREE-STUDIO"):
            with self.subTest(name=name):
                self.assertIn(name, names)
                self.assertTrue(guide(f"{name}/0").startswith("# "))
        for invalid in ("../../README", "docs/studio/BLENDER", "VIDEO-INDEX/../README"):
            with self.assertRaises(ValueError):
                guide(invalid)
