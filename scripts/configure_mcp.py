"""Generate local MCP config files (.mcp.json, plugin mcp_config.json, .codex/config.toml) for the current OS."""

import json
import os
import sys
from pathlib import Path


def resolve_python(root: Path) -> Path:
    candidate = root / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    if candidate.is_file():
        return candidate
    return Path(sys.executable).resolve()


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    python_path = resolve_python(root)
    mcp_payload = {
        "mcpServers": {
            "wsmotion": {
                "command": python_path.as_posix(),
                "args": ["-m", "motionforge.studio.mcp_server"],
                "env": {
                    "PYTHONPATH": root.as_posix(),
                },
            }
        }
    }
    encoded = json.dumps(mcp_payload, ensure_ascii=False, indent=2) + "\n"
    for target in (root / ".mcp.json", root / ".agents/plugins/wsmotion/mcp_config.json"):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(encoded, encoding="utf-8", newline="\n")

    codex_path = root / ".codex/config.toml"
    codex_path.parent.mkdir(parents=True, exist_ok=True)
    codex_text = (
        "[mcp_servers.wsmotion]\n"
        f"command = {json.dumps(str(python_path))}\n"
        'args = ["-m", "motionforge.studio.mcp_server"]\n\n'
        "[mcp_servers.wsmotion.env]\n"
        f"PYTHONPATH = {json.dumps(str(root))}\n"
    )
    codex_path.write_text(codex_text, encoding="utf-8", newline="\n")
    print(f"Configured wsmotion MCP for {sys.platform}: {python_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
