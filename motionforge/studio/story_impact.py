"""Version-local, read-only story evidence. A reference never proves pixel visibility."""
from collections import Counter, defaultdict, deque
from math import isfinite
from pathlib import Path

from motionforge.agent_output import MAX_CHARS, compact
from motionforge.core.timebase import frame_count
from motionforge.io import read_spec
from motionforge.versions import split_key, version_key, version_name
from . import native_log, story_materials, story_trace
from .review import fingerprint


def _versions(card):
    current = card.get("assetId")
    if current:
        yield current, "current"
    previous = {}
    for item in card.get("candidates", ()):
        if item["assetId"] != current:
            if item["taskId"].startswith("ref-"):
                previous[item["assetId"]] = "replaced"
            else:
                previous.setdefault(item["assetId"], "candidate")
    yield from previous.items()


def _scope(doc, episode, cards):
    if episode is not None and (not isinstance(episode, str) or not episode.strip()):
        raise ValueError("请指定有效的 episode")
    if cards is not None and (not isinstance(cards, list) or any(not isinstance(k, str) or not k.strip()
            for k in cards) or len(set(cards)) != len(cards)):
        raise ValueError("cards 需要不重复的资料卡 ID 数组")
    episodes = [ep for ep in doc.get("drama", ()) if episode is None or episode == ep["name"]]
    if episode and not episodes:
        raise ValueError("没有找到这集")
    if cards is not None:
        ids = Counter(c["id"] for ep in episodes for c in ep.get("materials", ()))
        if any(ids[k] > 1 for k in cards):
            raise ValueError("跨集存在同一资料卡 ID，请同时指定 episode")
        if any(not ids[k] for k in cards):
            raise ValueError("本集没有指定的资料卡 ID，请按 ID 核对")
    return episodes


def _materials(doc, episode, cards, *, plans):
    by_asset, owners = defaultdict(list), defaultdict(set)
    rows, warnings = [], Counter()
    units = defaultdict(list)
    for shot in doc.get("story", ()):
        if shot.get("unit"):
            units[shot.get("episode"), shot["unit"]].append(shot["id"])
    for ep in _scope(doc, episode, cards):
        name = ep["name"]
        index = {c["id"]: c for c in ep.get("materials", ())}
        wanted = set(index if cards is None else cards)
        active = {key for key in index if key in wanted}
        if not active:
            continue
        children = defaultdict(list)
        for key, card in index.items():
            for asset, _ in _versions(card):
                owners[asset].add((name, key))
            if not card.get("disabled"):
                for parent in (card.get("recipe") or {}).get("links", ()):
                    children[parent].append(key)
        queue = deque(sorted(active))
        while queue:
            key = queue.popleft()
            for child in children[key]:
                if plans:
                    rows.append(dict(kind="downstream", episode=name, card=key, downstream=child))
                if child not in active:
                    active.add(child)
                    queue.append(child)
        for key, card in index.items():
            if key not in active:
                continue
            base = dict(episode=name, card=key, material=card["kind"])
            if key not in wanted:
                base["indirect"] = True
            if card.get("disabled"):
                base["disabled"] = True
            for asset, version in _versions(card):
                by_asset[asset].append(dict(base, ref=asset, version=version))
            if plans:
                for unit in card.get("tasks", ()):
                    for shot in units.get((name, unit)) or [None]:
                        rows.append(dict(base, kind="plan", unit=unit, **({"shot": shot} if shot else {})))
        if plans:
            ambiguous = set()
            for key, link in story_materials.script_uses(ep, ambiguous=ambiguous):
                if key in active:
                    rows.append(dict(kind="plan", episode=name, card=key, stage=link["origin"],
                                     **({"code": link["code"]} if "code" in link else {})))
            if ambiguous & active:
                warnings["ambiguousMentions"] += len(ambiguous & active)
    for asset, matches in by_asset.items():
        if len(owners[asset]) > 1:
            warnings["sharedAssets"] += 1
            for match in matches:
                match["sharedAsset"] = True
    return by_asset, rows, warnings


def _takes(doc, sources):
    """Keep the explicit pick, the task's local state and each timeline occurrence separate."""
    records, links, live = [], defaultdict(list), set()
    for shot in doc.get("story", ()):
        name, chosen = shot.get("episode"), shot.get("selected")
        for take in shot.get("takes", ()):
            asset = take.get("assetId")
            refs = dict.fromkeys(r["assetId"] for r in take.get("refs", ()))
            if asset in sources:
                refs[asset] = None
            status = take.get("status", "ready")
            kind = ("selected" if chosen == take["id"] else "inFlight" if status in ("pending", "generating")
                    else "failed" if status == "failed" else "spare")
            for ref in refs:
                for match in sources.get(ref, ()):
                    if name and match["episode"] != name:
                        continue
                    row = dict(match, kind=kind, shot=shot["id"], takeId=take["id"],
                               purpose=take.get("purpose", "picture"), status=status)
                    if (ref != asset and match["version"] == "candidate" and not match.get("sharedAsset")
                            and kind in ("selected", "inFlight")):
                        # A prior generated candidate may have no ref-* replacement marker.
                        # The take proves use as an input, not prior acceptance by a user.
                        row["version"] = "replaced"
                    if take.get("backup"):
                        row["backup"] = True
                    if take.get("taskId"):
                        row["taskId"] = take["taskId"]
                    if kind in ("selected", "inFlight") and match["version"] == "current":
                        live.add((name, match["card"], shot["id"]))
                    records.append(row)
                    if asset:
                        links[asset].append(dict(match, version=row["version"], shot=shot["id"],
                                                 takeId=take["id"], choice=kind, layerId=shot.get("layerId")))
    return records, links, live


def _span(target, start, end, fps):
    row = dict(target=target, start=start, end=end)
    if type(fps) in (int, float) and 0 < fps <= 1000:
        row["frames"] = [frame_count(start, fps), frame_count(end, fps)]
    return row


def _timeline(doc, sources, links):
    from .cut_edits import rows
    for item in rows(doc):
        layer = item["item"]
        asset = layer.get("assetId")
        if not asset or item["key"].startswith("fx:") or (asset not in links and asset not in sources):
            continue
        start = max(0, item["start"])
        end = min(doc["meta"]["duration"], item["end"])
        if end <= start:
            continue
        span = _span(item["key"], start, end, doc["meta"]["fps"])
        span.update(kind="timeline", enabled=layer.get("enabled", True))
        for match in sources.get(asset, ()):
            yield dict(match, **span, basis="asset")
        for match in links.get(asset, ()):
            if match["ref"] == asset:
                continue  # a direct asset occurrence above already accounts for this reference
            bound = item["key"].startswith("layer:") and layer["id"] == match["layerId"]
            yield dict({k: v for k, v in match.items() if k != "layerId"}, **span,
                       basis="shotTake" if bound else "sameAsset")


def review_ranges(doc, *, episode=None, cards=None):
    """Half-open main timeline ranges worth checking, deduplicated across input identities."""
    sources, _, _ = _materials(doc, episode, cards, plans=False)
    if not sources:
        return []
    _, links, _ = _takes(doc, sources)
    ranges = {r["target"]: {k: r[k] for k in ("target", "start", "end")}
              for r in _timeline(doc, sources, links) if r["enabled"]}
    return sorted(ranges.values(), key=lambda r: (r["start"], r["target"]))


def _deliveries(spec, project, doc, sources, links, key):
    """An old sidecar can identify an output without proving which references were visible."""
    digest, found = None, False
    for item, source in story_trace.version_entries(spec, project, key):
        found = True
        if digest is None:
            digest = fingerprint(doc)
        info = dict(kind="delivery", delivery=item["key"], fileState=item["state"],
                    sameEdit=source.get("fingerprint") == digest)
        if type(item.get("passed")) is bool:
            info["passed"] = item["passed"]
        if type(source.get("revision")) is int:
            info["revision"] = source["revision"]
        for prefix, rows in (("layer:", source["clips"]), ("audio:", source["tracks"])):
            for row in rows:
                asset, ident = row.get("assetId"), row.get("id")
                start, end = row.get("start"), row.get("end")
                if (not isinstance(asset, str) or not isinstance(ident, str)
                        or any(type(v) not in (int, float) or not isfinite(v) for v in (start, end))
                        or not 0 <= start < end <= 10**9):
                    continue
                span = _span(prefix + ident, start, end, source.get("fps"))
                for field in ("shot", "takeId"):
                    if isinstance(row.get(field), str):
                        span[field] = row[field]
                for match in sources.get(asset, ()):
                    yield dict(match, **info, **span, basis="asset")
                if isinstance(row.get("refIds"), list):
                    for ref in dict.fromkeys(k for k in row["refIds"] if isinstance(k, str) and k != asset):
                        for match in sources.get(ref, ()):
                            yield dict(match, **info, **span, basis="recordedRef")
                elif "shot" in span and "takeId" in span:
                    for match in links.get(asset, ()):
                        if (match["shot"], match["takeId"]) == (span["shot"], span["takeId"]) and match["ref"] != asset:
                            yield {**match, **info, **span, "basis": "matchedTake"}
    if key and not found:
        raise ValueError("本版未找到匹配的交付快照")


def _impact(spec, project, doc, opts):
    if "key" in opts and "cards" in opts:
        raise ValueError("请用 key 或 cards 指定资料卡")
    if opts.get("kind") not in (None, "selected", "inFlight", "spare", "failed", "downstream",
                                 "plan", "timeline", "delivery"):
        raise ValueError("请核对 kind 过滤条件")
    cards = [opts["key"]] if "key" in opts else opts.get("cards")
    sources, plans, warnings = _materials(doc, opts.get("episode"), cards, plans=True)
    records, links, live = _takes(doc, sources)
    rows = list(_timeline(doc, sources, links))
    rows.extend(records)
    rows.extend(r for r in plans if (r["episode"], r["card"], r.get("shot")) not in live)
    if (sources and opts.get("kind") in (None, "delivery")) or opts.get("delivery"):
        rows.extend(_deliveries(spec, project, doc, sources, links, opts.get("delivery")))
    extra = dict(fps=doc["meta"]["fps"], visibility="unverified")
    if warnings:
        extra["warnings"] = dict(warnings)
    if opts.get("kind"):
        rows = [r for r in rows if r["kind"] == opts["kind"]]
    return rows, extra


def _safe(value):
    """Do not carry local paths, signed links or arbitrary provider messages between machines."""
    if isinstance(value, dict):
        return {k: _safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_safe(v) for v in value]
    if isinstance(value, str) and ("://" in value or value.startswith("/") or not native_log.clean_text(value)):
        return "[redacted]"
    return value


def _page(rows, field, options):
    offset, limit, full = options.get("offset", 0), options.get("limit", 6), options.get("full", False)
    counts = dict(Counter(r[field] for r in rows))
    result = dict(total=len(rows), offset=offset, counts=counts, items=[])
    size = 0
    for row in rows[offset:offset+limit]:
        if not full and field == "kind":
            row = {k: v for k, v in row.items() if k not in ("layerId", "material")
                   and not (k == "purpose" and v == "picture")
                   and not (k == "status" and v == "ready")}
        item = _safe(row)
        size += len(compact(item))
        if not full and result["items"] and size > MAX_CHARS - 400:
            break
        result["items"].append(item)
    if offset + len(result["items"]) < len(rows):
        result["nextOffset"] = offset + len(result["items"])
    return result


def report(spec, project, options=None, *, doc=None, tasks=None):
    """Offline inspection only. A report cannot mutate, recover, dispatch, select or deliver."""
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise ValueError("impact options 需要对象")
    mode = options.get("mode", "impact")
    fields = {"impact": {"episode", "cards", "delivery", "kind"}, "recovery": {"job", "verifyLocal"},
              "drafts": {"groups"}}
    if (not isinstance(mode, str) or mode not in fields
            or options.keys() - fields[mode] - {"mode", "key", "limit", "offset", "full"}):
        raise ValueError("请核对 impact、recovery 或 drafts 模式及参数")
    if (type(options.get("limit", 6)) is not int or not 1 <= options.get("limit", 6) <= 128
            or type(options.get("offset", 0)) is not int or options.get("offset", 0) < 0
            or type(options.get("full", False)) is not bool):
        raise ValueError("请提供 limit 1–128、非负 offset 和布尔值 full")
    for key in ("key", "delivery", "job", "kind"):
        if key in options and (not isinstance(options[key], str) or not options[key].strip()):
            raise ValueError(f"请核对 {key}")
    spec = Path(spec).absolute()
    if not isinstance(project, str) or not project:
        raise ValueError("请核对完整工程版本")
    base, _ = split_key(project)
    if (spec.resolve() != spec or spec.parent.name != "project" or not base or base == "."
            or spec.parent.parent.name != Path(base).name or (spec.name != "spec.json" and not version_name(spec))
            or version_key(base, version_name(spec)) != project
            or (tasks is not None and Path(tasks).absolute() / base != spec.parent.parent)):
        raise ValueError("请核对完整工程版本")
    doc = read_spec(spec) if doc is None else doc
    extra = {}
    if mode == "drafts":
        from .story_drafts import rows as drafts
        rows, field = drafts(spec, doc, options), "status"
    elif mode == "recovery":
        from .story_recovery import recovery
        rows, field = recovery(spec, project, doc, options, tasks=tasks), "next"
        extra.update(localOnly=True, projectWrites=0, creditWrites=0)
    else:
        rows, extra = _impact(spec, project, doc, options)
        field = "kind"
    return dict(projectId=project, mode=mode, externalSubmissions=0, **extra, **_page(rows, field, options))
