"""Run the native After Effects builder and its saved render queue on Windows."""

import csv
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from motionforge.ae.package import publish_legacy, stage_assets
from motionforge.ae.spec2ae import Compiler
from motionforge.io import atomic_json, atomic_text, replace_file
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
                  project_override=None, check_cancel=None, before_publish=None, output_dir=None,
                  exclusive=False):
    ensure_ae_supported()
    spec = spec.resolve(strict=True)
    output = output_dir or delivery_directory(spec)
    project = project_override or load_project(spec)
    if compile_only:
        with ExitStack() as stack:
            work = output
            if exclusive:
                output.parent.mkdir(parents=True, exist_ok=True)
                work = Path(stack.enter_context(TemporaryDirectory(prefix=".studio-ae-", dir=output.parent)))
            compiler = Compiler(project, spec.parent, work)
            compiler.compile(progress=(lambda n, total: progress("packaging", n, total)) if progress else None)
            if exclusive:
                if before_publish:
                    before_publish()
                # The native compiler is Windows-only. Directory rename is
                # atomic on this volume and refuses a late name collision.
                work.rename(output)
        return {"manifest": str(output / "manifest.json"), "stage": "compiled"}
    afterfx, aerender = resolve_ae(support_files)
    with engine_lock(), ExitStack() as stack:
        work = output
        if exclusive:
            output.parent.mkdir(parents=True, exist_ok=True)
            if output.exists() or output.is_symlink():
                raise FileExistsError(f"导出目录已存在：{output.name}")
            work = Path(stack.enter_context(TemporaryDirectory(prefix=".studio-ae-", dir=output.parent)))
        compiler = Compiler(project, spec.parent, work)
        if progress:
            progress("packaging")
        compiler.compile(progress=(lambda n, total: progress("packaging", n, total)) if progress else None)
        if exclusive:
            stack.enter_context(stage_assets(work, output, progress, exclusive=True))
        if progress:
            progress("building")
        indices = None
        if inspect and aerender:
            from motionforge.ae.verify_ae import sample_points

            indices = sample_points(project)
        result, queue = execute(work, afterfx, indices, progress=progress, check_cancel=check_cancel,
                                defer_publish=exclusive or before_publish is not None, media=output)
        staged = Path(result["aep"]) if exclusive or before_publish else None
        try:
            if inspect:
                inspect_build(spec, project, result, queue, aerender, indices, progress)
            if staged is not None:
                if before_publish:
                    before_publish()
                if exclusive:
                    publish_legacy(work, output, staged, result)
                else:
                    path = output / "project.aep"
                    replace_file(staged, path)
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


def execute(output, afterfx, indices, *, progress=None, check_cancel=None, defer_publish=False, media=None):
    media = media or output
    token = uuid.uuid4().hex[:12]
    temporary = media / (f".build-{token}.aep")
    project = output / "project.aep"
    status = output / "ae_status.txt"
    wrapper = output / "run_build.jsx"
    frames = output / "verify" / ("render-" + token)
    queue = frames / "queue.aep"
    if indices:
        frames.mkdir(parents=True)
    config = {"out": output.as_posix(), "media": media.as_posix(),
              "aep": temporary.as_posix(), "intoOpen": False, "srgb": True,
              "frames": frames.as_posix() if indices else None,
              "verificationAep": queue.as_posix() if indices else None, "indices": indices}
    status.unlink(missing_ok=True)
    atomic_text(wrapper, """(function () {
  if (app.project && (app.project.file || app.project.numItems || app.project.dirty)) {
    var status = new File(%s);
    status.encoding = "UTF-8";
    if (status.open("w")) {
      status.write("[guard] FAILED: After Effects already has an open project.");
      status.close();
    }
    return;
  }
  $.global.MOTIONFORGE = %s;
  $.evalFile(new File(%s));
  app.beginSuppressDialogs();
  if (app.project) app.project.close(CloseOptions.DO_NOT_SAVE_CHANGES);
  app.quit();
})();
""" % (json.dumps(status.as_posix()), json.dumps(config), json.dumps(BUILDER.as_posix())))
    start = time.perf_counter()
    process = None
    keep_staged = False
    last_progress = -1
    try:
        if check_cancel:
            check_cancel()
        # Compiling images can take minutes. Recheck immediately before
        # launch and run the wrapper in its own instance.
        ensure_ae_idle()
        process = subprocess.Popen([str(afterfx), "-m", "-r", str(wrapper)], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, encoding="utf-8",
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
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
            replace_file(temporary, project)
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

    # AE's child processes can outlive aerender and inherit its file handles.
    # Drain the pipe first and write the log ourselves, so temporary files
    # never remain locked after a successful project publication on Windows.
    with subprocess.Popen(
        [str(aerender), "-project", str(aep)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as process:
        try:
            while True:
                if time.perf_counter() - start >= 300:
                    raise TimeoutError(f"AE 对帧渲染超时。详见 {log}")
                try:
                    output, _ = process.communicate(timeout=.25)
                    log.write_bytes(output)
                    break
                except subprocess.TimeoutExpired:
                    if progress:
                        progress(completed(), expected)
        finally:
            if process.poll() is None:
                process.kill()
    rendered = completed()
    if process.returncode != 0 or rendered != expected:
        raise RuntimeError(f"aerender produced {rendered}/{expected} frames ({process.returncode}). See {log}")
    return {"frames": str(frames), "renderSeconds": round(time.perf_counter() - start, 3)}
