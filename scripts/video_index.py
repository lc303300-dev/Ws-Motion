"""Reusable source-time video catalogue. No Studio project or model required."""
import argparse
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DEFAULT_GROUPS = 24
DEFAULT_WINDOWS = DEFAULT_GROUPS * 5
BASE = Path(__file__).resolve().parents[1] / "tasks" / "_video-index"
VIDEO = set(".mp4 .mov .m4v .mxf .mkv .webm .avi .mts .m2ts .mpg .mpeg .wmv .ts .flv .3gp .r3d .braw .insv .lrf".split())
SIDE = {".srt", ".vtt", ".xml", ".cpf"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(value if isinstance(value, str) else json.dumps(
        value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def library(name):
    if not re.fullmatch(r"[\w-]+", name):
        raise ValueError("库名仅用汉字、字母、数字、下划线或连字符")
    folder = BASE / name
    pointer = folder / "shared.json"
    if pointer.is_file():
        folder = Path(read(pointer)["path"])
        if not folder.is_absolute() or folder.name != name or not (folder / "manifest.json").is_file():
            raise ValueError(f"共享库不可用，请检查 {pointer} 和网络连接")
    return folder


def libraries():
    names = {p.parent.name for pattern in ("*/manifest.json", "*/shared.json")
             for p in BASE.glob(pattern)}
    return [library(name) for name in sorted(names)]


def stream(container):
    return next(s for s in container.streams.video if not s.disposition & 1024)


def probe(path):
    import av
    try:
        with av.open(str(path)) as c:
            v = stream(c)
            length = float(v.duration * v.time_base) if v.duration else (c.duration or 0) / av.time_base
            if length <= 0:
                raise ValueError("无有效时长")
            return dict(duration=round(length, 6), fps=str(v.average_rate), frames=v.frames,
                        size=[v.width, v.height], codec=v.codec_context.name,
                        audioTracks=len(c.streams.audio), startPTS=v.start_time, timeBase=str(v.time_base))
    except Exception as exc:
        return {"error": repr(exc)}


def inventory(folder, root, refs):
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("需要素材文件夹")
    output = folder / "manifest.json"
    old = read(output) if output.exists() else {}
    if old and Path(old["root"]) != root:
        raise ValueError("库名已绑定其他目录，请换库名")
    if refs is None:
        refs = old.get("references", ["参考视频"])
    previous = {f["id"]: f for f in old.get("files", [])}
    paths = defaultdict(list)
    counts = Counter()
    def fail(error):
        raise error
    for parent, dirs, names in os.walk(root, onerror=fail):
        if Path(parent) == root and (root / "_视频索引" / "tasks" / "_video-index").is_dir():
            dirs[:] = [d for d in dirs if d != "_视频索引"]
        for name in names:
            path = Path(parent) / name
            ext = path.suffix.lower()
            counts[ext] += 1
            if ext in VIDEO | SIDE:
                paths[path.with_suffix("")].append(path)
    files, jobs = [], []
    for _, group in sorted(paths.items()):
        originals = [p for p in group if p.suffix.lower() in VIDEO - {".lrf"}]
        for path in sorted(originals or [p for p in group if p.suffix.lower() == ".lrf"]):
            rel = path.relative_to(root).as_posix()
            uid = hashlib.sha256(rel.encode()).hexdigest()[:16]
            role = "reference" if any(Path(r) in Path(rel).parents or Path(r) == Path(rel)
                                      for r in refs) else "source"
            if path.suffix.lower() == ".lrf":
                role = "proxy"
            sidecars = sorted(p for p in group if p != path and p not in originals)
            stats = []
            for p in [path, *sidecars]:
                s = p.stat()
                stats.append([p.relative_to(root).as_posix(), s.st_size, s.st_mtime_ns])
            version = hashlib.sha256(json.dumps(stats).encode()).hexdigest()[:20]
            item = dict(id=uid, path=rel, role=role, version=version, bytes=stats[0][1],
                        mtimeNs=stats[0][2], sidecars=[s[0] for s in stats[1:]])
            prior = previous.get(uid, {})
            if prior.get("version") == version and "duration" in prior:
                item = {**prior, **item}
            else:
                jobs.append((item, path))
            files.append(item)
    if len({f["id"] for f in files}) != len(files):
        raise ValueError("素材 ID 冲突")
    data = dict(schema=1, root=str(root), references=refs, counts=counts, files=files)
    return data, jobs, previous


def scan(folder, root, refs):
    data, jobs, _ = inventory(folder, root, refs)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for (item, _), metadata in zip(jobs, pool.map(probe, [p for _, p in jobs])):
            item.update(metadata)
    save(folder / "manifest.json", data)
    return data


def open_team(folder, data):
    """Keep the original assignment across restarts and changes to batch defaults."""
    fresh = {w["key"] for w in windows(data) if not note_path(folder, w).exists()}
    if fresh:
        for path in sorted((folder / "batches").glob("*/team.json")):
            groups = read(path)["groups"]
            keys = {k for group in groups for k in group}
            if keys and keys <= fresh:
                return dict(batch=path.parent.name, groups=len(groups), count=len(keys))


def intake(root, name=None, mode="visual", sound_keys=()):
    """Read directory metadata and current notes without decoding or persisting anything."""
    resolved = root.resolve(strict=True)
    if not name:
        matches = [p.name for p in libraries() if Path(read(p / "manifest.json")["root"]) == resolved]
        if len(matches) > 1:
            raise ValueError(f"多个库对应同一目录，用 --name 指定其中一个 {matches}")
        name = matches[0] if matches else re.sub(r"[^\w-]+", "-", resolved.name).strip("-") or "视频素材"
        if not matches and (library(name).exists() or name.upper() == "ALL"):
            name += "-" + hashlib.sha256(str(resolved).encode()).hexdigest()[:8]
    if name.upper() == "ALL":
        raise ValueError("ALL 保留给跨库检索")
    folder = library(name)
    data, jobs, previous = inventory(folder, resolved, None)
    known = [f for f in data["files"] if "duration" in f]
    added = sum(f["id"] not in previous for f, _ in jobs)
    removed = len(previous.keys() - {f["id"] for f in data["files"]})
    requested = set(sound_keys)
    if requested and mode != "mixed":
        raise ValueError("--sound-key 仅用于 mixed 模式")
    unfinished = total = fresh = sound_pending = 0
    required, unverified = set(), []
    for w in windows({**data, "files": known}):
        total += 1
        fresh += not note_path(folder, w).exists()
        parts = rows(folder, w)
        picture_missing = any(row["picture"] == "pending" for row in parts)
        sound_missing = any(row["sound"] == "pending" for row in parts)
        sound_pending += sound_missing
        needs_sound = w["role"] == "source" and w["audioTracks"] > 0 and (
            mode == "dialogue" or w["key"] in requested)
        if needs_sound:
            required.add(w["key"])
            if sound_missing:
                unverified.append(w["key"])
        unfinished += picture_missing or (needs_sound and sound_missing)
    if requested - required:
        raise ValueError(f"请用 find 核对有声原片的当前工作段 key {sorted(requested - required)}")
    state = "ready"
    if not data["files"]:
        state = "empty"
    elif jobs or removed or fresh:
        state = "index"
    elif unfinished:
        state = "review"
    result = dict(state=state, mode=mode, library=name, root=str(root.absolute()), files=len(data["files"]),
                  newFiles=added, changedOrFailedFiles=len(jobs)-added, removedFiles=removed,
                  currentWindows=total, pendingWindows=unfinished, freshWindows=fresh,
                  soundPendingWindows=sound_pending, requiredSoundWindows=len(required),
                  requiredSoundPending=len(unverified), soundReviewKeys=unverified[:5])
    if mode == "mixed" and not requested:
        result["scope"] = "仅检查画面。用 find 选出要保留原声的段，再带 --sound-key 复查。"
    if mode == "dialogue" and not required and not jobs:
        result["scope"] = "没有带音轨的原片，请另核对录音来源。"
        if state == "ready":
            result["state"] = "review"
    if state == "index":
        if fresh and (team := open_team(folder, {**data, "files": known})):
            result["activeBatch"] = team
        audio_flag = " --audio" if mode == "dialogue" else ""
        policy = {"visual": "只做画面索引，跳过音频分析与转写。",
                  "dialogue": "需要核对原片对白。分组只做画面，主 Agent 另按声音复核规则处理有声原片，不能听时保留未核实。",
                  "mixed": "先做画面索引，主剪另按选定 key 核对需保留的原声。"}[mode]
        result["handoff"] = (
            f"请在「{Path(__file__).resolve().parents[1]}」打开《docs/studio/VIDEO-INDEX.md》，直接按“索引执行规范”执行。"
            f"素材目录「{root.absolute()}」，库名「{name}」，参考片相对路径为 {json.dumps(data['references'], ensure_ascii=False)}。"
            f"只用 scripts/video_index.py。先 scan，有重复候选时运行一次 dedupe。有 activeBatch 先按原批次 check，核实在途任务。"
            f"新批次由主 Agent 运行 prepare {name} --agents {DEFAULT_GROUPS} --dispatch{audio_flag}，"
            "优先使用已授权的 Codex CLI。只把 fallback 组按 dispatch.json 派给能看图的宿主子 Agent，"
            "名额不足分轮，无法分派时主 Agent 补齐。held 先核对回执，不能重复投递。"
            f"大批量可运行 precache {name} --limit {DEFAULT_WINDOWS} 预生成后续拼图，与其他写库命令串行。"
            "主 Agent 用 check 验收，"
            "只返工失败组，全部通过后由主 Agent 独自 accept，再处理下一批。子 Agent 不再分派。"
            f"不另写脚本、不装模型。仅记录原片事实，不评价、不选段。{policy}"
            "只读原素材，只写本库。遇 no_fresh_windows 停止，运行 status 回报覆盖情况、待办和读取错误。")
    return result


def windows(data):
    for f in data["files"]:
        if "error" in f:
            continue
        for start in range(0, math.ceil(f["duration"]), 20):
            yield dict(key=f"{f['id']}-{f['version']}-{start}", id=f["id"], role=f["role"],
                       path=str(Path(data["root"]) / f["path"]), start=start,
                       end=min(start + 20, f["duration"]), audioTracks=f["audioTracks"])


def note_path(folder, w):
    return folder / "notes" / (w["key"] + ".json")


TEXT_FIELDS = {"visual", "subject", "scene", "shot", "motion", "light", "audio", "missing",
               "camera", "condition", "uncertain"}
FIELDS = TEXT_FIELDS | {"start", "end", "picture", "sound", "tags", "speech", "evidence", "step"}
# Screen editorial language in annotations only. Verbatim speech may itself contain opinions.
EDITORIAL = re.compile(
    r"建议|推荐|适合|适用作|可用于|可作为|可用片段|最佳|首选|优先选|必选|必用|值得|"
    r"废片|精彩|震撼|绝美|漂亮|好看|高级感|电影感|氛围感|有质感|构图好|画面美|"
    r"剪辑用途|开场镜头|转场镜头|结尾镜头|评分|打分|审美|叙事功能|"
    r"\b(recommend(?:ed)?|best shot|beautiful|cinematic|ideal for|use as)\b", re.I)


def factual_text(value):
    if not isinstance(value, str) or not value.strip() or EDITORIAL.search(value):
        raise ValueError("标注只允许可核实的视听事实，原话请逐句写入 speech")


def validate_observation(row):
    extra = set(row) - FIELDS
    if extra:
        raise ValueError(f"索引不接受这些字段 {sorted(extra)}")
    for field in TEXT_FIELDS.intersection(row):
        factual_text(row[field])
    if not isinstance(row.get("tags"), list):
        raise ValueError("tags 应为字符串数组")
    for tag in row["tags"]:
        factual_text(tag)
    sources = row.get("evidence")
    if not isinstance(sources, list) or any(s not in ("frames", "video", "audio", "transcript") for s in sources):
        raise ValueError("evidence 只能记录实际核对过的来源")
    if row["picture"] == "reviewed" and (not row.get("visual") or not {"frames", "video"}.intersection(sources)):
        raise ValueError("已核对画面需要画面描述和来源")
    if "frames" in sources:
        if type(row.get("step")) not in (float, int) or not 0 < row["step"] <= 1:
            raise ValueError("抽帧证据需要记录实际采样间隔 step（秒）")
    elif "step" in row:
        raise ValueError("仅抽帧时记录 step")
    if row["sound"] == "reviewed" and (not row.get("audio") or not {"audio", "transcript"}.intersection(sources)):
        raise ValueError("已核对声音需要声音描述和来源")
    if pending(row) and not row.get("missing"):
        raise ValueError("未核实项需要写明缺失原因 missing")
    if row["sound"] == "none" and (row.get("audio") or row.get("speech") or {"audio", "transcript"}.intersection(sources)):
        raise ValueError("无音轨时不能标注声音或对白")
    if not isinstance(row.get("speech", []), list):
        raise ValueError("speech 应为逐句原话数组")
    for line in row.get("speech", []):
        if (not isinstance(line, dict) or set(line) != {"start", "end", "speaker", "text"}
                or not {"audio", "transcript"}.intersection(sources)
                or not row["start"] <= line["start"] < line["end"] <= row["end"]
                or not isinstance(line["text"], str) or not line["text"].strip()):
            raise ValueError("对白需有来源、段内起止时间、说话人和原话")
        factual_text(line["speaker"])


def validate(w, note):
    if set(note) - {"key", "segments", "author"}:
        raise ValueError("工作段只接受 key、segments 和可选的 author")
    if "author" in note:
        factual_text(note["author"])
    if note["key"] != w["key"] or not note["segments"]:
        raise ValueError("工作段不匹配或为空")
    cursor = w["start"]
    for row in note["segments"]:
        if row["start"] != cursor or not cursor < row["end"] <= w["end"]:
            raise ValueError(f"原片时间必须连续，当前应从 {cursor} 开始")
        cursor = row["end"]
        if row["picture"] not in ("reviewed", "pending") or row["sound"] not in (
                ("reviewed", "pending") if w["audioTracks"] else ("none",)):
            raise ValueError("请分别核对画面和音轨状态")
        validate_observation(row)
    if cursor != w["end"]:
        raise ValueError("未覆盖本段末尾")


def rows(folder, w):
    path = note_path(folder, w)
    if path.exists():
        note = read(path)
        validate(w, note)
        return note["segments"]
    return [dict(start=w["start"], end=w["end"], picture="pending",
                 sound="pending" if w["audioTracks"] else "none", visual="", tags=[])]


def pending(row):
    return "pending" in (row["picture"], row["sound"])


def report(folder, data):
    files = data["files"]
    dup = Counter((Path(f["path"]).name, f["bytes"]) for f in files)
    stats = defaultdict(Counter)
    groups = defaultdict(list)
    for f in files:
        s = stats[f["role"]]
        s["files"] += 1
        s["seconds"] += f.get("duration", 0)
        s["errors"] += int("error" in f)
        groups[Path(f["path"]).parent.as_posix()].append(f)
    missing, sound_missing = [], []
    for w in windows(data):
        s = stats[w["role"]]
        s["windows"] += 1
        segments = rows(folder, w)
        s["fresh"] += int(not note_path(folder, w).exists())
        picture_pending = any(r["picture"] == "pending" for r in segments)
        audio_pending = any(r["sound"] == "pending" for r in segments)
        s["picturePending"] += int(picture_pending)
        s["soundPending"] += int(audio_pending)
        if audio_pending:
            sound_missing.append(w["key"])
        if picture_pending:
            missing.append(w["key"])
            s["pending"] += 1
        for r in segments:
            for field in ("picture", "sound"):
                if r[field] == "reviewed":
                    s[field + "Seconds"] += r["end"] - r["start"]
    result = dict(library=folder.name, root=data["root"], stats=stats,
                  possibleDuplicateGroups=sum(n > 1 for n in dup.values()),
                  pending=len(missing), soundPending=len(sound_missing),
                  errors=[f["path"] for f in files if "error" in f])
    lines = [f"# {folder.name} · 视频索引", "", data["root"], "",
             "默认按画面验收。声音仅按需核对，不影响画面完成度。覆盖秒数按已标注的原片区间统计。", "",
             "| 分类 | 文件 | 小时 | 工作段 | 未提交 | 画面待核实 | 声音未核实（可选） | 画面覆盖（秒） | 声音覆盖（秒） | 读取失败 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for role, s in sorted(stats.items()):
        lines.append(f"| {role} | {s['files']} | {s['seconds']/3600:.3f} | {s['windows']} | "
                     f"{s['fresh']} | {s['picturePending']} | {s['soundPending']} | "
                     f"{s['pictureSeconds']:.1f} | {s['soundSeconds']:.1f} | {s['errors']} |")
    lines += ["", f"同名同大小候选共 {result['possibleDuplicateGroups']} 组。哈希一致时可复用记录，保留各条原路径。",
              "source 为原片，reference 为参考片，proxy 为缺少同名原片的代理。", "",
              "| 子目录 | 文件数 | 分钟 |", "|---|---:|---:|"]
    for group, items in sorted(groups.items()):
        lines.append(f"| {group} | {len(items)} | {sum(i.get('duration',0) for i in items)/60:.2f} |")
    lines += ["", "从工作区根目录检索，默认只查原片。", "", "\x60\x60\x60powershell",
              f".\\.venv\\Scripts\\python.exe -X utf8 scripts/video_index.py find {folder.name} --limit 5",
              "\x60\x60\x60", "", "详见 [执行命令](../../../docs/studio/VIDEO-INDEX.md)。"]
    save(folder / "索引.md", "\n".join(lines) + "\n")
    save(folder / "progress.json", dict(result, pendingKeys=missing, soundPendingKeys=sound_missing))
    return result


TIME_RANGE = re.compile(r"(?<![\d.:])(\d+(?:\.\d+)?)\s*(?:秒|s)?\s*[-—–~～至到]\s*(\d+(?:\.\d+)?)\s*(?:秒|s)", re.I)


def invalid_times(row):
    return [m.group() for m in TIME_RANGE.finditer(row.get("visual", ""))
            if not row["start"] <= float(m[1]) < float(m[2]) <= row["end"]]


def audit(folder, data, limit):
    """Read-only triage. Never silently rewrite observations."""
    counts = Counter()
    examples = defaultdict(list)
    total = 0
    last = {}
    for w in windows(data):
        for r in rows(folder, w):
            if r["picture"] != "reviewed":
                continue
            total += 1
            flags = {}
            bad = invalid_times(r)
            if bad:
                flags["timeRange"] = bad
            if not r.get("camera"):
                flags["noCameraField"] = True
            if r.get("uncertain"):
                flags["uncertain"] = r["uncertain"]
            colors = set(re.findall(r"(?:土黄|橙黄|橙|黄|深蓝|藏青)色外套", r["visual"]))
            prev = last.get(w["id"], set())
            if prev - colors and colors - prev:
                flags["checkClothing"] = [sorted(prev - colors), sorted(colors - prev)]
            last[w["id"]] = colors
            for label, detail in flags.items():
                counts[label] += 1
                if len(examples[label]) < limit:
                    examples[label].append(dict(key=w["key"], file=Path(w["path"]).name,
                                                start=r["start"], end=r["end"], detail=detail))
    return dict(segments=total, counts=counts, examples=examples)


def frame_at(folder, w, at):
    import av
    if not w["start"] <= at < w["end"]:
        raise ValueError("抽查时间须在工作段内，使用原片秒数")
    with av.open(w["path"]) as c:
        v = stream(c)
        origin = v.start_time or 0
        c.seek(origin + int(at / v.time_base), stream=v)
        best = None
        for frame in c.decode(v):
            if frame.pts is None:
                continue
            t = float((frame.pts - origin) * v.time_base)
            if t >= w["end"]:
                break
            if t < w["start"]:
                continue
            if best is None or abs(t-at) < abs(best[0]-at):
                best = t, frame
            if t >= at:
                break
        if not best:
            raise ValueError("工作段内未解出有效帧")
        t, frame = best
        path = folder / "cache" / w["key"] / "review" / f"{frame.pts}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_image().save(path, quality=94)
        return dict(key=w["key"], actual=t, path=str(path))


def lookup(folder, data, action, role, words, fresh=False, need=None):
    by_id = {f["id"]: f for f in data["files"]}
    for w in windows(data):
        if role != "all" and w["role"] != role:
            continue
        if fresh and note_path(folder, w).exists():
            continue
        f = by_id[w["id"]]
        parts = rows(folder, w)
        if action == "next":
            if need and not any(r[need] == "pending" for r in parts):
                continue
            if any(pending(r) for r in parts):
                yield {**w, "prior": parts, "sidecars": f["sidecars"]}
            continue
        for row in parts:
            content = json.dumps([f["path"], f["id"], f["size"], f["codec"], f["fps"],
                                  [v for k, v in row.items() if k not in ("uncertain", "missing")]],
                                 ensure_ascii=False).casefold()
            if all(word.casefold() in content for word in words):
                yield dict(library=folder.name, **w, fps=f["fps"], size=f["size"], segment=row)


def nvdec_frames(container, video):
    """CUVID scales before transfer. Require a matching presentation time per packet."""
    import av
    import heapq

    width = round(video.width * 240 / video.height) * 2
    decoder = av.CodecContext.create("hevc_cuvid", "r")
    decoder.extradata = video.codec_context.extradata
    decoder.width, decoder.height = video.width, video.height
    decoder.options = {"resize": f"{width}x480"}
    decoder.open()
    if decoder.options:
        raise ValueError("硬解码器不支持缩放")
    pending = []
    previous = None
    for packet in container.demux(video):
        if packet.size:
            if packet.pts is None:
                raise ValueError("视频包缺少显示时间戳")
            heapq.heappush(pending, packet.pts)
        for frame in decoder.decode(packet):
            if (not pending or frame.pts != heapq.heappop(pending)
                    or (previous is not None and frame.pts <= previous)):
                raise ValueError("硬解帧与原片显示时间戳不一致")
            if frame.is_corrupt or (frame.width, frame.height) != (width, 480):
                raise ValueError("硬解画面损坏或尺寸不符")
            previous = frame.pts
            yield frame
    if pending:
        raise ValueError("硬解缺少尾帧")


class PreviewReader:
    """One decoder per run. Keep the first frame beyond each half-open window."""

    def __init__(self, threads, *, gpu=False):
        self.threads = threads
        self.gpu = gpu
        self.fallback = None
        self.container = self.resume = self.ahead = self.frames = None

    def close(self):
        self.resume = self.ahead = self.frames = None
        if self.container is not None:
            self.container.close()
            self.container = None

    def read(self, w, step):
        if self.gpu:
            try:
                return self._read(w, step)
            except Exception as exc:
                # No JPEG has been written yet. Retry this entire window on CPU.
                self.close()
                self.gpu = False
                self.fallback = str(exc)[:200] or type(exc).__name__
        return self._read(w, step)

    def _read(self, w, step):
        import av
        import numpy as np
        start, end = w["start"], w["end"]
        if self.resume != (w["path"], start):
            self.close()
            self.container = av.open(w["path"])
            v = stream(self.container)
            v.thread_type = "AUTO"
            v.thread_count = self.threads
            self.origin = v.start_time or 0
            self.time_base = v.time_base
            self.height = max(2, round(288 * v.height / v.width))
            if start:
                self.container.seek(self.origin + int(start / self.time_base), stream=v)
            self.frames = nvdec_frames(self.container, v) if self.gpu else self.container.decode(v)
            self.gray = av.video.reformatter.VideoReformatter()
            self.rgb = av.video.reformatter.VideoReformatter()
        self.resume = None  # Reopen after any failed window.

        def preview(frame):
            return self.rgb.reformat(frame, width=288, height=self.height, format="rgb24").to_image()

        frames = []
        prev = None
        last = None
        while True:
            frame, self.ahead = self.ahead, None
            if frame is None:
                frame = next(self.frames, None)
            if frame is None:
                break
            if frame.pts is None:
                raise ValueError("画面缺少时间戳，需核对原片")
            t = float((frame.pts - self.origin) * self.time_base)
            if t >= end:
                self.ahead = frame
                break
            if t < start:
                continue
            small = self.gray.reformat(frame, width=48, height=27, format="gray").to_ndarray().astype("int16")
            if not frames or t - frames[-1][0] >= step - 0.0001 or np.abs(small - prev).mean() > 26:
                frames.append((t, preview(frame)))
            prev, last = small, (t, frame)
        if last is None:
            raise ValueError("未解出画面，需核对源时间戳")
        if last[0] != frames[-1][0]:
            frames.append((last[0], preview(last[1])))
        self.resume = (w["path"], end)
        return frames


def packet(folder, w, step, *, audio=False, tolerate_audio_error=False, reader=None):
    """Decode a complete window and retain timed previews and abrupt changes."""
    from PIL import Image, ImageDraw
    if not math.isfinite(step) or not 0.04 <= step <= 1:
        raise ValueError("预览间隔范围为 0.04–1 秒")
    out = folder / "cache" / w["key"] / str(step)
    out.mkdir(exist_ok=True, parents=True)
    pages = []
    source = reader or PreviewReader(min(12, os.cpu_count() or 4))
    try:
        frames = source.read(w, step)
    finally:
        if reader is None:
            source.close()
    for offset in range(0, len(frames), 20):
        page = frames[offset:offset+20]
        height = page[0][1].height + 20
        sheet = Image.new("RGB", (288 * min(4, len(page)), math.ceil(len(page)/4)*height))
        draw = ImageDraw.Draw(sheet)
        # Unused cells must look distinct from a real fade to black.
        for n in range(len(page), sheet.width // 288 * (sheet.height // height)):
            x, y = n % 4 * 288, n // 4 * height
            draw.rectangle((x, y, x+287, y+height-1), fill="#999999")
            draw.line((x, y, x+287, y+height-1), fill="#bbbbbb", width=3)
            draw.line((x+287, y, x, y+height-1), fill="#bbbbbb", width=3)
            draw.text((x+144, y+height//2), "NO FRAME", anchor="mm", fill="#222222", font_size=22)
        for n, (t, image) in enumerate(page):
            x, y = n % 4 * 288, n // 4 * height
            sheet.paste(image, (x, y))
            draw.text((x+4, y+height-18), f"{t:.3f}s", fill="white")
        path = out / f"page-{offset//20:03}.jpg"
        sheet.save(path, quality=88)
        pages.append(str(path))
    sound = extract_audio(out, w, tolerate_audio_error) if audio else dict(audio=[], audioErrors=[])
    result = {**w, "pages": pages, **sound, "timestamps": [round(t, 6) for t, _ in frames],
              "decoder": "nvdec480" if source.gpu else "cpu"}
    if source.fallback:
        result["decoderFallback"] = source.fallback
    return result


def extract_audio(out, w, tolerate_audio_error):
    import subprocess
    start, end = w["start"], w["end"]
    tracks, errors = [], []
    out.mkdir(exist_ok=True, parents=True)
    for i in range(w["audioTracks"]):
        path = out / f"audio-{i}.wav"
        try:
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(start),
                            "-i", w["path"], "-t", str(end-start), "-map", f"0:a:{i}",
                            "-ac", "1", "-ar", "16000", str(path)], check=True, timeout=90)
            if path.stat().st_size < 100:
                raise ValueError("音轨为空，需检查时间范围")
            tracks.append(str(path))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            if not tolerate_audio_error:
                raise
            errors.append({"track": i, "error": str(exc)})
    return dict(audio=tracks, audioErrors=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    check = commands.add_parser("intake", help="剪辑开工时只读检查索引，按需生成转发文字")
    check.add_argument("root", type=Path)
    check.add_argument("--name", help="指定已有库名或新库名，默认按素材目录匹配")
    check.add_argument("--mode", choices=("visual", "dialogue", "mixed"), default="visual",
                       help="画面优先、原声主导或指定原声段")
    check.add_argument("--sound-key", action="append", default=[], help="mixed 模式需核实原声的工作段 key，可重复")
    for action in ("scan", "status", "next", "find", "packet", "submit", "dedupe", "prepare", "precache", "split", "dispatch", "check", "accept", "audit", "frame"):
        sub = commands.add_parser(action)
        sub.add_argument("name", help="库名，find 使用 ALL 可跨库")
        if action == "audit":
            sub.add_argument("--limit", type=int, default=5)
        if action == "frame":
            sub.add_argument("key")
            sub.add_argument("at", type=float, help="原片秒数")
        if action == "scan":
            sub.add_argument("root", type=Path)
            sub.add_argument("--reference", action="append", help="相对根目录的参考片目录或文件，可重复")
        if action in {"find", "next"}:
            sub.add_argument("--limit", type=int, default=6)
            sub.add_argument("--offset", type=int, default=0)
            sub.add_argument("--fields", help="逗号分隔的返回字段；find 的 segment 始终保留核实状态")
            sub.add_argument("--role", choices=("source", "reference", "proxy", "all"),
                             default="source" if action == "find" else "all")
        if action == "find":
            sub.add_argument("terms", nargs="*")
        if action == "next":
            sub.add_argument("--fresh", action="store_true", help="跳过已有部分记录的段")
            sub.add_argument("--need", choices=("picture", "sound"), default="picture",
                             help="默认只找画面待核实段，按需指定 sound")
        if action in {"prepare", "packet"}:
            sub.add_argument("--audio", action="store_true", help="额外提取音轨，默认只处理画面")
        if action == "packet":
            sub.add_argument("key")
            sub.add_argument("--step", type=float, default=0.5)
        if action == "submit":
            sub.add_argument("file", type=Path)
        if action in {"prepare", "split"}:
            sub.add_argument("--agents", type=int, choices=range(1, 25),
                             default=None, help="按拼图页数分组，自动分派和 split 默认 24 组，普通 prepare 默认单人")
        if action in {"prepare", "dispatch"}:
            sub.add_argument("--parallel", type=int, choices=range(1, 25), default=DEFAULT_GROUPS,
                             help="Codex CLI 同时运行的组数上限，默认 %(default)s")
        if action in {"prepare", "precache"}:
            sub.add_argument("--decoder", choices=("auto", "cpu"), default="auto",
                             help="新拼图默认混合调度，cpu 强制软件解码")
            sub.add_argument("--limit", type=int, help=f"预生成未缓存拼图的段数，默认 {DEFAULT_WINDOWS}" if action == "precache"
                             else "本批工作段总数，默认每组约 5 段")
            sub.add_argument("--workers", type=int, help="并发预处理数 1–4，默认按 CPU 自动分配")
        if action == "prepare":
            sub.add_argument("--dispatch", action="store_true", help="用已授权的 Codex CLI 看图，只写分组草稿")
            sub.add_argument("--asr", action="store_true", help="用本库已有 Whisper 模型生成未核实候选")
        if action in {"accept", "check", "split", "dispatch"}:
            sub.add_argument("batch", help="prepare 返回的批次 ID")
    a = parser.parse_args()
    if a.action == "intake":
        return intake(a.root, a.name, a.mode, a.sound_key)
    folder = library(a.name)
    if a.action in {"prepare", "dispatch", "accept", "split", "submit", "scan", "dedupe", "precache"}:
        from motionforge.io import writer_lock
        with writer_lock(folder / "index.lock", wait=False):
            return execute(a, folder, parser)
    return execute(a, folder, parser)


def execute(a, folder, parser):
    from itertools import islice
    if a.action == "scan":
        if a.name == "ALL":
            parser.error("ALL 保留给跨库检索")
        return report(folder, scan(folder, a.root, a.reference))
    if a.action in {"find", "next"}:
        folders = libraries() if (
            a.action == "find" and a.name == "ALL") else [folder]
        if a.offset < 0 or a.limit <= 0:
            parser.error("offset >= 0, limit > 0")
        matches = (match for p in folders for match in lookup(
            p, read(p / "manifest.json"), a.action, a.role, getattr(a, "terms", []),
            getattr(a, "fresh", False), getattr(a, "need", None)))
        page = list(islice(matches, a.offset, a.offset + a.limit))
        if a.fields:
            fields = {v.strip() for v in a.fields.split(",")} | {"library","key","id","start","end","role","prior"}
            for i, item in enumerate(page):
                page[i] = {k:v for k,v in item.items() if k in fields}
                if "segment" in item and "segment" not in fields:
                    keep = fields | {"picture","sound","uncertain","missing"}
                    page[i]["segment"] = {k:v for k,v in item["segment"].items() if k in keep}
        return page
    data = read(folder / "manifest.json")
    if a.action in {"dedupe", "prepare", "precache", "split", "dispatch", "check", "accept"}:
        from scripts import video_batches as batches
        vi = sys.modules[__name__]
        if a.action == "dedupe":
            return batches.dedupe(vi, folder, data)
        if a.action == "precache":
            limit = a.limit if a.limit is not None else DEFAULT_WINDOWS
            return batches.prepare(vi, folder, data, limit, a.workers, precache=True, decoder=a.decoder)
        if a.action == "dispatch" or (a.action == "prepare" and a.dispatch):
            from scripts.video_dispatch import dispatch
            if a.action == "dispatch":
                return dispatch(vi, folder, data, a.batch, a.parallel)
            if team := open_team(folder, data):
                team.update(state="resume")
                team.update(dispatch(vi, folder, data, team["batch"], a.parallel))
                return team
        if a.action == "prepare":
            agents = a.agents or (DEFAULT_GROUPS if a.dispatch else 1)
            limit = a.limit if a.limit is not None else 5 * agents
            result = batches.prepare(vi, folder, data, limit, a.workers, a.asr, audio=a.audio, decoder=a.decoder)
            if result["count"] and (agents > 1 or a.dispatch):
                result.pop("answers")
                result.update(batches.split(vi, folder, result["batch"], a.agents))
                if a.dispatch:
                    result.update(dispatch(vi, folder, data, result["batch"], a.parallel))
            return result
        if a.action == "split":
            return batches.split(vi, folder, a.batch, a.agents)
        return batches.accept(vi, folder, data, a.batch, check=a.action == "check")
    if a.action == "status":
        return report(folder, data)
    if a.action == "audit":
        return audit(folder, data, a.limit)
    jobs = {w["key"]: w for w in windows(data)}
    if a.action == "frame":
        return frame_at(folder, jobs[a.key], a.at)
    if a.action == "packet":
        return packet(folder, jobs[a.key], a.step, audio=a.audio)
    notes = read(a.file)
    if not isinstance(notes, list):
        notes = [notes]
    if len({note["key"] for note in notes}) != len(notes):
        raise ValueError("批次中工作段重复")
    for note in notes:
        validate(jobs[note["key"]], note)
    for note in notes:
        save(note_path(folder, jobs[note["key"]]), note)
    return report(folder, data)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(main(), ensure_ascii=False, separators=(",", ":")))
