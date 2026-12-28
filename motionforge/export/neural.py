"""Native-size Visual Enhancer NR. Only accept generated, NR-only settings."""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import av
from PIL import Image

from motionforge.core.animation import source_time
from motionforge.core.encoding import mp4_options
from motionforge.schema.project import resolve_asset


def executable():
    path = os.environ.get("MOTIONFORGE_VE_CLI")
    if not path:
        portable = Path(__file__).resolve().parents[2]/"tasks/_cache/visual-enhancer/v28/VE_CLI.exe"
        path = portable if portable.is_file() else shutil.which("VE_CLI.exe")
    if not path or not Path(path).is_file():
        raise ValueError("未找到 Visual Enhancer。设置 MOTIONFORGE_VE_CLI 指向 VE_CLI.exe 后重启 Studio。")
    return Path(path).resolve()


def preset(settings):
    return {"format": "dlss5-visual-enhancer-settings-preset", "schema_version": 41,
            "name": "MotionForge NR", "settings": {
                "video_enabled_stages": ["neural_model"],
                "nr_passes": settings.passes, "nr_intensity": settings.strength,
                "nr_optical_flow_quality": settings.flow,
                "local_tone_strength": settings.tone, "local_structure_strength": settings.structure}}


def run(cmd, stop, cwd):
    if stop.is_set():
        raise RuntimeError("已取消")
    # Read both pipes while the process is alive. Avoid inherited console windows.
    with subprocess.Popen([str(arg) for arg in cmd], cwd=cwd, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        deadline = time.monotonic()+21600
        while True:
            try:
                out, err = proc.communicate(timeout=.1)
                break
            except subprocess.TimeoutExpired:
                if stop.is_set() or time.monotonic() > deadline:
                    proc.kill()
                    proc.communicate()
                    raise RuntimeError("已取消" if stop.is_set() else "处理超时")
        if stop.is_set():
            raise RuntimeError("已取消")
        if proc.returncode:
            raise RuntimeError((err.strip() or out.strip() or f"退出码 {proc.returncode}")[-800:])
        return out


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect(path, stop):
    with av.open(str(path)) as video:
        stream = video.streams.video[0]
        stream.thread_type = "AUTO"
        rate = stream.average_rate or stream.guessed_rate
        if not rate or rate <= 0 or rate > 240 or stream.width % 2 or stream.height % 2:
            raise ValueError("需要偶数尺寸、有效帧率的源视频")
        if stream.codec_context.color_trc in (16, 18):
            raise ValueError("暂仅处理 SDR，已保留 HDR 原片")
        count = 0
        alpha = False
        for frame in video.decode(stream):
            if stop.is_set():
                raise RuntimeError("已取消")
            if count == 0:
                alpha = any(c.is_alpha for c in frame.format.components)
                if frame.rotation or stream.metadata.get("alpha_mode") == "1" and not alpha:
                    raise ValueError("请先将旋转视频或透明 WebM 转为正向 MP4 或带透明通道的 MOV")
                origin = frame.time
            if frame.time is None or abs(frame.time-origin-count/float(rate)) > .002:
                raise ValueError("检测到可变帧率或不连续时间戳，未更改原片")
            count += 1
        if not count:
            raise ValueError("未解码出视频帧")
        return stream.width, stream.height, rate, count, alpha


def check_plan(plan, w, h, fps):
    items = plan.get("items") or []
    if (not plan.get("ok") or len(items) != 1 or items[0].get("stages") != ["neural_model", "export"]
            or (items[0].get("width"), items[0].get("height")) != (w, h)
            or abs(items[0].get("fps", 0)-float(fps)) > .001):
        raise ValueError("VE 的执行计划包含其他效果或改变了画幅、帧率，已停止")


# Studio serializes GPU jobs. Keep only the latest live input, and always
# revalidate source timing and contents for clip and full renders.
_live_info = None
_live_input = None


def live_info(src, cli, stop):
    global _live_info
    def signature(path):
        st = path.stat()
        return path, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino
    key = signature(src), signature(cli)
    cached = _live_info
    if cached and cached[0] == key:
        return cached[1]
    info = inspect(src, stop), digest(src), digest(cli)
    _live_info = key, info
    return info


def live_pair(source, enhanced, path):
    """Stack the exact input and lossless output without two video transcodes."""
    with av.open(str(source)) as before, av.open(str(enhanced)) as after:
        left = next(before.decode(video=0)).to_image()
        right = next(after.decode(video=0)).to_image()
    if left.size != right.size:
        raise ValueError("对比帧尺寸不一致")
    pair = Image.new("RGB", (left.width * 2, left.height))
    pair.paste(left)
    pair.paste(right, (left.width, 0))
    pair.save(path, compress_level=1)


def process(root, source_id, asset, layer, req, stop, stage):
    global _live_input
    cli = executable()
    src = resolve_asset(root, asset.src)
    # Live pairs are always unmixed. The original slider runs on the canvas.
    live = req.mode == "live"
    settings = req.settings.model_copy(update={"original": 0.0}) if live else req.settings
    root = root.resolve()
    cache = (root/".cache/neural").resolve()
    dest = (root/"assets/neural").resolve()
    if any(not folder.is_relative_to(root) for folder in (cache, dest)):
        raise ValueError("输出必须在工程内")
    stage("检查原片")
    if live:
        info, source_hash, cli_hash = live_info(src, cli, stop)
    else:
        info, source_hash, cli_hash = inspect(src, stop), digest(src), digest(cli)
    w, h, fps, frames, alpha = info
    pos = source_time(layer, max(layer.start, req.time), frames/float(fps), float(fps))
    at = min(frames-1, max(0, math.floor(pos*fps+1e-6)))
    count = min(frames, 1 if live or req.mode == "frame" else round(3*fps))
    first = min(at, frames-count)
    full = req.mode == "full"
    start, total = (0, frames) if full else (first, count)
    key = hashlib.sha256(json.dumps([1, source_hash, cli_hash, source_id, settings.model_dump(),
                                     req.mode, start, total], sort_keys=True).encode("utf-8")).hexdigest()
    cache.mkdir(parents=True, exist_ok=True)
    if full:
        dest.mkdir(parents=True, exist_ok=True)
    directory = dest/key if full else cache/("live" if live else key)
    if directory.is_symlink() or directory.resolve().parent != directory.parent:
        raise ValueError("无效的增强路径")
    directory.mkdir(exist_ok=True)
    plate = directory/("render.mov" if alpha and full else "render.mp4")
    compare = directory/f"{key}.png" if live else cache/f"{key}-{first}.mp4"
    cached = compare.is_file() if live else plate.exists()
    data = dict(cached=cached, frames=total, fps=float(fps), width=w, height=h,
                start=first/float(fps), duration=count/float(fps))
    if live and cached:
        return data, compare
    with tempfile.TemporaryDirectory(dir=cache) as work:
        tmp = Path(work)
        def call(*cmd):
            return run(cmd, stop, tmp)
        def ff(*args):
            call("ffmpeg", "-nostdin", "-v", "error", "-filter_complex_threads", "4", *args)

        if not cached:
            stage("准备原始帧")
            source = tmp/"in.mp4"
            # Trim by frame index, independently of a container's nonzero start PTS.
            trim = f"trim=start_frame={start}:end_frame={start+total},setpts=N/({fps}*TB)"
            prepared = _live_input if live else None
            if prepared and prepared[0] == (source_hash, start):
                source.write_bytes(prepared[1])
            else:
                ff("-i", src, "-vf", trim, "-an", "-r", fps, "-pix_fmt", "yuv420p", "-c:v", "libx264",
                   "-preset", "veryfast", "-crf", "0", source)
                if live:
                    _live_input = (source_hash, start), source.read_bytes()
            config = tmp/"nr.json"
            config.write_text(json.dumps(preset(settings)), encoding="utf-8")
            nr = tmp/"nr.mkv"
            cmd = [cli, "render", source, "--preset", config, "--nr-preset", settings.profile,
                   "--style", settings.style, "--strength", settings.strength, "--codec", "ffv1",
                   "--container", "mkv", "-o", nr, "--json", "--quiet"]
            check_plan(json.loads(call(*cmd, "--dry-run")), w, h, fps)
            stage(f"神经渲染 · {settings.passes} 遍 · {total} 帧")
            result = json.loads(call(*cmd))
            if not result.get("ok") or result.get("completed") != 1 or not nr.is_file():
                raise RuntimeError("VE 没有生成完整视频")
            stage("检查单帧对比" if live else "检查增强帧并混合原片")
            if inspect(nr, stop)[:4] != (w,h,fps,total):
                raise RuntimeError("神经渲染结果的尺寸、帧率或帧数不一致")
            if live:
                sample = tmp/"pair.png"
                live_pair(source, nr, sample)
                sample.replace(compare)
                others = (f for f in directory.glob("*.png") if f != compare and len(f.stem) == 64
                          and all(c in "0123456789abcdef" for c in f.stem))
                for old in sorted(others, key=lambda f: f.stat().st_mtime_ns, reverse=True)[23:]:
                    try:
                        old.unlink(missing_ok=True)
                    except PermissionError:
                        pass  # A previous preview is still being served.
                return data, compare
            pending = tmp/plate.name
            # Rebuild timestamps from the source rate to avoid Matroska's millisecond rounding.
            fmt = "format=gbrp10le,settb=AVTB,setpts=N/("+str(fps)+"*TB)"
            graph = (f"[0:v]{trim},{fmt}[a];[1:v]{fmt}[b];"
                     f"[b][a]blend=all_opacity={1-settings.original}:shortest=1[m]")
            if alpha and full:
                graph += f";[0:v]{trim},alphaextract,settb=AVTB,setpts=N/({fps}*TB)[al];[m][al]alphamerge[v]"
                codec = ["-c:v","prores_ks","-profile:v","4","-pix_fmt","yuva444p10le"]
            else:
                graph += ";[m]scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[v]"
                codec = ["-c:v", "libx264", "-crf", "14", "-preset", "fast", "-colorspace", "bt709", *mp4_options(fps)]
            ff("-i", src, "-i", nr, "-filter_complex", graph, "-map", "[v]", "-an", "-r", fps, *codec, pending)
            if inspect(pending, stop) != (w,h,fps,total,alpha and full):
                raise RuntimeError("合成验帧失败，未替换原片")
            pending.replace(plate)
        elif inspect(plate, stop) != (w,h,fps,total,alpha and full):
            raise RuntimeError("缓存文件损坏，请移走此缓存后重试")
        if not compare.exists():
            stage("生成同步对比")
            def view(index, offset):
                return (f"[{index}:v]trim=start_frame={offset}:end_frame={offset+count},"
                        f"settb=AVTB,setpts=N/({fps}*TB),scale='min(iw,1920)':-2,format=yuv420p[p{index}]")
            graph = view(0,first)+";"+view(1,first-start)+";[p0][p1]hstack=shortest=1[p]"
            sample = tmp/"compare.mp4"
            ff("-i",src,"-i",plate,"-filter_complex",graph,"-map","[p]","-an","-r",fps,
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "15", *mp4_options(fps), sample)
            sample.replace(compare)
    if full:
        video = dict(type="video", src=plate.relative_to(root).as_posix(), fps=float(fps),
                     duration=frames/float(fps), neural=dict(sourceId=source_id,settings=settings.model_dump()))
        if asset.cameraSync:
            from motionforge.core.camera_sync import Capture, publish
            capture = Capture.load(resolve_asset(root, asset.cameraSync), src, w,h,float(fps),frames)
            sidecar = publish(plate,dict(width=w,height=h,fps=float(fps)),capture.samples)
            video["cameraSync"] = sidecar.relative_to(root).as_posix()
        data.update(assetId=("three-" if source_id.startswith("three-") else "")+"nr-"+key, asset=video)
    return data, compare
