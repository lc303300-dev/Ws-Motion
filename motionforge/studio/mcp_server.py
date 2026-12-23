"""Stdio MCP server for MotionForge projects and Studio Lite lifecycle tools."""

import importlib
import json
import os
import sys
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import subprocess
from motionforge.studio.build_id import LOADED, studio_signature

import motionforge.__main__ as mf_main
import motionforge.studio.server as studio_server
from motionforge.studio.api_settings import APISettings, CATEGORIES


def _server_version() -> str:
    """Report the installed engine version instead of a hard-coded literal."""
    try:
        return package_version("motionforge")
    except PackageNotFoundError:
        return "0.0.0+unknown"


SERVER_VERSION = _server_version()


TOOLS = [
    {
        "name": "wsmotion_cut",
        "description": (
            "Agent-native Studio timeline for an explicit version. Start with {action:'inspect',summary:true} "
            "to get group/track outline before reading details via target:{group,track,type,range,at,search}, "
            "fields:[...], or limit/offset. Use edit with revision, edits (incl. shift/addLayer/clone/addAudio/setMeta), and optional dryRun "
            "for atomic undoable changes. For open tabs use sessions, state, control, extendSelected (dryRun first). "
            "See describe for versions, review and diagnostics. Export only on explicit user request. No browser required."
        ),
        "inputSchema": {
            "type": "object", "required": ["project"], "additionalProperties": False,
            "properties": {
                "project": {"type": "string", "minLength": 1},
                "port": {"type": "integer", "default": 8765},
                "request": {"type": "object", "properties": {
                    "action": {"type": "string", "default": "inspect"},
                    "target": {},
                    "summary": {"type": "boolean"},
                    "full": {"type": "boolean"},
                    "fields": {"type": "array", "items": {"type": "string"}},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                    "revision": {"type": "integer"}, "dryRun": {"type": "boolean"},
                    "edits": {"type": "array", "items": {"type": "object"}}
                }}
            }
        }
    },
    {
        "name": "wsmotion_api_settings_read",
        "description": "Discover the local Dreamina CLI and read the workspace API pool and per-provider enabled flags. Returns key presence, never key values.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "wsmotion_api_settings_update",
        "description": (
            "Manage the same API settings as Studio Lite. Save creates a profile without id or updates a profile by id. "
            "Only the user can enable providers in Studio. Test checks enabled providers only. Delete removes by id. "
            "Direct users to Studio Settings to enter private keys. Omit apiKey to keep an existing key."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "additionalProperties": False,
            "properties": {
                "action": {"enum": ["save", "test", "delete"]},
                "id": {"type": ["string", "null"], "description": "Pool profile identifier."},
                "name": {"type": "string", "description": "Display name for save."},
                "kind": {"enum": ["atlas", "http"], "description": "Provider type for save."},
                "categories": {"type": "array", "items": {"enum": list(CATEGORIES)}, "description": "Supported categories for save."},
                "baseUrl": {"type": "string", "description": "HTTPS base URL for a custom HTTP provider."},
                "testPath": {"type": "string", "description": "Read-only GET path under the base URL for a custom HTTP provider."},
                "apiKey": {"type": "string", "description": "Optional for save. An empty string clears the stored key."},
            },
        },
    },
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
                "start": {"type": "number", "description": "Optional window start in seconds when times omitted."},
                "end": {"type": "number", "description": "Optional window end in seconds when times omitted."},
                "count": {"type": "integer", "default": 8},
                "columns": {"type": "integer", "default": 4},
                "scale": {"type": "number", "default": 0.35},
                "maxEdge": {"type": "integer", "default": 1536, "description": "Cap sheet longest edge in px; 0 disables."},
            },
        },
    },
    {
        "name": "wsmotion_studio_start",
        "description": (
            "Start MotionForge Studio Lite in a visible terminal or reuse its existing foreground instance, "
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
        "description": "Restart Studio Lite with the latest code in its visible terminal.",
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
        "description": "Check Studio Lite server health, signature, and recent task projects without opening a browser.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port": {"type": "integer", "default": 8765},
                "limit": {"type": "integer", "default": 20, "description": "Max project IDs to return; 0 returns all."},
            },
        },
    },
    {
        "name": "wsmotion_studio_stop",
        "description": "Gracefully stop the Studio Lite server.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port": {"type": "integer", "default": 8765},
            },
        },
    },
]


def _cut_schema():
    from motionforge.studio.cut_agent import ACTIONS
    props = TOOLS[0]["inputSchema"]["properties"]["request"]["properties"]
    props["action"]["enum"] = sorted(ACTIONS)
    for kind, names in {
        "string": "source file folder name key fingerprint quality mode layer job sessionId commandId previewId",
        "integer": "seq frames count", "number": "at seconds start",
        "object": "options view change",
    }.items():
        for name in names.split():
            props[name] = {"type": kind}
    props["solo"] = {}
    props["value"] = {"description": "Frame number, selection keys, zoom factor or panel name"}
    props["op"] = {"type": "string", "description": "Bin operation or seek/select/panel/zoom/play/pause/refresh"}
    for name, detail in {
        "view": "Initial URL parameters per describe.view", "fingerprint": "Latest project fingerprint",
        "key": "Bin key or stable selected timeline key", "file": "Local media or LUT path",
        "folder": "Bin folder", "at": "Position in seconds", "seconds": "Listen duration up to 60 s",
        "options": "Export format, fps, resolution, bitrateMbps, engine", "job": "Export job ID",
        "change": "Review action with review revision, fingerprint, note id and optional frame/text",
    }.items():
        props[name]["description"] = detail


_cut_schema()


def _call_tool(name: str, args: dict):
    if name == "wsmotion_cut":
        from motionforge.studio.cut_agent import execute
        return execute(args["project"], args.get("request"), int(args.get("port", 8765)))
    if name == "wsmotion_api_settings_read":
        return APISettings().read()
    if name == "wsmotion_api_settings_update":
        return APISettings().execute(args)
    port = int(args.get("port", 8765))
    if name == "wsmotion_project_validate":
        target, project_id, _ = mf_main.resolve_studio_target(args.get("project"), for_test=True)
        return {"projectId": project_id, **mf_main.validate_project(target)}
    if name == "wsmotion_project_contact_sheet":
        target, project_id, _ = mf_main.resolve_studio_target(args.get("project"), for_test=True)
        result = mf_main.render_contact_sheet(
            target,
            times=args.get("times"),
            count=int(args.get("count") or 8),
            columns=int(args.get("columns") or 4),
            scale=float(args.get("scale") or 0.35),
            start=args.get("start"),
            end=args.get("end"),
            max_edge=1536 if args.get("maxEdge") is None else int(args.get("maxEdge")),
        )
        return {"projectId": project_id, **result}
    if name in {"wsmotion_studio_start", "wsmotion_studio_restart"}:
        studio = mf_main.ensure_studio(
            args.get("project"),
            port=port,
            replace=name == "wsmotion_studio_restart" or bool(args.get("replace", False)),
            open_terminal=True,
        )
        base_url, separator, query = studio["url"].partition("?")
        api_ready = False
        try:
            code, payload = mf_main._http_json(f"{base_url}api/project{separator}{query}")
            api_ready = code == 200 and isinstance(payload, dict) and "spec" in payload
        except OSError:
            pass
        return {**studio, "apiReady": api_ready}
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
        all_projects = sorted(studio_server.task_projects(studio_server.TASKS).keys(), reverse=True)
        limit = 20 if args.get("limit") is None else int(args.get("limit"))
        projects = all_projects if limit <= 0 else all_projects[:limit]
        return {
            "running": running,
            "port": port,
            "health": health,
            "currentSignature": studio_signature(),
            "mcp": {"pid": os.getpid(), "python": sys.executable, "root": str(ROOT),
                    "loadedSignature": LOADED, "diskSignature": studio_signature()},
            "studioOutdated": health.get("signature") != LOADED if health else None,
            "mcpIsolatedDesktop": studio_server.is_isolated_desktop(),
            "projectCount": len(all_projects),
            "projects": projects,
            "omittedProjects": 0 if limit <= 0 else max(0, len(all_projects) - len(projects)),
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


def _close_worker(worker):
    try:
        worker.stdin.close()
    except BrokenPipeError:
        pass
    worker.wait(timeout=5)
    worker.stdout.close()


def main():
    # Keep the client connection. A child handles all subsequent requests after drift.
    worker = None
    active = LOADED
    try:
        for raw in sys.stdin.buffer:
            try:
                msg = json.loads(raw.decode("utf-8"))
                if not isinstance(msg, dict) or msg.get("id") is None:
                    continue
            except (ValueError, UnicodeError):
                continue
            try:
                disk = studio_signature()
                if disk != active:
                    if worker:
                        _close_worker(worker)
                        worker = None
                    worker = subprocess.Popen(
                        # Avoid stale timestamp-based .pyc on same-size rapid edits.
                        [sys.executable, "-B", "-X", "utf8", "-X", f"pycache_prefix={ROOT / 'tasks' / '_cache' / disk}",
                         "-m", "motionforge.studio.mcp_server", "--worker"],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=ROOT,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    active = disk
                if worker:
                    worker.stdin.write(raw.rstrip() + b"\n")
                    worker.stdin.flush()
                    response = json.loads(worker.stdout.readline().decode("utf-8"))
                    if response.get("id") != msg["id"]:
                        raise ValueError("MCP response id mismatch")
                    _send(response)
                else:
                    serve([raw])
            except Exception as exc:
                _send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32603,
                       "message": f"结果未知，请勿重放写入。重连 MCP 或用 python -m motionforge cut 核对工程: {exc}"}})
                active = None
    finally:
        if worker:
            _close_worker(worker)


def serve(lines):
    for raw in lines:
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
            if studio_signature() != LOADED:
                raise RuntimeError("代码更新中，重连 MCP 或用 python -m motionforge cut 核对工程")
            if method == "initialize":
                version = params.get("protocolVersion") or "2024-11-05"
                _send({
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": version,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "wsmotion", "version": SERVER_VERSION},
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
                            "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}],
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
    serve(sys.stdin.buffer) if "--worker" in sys.argv else main()
