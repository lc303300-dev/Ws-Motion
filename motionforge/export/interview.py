"""Review a single-track interview against a task-local editorial checklist."""

import hashlib
import json
import math
import re
from pathlib import Path

from motionforge.io import atomic_json, atomic_text
from motionforge.schema import load_project
from motionforge.schema.project import resolve_asset
from motionforge.versions import delivery_for, version_name


def captions(layer):
    return layer.type == "text" and (layer.group or "").split("/")[-1] == "对白字幕"


def _words(text):
    return re.sub(r"[\W_]+", "", text).casefold()


def check_script(items, lines, version):
    """Report the actual subtitled utterance, never infer a speaker from a keyword alone."""
    if not isinstance(items, list) or not items:
        raise ValueError("请按脚本列出非空 cues 核对项")
    rows = []
    for cue in items:
        if not isinstance(cue, dict) or not all(isinstance(cue.get(k), str) and cue[k].strip()
                                                for k in ("group", "phrase")):
            raise ValueError("每个核对项都需要 group 和 phrase")
        phrase = _words(cue["phrase"])
        if not phrase or not isinstance(cue.get("omit", {}), dict):
            raise ValueError("无效的关键词或版本取舍")
        line = next((l for l in lines if l.group.split("/")[0] == cue["group"]
                     and phrase in _words(l.text)), None)
        reason = cue.get("omit", {}).get(version, "")
        if not isinstance(reason, str):
            raise ValueError("请按版本写清删减原因")
        rows.append(dict(group=cue["group"], phrase=cue["phrase"],
                         time=line.start if line else None,
                         status="命中" if line else "取舍" if reason.strip() else "缺失",
                         note=line.text if line else reason))
    return rows


def audit(path: Path, review=None):
    import av

    task = path.parent.parent
    review = review or task / "02-work" / "interview.json"
    settings = json.loads(review.read_text(encoding="utf-8"))
    if not isinstance(settings, dict):
        raise ValueError("核对表应为 JSON 对象")
    if not isinstance(settings.get("script"), str) or not isinstance(settings.get("maxSeconds", {}), dict):
        raise ValueError("请填写脚本路径和有效的版本时长表")
    script = resolve_asset(task, settings["script"])
    project = load_project(path)
    version = version_name(path) or "主版"
    fps = project.meta.fps
    duration = project.meta.duration
    layers = sorted((l for l in project.compositions["main"].layers if l.enabled), key=lambda l: l.start)
    shots = [l for l in layers if l.type == "video"]
    lines = [l for l in layers if captions(l)]
    issues = []
    limit = settings.get("maxSeconds", {}).get(version, settings.get("limitSeconds"))
    tail = settings.get("tailSeconds", 0)
    if not isinstance(tail, (float, int)) or not math.isfinite(tail) or (
            limit is not None and (not isinstance(limit, (float, int)) or not math.isfinite(limit) or limit <= 0)):
        raise ValueError("时长必须是有限数字")
    if limit is not None and duration > float(limit):
        issues.append(f"{duration}s 超过上限 {limit}s")
    end = round(duration - tail, 8)
    if not shots or not lines or not 0 < end <= duration:
        raise ValueError("需要主视频、对白字幕和有效片尾长度")
    if end < duration and not any(l.start <= end and (l.out or duration) >= duration
                                  for l in layers if l.type in ("solid", "image", "precomp", "shape")):
        issues.append("片尾底图未覆盖落版区间")
    lengths = {}
    for seq, label in ((shots, "主画面"), (lines, "对白字幕")):
        last = 0
        for l in seq:
            stop = l.out or duration
            if any(abs(t * fps - round(t * fps)) > 1e-5 for t in (l.start, stop)):
                issues.append(f"{l.id} 未对齐时间线帧")
            if l.start < last or (seq is shots and l.start != last):
                issues.append(f"{label} {l.id} 断口或重叠 {last} → {l.start}")
            if stop > end or stop <= l.start:
                issues.append(f"{l.id} 超出正片范围")
            last = stop
            if seq is lines:
                continue
            if l.playbackRate <= 0 or l.loop or l.timeRemap or l.reverseTrim:
                issues.append(f"{l.id} 仅支持正向恒定速度")
            if l.assetId not in lengths:
                from motionforge.core.cut_color import original
                with av.open(str(original(path.parent, project.assets[l.assetId]))) as media:
                    if not media.streams.video:
                        raise ValueError(f"{l.id} 缺少视频流")
                    v = media.streams.video[0]
                    lengths[l.assetId] = float(v.duration * v.time_base if v.duration is not None
                                               else (media.duration or 0) / av.time_base)
            if l.mediaStart + (stop - l.start)*l.playbackRate > lengths[l.assetId] + 1e-5:
                issues.append(f"{l.id} 源视频不足")
    if (shots[-1].out or duration) != end:
        issues.append("主画面与片尾没有相接")
    tracks = [tr for tr in project.audio.tracks if tr.enabled]
    if not tracks:
        issues.append("没有对白音轨")
    for tr in tracks:
        with av.open(str(resolve_asset(path.parent, project.assets[tr.assetId].src))) as media:
            if not media.streams.audio:
                raise ValueError(f"{tr.id} 缺少音频流")
            stream = media.streams.audio[0]
            available = float(stream.duration * stream.time_base if stream.duration is not None
                              else (media.duration or 0) / av.time_base)
        if tr.start + tr.dur > duration + 1e-6 or tr.mediaStart + tr.dur > available + 1e-5:
            issues.append(f"{tr.id} 音频越界")
    for line in lines:
        if not any(t.group != "BGM" and t.start <= line.start and
                   t.start + t.dur + 1e-6 >= (line.out or duration) for t in tracks):
            issues.append(f"{line.id} 无对应对白音轨")
    items = check_script(settings.get("cues"), lines, version)
    issues.extend(f"{x['group']} 缺少「{x['phrase']}」" for x in items if x["status"] == "缺失")
    delivery = delivery_for(path)
    result = dict(ok=not issues, version=version, duration=duration, shots=len(shots),
                  captions=len(lines), audio=len(tracks), hits=sum(x["status"] == "命中" for x in items),
                  omissions=sum(x["status"] == "取舍" for x in items), issues=issues,
                  report=str(delivery / "interview-audit.json"))
    atomic_json(Path(result["report"]), dict(**result, cues=items, script=script.name,
                scriptSha256=hashlib.sha256(script.read_bytes()).hexdigest(),
                specSha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    def stamp(t):
        ms = round(t * 1000)
        return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"
    atomic_text(delivery / "dialogue.srt", "".join(
        f"{i}\n{stamp(l.start)} --> {stamp(l.out or duration)}\n{l.text}\n\n"
        for i, l in enumerate(lines, 1)))
    return result
