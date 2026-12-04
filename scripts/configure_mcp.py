"""Generate workspace-local MCP configuration using the current Python environment."""

import json
import os
import sys
import tomllib
from pathlib import Path


def resolve_python(root: Path) -> Path:
    candidate = root / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    if candidate.is_file():
        return candidate
    return Path(sys.executable).resolve()


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    python_path = resolve_python(root)
    server = {
        "command": python_path.as_posix(),
        "args": ["-m", "motionforge.studio.mcp_server"],
        "env": {"PYTHONPATH": root.as_posix()},
    }

    codex_path = root / ".codex/config.toml"
    existing = codex_path.read_text(encoding="utf-8") if codex_path.exists() else ""
    parsed = tomllib.loads(existing)
    codex_text = (
        "[mcp_servers.wsmotion]\n"
        f"command = {json.dumps(python_path.as_posix(), ensure_ascii=False)}\n"
        'args = ["-m", "motionforge.studio.mcp_server"]\n\n'
        "[mcp_servers.wsmotion.env]\n"
        f"PYTHONPATH = {json.dumps(root.as_posix(), ensure_ascii=False)}\n"
    )
    servers = parsed.get("mcp_servers", {})
    outputs = {}
    if "wsmotion" not in servers:
        outputs[codex_path] = f"{existing.rstrip()}\n\n{codex_text}" if existing.strip() else codex_text
    elif servers["wsmotion"] != server:
        if set(parsed) != {"mcp_servers"} or set(servers) != {"wsmotion"}:
            print(f"已有自定义 Codex 配置。请在 {codex_path} 手动更新以下两节：\n{codex_text}", file=sys.stderr)
            return 1
        outputs[codex_path] = codex_text

    for target in (root / ".mcp.json", root / ".agents/plugins/wsmotion/mcp_config.json"):
        payload = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
        payload.setdefault("mcpServers", {})["wsmotion"] = server
        outputs[target] = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    for target, contents in outputs.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(contents, encoding="utf-8", newline="\n")
    print(f"Configured wsmotion MCP for {sys.platform}: {python_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
