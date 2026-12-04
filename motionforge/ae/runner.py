"""Run the native After Effects builder and its saved render queue on Windows."""

import csv
import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from motionforge.ae.spec2ae import Compiler
from motionforge.io import atomic_text, project_delivery_directory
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
        if (root / "AfterFX.exe").is_file() and (root / "aerender.exe").is_file():
            return root / "AfterFX.exe", root / "aerender.exe"
    raise FileNotFoundError("AfterFX.exe and aerender.exe were not found. Set MOTIONFORGE_AE_SUPPORT.")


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
            raise RuntimeError("Another MotionForge After Effects build is running") from error
        try:
            processes = capture(["tasklist", "/FO", "CSV", "/NH"], check=True).stdout
            names = {row[0].casefold() for row in csv.reader(processes.splitlines()) if row}
            if names & {"afterfx.exe", "afterfx.com", "aerender.exe"}:
                raise RuntimeError("After Effects is already running. The native builder needs a cold session.")
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def delivery_directory(spec: Path):
    return project_delivery_directory(spec.parent) / "after-effects"


def build_project(spec: Path, *, inspect=False, compile_only=False, support_files=None, progress=None, project_override=None):
    ensure_ae_supported()
    spec = spec.resolve(strict=True)
    output = delivery_directory(spec)
    project = project_override or load_project(spec)
    compiler = Compiler(project, spec.parent, output)
    if compile_only:
        compiler.compile()
        return {"manifest": str(output / "manifest.json"), "stage": "compiled"}
    afterfx, aerender = resolve_ae(support_files)
    with engine_lock():
        compiler.compile()
        if progress:
            progress("building")
        if inspect:
            from motionforge.ae.verify_ae import sample_points, verify_ae

            indices = sample_points(project)
        else:
            indices = None
        result = execute(output, afterfx, aerender if inspect else None, indices)
        if inspect:
            if progress:
                progress("comparing")
            result["verification"] = verify_ae(spec, Path(result["frames"]))
        return result


def execute(output, afterfx, aerender, indices):
    token = uuid.uuid4().hex[:12]
    temporary = output / (f".build-{token}.aep")
    project = output / "project.aep"
    status = output / "ae_status.txt"
    wrapper = output / "run_build.jsx"
    verify_dir = output / "verify"
    verify_dir.mkdir(exist_ok=True)
    frames = verify_dir / ("render-" + token)
    if aerender:
        frames.mkdir()
    config = {"out": output.as_posix(), "aep": temporary.as_posix(), "intoOpen": False, "srgb": True,
              "frames": frames.as_posix() if aerender else None, "indices": indices}
    status.unlink(missing_ok=True)
    atomic_text(wrapper, "$.global.MOTIONFORGE = " + json.dumps(config) + ";\n" +
                "$.evalFile(new File(" + json.dumps(BUILDER.as_posix()) + "));\n" +
                "app.beginSuppressDialogs();\n" +
                "if (app.project) app.project.close(CloseOptions.DO_NOT_SAVE_CHANGES);\napp.quit();\n")
    start = time.perf_counter()
    process = subprocess.Popen([str(afterfx), "-r", str(wrapper)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               encoding="utf-8")
    try:
        while time.perf_counter() - start < 240:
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
            time.sleep(.25)
        else:
            raise TimeoutError(f"AfterFX did not finish. See {status}")
        try:
            process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            # Only the cold process started here can be stopped, after DONE confirms the AEP is saved.
            process.terminate()
            process.wait(timeout=15)
        os.replace(temporary, project)
        built = round(time.perf_counter() - start, 3)
        result = {"aep": str(project), "manifest": str(output / "manifest.json"), "buildSeconds": built,
                  "audit": str(output / "native_audit.txt"), "log": str(output / "ae_build_log.txt")}
        if aerender:
            result.update(aerender_frames(aerender, project, frames, len(indices)))
        return result
    finally:
        if process.poll() is not None:
            temporary.unlink(missing_ok=True)


def aerender_frames(aerender, aep, frames, expected):
    start = time.perf_counter()
    result = capture([str(aerender), "-project", str(aep)], timeout=300)
    log = frames.parent / "aerender.log"
    atomic_text(log, result.stdout + "\n" + result.stderr)
    rendered = [path for path in frames.iterdir() if path.suffix.casefold() in {".tif", ".tiff"} and path.stat().st_size]
    if result.returncode != 0 or len(rendered) != expected:
        raise RuntimeError(f"aerender produced {len(rendered)}/{expected} frames ({result.returncode}). See {log}")
    return {"frames": str(frames), "renderSeconds": round(time.perf_counter() - start, 3)}
