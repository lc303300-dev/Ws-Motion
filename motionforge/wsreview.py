"""Persistent media boards. Only the local CLI/MCP can register files."""
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
from urllib.parse import quote

from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict
from motionforge.io import atomic_json
from motionforge.studio.review import writer_lock

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "tasks/_reviews"
WEB = ROOT / "motionforge/studio/web"
BASE = "http://127.0.0.1:8786"
TEMPLATES = ("image-selection", "image-compare", "storyboard", "video-selection", "proposal", "film")
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif"}
VIDEOS = {".mp4", ".webm", ".mov", ".m4v"}
ACTIONS = ("create", "update", "status", "results")


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str
    group: str = ""
    title: str = ""
    description: str = ""


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int
    selected: list[str]
    notes: dict[str, str]
    confirmed: bool


def location(board):
    if not re.fullmatch("[a-f0-9]{24}", board or ""):
        raise ValueError("无效的审阅 ID")
    return STORE / board / "board.json"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def register(file, group_by, template):
    item = Item.model_validate(file)
    path = (ROOT / item.file).resolve()
    ext = path.suffix.lower()
    video = ext in VIDEOS
    if not path.is_relative_to(ROOT) or ext not in IMAGES | VIDEOS or path.is_relative_to(STORE):
        raise ValueError(f"仅允许仓库内的图片或视频 {path}")
    if (template == "video-selection" and not video) or (template.startswith("image-") and video):
        raise ValueError(f"素材类型与模板不符 {path}")
    rel = path.relative_to(ROOT).as_posix()
    group = item.group
    if not group:
        if group_by == "folder":
            group = path.parent.name
        elif group_by == "shot":
            match = re.search(r"(?i)(?:shot|s)\d+", path.stem)
            group = match[0] if match else re.split(r"[-_ ]", path.stem)[0]
        else:
            group = "全部素材"
    return dict(id=hashlib.sha256(rel.encode()).hexdigest()[:16], file=rel,
                title=item.title or path.stem, group=group, description=item.description, video=video)


def stamp(path):
    try:
        if path.resolve() != path or not path.is_file():
            return None
        info = path.stat()
        return [info.st_size, info.st_mtime_ns] if info.st_size else None
    except OSError:
        return None


def prepare(directory, item):
    path = ROOT / item["file"]
    info = stamp(path)
    if not info:
        return "缺失或为空"
    try:
        if item["video"]:
            import av
            with av.open(str(path), options={"protocol_whitelist": "file"},
                         format="mov" if path.suffix.lower() != ".webm" else "matroska") as media:
                image = next(media.decode(video=0)).to_image()
        else:
            with Image.open(path) as src:
                src.thumbnail((800, 800))
                image = ImageOps.exif_transpose(src)
        image.thumbnail((800, 800))
        image.convert("RGB").save(directory / (item["id"] + ".jpg"), quality=86)
        item["stamp"] = info
    except (OSError, ValueError, IndexError, StopIteration, Image.DecompressionBombError):
        return "无法解码"
    return None


def issues(data):
    bad = {}
    for item in data["items"]:
        info = stamp(ROOT / item["file"])
        if not info or info != item.get("stamp"):
            bad[item["id"]] = "文件缺失" if not info else item.get("error", "文件已变更，请追加新版本")
    return bad


def save(path, change):
    with writer_lock(path):
        data = read(path)
        if change.revision != data["revision"]:
            raise ValueError("已有更新，请复制未保存的意见后刷新")
        ids = {i["id"] for i in data["items"]}
        picks = set(change.selected)
        if not (picks | change.notes.keys()) <= ids or len(picks) != len(change.selected):
            raise ValueError("无效编号")
        if data["selection"] == "single" and len(picks) > 1:
            raise ValueError("只能选择一项")
        if picks.intersection(issues(data)):
            raise ValueError("选中素材已不可用，请刷新后重新选择")
        data.update(change.model_dump())
        data["revision"] += 1
        if change.confirmed:
            atomic_json(path.with_name(f"confirmed-{data['revision']}.json"), data)
        atomic_json(path, data)
        return {"revision": data["revision"]}


def film(project, action):
    from motionforge.__main__ import ensure_studio, studio_ready, _http_json
    if not project or action == "update":
        raise ValueError("成片请指定 project，更新通过 Studio 工程完成")
    studio = ensure_studio(project, open_terminal=True)
    if not studio_ready(studio):
        raise RuntimeError("Studio 工程尚未就绪")
    key = studio["projectId"]
    code, sheet = _http_json("http://127.0.0.1:8765/api/review?project=" + quote(key, safe=""))
    if code != 200:
        raise RuntimeError("无法读取成片意见")
    result = dict(project=key, url=studio["url"] + ("&" if "?" in studio["url"] else "?") + "review=1",
                  notes=sheet["notes"] if action == "results" else len(sheet["notes"]))
    if sheet.get("rounds"):
        result["rounds"] = ([dict(id=r["id"], createdAt=r["createdAt"], state=r["state"],
                                  reply=r["reply"], noteIds=[n["id"] for n in r["notes"]])
                             for r in sheet["rounds"]] if action == "results" else len(sheet["rounds"]))
    return result


def execute(action, board=None, template=None, title=None, source=None, items=None,
            groupBy=None, selection=None, compare=None, project=None):
    if action not in ACTIONS:
        raise ValueError("未知操作")
    if template == "film" or project:
        if board or source or items or template not in (None, "film"):
            raise ValueError("成片审阅只接受 Studio project")
        return film(project, action)
    if action == "create":
        if board or (template or "image-selection") not in TEMPLATES:
            raise ValueError("创建时请使用有效模板并省略 board")
        board = secrets.token_hex(12)
    if action in ("create", "update") and (not title and not source and not items):
        raise ValueError("请提供素材或更新标题")
    path = location(board)
    if action != "create" and not path.exists():
        raise ValueError("审阅页不存在")
    if action in ("create", "update"):
        with writer_lock(path):
            if action == "create":
                data = dict(title=title or "素材审阅", template=template or "image-selection",
                            groupBy=groupBy or "none", selection=selection or "multiple",
                            compare=compare if compare is not None else template == "image-compare",
                            revision=0, items=[], selected=[], notes={}, confirmed=False)
            else:
                data = read(path)
                if any(x is not None for x in (template, groupBy, selection, compare)):
                    raise ValueError("更新仅支持 title、source 和 items")
            if data["selection"] not in ("single", "multiple") or data["groupBy"] not in ("none", "shot", "folder"):
                raise ValueError("无效的选择或分组方式")
            rows = list(items or [])
            if source:
                folder = (ROOT / source).resolve()
                if not folder.is_relative_to(ROOT) or not folder.is_dir() or folder.is_relative_to(STORE):
                    raise ValueError("source 需要仓库内目录")
                extensions = VIDEOS if data["template"] == "video-selection" else (
                    IMAGES if data["template"].startswith("image-") else IMAGES | VIDEOS)
                rows.extend(dict(file=str(p)) for p in sorted(folder.rglob("*"))
                            if p.suffix.lower() in extensions and not p.is_relative_to(STORE))
            index = {i["id"]: i for i in data["items"]}
            changed = bool(title and title != data["title"])
            for row in rows:
                item = register(row, data["groupBy"], data["template"])
                old = index.get(item["id"])
                if old and old.get("stamp"):
                    continue
                error = prepare(path.parent, item)
                if error:
                    item["error"] = error
                if old != item:
                    index[item["id"]] = item
                    changed = True
            if not index:
                raise ValueError("没有匹配素材，请提供 source 或 items")
            if changed:
                data.update(items=list(index.values()), title=title or data["title"],
                            revision=data["revision"] + 1, confirmed=False)
                atomic_json(path, data)
    data = read(path)
    bad = issues(data)
    url = BASE + "/" + board + "/"
    if action != "results":
        ensure_service()
        fetch(url + "status")
        with build_opener(ProxyHandler({})).open(url, timeout=2) as page:
            if b"wsreview.js" not in page.read():
                raise RuntimeError("审阅页不可用")
    result = dict(board=board, url=url, revision=data["revision"], available=len(data["items"]) - len(bad),
                  confirmed=data["confirmed"] and not set(data["selected"]).intersection(bad),
                  selected=len(data["selected"]), notes=len(data["notes"]))
    if bad:
        result["issues"] = {i["file"]: bad[i["id"]] for i in data["items"] if i["id"] in bad}
    if action == "results":
        result["feedback"] = [dict(number=n, file=i["file"], group=i["group"],
                                   selected=i["id"] in data["selected"], note=data["notes"].get(i["id"], ""))
                              for n, i in enumerate(data["items"], 1)
                              if i["id"] in data["selected"] or i["id"] in data["notes"]]
    return result


def fetch(url):
    with build_opener(ProxyHandler({})).open(url, timeout=2) as response:
        return json.load(response)


def ensure_service():
    with writer_lock(STORE / "startup"):
        try:
            if fetch(BASE + "/health") == {"wsreview": str(ROOT)}:
                return
            raise RuntimeError("8786 已由其他工作区使用")
        except OSError:
            pass
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        with (STORE / "service.log").open("ab") as log:
            proc = subprocess.Popen([sys.executable, "-m", "motionforge.wsreview"], cwd=ROOT,
                                    creationflags=flags, start_new_session=os.name != "nt",
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        for _ in range(80):
            time.sleep(.1)
            if proc.poll() is not None:
                break
            try:
                if fetch(BASE + "/health") == {"wsreview": str(ROOT)}:
                    return
            except OSError:
                continue
        raise RuntimeError("审阅服务启动失败，请检查 tasks/_reviews/service.log 和端口 8786")


def create_app():
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import FileResponse, Response
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def local(request: Request, call_next):
        h = request.headers
        if ("http://" + h.get("host", "") != BASE or
                request.method == "POST" and h.get("origin") != BASE):
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
        return response

    def lookup(board):
        try:
            path = location(board)
            if path.is_file():
                return path
        except ValueError:
            pass
        raise HTTPException(404)

    @app.get("/health")
    def health():
        return {"wsreview": str(ROOT)}

    @app.get("/{board}/")
    def page(board: str):
        lookup(board)
        return FileResponse(WEB / "wsreview.html")

    @app.get("/{board}/{key}")
    def resource(board: str, key: str):
        path = lookup(board)
        if key in ("wsreview.js", "wsreview.css"):
            return FileResponse(WEB / ("js" if key.endswith(".js") else "") / key)
        data = read(path)
        if key == "status":
            return {"revision": data["revision"]}
        if key == "data":
            data["issues"] = issues(data)
            return data
        raise HTTPException(404)

    @app.get("/{board}/{kind}/{uid}")
    def media(board: str, kind: str, uid: str):
        path = lookup(board)
        item = next((i for i in read(path)["items"] if i["id"] == uid), None)
        if not item or kind not in ("media", "thumb") or not item.get("stamp"):
            raise HTTPException(404)
        source = ROOT / item["file"]
        if stamp(source) != item["stamp"]:
            raise HTTPException(410)
        return FileResponse(source if kind == "media" else path.parent / (uid + ".jpg"))

    @app.post("/{board}/feedback")
    def feedback(board: str, change: Feedback):
        try:
            return save(lookup(board), change)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
    return app


def tool_specs():
    string = {"type": "string"}
    inputs = dict(title=string, source=string, items={"type": "array", "items": Item.model_json_schema()})
    target = dict(board=string, project=string)
    for action, description, props in (
        ("create", "Create a local review from repo source directory or items. For film use Studio project.",
         dict(inputs, template=dict(string, enum=list(TEMPLATES)), project=string, compare={"type": "boolean"},
              groupBy=dict(string, enum=["none", "shot", "folder"]), selection=dict(string, enum=["single", "multiple"]))),
        ("update", "Append media to board, retaining numbers and feedback.", dict(inputs, board=string)),
        ("status", "Check board availability or Studio project notes.", target),
        ("results", "Read picks and notes by board or Studio project.", target),
    ):
        yield dict(name="wsmotion_review_" + action, description=description,
                   inputSchema=dict(type="object", properties=props, additionalProperties=False,
                                    required=["board"] if action == "update" else []))


def add_command(commands):
    cmd = commands.add_parser("review", help="WsReview local review boards")
    cmd.add_argument("action", choices=ACTIONS)
    cmd.add_argument("board", nargs="?")
    cmd.add_argument("--template", choices=TEMPLATES)
    cmd.add_argument("--source")
    cmd.add_argument("--project")
    cmd.add_argument("--title")
    cmd.add_argument("--group-by", dest="groupBy", choices=["none", "shot", "folder"])
    cmd.add_argument("--selection", choices=["single", "multiple"])
    cmd.add_argument("--compare", action="store_true", default=None)
    cmd.add_argument("--config", type=Path, help="UTF-8 JSON request")
    cmd.set_defaults(handler=run)


def run(args):
    from motionforge.__main__ import report
    options = read(args.config) if args.config else {}
    for key in ("board", "source", "project", "title", "template", "groupBy", "selection", "compare"):
        if getattr(args, key) is not None:
            options[key] = getattr(args, key)
    report(execute(args.action, **options))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(create_app(), host="127.0.0.1", port=8786, access_log=False)
