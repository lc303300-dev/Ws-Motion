"""Loopback Studio Lite service and the binary Skia viewport protocol."""

import asyncio
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock
from urllib.parse import quote, urlsplit
from uuid import uuid4

import skia
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse
from starlette.staticfiles import StaticFiles

from motionforge.core.font_registry import FontRegistry
from motionforge.core.media_video import generate_proxy
from motionforge.export.ffmpeg_pipe import FORMATS, frame_count, render_project
from motionforge.export.verify import verify
from motionforge.io import atomic_json
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import resolve_asset
from motionforge.studio.state import Conflict, ProjectStore


WEB = Path(__file__).resolve().parent / "web"


class Revision(BaseModel):
    revision: int | None = None


class Patch(Revision):
    operations: list[dict] = Field(max_length=128)


class Export(Revision):
    format: str = "mp4"


class Viewport:
    def __init__(self, root, proxies):
        self.root = root
        self.proxies = proxies
        self.renderers = {}

    def close(self):
        for _, renderer in self.renderers.values():
            renderer.close()
        self.renderers.clear()

    def frame(self, project, revision, t, scale, *, boxes=True):
        start = time.perf_counter()
        proxy_paths = {} if scale == 1 else {name: self.proxies[asset.src] for name, asset in project.assets.items()
                                             if asset.type == "video" and asset.src in self.proxies}
        identity = tuple(proxy_paths.items())
        old_identity, renderer = self.renderers.get(scale, (None, None))
        if renderer is None or old_identity != identity:
            if renderer is not None:
                renderer.close()
            renderer = Renderer(project, self.root, preview=True, proxy_paths=proxy_paths)
            self.renderers[scale] = identity, renderer
        else:
            renderer.replace_project(project)
        surface, bounds = renderer.render(t, scale=scale, collect_boxes=boxes)
        png = scale == 1
        encoded = surface.makeImageSnapshot().encodeToData(skia.kPNG if png else skia.kJPEG, 85)
        if encoded is None:
            raise RuntimeError("Skia preview compression failed")
        w, h = surface.width(), surface.height()
        comp = project.compositions["main"]
        factor = min(w / comp.width, h / comp.height)
        metadata = {"type": "frame", "revision": revision, "t": t, "scale": scale, "width": w, "height": h,
                    "mime": "image/png" if png else "image/jpeg", "hitBoxes": bounds or [],
                    "designBox": [(w - comp.width * factor) / 2, (h - comp.height * factor) / 2, factor],
                    "serverMs": round((time.perf_counter() - start) * 1000, 2)}
        return metadata, bytes(encoded)


def create_app(path: Path):
    store = ProjectStore(path)
    root = store.path.parent
    proxies = {}
    attempted_proxies = set()
    jobs = {}
    job_lock = Lock()
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="motionforge-export")
    delivery = (root.parent if root.name == "project" else root) / "04-deliver"

    async def watch_project():
        while True:
            await asyncio.to_thread(store.reload)
            await asyncio.sleep(.18)

    async def prepare_proxies():
        while True:
            project, _ = store.snapshot()
            for asset in project.assets.values():
                if asset.type != "video":
                    continue
                try:
                    source = resolve_asset(root, asset.src)
                    fingerprint = asset.src, source.stat().st_mtime_ns
                    if fingerprint in attempted_proxies:
                        continue
                    attempted_proxies.add(fingerprint)
                    proxy = await asyncio.to_thread(generate_proxy, source, root / ".cache/proxy")
                    proxies[asset.src] = proxy
                except (OSError, ValueError, RuntimeError):
                    continue
                except Exception as error:
                    # A failed preview derivative never prevents native-source playback.
                    print(f"MotionForge preview proxy: {error}")
            await asyncio.sleep(.4)

    @asynccontextmanager
    async def lifespan(_):
        watcher = asyncio.create_task(watch_project())
        proxy_task = asyncio.create_task(prepare_proxies())
        try:
            yield
        finally:
            watcher.cancel()
            proxy_task.cancel()
            await asyncio.gather(watcher, proxy_task, return_exceptions=True)
            worker.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="MotionForge Studio Lite", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])

    def state():
        doc, project, revision, can_undo, can_redo, external_error = store.state()
        metadata = {name: {"url": f"/media/{quote(name, safe='')}", **asset.model_dump()}
                    for name, asset in project.assets.items()}
        return {"path": str(store.path), "spec": doc, "revision": revision, "canUndo": can_undo, "canRedo": can_redo,
                "fontWarnings": FontRegistry(project, root).warnings(), "assets": metadata, "externalError": external_error}

    def stage(job_id, **values):
        with job_lock:
            jobs[job_id].update(values)

    def export_job(job_id, project, kind):
        try:
            stage(job_id, status="rendering", progress=0)
            if kind == "ae":
                from motionforge.ae.runner import build_project

                result = build_project(store.path, inspect=True, project_override=project,
                                       progress=lambda label: stage(job_id, phase=label))
                inspection = result["verification"]
            else:
                path = delivery / f"studio.{kind}"
                result = render_project(project, root, path, progress=lambda n, total: stage(job_id, progress=n / total))
                stage(job_id, status="verifying")
                inspection = verify(path, project)
                atomic_json(path.with_suffix(".verify.json"), inspection)
            stage(job_id, status="done" if inspection["pass"] else "failed", progress=1,
                  render=result, verification=inspection)
        except Exception as error:
            stage(job_id, status="failed", error=str(error))

    @app.middleware("http")
    async def local_origin(request: Request, next_handler):
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and urlsplit(origin).netloc != request.headers.get("host"):
            from starlette.responses import JSONResponse

            return JSONResponse({"detail": "Use the local Studio origin"}, status_code=403)
        response = await next_handler(request)
        if request.url.path.startswith("/api/") or request.url.path == "/":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    @app.get("/api/project")
    def get_project():
        return state()

    @app.post("/api/spec/patch")
    def edit(body: Patch):
        try:
            store.edit(body.operations, body.revision)
            return state()
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        except (ValidationError, ValueError) as error:
            raise HTTPException(422, str(error)) from error

    def history(body, backwards):
        try:
            store.restore(backwards=backwards, revision=body.revision)
            return state()
        except Conflict as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/undo")
    def undo(body: Revision):
        return history(body, True)

    @app.post("/api/redo")
    def redo(body: Revision):
        return history(body, False)

    @app.post("/api/export")
    def export(body: Export):
        project, revision = store.snapshot()
        if body.revision is not None and body.revision != revision:
            raise HTTPException(409, "Refresh before exporting an older project revision.")
        if body.format not in FORMATS and body.format != "ae":
            raise HTTPException(422, "Unsupported format")
        job_id = uuid4().hex
        with job_lock:
            jobs[job_id] = {"status": "queued", "format": body.format, "revision": revision, "jobId": job_id,
                            "progress": 0}
            finished = [key for key, value in jobs.items() if value["status"] in {"done", "failed"}]
            for key in finished[:-40]:
                jobs.pop(key)
        worker.submit(export_job, job_id, project, body.format)
        return {"jobId": job_id}

    @app.get("/api/export/{job_id}")
    def export_status(job_id: str):
        with job_lock:
            if job_id not in jobs:
                raise HTTPException(404, "Export job not found")
            return dict(jobs[job_id])

    @app.get("/media/{asset_id:path}")
    def media(asset_id: str):
        project, _ = store.snapshot()
        asset = project.assets.get(asset_id)
        if asset is None:
            raise HTTPException(404, "Unknown asset")
        try:
            return FileResponse(resolve_asset(root, asset.src))
        except (OSError, ValueError) as error:
            raise HTTPException(404, "Asset unavailable") from error

    @app.websocket("/ws/viewport")
    async def websocket(ws: WebSocket):
        origin = ws.headers.get("origin")
        if origin and urlsplit(origin).netloc != ws.headers.get("host"):
            await ws.close(code=1008)
            return
        await ws.accept()
        viewport = Viewport(root, proxies)
        _, observed_revision = store.snapshot()

        async def frame(project, revision, t, scale, command, *, ram=False):
            meta, binary = await asyncio.to_thread(viewport.frame, project, revision, t, scale, boxes=not ram)
            await ws.send_json({**meta, "requestId": command.get("requestId"), "ram": ram})
            await ws.send_bytes(binary)

        try:
            while True:
                try:
                    command = await asyncio.wait_for(ws.receive_json(), timeout=.10)
                except TimeoutError:
                    _, revision = store.snapshot()
                    if revision != observed_revision:
                        await ws.send_json({"type": "reload", "revision": revision})
                        observed_revision = revision
                    continue
                try:
                    kind = command.get("cmd")
                    project, revision = store.snapshot()
                    previous = command.get("revision")
                    if previous is None or previous == revision:
                        observed_revision = revision
                    else:
                        await ws.send_json({"type": "reload", "revision": revision})
                        observed_revision = revision
                    last = (frame_count(project.meta.duration, project.meta.fps) - 1) / project.meta.fps
                    scale = float(command.get("scale", .5))
                    if scale not in (.5, 1.0):
                        raise ValueError("preview scale must be 0.5 or 1.0")
                    if kind in {"seek", "preview_patch"}:
                        t = float(command.get("t", 0))
                        if not math.isfinite(t):
                            raise ValueError("preview time must be finite")
                        if kind == "preview_patch":
                            project, revision = store.temporary(command.get("operations", []), previous)
                        await frame(project, revision, min(last, max(0.0, t)), scale, command)
                    elif kind == "ram_preview":
                        fps = project.meta.fps
                        start = max(0, round(float(command.get("tStart", 0)) * fps))
                        stop = min(frame_count(project.meta.duration, fps), math.ceil(float(command.get("tEnd", last)) * fps))
                        if not 0 <= start < stop or (stop - start) / fps > 20:
                            raise ValueError("RAM preview requires a 0–20 second segment inside the project")
                        for i in range(start, stop):
                            await frame(project, revision, i / fps, .5, command, ram=True)
                        await ws.send_json({"type": "ram_done", "requestId": command.get("requestId"), "frames": stop - start})
                    else:
                        raise ValueError(f"Unsupported viewport command: {kind}")
                except (ValueError, OSError, RuntimeError, OverflowError, TypeError, AttributeError) as error:
                    await ws.send_json({"type": "error", "requestId": command.get("requestId") if isinstance(command, dict)
                                        else None, "detail": str(error)})
        except (WebSocketDisconnect, json.JSONDecodeError):
            pass
        finally:
            viewport.close()

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app
