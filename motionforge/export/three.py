"""Headless Three.js module runner. Uses neither a Studio project nor a build tool."""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from motionforge.core.timebase import frame_count
from motionforge.export import dlss5
from motionforge.studio.three import WEB, encode


def browser_path(explicit):
    if explicit:
        return explicit.resolve(strict=True)
    for name in ("chromium", "google-chrome", "msedge", "chrome"):
        if path := shutil.which(name):
            return Path(path)
    for prefix in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if folder := os.environ.get(prefix):
            for rel in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
                if (path := Path(folder)/rel).is_file():
                    return path
    raise ValueError("未找到 Chrome 或 Edge，请用 --browser 指定 Chromium 路径")


def render_script(args):
    source = args.source.resolve(strict=True)
    output = args.output.absolute()
    if not source.is_file() or source.suffix.lower() not in {".js", ".mjs"}:
        raise ValueError("请提供可信的本地 .js 或 .mjs 模块")
    if output.suffix.lower() not in {".mp4",".mov"}:
        raise ValueError("输出扩展名应为 .mp4 或 .mov")
    if output.exists() and not args.replace:
        raise ValueError("文件已存在，指定 --replace 才会替换")
    if (not 0 < args.fps <= 240 or not 0 < args.duration <= 86400 or
            any(n <= 0 or n%2 for n in (args.width,args.height))):
        raise ValueError("需要正偶数尺寸、有效时长和帧率")
    browser = browser_path(args.browser)
    output.parent.mkdir(parents=True, exist_ok=True)
    plan = dict(sync=1,width=args.width,height=args.height,fps=args.fps,duration=args.duration,
                frames=max(1,frame_count(args.duration,args.fps)),alpha=output.suffix.lower()==".mov")
    enabled = getattr(args, "dlss5", None)
    plan.update(dlss5.settings(args.width, args.height, enabled, strict=enabled is True, announce=True))
    host = "127.0.0.1"
    token = "/" + uuid4().hex
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    done = threading.Event()
    started = threading.Event()
    failure = []

    @app.get(token + "/")
    def index():
        return HTMLResponse("""<!doctype html><meta charset="utf-8">
        <script type="importmap">{"imports":{"three":"./lib/build/three.module.min.js",
        "three/addons/":"./lib/examples/jsm/"}}</script>
        <script type="module" src="./run.js"></script>""",
            headers={"Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline' blob:; "
                     f"connect-src 'self' ws://{host}:{port} blob: data:; img-src 'self' blob: data:; "
                     "worker-src 'self' blob:; object-src 'none'; frame-src 'none'"})

    @app.get(token + "/run.js")
    def runtime():
        return FileResponse(WEB/"js/three-run.js",media_type="text/javascript")

    @app.get(token + "/three-sync.js")
    def sync_module():
        return FileResponse(WEB/"js/three-sync.js",media_type="text/javascript")

    @app.get(token + "/source.js")
    def module():
        return FileResponse(source,media_type="text/javascript")

    app.mount(token+"/lib",StaticFiles(directory=WEB/"vendor/three"))
    if args.assets is not None:
        app.mount(token+"/assets",StaticFiles(directory=args.assets.resolve(strict=True)))

    @app.websocket(token + "/frames")
    async def frames(ws: WebSocket):
        if started.is_set() or ws.headers.get("origin") != f"http://{host}:{port}":
            await ws.close(code=1008)
            return
        started.set()
        await ws.accept()

        class Stream:
            async def receive_bytes(self):
                msg = await ws.receive()
                if msg.get("text"):
                    raise ValueError(msg["text"][:2000])
                if msg.get("bytes") is None:
                    raise RuntimeError("三维渲染进程中断")
                return msg["bytes"]

            async def send_json(self, message):
                if message["type"]=="frame":
                    n=message["count"]
                    if n==plan["frames"] or n % max(1,round(plan["fps"]))==0:
                        from motionforge.agent_output import progress
                        if progress(n, plan["frames"], max(1,round(plan["fps"]))):
                            print(f"Three.js {n}/{plan['frames']}",file=sys.stderr,flush=True)
                await ws.send_json(message)
        try:
            sidecar = await encode(Stream(), plan, output, replace=args.replace)
            if sidecar:
                plan["cameraSync"] = str(sidecar)
        except Exception as error:
            failure.append(str(error) or type(error).__name__)
        finally:
            done.set()
            await ws.close()

    start = time.monotonic()
    with socket.socket() as sock, tempfile.TemporaryDirectory(dir=output.parent,ignore_cleanup_errors=True) as temp:
        sock.bind((host,0))
        port = sock.getsockname()[1]
        config = uvicorn.Config(app,host=host,port=port,ws="websockets-sansio",
                                ws_per_message_deflate=False,log_level="error")
        server = uvicorn.Server(config)
        # Python 3.11 threads do not inherit the CLI output mode.
        from contextvars import copy_context
        thread = threading.Thread(target=copy_context().run, args=(server.run,),
                                  kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        process = None
        try:
            while not server.started:
                if not thread.is_alive() or time.monotonic()-start > 10:
                    raise RuntimeError("本地三维服务启动失败")
                time.sleep(.02)
            flags = ["--headless","--no-first-run","--disable-background-networking","--no-default-browser-check",
                     "--disable-background-timer-throttling","--disable-renderer-backgrounding",
                     f"--user-data-dir={Path(temp)/'profile'}"]
            if args.software:
                flags += ["--use-angle=swiftshader","--enable-unsafe-swiftshader"]
            process = subprocess.Popen([str(browser),*flags,f"http://{host}:{port}{token}/"],
                                       env={**os.environ,"TMP":temp,"TEMP":temp,"TMPDIR":temp},
                                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            while not done.wait(.15):
                if process.poll() is not None or not thread.is_alive():
                    raise RuntimeError("Chromium 或本地服务提前退出")
                if not started.is_set() and time.monotonic()-start>45:
                    raise RuntimeError("Chromium 未连接出帧服务，请检查 --browser")
            if failure:
                raise RuntimeError(failure[0])
        finally:
            if process and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            server.should_exit=True
            thread.join(10)
    return {**plan, "output":str(output),"bytes":output.stat().st_size,"seconds":round(time.monotonic()-start,2)}
