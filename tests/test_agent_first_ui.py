"""Keep the shared design principle visible at development entry points."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AgentFirstUI(unittest.TestCase):
    def test_development_instructions(self):
        for name in ("AGENTS.md", "architecture_blueprint.md", "AGENT-WORKFLOWS.md"):
            self.assertIn("主 Agent，轻用户", (ROOT / name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
