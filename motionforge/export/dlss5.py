"""One native-resolution Style 0 evaluation per 3D frame, before FFmpeg.

Keep the optional Windows runtime out of the editor process. Only 3D sources
enter this module. Compositing, proxies and ordinary movie exports never do.
"""
import argparse
import contextlib
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[2]
INSTALL = ROOT / ".motionforge" / "dlss5"
RUNTIME_HASH = "a8a237a967469c455a84654932b513ab656fbaa1e0c44504b1e1bf0890f902b8"
PROFILE = "Style 0 · 单遍"
VERSION = "style0-dis3-alpha-v1"
_probe_lock = threading.Lock()


def add_switch(parser):
    parser.add_argument("--dlss5", action=argparse.BooleanOptionalAction, default=None,
                        help="Apply DLSS 5 Style 0 once (default when installed). "
                             "--dlss5 requires the runtime, --no-dlss5 bypasses it.")


@lru_cache(maxsize=12)
def _hash(path, mtime, size):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _digest(path):
    info = path.stat()
    return _hash(path, info.st_mtime_ns, info.st_size)


def _runtime(*, passes=False):
    if sys.platform != "win32":
        raise ValueError("当前适配器需要 Windows D3D12")
    worker = INSTALL / ("style0-passes.exe" if passes else "style0.exe")
    dll = INSTALL / "nvngx_dlssnr.dll"
    if not worker.is_file() or not dll.is_file():
        if passes:
            raise ValueError("未安装多通道组件，请用 scripts/dlss5/build.py --passes-only 构建")
        raise ValueError("未安装本地 Style 0 运行组件")
    if _digest(dll) != RUNTIME_HASH:
        raise ValueError("DLSSNR 运行库校验失败")
    drivers = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/DriverStore/FileRepository"
    cores = list(drivers.glob("nv*/_nvngx.dll"))
    if not cores:
        raise ValueError("未找到 NVIDIA NGX 驱动")
    core = max(cores, key=lambda path: path.stat().st_mtime_ns)
    key = hashlib.sha256(f"{VERSION}:{_digest(worker)}:{RUNTIME_HASH}:{_digest(core)}".encode()).hexdigest()
    return worker, dll, core, key


def _worker_args(runtime, work, width, height, frames):
    worker, dll, core, _ = runtime
    return dict(args=[str(worker), str(dll), str(width), str(height), str(frames)],
                cwd=work, env=dict(os.environ, BENCH_NGX_CORE=str(core), TEMP=work, TMP=work),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


@lru_cache(maxsize=4)
def _probe(runtime):
    """Test actual GPU evaluation in isolation, once per runtime/driver fingerprint."""
    cache = ROOT / "tasks" / "_cache"
    size = 256
    try:
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache, ignore_cleanup_errors=True) as work:
            result = subprocess.run(**_worker_args(runtime, work, size, size, 1),
                                    input=bytes(size * size * 12), stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=20)
    except subprocess.TimeoutExpired:
        return "显卡检测超时，请重启 Studio 后重试"
    except (OSError, subprocess.SubprocessError):
        return "无法启动本地增强组件"
    if result.returncode or len(result.stdout) != size * size * 4:
        return "当前显卡或驱动未通过 DLSS 5 检测"
    return None


def settings(width, height, enabled=None, *, strict=False, announce=False):
    result = dict(dlss5=False, dlss5Status="DLSS 5 已关闭")
    if enabled is not False:
        try:
            if min(width, height) < 64 or max(width, height) > 4096:
                raise ValueError("适配器支持单边 64–4096 像素")
            with _probe_lock:
                runtime = _runtime()
                reason = _probe(runtime)
            if reason:
                raise ValueError(reason)
            key = runtime[-1]
            result = dict(dlss5=True, dlss5Status="DLSS 5 · " + PROFILE, dlss5Key=key)
        except (OSError, ValueError) as exc:
            if strict:
                raise ValueError(f"DLSS 5 不可用，{exc}") from exc
            result["dlss5Status"] = f"已跳过 DLSS 5，{exc}"
    if announce:
        print(result["dlss5Status"], file=sys.stderr, flush=True)
    return result


class Frames:
    """A single writer, one frame in flight. The process owns temporal state."""

    def __init__(self, proc, log, width, height, *, passes=False):
        import cv2

        self.proc, self.log = proc, log
        self.width, self.height = width, height
        self.flow = None if passes else cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
        self.previous = None
        self.count = 0

    def error(self):
        self.log.seek(0)
        detail = self.log.read(1024).decode("utf-8", "replace").strip()
        return ValueError(f"DLSS 5 第 {self.count + 1} 帧失败。可关闭增强后重试。{detail}")

    def apply(self, pixels, channels=4):
        import cv2
        import numpy as np

        if self.flow is None:
            raise ValueError("多通道模式需要显式提供深度和运动向量")
        w, h = self.width, self.height
        if channels not in (3, 4) or len(pixels) != w*h*channels:
            raise ValueError("DLSS 5 输入帧格式错误")
        src = np.frombuffer(pixels, dtype=np.uint8).reshape(h, w, channels)
        rgba = cv2.cvtColor(src, cv2.COLOR_RGB2RGBA) if channels == 3 else src
        size = (max(24, w//3), max(24, h//3))
        gray = cv2.cvtColor(cv2.resize(rgba, size, interpolation=cv2.INTER_AREA), cv2.COLOR_RGBA2GRAY)
        if self.previous is None:
            motion = np.zeros((h, w, 2), dtype=np.float32)
        else:
            # Backward displacement in full-resolution pixel units, as expected by NGX.
            vectors = self.flow.calc(gray, self.previous, None)
            vectors *= np.array([w/size[0], h/size[1]], np.float32)
            motion = cv2.resize(vectors, (w, h))
        self.previous = gray
        return self._exchange(rgba, motion, channels)

    def apply_passes(self, rgba, depth, motion):
        import numpy as np

        h, w = self.height, self.width
        if self.flow is not None:
            raise ValueError("当前工作进程不接收原生通道")
        for plane, shape, dtype in ((rgba, (h,w,4), np.uint8), (depth, (h,w), np.float32),
                                    (motion, (h,w,2), np.float32)):
            if plane.shape != shape or plane.dtype != dtype or not plane.flags.c_contiguous:
                raise ValueError("原生通道的尺寸、数据类型或内存布局不匹配")
        if not (np.isfinite(motion).all() and depth.min() >= 0 and depth.max() <= 1):
            raise ValueError("深度或运动向量无效")
        return self._exchange(rgba, motion, 4, depth)

    def _exchange(self, rgba, motion, channels, depth=None):
        import cv2
        import numpy as np

        w, h = self.width, self.height
        # Bound blocking pipe I/O too, not only the GPU fence in the child.
        timeout = threading.Timer(90, self.proc.kill)
        timeout.daemon = True
        timeout.start()
        try:
            self.proc.stdin.write(memoryview(rgba).cast("B"))
            if depth is not None:
                self.proc.stdin.write(memoryview(depth).cast("B"))
            self.proc.stdin.write(memoryview(motion).cast("B"))
            self.proc.stdin.flush()
            data = self.proc.stdout.read(w*h*4)
            if len(data) != w*h*4:
                raise self.error()
        except OSError as exc:
            raise self.error() from exc
        finally:
            timeout.cancel()
        self.count += 1
        result = np.frombuffer(data, np.uint8).reshape(h, w, 4)
        if channels == 3:
            return cv2.cvtColor(result, cv2.COLOR_RGBA2RGB).tobytes()
        # Straight alpha is coverage, never a neural output. Keep hidden RGB as well.
        out = result.copy()
        out[:, :, 3] = rgba[:, :, 3]
        empty = rgba[:, :, 3] == 0
        if empty.any():
            out[empty] = rgba[empty]
        return out.tobytes()


@contextlib.contextmanager
def session(plan):
    if not plan.get("dlss5"):
        yield None
        return
    runtime = _runtime()
    if runtime[-1] != plan["dlss5Key"]:
        raise ValueError("DLSS 5 运行组件已变化，请重新烘焙")
    with _stream(runtime, plan["width"], plan["height"], plan["frames"], passes=False) as frames:
        yield frames


def passes_session(width, height, count):
    """Start one independent history per camera cut. Never substitute estimated flow."""
    if min(width, height) < 64 or max(width, height) > 4096 or count < 1:
        raise ValueError("原生通道要求非空序列，尺寸在 64–4096 之间")
    return _stream(_runtime(passes=True), width, height, count, passes=True)


@contextlib.contextmanager
def _stream(runtime, w, h, count, *, passes):
    cache = ROOT / "tasks" / "_cache"
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache, ignore_cleanup_errors=True) as work, \
            tempfile.TemporaryFile(dir=work) as log:
        options = _worker_args(runtime, work, w, h, count)
        if passes:
            options["args"].append("--passes-v1")
        proc = subprocess.Popen(**options,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)
        try:
            frames = Frames(proc, log, w, h, passes=passes)
            yield frames
            if frames.count != count:
                raise ValueError("DLSS 5 帧数与渲染计划不符")
            proc.stdin.close()
            if proc.wait(timeout=30):
                raise frames.error()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            with contextlib.suppress(OSError):
                proc.stdin.close()
            proc.stdout.close()
