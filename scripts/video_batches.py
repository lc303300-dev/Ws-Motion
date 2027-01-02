"""Local batch preparation for video_index. No model downloads or project writes."""
import hashlib
import math
import os
import re
import subprocess
import sys
import wave
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

VAD_LIB = Path(__file__).resolve().parents[1] / "tasks" / "_cache" / "video-index" / "vad"
if VAD_LIB.is_dir():
    sys.path.append(str(VAD_LIB))


def current(path, item):
    stat = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (item["bytes"], item["mtimeNs"]):
        raise ValueError(f"文件已变化，重新 scan 后再处理 {path}")


def digest(vi, folder, data, item):
    path = Path(data["root"]) / item["path"]
    current(path, item)
    dest = folder / "cache" / "sha256" / f"{item['id']}-{item['version']}.json"
    if dest.exists():
        return vi.read(dest)["sha256"]
    with path.open("rb") as source:
        value = hashlib.file_digest(source, "sha256").hexdigest()
    current(path, item)
    vi.save(dest, {"sha256": value})
    return value


def dedupe(vi, folder, data):
    groups = defaultdict(list)
    for f in data["files"]:
        if "duration" in f:
            groups[f["role"], Path(f["path"]).name.casefold(), f["bytes"]].append(f)
    targets = [f for group in groups.values() if len(group) > 1 for f in group]

    def check(f):
        try:
            return digest(vi, folder, data, f), None
        except (OSError, ValueError, KeyError) as exc:
            return None, str(exc)

    errors = {}
    hashes = set()
    with ThreadPoolExecutor(max_workers=2) as pool:
        for item, (sha, error) in zip(targets, pool.map(check, targets)):
            if error:
                errors[item["path"]] = error
            else:
                hashes.add(sha)
    _, groups = queue(vi, folder, data)
    return dict(checked=len(targets)-len(errors), distinctHashes=len(hashes),
                independentWindows=len(groups), duplicateWindows=sum(len(g)-1 for g in groups),
                errors=errors)


def dbfs(value):
    return round(20 * math.log10(value / 32768), 2) if value else None


def intervals(mask, step, origin, duration, minimum):
    edges = np.diff(np.r_[0, np.asarray(mask, dtype=int), 0])
    return [[round(origin + a * step, 4), round(origin + min(duration, b * step), 4)]
            for a, b in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1))
            if (b - a) * step >= minimum]


def measure(path, origin):
    with wave.open(str(path), "rb") as src:
        if (src.getnchannels(), src.getsampwidth(), src.getframerate()) != (1, 2, 16000):
            raise ValueError("需单声道 16 kHz PCM16")
        raw = src.readframes(src.getnframes())
    x = np.frombuffer(raw, dtype="<i2").astype(float)
    if not len(x):
        raise ValueError("未解出音频样本")
    duration = len(x) / 16000
    blocks = np.pad(x, (0, -len(x) % 480)).reshape(-1, 480)
    levels = np.sqrt(np.mean(blocks**2, axis=1))
    result = dict(wav=str(path), seconds=duration, allZero=not bool(x.any()),
                  rmsDbfs=dbfs(np.sqrt(np.mean(x**2))), peakDbfs=dbfs(np.max(abs(x))),
                  lowLevelRanges=intervals(levels < 32768 * 10**(-50/20), .03, origin, duration, .3))
    try:
        import webrtcvad
    except ImportError:
        result["vad"] = "unavailable"
        return result
    detector = webrtcvad.Vad(3)
    mask = [detector.is_speech(block.astype("<i2").tobytes(), 16000) for block in blocks]
    result["vad"] = "WebRTC-3"
    result["speechCandidates"] = intervals(mask, .03, origin, duration, .27)
    return result


SRT = re.compile(r"(\d+):(\d+):(\d+),(\d+)\s+-->\s+(\d+):(\d+):(\d+),(\d+)\s*\n(.+?)(?=\n\s*\n|\Z)", re.S)


def candidates(text, ranges, start, end):
    def seconds(h, m, s, ms):
        return int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000
    output = []
    for match in SRT.finditer(text.strip()):
        groups = match.groups()
        a = round(start + seconds(*groups[:4]), 6)
        b = min(end, round(start + seconds(*groups[4:8]), 6))
        line = groups[-1].strip()
        if (not any(char.isalnum() for char in line) or re.search(r"字幕|[貝贝][爾尔]|[（(\[【].+[）)\]】]|[订訂][阅閱]|点赞|thanks for watching", line, re.I)
                or not any(min(b, v) - max(a, u) >= .2 for u, v in ranges)):
            continue
        output.append(dict(start=a, end=b, text=line))
    return output


def whisper(folder, w, info):
    # Hypotheses are kept outside the searchable index, even if VAD fires.
    if not info.get("speechCandidates"):
        return {"asr": "no_vad_candidates" if "speechCandidates" in info else "no_vad"}
    models = folder / "cache" / "_models"
    model = next((p for p in (models / "ggml-base.bin", models / "ggml-small.bin") if p.is_file()), None)
    if not model:
        return {"asr": "no_local_model"}
    wav = Path(info["wav"])
    out = wav.with_suffix(".candidate.srt")
    # Fixed, program-generated relative paths avoid Win32 drive colons in the filter argument.
    relative = model.relative_to(folder / "cache").as_posix()
    destination = out.relative_to(folder / "cache").as_posix()
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(wav),
            "-af", f"whisper=model={relative}:language=auto:queue=20:use_gpu=false:format=srt:destination={destination}",
            "-f", "null", "-"]
    try:
        out.write_text("", encoding="utf-8")
        subprocess.run(args, cwd=folder / "cache", check=True, timeout=45,
                       capture_output=True, encoding="utf-8", errors="replace")
        lines = candidates(out.read_text(encoding="utf-8-sig"), info["speechCandidates"], w["start"], w["end"])
        return {"asr": model.name, "unverified": lines}
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        return {"asr": "unavailable", "reason": str(exc)[:300]}


def cached_pages(vi, cache):
    if cache.is_file():
        saved = vi.read(cache)
        pages = saved.get("pages")
        if saved.get("version") == 1 and pages and all(Path(p).is_file() for p in pages):
            return saved


def material(vi, folder, item, w, asr=False, *, audio=False, reader=None):
    audio = audio or asr
    cache = folder / "cache" / w["key"] / "materials.json"
    try:
        current(Path(w["path"]), item)
        saved = cached_pages(vi, cache)
        if saved:
            if not audio:
                return {**saved, "tracks": [], "audioErrors": []}
            if (len(saved["tracks"]) == w["audioTracks"]
                    and all(Path(t["wav"]).is_file() for t in saved["tracks"])):
                if asr:
                    for info in saved["tracks"]:
                        if "asr" not in info:
                            info.update(whisper(folder, w, info))
                    vi.save(cache, saved)
                return saved
            pkt = dict(pages=saved["pages"], **vi.extract_audio(cache.parent / "0.5", w, True))
        else:
            pkt = vi.packet(folder, w, .5, audio=audio, tolerate_audio_error=True, reader=reader)
        tracks = []
        for file in pkt["audio"]:
            try:
                info = measure(file, w["start"])
                if asr:
                    info.update(whisper(folder, w, info))
                tracks.append(info)
            except (OSError, ValueError, wave.Error) as exc:
                tracks.append(dict(wav=file, error=str(exc)))
        current(Path(w["path"]), item)
        result = dict(**w, version=1, pages=pkt["pages"], step=.5, tracks=tracks,
                      audioErrors=pkt["audioErrors"], sidecars=item["sidecars"])
        origin = saved or pkt
        for key in ("decoder", "decoderFallback", "timestamps"):
            if key in origin:
                result[key] = origin[key]
        vi.save(cache, result)
        return result
    except Exception as exc:
        return dict(**w, error=str(exc), pages=[], tracks=[])


def group_key(vi, folder, f, w):
    cached = folder / "cache" / "sha256" / f"{f['id']}-{f['version']}.json"
    if cached.is_file():
        sha = vi.read(cached)["sha256"]
        if re.fullmatch("[a-f0-9]{64}", sha):
            return (sha, w["role"], w["start"], w["end"], w["audioTracks"])
    return (w["key"],)


def queue(vi, folder, data):
    items = {f["id"]: f for f in data["files"]}
    groups = defaultdict(list)
    for w in vi.windows(data):
        groups[group_key(vi, folder, items[w["id"]], w)].append(w)
    ranks = {"source": 0, "reference": 1, "proxy": 2}
    return items, sorted(groups.values(), key=lambda group: ranks[group[0]["role"]])


def prepare_materials(vi, folder, items, selected, workers, asr, audio, decoder="auto"):
    """Keep one sequential NVDEC lane alongside independent CPU runs."""
    cpus = os.cpu_count() or 4
    gpu, cpu = [], []
    for w in selected:
        item = items[w["id"]]
        width, height = item["size"]
        eligible = (decoder == "auto" and item["codec"] == "hevc" and width >= height
                    and width * height >= 3840 * 2160)
        (gpu if eligible else cpu).append(w)
    if workers is None:
        large = any(math.prod(items[w["id"]]["size"]) >= 3840 * 2160 for w in cpu)
        workers = min(4, min(2 if large else 4, max(1, cpus // 6)) + bool(gpu))
    cpu_workers = min(max(1, workers - bool(gpu)), len(cpu))
    threads = max(1, min(12, cpus // max(1, cpu_workers)))
    # Split long sources across workers, keeping adjacent windows in one pass.
    chunk = len(cpu) // max(1, cpu_workers)
    runs = []
    for w in cpu:
        if (not runs or len(runs[-1]) >= chunk or runs[-1][-1]["id"] != w["id"]
                or runs[-1][-1]["end"] != w["start"]):
            runs.append([])
        runs[-1].append(w)

    def render(run, use_gpu=False):
        reader = vi.PreviewReader(threads, gpu=use_gpu)
        try:
            return [material(vi, folder, items[w["id"]], w, asr, audio=audio, reader=reader)
                    for w in run]
        finally:
            reader.close()

    def cost(run):
        return (run[-1]["end"] - run[0]["start"]) * math.prod(items[run[0]["id"]]["size"])

    # Start expensive runs first, but preserve manifest order and batch IDs.
    with ThreadPoolExecutor(max_workers=min(workers, cpu_workers + bool(gpu))) as pool:
        jobs = [pool.submit(render, gpu, True)] if gpu else []
        jobs.extend(pool.submit(render, run) for run in sorted(runs, key=cost, reverse=True))
        results = {m["key"]: m for job in jobs for m in job.result()}
        return [results[w["key"]] for w in selected]


def decoder_summary(materials):
    return dict(decoders=dict(Counter(m.get("decoder", "legacy") for m in materials if m["pages"])),
                decoderFallbacks=sum("decoderFallback" in m for m in materials))


def prepare(vi, folder, data, limit, workers, asr=False, *, audio=False, precache=False, decoder="auto"):
    if limit < 1 or (workers is not None and not 1 <= workers <= 4):
        raise ValueError("limit 至少 1，workers 为 1 到 4")
    items, groups = queue(vi, folder, data)
    selected, reused, failures = [], [], {}
    for group in groups:
        fresh = [w for w in group if not vi.note_path(folder, w).exists()]
        if not fresh:
            continue
        # Only reuse observations from the media itself, not externally supplied transcripts.
        source = next((w for w in group if vi.note_path(folder, w).exists()
                       and all(r["picture"] == "reviewed" and "transcript" not in r["evidence"]
                               for r in vi.rows(folder, w))), None)
        if source:
            if precache:
                continue  # Only a normal prepare may copy a verified note.
            try:
                current(Path(source["path"]), items[source["id"]])
                for w in fresh:
                    current(Path(w["path"]), items[w["id"]])
                    note = dict(key=w["key"], segments=vi.rows(folder, source),
                                author="SHA256 " + source["key"])
                    vi.validate(w, note)
                    vi.save(vi.note_path(folder, w), note)
                    reused.append(w["key"])
                continue
            except (OSError, ValueError) as exc:
                failures[source["key"]] = str(exc)
        w = fresh[0]
        if precache:
            try:
                current(Path(w["path"]), items[w["id"]])
                if cached_pages(vi, folder / "cache" / w["key"] / "materials.json"):
                    continue
            except (OSError, ValueError) as exc:
                failures[w["key"]] = str(exc)
                continue
        selected.append(w)
        if len(selected) == limit:
            break
    if precache:
        materials = prepare_materials(vi, folder, items, selected, workers, False, False, decoder) if selected else []
        failures.update({m["key"]: m["error"] for m in materials if "error" in m})
        return dict(state="precache", cached=sum(bool(m["pages"]) for m in materials),
                    pages=sum(len(m["pages"]) for m in materials), errors=failures, **decoder_summary(materials))
    if reused:
        vi.report(folder, data)
    result = dict(reused=len(reused), errors=failures, count=len(selected))
    if not selected:
        return dict(**result, state="no_fresh_windows", pending=vi.report(folder, data)["pending"])
    batch_id = hashlib.sha256("|".join(w["key"] for w in selected).encode()).hexdigest()[:16]
    batch = folder / "batches" / batch_id
    draft = batch / "answers.json"
    materials = prepare_materials(vi, folder, items, selected, workers, asr, audio, decoder)
    vi.save(batch / "materials.json", materials)
    if not draft.exists():
        vi.save(draft, [dict(key=m["key"], segments=[dict(start=m["start"], end=m["end"],
                        visual="", tags=[])]) for m in materials])
    for m in materials:
        if "error" in m:
            failures[m["key"]] = m["error"]
    return dict(**result, **decoder_summary(materials), state="annotate", materials=str(batch / "materials.json"),
                answers=str(draft), batch=batch_id)


def batch_path(folder, batch_id):
    if not re.fullmatch("[0-9a-f]{16}", batch_id):
        raise ValueError("需要 prepare 返回的批次 ID")
    return folder / "batches" / batch_id


def partition(materials, agents):
    if not 1 <= agents <= 24:
        raise ValueError("子 Agent 分组数应为 1–24")
    groups = [[] for _ in range(min(agents, len(materials)))]
    loads = [0] * len(groups)
    # Assign the longest sheets first. A source-time window never spans two jobs.
    for m in sorted(materials, key=lambda m: -len(m["pages"])):
        i = min(range(len(groups)), key=loads.__getitem__)
        groups[i].append(m["key"])
        loads[i] += max(1, len(m["pages"]))
    return groups


def split(vi, folder, batch_id, agents):
    base = batch_path(folder, batch_id)
    materials = vi.read(base / "materials.json")
    answers = vi.read(base / "answers.json")
    drafts = {a["key"]: a for a in answers}
    by_key = {m["key"]: m for m in materials}
    if not materials or len(by_key) != len(materials) or len(drafts) != len(answers) or drafts.keys() != by_key.keys():
        raise ValueError("批次输入和答案 key 不一致或重复")
    if any(vi.note_path(folder, m).exists() for m in materials):
        raise ValueError("批次已有提交，请重新 prepare")
    plan = base / "team.json"
    if plan.exists():
        team = vi.read(plan)
        if agents is not None and team["agents"] != agents:
            raise ValueError("该批已分组，保持原分组。名额不足可按组分轮执行")
    else:
        agents = agents or vi.DEFAULT_GROUPS
        team = dict(agents=agents, groups=partition(materials, agents),
                    draftHash=hashlib.sha256((base / "answers.json").read_bytes()).hexdigest())
        vi.save(plan, team)
    tasks = []
    for n, keys in enumerate(team["groups"], 1):
        sub = base / f"agent-{n:02}"
        inputs = sub / "materials.json"
        output = sub / "answers.json"
        if not inputs.exists():
            vi.save(inputs, [{k: by_key[key][k] for k in ("key", "start", "end", "pages", "step", "error", "timestamps")
                              if k in by_key[key]} for key in keys])
        if not output.exists():
            vi.save(output, [drafts[key] for key in keys])
        prompt = (
            f"你是画面标注子 Agent {n:02}。只读「{inputs}」和其中的全部 pages，"
            f"只写「{output}」。保留全部 key 和原片起止秒，填写 visual 与 tags。"
            "只读带时间戳的有效格，末页无时间戳的空格不属于原片。"
            "主体动作写 motion，背景相对画框的位移和尺度变化写 camera，不能确定时写无法判断。"
            "可见模糊、遮挡、泛白写 condition。相邻段同一主体沿用可核实的外观称谓。"
            "小物件和工具看不清时只写形状，疑点单写 uncertain，不把猜测放入正文和标签。正文时间只写本段范围。"
            "按可见变化细分时保持首尾对齐且连续。只写可复核的画面事实，禁止评价、推断、选段和剪辑建议。"
            "单段无法读取时整项改为只含 key 和 missing 原因。完全不能看图就停止并报告。"
            "不查音频、不执行库命令、不改其他文件、不再派子任务。完成后仅回报组号、段数及异常。")
        tasks.append(dict(group=n, count=len(keys), pages=sum(len(by_key[k]["pages"]) for k in keys),
                          prompt=prompt))
    vi.save(base / "dispatch.json", tasks)
    return dict(batch=batch_id, groups=len(tasks), windows=len(materials),
                dispatch=str(base / "dispatch.json"), check=f"check {folder.name} {batch_id}")


def validate_answers(vi, folder, inputs, answers, items, jobs):
    if not inputs or len(answers) != len(inputs) or {a["key"] for a in answers} != set(inputs):
        raise ValueError("批次 key 缺失或重复")
    notes = []
    for answer in answers:
        w = jobs[answer["key"]]
        if vi.note_path(folder, w).exists():
            raise ValueError("该段已提交，请重新 prepare 获取未标注段")
        m = inputs[w["key"]]
        if set(answer) == {"key", "missing"}:
            rows = [dict(start=w["start"], end=w["end"], picture="pending", evidence=[],
                         sound="pending" if w["audioTracks"] else "none", tags=[], missing=answer["missing"])]
        else:
            if set(answer) != {"key", "segments"} or not m["pages"]:
                raise ValueError("需要有效拼图和分段，无法读取请写 key 与 missing")
            current(Path(w["path"]), items[w["id"]])
            rows = []
            for part in answer["segments"]:
                if set(part) - {"start", "end", "visual", "tags", "subject", "scene", "motion", "light", "shot",
                                "camera", "condition", "uncertain"}:
                    raise ValueError("本批次只接受画面事实")
                vi.factual_text(part.get("visual"))
                row = dict(**part, picture="reviewed", evidence=["frames"], step=.5, sound="none")
                if w["audioTracks"]:
                    row.update(sound="pending", missing="原声未核实")
                rows.append(row)
        note = dict(key=w["key"], segments=rows)
        vi.validate(w, note)
        notes.append(note)
    return notes


def accept(vi, folder, data, batch_id, *, check=False):
    """Validate every group before any shared note is written."""
    base = batch_path(folder, batch_id)
    materials = vi.read(base / "materials.json")
    inputs = {m["key"]: m for m in materials}
    items = {f["id"]: f for f in data["files"]}
    jobs = {w["key"]: w for w in vi.windows(data)}
    plan = base / "team.json"
    if plan.exists():
        team = vi.read(plan)
        groups = team["groups"]
        keys = [k for group in groups for k in group]
        if len(keys) != len(materials) or len(set(keys)) != len(keys) or set(keys) != set(inputs):
            raise ValueError("分组范围与批次不匹配，不能提交")
        if hashlib.sha256((base / "answers.json").read_bytes()).hexdigest() != team["draftHash"]:
            raise ValueError("分组后总答案发生变化，请先核对，不能同时填写总答案")
    else:
        groups = [list(inputs)]
    notes, errors, ready = [], {}, []
    for i, keys in enumerate(groups, 1):
        path = (base / f"agent-{i:02}" if plan.exists() else base) / "answers.json"
        try:
            notes.extend(validate_answers(vi, folder, {k: inputs[k] for k in keys}, vi.read(path), items, jobs))
            ready.append(i)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            errors[i] = dict(file=str(path), reason=str(exc))
    if check:
        held = []
        for i in errors:
            receipt = base / f"agent-{i:02}" / "cli.json"
            if receipt.is_file() and vi.read(receipt)["state"] in ("started", "unconfirmed"):
                held.append(i)
        return dict(batch=batch_id, valid=not errors, ready=ready, errors=errors, held=held,
                    review=[dict(key=n["key"], start=r["start"], end=r["end"],
                                 timeRange=vi.invalid_times(r), uncertain=r.get("uncertain"))
                            for n in notes for r in n["segments"] if vi.invalid_times(r) or r.get("uncertain")],
                    missing=[n["key"] for n in notes if any(r["picture"] == "pending" for r in n["segments"])])
    if errors:
        raise ValueError(f"以下组未通过校验，本批未写库 {errors}")
    for note in notes:
        vi.save(vi.note_path(folder, note), note)
    return vi.report(folder, data)
