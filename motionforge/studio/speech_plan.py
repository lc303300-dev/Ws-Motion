"""Read-only source review. Uncertain or absent results never become deletions."""
from bisect import bisect_right
from collections import Counter
import math
import re

from motionforge.core.timebase import frame_count
from motionforge.schema.cue_links import bound_items


_FIELDS = {
    "list": set(),
    "entries": {"entry", "target", "range"},
    "plan": {"range", "context", "includeChecked", "terms"},
    "map": {"decisions", "times", "outputTimes", "terms"},
}
_NUMBER = re.compile(r"[\d〇零一二三四五六七八九十百千万亿两%％]")
_NEGATIVE = re.compile(r"[不没无未否勿莫]|并非|禁止|严禁|\b(?:no|not|never|without)\b|n['’]t\b", re.I)
_NANO = 1_000_000_000
_TEXT_BUDGET = 8192


def _page(rows, offset, limit):
    out = dict(total=len(rows), offset=offset, items=rows[offset:offset + limit])
    if offset + limit < len(rows):
        out["nextOffset"] = offset + limit
    return out


def _selected(source, options):
    entries = source.entries
    if "entry" in options:
        entries = [e for e in entries if e.id == options["entry"]]
        if not entries:
            raise ValueError("找不到源字幕条目 entry")
    if "range" in options:
        span = options["range"]
        if (not isinstance(span, list) or len(span) != 2
                or not all(type(t) in (int, float) and math.isfinite(t) for t in span)
                or not 0 <= span[0] < span[1]):
            raise ValueError("range 需要源时间半开区间 [start,end]，单位秒")
        entries = [e for e in entries if e.start < span[1] and span[0] < e.end]
    return entries


def _entries(project, source, options, offset, limit):
    page = _page(_selected(source, options), offset, limit)
    target = options.get("target")
    if target is not None and not any(key == target and owner.cueBinding.source == options["source"]
                                      for key, owner in bound_items(project)):
        raise ValueError("target 需要引用此字幕源的 layer:ID 或 audio:ID")
    items = {e.id: dict(**e.model_dump(exclude_none=True), instances=[], instanceCount=0) for e in page["items"]}
    for layer in project.compositions["main"].layers:
        ref = layer.cueRef
        if not ref or ref.source != options["source"] or ref.entry not in items or target and ref.target != target:
            continue
        row = items[ref.entry]
        row["instanceCount"] += 1
        if len(row["instances"]) < 6:
            row["instances"].append(dict(target=ref.target, layer="layer:" + layer.id, enabled=layer.enabled,
                                         frames=[frame_count(t, project.meta.fps) for t in (layer.start, layer.out)],
                                         **({"localText": layer.text} if layer.text != row.get("correction", row["text"]) else {})))
    return dict(page, items=list(items.values()), fps=project.meta.fps)


def _risks(entry, terms):
    words = entry.text + "\n" + entry.wording
    risks = []
    if entry.protected or any(t in words for t in terms):
        risks.append("protected")
    if _NEGATIVE.search(words):
        risks.append("negation")
    if _NUMBER.search(words):
        risks.append("number")
    if entry.status in {"failed", "uncertain"}:
        risks.append(entry.status)
    return risks


def _plan(source, options, terms, offset, limit):
    context = options.get("context", 1)
    if type(context) is not int or not 0 <= context <= 4 or type(options.get("includeChecked", False)) is not bool:
        raise ValueError("context 为 0–4 个邻句，includeChecked 需要布尔值")
    entries = _selected(source, options)
    checked = sum(e.status == "checked" for e in entries)
    indices = [i for i, e in enumerate(entries) if options.get("includeChecked") or e.status != "checked"]
    focus = []
    remaining = _TEXT_BUDGET - len(source.synopsis)
    for index in indices[offset:offset + limit]:
        size = len(entries[index].wording)
        if size > remaining:
            break
        focus.append(index)
        remaining -= size
    page = dict(total=len(indices), offset=offset)
    if offset + len(focus) < len(indices):
        page["nextOffset"] = offset + len(focus)
    paragraphs = []
    visible = set(focus)
    previous = -2
    for i in focus:
        if i != previous + 1 or entries[i].paragraph != entries[previous].paragraph:
            paragraphs.append(dict(paragraph=entries[i].paragraph, entries=[]))
        paragraphs[-1]["entries"].append(entries[i].id)
        previous = i
    # Prioritise requested, whole lines first, then nearby context. Never truncate a word.
    omitted = set()
    for distance in range(1, context + 1):
        for i in focus:
            for j in (i - distance, i + distance):
                if not 0 <= j < len(entries) or j in visible:
                    continue
                size = len(entries[j].wording)
                if size <= remaining:
                    visible.add(j)
                    remaining -= size
                else:
                    omitted.add(j)
    items = []
    for i in sorted(visible):
        entry = entries[i]
        items.append(dict(id=entry.id, start=entry.start, end=entry.end, text=entry.wording, status=entry.status,
                          contextOnly=i not in focus, flags=_risks(entry, terms), default="keep"))
    return dict(page, synopsis=source.synopsis, passages=paragraphs, items=items, checked=checked,
                omittedContext=len(omitted),
                textCharacters=len(source.synopsis) + sum(len(r["text"]) for r in items),
                sourceCharacters=sum(len(e.wording) for e in source.entries))


def _decisions(source, raw, terms):
    if not isinstance(raw, list) or len(raw) > 4096:
        raise ValueError("decisions 需要最多 4096 个条目决定")
    known = {entry.id for entry in source.entries}
    decisions, unknown = {}, 0
    for decision in raw:
        key = decision.get("entry") if isinstance(decision, dict) else None
        if not isinstance(key, str) or key not in known:
            unknown += 1
            continue
        if (key in decisions or decision.keys() - {"entry", "action", "confirmed", "reason"}
                or decision.get("action") not in ("keep", "remove", "review")
                or type(decision.get("confirmed", False)) is not bool
                or not isinstance(decision.get("reason", ""), str)):
            decisions[key] = None  # Ambiguity must never favour deletion.
        else:
            decisions[key] = decision
    results, removals = [], []
    for entry in source.entries:
        if entry.id not in decisions:
            continue
        item = decisions[entry.id]
        flags = _risks(entry, terms)
        if item is None:
            flags.append("invalidOrDuplicate")
        elif item["action"] == "remove":
            if entry.status != "checked":
                flags.append("unchecked")
            if not item.get("confirmed"):
                flags.append("unconfirmed")
            if not flags:
                removals.append((round(entry.start * _NANO), round(entry.end * _NANO)))
        remove = bool(item and item["action"] == "remove" and not flags)
        results.append(dict(entry=entry.id, action="remove" if remove else "keep",
                            review=not remove and (not item or item["action"] != "keep" or bool(flags)), flags=flags))
    return results, removals, unknown


def _ranges(duration, removals):
    """Integer source ticks. Prefix lengths come from retained intervals only."""
    removed, kept = [], []
    for a, b in removals:
        if a >= b or b > duration:
            raise ValueError("源区间不足一纳秒或超出素材时长，保留原话")
        if removed and removed[-1][1] == a:
            removed[-1] = (removed[-1][0], b)
        else:
            removed.append((a, b))
    source, output = 0, 0
    for a, b in [*removed, (duration, duration)]:
        if source < a:
            kept.append((source, a, output, output + a - source))
            output += a - source
        source = b
    return removed, kept, output


def _map_points(kept, times, limit, *, reverse=False):
    if not isinstance(times, list) or len(times) > 256:
        raise ValueError("times 和 outputTimes 各最多 256 个秒数")
    col = 2 if reverse else 0
    result = []
    for value in times:
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= limit / _NANO:
            raise ValueError("查询时间须位于对应的源时钟或拼接时钟内")
        tick = round(value * _NANO)
        i = bisect_right(kept, tick, key=lambda r: r[col]) - 1
        mapped = None
        if i >= 0:
            row = kept[i]
            if tick < row[col + 1] or tick == limit == row[col + 1]:
                mapped = (row[2 - col] + tick - row[col]) / _NANO
        result.append(dict(source=mapped, output=value) if reverse else dict(source=value, output=mapped))
    return result


def _map(source, duration, options, terms, offset, limit):
    decisions, spans, unknown = _decisions(source, options.get("decisions", []), terms)
    clock = round(duration * _NANO)
    removed, kept, output = _ranges(clock, spans)
    return dict(sourceDuration=duration, outputDuration=output / _NANO,
                untouchedCount=len(source.entries) - len(decisions), unknownDecisions=unknown,
                decisions=_page(decisions, offset, limit),
                removed=_page([[a/_NANO, b/_NANO] for a, b in removed], offset, limit),
                kept=_page([dict(source=[a/_NANO, b/_NANO], output=[c/_NANO, d/_NANO])
                            for a, b, c, d in kept], offset, limit),
                times=_map_points(kept, options.get("times", []), clock),
                outputTimes=_map_points(kept, options.get("outputTimes", []), output, reverse=True))


def review(project, options):
    if not isinstance(options, dict):
        raise ValueError("cues options 需要对象")
    mode = options.get("mode", "entries" if "source" in options else "list")
    if (not isinstance(mode, str) or mode not in _FIELDS
            or options.keys() - _FIELDS[mode] - {"mode", "offset", "limit", "source", "version", "revision"}):
        raise ValueError("请核对 cues 的 list、entries、plan 或 map 模式与字段")
    offset, limit = options.get("offset", 0), options.get("limit", 12)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError("请提供非负整数 offset 和 1–64 的整数 limit")
    out = dict(mode=mode, dryRun=True, externalSubmissions=0, modelCalls=0)
    if mode == "list":
        if "source" in options or "revision" in options or "version" in options:
            raise ValueError("单一字幕源请用 entries、plan 或 map")
        count = Counter(owner.cueBinding.source for _, owner in bound_items(project))
        rows = [dict(source=key, asset=s.assetId, version=s.version, revision=s.revision, language=s.language,
                     entries=len(s.entries), statuses=dict(Counter(e.status for e in s.entries)), bindings=count[key],
                     hasMediaCheck=bool(s.mediaCheck))
                for key, s in project.cueSources.items()]
        return dict(out, **_page(rows, offset, limit))
    key = options.get("source")
    if not isinstance(key, str) or key not in project.cueSources:
        raise ValueError("请指定已登记的字幕源 source")
    source = project.cueSources[key]
    if (options.get("version", source.version) != source.version or type(options.get("revision", 1)) is not int
            or options.get("revision", source.revision) != source.revision):
        raise ValueError("字幕源版本已变化，请重新核对原话")
    terms = options.get("terms", [])
    if (not isinstance(terms, list) or len(terms) > 128
            or not all(isinstance(t, str) and t.strip() and len(t) <= 128 for t in terms)):
        raise ValueError("terms 需要最多 128 个人名或受保护短语")
    out.update(source=key, asset=source.assetId, language=source.language,
               version=source.version, revision=source.revision)
    if mode == "entries":
        return dict(out, **_entries(project, source, options, offset, limit))
    if mode == "plan":
        return dict(out, **_plan(source, options, terms, offset, limit))
    return dict(out, **_map(source, project.assets[source.assetId].duration, options, terms, offset, limit))
