"""Browser-free CLI and MCP entry point for the version currently served by Studio."""
import base64
import json
import struct
import subprocess
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode, quote
from uuid import uuid4

from motionforge.schema import Project
from .cut_edits import COMMANDS, TRACKS, compile_edits, select, summarize
from .cut_retime import PRESETS, number, snap

COMPACT_ITEM_FIELDS = (
    "type", "group", "name", "text", "assetId", "enabled", "comment",
    "mediaStart", "playbackRate", "amount",
)
DEFAULT_INSPECT_CAP = 80

ACTIONS = {
    "inspect": "target full summary fields limit offset", "document": "", "sources": "", "source": "source at", "evidence": "", "luts": "file",
    "import": "revision fingerprint file start",
    "bin": "", "binImport": "file folder", "binEdit": "op folder name key",
    "edit": "edits dryRun revision fingerprint full", "undo": "revision fingerprint", "redo": "revision fingerprint",
    "preview": "at quality mode layer count", "listen": "at seconds solo", "view": "view",
    "export": "revision fingerprint options", "exports": "", "exportStatus": "job", "cancelExport": "job",
    "sessions": "", "state": "sessionId", "control": "sessionId seq commandId op value",
    "extendSelected": "sessionId seq key frames revision fingerprint dryRun previewId",
    "versions": "", "saveVersion": "revision fingerprint name", "review": "", "reviewChange": "change",
    "diagnostics": "", "describe": "",
}
VIEW = {
    "at": "seconds", "zoom": "1–64", "quality": "eighth|quarter|half|sharp",
    "engine": "gpu|skia", "ai": "smart|exact|manual|off", "tab": "shot|grade|lut|neural|speed",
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
    if full:
        proposed = select(updated, changed)
    else:
        keep = list(set(COMPACT_ITEM_FIELDS) | extra_fields)
        proposed = [_project_row(r, fields=keep) for r in select(updated, changed)]
    preview = {"proposed": proposed}
    if any(isinstance(e, dict) and e.get("op") == "setMeta" for e in edits):
        preview["meta"] = updated["meta"]
    return preview


def describe():
    return {"actions": ACTIONS, "commands": COMMANDS, "tracks": TRACKS, "presets": PRESETS, "view": VIEW,
            "control": "Use state.sessionId and seq, unique commandId. op: seek (frame), select (keys[]), panel (tab), zoom (1-64), play, pause, refresh. Check ok and state.",
            "extendSelected": "One selected video key, positive frames, state sessionId/seq, revision/fingerprint. dryRun:true first, then dryRun:false with previewId.",
            "reviewChange": "change: review revision, fingerprint, action add/edit/resolve/reopen/delete, id, optional text/frame",
            "target": "layer:id, audio:id, fx:id, list of keys, or {track,at,before,after,search,group,type,range:[start,end]}. Times in seconds.",
            "inspect": "Use summary:true for group/track outline, fields:[...] for selective keys, limit/offset for paging; bare inspect auto-caps at 80 rows.",
            "preview": "mode main, grade, auto, exact, live or render. live/render accept count up to 120.",
            "set": "Recursive values object, e.g. grade, finishMix, transform, gainDb, text, enabled, settings, amount.",
            "example": {"action": "edit", "revision": 0, "dryRun": True,
                        "edits": [{"op": "speed", "target": "layer:story17", "rate": 2}]}}


class Studio:
    def __init__(self, project, port, *, page=False):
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
            ensure_studio(project, port=port, open_terminal=True)
        self.state = self.call("project")
        if self.state.get("externalError") or Path(self.state["path"]).resolve() != self.path.resolve():
            raise ValueError("Studio 加载的工程路径不符或源文件不可用，请核对版本和端口")

    def call(self, route, data=None, *, binary=False, **query):
        params = {} if self.key == "." else {"project": self.key}
        url = "/api/"+route+"?"+urlencode({**params, **query})
        upload = isinstance(data, bytes) or hasattr(data, "read")
        body = data if upload or data is None else json.dumps(data, allow_nan=False).encode("utf-8")
        headers = {"Content-Type": "application/octet-stream" if upload else "application/json"}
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
        layers = [r["item"]["id"] for r in select(doc, {"track": "video", "at": t})
                  if r["item"].get("enabled", True)]
        if not layers:
            raise ValueError("此处没有视频，请使用 main 查看合成画面")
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
        from motionforge.export.audio_mix import audio_args
        p = Project.model_validate(self.state["spec"])
        start = number(request.get("at", 0))
        length = min(p.meta.duration-start, number(request.get("seconds", 5)))
        if not 0 <= start < p.meta.duration or not 0 < length <= 60:
            raise ValueError("请检查试听时间和时长，单次不超过 60 秒")
        if request.get("solo"):
            keys = {r["key"] for r in select(self.state["spec"], request["solo"])}
            p.audio.tracks = [t for t in p.audio.tracks if "audio:"+t.id in keys]
        inputs, filters = audio_args(p.audio, p.assets, self.path.parent, p.meta.duration, ".mov")
        if not inputs:
            raise ValueError("未选中可试听的音轨")
        path = self.folder()/"monitor.wav"
        # audio_args reserves input 0 for the picture.
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=16x16:d=0.1",
               *inputs, *filters, "-ss", str(start), "-t", str(length), str(path)]
        subprocess.run(cmd, check=True, encoding="utf-8", timeout=120, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return {"audio": str(path), "at": start, "seconds": length}

    def run(self, request):
        s = self.state
        doc = s["spec"]
        action = request.get("action", "inspect")
        base = {k: s[k] for k in ("projectId", "revision", "fingerprint", "canUndo", "canRedo")}
        view = request.get("view", {})
        if action == "inspect" and isinstance(request.get("target"), dict) and "at" in request["target"]:
            view = {"at": request["target"]["at"]}
        if action == "preview":
            view = {"at": request.get("at", 0), "quality": request.get("quality", "half")}
        base["url"] = self.url(view)
        if action in ("versions", "review"):
            return self.call(action, project=s["projectId"])
        if action == "reviewChange":
            return self.call("review", request["change"], project=s["projectId"])
        if action == "document":
            return {**base, "spec": doc, "path": s["path"], "fontWarnings": s["fontWarnings"]}
        if action == "inspect":
            selected = select(doc, request.get("target"))
            if request.get("summary"):
                return {**base, **summarize(doc, selected)}
            total = len(selected)
            offset = request.get("offset", 0)
            limit = request.get("limit")
            if type(offset) is not int or offset < 0:
                raise ValueError("offset 需要非负整数")
            if limit is not None and (type(limit) is not int or limit <= 0):
                raise ValueError("limit 需要正整数")
            auto_capped = False
            if request.get("target") is None and not request.get("full") and limit is None and total > DEFAULT_INSPECT_CAP:
                limit = DEFAULT_INSPECT_CAP
                auto_capped = True
            page = selected[offset:offset + limit] if limit is not None else selected[offset:]
            projected = [_project_row(r, full=bool(request.get("full")), fields=request.get("fields")) for r in page]
            out = {**base, "meta": doc["meta"], "rows": projected, "qualities": s["previewQualities"]}
            if offset > 0 or len(projected) < total:
                out["totalRows"] = total
                out["omittedRows"] = max(0, total - len(projected))
            if auto_capped:
                out["groups"] = summarize(doc, selected)["groups"]
                out["hint"] = "Use summary:true, target:{group,track,type,range,at,search}, fields:[...], or limit/offset"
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
        if (type(request.get("revision")) is not int or request["revision"] != s["revision"]
                or request.get("fingerprint", s["fingerprint"]) != s["fingerprint"]):
            raise ValueError("需传入最新 revision，请先 inspect 核对工程再提交")
        payload = {"revision": s["revision"]}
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
            options = request["options"]
            if options.keys()-{"format", "fps", "resolution", "bitrateMbps", "engine"}:
                raise ValueError("导出参数不支持")
            return self.call("export", {**options, **payload})
        if action == "edit":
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
            updated, ops, changed, deleted = compile_edits(doc, edits, bin_assets=available)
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
            if context:
                result = self.call("agent/patch", {"context": context, "patch": {"operations": ops}},
                                   project=s["projectId"])
                if context["dryRun"]:
                    base["previewId"] = result["previewId"]
            if request.get("dryRun"):
                return {**base, "dryRun": True, **dry_run_preview(updated, edits, changed, full=bool(request.get("full")))}
            if not ops:
                return base
            if not context:
                result = self.call("spec/patch", {**payload, "operations": ops})
            if result["fingerprint"] != fingerprint(updated):
                raise ValueError("提交后工程又有更新，请重新 inspect，勿重复提交")
        else:
            if not s["canUndo" if action == "undo" else "canRedo"]:
                raise ValueError("没有可恢复的历史")
            result = self.call(action, payload)
        return {**base, **{k: result[k] for k in ("revision", "fingerprint", "canUndo", "canRedo")}}


def execute(project, request=None, port=8765):
    request = {} if request is None else request
    if not isinstance(request, dict):
        raise ValueError("请提供 JSON 请求对象")
    action = request.get("action", "inspect")
    if not isinstance(action, str) or action not in ACTIONS or request.keys()-{"action", *ACTIONS[action].split()}:
        raise ValueError("未知操作或字段，请调用 describe 查看命令")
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
        return describe()
    try:
        if action in ("sessions", "state", "control"):
            client = Studio(project, port, page=True)
            params = {k: v for k, v in request.items() if k != "action"}
            route = "agent/" + action
            if action == "control":
                return client.call(route, params, project=client.key)
            return client.call(route, project=client.key, **params)
        if action == "extendSelected":
            from motionforge.__main__ import _port_open
            if not _port_open(port):
                raise ValueError("Studio disconnected")
        return Studio(project, port).run(request)
    except (KeyError, TypeError, AttributeError, IndexError) as err:
        raise ValueError(f"请检查 {action} 请求参数 {err}") from err

