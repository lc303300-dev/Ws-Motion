"""Studio endpoints for the non-destructive picture stack."""
import hashlib
import struct
from pathlib import Path
from typing import Literal

import skia
from fastapi import HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from motionforge.core import cut_color
from motionforge.export.cut_fx import prepared
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import GRADE_TYPES, ClipGrade

PreviewMode = Literal["eighth", "quarter", "half", "sharp"]


def preview_edge(canvas, limits):
    ratio, cap, _ = limits
    return min(max(canvas.width, canvas.height) * ratio, cap)


def install(app, workspace, qualities):
    from . import lut_library
    lut_library.install(app, workspace)

    def snapshot(key, revision):
        item = workspace(key)
        spec, current = item.store.snapshot()
        if current != revision:
            raise HTTPException(409, "时间线已修改")
        return item, spec

    @app.post("/api/cut/table")
    def table(layer: str, revision: int, t: float, project: str | None = None, grade: ClipGrade | None = None):
        item, spec = snapshot(project, revision)
        video = next((l for l in spec.compositions["main"].layers if l.id == layer and l.type in GRADE_TYPES), None)
        try:
            if video is not None:
                result = cut_color.recipe(spec, item.root, video, t, grade)
            elif layer in cut_color.solid_cards(spec):
                result = cut_color.card_recipe(spec, item.root, t)
            else:
                raise HTTPException(404, "镜头不可用")
            return Response(result[0] if result else b"", media_type="application/octet-stream")
        except (OSError, ValueError, IndexError) as error:
            raise HTTPException(422, "请核对 LUT 文件") from error

    @app.get("/api/cut/grade")
    def grade(revision: int, layer: str, frame: int, ai: bool = False, project: str | None = None,
              size: PreviewMode = "half", live: bool = False):
        from .cut_monitor import monitor
        item, spec = snapshot(project, revision)
        t = frame / spec.meta.fps
        video = next((l for l in spec.compositions["main"].layers
                      if l.id == layer and l.enabled and l.type in GRADE_TYPES
                      and l.start <= t < (l.out or spec.meta.duration)), None)
        if video is None:
            raise HTTPException(422, "请将播放头移到视频、图片或预合成片段上")
        try:
            edge = preview_edge(spec.meta.renderCanvas, qualities[size])
            result = monitor(spec, item.root, video, frame, ai, edge, live)
            snapshot(project, revision)
            return result
        except (RuntimeError, ValueError, OSError) as error:
            raise HTTPException(422, str(error)[:350]) from error

    @app.get("/api/cut/live")
    def live(revision: int, frame: int, project: str | None = None, count: int = 75,
             size: PreviewMode = "half"):
        from . import cut_live
        item,spec = snapshot(project, revision)
        if not 0 <= frame < spec.meta.duration*spec.meta.fps or not 1<=count<=150:
            raise HTTPException(422, "画面位置超出工程")
        if not cut_live.available():
            raise HTTPException(503, "未安装 DLSS 预览组件")
        edge = preview_edge(spec.meta.renderCanvas, qualities[size])
        frames = cut_live.stream(spec,item.root,frame,count,edge,
                                 lambda:item.store.snapshot()[1]==revision)
        return StreamingResponse(frames,media_type="application/octet-stream",
                                 headers={"Cache-Control":"no-store"})

    @app.get("/api/cut/preview")
    def preview(revision: int, frame: int, project: str | None = None, count: int = 1,
                size: PreviewMode = "half"):
        item, spec = snapshot(project, revision)
        t = frame / spec.meta.fps
        if not 0 <= t < spec.meta.duration or not 1 <= count <= 120:
            raise HTTPException(422, "画面位置超出工程")
        try:
            def current():
                snapshot(project, revision)

            edge = preview_edge(spec.meta.renderCanvas, qualities[size])
            with prepared(spec, item.root, frame=frame, count=count, cancel=current, preview_edge=edge) as plates:
                with Renderer(spec, item.root, preview=True) as renderer:
                    renderer.enhanced = plates
                    chunks = []
                    scale = min(1, edge / max(spec.meta.renderCanvas.width, spec.meta.renderCanvas.height))
                    for index in range(frame, frame+count):
                        current()
                        pos = index/spec.meta.fps
                        if not any(a <= pos < b for spans in plates.values() for a,b,_ in spans):
                            continue
                        surface, _ = renderer.render(pos, scale=scale)
                        data = bytes(surface.makeImageSnapshot().encodeToData(skia.kJPEG, 94))
                        chunks.extend((struct.pack("<II", index, len(data)), data))
                    return Response(b"".join(chunks),media_type="application/octet-stream",
                                    headers={"Cache-Control":"no-store"})
        except (RuntimeError, ValueError, OSError) as error:
            raise HTTPException(422, str(error)[:350]) from error

    @app.get("/api/cut/luts")
    def luts(project: str | None = None):
        root = workspace(project).root
        return sorted(p.relative_to(root).as_posix() for p in (root / "assets").rglob("*")
                      if p.suffix.lower() == ".cube" and p.is_file() and p.resolve().is_relative_to(root.resolve()))

    @app.post("/api/cut/luts")
    async def upload(request: Request, name: str, project: str | None = None):
        root = workspace(project).root
        folder = (root / "assets" / "luts").resolve()
        if not folder.is_relative_to(root.resolve()) or Path(name).suffix.lower() != ".cube":
            raise HTTPException(422, "请选择 .cube 文件")
        data = bytearray()
        async for part in request.stream():
            data.extend(part)
            if len(data) > 32_000_000:
                raise HTTPException(413, "LUT 超过 32 MB")
        folder.mkdir(parents=True, exist_ok=True)
        stem = "".join(c for c in Path(name).stem if c.isalnum() or c in "-_")[:48]
        path = folder / f"lut-{stem}-{hashlib.sha256(data).hexdigest()[:16]}.cube"
        created = False
        try:
            with path.open("xb") as out:
                out.write(data)
                created = True
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != data:
                raise HTTPException(409, "LUT 文件冲突")
        try:
            cut_color.read_cube(path, path.stat().st_mtime_ns)
        except (ValueError, IndexError) as error:
            if created:
                path.unlink(missing_ok=True)
            raise HTTPException(422, "仅支持 2–65 阶标准 RGB 3D LUT") from error
        return {"path":path.relative_to(root).as_posix()}

