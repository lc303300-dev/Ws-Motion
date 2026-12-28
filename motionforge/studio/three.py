"""Local Three.js model storage and bounded RGBA -> ProRes 4444 bridge."""
import asyncio
import hashlib
import json
import struct
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

import av
from fastapi import HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, TypeAdapter

from motionforge.core.camera_sync import Capture, Header, publish
from motionforge.core.encoding import mp4_options, sdr_yuv
from motionforge.export import dlss5
from motionforge.core.timebase import frame_count
from motionforge.io import atomic_text, publish_new, replace_file
from motionforge.schema.scene3d import Digest, SceneID
from motionforge.studio.state import Conflict

WEB = Path(__file__).parent / "web"
CHUNK = 4 * 1024 * 1024


class Bake(BaseModel):
    sync: Literal[0, 1] = 0
    scene: SceneID
    revision: int


def folder(root, name):
    path = (root / "assets" / "three" / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("三维素材路径越界")
    path.mkdir(parents=True, exist_ok=True)
    return path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def model_file(root, key):
    TypeAdapter(Digest).validate_python(key)
    path = folder(root, "models") / (key + ".glb")
    if path.is_symlink() or not path.is_file() or digest(path) != key:
        raise ValueError("GLB 模型缺失或内容已更改，请重新导入")
    return path


def check_glb(path):
    with path.open("rb") as stream:
        magic, version, size, length, kind = struct.unpack("<4sIII4s", stream.read(20))
        if magic != b"glTF" or version != 2 or size != path.stat().st_size or kind != b"JSON" or length > 32 << 20:
            raise ValueError("需要有效的 glTF 2.0 二进制 GLB 文件")
        doc = json.loads(stream.read(length).decode("utf-8"))
    if not isinstance(doc, dict) or not doc.get("scenes"):
        raise ValueError("GLB 没有场景")
    for group in ("images", "buffers"):
        for entry in doc.get(group, []):
            if not isinstance(entry, dict) or "uri" in entry:
                raise ValueError("请导出贴图和缓冲区全部内嵌的 GLB")
    if {"KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_texture_basisu"} & set(doc.get("extensionsRequired", [])):
        raise ValueError("请导出未使用 Draco、Meshopt 或 KTX2 压缩的 GLB")


@lru_cache(maxsize=1)
def renderer_version():
    files = [WEB / "js/three-sync.js", WEB / "js/three-render.js", *sorted((WEB / "vendor/three").rglob("*.js"))]
    return hashlib.sha256("".join(map(digest, files)).encode("ascii")).hexdigest()


def recipe(project, scene):
    size = project.meta.renderCanvas
    w, h, fps = size.width, size.height, project.meta.fps
    if w % 2 or h % 2 or w * h > 33554432:
        raise ValueError("烘焙需要偶数画布，单帧不超过 33554432 像素")
    if scene.start + scene.duration > project.compositions["main"].duration + 1e-7:
        raise ValueError("三维片段超出主时间轴，请调整入点或时长")
    if not any(obj.visible for obj in scene.objects):
        raise ValueError("请至少保留一个可见物体")
    data = scene.model_dump(exclude={"name", "start", "dlss5"})
    for obj in data["objects"]:
        obj.pop("name")
    params = [renderer_version(), "prores-4444-straight-709-v1", w, h, fps, data]
    enhancement = dlss5.settings(w, h, scene.dlss5)
    if enhancement["dlss5"]:
        params.append(enhancement["dlss5Key"])
    key = hashlib.sha256(json.dumps(params, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return dict(width=w, height=h, fps=fps, frames=max(1, frame_count(scene.duration, fps)),
                key=key, **enhancement)


def valid_movie(path, plan):
    if not path.is_file() or path.is_symlink():
        return False
    try:
        with av.open(str(path)) as container:
            video = container.streams.video[0]
            codec_ok = (video.codec_context.name == "h264" if path.suffix.lower() == ".mp4"
                        else video.codec_context.name == "prores" and video.pix_fmt.startswith("yuva"))
            return (codec_ok
                    and (video.width, video.height) == (plan["width"], plan["height"])
                    and video.frames == plan["frames"] and abs(float(video.average_rate) - plan["fps"]) < .0001
                    and next(container.decode(video), None) is not None)
    except (OSError, ValueError, IndexError, TypeError, av.FFmpegError):
        return False


def attach(item, request, scene, plan, path, sidecar=None):
    store = item.store
    with store.lock:
        doc = store.document
        asset_id = "three-" + plan["key"]
        layer_id = "three-" + request.scene
        asset = dict(type="video", src=path.relative_to(item.root.resolve()).as_posix(),
                     duration=plan["frames"] / plan["fps"], fps=plan["fps"])
        if sidecar:
            asset["cameraSync"] = sidecar.relative_to(item.root.resolve()).as_posix()
        layer = {"id": layer_id, "name": scene.name, "group": "三维/" + scene.name, "type": "video",
                 "assetId": asset_id, "fit": "stretch", "in": scene.start, "out": scene.start + scene.duration}
        layers = doc["compositions"]["main"]["layers"]
        target = "/compositions/main/layers/"
        ops = []
        if "assets" in doc:
            ops.append(dict(op="add", path="/assets/" + asset_id, value=asset))
        else:
            ops.append(dict(op="add", path="/assets", value={asset_id: asset}))
        for index, old in enumerate(layers):
            if old["id"] == layer_id:
                if old["type"] != "video" or not old["assetId"].startswith("three-"):
                    raise ValueError("已有同名图层，请另建三维场景")
                # Scene controls own the clip bounds. Studio owns masks, transforms and blend.
                updated = {**old, "assetId": asset_id, "name": scene.name,
                           "in": scene.start, "out": scene.start + scene.duration}
                if old.get("group") == "三维/" + old.get("name", ""):
                    updated["group"] = layer["group"]
                ops.append(dict(op="replace", path=target + str(index), value=updated))
                previous = old["assetId"]
                # Keep the actual movie for undo/cache hits, but stop generating
                # proxies for obsolete takes. Other comps can share the same MOV.
                if previous != asset_id and not any(
                    other is not old and other.get("assetId") == previous
                    for comp in doc["compositions"].values() for other in comp["layers"]
                ) and not any((a.get("neural") or {}).get("sourceId") == previous
                              for a in doc["assets"].values()
                ) and doc["assets"][previous]["src"].startswith("assets/three/renders/"):
                    escaped = previous.replace("~", "~0").replace("/", "~1")
                    ops.append(dict(op="remove", path="/assets/" + escaped))
                break
        else:
            ops.append(dict(op="add", path=target + "-", value=layer))
        store.edit(ops, request.revision)
        return dict(type="done", revision=store.revision, asset=asset_id, layer=layer_id, bytes=path.stat().st_size)


def encoder(plan, path, log):
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "rawvideo",
           "-pixel_format", "rgba", "-video_size", f"{plan['width']}x{plan['height']}",
           "-framerate", str(plan["fps"]), "-i", "pipe:0", "-an"]
    if path.suffix.lower() == ".mp4":
        cmd += ["-vf", sdr_yuv("yuv420p", transfer="iec61966-2-1"),
                "-c:v", "libx264", "-preset", "fast", "-crf", "16", *mp4_options(plan["fps"])]
    else:
        cmd += ["-vf", sdr_yuv("yuva444p10le", transfer="iec61966-2-1"),
                "-c:v", "prores_ks", "-profile:v", "4444", "-alpha_bits", "16"]
    cmd += ["-threads", "4", "-colorspace", "bt709", "-color_primaries", "bt709",
            "-color_trc", "iec61966-2-1", str(path)]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


async def encode(ws, plan, destination, *, replace=True):
    samples = []
    pending = destination.with_name(uuid4().hex + ".tmp" + destination.suffix.lower())
    try:
        with tempfile.TemporaryFile(dir=destination.parent) as log, dlss5.session(plan) as nr:
            process = encoder(plan, pending, log)
            try:
                await ws.send_json({"type": "ready", "chunk": CHUNK, **plan})
                for i in range(plan["frames"]):
                    if plan.get("sync"):
                        packet = await asyncio.wait_for(ws.receive_bytes(), timeout=120)
                        header = Header.model_validate_json(packet)
                        if header.frame != i or (i and bool(samples) != bool(header.data)):
                            raise ValueError("Invalid camera frame sequence")
                        if header.data:
                            if "anchors" in plan and [p.id for p in header.data.points] != plan["anchors"]:
                                raise ValueError("Camera anchors do not match scene")
                            samples.append(header)
                        elif plan.get("key"):
                            raise ValueError("Missing Studio camera")
                    remaining = plan["width"] * plan["height"] * 4
                    rgba = bytearray() if nr else None
                    while remaining:
                        data = await asyncio.wait_for(ws.receive_bytes(), timeout=120)
                        if len(data) != min(remaining, CHUNK):
                            raise ValueError("RGBA 帧长度错误")
                        if nr:
                            rgba.extend(data)
                        else:
                            await asyncio.to_thread(process.stdin.write, data)
                        remaining -= len(data)
                    if nr:
                        enhanced = await asyncio.to_thread(nr.apply, rgba)
                        await asyncio.to_thread(process.stdin.write, enhanced)
                        del enhanced, rgba
                    await ws.send_json({"type": "frame", "count": i + 1})
                await asyncio.to_thread(process.stdin.close)
                if await asyncio.to_thread(process.wait, timeout=90):
                    raise BrokenPipeError()
            except BrokenPipeError:
                log.seek(0)
                raise ValueError("FFmpeg 编码失败 " + log.read(1000).decode("utf-8", "replace")) from None
            finally:
                if process.poll() is None:
                    process.kill()
                    await asyncio.to_thread(process.wait)
                if not process.stdin.closed:
                    process.stdin.close()
        if not await asyncio.to_thread(valid_movie, pending, plan):
            raise ValueError("视频编码、帧数、尺寸或 Alpha 验收失败")
        sidecar = await asyncio.to_thread(publish, pending, plan, samples) if samples else None
        if replace:
            replace_file(pending, destination)
        else:
            publish_new(pending, destination)
        return sidecar
    finally:
        pending.unlink(missing_ok=True)


def install_three(app, workspace, ui):
    active = set()

    @app.get("/3d")
    def studio_3d():
        return ui.page("three.html")

    @app.get("/api/three/dlss5")
    def dlss5_support(project: str | None = None):
        doc, _ = workspace(project).store.snapshot()
        size = doc.meta.renderCanvas
        plan = dlss5.settings(size.width, size.height)
        return {"available": plan["dlss5"], "message": plan["dlss5Status"]}

    @app.post("/api/three/model")
    async def import_model(request: Request, project: str | None = None):
        directory = folder(workspace(project).root, "models")
        temp = directory / (uuid4().hex + ".part")
        try:
            with temp.open("xb") as out:
                async for chunk in request.stream():
                    if out.tell() + len(chunk) > 256 << 20:
                        raise HTTPException(413, "GLB 不能超过 256 MB")
                    await asyncio.to_thread(out.write, chunk)
            await asyncio.to_thread(check_glb, temp)
            key = await asyncio.to_thread(digest, temp)
            replace_file(temp, directory / (key + ".glb"))
            return {"model": key}
        except (ValueError, TypeError, struct.error) as error:
            raise HTTPException(422, str(error) or "GLB 文件无效") from error
        finally:
            temp.unlink(missing_ok=True)

    @app.get("/api/three/model/{key}")
    def load_model(key: str, project: str | None = None):
        try:
            return FileResponse(model_file(workspace(project).root, key), media_type="model/gltf-binary")
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.websocket("/ws/three")
    async def bake(ws: WebSocket):
        if urlsplit(ws.headers.get("origin", "")).netloc != ws.headers.get("host"):
            await ws.close(code=1008)
            return
        await ws.accept()
        token = None
        try:
            item = workspace(ws.query_params.get("project"))
            request = Bake.model_validate(await asyncio.wait_for(ws.receive_json(), timeout=20))
            item.store.reload()
            project, revision = item.store.snapshot()
            if revision != request.revision:
                raise Conflict("工程已变化，请刷新后再烘焙")
            scene = project.scenes3d[request.scene]
            plan = await asyncio.to_thread(recipe, project, scene)
            for key in {obj.model for obj in scene.objects if obj.model}:
                await asyncio.to_thread(model_file, item.root, key)
            if request.sync:
                plan["sync"] = 1
                plan["anchors"] = [obj.anchorId for obj in scene.objects if obj.visible]
                if None in plan["anchors"]:
                    raise ValueError("重新打开并保存三维场景以补齐定位点 ID")
                plan["key"] = hashlib.sha256(("sync1:"+plan["key"]).encode("ascii")).hexdigest()
            destination = folder(item.root, "renders") / (plan["key"] + ".mov")
            if destination in active:
                raise ValueError("相同场景正在烘焙")
            token = destination
            active.add(token)
            cached = await asyncio.to_thread(valid_movie, destination, plan)
            sidecar = None
            pointer = destination.with_suffix(".sync")
            if cached and request.sync:
                try:
                    key = TypeAdapter(Digest).validate_python(pointer.read_text(encoding="utf-8"))
                    sidecar = destination.with_name(key+".camera.json")
                    capture = await asyncio.to_thread(Capture.load, sidecar, destination, plan["width"],
                                                      plan["height"], plan["fps"], plan["frames"])
                    cached = [p.id for p in capture.samples[0].data.points] == plan["anchors"]
                except (OSError, ValueError):
                    cached = False
            if not cached:
                sidecar = await encode(ws, plan, destination)
                if sidecar:
                    atomic_text(pointer, sidecar.name[:64])
            result = await asyncio.to_thread(attach, item, request, scene, plan, destination, sidecar)
            await ws.send_json({**result, "cached": cached, "dlss5": plan["dlss5"],
                                "dlss5Status": plan["dlss5Status"]})
        except WebSocketDisconnect:
            return
        except (Conflict, KeyError, ValueError, OSError, HTTPException, subprocess.SubprocessError) as error:
            await ws.send_json({"type": "error", "detail": str(error)[:1000]})
        finally:
            active.discard(token)
            if ws.client_state.name != "DISCONNECTED":
                await ws.close()
