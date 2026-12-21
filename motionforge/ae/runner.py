"""Run the native After Effects builder and its saved render queue on Windows."""

import csv
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from motionforge.ae.spec2ae import Compiler
from motionforge.io import atomic_json, atomic_text
from motionforge.versions import delivery_for
from motionforge.schema import load_project


BUILDER = Path(__file__).resolve().parent / "jsx/build.jsx"
ROOT = BUILDER.parents[3]


def capture(command, **options):
    return subprocess.run(command, encoding="utf-8", errors="replace", capture_output=True, **options)


def ae_export_supported() -> bool:
    """Native After Effects export is currently enabled on Windows only."""
    return sys.platform == "win32"


def ensure_ae_supported():
    if not ae_export_supported():
        raise RuntimeError("After Effects 原生导出暂仅支持 Windows，Mac 端已禁用此功能。")


def resolve_ae(support_files: Path | None = None):
    ensure_ae_supported()
    configured = os.environ.get("MOTIONFORGE_AE_SUPPORT")
    if support_files or configured:
        roots = [support_files or Path(configured)]
    else:
        adobe = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Adobe"
        preferred = adobe / "Adobe After Effects 2025/Support Files"
        roots = [preferred, *(path / "Support Files" for path in sorted(adobe.glob("Adobe After Effects *"), reverse=True))]
    for root in roots:
        afterfx, aerender = root / "AfterFX.exe", root / "aerender.exe"
        if afterfx.is_file():
            return afterfx, aerender if aerender.is_file() else None
    raise FileNotFoundError("未找到 After Effects。请安装 Windows 版 AE，或将 MOTIONFORGE_AE_SUPPORT 指向 AE 的 Support Files 目录。")


def ensure_ae_idle():
    processes = capture(["tasklist", "/FO", "CSV", "/NH"], check=True, timeout=10).stdout
    names = {row[0].casefold() for row in csv.reader(processes.splitlines()) if row}
    if names & {"afterfx.exe", "afterfx.com", "aerender.exe"}:
        raise RuntimeError("After Effects 正在运行。请保存并退出 AE 后重试导出。")


@contextmanager
def engine_lock():
    import msvcrt

    directory = ROOT / "tasks/_cache/ae"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "engine.lock").open("a+b") as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError("已有 MotionForge AE 导出正在运行。请等当前任务结束后重试。") from error
        try:
            ensure_ae_idle()
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def delivery_directory(spec: Path):
    return delivery_for(spec) / "after-effects"


def build_project(spec: Path, *, inspect=False, compile_only=False, support_files=None, progress=None,
                  project_override=None, check_cancel=None, before_publish=None, output_dir=None):
    ensure_ae_supported()
    spec = spec.resolve(strict=True)
    output = output_dir or delivery_directory(spec)
    project = project_override or load_project(spec)
    compiler = Compiler(project, spec.parent, output)
    if compile_only:
        compiler.compile(progress=(lambda n, total: progress("packaging", n, total)) if progress else None)
        return {"manifest": str(output / "manifest.json"), "stage": "compiled"}
    afterfx, aerender = resolve_ae(support_files)
    with engine_lock():
        if progress:
            progress("packaging")
        compiler.compile(progress=(lambda n, total: progress("packaging", n, total)) if progress else None)
        if progress:
            progress("building")
        indices = None
        if inspect and aerender:
            from motionforge.ae.verify_ae import sample_points

            indices = sample_points(project)
        result, queue = execute(output, afterfx, indices, progress=progress, check_cancel=check_cancel,
                                defer_publish=before_publish is not None)
        staged = Path(result["aep"]) if before_publish else None
        try:
            if inspect:
                inspect_build(spec, project, result, queue, aerender, indices, progress)
            if staged is not None:
                before_publish()
                path = output / "project.aep"
                os.replace(staged, path)
                result["aep"] = str(path)
                staged = None
            return result
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
                shutil.rmtree(queue.parent, ignore_errors=True)


def inspect_build(spec, project, result, queue, aerender, indices, progress):
    if progress:
        progress("sampling-ae")
    try:
        if not aerender:
            raise FileNotFoundError("AE 安装目录缺少 aerender.exe。")
        if not queue.is_file():
            raise RuntimeError(f"AE 未能创建对帧队列。详见 {result['log']}")
        from motionforge.ae.verify_ae import verify_ae

        samples = (lambda n, total: progress("sampling-ae", n, total)) if progress else None
        result.update(aerender_frames(aerender, queue, queue.parent, len(indices), progress=samples))
        if progress:
            progress("comparing")
        comparisons = (lambda n, total: progress("comparing", n, total)) if progress else None
        result["verification"] = verify_ae(spec, queue.parent, project=project, progress=comparisons)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        result["verification"] = {"pass": False, "error": str(error)}
    report = queue.parent / "verification.json"
    atomic_json(report, result["verification"])
    result["verification"]["report"] = str(report)


def execute(output, afterfx, indices, *, progress=None, check_cancel=None, defer_publish=False):
    token = uuid.uuid4().hex[:12]
    temporary = output / (f".build-{token}.aep")
    project = output / "project.aep"
    status = output / "ae_status.txt"
    wrapper = output / "run_build.jsx"
    frames = output / "verify" / ("render-" + token)
    queue = frames / "queue.aep"
    if indices:
        frames.mkdir(parents=True)
    config = {"out": output.as_posix(), "aep": temporary.as_posix(), "intoOpen": False, "srgb": True,
              "frames": frames.as_posix() if indices else None,
              "verificationAep": queue.as_posix() if indices else None, "indices": indices}
    status.unlink(missing_ok=True)
    atomic_text(wrapper, "$.global.MOTIONFORGE = " + json.dumps(config) + ";\n" +
                "$.evalFile(new File(" + json.dumps(BUILDER.as_posix()) + "));\n" +
                "app.beginSuppressDialogs();\n" +
                "if (app.project) app.project.close(CloseOptions.DO_NOT_SAVE_CHANGES);\napp.quit();\n")
    start = time.perf_counter()
    process = None
    keep_staged = False
    last_progress = -1
    try:
        if check_cancel:
            check_cancel()
        process = subprocess.Popen([str(afterfx), "-r", str(wrapper)], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, encoding="utf-8")
        while time.perf_counter() - start < 240:
            if check_cancel:
                check_cancel()
            if status.is_file():
                try:
                    latest = status.read_text(encoding="utf-8-sig")
                except PermissionError:
                    time.sleep(.25)
                    continue
                if "] FAILED" in latest:
                    raise RuntimeError(f"AE build {latest}. See {output / 'ae_build_log.txt'}")
                if "] DONE" in latest and temporary.is_file():
                    break
                if progress:
                    _, _, fraction = latest.rpartition("\nprogress=")
                    try:
                        fraction = float(fraction)
                    except ValueError:
                        fraction = -1
                    if last_progress < fraction <= 1:
                        progress("building", fraction, 1)
                        last_progress = fraction
            if process.poll() not in (None, 0):
                raise RuntimeError(f"After Effects 提前退出（{process.returncode}）。详见 {status}")
            time.sleep(.25)
        else:
            raise TimeoutError(f"AfterFX did not finish. See {status}")
        try:
            if check_cancel is None:
                process.wait(timeout=12)
            else:
                deadline = time.monotonic() + 12
                while process.poll() is None:
                    check_cancel()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(process.args, 12)
                    try:
                        process.wait(timeout=min(.25, remaining))
                    except subprocess.TimeoutExpired:
                        continue
        except subprocess.TimeoutExpired:
            # Only the cold process started here can be stopped, after DONE confirms the AEP is saved.
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if defer_publish:
            project = temporary
        else:
            os.replace(temporary, project)
        built = round(time.perf_counter() - start, 3)
        result = {"aep": str(project), "manifest": str(output / "manifest.json"), "buildSeconds": built,
                  "audit": str(output / "native_audit.txt"), "log": str(output / "ae_build_log.txt")}
        keep_staged = defer_publish
        return result, queue
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if not keep_staged:
            temporary.unlink(missing_ok=True)
            if defer_publish:
                shutil.rmtree(frames, ignore_errors=True)


def aerender_frames(aerender, aep, frames, expected, *, progress=None):
    start = time.perf_counter()
    log = frames / "aerender.log"
    def completed():
        return sum(1 for path in frames.iterdir() if path.suffix.casefold() in {".tif", ".tiff"} and path.stat().st_size)

    with log.open("w", encoding="utf-8") as transcript, subprocess.Popen(
        [str(aerender), "-project", str(aep)], stdout=transcript, stderr=subprocess.STDOUT, encoding="utf-8"
    ) as process:
        try:
            while process.poll() is None:
                if time.perf_counter() - start >= 300:
                    raise TimeoutError(f"AE 对帧渲染超时。详见 {log}")
                if progress:
                    progress(completed(), expected)
                time.sleep(.25)
        finally:
            if process.poll() is None:
                process.kill()
    rendered = completed()
    if process.returncode != 0 or rendered != expected:
        raise RuntimeError(f"aerender produced {rendered}/{expected} frames ({process.returncode}). See {log}")
    return {"frames": str(frames), "renderSeconds": round(time.perf_counter() - start, 3)}
