"""Shared looks. Only materialized project-relative cubes enter the edit."""
import hashlib
import json
import re
import tempfile
import threading
import zipfile
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from motionforge.core import cut_color
from motionforge.io import atomic_json

PACK = Path(__file__).with_name("looks.zip")
HOME = PACK.parents[2] / ".motionforge" / "luts"
LOCK = threading.RLock()


@lru_cache(maxsize=1)
def bundled():
    with zipfile.ZipFile(PACK) as pack:
        return {item["id"]: item for item in json.loads(pack.read("index.json"))}


def catalog():
    with LOCK:
        index = HOME / "library.json"
        if index.is_file():
            return json.loads(index.read_text(encoding="utf-8"))
        return {"groups": ["我的导入"], "items": []}


def new_group(name):
    name = " ".join(name.split())
    with LOCK:
        data = catalog()
        names = data["groups"] + [i["group"] for i in bundled().values()]
        if not 1 <= len(name) <= 32 or name.casefold() in {n.casefold() for n in names}:
            raise HTTPException(422, "请输入不重复的分组名，最多 32 个字符")
        data["groups"].append(name)
        atomic_json(HOME / "library.json", data)
        return {"group": name}


def store(group, name, body):
    if Path(name).suffix.lower() != ".cube" or len(body) > 32_000_000:
        raise HTTPException(422, "请选择不超过 32 MB 的 .cube 文件")
    key = hashlib.sha256(body).hexdigest()
    with LOCK:
        data = catalog()
        if group not in data["groups"]:
            raise HTTPException(422, "请选择用户分组")
        for item in data["items"]:
            if item["id"] == key and item["group"] == group:
                return dict(item, duplicate=True)
        HOME.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=HOME) as directory:
            temp = Path(directory) / "check.cube"
            temp.write_bytes(body)
            try:
                table = cut_color.read_cube(temp, temp.stat().st_mtime_ns)
            except (ValueError, IndexError, OverflowError) as error:
                raise HTTPException(422, "仅支持 2–65 阶、输入范围 0–1 的 RGB 3D LUT") from error
            grid = np.indices((17,)*3)[::-1].reshape(3,-1).T / 16
            rgb = np.rint(cut_color.lookup(table, grid).clip(0,1)*255).astype("uint8")
            preview = Path(directory) / "preview.rgb"
            preview.write_bytes(rgb.tobytes())
            temp.replace(HOME / (key + ".cube"))
            preview.replace(HOME / (key + ".rgb"))
        item = dict(group=group, id=key, name=Path(name).stem[:80], source="用户导入")
        data["items"].append(item)
        atomic_json(HOME / "library.json", data)
        return item


def read(key, suffix):
    if key in bundled():
        with zipfile.ZipFile(PACK) as pack:
            return pack.read(key + suffix)
    if re.fullmatch("[0-9a-f]{64}", key) and any(i["id"] == key for i in catalog()["items"]):
        path = HOME / (key + suffix)
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(HOME.resolve()):
            return path.read_bytes()
    raise HTTPException(404, "预设文件不存在")


def materialize(root, key):
    body = read(key, ".cube")
    folder = (root / "assets" / "luts").resolve()
    if not folder.is_relative_to(root.resolve()):
        raise HTTPException(422, "工程 LUT 目录无效")
    folder.mkdir(parents=True, exist_ok=True)
    title = bundled()[key]["name"] if key in bundled() else next(
        i["name"] for i in catalog()["items"] if i["id"] == key)
    stem = re.sub(r"[^\w-]+", "-", title).strip("-")[:48]
    path = folder / f"lut-{stem}-{hashlib.sha256(body).hexdigest()[:16]}.cube"
    with LOCK:
        try:
            with path.open("xb") as stream:
                stream.write(body)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != body:
                raise HTTPException(409, "工程 LUT 文件冲突")
    return {"path":path.relative_to(root.resolve()).as_posix()}


def install(app, workspace):
    @app.get("/api/looks")
    def listing():
        data = catalog()
        return {"groups": data["groups"], "items": [*bundled().values(), *data["items"]]}

    @app.post("/api/looks/group")
    def group(body: dict[str, str]):
        return new_group(body.get("name", ""))

    @app.post("/api/looks/import")
    async def upload(request: Request, group: str, name: str):
        body = bytearray()
        async for part in request.stream():
            body.extend(part)
            if len(body) > 32_000_000:
                raise HTTPException(413, "LUT 超过 32 MB")
        return await run_in_threadpool(store, group, name, body)

    @app.get("/api/looks/{key}/preview")
    def preview(key: str):
        return Response(read(key, ".rgb"), media_type="application/octet-stream",
                        headers={"Cache-Control":"private, max-age=3600"})

    @app.post("/api/looks/{key}/apply")
    def apply(key: str, project: str):
        return materialize(workspace(project).root, key)
