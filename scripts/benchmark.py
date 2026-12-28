"""Repeatable, offline MotionForge benchmarks using only disposable synthetic inputs.

Run from the checkout with python -m scripts.benchmark --output <report.json>.
All times are wall-clock milliseconds. Keep the same Python, FFmpeg and machine
when comparing reports. The process never opens Studio or a production task.
"""

import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SIZE = {"width": 1920, "height": 1080}
FPS = 30
COUNT = 120


def scene(layers, **extra):
    meta = {"title": "Benchmark", "designCanvas": SIZE, "renderCanvas": SIZE,
            "fps": FPS, "duration": COUNT / FPS, **extra}
    return {"schemaVersion": "1.0", "meta": meta, "assets": {},
            "compositions": {"main": {**SIZE, "duration": meta["duration"], "layers": layers}}}


def scenes(root):
    from motionforge.schema import Project

    # Long GOP and B frames exercise both sequential decode and backwards seeks.
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                    f"testsrc2=s=1920x1080:r={FPS}", "-frames:v", str(COUNT),
                    "-c:v", "libx264", "-threads", "4", "-preset", "veryfast", "-g", "90",
                    "-pix_fmt", "yuv420p", str(root / "clip.mp4")], check=True, encoding="utf-8")
    plate = scene([{"id": "clip", "type": "video", "assetId": "clip", "fit": "cover", **SIZE}])
    plate["assets"]["clip"] = {"type": "video", "src": "clip.mp4", "fps": FPS}
    bars = [{"id": f"bar{i}", "type": "solid", "width": 10, "height": 10 + i * 4,
             "fill": "#03A9F4", "transform": {"x": i * 14, "y": 300, "opacity": 80}}
            for i in range(120)]
    for layer in bars:
        i = int(layer["id"][3:])
        layer["transform"]["y"] = {"k": [{"t": 0, "v": 140, "ease": "ease-in-out"},
                                          {"t": 2, "v": 570 - i * 3}]}
    cards = scene(bars, stillWindows=[[2.2, 3.95]], motionWindows=[[0, 1.9]])
    cuts = scene([{"id": f"shot{i}", "type": "solid", "width": 300, "height": 300,
                   "fill": f"#{(i * 45691) % 2**24:06x}", "in": i / 2, "out": (i + 1) / 2}
                  for i in range(1000)], duration=500)
    return Project.model_validate(plate), Project.model_validate(cards), Project.model_validate(cuts), cuts


def measure(samples, name, fn, n=1):
    started = time.perf_counter()
    for _ in range(n):
        value = fn()
    samples[name] = round((time.perf_counter() - started) * 1000 / n, 3)
    return value


def run(root, include_cli, include_movies):
    from motionforge.export.ffmpeg_pipe import render_project
    from motionforge.export.verify import verify
    from motionforge.renderer.skia_engine import Renderer
    from motionforge.studio.server import Viewport
    from motionforge.studio.state import ProjectStore

    plate, bars, cuts, full = scenes(root)
    samples, checks = {}, {}
    if include_cli:
        for command in (["--help"], ["workspace", "areas"]):
            measure(samples, "cli." + command[0], lambda: subprocess.run(
                [sys.executable, "-X", "utf8", "-m", "motionforge", *command], cwd=ROOT,
                stdout=subprocess.DEVNULL, encoding="utf-8", check=True))
    spec = root / "spec.json"
    spec.write_text(json.dumps(full), encoding="utf-8")
    store = ProjectStore(spec)
    change = [{"op": "replace", "path": "/compositions/main/layers/550/fill", "value": "#ABCDEF"}]
    measure(samples, "edit.temporary1000", lambda: store.temporary(change, 0), n=10)
    for name, project in [("cuts", cuts), ("bars", bars), ("video", plate)]:
        view = Viewport(root, {})
        try:
            def batch():
                return [frame for i in range(0, COUNT, 16) for frame in
                        view.ram_batch(project, 0, i, min(i + 16, COUNT), "half")]

            result = measure(samples, f"preview.{name}.cold", batch)
            checks[f"preview.{name}"] = hashlib.sha256(b"".join(data for _, data in result)).hexdigest()
            cached = measure(samples, f"preview.{name}.cached", batch, n=10)
            assert all(a[1] == b[1] for a, b in zip(result, cached, strict=True))
            positions = (0, 5, 23, 60, 99, 42, 10, 24, 31, 1, 95, 80)
            measure(samples, f"seek.{name}", lambda: [view.frame(project, 0, i / FPS, .5) for i in positions])
        finally:
            view.close()
        with Renderer(project, root) as renderer:
            frame = bytearray(SIZE["width"] * SIZE["height"] * 4)
            checksums = []

            def raw():
                for i in range(COUNT):
                    renderer.write_bgra(i / FPS, frame)
                    if i in (0, 7, 30, 59, 69, COUNT - 1):
                        checksums.append(hashlib.sha256(frame).hexdigest())

            measure(samples, f"raster.{name}", raw)
            checks[f"raster.{name}"] = checksums
        if include_movies and name != "cuts":
            movie = root / (name + ".mp4")
            measure(samples, f"export.{name}", lambda: render_project(project, root, movie, use_nvenc=False))
            report = measure(samples, f"verify.{name}", lambda: verify(movie, project))
            if not report["pass"]:
                raise RuntimeError(report)
            checks[f"decode.{name}"] = report["fullDecode"]
    return samples, checks


def multicut_scene(root):
    """A half-minute HD edit with long GOP sources, screen fades and ten audio cuts."""
    from motionforge.schema import Project

    size = dict(width=1918, height=822)
    inputs = (
        ("testsrc2=s=2520x1080:r=24:d=12", "source.mp4",
         ["-c:v", "libx264", "-threads", "8", "-preset", "veryfast", "-g", "120",
          "-sc_threshold", "0", "-pix_fmt", "yuv420p"]),
        ("anoisesrc=d=3:r=48000:a=0.01:seed=451", "noise.wav", ["-ac", "2"]),
    )
    for source, name, options in inputs:
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", source,
                        *options, str(root / name)], check=True, encoding="utf-8")
    assets = dict(v=dict(type="video", src="source.mp4"), a=dict(type="audio", src="noise.wav"))
    layers, tracks = [], []
    for i in range(10):
        start = i * 3
        shot = dict(id=f"v{i}", type="video", assetId="v", fit="cover", mediaStart=i * 2.25 % 8,
                    **{"in": start, "out": start + 3})
        layers.append(shot)
        if i % 3 == 1:
            fade = {"k": [{"t": start, "v": 0}, {"t": start + .5, "v": 100}]}
            layers.append(dict(shot, id=f"fade{i}", mediaStart=4, transform={"opacity": fade},
                               out=start + .5, blend="screen"))
        tracks.append(dict(id=f"a{i}", assetId="a", group="SFX", start=start, dur=3, fadeIn=.05, fadeOut=.1))
    return Project.model_validate(dict(schemaVersion="1.0", assets=assets, audio={"tracks": tracks},
        meta=dict(designCanvas=size, renderCanvas=size, fps=24, duration=30),
        compositions=dict(main=dict(**size, duration=30, layers=layers))))


def multicut(root):
    """Time the same output as Studio, then check seeks against a full forward decode."""
    import av
    from motionforge.core.encoding import seek_interval
    from motionforge.export.ffmpeg_pipe import render_project
    from motionforge.export.verify import verify

    project = multicut_scene(root)
    movie = root / "render.mp4"
    samples = {}
    start = time.perf_counter()

    def progress(done, total):
        if done == 1:
            samples["firstFrame"] = round((time.perf_counter() - start) * 1000, 3)

    stats = measure(samples, "render", lambda: render_project(project, root, movie, progress=progress))
    report = measure(samples, "verify", lambda: verify(movie, project))
    video = report["video"]
    if not report["pass"] or not video["shortGop"] or not video["fastStart"]:
        raise RuntimeError(report)
    checks = {"encoder": stats["encoder"], "fullDecode": report["fullDecode"],
              "keyframes": video["keyframes"], "maxKeyframeGapFrames": video["maxKeyframeGapFrames"]}
    # Vary direction, distance from a cut, and phase inside the GOP.
    positions = [719, 0, 72, 575, 215, 648, 361, 11, 288, 577, 191, 301, 585, 96, 14, 506, 230, 431]
    expected, timings, distances = {}, [], []
    with av.open(str(movie)) as media:
        stream = media.streams.video[0]
        stream.thread_type = "AUTO"
        stream.codec_context.thread_count = 4
        for i, frame in enumerate(media.decode(stream)):
            if i in positions:
                expected[i] = hashlib.sha256(frame.to_ndarray(format="rgb24").tobytes()).digest()
        for index in positions:
            then = time.perf_counter()
            media.seek(round(index / 24 / stream.time_base), stream=stream)
            for decoded, frame in enumerate(media.decode(stream), 1):
                current = round(frame.pts * frame.time_base * 24)
                if current >= index:
                    break
            else:
                raise RuntimeError(f"Seek to {index} reached EOF")
            timings.append((time.perf_counter() - then) * 1000)
            distances.append(decoded)
            if (current != index or decoded > seek_interval(24)
                    or hashlib.sha256(frame.to_ndarray(format="rgb24").tobytes()).digest() != expected[index]):
                raise RuntimeError(f"Incorrect seek to frame {index} (got {current}, decoded {decoded})")
    samples["seekMedian"] = round(statistics.median(timings), 3)
    samples["seekMax"] = round(max(timings), 3)
    checks.update(seeks=len(positions), maxDecodedFrames=max(distances))
    return samples, checks


def revisions(root):
    """Time complete Studio deliveries including hashing, audio mixing and quality checks."""
    from types import SimpleNamespace

    import av
    from motionforge.export.movie_range import mute
    from motionforge.studio.movie_cache import MovieHistory
    from motionforge.studio.movie_delivery import deliver_movie

    project = multicut_scene(root)
    session = SimpleNamespace(verified_movies=MovieHistory(), root=root)
    samples = {}

    def deliver(doc, name, revision):
        key = hashlib.sha256(doc.model_dump_json(by_alias=True).encode()).hexdigest()
        job = dict(format="mp4", projectId="benchmark", revision=revision, sourceFingerprint=key)
        state = measure(samples, name, lambda: deliver_movie(
            session, doc, job, root / "exports", name, 25, None, lambda *_: None, lambda: None, lambda: None))
        if state["status"] != "done" or not state["verification"]["pass"]:
            raise RuntimeError(state)
        return state["render"]

    def packets(movie, kind):
        with av.open(movie["output"]) as media:
            return [(p.pts * p.time_base, p.dts * p.time_base, hashlib.sha256(p).digest())
                    for p in media.demux(**{kind: 0}) if p.size]

    original = deliver(project, "original", 0)
    silent = deliver(mute(project), "silent", 0)
    edited = project.model_copy(deep=True)
    next(l for l in edited.compositions["main"].layers if l.id == "v5").transform.opacity = 60
    edited.audio.tracks[5].gainDb = -12
    partial = deliver(edited, "partial", 1)
    session.verified_movies = MovieHistory()
    complete = deliver(edited, "complete", 1)
    before, after = packets(original, "video"), packets(partial, "video")
    if not silent.get("videoReused") or silent["audio"] or packets(silent, "video") != before:
        raise RuntimeError("Silent delivery changed video packets")
    audio = packets(partial, "audio")
    if not audio or audio == packets(original, "audio") or audio != packets(complete, "audio"):
        raise RuntimeError("Incorrect audio edit")
    if partial.get("redrawn") != dict(firstFrame=360, lastFrame=431) or partial.get("copiedFrames") != 648:
        raise RuntimeError(f"Unexpected redraw interval: {partial}")
    if (before[:360] != after[:360] or before[432:] != after[432:]
            or before[360:432] == after[360:432] or len(after) != 720):
        raise RuntimeError("Incorrect packet range after editing shot 6")
    return samples, dict(encoder=original["encoder"], copiedFrames=partial["copiedFrames"],
                         silentPackets=len(before), matchingAudioPackets=len(audio))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--no-cli", action="store_true")
    movies = parser.add_mutually_exclusive_group()
    movies.add_argument("--no-movies", action="store_true")
    movies.add_argument("--multicut", action="store_true",
                        help="Run only the 30-second multi-cut delivery and random access benchmark")
    movies.add_argument("--revisions", action="store_true",
                        help="Compare full, muted and partially redrawn Studio exports with verification")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    cache = ROOT / ".motionforge" / "benchmarks"
    cache.mkdir(parents=True, exist_ok=True)
    values = []
    checks = None
    for _ in range(args.runs):
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            root = Path(directory)
            if args.revisions:
                times, current = revisions(root)
            elif args.multicut:
                times, current = multicut(root)
            else:
                times, current = run(root, not args.no_cli, not args.no_movies)
        if checks is not None and checks != current:
            raise RuntimeError("Inconsistent render across runs")
        checks = current
        values.append(times)
        print(json.dumps(times), flush=True)
    medians = {k: round(statistics.median(run[k] for run in values), 3) for k in values[0]}
    report = {"python": platform.python_version(), "canvas": SIZE, "frames": COUNT, "fps": FPS,
              "medianMs": medians, "runsMs": values, "checks": checks}
    if args.multicut or args.revisions:
        report.update(canvas=dict(width=1918, height=822), frames=720, fps=24)
    print("median", json.dumps(medians))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
