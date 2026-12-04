"""Stdio MCP server exposing windowless MotionForge Studio Lite lifecycle tools."""

import importlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import motionforge.__main__ as mf_main
import motionforge.studio.server as studio_server


TOOLS = [
    {
        "name": "wsmotion_project_validate",
        "description": (
            "Agent-first project check: validate spec.json schema, asset files, and FontRegistry coverage "
            "and return project metadata without launching a browser."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Task ID (e.g. 20261204-1421-shishan-jinmao) or project path; defaults to latest task.",
                },
            },
        },
    },
    {
        "name": "wsmotion_project_contact_sheet",
        "description": (
            "Agent-first visual review: render a labeled multi-timestamp Skia contact sheet image "
            "into the project .cache directory so the Agent can inspect motion and layout directly with read_file "
            "instead of opening Studio Lite in a browser."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Task ID (e.g. 20261204-1421-shishan-jinmao) or project path; defaults to latest task.",
                },
                "times": {
                    "type": "array",
                    "items": {"type": "number"},
                    "description": "Optional explicit timestamps in seconds.",
                },
                "count": {"type": "integer", "default": 8},
                "columns": {"type": "integer", "default": 4},
                "scale": {"type": "number", "default": 0.35},
            },
        },
    },
    {
        "name": "wsmotion_studio_start",
        "description": (
            "Start or reuse the background MotionForge Studio Lite server on 127.0.0.1 for human user preview/delivery, "
            "verify target project loadability via API, and return the user delivery URL. "
            "Do NOT open this URL in a browser unless modifying Studio Web UI code."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Optional task ID (e.g. 20261204-1421-shishan-jinmao) or project path.",
                },
                "port": {"type": "integer", "default": 8765},
                "replace": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "wsmotion_studio_restart",
        "description": "Restart the background Studio Lite server with the latest code.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "port": {"type": "integer", "default": 8765},
            },
        },
    },
    {
        "name": "wsmotion_studio_status",
        "description": "Check Studio Lite server health, signature, and available task projects without opening a browser.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port": {"type": "integer", "default": 8765},
            },
        },
    },
    {
        "name": "wsmotion_studio_stop",
        "description": "Gracefully stop the background Studio Lite server.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port": {"type": "integer", "default": 8765},
            },
        },
    },
]


def _call_tool(name: str, args: dict):
    importlib.reload(studio_server)
    importlib.reload(mf_main)
    port = int(args.get("port") or 8765)
    if name == "wsmotion_project_validate":
        target, project_id, _ = mf_main.resolve_studio_target(args.get("project"))
        return {"projectId": project_id, **mf_main.validate_project(target)}
    if name == "wsmotion_project_contact_sheet":
        target, project_id, _ = mf_main.resolve_studio_target(args.get("project"))
        result = mf_main.render_contact_sheet(
            target,
            times=args.get("times"),
            count=int(args.get("count") or 8),
            columns=int(args.get("columns") or 4),
            scale=float(args.get("scale") or 0.35),
        )
        return {"projectId": project_id, **result}
    if name == "wsmotion_studio_start":
        target, project_id, _ = mf_main.resolve_studio_target(args.get("project"))
        validation = mf_main.validate_project(target)
        studio = mf_main.ensure_studio(
            args.get("project"),
            port=port,
            replace=bool(args.get("replace", False)),
            detach=True,
        )
        api_ready = False
        try:
            from urllib.parse import quote

            query = "" if project_id == "." else f"?project={quote(project_id, safe='')}"
            code, payload = mf_main._http_json(f"http://127.0.0.1:{port}/api/project{query}")
            api_ready = code == 200 and isinstance(payload, dict) and "spec" in payload
        except OSError:
            pass
        return {**studio, "apiReady": api_ready, "validation": validation}
    if name == "wsmotion_studio_restart":
        return mf_main.ensure_studio(args.get("project"), port=port, replace=True, detach=True)
    if name == "wsmotion_studio_status":
        running = mf_main._port_open(port)
        health = None
        if running:
            try:
                code, info = mf_main._http_json(f"http://127.0.0.1:{port}/api/health")
                if code == 200:
                    health = info
            except OSError:
                pass
        return {
            "running": running,
            "port": port,
            "health": health,
            "currentSignature": studio_server.studio_signature(),
            "mcpIsolatedDesktop": studio_server.is_isolated_desktop(),
            "projects": sorted(studio_server.task_projects(studio_server.TASKS).keys(), reverse=True),
        }
    if name == "wsmotion_studio_stop":
        if not mf_main._port_open(port):
            return {"stopped": False, "reason": "not running"}
        try:
            mf_main._http_json(f"http://127.0.0.1:{port}/api/shutdown", method="POST")
        except OSError:
            pass
        closed = mf_main._wait_port_closed(port, 4.0)
        return {"stopped": closed, "port": port}
    raise ValueError(f"Unknown tool: {name}")


def _send(payload: dict):
    line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()


def main():
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "notifications/initialized" or msg_id is None:
            continue
        try:
            if method == "initialize":
                version = params.get("protocolVersion") or "2024-11-05"
                _send({
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": version,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "wsmotion", "version": "1.0.0"},
                    },
                })
            elif method == "ping":
                _send({"jsonrpc": "2.0", "id": msg_id, "result": {}})
            elif method == "tools/list":
                _send({"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}})
            elif method == "tools/call":
                tool_name = params.get("name", "")
                tool_args = params.get("arguments") or {}
                try:
                    data = _call_tool(tool_name, tool_args)
                    _send({
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
                            "isError": False,
                        },
                    })
                except Exception as error:
                    _send({
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {
                            "content": [{"type": "text", "text": str(error)}],
                            "isError": True,
                        },
                    })
            else:
                _send({
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                })
        except Exception as error:
            _send({
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32603, "message": str(error)},
            })


if __name__ == "__main__":
    main()
