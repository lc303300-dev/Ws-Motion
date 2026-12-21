"""Local grade desk. The browser can edit six bounded parameters, never file paths."""

import base64
import hashlib
import threading
from functools import lru_cache
from math import ceil
from uuid import uuid4

import cv2
import numpy as np
from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from motionforge.grading import bench
from motionforge.grading.neural_mix import SHADER, Mix
from motionforge.io import atomic_json
from motionforge.schema import Project, read_spec
from motionforge.versions import (
    create_version,
    delivery_for,
    split_key,
    version_key,
    version_name,
)

_lock = threading.RLock()
_preview = threading.Lock()
_thumb_lock = threading.Lock()


def grade_project(spec, project):
    """Expose the original desk on both the source and its published outputs."""
    if not version_name(spec):
        return None
    if (bench.folder(spec) / "plan.json").is_file():
        return project
    report = delivery_for(spec) / "neural-finish.json"
    if report.is_file():
        try:
            run = read_spec(report)
            recipe = bench.folder(spec) / run["run"] / "recipe.json"
            if recipe.resolve().parent.parent != bench.folder(spec).resolve():
                return None
            source = spec.parent / read_spec(recipe)["spec"]
            if (
                source.resolve().parent == spec.parent
                and version_name(source)
                and source.is_file()
            ):
                return version_key(split_key(project)[0], version_name(source))
        except (ValueError, KeyError, TypeError, OSError):
            return None
    return None


class Preview(BaseModel):
    shot: int = Field(ge=0)
    time: float = Field(ge=0, allow_inf_nan=False)
    revision: str
    mix: Mix


class Save(BaseModel):
    revision: str
    mixes: dict[str, Mix]


class Render(BaseModel):
    revision: str
    name: str


def load(spec, revision=None):
    path = bench.folder(spec) / "plan.json"
    if not path.exists():
        raise HTTPException(
            404, "该版本尚未建立调色计划。请让 Agent 从神经渲染版本载入相机计划。"
        )
    plan = read_spec(path)
    doc = read_spec(spec)
    if (
        plan.get("schema") != bench.SCHEMA
        or plan["projectHash"] != bench.stamp(doc)
        or (revision is not None and revision != bench.stamp(plan))
    ):
        raise HTTPException(409, "工程或配方已有变化，请重新载入工作台。")
    return plan, doc


def save(spec, body):
    with _lock:
        plan, _ = load(spec, body.revision)
        if body.mixes.keys() != plan["assets"].keys():
            raise HTTPException(422, "素材集合不匹配")
        for k, mix in body.mixes.items():
            plan["assets"][k]["mix"] = mix.model_dump()
        atomic_json(bench.folder(spec) / "plan.json", plan)
        return {"revision": bench.stamp(plan)}


def jpeg(rgb):
    ok, buf = cv2.imencode(
        ".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 96]
    )
    if not ok:
        raise ValueError("预览压缩失败")
    return "data:image/jpeg;base64," + base64.b64encode(buf).decode("ascii")


def scope(f):
    y = bench.luma(f)
    v = np.percentile(y, [1, 50, 99.9])
    return {
        "low": round(float(v[0]), 2),
        "mid": round(float(v[1]), 2),
        "high": round(float(v[2]), 2),
        "white": round(float((y >= 100).mean()) * 100, 4),
    }


def rgb(f):
    return f.reformat(format="rgb24", src_colorspace="ITU709").to_ndarray()


def instruments(f):
    """Bin native P010 samples before browser RGB conversion or JPEG compression."""

    def density(index, width, height):
        counts = np.bincount(index.ravel(), minlength=width * height)
        return (
            np.minimum(255, 36 * np.sqrt(counts))
            .astype(np.uint8)
            .reshape(height, width)
        )

    y = np.clip(np.rint(179 - bench.luma(f) * 1.79), 0, 179).astype(np.int32)
    x = np.arange(f.width, dtype=np.int32) * 720 // f.width
    waveform = density(y * 720 + x, 720, 180)
    uv = f.planes[1]
    values = (
        np.frombuffer(uv, "<u2").reshape(uv.height, -1)[:, : f.width] >> 6
    ).astype("f")
    coords = np.clip(np.rint((values - 512) * 0.25 + 128), 0, 255).astype(np.int32)
    vector = density((255 - coords[:, 1::2]) * 256 + coords[:, ::2], 256, 256)
    return [base64.b64encode(data).decode("ascii") for data in (waveform, vector)]


@lru_cache(maxsize=2)
def decoded(files, index, stamps):
    return tuple(bench.frame(p, index) for p in files)


def preview(spec, body):
    plan, doc = load(spec, body.revision)
    if body.shot >= len(plan["shots"]):
        raise HTTPException(422, "镜头不存在")
    shot = plan["shots"][body.shot]
    row = plan["assets"][shot["key"]]
    index = bench.index_at(Project.model_validate(doc), shot, row, body.time)
    files = tuple(bench.paths(spec, doc, shot["key"], row))
    with _preview:
        pair = decoded(files, index, tuple(p.stat().st_mtime_ns for p in files))
        mask = bench.masks(spec, row)[index]
        final = bench.single(pair, mask, body.mix)
        images = [rgb(f) for f in (*pair, final)]
        alpha = (
            cv2.resize(mask[..., 0], (final.width, final.height)).astype("f")[..., None]
            / 255
        )
        overlay = images[0] * (1 - 0.6 * alpha) + np.array(
            [64, 237, 195], dtype="f"
        ) * (0.6 * alpha)
        return {
            "images": [jpeg(x) for x in images],
            "mask": jpeg(overlay.astype("uint8")),
            "scopes": [scope(f) for f in (*pair, final)],
            "instruments": instruments(final),
            "index": index,
        }


def shot_middle(shot):
    first = ceil(shot["start"] * 25 - 1e-6)
    stop = ceil(shot["end"] * 25 - 1e-6)
    if stop <= first:
        raise ValueError("该镜头没有可显示的帧")
    return (first + stop) // 2 / 25


def thumbnail(spec, shot_index):
    """A saved-mix midpoint, from the actual edit's source mapping, without overlays."""
    plan, doc = load(spec)
    if not 0 <= shot_index < len(plan["shots"]):
        raise HTTPException(404, "镜头不存在")
    shot = plan["shots"][shot_index]
    row = plan["assets"][shot["key"]]
    index = bench.index_at(Project.model_validate(doc), shot, row, shot_middle(shot))
    files = tuple(bench.paths(spec, doc, shot["key"], row))
    mask = bench.masks(spec, row)[index]
    mix = Mix.model_validate(row["mix"])
    identity = bench.stamp(
        [
            "shot-256-v1",
            SHADER,
            row["hashes"],
            index,
            mix.model_dump(),
            [p.stat().st_mtime_ns for p in files],
            hashlib.sha256(mask.tobytes()).hexdigest(),
        ]
    )
    path = spec.parent / ".cache" / "grade-shots" / (identity + ".jpg")
    if path.is_file():
        return path
    # Don't let a cold filmstrip saturate the decoder or queue up GPU previews.
    with _thumb_lock:
        if path.is_file():
            return path
        pair = tuple(bench.frame(p, index) for p in files)
        with _preview:
            f = bench.single(pair, mask, mix)
        picture = f.reformat(
            width=256, height=144, format="bgr24", src_colorspace="ITU709"
        )
        ok, buf = cv2.imencode(
            ".jpg", picture.to_ndarray(), [cv2.IMWRITE_JPEG_QUALITY, 91]
        )
        if not ok:
            raise ValueError("镜头缩略图生成失败")
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(f".{uuid4().hex}.tmp")
        try:
            temp.write_bytes(buf.tobytes())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    return path


def install_grade(app, workspace, web, library):
    jobs = {}

    @app.get("/grade")
    def page():
        return FileResponse(web / "grade.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/grade")
    def manifest(project: str):
        spec = workspace(project).store.path
        plan, _ = load(spec)
        keys = ("look", "settings", "mix", "auto", "analysis", "references")
        return {
            "title": plan["title"],
            "revision": bench.stamp(plan),
            "shots": plan["shots"],
            "assets": {k: {p: r[p] for p in keys} for k, r in plan["assets"].items()},
        }

    @app.get("/api/grade/shot")
    def shot_thumbnail(project: str, shot: int):
        try:
            path = thumbnail(workspace(project).store.path, shot)
        except (OSError, ValueError, RuntimeError) as e:
            raise HTTPException(422, str(e)) from e
        return FileResponse(
            path, media_type="image/jpeg", headers={"Cache-Control": "no-cache"}
        )

    @app.get("/api/grade/reference")
    def reference(project: str, ref: int):
        spec = workspace(project).store.path
        plan, _ = load(spec)
        label = f"ref-{ref}"
        if not any(
            r["id"] == label for a in plan["assets"].values() for r in a["references"]
        ):
            raise HTTPException(404, "未找到参考画面")
        return FileResponse(bench.folder(spec) / (label + ".jpg"))

    @app.post("/api/grade/preview")
    def compare(project: str, body: Preview):
        try:
            return preview(workspace(project).store.path, body)
        except (OSError, ValueError, RuntimeError) as e:
            raise HTTPException(422, str(e)) from e

    @app.post("/api/grade/save")
    def persist(project: str, body: Save):
        with _lock:
            if jobs.get(project, {}).get("busy"):
                raise HTTPException(409, "正在渲染，请稍后再保存")
            return save(workspace(project).store.path, body)

    @app.get("/api/grade/job")
    def status(project: str):
        return jobs.get(project, {})

    @app.post("/api/grade/render")
    def render(project: str, body: Render):
        item = workspace(project)
        spec = item.store.path
        base, _ = split_key(project)
        with _lock, item.store.lock:
            if any(j.get("busy") for j in jobs.values()):
                raise HTTPException(409, "已有调色任务正在渲染")
            plan, doc = load(spec, body.revision)
            if item.store.document != doc:
                raise HTTPException(409, "工程已更新，请刷新")
            try:
                library().check_name(base, body.name)
                target = create_version(spec, body.name)
            except (ValueError, OSError) as e:
                raise HTTPException(422, str(e)) from e
            jobs[project] = {
                "busy": True,
                "name": body.name,
                "total": len(plan["assets"]),
                "done": 0,
            }

        def run():
            try:

                def progress(n):
                    jobs[project] = dict(jobs[project], done=n)

                result = bench.develop(
                    target, bench.folder(spec) / "plan.json", progress
                )
                jobs[project] = {
                    "busy": False,
                    "id": version_key(base, body.name),
                    "review": result["review"],
                }
            except Exception as e:  # noqa: BLE001 - propagate background encoder failures to this job
                jobs[project] = {"busy": False, "error": str(e)}

        threading.Thread(target=run, daemon=True, name="grade-develop").start()
        return jobs[project]
