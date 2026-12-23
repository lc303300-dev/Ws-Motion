import hashlib
import json
from pathlib import Path
import platform
import shutil
import tempfile
import time
from fractions import Fraction
from importlib.metadata import version
import mido
import numpy as np

from . import audio, synth, sampler
from concurrent.futures import ThreadPoolExecutor
import os
from .score import Clock, cues, midi, read, save, validate


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def tools():
    return dict(
        python=platform.python_version(),
        **{k: version(k) for k in ("mido", "scipy", "numpy", "wsmusic")},
        ffmpeg=audio.run("ffmpeg", "-version").stdout.splitlines()[0],
    )


def log(target, action, started, **data):
    with (target.parent / "events.jsonl").open("a", encoding="utf-8") as f:
        event = dict(
            action=action, run=target.name, seconds=round(time.perf_counter() - started, 3), **data
        )
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def mixdown(brief, score, template, cache, folder=None):
    validate(brief, score, template)
    cache.mkdir(exist_ok=True, parents=True)
    if folder:
        (folder / "stems").mkdir()
    hits = []
    mix = np.zeros((brief["duration_samples"], 2))
    revision = [
        synth.VERSION,
        digest(Path(synth.__file__)),
        digest(Path(__file__).with_name("score.py")),
        version("numpy"),
        version("scipy"),
    ]

    def render_part(tr):
        preset = template[tr["preset"]]
        bank = sampler.Sampler(preset, tr) if preset.get("sample") else None
        payload = [
            tr,
            preset,
            score["tempo"],
            score["meter"],
            score["seed"],
            brief["sample_rate"],
            brief["duration_samples"],
            revision,
        ]
        if bank:
            payload.append(bank.signature)
        key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        path = cache / (key + ".wav")
        index = path.with_suffix(".sha256")
        if path.is_file() and index.is_file() and digest(path) == index.read_text(encoding="utf-8"):
            hit = True
        else:
            hit = False
            with tempfile.TemporaryDirectory(dir=cache) as d:
                tmp = Path(d) / path.name
                audio.write(tmp, synth.stem(brief, score, tr, preset, bank), brief["sample_rate"])
                audio.decode(tmp, brief)
                checksum = digest(tmp)
                tmp.replace(path)
                index.write_text(checksum, encoding="utf-8")
        return tr["id"], path, hit

    jobs = max(1, min(4, int(os.getenv("WSMUSIC_JOBS", "3"))))
    with ThreadPoolExecutor(jobs) as pool:
        for name, path, hit in pool.map(render_part, score["tracks"]):
            if hit:
                hits.append(name)
            mix += audio.decode(path, brief)
            if folder:
                shutil.copyfile(path, folder / "stems" / (name + ".wav"))
    return mix, hits


def sketch(brief_path, target):
    started = time.perf_counter()
    if target.exists():
        raise FileExistsError("Use a new sketch directory")
    brief = read(brief_path)
    root = brief_path.parent
    template = read(root / "template.json")
    cache = target.parent / ".stems"
    stats = {}
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "sketch"
        previews = stage / "previews"
        previews.mkdir(parents=True)
        (stage / "inputs").mkdir()
        save(stage / "brief.json", brief)
        save(stage / "inputs" / "template.json", template)
        for take in "ABC":
            for suffix in ("sketch", "full", "short"):
                file = root / f"{take}-{suffix}.json"
                if file.is_file():
                    shutil.copyfile(file, stage / "inputs" / file.name)
        for take in "ABC":
            score = read(root / f"{take}-sketch.json")
            samples = Clock(brief, score)(score["length_beats"])
            b = dict(brief, duration_samples=samples)
            mix, hits = mixdown(b, score, template, cache)
            audio.master(Path(temp), mix, b, -19)
            wav = previews / (take + ".wav")
            shutil.copyfile(Path(temp) / "master.wav", wav)
            stats[take] = dict(lufs=audio.loud(wav)[0], samples=samples, hits=hits)
            audio.mp3(wav, wav.with_suffix(".mp3"))
        save(previews / "comparison.json", stats)
        stage.rename(target)
    return log(target, "sketch", started, candidates=stats)


def manifest(folder, brief, backend, source, scope):
    roles = {
        "master.wav": "master",
        "premaster.wav": "premaster",
        "preview.mp3": "preview",
        "cues.json": "cues",
        "score.json": "score",
        "template.json": "presets",
        "brief.json": "brief",
    }
    files = []
    for p in sorted(folder.rglob("*")):
        if p.is_file() and p.name != "manifest.json":
            name = p.relative_to(folder).as_posix()
            files.append(
                dict(
                    path=name,
                    role=roles.get(
                        name, {"stems": "stem", "midi": "midi"}.get(p.parent.name, "report")
                    ),
                    sha256=digest(p),
                )
            )
    save(
        folder / "manifest.json",
        dict(
            version=1,
            id=brief["id"],
            backend=backend,
            tools=tools(),
            sample_rate=brief["sample_rate"],
            duration_samples=brief["duration_samples"],
            source=source,
            reuse=scope,
            files=files,
        ),
    )


def checked(root, row):
    path = (root / row["path"]).resolve(strict=True)
    if (
        Path(row["path"]).is_absolute()
        or ".." in Path(row["path"]).parts
        or not path.is_relative_to(root.resolve())
    ):
        raise ValueError("Path escapes package")
    if digest(path) != row["sha256"]:
        raise ValueError("Hash mismatch " + row["path"])
    return path


def check(root):
    if not (root / "manifest.json").resolve().is_relative_to(root.resolve()):
        raise ValueError("Manifest escapes package")
    m = read(root / "manifest.json")
    if m.get("version") != 1 or not isinstance(m.get("files"), list):
        raise ValueError("Unsupported manifest")
    for role, name in [("master", "master.wav"), ("brief", "brief.json"), ("cues", "cues.json")]:
        if [r["path"] for r in m["files"] if r.get("role") == role] != [name]:
            raise ValueError(f"Missing or ambiguous {role}")
    paths = {row["path"]: checked(root, row) for row in m["files"]}
    if len(paths) != len(m["files"]):
        raise ValueError("Duplicate manifest entry")
    b = read(paths["brief.json"])
    if any(m[k] != b[k] for k in ["id", "sample_rate", "duration_samples"]):
        raise ValueError("Manifest and brief disagree")
    qc = audio.report(paths["master.wav"], b)
    markers = [a for a in read(paths["cues.json"]) if a["source"] == "picture"]
    qc["anchor_errors_samples"] = {
        a["role"]: a["sample"] - round(a["frame"] * b["sample_rate"] / Fraction(*b["fps"]))
        for a in markers
    }
    if len(markers) != len(b["anchors"]) or any(qc["anchor_errors_samples"].values()):
        raise ValueError("Anchor mismatch")
    if "score.json" in paths:
        s = read(paths["score.json"])
        if cues(b, s) != read(paths["cues.json"]):
            raise ValueError("Stale cue sheet")
        mix = np.zeros((b["duration_samples"], 2))
        for name in ["ensemble", *[tr["id"] for tr in s["tracks"]]]:
            song = mido.MidiFile(paths["midi/" + name + ".mid"], charset="utf-8")
            if song.type != 1 or song.ticks_per_beat != s["ppq"]:
                raise ValueError("MIDI mismatch")
            if name != "ensemble":
                mix += audio.decode(paths["stems/" + name + ".wav"], b)
        qc["linear_sum_max_error"] = float(np.max(abs(mix - audio.decode(paths["premaster.wav"], b))))
        if qc["linear_sum_max_error"] > 1 / 8388607:
            raise ValueError("Incorrect stem reconstruction")
    if qc["true_peak_dbtp"] > -1 or qc["nonfinite"]:
        raise ValueError("Master exceeds delivery limits")
    return qc


def render(
    root, target, take, mode, score_path=None, template_path=None, brief_path=None, *, cache_dir=None
):
    started = time.perf_counter()
    b = read(brief_path or root / "brief.json")
    inputs = root / "inputs"
    file = score_path or (inputs / f"{take}-{mode}.json" if inputs.is_dir() else root / "score.json")
    if not file.is_file():
        raise ValueError("Missing score. Run sketch first or pass --score PATH")
    s = read(file)
    template = read(template_path or (inputs if inputs.is_dir() else root) / "template.json")
    length = Clock(b, s)(s["length_beats"])
    if length != b["duration_samples"]:
        raise ValueError("Score length does not match brief. Supply the corresponding brief.")
    if target.exists() and (root != target or (root / "manifest.json").exists()):
        raise FileExistsError("Keep published versions immutable. Pass --out NEW_DIRECTORY")
    with tempfile.TemporaryDirectory(dir=target.parent) as d:
        stage = Path(d) / "publish"
        stage.mkdir()
        for name, data in [("brief", b), ("template", template), ("score", s), ("cues", cues(b, s))]:
            save(stage / (name + ".json"), data)
        mix, hits = mixdown(b, s, template, cache_dir or target.parent / ".stems", stage)
        midi(stage / "midi", s, template, s["length_beats"])
        gain = audio.master(stage, mix, b)
        audio.mp3(stage / "master.wav", stage / "preview.mp3")
        sampled = any(template[t["preset"]].get("sample") for t in s["tracks"])
        if sampled:
            bank = read(sampler.location() / "bank.json")
            save(stage / "bank.json", bank)
        manifest(
            stage,
            b,
            synth.VERSION + (" + " + sampler.VERSION if sampled else ""),
            {
                "samples": bank["source"],
                "revision": bank["revision"],
                "license": bank["license"],
                "score": "Local original arrangement",
            }
            if sampled
            else "Local score and procedural instruments",
            "Project mix and editable stems",
        )
        qc = check(stage)
        save(stage / "qc.json", dict(qc, master_gain_db=gain))
        (stage / "review.md").write_text(
            f"# {b['id']}\n\n机器检查详见 qc.json。\n\n听审待确认。\n", encoding="utf-8"
        )
        if target.exists():
            if set(p.name for p in root.iterdir()) != {"inputs", "previews", "brief.json"}:
                raise ValueError("Unexpected files in sketch. Use --out NEW_DIRECTORY")
            for name in ["inputs", "previews"]:
                shutil.copytree(root / name, stage / name)
            previous = Path(d) / "sketch"
            root.rename(previous)
            try:
                stage.rename(target)
            except BaseException:
                previous.rename(root)
                raise
        else:
            stage.rename(target)
    return log(target, "render", started, cache_hits=hits, master_gain_db=gain, **qc)
