"""Keep the wheel's Agent entry point in sync with the editable workspace."""
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithWorkflow(build_py):
    def run(self):
        super().run()
        if not self.editable_mode:
            # workspace.guide indexes these alongside the packaged manuals.
            # Use the repository originals, never a second maintained copy.
            destination = Path(self.build_lib) / "knowledge" / "guides"
            self.mkpath(str(destination))
            for name in ("AGENTS.md", "AGENT-WORKFLOWS.md"):
                self.copy_file(name, str(destination / name))


setup(cmdclass={"build_py": BuildWithWorkflow})
