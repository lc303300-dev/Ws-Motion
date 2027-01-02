"""Run Blender's native CLI and optionally receive a finished video. No scene adapter."""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

from motionforge.io import atomic_json, replace_file

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def executable():
    from motionforge.studio.local_apps import require_enabled
    require_enabled("blender")
    if override := os.environ.get("MOTIONFORGE_BLENDER"):
        path = Path(override)
        if not path.is_absolute() or not path.is_file():
            raise ValueError("MOTIONFORGE_BLENDER 必须指向 Blender 可执行文件的绝对路径")
        return path
    if found := shutil.which("blender"):
        return Path(found).resolve()
    candidates = [Path("/Applications/Blender.app/Contents/MacOS/Blender")]
    if os.name == "nt":
        for key in ("ProgramFiles", "ProgramFiles(x86)"):
            if base := os.environ.get(key):
                root = Path(base)
                candidates.extend(sorted(root.glob("Blender Foundation/Blender */blender.exe"), reverse=True))
                candidates.append(root/"Steam/steamapps/common/Blender/blender.exe")
    for path in candidates:
        if path.is_file():
            return path
    raise ValueError("找不到 Blender，请设置 MOTIONFORGE_BLENDER 为可执行文件的绝对路径")


def doctor():
    path = executable()
    # Probe in Blender's interpreter. Do not import or install bpy in MotionForge.
    script = Path(__file__).with_name("doctor.py")
    result = subprocess.run([path, "--background", "--python-exit-code", "1", "--python", script],
                            capture_output=True, timeout=90, encoding="utf-8", errors="replace", creationflags=FLAGS)
    for line in result.stdout.splitlines():
        if not result.returncode and line.startswith("MOTIONFORGE_BLENDER="):
            return {**json.loads(line.partition("=")[2]), "executable": str(path),
                    "ffmpeg": shutil.which("ffmpeg"), "ffprobe": shutil.which("ffprobe")}
    raise ValueError("Blender 自检失败 "+(result.stdout+result.stderr)[-1500:])


def signature(path):
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError(f"预期产物应为文件 {path}")
    stat = path.stat()
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def launch(work, native, expected, *, timeout=None):
    if not native:
        raise ValueError("在 -- 之后提供 Blender 原生命令参数")
    exe = executable()
    work.mkdir(parents=True, exist_ok=True)
    before = {path: signature(path) for path in expected}
    job = work/("run-"+time.strftime("%Y%m%d-%H%M%S-")+uuid4().hex[:6])
    job.mkdir()
    log = job/"blender.log"
    status = dict(executable=str(exe), work=str(work), log=str(log), state="running")
    atomic_json(job/"status.json", status)
    # No factory reset, plugin policy, sampling, renderer, camera, frame or color overrides.
    cmd = [exe, "--python-exit-code", "1", *native]
    env = {**os.environ, "MOTIONFORGE_WORK": str(work), "MOTIONFORGE_RUN": str(job),
           "TMP": str(job), "TEMP": str(job), "TMPDIR": str(job), "PYTHONUTF8": "1"}
    try:
        with log.open("w", encoding="utf-8") as stream:
            process = subprocess.Popen(cmd, cwd=work, stdout=stream, stderr=subprocess.STDOUT,
                                       env=env, creationflags=FLAGS)
            try:
                status["pid"] = process.pid
                atomic_json(job/"status.json", status)
                print(f"Blender PID {process.pid} · {log}", file=sys.stderr, flush=True)
                code = process.wait(timeout=timeout)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
        status["exitCode"] = code
        if code:
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size-1500))
                tail = stream.read().decode("utf-8", "replace")
            raise RuntimeError(f"Blender 退出码 {code} · {log}\n{tail}")
        for path, previous in before.items():
            current = signature(path)
            if not current or not current[2] or current == previous:
                raise ValueError(f"Blender 未生成新的非空产物 {path} · {log}")
        status.update(state="finished", outputs=[str(path) for path in expected])
        return status
    except BaseException as error:
        status.update(state="cancelled" if isinstance(error, KeyboardInterrupt) else "failed", error=str(error))
        raise
    finally:
        atomic_json(job/"status.json", status)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_media(source, root, audio, verified):
    """Copy immutable video bytes and, if present, decode a separate Studio audio track."""
    directory = root/"assets"/"blender"
    if directory.resolve() != directory:
        raise ValueError("Blender 素材目录含链接")
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        pending = Path(tmp)/("render"+source.suffix.lower())
        # A second receive (e.g. changing the shot's start) need not stage
        # another full-size movie. Verify both files before reusing the asset.
        movie = None
        if any(not p.is_symlink() and p.is_file() and p.stat().st_size == verified[2]
               for p in directory.glob("*" + pending.suffix)):
            key = digest(source)
            existing = directory/(key+pending.suffix)
            if existing.resolve() == existing and existing.is_file() and digest(existing) == key:
                movie = existing
        if movie is None:
            shutil.copyfile(source, pending)
        if signature(source) != verified:
            raise ValueError("视频在复制期间发生变化，请重新验收")
        if movie is None:
            movie = directory/(digest(pending)+pending.suffix)
            replace_file(pending, movie)
        wav = None
        if audio:
            sound = Path(tmp)/"mix.wav"
            result = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(movie), "-map", "0:a:0",
                                     "-vn", "-c:a", "pcm_s24le", "-rf64", "auto", str(sound)],
                                    capture_output=True, encoding="utf-8", errors="replace", creationflags=FLAGS)
            if result.returncode:
                raise ValueError("Blender 音轨解码失败 "+result.stderr[-800:])
            wav = directory/(digest(sound)+".wav")
            if wav.is_symlink() or not wav.exists() or digest(wav) != wav.stem:
                sound.replace(wav)
    return movie, wav


def attach(store, video, has_audio, at, shot, verified):
    from motionforge.studio.state import apply_patch
    from motionforge.studio.media_import import place_import, probe_import

    root = store.path.parent
    movie, wav = copy_media(video, root, has_audio, verified)
    doc = store.document
    layer_id = "blender-"+shot
    assets, ops = {}, []
    replaced = set()
    tracks = doc.get("audio", {}).get("tracks", [])
    if wav and "tracks" not in doc.get("audio", {}):
        ops.append(dict(op="add", path="/audio", value={"tracks": []}))
    placement = {**doc, "audio": {"tracks": tracks}}
    clipped = False
    for kind, path in (("video", movie), ("audio", wav)):
        if not path:
            continue
        asset_id = f"blender-{kind}-{path.stem}"
        src = path.relative_to(root).as_posix()
        asset = probe_import(path, kind, src)
        assets[asset_id] = asset.model_dump(exclude_none=True)
        operation = place_import(placement, asset_id, asset, video.name, at)
        is_video = kind == "video"
        collection = "/compositions/main/layers/" if is_video else "/audio/tracks/"
        items = doc["compositions"]["main"]["layers"] if is_video else tracks
        clip = operation["value"]
        if is_video:
            clip["group"] = "Blender/"+shot
            clipped = at+(asset.duration or 0) > store.project.meta.duration+1e-6
        clip["id"] = layer_id
        for index, old in enumerate(items):
            if old["id"] != layer_id:
                continue
            if not old.get("assetId", "").startswith(f"blender-{kind}-"):
                raise ValueError(f"已有同名图层或音轨，请另选 --shot {shot}")
            replaced.add(old["assetId"])
            fields = ("assetId", "in", "out") if is_video else ("assetId", "start", "dur")
            updated = {**old, **{k: clip[k] for k in fields}}
            operation = dict(op="replace", path=collection+str(index), value=updated)
            break
        ops.append(operation)
    if not wav:
        for i, track in enumerate(tracks):
            if track["id"] == layer_id and track["assetId"].startswith("blender-audio-"):
                replaced.add(track["assetId"])
                ops.append(dict(op="remove", path=f"/audio/tracks/{i}"))
    # Retain old files for recovery. Stop proxying unused takes, respecting shared footage.
    registry = {**doc.get("assets", {}), **assets}
    if replaced:
        updated = apply_patch(doc, ops)
        used = {layer.get("assetId") for comp in updated["compositions"].values() for layer in comp["layers"]}
        used.update(t["assetId"] for t in updated.get("audio", {}).get("tracks", []))
        used.update((item.get("neural") or {}).get("sourceId") for item in registry.values())
        for previous in replaced-used:
            if registry[previous]["src"].startswith("assets/blender/"):
                del registry[previous]
    ops.insert(0, dict(op="add", path="/assets", value=registry))
    store.edit(ops, revision=0)
    return dict(project=str(store.path), layer=layer_id, video=str(movie), audio=str(wav) if wav else None,
                clipped=clipped)


def command(args):
    from motionforge.studio.local_apps import require_enabled
    require_enabled("blender")
    from motionforge.__main__ import report, resolve_studio_target

    if args.action == "doctor":
        report(doctor())
        return 0
    if args.action == "cast":
        from motionforge.blender.cast import command as cast_command
        report(cast_command(args))
        return 0
    if args.action == "fab":
        from motionforge.blender.fab import command as fab_command
        report(fab_command(args))
        return 0
    if args.action == "workflow":
        from motionforge.blender.workflow import execute
        report(execute(args))
        return 0
    if args.action == "match":
        from motionforge.blender.reference import measure
        report(measure(args))
        return 0
    if args.action == "passes":
        from motionforge.blender.passes import process
        report(process(args))
        return 0
    if args.action == "geo-raw":
        from motionforge.blender.rawgeo import prepare
        report(prepare(args))
        return 0
    if args.action == "geo":
        from motionforge.blender.geo import analyze
        report(analyze(args))
        return 0
    if args.action in {"api", "inspect", "review", "motion"}:
        from motionforge.blender.review import analyze
        report(analyze(args))
        return 0
    if args.project and not args.video:
        raise ValueError("入轨需要 --video")
    if not args.project and (args.at or args.shot or args.mute):
        raise ValueError("--at、--shot、--mute 需要 --project")
    store = None
    if args.project:
        from motionforge.studio.state import ProjectStore

        target, _, _ = resolve_studio_target(args.project)
        store = ProjectStore(target)
        if not math.isfinite(args.at) or not 0 <= args.at < store.project.meta.duration:
            raise ValueError("入点超出主时间轴")
    result = {}
    if args.action == "run":
        work = args.work.resolve()
        if not args.native or args.native[0] != "--":
            raise ValueError("在 -- 之后提供 Blender 原生命令参数")
        expected = [(work/path).resolve() for path in args.expect]
        if args.video:
            args.video = (work/args.video).resolve()
            expected.append(args.video)
        result = launch(work, args.native[1:], expected)
    if args.video:
        from motionforge.export.verify import verify

        video = args.video.resolve(strict=True)
        initial = signature(video)
        try:
            review = verify(video)
        except (TypeError, KeyError, ZeroDivisionError, subprocess.CalledProcessError) as error:
            raise ValueError(f"无法完整验收视频 {video} · {error}") from error
        result["verification"] = review
        if result.get("log"):
            atomic_json(Path(result["log"]).with_name("verification.json"), review)
        if not review["pass"] or not review["fullDecode"]["frames"] or signature(video) != initial:
            report(result)
            raise ValueError("视频未通过完整性检查，未入轨")
        if store:
            result["timeline"] = attach(store, video, bool(review["audio"]["codec"]) and not args.mute,
                                        args.at, args.shot or uuid4().hex, initial)
    report(result)
    return 0
