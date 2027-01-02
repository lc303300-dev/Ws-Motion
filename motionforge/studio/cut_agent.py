"""Browser-free CLI and MCP entry point for the version currently served by Studio."""
import base64
from collections import Counter
import json
import struct
import subprocess
import time
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode, quote
from uuid import uuid4

from motionforge.schema import Project
from .cut_edits import COMMANDS, TRACKS, compile_edits, select, summarize
from .cut_retime import PRESETS, number, snap
from . import motion_edits

COMPACT_ITEM_FIELDS = (
    "type", "group", "name", "text", "assetId", "enabled", "comment",
    "mediaStart", "playbackRate", "amount",
)
DEFAULT_INSPECT_CAP = 12
LIST_ACTIONS = {"evidence", "bin", "sources", "exports", "versions", "review", "luts"}
HEADER_ACTIONS = {"versions", "compareVersion", "review", "reviewChange", "exports", "exportStatus",
                  "cancelExport", "export", "saveVersion", "luts", "bin", "binEdit", "binImport"}

ACTIONS = {
    "story": "key full limit offset ifFingerprint",
    "drama": "episode stage full limit offset ifFingerprint",
    "ad": "episode stage full limit offset ifFingerprint",
    "storyInbox": "key mode full limit offset",
    "impact": "options full limit offset",
    "riskFrames": "target options edits since fingerprint limit offset",
    "cutPlan": "target options edits protect fingerprint limit offset",
    "referenceMotion": "options",
    "cameraMotion": "options fingerprint",
    "mixTrial": "options fingerprint",
    "cues": "options limit offset",
    "preflight": "options edits fingerprint limit offset",
    "reuse": "options full limit offset since",
    "storyFiles": "files revision fingerprint dryRun key job",
    "storyGenerate": "episode cards note revision fingerprint dryRun requestId previewId permission",
    "storyDraw": "key mode limit offset quotedCredits waitSeconds",
    "motion": "target paths times start end limit offset",
    "motionCheck": "target start end edits audio",
    "rhythm": "target start end",
    "context": "since limit offset", "extend": "frames sessionId requestId",
    "remember": "requestId fingerprint options", "receipt": "requestId", "recover": "requestId",
    "finishing": "options", "restoreEdit": "key revision fingerprint dryRun requestId",
    "begin": "target fields limit offset since mode",
    "facts": "target key limit offset since",
    "revise": "since edits sets revision fingerprint requestId protect dryRun previewId check",
    "apply": "edits revision fingerprint requestId protect verify check",
    "inspect": "target full summary fields limit offset ifFingerprint", "document": "", "sources": "", "source": "source at", "evidence": "", "luts": "file",
    "import": "revision fingerprint file start",
    "bin": "", "binImport": "file folder", "binEdit": "op folder name key",
    "edit": "edits dryRun revision fingerprint full requestId guard protect verify check",
    "undo": "revision fingerprint requestId", "redo": "revision fingerprint requestId",
    "preview": "at quality mode layer count", "listen": "at seconds solo", "view": "view",
    "export": "revision fingerprint options", "exports": "", "exportStatus": "job waitSeconds", "cancelExport": "job",
    "sessions": "", "state": "sessionId", "control": "sessionId seq commandId op value",
    "extendSelected": "sessionId seq key frames revision fingerprint dryRun previewId requestId",
    "versions": "", "compareVersion": "versionId offset limit fingerprint referenceFingerprint",
    "saveVersion": "revision fingerprint name", "review": "key since", "reviewChange": "change",
    "diagnostics": "", "describe": "topic",
}
for _action in LIST_ACTIONS:
    ACTIONS[_action] = (ACTIONS[_action] + " limit offset").strip()

VIEW = {
    "at": "seconds", "zoom": "1–64", "quality": "eighth|quarter|half|sharp",
    "engine": "gpu|skia", "ai": "smart|exact|manual|off", "tab": "shot|grade|media|lut|neural|speed|sound",
    "tool": "select|blade|before|after", "grade": "boolean", "wipe": "0–100",
    "left": "raw|base|ai", "right": "out|base|ai|skin",
    "magnet": "boolean", "snap": "boolean", "skim": "boolean",
    "marks": "seconds[]", "selected": "keys[]", "solo": "sound/music[]",
}


def _project_row(row, *, full=False, fields=None):
    if fields is not None:
        if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
            raise ValueError("fields 需要字符串数组")
        allowed = set(fields)
        return {**row, "item": {k: v for k, v in row["item"].items() if k in allowed}}
    if full:
        return row
    return {**row, "item": {k: v for k, v in row["item"].items() if k in COMPACT_ITEM_FIELDS}}


def dry_run_preview(updated, edits, changed, *, full=False):
    extra_fields = {
        k for e in edits
        if isinstance(e, dict) and e.get("op") in ("set", "clone") and isinstance(e.get("values"), dict)
        for k in e["values"]
    }
    rows = select(updated, changed)
    if full:
        proposed = rows
    else:
        only_set = all(e.get("op") == "set" for e in edits)
        keep = list(extra_fields if only_set else set(COMPACT_ITEM_FIELDS) | extra_fields)
        proposed = [_project_row(r, fields=keep) for r in rows[:DEFAULT_INSPECT_CAP]]
    preview = {"proposed": proposed}
    if any(e["op"].startswith("story") for e in edits):
        from .story import board
        shots = board(updated)
        preview["storyCount"] = len(shots)
        targets = {e.get("shot") or e.get("id") for e in edits if e["op"].startswith("story")}
        targets.update(job["shot"] for e in edits if e["op"]=="storyBatch" for job in e["jobs"])
        tasks = {e["taskId"] for e in edits if e["op"] == "storyResult"}
        episodes = {e["episode"].strip() for e in edits if e["op"].startswith("story") and e.get("episode")}
        if episodes:
            from .story_episode import index
            preview["drama"] = [row for row in index(updated) if row["name"] in episodes]
        relevant = [s for s in shots if s["id"] in targets or s["episode"] in episodes or
                    any(t["taskId"] in tasks for t in s["takes"]+s["resources"])]
        preview["story"] = [dict(id=s["id"], selected=s["selected"], takes=len(s["takes"]),
                                 resources=len(s["resources"]), layerId=s["layerId"])
                            for s in (relevant or shots)[:DEFAULT_INSPECT_CAP]]
    reports = {}
    for e in edits:
        if e.get("op") not in motion_edits.COMMANDS:
            continue
        target = e["target"]
        if isinstance(target, dict):
            ids = {r["key"] for r in select(updated, target)}
        else:
            ids = {target} if isinstance(target, str) else set(target)
        for row in rows[:DEFAULT_INSPECT_CAP]:
            pair = (row["key"], e["path"])
            if row["key"] in ids and pair not in reports and len(reports) < 24:
                try:
                    reports[pair] = motion_edits.report(row, e["path"], updated["meta"]["fps"], {})
                except (ValueError, IndexError, KeyError, ArithmeticError) as err:
                    reports[pair] = dict(key=row["key"], path=e["path"], warning=str(err))
    if reports:
        preview["motion"] = list(reports.values())
    if len(rows) > len(proposed):
        preview["omittedProposed"] = len(rows) - len(proposed)
    if any(isinstance(e, dict) and e.get("op") == "setMeta" for e in edits):
        preview["meta"] = updated["meta"]
    return preview


def describe():
    from . import story
    return {"actions": ACTIONS, "commands": COMMANDS, "tracks": TRACKS, "presets": PRESETS, "view": VIEW,
            **story.HELP,
            "drama": "List episode status or use episode and stage with full:true to read one script page, materials or storyboard. See storyDraft, storyCard, storyPublish.",
            "ad": "Read advertising spots. Pass episode=spot name and full:true. Stages: brief, execution (ordered rows), prompts, materials (scriptHash, active cards and reference warnings), groups (timing, actual refs and stale prompts). See knowledge/guides/ad.md. Edit with storyAd, storyDraft (brief), storyCardPlan, storyCard, storyPublish.",
            "story": "Read shots in plot order. Optional key = shot ID, full:true includes prompts and refs. URL opens the board.",
            "storyInbox": "Production desk. mode jobs (default), selections, dreamina (local receipts), audio, images, videos, deliveries. Optional key for taskId, submitId, assetId or exact export filename (hash-checked). Prompts and detailed tracks only with full:true.",
            "storyGenerate": "Studio CLI batch for 2–128 existing card IDs. Only on explicit user request. Pass episode, cards, revision, fingerprint and optional note. Preview first. If imageBatchEnabled is false, ask the user to enable Codex CLI in Settings. For dryRun:false echo requestId and previewId, permission=codex-cli-builtin-images. Check receipt with storyDraw, never resubmit.",
            "storyDraw": "key=receipt ID. mode status for counts only, waitSeconds 0-30 for active Studio jobs. queue for prompts and task IDs. manifest writes WsMedia input only with explicit paid receipts and verified quotedCredits. No submission.",
            "storyFiles": "Attach files:[{taskId,file}] for registered jobs in one transaction. For drama cards pass key=receipt id. A paid card receipt can use job=WsMedia job_key instead of files to collect completed slots. Requires revision and fingerprint. Defaults to dryRun:true.",
            **motion_edits.HELP,
            "impact": "Offline, read only. options:{episode,cards:[ID],kind?,delivery?} traces references, selections and timeline. options:{mode:recovery,key} checks original receipts. mode:drafts with groups for interrupted edits. No generation. See guides/story-impact.",
            "riskFrames": "Offline half-open windows via target, options:{episode,cards}, edits or since. options:{scan:true,budget:24} isolates layers. Separately, options:{compare:{frames:[11],scale:0.5,proxies:true,delivery:'name.mp4'}} compares Skia stages. Only frames required.",
            "cutPlan": "Offline, read only. Trial edits or target:[stable IDs] options:{shiftFrames}. Suggest a roll with left layer target and options:{minLeft,minRight,window?,events?,audio?} in project frames. protect IDs and duration. Inspect before committing with revise.",
            "referenceMotion": "options.reference and optional target: assetId,start,end,roi:[x,y,w,h] normalized. target may use layer:layer:id. Local movement comparison only. See guides/reference-motion.",
            "cameraMotion": "Read a shot locally. options.reference:{assetId or timeline:true,start,end} seconds. Optional subject/exclude:[x,y,w,h] in display fractions or calibrated focalWidth. target accepts a shot, {case:'R001',move:1} or {match:2} to find examples. See guides/camera-motion.",
            "mixTrial": "Opt in to local audio-only trial encoding. options:{firstFrame,lastFrame,targetDbtp,maxReductionDb,bgmVariants}. Review measured levels and attenuation before a separate edit or export. No timeline change.",
            "cues": "Local source cues. options.mode list, entries, plan or map. See guides/source-cues.",
            "cueSource": "Register a versioned transcript in source seconds. entries:[{id,start,end,text,status?}]. See guides/source-cues.",
            "cueFix": "Correct one source entry for all bound instances without a local override.",
            "cueBind": "Bind a source ID to a layer or standalone audio track. Pass source:null to remove the binding.",
            "cueOverride": "Customize text, style or visibility of an entry in only this instance. clear:true restores the source.",
            "preflight": "Offline delivery plan. options:{route:mp4|mov|webm|ae|premiere|jianying|preview,media:true}. Missing inputs, route limits and resources. Movie options include resumeMiB and colorTrial:true for a synthetic chart only. No export.",
            "reuse": "Version-bound results and scoped lessons. options.mode list, plan, record, learn, lessons or withdraw. No generation or export. See guides/reuse.",
            "shutter": "2D transform blur on one layer. angle:180, phase:0, samples:4 or clear:true. See guides/temporal-visuals.",
            "duckAudio": "Local dialogue-driven gain envelope. target=audio:id or list, voices=[audio:id]. depthDb is a positive reduction. See guides/mix-delivery.",
            "syncAudio": "Bind an SFX audio:id to layer:id, or layer:null to unlink. Speed and pitch follow source time. Optional mediaStart is the source in-point.",
            "transition": "Fixed-length overlap using handles. target and to are adjacent layer IDs. frames >= 3, kind dissolve or wipe-left/right/up/down. clear:true removes it.",
            "context": "Offline checkpoint. Pass previous cursor as since to get changes or unchanged.",
            "remember": "Persist one scoped fact with requestId, fingerprint and options:{kind:decision|observation|suggestion|withdraw,text,evidence?,targets?,focus?,keep?,shot?,supersedes?}. Grants no permissions.",
            "receipt": "Read a durable native requestId without replay, even offline.",
            "recover": "Verify a pending native requestId against disk. Never replays the edit.",
            "restoreEdit": "key=verified requestId. Trial by default. Commit with new requestId, dryRun:false, current revision and fingerprint. Preserves unrelated edits.",
            "finishing": "options.action list, bind, unlink, observe, prepare, result, recover, history, shot, candidate, returns or package. Local evidence only. See guides/finishing.",
            "begin": "Exact ID. Handoff + inspect summary + optional target/fields. Same query: since=cursor, mode=delta to merge changes into a known page. Resolve needsReview and omittedFields before editing.",
            "facts": "Active decisions, observations and suggestions. target includes global and protected constraints. key retrieves one record by requestId. Page with offset, reuse since=cursor.",
            "revise": "Authorized edits only. since=begin cursor pins revision/fingerprint. Pass requestId and sets:{stableID:{field:value}} or edits. Trial by default. dryRun:false can commit simple text/audio or return dryRun:true. Review before echoing previewId. Protects decision keep. Validates and samples after commit.",
            "edit": "Trial dryRun:true. For replay protection pass fingerprint and requestId. protect:[stable keys or duration]. Echo guard to accept unrelated edits after preview. verify:true on commit returns saved rows. Add check:true for validation and frames.",
            "extend": "Commit once. Read one paused selection, dry-run positive frames, verify, extend and refresh. Supply a unique requestId to recover even after the page disconnects.",
            "apply": "Explicit edits only. Internal dry-run then commit with revision and fingerprint. Add requestId and verify:true for compact disk readback, check:true for validation and frames. If unverified check receipt, never resubmit.",
            "control": "Use state.sessionId and seq, unique commandId. op: seek (frame), select (keys[]), panel (tab), zoom (1-64), play, pause, refresh. Check ok and state.",
            "extendSelected": "One selected video key, positive frames, state sessionId/seq, revision/fingerprint. dryRun:true first, then dryRun:false with previewId.",
            "review": "Current notes and recent round summaries. key=round ID for one original or details:true for full history. Repeat with since=cursor.",
            "reviewChange": "change: review revision, fingerprint, action add/edit/resolve/reopen/delete, id, text/frame. On add, optional exclusive endFrame and stable target. See guides/review-intervals.",
            "exportStatus": "Read a job by ID. Optional waitSeconds 0-30 returns on completion, failure, cancellation or timeout. Never submits.",
            "target": "layer:id, audio:id, fx:id, list of keys, or {track,at,before,after,search,group,type,range:[start,end]}. Times in seconds.",
            "inspect": "Use summary:true for group/track outline, fields:[...] for selective keys, limit/offset for paging; bare inspect returns counts. Use limit/offset for rows, details:true for expanded metadata.",
            "preview": "mode main, grade, auto, exact, live or render. live/render accept count up to 120.",
            "compareVersion": "Compare a versionId from versions (before) with this timeline (after). Read-only. "
                              "For subsequent pages pass fingerprint and before.fingerprint as referenceFingerprint. "
                              "Each side has its own frame rate. Defaults to 12 items, maximum 100.",
            "export": "Only on explicit request. Pass revision, fingerprint and options with format. "
                      "For mp4/mov/webm set firstFrame and lastFrame together (inclusive, zero-based project "
                      "frames) and optionally mute:true, hideText:true or hiddenLayers:{main:['id']} for the "
                      "movie only. For same-picture MP4 music options use one export, no version copy: "
                      "bgmVariants:[{name:'A'},{name:'B',tracks:[{src:'assets/b.wav',gainDb:-6,fadeOut:1}]}]. "
                      "Omit tracks for the current mix, [] for no BGM. Tracks are BGM track IDs or project audio "
                      "files with optional start, mediaStart, dur, gainDb, fadeIn, fadeOut. SFX are retained. "
                      "Each variant accepts mixGainDb from -60 to 0 for every enabled track. Optional resumeMiB sets a local interruption cache budget, off by default. "
                      "Read render.variants on completion. For premiere/jianying use originalsOnly:true for original media. "
                      "For jianying use includeMedia:false only when the recipient has the originals.",
            "set": "Recursive values object. Arrays replace wholesale. Use keyframe for local k changes.",
            "example": {"action": "edit", "revision": 0, "dryRun": True,
                        "edits": [{"op": "speed", "target": "layer:story17", "rate": 2}]}}


def help_for(topic=None):
    if topic is None:
        return {"actions": " ".join(ACTIONS), "commands": " ".join(COMMANDS),
                "help": "topic: action or edit op. details:true for full output."}
    if not isinstance(topic, str):
        raise ValueError("topic 需要操作名")
    if topic == "schema":
        from .mcp_server import TOOLS
        return TOOLS[0]["inputSchema"]["properties"]["request"]
    if topic in COMMANDS:
        result = {"op": topic, "fields": COMMANDS[topic]}
        detail = describe().get(topic)
        if detail:
            result["usage"] = detail
        return result
    if topic not in ACTIONS:
        raise ValueError("未知 topic，请先 describe")
    result = {"action": topic, "fields": ACTIONS[topic]}
    detail = describe().get(topic)
    if detail:
        result["usage"] = detail
    if topic == "edit":
        result["commands"] = COMMANDS
    return result


def page_bounds(request):
    offset = request.get("offset", 0)
    limit = request.get("limit")
    if type(offset) is not int or offset < 0:
        raise ValueError("offset 需要非负整数")
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError("limit 需要正整数")
    return offset, limit


def paged(data, request):
    """Bound top-level inventories only. Never slice nested clip or note data."""
    offset, limit = page_bounds(request)
    if limit is None and not (request.get("details") or request.get("full")):
        limit = DEFAULT_INSPECT_CAP
    totals = {}
    for name in ("groups", "items", "removed", "folders", "sources", "exports", "versions", "deleted", "notes", "rounds", "luts", "clips", "cues"):
        values = data.get(name)
        if isinstance(values, dict) and name == "sources":
            keys = list(values)[offset:offset + limit] if limit else list(values)[offset:]
            if len(keys) != len(values):
                totals[name] = len(values)
                data[name] = {k: values[k] for k in keys}
        elif isinstance(values, list):
            page = values[offset:offset + limit] if limit else values[offset:]
            if len(page) != len(values):
                totals[name] = len(values)
            data[name] = page
    if totals:
        data["page"] = {"offset": offset, "limit": limit, "totals": totals}
    return data


def outline(doc, selected, *, details=False):
    out = summarize(doc, selected)
    if not details:
        out["meta"] = {k: doc["meta"][k] for k in ("fps", "duration", "renderCanvas") if k in doc["meta"]}
        for group in out["groups"]:
            group.pop("sampleKeys", None)
    return out


class Studio:
    def __init__(self, project, port, *, page=False, known=None, scope=None, autostart=True):
        from motionforge.__main__ import resolve_studio_target, _port_open, ensure_studio
        if not project or not 1 <= port <= 65535:
            raise ValueError("请指定工程版本及有效端口")
        self.path, self.key, _ = resolve_studio_target(project)
        self.port = port
        if page:
            if not _port_open(port):
                raise ValueError("Studio disconnected")
            return
        if not _port_open(port):
            if not autostart:
                raise ValueError("Studio disconnected")
            ensure_studio(project, port=port, open_terminal=True)
        query = {"ifFingerprint": known} if known else {}
        if scope:
            query["scope"] = scope
        self.state = self.call("project", **query)
        if self.state.get("externalError") or Path(self.state["path"]).resolve() != self.path.resolve():
            raise ValueError("Studio 加载的工程路径不符或源文件不可用，请核对版本和端口")

    def call(self, route, data=None, *, binary=False, **query):
        params = {} if self.key == "." else {"project": self.key}
        url = "/api/"+route+"?"+urlencode({**params, **query})
        upload = isinstance(data, bytes) or hasattr(data, "read")
        body = data if upload or data is None else json.dumps(data, allow_nan=False).encode("utf-8")
        headers = {"Content-Type": "application/octet-stream" if upload else "application/json"}
        if route == "agent/story-images":
            headers["X-WsMotion-Agent"] = "storyGenerate"
        conn = HTTPConnection("127.0.0.1", self.port, timeout=240)
        try:
            conn.request("GET" if body is None else "POST", url, body, headers)
            response = conn.getresponse()
            payload = response.read()
            if response.status == 404 and route.startswith("agent/"):
                raise ValueError("Studio 不支持实时会话，请用 diagnostics 检查服务版本。重启会清空撤销历史。")
            if response.status != 200:
                raise ValueError(f"Studio {response.status} {payload.decode('utf-8', 'replace')[:700]}")
            return payload if binary else json.loads(payload.decode("utf-8"))
        finally:
            conn.close()

    def url(self, view):
        view = dict(view)
        if view.keys()-VIEW.keys():
            raise ValueError("视图字段不支持，请查 describe")
        args = {"mode": "cut"}
        if self.key != ".":
            args["project"] = self.key
        for key, value in view.items():
            if "|" in VIEW[key] and value not in VIEW[key].split("|"):
                raise ValueError(f"{key} 需要 {VIEW[key]}")
            if VIEW[key] == "boolean" and not isinstance(value, bool):
                raise ValueError(f"{key} 需要布尔值")
            if VIEW[key].endswith("[]") and not isinstance(value, list):
                raise ValueError(f"{key} 需要数组")
        duration = self.state["spec"]["meta"]["duration"]
        if not 0 <= number(view.get("wipe", 0)) <= 100 or any(
                not 0 <= number(t) < duration for t in [view.get("at", 0), *view.get("marks", [])]):
            raise ValueError("检查分屏比例、标记或播放位置")
        if any(k not in ("music", "sound") for k in view.get("solo", [])):
            raise ValueError("独奏可选 music 或 sound")
        if "selected" in view:
            select(self.state["spec"], view["selected"])
        if "at" in view:
            args["t"] = snap(view.pop("at"), self.state["spec"]["meta"]["fps"])
        if "zoom" in view:
            args["zoom"] = max(1, min(64, number(view.pop("zoom"))))
        if view.pop("grade", False) or view.get("tab") == "grade":
            args["grade"] = 1
        if view:
            args["desk"] = json.dumps(view, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return f"http://127.0.0.1:{self.port}/?"+urlencode(args)

    def folder(self):
        root = self.path.parent.resolve()
        folder = (root / ".cache/agent-cut" / uuid4().hex).resolve()
        if not folder.is_relative_to(root):
            raise ValueError("预览目录不在当前工程内")
        folder.mkdir(parents=True)
        return folder

    def preview(self, request):
        s = self.state
        doc = s["spec"]
        fps = doc["meta"]["fps"]
        t = snap(request.get("at", 0), fps)
        mode = request.get("mode", "auto")
        size = request.get("quality", "half")
        if size not in s["previewQualities"] or not 0 <= t < doc["meta"]["duration"]:
            raise ValueError("请检查画质和时间位置")
        frame = round(t*fps)
        args = dict(revision=s["revision"], frame=frame, size=size)
        folder = self.folder()
        if mode == "main":
            from motionforge.renderer.skia_engine import Renderer
            from .cut_api import preview_edge
            import skia
            project = Project.model_validate(doc)
            canvas = project.meta.renderCanvas
            limits = s["previewQualities"][size]
            scale = preview_edge(canvas, (limits["scale"], limits["maxEdge"], 0))/max(canvas.width, canvas.height)
            with Renderer(project, self.path.parent, preview=True) as renderer:
                surface, _ = renderer.render(t, scale=scale)
                path = folder/"main.jpg"
                path.write_bytes(bytes(surface.makeImageSnapshot().encodeToData(skia.kJPEG, 94)))
            return {"frame": frame, "images": {"main": str(path)}}
        if mode in ("live", "render"):
            count = request.get("count", 1)
            if type(count) is not int or not 1 <= count <= 120:
                raise ValueError("缓存帧数需在 1–120 之间")
            data = self.call("cut/live" if mode == "live" else "cut/preview",
                             binary=True, count=count, **args)
            pos, frames = 0, []
            while pos < len(data):
                n, length = struct.unpack_from("<II", data, pos)
                pos += 8
                if not frame <= n < frame+count or pos+length > len(data):
                    raise ValueError("增强缓存数据不完整")
                (folder/f"{n:08d}.jpg").write_bytes(data[pos:pos+length])
                frames.append(n)
                pos += length
            return {"directory": str(folder), "frames": frames, "requested": count}
        if mode not in ("grade", "auto", "exact"):
            raise ValueError("预览模式不支持")
        layers = [r["item"]["id"] for r in select(doc, {"at": t})
                  if r["item"].get("type") in ("video", "precomp") and r["item"].get("enabled", True)]
        if not layers:
            raise ValueError("此处没有视频或预合成，请使用 main 查看合成画面")
        result = self.call("cut/grade", layer=request.get("layer", layers[0]),
                           ai=mode != "grade", live=mode == "auto", **args)
        for key, uri in result["images"].items():
            if key not in ("raw", "base", "ai", "skin", "final"):
                raise ValueError("未知预览图")
            path = folder/(key+".jpg")
            path.write_bytes(base64.b64decode(uri.split(",", 1)[1], validate=True))
            result["images"][key] = str(path)
        meters = folder/"instruments.json"
        meters.write_text(json.dumps(result.pop("instruments"), ensure_ascii=False), encoding="utf-8")
        return {**result, "instruments": str(meters)}

    def listen(self, request):
        from motionforge.export.audio_mix import prepared_audio
        p = Project.model_validate(self.state["spec"])
        start = number(request.get("at", 0))
        length = min(p.meta.duration-start, number(request.get("seconds", 5)))
        if not 0 <= start < p.meta.duration or not 0 < length <= 60:
            raise ValueError("请检查试听时间和时长，单次不超过 60 秒")
        if request.get("solo"):
            keys = {r["key"] for r in select(self.state["spec"], request["solo"])}
            p.audio.tracks = [t for t in p.audio.tracks if "audio:"+t.id in keys]
        path = self.folder()/"monitor.wav"
        with prepared_audio(p.audio, p.assets, self.path.parent, start + length, ".mov", path.parent,
                            start=start, project=p) as (inputs, filters):
            if not inputs:
                raise ValueError("所选区间没有可试听的音轨")
            cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=16x16:d=0.1",
                   *inputs, *filters, "-t", str(length), str(path)]
            subprocess.run(cmd, check=True, encoding="utf-8", timeout=120, capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return {"audio": str(path), "at": start, "seconds": length}

    def run(self, request, *, extend_intent=None, batch=None):
        s = self.state
        if request.get("ifFingerprint") == s.get("fingerprint") and s.get("fingerprint"):
            return {"unchanged": True, "revision": s["revision"]}
        action = request.get("action", "inspect")
        doc = s.get("spec")
        base = {k: s[k] for k in ("projectId", "revision", "fingerprint", "canUndo", "canRedo")}
        view = request.get("view", {})
        if action == "inspect" and isinstance(request.get("target"), dict) and "at" in request["target"]:
            view = {"at": request["target"]["at"]}
        if action == "preview":
            view = {"at": request.get("at", 0), "quality": request.get("quality", "half")}
        details = request.get("details") or request.get("full")
        if details or action == "view":
            base["url"] = self.url(view)
        if action == "review":
            from .cut_brief import review_page
            return review_page(self.call("review", project=s["projectId"]), request)
        if action == "facts":
            from .cut_memory import fact_page
            return fact_page(self, request)
        if action == "versions":
            return self.call(action, project=s["projectId"])
        if action == "compareVersion":
            offset, limit = page_bounds(request)
            return self.call("versions/compare", {"versionId": request["versionId"], "revision": s["revision"],
                             "fingerprint": request.get("fingerprint", s["fingerprint"]),
                             "referenceFingerprint": request.get("referenceFingerprint"),
                             "offset": offset, "limit": limit or DEFAULT_INSPECT_CAP})
        if action == "reviewChange":
            change = request["change"]
            sheet = self.call("review", change, project=s["projectId"])
            if details:
                return sheet
            note = next((n for n in sheet["notes"] if n["id"] == change["id"]), None)
            return {k: sheet[k] for k in ("projectId", "revision", "fingerprint")} | {"id": change["id"], "note": note}
        if action == "document":
            return {**base, "spec": doc, "path": s["path"], "fontWarnings": s["fontWarnings"]}
        if action in ("drama","ad"):
            from .story_episode import detail, index, preview
            name, stage = request.get("episode"), request.get("stage")
            params = dict(mode="story", project=self.key, production=action)
            episodes = [r for r in index(doc) if r.get("production", "drama") == action]
            extra = {}
            if name:
                params["episode"] = name
                episodes = [row for row in episodes if row["name"]==name]
                if not episodes:
                    raise ValueError("没有找到这支广告片" if action=="ad" else "没有找到这集")
                if stage:
                    params["stage"] = stage
                if request.get("full"):
                    if stage == "groups":
                        extra["plan"] = preview(detail(doc, name, include_disabled=True))
                    else:
                        extra["episode"] = detail(doc,name,stage)
                        if action == "ad" and stage == "materials":
                            from .story_ad import material_checks
                            extra["episode"].update(material_checks(doc, name))
            offset, limit = page_bounds(request)
            return {**base, "total":len(episodes), "episodes":episodes[offset:offset+(limit or DEFAULT_INSPECT_CAP)],
                    "url":f"http://127.0.0.1:{self.port}/?"+urlencode(params), **extra}
        if action == "storyGenerate":
            payload = {k: v for k, v in request.items() if k not in ("action", "details")}
            answer = self.call("agent/story-images", payload, project=s["projectId"])
            ad = any(ep["name"]==request["episode"] and ep.get("ad") for ep in doc.get("drama", []))
            params = dict(mode="story", project=self.key, production="ad" if ad else "drama",
                          episode=request["episode"], stage="brief" if ad else "novel", folder=answer["folder"])
            return {**base, **answer, "url":f"http://127.0.0.1:{self.port}/?"+urlencode(params)}
        if action == "storyDraw":
            from .story_draw import batches
            sheet = self.call("review", project=self.key)
            return {**base, **batches(doc, self.path.parent, sheet, self.key, request)}
        if action == "storyInbox":
            from .story import board
            mode = request.get("mode","jobs")
            rows = []
            if mode=="jobs":
                for shot in board(doc):
                    rows.extend(dict(t, shot=shot["id"], title=shot["title"])
                                for t in shot["takes"]+shot["resources"] if t.get("taskId"))
            elif mode=="selections":
                for shot in board(doc):
                    rows.extend(dict(t, shot=shot["id"], title=shot["title"],
                                     choice="selected" if t["id"]==shot["selected"] else "backup")
                                for t in shot["takes"] if t["id"]==shot["selected"] or t["backup"])
            elif mode=="deliveries":
                rows=self.call("story/deliveries",project=s["projectId"],key=request.get("key",""))["items"]
            elif mode in ("dreamina","audio","images","videos"):
                catalog = self.call("story/library",project=s["projectId"])
                if mode=="dreamina":
                    rows = catalog["history"]
                else:
                    kind = {"audio":"audio","images":"image","videos":"video"}[mode]
                    rows = [v for v in catalog["assets"] if v["kind"]==kind]
            else:
                raise ValueError("mode: jobs, selections, dreamina, audio, images, videos, deliveries")
            if request.get("key") and mode!="deliveries":
                lookup = ("key","taskId") if mode=="dreamina" else ("taskId","submitId","assetId")
                rows = [r for r in rows if any(r.get(k)==request["key"] for k in lookup)]
            offset, limit = page_bounds(request)
            page = rows[offset:offset+(limit or DEFAULT_INSPECT_CAP)]
            if mode=="deliveries" and not request.get("full"):
                page=[{k:v for k,v in r.items() if k not in ("tracks","clips","mtime")} for r in page]
            elif not request.get("full"):
                fields = ("shot","title","id","choice","taskId","submitId","originProject","label","provider","batch","purpose","status","assetId","duration")
                page = [{k:r[k] for k in fields if r.get(k)} for r in page]
            params = dict(mode="story",project=self.key,production=mode if mode!="jobs" else "overview")
            if mode=="dreamina" and request.get("key") and len(rows)==1:
                params["source"]=rows[0]["key"]
            return {**base, "mode":mode,"total":len(rows),"items":page,
                    "url":f"http://127.0.0.1:{self.port}/?"+urlencode(params)}
        if action == "story":
            from .story import board, find
            shots = board(doc)
            params = {"mode": "story", "project": self.key}
            if "key" in request:
                params["shot"] = request["key"]
                shots = [find(shots, request["key"])]
            offset, limit = page_bounds(request)
            page = shots[offset:offset + (limit or DEFAULT_INSPECT_CAP)]
            if not request.get("full"):
                page = [dict(id=row["id"], title=row["title"], layerId=row["layerId"], selected=row["selected"],
                             current=(row["clip"] or {}).get("assetId"),
                             takes=[{k: t[k] for k in ("id","status","assetId","taskId","submitId","purpose","provider","batch","backup") if t.get(k)}
                                    for t in row["takes"]+row["resources"]]) for row in page]
            return {**base, "total":len(shots), "shots":page,
                    "url":f"http://127.0.0.1:{self.port}/?"+urlencode(params)}
        if action == "rhythm":
            from .rhythm import analyze
            return {**base, **analyze(doc, self.path.parent, request)}
        if action == "motionCheck":
            from .motion_check import analyze
            if "edits" in request:
                doc, _, changed, _ = compile_edits(doc, request["edits"], root=self.path.parent)
                base.update(dryRun=True, changed=changed)
            return {**base, **analyze(doc, self.path.parent, request)}
        if action == "motion":
            paths = request.get("paths", ["transform.x", "transform.y"])
            if not request.get("target") or not isinstance(paths, list) or not 1 <= len(paths) <= 8:
                raise ValueError("指定 target 和 1–8 个属性路径 paths")
            selected = select(doc, request["target"])
            offset, limit = page_bounds(request)
            limit = min(limit or DEFAULT_INSPECT_CAP, 24)
            return {**base, "fps": doc["meta"]["fps"], "totalLayers": len(selected),
                    "limit": limit, "offset": offset, "motion": [
                        motion_edits.report(r, path, doc["meta"]["fps"], request)
                        for r in selected[offset:offset+limit] for path in paths]}
        if action == "inspect":
            selected = select(doc, request.get("target"))
            if request.get("summary"):
                return paged({**base, **outline(doc, selected, details=details)}, request)
            if not details and not request.keys() & {"target", "limit", "offset", "fields"}:
                return {"projectId": s["projectId"], "revision": s["revision"],
                        "fps": doc["meta"]["fps"], "duration": doc["meta"]["duration"],
                        "tracks": dict(Counter(r["track"] for r in selected))}
            total = len(selected)
            offset, limit = page_bounds(request)
            auto_capped = limit is None and not request.get("full") and total > DEFAULT_INSPECT_CAP
            if auto_capped:
                limit = DEFAULT_INSPECT_CAP
            page = selected[offset:offset + limit] if limit is not None else selected[offset:]
            projected = [_project_row(r, full=bool(request.get("full")), fields=request.get("fields")) for r in page]
            out = {**base, "rows": projected, "meta": {k: doc["meta"][k] for k in ("fps", "duration")}}
            if details:
                out.update(meta=doc["meta"], qualities=s["previewQualities"])
            if offset > 0 or len(projected) < total:
                out["totalRows"] = total
                out["omittedRows"] = max(0, total - len(projected))
            if auto_capped:
                out["nextOffset"] = offset + len(page) if offset + len(page) < total else None
            return out
        if action == "view":
            return base
        if action == "bin":
            return {**base, **self.call("source-bin")}
        if action == "binEdit":
            command = {k: request[k] for k in ("op", "folder", "name", "key") if k in request}
            return {**base, **self.call("source-bin", command)}
        if action == "binImport":
            file = Path(request["file"]).resolve(strict=True)
            with file.open("rb") as stream:
                return {**base, **self.call("source-bin/import", stream, filename=file.name,
                                            folder=request.get("folder", ""))}
        if action in ("sources", "exports", "evidence"):
            route = "editorial" if action == "evidence" else action
            result = self.call(route)
            if action == "exports":
                return {**base, **result}
            if action == "sources":
                for x in result:
                    x["assets"] = [k for k, a in doc["assets"].items() if a.get("sourceKey") == x["id"] or k == x["id"]]
            return {**base, action: result}
        if action == "source":
            key = request["source"]
            entry = next((x for x in self.call("sources") if x["id"] == key), None)
            if not entry or entry["kind"] not in ("image", "video"):
                raise ValueError("请指定有效的原片画面 ID")
            path = self.folder()/"source.jpg"
            path.write_bytes(self.call("sources/"+quote(key, safe=""), t=number(request.get("at", 0)), binary=True))
            return {**base, "path": str(path)}
        if action == "luts":
            if "file" not in request:
                return {**base, "luts": self.call("cut/luts")}
            file = Path(request["file"])
            if file.suffix.lower() != ".cube" or file.stat().st_size > 32_000_000:
                raise ValueError("请指定不超过 32 MB 的 .cube 文件")
            return {**base, **self.call("cut/luts", file.read_bytes(), name=file.name)}
        if action == "preview":
            return {**base, **self.preview(request)}
        if action == "listen":
            return {**base, **self.listen(request)}
        if action in ("exportStatus", "cancelExport"):
            job = "export/"+quote(request["job"], safe="")
            return self.call(job+"/cancel", {}) if action == "cancelExport" else self.call(job)
        guarded = action == "edit" and bool(request.get("guard")) and not request.get("dryRun")
        if (type(request.get("revision")) is not int or not guarded and
                (request["revision"] != s["revision"] or request.get("fingerprint", s["fingerprint"]) != s["fingerprint"])):
            raise ValueError("需传入最新 revision，请先 inspect 核对工程再提交")
        payload = {"revision": s["revision"]}
        if action in ("edit", "apply", "undo", "redo", "restoreEdit", "extendSelected") and "requestId" in request:
            if not request.get("fingerprint") or not s.get("nativeReceipts"):
                raise ValueError("请求回执需要 fingerprint 和支持接力记录的 Studio，未提交")
            payload.update(requestId=request["requestId"], intent=extend_intent or _intent(self.key, request))
        if action=="storyFiles":
            from .story_library import prepare,copy_results
            from .review import fingerprint
            if not request.get("fingerprint") or type(request.get("dryRun",True)) is not bool:
                raise ValueError("需要最新 fingerprint 和布尔 dryRun")
            materials=None
            if request.get("key"):
                from .story_materials import receipt
                materials=receipt(self.call("review",project=self.key),self.key,request["key"])
                if (materials.get("drawing") or {}).get("route") == "codex" and not materials["closed"]:
                    raise ValueError("Studio 正在逐张回填，请勿重复提交。")
            if "job" in request:
                from .story_draw import collect
                if "files" in request:
                    raise ValueError("批次号与手动文件清单只能选一种")
                files, info = collect(doc,self.path.parent,materials,request.get("key"),request["job"])
                base.update(info)
                if not files:
                    return {**base,"dryRun":request.get("dryRun",True),"results":[]}
            else:
                files = request.get("files")
            updated,ops,copies,results=prepare(doc,self.path.parent,files,materials=materials)
            if materials:
                results=[dict(card=e["card"]["id"],taskId=f["taskId"],
                              assetId=next(c["assetId"] for c in e["card"]["candidates"] if c["taskId"]==f["taskId"]))
                         for e,f in zip(results,files,strict=True)]
            trial=request.get("dryRun",True)
            if not trial:
                copy_results(copies)
                if ops:
                    answer=self.call("spec/patch",{**payload,"fingerprint":s["fingerprint"],"operations":ops})
                    if answer["fingerprint"]!=fingerprint(updated):
                        raise ValueError("提交后工程有更新，请回读任务状态")
                    base.update({k:answer[k] for k in ("revision","fingerprint","canUndo","canRedo")})
            return {**base,"dryRun":trial,"results":results}
        if action == "saveVersion":
            return self.call("versions", {**payload, "name": request["name"], "fingerprint": s["fingerprint"]})
        context = None
        if action == "extendSelected":
            context = {k: request[k] for k in ("sessionId", "seq", "key", "revision", "fingerprint", "dryRun")}
            context["previewId"] = request.get("previewId")
            frames = request["frames"]
            if type(frames) is not int or frames <= 0 or type(context["dryRun"]) is not bool:
                raise ValueError("frames 需要正整数，dryRun 需要布尔值")
            if not isinstance(context["key"], str) or not context["key"].startswith("layer:"):
                raise ValueError("key 需要选中视频的 layer:id")
            row, = select(doc, context["key"])
            if row["track"] != "video" or doc["assets"][row["item"]["assetId"]].get("duration") is None:
                raise ValueError("需要选中一个已知原片时长的视频")
            end = row["end"] + frames / doc["meta"]["fps"]
            request = dict(request, edits=[dict(op="trim", target=context["key"], end=end)])
            action = "edit"
        if action == "import":
            path = Path(request["file"])
            if not path.is_file() or path.stat().st_size > 1024**3:
                raise ValueError("请选择不超过 1 GB 的本机媒体文件")
            query = {"filename": path.name, **payload}
            if "start" in request:
                query["start"] = snap(request["start"], doc["meta"]["fps"])
            with path.open("rb") as stream:
                result = self.call("assets/import", stream, **query)
            return {**base, **{k: result[k] for k in ("revision", "fingerprint", "canUndo", "canRedo",
                    "importedAssetId", "importedClip") if k in result}}
        if action == "export":
            from motionforge.export.movie_range import MOVIE_OPTIONS
            options = request["options"]
            allowed = {"format", "fps", "resolution", "bitrateMbps", "engine", "outputName", "outputDirectory",
                       *MOVIE_OPTIONS, "neural", "originalsOnly", "alphaOverrides", "includeMedia"}
            if not isinstance(options, dict) or "format" not in options or options.keys() - allowed:
                raise ValueError("导出参数不支持")
            # Older services ignore unknown fields. A missing capability cannot
            # be allowed to leak audio, titles, or material outside the selection.
            required = options.keys() & set(MOVIE_OPTIONS)
            if "includeMedia" in options and not s.get("lightJianying"):
                raise ValueError("当前 Studio 不支持轻量剪映包，未提交")
            if required.difference(s.get("movieOptions", ())):
                raise ValueError("此端口的 Studio 版本不支持所选导出设置，未提交。请连接新版 Studio。")
            return self.call("export", {**options, **payload, "fingerprint": s["fingerprint"]})
        if action == "restoreEdit":
            from .native_log import inverse
            if not request.get("dryRun", True) and "requestId" not in payload:
                raise ValueError("提交恢复需要新的 requestId")
            request = dict(request, edits=[dict(op="patch", operations=inverse(self.path, doc, request["key"]))],
                           dryRun=request.get("dryRun", True))
        if action in ("edit", "apply", "restoreEdit"):
            if action == "apply" and not request.get("fingerprint"):
                raise ValueError("apply requires revision and fingerprint")
            from motionforge.core.cut_color import cube_path, read_cube
            from motionforge.core.font_registry import FontRegistry
            from motionforge.schema.project import resolve_asset
            from .review import fingerprint
            edits = request["edits"]
            available = {}
            if isinstance(edits, list) and any(isinstance(e, dict) and e.get("op") in ("append","replace","insert")
                                               and e.get("asset") not in doc.get("assets", {}) for e in edits):
                available = {r["id"]: dict(type="video", src=r["src"], fps=r["fps"], duration=r["duration"])
                             for r in self.call("source-bin")["items"]
                             if r.get("src") and r["kind"] == "video" and not r.get("unavailable")}
            updated, ops, changed, deleted = compile_edits(doc, edits, bin_assets=available, root=self.path.parent)
            if "protect" in request or guarded or action == "edit" and request.get("dryRun") and not context:
                from .continuity import edit_guard
                guard = edit_guard(self.path, self.key, doc, updated, request, changed, deleted)
                if guarded and (not guard or request["guard"] != guard["token"] or not s.get("nativeReceipts")):
                    raise ValueError("预览后目标、依赖或要求已变，请重新试算")
                if guarded:
                    payload.update(guardScope=guard["scope"], guardDigest=guard["stamp"])
                if guard and request.get("dryRun"):
                    base["guard"] = guard["token"]
            checked = Project.model_validate(updated)
            for key, asset in checked.assets.items():
                if updated["assets"][key] != doc.get("assets", {}).get(key):
                    resolve_asset(self.path.parent, asset.src)
                    if asset.inputLut:
                        read_cube(*cube_path(self.path.parent, asset.inputLut))
            if updated.get("fonts") != doc.get("fonts") or any(
                    r["item"].get("type") == "text" for r in select(updated, changed)):
                base["fontWarnings"] = FontRegistry(checked, self.path.parent).warnings()
            for layer in checked.compositions["main"].layers:
                if layer.grade and layer.grade.inputLut:
                    read_cube(*cube_path(self.path.parent, layer.grade.inputLut))
            for item in updated.get("adjustments", []):
                if item.get("lut"):
                    read_cube(*cube_path(self.path.parent, item["lut"]))
            base.update(changed=changed, deleted=deleted, sections=[op["path"] for op in ops])
            payload["fingerprint"] = s["fingerprint"]
            if action == "apply":
                # Validate the actual generated IDs/ops once, including clone and split.
                from .state import apply_patch
                if apply_patch(doc, ops) != updated:
                    raise ValueError("试算与提交内容不一致")
                if batch is not None:
                    from .cut_batch import route
                    draft = route(batch, base, updated, edits, changed, deleted)
                    if draft is not None:
                        return draft
                    payload.update(guardScope=["@begin"], guardDigest=batch["stamp"])
            if context:
                result = self.call("agent/patch", {"context": context, "patch": {**payload, "operations": ops}},
                                   project=s["projectId"])
                if context["dryRun"]:
                    base["previewId"] = result["previewId"]
            if request.get("dryRun"):
                return {**base, "dryRun": True, **dry_run_preview(updated, edits, changed, full=bool(details))}
            if not ops and "requestId" not in payload:
                return base
            if not context:
                if "requestId" in payload:
                    payload["operation"] = action
                result = self.call("spec/patch", {**payload, "operations": ops})
            if result["fingerprint"] != fingerprint(updated):
                raise ValueError("提交后工程又有更新，请重新 inspect，勿重复提交")
        else:
            if not s["canUndo" if action == "undo" else "canRedo"]:
                raise ValueError("没有可恢复的历史")
            result = self.call(action, dict(payload, fingerprint=s["fingerprint"]))
        if result.get("receipt"):
            base["receipt"] = result["receipt"]
        if self.key != "." and result.get("spec") and result["revision"] != s["revision"]:
            from .agent_context import record_change
            operation = "extend" if context else action
            if action in ("apply", "edit") and not context:
                operation = list(dict.fromkeys(e["op"] for e in edits))[:12]
            receipt = record_change(self.path, doc, result["spec"], operation)
            if details or action == "apply" or request.get("verify") or context or "cacheWarning" in receipt:
                base.update(receipt)
        return {**base, **{k: result[k] for k in ("revision", "fingerprint", "canUndo", "canRedo")}}


def extend_once(project, port, request):
    """One Agent call. Only the final guarded patch writes. Never retry a write."""
    client = Studio(project, port, page=True)
    target = {"project": client.key}
    if "sessionId" in request:
        target["sessionId"] = request["sessionId"]
    state = client.call("agent/state", **target)
    if (state["mode"] != "cut" or state["playing"] or state["busy"] or len(state["selected"]) != 1):
        raise ValueError("请暂停并在剪辑台选中一个视频")
    client.state = client.call("project")
    if (client.state.get("externalError") or client.state["projectId"] != client.key
            or Path(client.state["path"]).resolve() != client.path.resolve()):
        raise ValueError("工程版本不匹配")
    args = {k:state[k] for k in ("sessionId", "seq", "revision", "fingerprint")}
    args.update(key=state["selected"][0], frames=request["frames"], action="extendSelected")
    trial = client.run(dict(args, dryRun=True))
    if trial["changed"] != [args["key"]] or trial["deleted"]:
        raise ValueError("未产生单个片段的延长，已取消")
    if "requestId" in request:
        args["requestId"] = request["requestId"]
    result = client.run(dict(args, dryRun=False, previewId=trial["previewId"]),
                        extend_intent=_intent(client.key, request))
    out = dict(ok=True, key=args["key"], frames=args["frames"], revision=result["revision"],
               undo=result["canUndo"], refreshed=False)
    if request.get("details"):
        out.update(result)
    if "receipt" in result:
        out["receipt"] = result["receipt"]
    if "cacheWarning" in result:
        out["cacheWarning"] = result["cacheWarning"]
    try:
        target["sessionId"] = args["sessionId"]
        page = client.call("agent/state", **target)
        if page["revision"] == state["revision"]:
            if page["seq"] != state["seq"]+1 or page["selected"] != state["selected"]:
                raise ValueError("page changed")
            reply = client.call("agent/control", dict(sessionId=args["sessionId"], seq=page["seq"],
                                op="refresh", commandId=uuid4().hex), project=client.key)
            if not reply["ok"]:
                raise ValueError(reply["reason"])
            page = reply["state"]
        out["refreshed"] = (page["revision"] == result["revision"]
                            and page["fingerprint"] == result["fingerprint"])
    except (ValueError, OSError, KeyError, TypeError) as err:
        out["reason"] = str(err)[:180]
    if not out["refreshed"]:
        out["warning"] = "已提交，页面同步未确认，勿重复提交"
    return out


def _intent(key, request):
    from .review import fingerprint
    return fingerprint([key, {k:v for k,v in request.items() if k not in ("details", "full", "verify", "check")}])


def _local(project, action, request):
    from motionforge.__main__ import resolve_studio_target
    from motionforge.versions import Library, task_projects
    from . import native_log
    if not project:
        raise ValueError("请指定完整项目版本")
    path, key, tasks = resolve_studio_target(project)
    if key == "." or key in Library(tasks, task_projects(tasks)).trashed:
        raise ValueError("请指定已登记、未删除的工程版本")
    if action == "riskFrames":
        from .event_review import report
        return report(path,key,request)
    if action == "cutPlan":
        from .cut_plan import report
        return report(path,key,request)
    if action == "cameraMotion":
        from motionforge.io import read_spec
        from .camera_analysis import report
        from .review import fingerprint
        options = request.get("options", {})
        if not isinstance(options, dict):
            raise ValueError("cameraMotion options 需要对象")
        doc = read_spec(path)
        stamp = fingerprint(doc)
        if request.get("fingerprint", stamp) != stamp:
            raise ValueError("请按最新版本复核运镜")
        result = report(path, doc, options, tasks=tasks)
        if fingerprint(read_spec(path)) != stamp:
            raise ValueError("运镜分析期间工程已更新，请按最新版本复核")
        return {**result, "projectId": key, "fingerprint": stamp}
    if action == "mixTrial":
        from motionforge.io import read_spec
        from motionforge.export.audio_trial import report
        from .review import fingerprint
        options=request.get("options",{})
        if not isinstance(options,dict):
            raise ValueError("mixTrial options 需要对象")
        doc=read_spec(path)
        stamp=fingerprint(doc)
        if request.get("fingerprint",stamp)!=stamp:
            raise ValueError("请按最新版本复核混音")
        result=report(path,Project.model_validate(doc),options,tasks=tasks)
        if fingerprint(read_spec(path))!=stamp:
            raise ValueError("混音期间工程已更新，请按最新版本复核")
        return {**result,"projectId":key,"fingerprint":stamp}
    if action in ("referenceMotion","cues"):
        from motionforge.io import read_spec
        if action == "referenceMotion":
            from .reference_motion import report
        else:
            from .source_cues import report
        if not isinstance(request.get("options",{}),dict):
            raise ValueError(f"{action} options 需要对象")
        opts = {**request.get("options",{}), **{k:request[k] for k in ("limit","offset") if k in request}}
        return report(path,read_spec(path),opts,tasks=tasks)
    if action == "preflight":
        from .delivery_plan import report
        return report(path,key,request)
    if action in ("impact","reuse"):
        if action == "impact":
            from .story_impact import report
        else:
            from .reuse import report
        if not isinstance(request.get("options",{}),dict):
            raise ValueError(f"{action} options 需要对象")
        opts = {**request.get("options",{}), **{k:request[k] for k in ("limit","offset","full","since") if k in request}}
        return report(path, key, opts, tasks=tasks)
    if action == "finishing":
        from .finishing import request as finish
        return finish(path, request.get("options", {}), project_id=key)
    if action == "remember":
        from .continuity import remember
        return remember(path, key, request)
    if action in ("receipt", "recover"):
        return native_log.result(path, request.get("requestId"), recover=action=="recover")
    receipt = native_log.lookup(path, request["requestId"], _intent(key, request))
    if receipt and receipt["state"] != "notApplied":
        result = dict(projectId=key, replayed=True, receipt=native_log.summary(receipt))
        if request.get("verify"):
            from .cut_brief import readback
            return readback(path, result, request)
        return result


def _waiting(action, result):
    if action == "exportStatus":
        return result.get("status") in {"queued", "rendering", "publishing", "cancelling"}
    return (result.get("handledByStudio") and not result.get("closed") and
            not result.get("interrupted") and not result.get("blocked") and
            (result.get("running") or result.get("waiting")))


def execute(project, request=None, port=8765):
    request = {} if request is None else request
    if not isinstance(request, dict):
        raise ValueError("请提供 JSON 请求对象")
    action = request.get("action", "inspect")
    if "details" in request and type(request["details"]) is not bool:
        raise ValueError("details 需要布尔值")
    if not isinstance(action, str) or action not in ACTIONS or request.keys()-{"action", "details", *ACTIONS[action].split()}:
        raise ValueError("未知操作或字段，请调用 describe 查看命令")
    if "dryRun" in request and type(request["dryRun"]) is not bool:
        raise ValueError("dryRun 需要布尔值")
    if "verify" in request and type(request["verify"]) is not bool:
        raise ValueError("verify 需要布尔值")
    if "check" in request and type(request["check"]) is not bool:
        raise ValueError("check 需要布尔值")
    if request.get("check") and action != "revise" and not request.get("verify"):
        raise ValueError("合并校验需要 verify:true 确认落盘")
    if request.get("verify") and (request.get("dryRun") or not request.get("requestId") or not request.get("fingerprint")):
        raise ValueError("verify 仅用于提交，需要 requestId 和 fingerprint")
    wait = request.get("waitSeconds", 0)
    if type(wait) is not int or not 0 <= wait <= 30:
        raise ValueError("waitSeconds 需要 0–30 的整数")
    if "waitSeconds" in request and action == "storyDraw" and request.get("mode") != "status":
        raise ValueError("仅 storyDraw mode=status 支持等待")
    if (action in ("remember", "receipt", "recover", "finishing", "impact","riskFrames","preflight","reuse",
                   "cutPlan","referenceMotion","cameraMotion","cues","mixTrial") or
            (action in ("edit", "apply", "undo", "redo", "restoreEdit", "extend", "extendSelected")
             and "requestId" in request
             and not request.get("dryRun", action == "restoreEdit"))):
        local = _local(project, action, request)
        if local is not None:
            return local
    if action == "context":
        from motionforge.__main__ import resolve_studio_target
        from .agent_context import checkpoint
        if not project:
            raise ValueError("请指定工程版本")
        path, key, _ = resolve_studio_target(project)
        offset, limit = page_bounds(request)
        return checkpoint(path, key, request.get("since"), offset=offset, limit=limit or DEFAULT_INSPECT_CAP)
    if action == "diagnostics":
        import sys
        from .build_id import LOADED, PACKAGE, studio_signature
        from motionforge.__main__ import _http_json
        try:
            _, health = _http_json(f"http://127.0.0.1:{int(port)}/api/health")
        except OSError:
            health = None
        return dict(python=sys.executable, root=str(PACKAGE.parent), loadedSignature=LOADED,
                    diskSignature=studio_signature(), studio=health)
    if action == "describe":
        return describe() if request.get("details") else help_for(request.get("topic"))
    try:
        if action == "begin":
            from .cut_brief import begin
            return begin(project, request, port)
        if action == "revise":
            from .cut_batch import revise
            return revise(project, request, port)
        if action in ("sessions", "state", "control"):
            client = Studio(project, port, page=True)
            params = {k: v for k, v in request.items() if k not in ("action", "details")}
            route = "agent/" + action
            if action == "control":
                return client.call(route, params, project=client.key)
            return client.call(route, project=client.key, **params)
        if action == "extend":
            return extend_once(project, port, request)
        if action == "extendSelected":
            from motionforge.__main__ import _port_open
            if not _port_open(port):
                raise ValueError("Studio disconnected")
        if action in LIST_ACTIONS:
            page_bounds(request)
        scope = None if action == "document" else "timeline"
        if action in HEADER_ACTIONS and not request.get("details"):
            scope = "header"
        client = Studio(project, port, known=request.get("ifFingerprint"), scope=scope, autostart=not wait)
        deadline = time.monotonic() + wait
        result = client.run(request)
        while wait and _waiting(action, result):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(2, remaining))
            if action == "storyDraw":
                # Returned cards update the timeline. Never relaunch a disconnected
                # Studio or run a manifest, generation or export action in the loop.
                client = Studio(project, port, scope=scope, autostart=False)
            result = client.run(request)
        if request.get("verify"):
            from .cut_brief import readback
            return readback(client.path, result, request)
        if action == "evidence":
            paged(result["evidence"], request)
            return result
        return paged(result, request) if action in LIST_ACTIONS and action != "review" else result
    except (KeyError, TypeError, AttributeError, IndexError) as err:
        raise ValueError(f"请检查 {action} 请求参数 {err}") from err

