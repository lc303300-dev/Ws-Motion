"""Keep the shared design principle visible at development entry points."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AgentFirstUI(unittest.TestCase):
    def test_development_instructions(self):
        for name in ("AGENTS.md", "architecture_blueprint.md", "AGENT-WORKFLOWS.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("主 Agent，轻用户", text)
            self.assertIn("增强能力，保留自主判断", text)


if __name__ == "__main__":
    unittest.main()
