"""Task-wide source bin. Folder edits never rename source files or change clip IDs."""
import hashlib
import json
import re
import tempfile
from pathlib import Path, PureWindowsPath
from threading import RLock

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from PIL import Image

from motionforge.io import atomic_json
from motionforge.schema import load_project
from . import source_library as library

_lock = RLock()
_DEFAULT_FOLDERS = {"video": "视频", "image": "图片", "audio": "音频"}


def manifest(spec):
    return spec.parent.parent / "02-work" / "source-bin.json"


def read(spec):
    path = manifest(spec)
    if not path.exists():
        return dict(folders=[], locations={}, imports={})
    return json.loads(path.read_text(encoding="utf-8"))


def part(name):
    if (not isinstance(name, str) or not name or len(name) > 180 or name != name.strip(" .")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or PureWindowsPath(name).is_reserved()):
        raise ValueError("名称无效，请去掉路径分隔符、保留字符或首尾空格")
    return name


def check_folder(path):
    if not isinstance(path, str) or len(path) > 1024:
        raise ValueError("文件夹路径无效")
    if path:
        for name in path.split("/"):
            part(name)
    return path


def parents(folder):
    while folder:
        yield folder
        folder = folder.rpartition("/")[0]


def media_kind(name):
    ext = Path(part(name)).suffix.lower()
    for kind, extensions in (("image", library._images), ("video", library._video), ("audio", library._audio)):
        if ext in extensions:
            return kind
    raise ValueError("仅支持视频、图片和音频素材")


def asset_path(spec, key, name):
    return _asset_path(spec.parent.resolve(), key, name)


def _asset_path(root, key, name):
    if not re.fullmatch("[a-f0-9]{24}", key):
        raise ValueError("无效的素材编号")
    path = root / "assets" / "bin" / key / part(name)
    if path.resolve() != path:
        raise ValueError("素材目录不允许链接")
    return path


def imported(spec, data):
    root = spec.parent.resolve()
    return {key: (_asset_path(root, key, name), name, media_kind(name))
            for key, name in data["imports"].items()}


def _project(spec, project):
    return load_project(spec) if project is None and spec.is_file() else project


def _group_sources(data, sources):
    # Derive folders on read. An explicit location (including the root) always wins.
    folders = set(data["folders"])
    removed = set(data.get("removed", []))
    for key, kind in sources:
        if key in data["locations"] or key in data["imports"] or key in removed:
            continue
        folder = _DEFAULT_FOLDERS[kind]
        folders.add(folder)
        data["locations"][key] = folder
    data["folders"] = sorted(folders)


def inventory(spec, project=None, *, cache=None):
    project = _project(spec, project)
    with _lock:
        data = read(spec)
        entries, used = library.catalog(spec, project)
    rows = library.describe(project, entries, used, cache)
    _group_sources(data, ((row["id"], row["kind"]) for row in rows))
    for row in rows:
        key = row["id"]
        row["folder"] = data["locations"].get(key, "")
        if key in data["imports"]:
            row["src"] = f"assets/bin/{key}/{row['name']}"
    removed = set(data.get("removed", []))
    return dict(folders=data["folders"], items=[r for r in rows if r["id"] not in removed],
                removed=[r for r in rows if r["id"] in removed])


def organize(spec, command, project=None):
    with _lock:
        data = read(spec)
        files = library.files(spec, _project(spec, project))
        _group_sources(data, ((key, entry[2]) for key, entry in files.items()))
        folders = set(data["folders"])
        locations = data["locations"]
        op = command.get("op")
        source = check_folder(command.get("folder", ""))
        if source and source not in folders:
            raise ValueError("文件夹已变更，请刷新")
        removed = set(data.get("removed", []))
        if op in ("move", "remove", "restore"):
            key = command.get("key")
            if not isinstance(key, str) or key not in files:
                raise ValueError("素材不存在")
            if op == "remove":
                removed.add(key)
            elif op == "restore":
                removed.discard(key)
            elif key in removed:
                raise ValueError("素材已移除，请先恢复")
            else:
                locations[key] = source
            data["removed"] = sorted(removed)
        elif op == "create":
            target = "/".join(filter(None, [source, part(command.get("name"))]))
            check_folder(target)
            if target.casefold() in {f.casefold() for f in folders}:
                raise ValueError("已有同名文件夹")
            folders.add(target)
        elif source and op in ("rename", "delete"):
            inside = lambda path: path == source or path.startswith(source + "/")
            if op == "delete":
                if any(inside(p) for k,p in locations.items() if k not in removed) or any(inside(p) and p != source for p in folders):
                    raise ValueError("只能删除空文件夹")
                data["locations"] = {k:p for k,p in locations.items() if not inside(p)}
                folders.remove(source)
            else:
                target = source.rpartition("/")[0] + ("/" if "/" in source else "") + part(command.get("name"))
                if any(f != source and f.casefold() == target.casefold() for f in folders):
                    raise ValueError("已有同名文件夹")
                def renamed(path):
                    return check_folder(target + path[len(source):]) if inside(path) else path
                folders = {renamed(p) for p in folders}
                data["locations"] = {k: renamed(p) for k, p in locations.items()}
        else:
            raise ValueError("文件夹操作无效")
        data["folders"] = sorted(folders)
        atomic_json(manifest(spec), data)
        return {"ok": True, "folder": target if op in ("rename", "create") else source}


def commit(spec, temp, key, name, kind, folder):
    if kind == "image":
        with Image.open(temp) as image:
            image.verify()
    else:
        info = library.metadata(temp, kind, temp.stat().st_mtime_ns)
        if not info["duration"] > 0:
            raise ValueError("素材没有可用时长")
    with _lock:
        data = read(spec)
        if key in data["imports"] and asset_path(spec, key, name).is_file():
            if key not in data.get("removed", []):
                return dict(id=key, duplicate=True, folder=data["locations"].get(key, ""))
            data["removed"].remove(key)
            data["folders"] = sorted(set(data["folders"]).union(parents(folder)))
            data["locations"][key] = folder
            atomic_json(manifest(spec), data)
            return dict(id=key, duplicate=False, folder=folder)
        path = asset_path(spec, key, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise ValueError("目标文件已存在")
        data["imports"][key] = name
        data["folders"] = sorted(set(data["folders"]).union(parents(folder)))
        data["locations"][key] = folder
        temp.rename(path)
        try:
            atomic_json(manifest(spec), data)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return dict(id=key, duplicate=False, folder=folder)


def install(app, workspace, cache=None):
    @app.get("/api/source-bin")
    def get_bin(project: str | None = None):
        try:
            store = workspace(project).store
            return inventory(store.path, store.snapshot()[0], cache=cache)
        except (OSError, ValueError) as exc:
            raise HTTPException(422, "素材库不可用，请检查素材目录") from exc

    @app.post("/api/source-bin")
    def change_bin(command: dict, project: str | None = None):
        try:
            store = workspace(project).store
            return organize(store.path, command, store.snapshot()[0])
        except (ValueError, OSError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/source-bin/import")
    async def upload(request: Request, filename: str, folder: str = "", project: str | None = None):
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "请上传本地素材")
        spec = workspace(project).store.path
        try:
            kind = media_kind(filename)
            check_folder(folder)
            cache = spec.parent.resolve() / ".cache" / "bin-import"
            if cache.resolve() != cache:
                raise ValueError("缓存目录不允许链接")
            cache.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(filename.encode("utf-8") + b"\0")
            with tempfile.TemporaryDirectory(dir=cache) as td:
                temp = Path(td) / filename
                with temp.open("xb") as output:
                    def write(chunk):
                        digest.update(chunk)
                        output.write(chunk)
                    async for chunk in request.stream():
                        await run_in_threadpool(write, chunk)
                return await run_in_threadpool(commit, spec, temp, digest.hexdigest()[:24], filename, kind, folder)
        except (OSError, ValueError, TypeError, IndexError, ArithmeticError, Image.DecompressionBombError,
                library.av.error.FFmpegError) as exc:
            raise HTTPException(422, str(exc) if isinstance(exc, ValueError) else "无法读取或保存素材") from exc
