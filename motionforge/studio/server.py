"""Loopback Studio Lite service and the binary Skia viewport protocol."""

import asyncio
import gc
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
from collections import OrderedDict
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

from motionforge.ae.runner import ae_export_supported
from motionforge.core.font_registry import FontRegistry
from motionforge.core.media_video import generate_proxy
from motionforge.export.ffmpeg_pipe import FORMATS, frame_count, render_project
from motionforge.export.verify import verify
from motionforge.io import atomic_json, project_delivery_directory
from motionforge.knowledge import case_asset, search
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import read_spec, resolve_asset
from motionforge.studio.state import Conflict, ProjectStore


WEB = Path(__file__).resolve().parent / "web"
TASKS = WEB.parents[2] / "tasks"
RAM_CHUNK_FRAMES = 8
RAM_CACHE_BYTES = 32 * 1024 * 1024
RAM_CACHE_FRAMES = 2048
RAM_QUALITIES = {"quarter": (.25, 480, 75), "half": (.5, 960, 82), "sharp": (1.0, 1440, 90)}


class Revision(BaseModel):
    revision: int | None = None


class Patch(Revision):
    operations: list[dict] = Field(max_length=128)


class Export(Revision):
    format: str


class OpenExport(BaseModel):
    relPath: str
    action: str = "folder"


class DeleteProject(BaseModel):
    projectId: str


def list_exports(project_root: Path):
    deliver = project_delivery_directory(project_root).resolve()
    if not deliver.is_dir():
        return []
    entries = []
    for file in deliver.iterdir():
        if not file.is_file() or file.name.startswith((".", "_")):
            continue
        suffix = file.suffix.lower()
        if suffix not in {".mp4", ".mov", ".webm"}:
            continue
        stat = file.stat()
        entries.append({
            "relPath": file.relative_to(deliver).as_posix(),
            "path": str(file),
            "name": file.name,
            "format": suffix.lstrip("."),
            "mtime": stat.st_mtime,
            "size": stat.st_size,
        })
    ae_dir = deliver / "after-effects"
    if ae_dir.is_dir():
        for file in ae_dir.iterdir():
            if not file.is_file() or file.name.startswith((".", "_")) or file.suffix.lower() != ".aep":
                continue
            stat = file.stat()
            entries.append({
                "relPath": file.relative_to(deliver).as_posix(),
                "path": str(file),
                "name": file.name,
                "format": "ae",
                "mtime": stat.st_mtime,
                "size": stat.st_size,
            })
    entries.sort(key=lambda item: item["mtime"], reverse=True)
    return entries


def has_console():
    if sys.platform != "win32":
        return bool(sys.stdout and getattr(sys.stdout, "isatty", lambda: False)())
    import ctypes

    return bool(ctypes.windll.kernel32.GetConsoleWindow())


def is_isolated_desktop():
    if sys.platform != "win32":
        return False
    import ctypes

    class _StartupInfo(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_uint32), ("lpReserved", ctypes.c_wchar_p),
            ("lpDesktop", ctypes.c_wchar_p), ("lpTitle", ctypes.c_wchar_p),
            ("dwX", ctypes.c_uint32), ("dwY", ctypes.c_uint32),
            ("dwXSize", ctypes.c_uint32), ("dwYSize", ctypes.c_uint32),
            ("dwXCountChars", ctypes.c_uint32), ("dwYCountChars", ctypes.c_uint32),
            ("dwFillAttribute", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32),
            ("wShowWindow", ctypes.c_uint16), ("cbReserved2", ctypes.c_uint16),
            ("lpReserved2", ctypes.c_void_p), ("hStdInput", ctypes.c_void_p),
            ("hStdOutput", ctypes.c_void_p), ("hStdError", ctypes.c_void_p),
        ]

    info = _StartupInfo()
    info.cb = ctypes.sizeof(info)
    ctypes.windll.kernel32.GetStartupInfoW(ctypes.byref(info))
    return bool(info.lpDesktop and info.lpDesktop.lower().startswith("exebox-"))


def open_local_target(target: Path, action: str):
    if action not in {"file", "folder"}:
        raise ValueError("Unsupported open action")
    if action == "folder":
        folder = target.parent if target.is_file() or not target.exists() else target
        if not folder.is_dir():
            raise FileNotFoundError("Export folder does not exist")
        if sys.platform == "win32":
            if target.is_file():
                subprocess.Popen(f'explorer.exe /select,"{target}"')
            else:
                os.startfile(str(folder))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)] if target.is_file() else ["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
        return str(folder)
    if not target.is_file():
        raise FileNotFoundError("Export file does not exist")
    if sys.platform == "win32":
        os.startfile(str(target))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])
    return str(target)


class StudioProject:
    def __init__(self, path):
        self.store = ProjectStore(path)
        self.root = self.store.path.parent
        self.proxies = {}
        self.attempted_proxies = set()


def task_projects(tasks):
    candidates = list(tasks.glob("*/project/spec.json"))
    candidates.extend(tasks.glob("_archive/*/*/project/spec.json"))
    projects = {}
    for path in candidates:
        task = path.parent.parent.relative_to(tasks)
        if len(task.parts) == 1 and task.name.startswith("_"):
            continue
        resolved = path.resolve()
        if resolved.is_relative_to(tasks) and resolved.is_file():
            projects[task.as_posix()] = resolved
    return projects


class Viewport:
    def __init__(self, root, proxies):
        self.root = root
        self.proxies = proxies
        self.lock = Lock()
        self.closed = False
        self.renderers = {}
        self.ram_identity = None
        self.ram_frames = OrderedDict()
        self.ram_bytes = 0

    def close(self):
        with self.lock:
            self.closed = True
            for _, renderer in self.renderers.values():
                renderer.close()
            self.renderers.clear()
            self.ram_frames.clear()
            self.ram_bytes = 0

    def ram_ranges(self):
        ranges = []
        for index in sorted(self.ram_frames):
            if ranges and ranges[-1][1] == index:
                ranges[-1][1] += 1
            else:
                ranges.append([index, index + 1])
        return ranges

    def ram_frame(self, project, revision, index, quality="quarter"):
        size = project.meta.renderCanvas
        ratio, edge, _ = RAM_QUALITIES[quality]
        scale = min(ratio, edge / max(size.width, size.height))
        t = index / project.meta.fps
        return self.frame(project, revision, t, scale, boxes=False, ram_index=index, ram_quality=quality)

    def frame(self, project, revision, t, scale, *, boxes=True, ram_index=None, ram_quality=None):
        with self.lock:
            if self.closed:
                raise RuntimeError("Viewport closed")
            return self._render_frame(project, revision, t, scale, boxes=boxes,
                                      ram_index=ram_index, ram_quality=ram_quality)

    def _render_frame(self, project, revision, t, scale, *, boxes=True, ram_index=None, ram_quality=None):
        start = time.perf_counter()
        proxy_paths = {} if scale == 1 or ram_quality == "sharp" else {
            name: self.proxies[asset.src] for name, asset in project.assets.items()
            if asset.type == "video" and self.proxies.get(asset.src)
        }
        identity = ram_quality, tuple(proxy_paths.items())
        if ram_index is not None:
            cache_identity = revision, identity
            if self.ram_identity != cache_identity:
                self.ram_frames.clear()
                self.ram_bytes = 0
                self.ram_identity = cache_identity
            if ram_index in self.ram_frames:
                self.ram_frames.move_to_end(ram_index)
                metadata, binary = self.ram_frames[ram_index]
                return {**metadata, "serverMs": round((time.perf_counter() - start) * 1000, 2)}, binary
        renderer_key = "ram" if ram_index is not None else scale
        _, video_edge, jpeg_quality = RAM_QUALITIES[ram_quality] if ram_quality else (None, None, 85)
        old_identity, renderer = self.renderers.get(renderer_key, (None, None))
        if renderer is None or old_identity != identity:
            if renderer is not None:
                renderer.close()
            renderer = Renderer(project, self.root, preview=True, proxy_paths=proxy_paths,
                                playback_edge=video_edge)
            self.renderers[renderer_key] = identity, renderer
        else:
            renderer.replace_project(project)
        surface, bounds = renderer.render(t, scale=scale, collect_boxes=boxes)
        png = scale == 1 and ram_quality is None
        encoded = surface.makeImageSnapshot().encodeToData(skia.kPNG if png else skia.kJPEG, jpeg_quality)
        if encoded is None:
            raise RuntimeError("Skia preview compression failed")
        w, h = surface.width(), surface.height()
        comp = project.compositions["main"]
        factor = min(w / comp.width, h / comp.height)
        metadata = {"type": "frame", "revision": revision, "t": t, "scale": scale, "width": w, "height": h,
                    "mime": "image/png" if png else "image/jpeg", "hitBoxes": bounds or [],
                    "designBox": [(w - comp.width * factor) / 2, (h - comp.height * factor) / 2, factor],
                    "serverMs": round((time.perf_counter() - start) * 1000, 2)}
        binary = bytes(encoded)
        if ram_index is not None:
            metadata["frameIndex"] = ram_index
            self.ram_frames[ram_index] = metadata, binary
            self.ram_bytes += len(binary)
            while self.ram_bytes > RAM_CACHE_BYTES or len(self.ram_frames) > RAM_CACHE_FRAMES:
                _, (_, removed) = self.ram_frames.popitem(last=False)
                self.ram_bytes -= len(removed)
        return metadata, binary


def studio_signature():
    package = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for folder in ("studio", "renderer", "schema"):
        root = package / folder
        if not root.is_dir():
            continue
        for file in sorted(root.rglob("*")):
            if file.is_file() and file.suffix in {".py", ".js", ".html", ".css"}:
                stat = file.stat()
                digest.update(f"{file.relative_to(package)}:{stat.st_mtime_ns}:{stat.st_size}\n".encode("utf-8"))
    return digest.hexdigest()[:16]


def create_app(path: Path, *, tasks: Path = TASKS, shutdown=None, restart=None):
    tasks = tasks.resolve()
    signature = studio_signature()
    initial = StudioProject(path)
    initial_id = next((key for key, value in task_projects(tasks).items() if value == initial.store.path), ".")
    opened = {initial_id: initial}
    viewports = {}
    project_lock = Lock()
    jobs = {}
    job_lock = Lock()
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="motionforge-export")

    def workspace(key):
        key = initial_id if key is None else key
        with project_lock:
            if key not in opened:
                path = task_projects(tasks).get(key)
                if path is None:
                    raise HTTPException(404, "找不到项目")
                try:
                    opened[key] = StudioProject(path)
                except (OSError, ValueError) as error:
                    raise HTTPException(422, f"无法打开项目：{error}") from error
            return opened[key]

    def open_projects():
        with project_lock:
            return tuple(opened.values())

    async def watch_project():
        while True:
            for item in open_projects():
                await asyncio.to_thread(item.store.reload)
            await asyncio.sleep(.18)

    async def prepare_proxies():
        while True:
            for item in open_projects():
                project, _ = item.store.snapshot()
                for asset in project.assets.values():
                    if asset.type != "video":
                        continue
                    try:
                        source = resolve_asset(item.root, asset.src)
                        fingerprint = asset.src, source.stat().st_mtime_ns
                        if fingerprint in item.attempted_proxies:
                            continue
                        item.attempted_proxies.add(fingerprint)
                        proxy = await asyncio.to_thread(generate_proxy, source, item.root / ".cache/proxy")
                        if proxy is not None:
                            item.proxies[asset.src] = proxy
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

    def state(item, key):
        store = item.store
        doc, project, revision, can_undo, can_redo, external_error = store.state()
        query = f"?project={quote(key, safe='')}" if key is not None else ""
        metadata = {name: {"url": f"/media/{quote(name, safe='')}{query}", **asset.model_dump()}
                    for name, asset in project.assets.items()}
        return {"path": str(store.path), "projectId": initial_id if key is None else key,
                "spec": doc, "revision": revision, "canUndo": can_undo, "canRedo": can_redo,
                "fontWarnings": FontRegistry(project, item.root).warnings(), "assets": metadata, "externalError": external_error,
                "exports": list_exports(item.root),
                "aeExportSupported": ae_export_supported(),
                "previewQualities": {mode: {"scale": ratio, "maxEdge": edge}
                                     for mode, (ratio, edge, _) in RAM_QUALITIES.items()}}

    def stage(job_id, **values):
        with job_lock:
            jobs[job_id].update(values)

    def export_job(job_id, item, project, kind):
        try:
            stage(job_id, status="rendering", progress=0)
            if kind == "ae":
                from motionforge.ae.runner import build_project

                result = build_project(item.store.path, inspect=True, project_override=project,
                                       progress=lambda label: stage(job_id, phase=label))
                inspection = result["verification"]
            else:
                path = project_delivery_directory(item.root) / f"studio.{kind}"
                result = render_project(project, item.root, path,
                                        progress=lambda n, total: stage(job_id, progress=n / total))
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
        elif request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    @app.get("/api/health")
    def health():
        return {"service": "motionforge-studio", "pid": os.getpid(), "signature": signature,
                "tasksRoot": str(tasks), "initialSpec": str(initial.store.path), "isolatedDesktop": is_isolated_desktop(),
                "hasConsole": has_console(), "canRestart": restart is not None,
                "aeExportSupported": ae_export_supported()}

    @app.post("/api/shutdown")
    def stop_server():
        if shutdown is not None:
            shutdown()
        return {"stopping": shutdown is not None, "pid": os.getpid()}

    @app.post("/api/restart")
    def restart_server():
        if restart is not None:
            restart()
        return {"restarting": restart is not None, "pid": os.getpid()}

    @app.get("/references")
    def references_page():
        return FileResponse(WEB / "references.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/references")
    def references(q: str = "", limit: int = 8, project: str | None = None):
        try:
            matches = search(q, limit, dynamic=True) if q.strip() else []
            local = []
            if project is not None:
                root = workspace(project).root
                folder = root.parent / "01-ref" if root.name == "project" else root / "01-ref"
                for file in sorted(folder.iterdir()) if folder.is_dir() else ():
                    if file.is_file() and file.suffix.lower() in {".mp4", ".m4v", ".webm", ".mov"} \
                            and file.resolve().is_relative_to(folder.resolve()):
                        url = f"/project-reference/{quote(file.name, safe='')}?project={quote(project, safe='')}"
                        local.append({"title_zh": file.stem, "timing_table": [], "local": True, "preview": {"original": url}})
            return {"matches": matches, "projectReferences": local}
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/project-reference/{name}")
    def project_reference(name: str, project: str):
        root = workspace(project).root
        folder = root.parent / "01-ref" if root.name == "project" else root / "01-ref"
        types = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime"}
        path = (folder / name).resolve()
        kind = types.get(path.suffix.lower())
        if path.parent != folder.resolve() or not path.is_file() or kind is None:
            raise HTTPException(404, "Project reference not found")
        return FileResponse(path, media_type=kind)

    @app.get("/reference-assets/{case}/{name:path}")
    def reference_asset(case: str, name: str):
        path = case_asset(case, name)
        if path is None or path.suffix.lower() not in {".html", ".css", ".js", ".png", ".jpg", ".jpeg",
                                                       ".webp", ".gif", ".svg", ".json", ".md", ".woff2"}:
            raise HTTPException(404, "Reference asset not found")
        policy = ("sandbox allow-scripts; default-src 'none'; script-src 'self' 'unsafe-inline'; "
                  "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; "
                  "frame-src 'self'; media-src 'self' blob:; base-uri 'none'; form-action 'none'")
        return FileResponse(path, headers={"Content-Security-Policy": policy, "Referrer-Policy": "no-referrer",
                                           "X-Content-Type-Options": "nosniff"})

    def deletable_task_dir(path):
        directory = (path.parent.parent if path.parent.name == "project" else path.parent).resolve()
        if directory.is_relative_to(tasks) and directory != tasks and not directory.name.startswith("_"):
            return directory
        return None

    @app.get("/api/projects")
    def list_projects():
        paths = task_projects(tasks)
        task_ids = set(paths)
        if initial.store.path.is_file():
            paths.setdefault(initial_id, initial.store.path)
        entries = []
        ordered = sorted(paths, key=lambda key: (not key.startswith("_archive/"), Path(key).name[:8].isdigit(), key),
                         reverse=True)
        for key in ordered:
            path = paths[key]
            name = path.parent.parent.name if path.parent.name == "project" else path.parent.name
            try:
                title = read_spec(path)["meta"]["title"]
            except (OSError, ValueError, KeyError, TypeError):
                title = name
            entries.append({"id": key, "title": title or name, "folder": name,
                            "archived": key.startswith("_archive/"),
                            "canDelete": key in task_ids and deletable_task_dir(path) is not None})
        return {"initial": initial_id, "projects": entries}

    @app.post("/api/projects/delete")
    def delete_project(body: DeleteProject):
        nonlocal initial, initial_id
        paths = task_projects(tasks)
        target_spec = paths.get(body.projectId)
        if target_spec is None:
            if body.projectId == initial_id and initial.store.path.is_file():
                raise HTTPException(403, "不能删除系统或受保护目录")
            raise HTTPException(404, "找不到要删除的项目")
        task_dir = deletable_task_dir(target_spec)
        if task_dir is None:
            raise HTTPException(403, "不能删除系统或受保护目录")
        with job_lock:
            if any(job["projectId"] == body.projectId and job["status"] in {"queued", "rendering", "verifying"}
                   for job in jobs.values()):
                raise HTTPException(409, "该项目正在导出中，请等待导出完成后再删除")
        with project_lock:
            opened.pop(body.projectId, None)
            active_viewports = list(viewports.pop(body.projectId, ()))
        for viewport in active_viewports:
            viewport.close()
        gc.collect()
        last_error = None
        for _ in range(6):
            try:
                shutil.rmtree(task_dir)
                last_error = None
                break
            except OSError as error:
                last_error = error
                time.sleep(0.1)
                gc.collect()
        if last_error is not None:
            raise HTTPException(409, f"无法删除项目目录（文件可能被其他程序占用）：{last_error}") from last_error
        remaining = task_projects(tasks)
        if body.projectId == initial_id and remaining:
            next_id = sorted(remaining, key=lambda key: (not key.startswith("_archive/"), Path(key).name[:8].isdigit(), key),
                             reverse=True)[0]
            initial_id = next_id
            initial = StudioProject(remaining[next_id])
            with project_lock:
                opened[next_id] = initial
        return {"deleted": body.projectId, "nextProjectId": initial_id if remaining else None}

    @app.get("/api/project")
    def get_project(project: str | None = None):
        return state(workspace(project), project)

    @app.post("/api/spec/patch")
    def edit(body: Patch, project: str | None = None):
        item = workspace(project)
        try:
            item.store.edit(body.operations, body.revision)
            return state(item, project)
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        except (ValidationError, ValueError) as error:
            raise HTTPException(422, str(error)) from error

    def history(body, backwards, project):
        item = workspace(project)
        try:
            item.store.restore(backwards=backwards, revision=body.revision)
            return state(item, project)
        except Conflict as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/undo")
    def undo(body: Revision, project: str | None = None):
        return history(body, True, project)

    @app.post("/api/redo")
    def redo(body: Revision, project: str | None = None):
        return history(body, False, project)

    @app.post("/api/export")
    def export(body: Export, project: str | None = None):
        item = workspace(project)
        document, revision = item.store.snapshot()
        if body.revision is not None and body.revision != revision:
            raise HTTPException(409, "Refresh before exporting an older project revision.")
        if body.format not in FORMATS and body.format != "ae":
            raise HTTPException(422, "Unsupported format")
        if body.format == "ae" and not ae_export_supported():
            raise HTTPException(422, "After Effects 原生导出暂仅支持 Windows，Mac 端已禁用此功能")
        job_id = uuid4().hex
        with job_lock:
            jobs[job_id] = {"status": "queued", "format": body.format, "revision": revision, "jobId": job_id,
                            "progress": 0, "projectId": initial_id if project is None else project}
            finished = [key for key, value in jobs.items() if value["status"] in {"done", "failed"}]
            for key in finished[:-40]:
                jobs.pop(key)
        worker.submit(export_job, job_id, item, document, body.format)
        return {"jobId": job_id}

    @app.get("/api/export/{job_id}")
    def export_status(job_id: str, project: str | None = None):
        key = initial_id if project is None else project
        with job_lock:
            if job_id not in jobs or jobs[job_id]["projectId"] != key:
                raise HTTPException(404, "Export job not found")
            return dict(jobs[job_id])

    @app.get("/api/exports")
    def exports_list(project: str | None = None):
        return {"exports": list_exports(workspace(project).root)}

    @app.post("/api/exports/open")
    def open_export_item(body: OpenExport, project: str | None = None):
        deliver = project_delivery_directory(workspace(project).root).resolve()
        target = (deliver / body.relPath).resolve()
        if not target.is_relative_to(deliver):
            raise HTTPException(403, "Invalid export path")
        try:
            opened_path = open_local_target(target, body.action)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except FileNotFoundError as error:
            raise HTTPException(404, str(error)) from error
        return {"opened": opened_path, "isolatedDesktop": is_isolated_desktop()}

    @app.post("/api/export/{job_id}/open-folder")
    def open_export_folder(job_id: str, project: str | None = None):
        key = initial_id if project is None else project
        with job_lock:
            job = jobs.get(job_id)
            if job is None or job["projectId"] != key:
                raise HTTPException(404, "Export job not found")
            render = job.get("render") or {}
        raw = render.get("aep") or render.get("output")
        if not raw:
            raise HTTPException(404, "Export output path not available")
        try:
            opened_path = open_local_target(Path(raw).resolve(), "folder")
        except FileNotFoundError as error:
            raise HTTPException(404, str(error)) from error
        return {"opened": opened_path, "isolatedDesktop": is_isolated_desktop()}

    @app.get("/media/{asset_id:path}")
    def media(asset_id: str, project: str | None = None):
        item = workspace(project)
        document, _ = item.store.snapshot()
        asset = document.assets.get(asset_id)
        if asset is None:
            raise HTTPException(404, "Unknown asset")
        try:
            return FileResponse(resolve_asset(item.root, asset.src))
        except (OSError, ValueError) as error:
            raise HTTPException(404, "Asset unavailable") from error

    @app.websocket("/ws/viewport")
    async def websocket(ws: WebSocket):
        origin = ws.headers.get("origin")
        if origin and urlsplit(origin).netloc != ws.headers.get("host"):
            await ws.close(code=1008)
            return
        try:
            project_key = ws.query_params.get("project")
            project_key = initial_id if project_key is None else project_key
            item = workspace(project_key)
        except HTTPException:
            await ws.close(code=1008)
            return
        await ws.accept()
        store = item.store
        viewport = Viewport(item.root, item.proxies)
        with project_lock:
            viewports.setdefault(project_key, set()).add(viewport)
        _, observed_revision = store.snapshot()

        async def transmit(result, command, *, ram=False):
            meta, binary = await result
            await ws.send_json({**meta, "requestId": command.get("requestId"), "ram": ram})
            await ws.send_bytes(binary)

        try:
            while not viewport.closed:
                try:
                    command = await asyncio.wait_for(ws.receive_json(), timeout=.10)
                except TimeoutError:
                    if viewport.closed:
                        break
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
                    fps = project.meta.fps
                    total = frame_count(project.meta.duration, fps)
                    last = (total - 1) / fps
                    scale = float(command.get("scale", .5))
                    if scale not in (.5, 1.0):
                        raise ValueError("preview scale must be 0.5 or 1.0")
                    if kind in {"seek", "preview_patch"}:
                        t = float(command.get("t", 0))
                        if not math.isfinite(t):
                            raise ValueError("preview time must be finite")
                        if kind == "preview_patch":
                            project, revision = store.temporary(command.get("operations", []), previous)
                        result = asyncio.to_thread(viewport.frame, project, revision, min(last, max(0.0, t)), scale)
                        await transmit(result, command)
                    elif kind == "ram_preview":
                        chunked = "frameStart" in command or "frameEnd" in command
                        quality = command.get("quality", "quarter")
                        if chunked:
                            if previous is not None and previous != revision:
                                continue
                            if quality not in RAM_QUALITIES:
                                raise ValueError("Unsupported RAM preview quality")
                            start, stop = command.get("frameStart"), command.get("frameEnd")
                            if (type(start) is not int or type(stop) is not int or not 0 <= start < stop <= total
                                    or stop - start > RAM_CHUNK_FRAMES):
                                raise ValueError("RAM preview requires up to 8 consecutive project frames")
                        else:
                            start = max(0, round(float(command.get("tStart", 0)) * fps))
                            stop = min(total, math.ceil(float(command.get("tEnd", last)) * fps))
                            if not 0 <= start < stop or (stop - start) / fps > 20:
                                raise ValueError("RAM preview requires a 0–20 second segment inside the project")
                        for i in range(start, stop):
                            result = (asyncio.to_thread(viewport.ram_frame, project, revision, i, quality) if chunked
                                      else asyncio.to_thread(viewport.frame, project, revision, i / fps, .5, boxes=False))
                            await transmit(result, command, ram=True)
                        message = {"type": "ram_done", "requestId": command.get("requestId"), "frames": stop - start}
                        if chunked:
                            message.update(revision=revision, quality=quality, ranges=viewport.ram_ranges())
                        await ws.send_json(message)
                    else:
                        raise ValueError(f"Unsupported viewport command: {kind}")
                except (ValueError, OSError, RuntimeError, OverflowError, TypeError, AttributeError) as error:
                    await ws.send_json({"type": "error", "requestId": command.get("requestId") if isinstance(command, dict)
                                        else None, "detail": str(error)})
        except (WebSocketDisconnect, json.JSONDecodeError):
            pass
        finally:
            with project_lock:
                peers = viewports.get(project_key)
                if peers is not None:
                    peers.discard(viewport)
                    if not peers:
                        viewports.pop(project_key, None)
            viewport.close()

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app
