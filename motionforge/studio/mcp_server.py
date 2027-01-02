"""Stdio MCP server for MotionForge projects and Studio Lite lifecycle tools."""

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
from motionforge.studio.api_settings import APISettings, CATEGORIES


def _server_version() -> str:
    """Report the installed engine version instead of a hard-coded literal."""
    try:
        return package_version("motionforge")
    except PackageNotFoundError:
        return "0.0.0+unknown"


SERVER_VERSION = _server_version()

# Also visible to clients that discover tools without a repository skill.
CREATIVE_START = ("For creative work call wsmotion_workspace area=guides path=core with query=one decision "
                  "(CN/EN or ID). Reuse returned experience. If core is known, area=experience path=auto "
                  "with query. Skip routine edits. Advice and tools are optional, never permission.")


TOOLS = [
    {
        "name": "wsmotion_cut",
        "description": "Exact version. begin combines handoff, inspect summary:true and target/fields. revise uses since=begin cursor and requestId. Trial by default. Optional cameraMotion reads a shot and compares screen paths. describe topic for details. Export only on request.",
        "inputSchema": {
            "type": "object", "required": ["project"], "additionalProperties": False,
            "properties": {
                "project": {"type": "string", "minLength": 1},
                "port": {"type": "integer", "default": 8765},
                "request": {"type": "object", "properties": {
                    "action": {"type": "string", "default": "inspect"},
                    "target": {},
                    "summary": {"type": "boolean"},
                    "episode": {"type": "string"},
                    "stage": {"type": "string"},
                    "full": {"type": "boolean"},
                    "fields": {"type": "array", "items": {"type": "string"}},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                    "revision": {"type": "integer"}, "dryRun": {"type": "boolean"},
                    "verify": {"type": "boolean", "description": "Compact disk readback after edit/apply with requestId"},
                    "check": {"type": "boolean", "description": "Validate and sample after verified write. Default true for revise."},
                    "edits": {"type": "array", "items": {"type": "object"}}
                }}
            }
        }
    },
    {
        "name": "wsmotion_api_settings_read",
        "description": "Check enabled, available and selected account. Use python -m motionforge dreamina for Dreamina CLI. No secrets.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "wsmotion_api_settings_update",
        "description": "Save, test enabled or delete by id. Only users enable providers and enter keys in Studio.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "additionalProperties": False,
            "properties": {
                "action": {"enum": ["save", "test", "delete"]},
                "id": {"type": ["string", "null"]},
                "name": {"type": "string"},
                "kind": {"enum": ["atlas", "http"]},
                "categories": {"type": "array", "items": {"enum": list(CATEGORIES)}},
                "baseUrl": {"type": "string", "description": "HTTPS base URL for a custom HTTP provider."},
                "testPath": {"type": "string", "description": "Read-only GET path"},
                "apiKey": {"type": "string", "description": "Empty clears key"},
            },
        },
    },
    {
        "name": "wsmotion_project_validate",
        "description": "Validate schema, media and fonts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "ID or path, default latest",
                },
            },
        },
    },
    {
        "name": "wsmotion_project_contact_sheet",
        "description": "Preview. validate:true combines validation. since=edit before, fingerprint and coverage.nextOffset for changed frames, or start/end seconds.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "ID or path, default latest",
                },
                "autoCrop": {"type": "boolean", "description": "Compare previous sampled pixels"},
                "validate": {"type": "boolean", "description": "Check project first. Skip rendering if invalid."},
                "since": {"type": "string", "description": "context cursor for changed frames"},
                "fingerprint": {"type": "string", "description": "Require this saved document"},
                "offset": {"type": "integer", "minimum": 0, "description": "coverage.nextOffset with since"},
                "region": {"type": "array", "items": {"type": "number"}, "minItems":4, "maxItems":4,
                           "description": "Normalized left, top, right, bottom"},
                "times": {
                    "type": "array",
                    "items": {"type": "number"},
                    "description": "Seconds",
                },
                "start": {"type": "number"},
                "end": {"type": "number"},
                "count": {"type": "integer", "default": 8},
                "columns": {"type": "integer", "default": 4},
                "scale": {"type": "number", "default": 0.35},
                "maxEdge": {"type": "integer", "default": 1536, "description": "Cap sheet longest edge in px; 0 disables."},
            },
        },
    },
    {
        "name": "wsmotion_studio_start",
        "description": "Open Studio once. Return url if apiReady. No preflight or browser.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "ID or path, default latest",
                },
                "port": {"type": "integer", "default": 8765},
                "replace": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "wsmotion_studio_restart",
        "description": "Restart Studio. Clears undo history.",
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
        "description": "Running state only",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port": {"type": "integer", "default": 8765},
                "limit": {"type": "integer", "minimum": 0, "description": "Include diagnostics and N project IDs, 0 for all."},
            },
        },
    },
    {
        "name": "wsmotion_studio_stop",
        "description": "Stop Studio.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port": {"type": "integer", "default": 8765},
            },
        },
    },
]


TOOLS.append({
    "name": "wsmotion_workspace",
    "description": "Creative tasks: guides path=core query=one decision (CN/EN) includes optional advice + tools. If core is known: experience path=auto query=decision or path=map. Routine: omit query. settings path=access for apps and API pool. Never probe disabled apps. 3D: Three.js or Cinema first. continuity query=focus, sequence fields for entire timeline.",
    "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
        **{k:{"type":"string"} for k in ("area","project","path","since","query","resultId")},
        **{k:{"type":"integer"} for k in ("offset","limit","port")},
        "fields":{"type":"array","items":{"type":"string"}}
    }},
})


def _cut_schema():
    from motionforge.studio.cut_agent import ACTIONS
    props = TOOLS[0]["inputSchema"]["properties"]["request"]["properties"]
    props["action"]["enum"] = sorted(ACTIONS)
    for kind, names in {
        "string": "since ifFingerprint source file folder name key fingerprint quality mode layer job sessionId "
                  "commandId previewId audio episode stage requestId note versionId referenceFingerprint guard",
        "integer": "seq frames count", "number": "at seconds start end quotedCredits",
        "object": "options view change sets",
    }.items():
        for name in names.split():
            props[name] = {"type": kind}
    props["topic"] = {"type": "string", "description": "describe one action or edit op"}
    props["cards"] = {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 128}
    props["permission"] = {"enum": ["codex-cli-builtin-images"]}
    props["paths"] = {"type": "array", "items": {"type": "string"}}
    props["protect"] = {"type": "array", "items": {"type": "string"}}
    props["times"] = {"type": "array", "items": {"type": "number"}}
    props["files"] = {"type":"array","items":{"type":"object","required":["taskId","file"],
                      "properties":{"taskId":{"type":"string"},"file":{"type":"string"}}}}
    props["details"] = {"type": "boolean", "description": "Expanded output"}
    props["waitSeconds"] = {"type": "integer", "minimum": 0, "maximum": 30,
                            "description": "Only exportStatus and storyDraw mode=status"}
    props["solo"] = {}
    props["value"] = {"description": "Frame number, selection keys, zoom factor or panel name"}
    props["op"] = {"type": "string", "description": "Bin operation or seek/select/panel/zoom/play/pause/refresh"}
    for name, detail in {
        "view": "Initial URL parameters per describe.view", "fingerprint": "Latest project fingerprint",
        "versionId": "Exact id returned by versions, compared against the current timeline",
        "referenceFingerprint": "For compareVersion paging, use before.fingerprint from the first page",
        "key": "Bin key or stable selected timeline key", "file": "Local media or LUT path",
        "folder": "Bin folder", "at": "Position in seconds", "seconds": "Listen duration up to 60 s",
        "options": "Export format, fps, resolution, bitrateMbps, engine, firstFrame/lastFrame, mute, hideText, hiddenLayers, bgmVariants (one MP4 picture, multiple music mixes). See describe export.",
        "job": "Export job ID or WsMedia job_key for an authorized card batch",
        "change": "Review action with review revision, fingerprint, note id and optional frame/text",
    }.items():
        props[name]["description"] = detail


_cut_schema()

from motionforge.wsreview import tool_specs
TOOLS.extend(tool_specs())


for _tool in TOOLS:
    if _tool["name"] in {"wsmotion_studio_start", "wsmotion_studio_restart", "wsmotion_studio_status",
                         "wsmotion_project_validate", "wsmotion_project_contact_sheet", "wsmotion_api_settings_read"}:
        _tool["inputSchema"]["properties"]["details"] = {"type": "boolean"}


def advertised_tools():
    # A single open JSON request works for clients that support maps. Strict
    # clients can opt into the fully typed schema without a separate server.
    if os.environ.get("MOTIONFORGE_MCP_FULL") == "1":
        return TOOLS
    tool = TOOLS[0]
    schema = tool["inputSchema"]
    props = dict(schema["properties"], request={"type": "object", "additionalProperties": True})
    cut = dict(tool, inputSchema=dict(schema, properties=props),
               description="Exact version. begin = handoff + inspect summary:true + target/fields. revise with since=begin cursor, sets or edits, requestId. Trial by default. "
                           "edit dryRun, apply, facts, context, receipt, recover, describe topic. Export only on request.")
    return [cut, *TOOLS[1:]]


def _validation(data):
    keep = ("valid", "canvasIssues", "canvasAdvisories", "fontWarnings")
    from motionforge.agent_output import brief
    return brief({key: data[key] for key in keep if key in data and (key == "valid" or data[key])}, "validate")


def _call_tool(name: str, args: dict):
    if name.startswith("wsmotion_review_"):
        from motionforge.wsreview import execute
        return execute(name.removeprefix("wsmotion_review_"), **args)
    if name == "wsmotion_workspace":
        from motionforge.workspace import inspect
        return inspect(**args)
    if name == "wsmotion_cut":
        from motionforge.studio.cut_agent import execute
        return execute(args["project"], args.get("request"), int(args.get("port", 8765)))
    if name == "wsmotion_api_settings_read":
        settings = APISettings()
        data = settings.read()
        catalog = settings.catalog(data["pool"])
        if args.get("details"):
            return {**data, "catalog": catalog}
        keys = ("id", "name", "kind", "group", "categories", "models", "enabled", "available", "hasKey", "account", "browser")
        return {"pool": [{k: row[k] for k in keys if k in row} for row in data["pool"]], "catalog": catalog}
    if name == "wsmotion_api_settings_update":
        return APISettings().execute(args)
    port = int(args.get("port", 8765))
    if name == "wsmotion_project_validate":
        target, project_id, _ = mf_main.resolve_studio_target(args.get("project"), for_test=True)
        validation = mf_main.validate_project(target)
        return {"projectId": project_id, **(validation if args.get("details") else _validation(validation))}
    if name == "wsmotion_project_contact_sheet":
        target, project_id, _ = mf_main.resolve_studio_target(args.get("project"), for_test=True)
        result = mf_main.review_sheet(
            target, validate=args.get("validate", False),
            expected=args.get("fingerprint"), offset=args.get("offset", 0),
            times=args.get("times"), region=args.get("region"), since=args.get("since"),
            auto_crop=args.get("autoCrop", False),
            count=int(args.get("count") or 8),
            columns=int(args.get("columns") or 4),
            scale=float(args.get("scale") or 0.35),
            start=args.get("start"),
            end=args.get("end"),
            max_edge=1536 if args.get("maxEdge") is None else int(args.get("maxEdge")),
        )
        if not args.get("details"):
            return {"projectId": project_id, "output": result["output"], "times": result["times"],
                    **({"coverage": result["coverage"]} if "coverage" in result else {}),
                    **({"validation": _validation(result["validation"])} if "validation" in result else {}),
                    **({"scope": result["scope"]} if args.get("since") or args.get("autoCrop") or args.get("validate") else {})}
        return {"projectId": project_id, **result}
    if name in {"wsmotion_studio_start", "wsmotion_studio_restart"}:
        studio = mf_main.ensure_studio(
            args.get("project"),
            port=port,
            replace=name == "wsmotion_studio_restart" or bool(args.get("replace", False)),
            open_terminal=True,
        )
        ready = mf_main.studio_ready(studio)
        if args.get("details"):
            return {**studio, "apiReady": ready}
        out = {k: studio[k] for k in ("url", "action", "studioOutdated") if k in studio}
        if not ready:
            out["error"] = "Project not ready or mismatched. Check version and port."
        if not studio["validation"]["valid"]:
            out["validation"] = _validation(studio["validation"])
        return {**out, "apiReady": ready}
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
        if not args.get("details") and args.get("limit") is None:
            if not running:
                return {"running": False}
            if not isinstance(health, dict) or health.get("service") != "motionforge-studio":
                return {"running": False, "portBusy": True}
            return {"running": True, "studioOutdated": health.get("signature") != LOADED}
        from motionforge.studio.runtime import tasks_root, is_isolated_desktop
        all_projects = sorted(mf_main.task_projects(tasks_root()).keys(), reverse=True)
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
            "mcpIsolatedDesktop": is_isolated_desktop(),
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
                        "instructions": CREATIVE_START,
                    },
                })
            elif method == "ping":
                _send({"jsonrpc": "2.0", "id": msg_id, "result": {}})
            elif method == "tools/list":
                _send({"jsonrpc": "2.0", "id": msg_id, "result": {"tools": advertised_tools()}})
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
                            "content": [{"type": "text", "text": mf_main.error_text(error)}],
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
