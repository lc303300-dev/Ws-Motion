"""Stable-ID edits and bounded, offline review of source-time speech."""
from pathlib import Path

from motionforge.schema import Project
from motionforge.schema.cue_links import (
    DEFER_CUE_PROJECTION, EDIT_HINT, CueBinding, CueEntry, CueOverride, CueSource, asset_stamp,
    projections,
)
from motionforge.schema.project import Asset


COMMANDS = {
    "cueSource": "source asset version language synopsis entries clear checkMedia",
    "cueFix": "source entry text status",
    "cueBind": "target source style",
    "cueOverride": "target entry text style hidden clear",
}


def _owners(doc):
    return {**{"layer:" + item["id"]: item for item in doc["compositions"]["main"]["layers"]
               if item.get("type") == "video"},
            **{"audio:" + item["id"]: item for item in doc.get("audio", {}).get("tracks", [])
               if item.get("group") == "SFX"}}


def _clear(edit, *keys):
    if type(edit.get("clear", False)) is not bool or (edit.get("clear") and edit.keys() - {"op", "clear", *keys}):
        raise ValueError("clear:true 只能与对应的稳定 ID 一同使用")
    return bool(edit.get("clear"))


def _source(doc, edit, root):
    key = edit.get("source")
    if not isinstance(key, str) or not key.strip():
        raise ValueError("请指定字幕源稳定 ID source")
    sources = doc.setdefault("cueSources", {})
    if edit["op"] == "cueSource":
        if _clear(edit, "source"):
            if key not in sources:
                raise ValueError(f"找不到字幕源 {key}")
            del sources[key]
            if not sources:
                del doc["cueSources"]
            return
        if key in sources:
            raise ValueError(f"{key}: 字幕源已登记。请用 cueFix 校对，或为新版另设 source")
        asset_id = edit["asset"]
        if asset_id not in doc.get("assets", {}):
            raise ValueError("请先登记源素材 asset")
        asset = Asset.model_validate(doc["assets"][asset_id])
        if type(edit.get("checkMedia", False)) is not bool:
            raise ValueError("checkMedia 需要布尔值")
        value = CueSource(assetId=asset_id, assetStamp=asset_stamp(asset), version=edit["version"],
                          language=edit.get("language", "und"), entries=edit["entries"],
                          synopsis=edit.get("synopsis", ""))
        if edit.get("checkMedia"):
            from motionforge.core.cue_media import original_check
            value.mediaCheck = original_check(root, asset)
        sources[key] = value.model_dump(exclude_none=True, exclude_defaults=True)
        return
    source = sources.get(key)
    if not source or not {"text", "status"}.intersection(edit):
        raise ValueError("cueFix 需要已登记的字幕源和 text 或 status")
    entry = next((e for e in source["entries"] if e["id"] == edit.get("entry")), None)
    if not entry:
        raise ValueError(f"{key}: 请指定有效的 entry")
    if "text" in edit:
        if edit["text"] is None:
            entry.pop("correction", None)
        else:
            entry["correction"] = edit["text"]
        entry["status"] = "pending"
    if "status" in edit:
        entry["status"] = edit["status"]
    CueEntry.model_validate(entry)
    source["revision"] = source.get("revision", 1) + 1


def _bind(doc, owner, edit):
    source = edit["source"]
    if source is None:
        if "style" in edit:
            raise ValueError("解除字幕关联时请省略 style")
        owner.pop("cueBinding", None)
        return
    previous = owner.get("cueBinding") or {}
    style = edit.get("style", {})
    if not isinstance(style, dict):
        raise ValueError("字幕 style 需要对象")
    style = {**previous.get("style", {}), **style}
    if not style.get("fontId"):
        fonts = doc.setdefault("fonts", {})
        if not fonts:
            fonts["cueDefault"] = dict(family="Microsoft YaHei", fallbacks=["Noto Sans SC"])
        style["fontId"] = next(iter(fonts))
    local = previous.get("overrides", {}) if previous.get("source") == source else {}
    owner["cueBinding"] = CueBinding(source=source, style=style, overrides=local).model_dump(exclude_none=True)


def _override(doc, owner, edit):
    binding = owner.get("cueBinding")
    source = doc.get("cueSources", {}).get(binding["source"]) if binding else None
    entry = edit.get("entry")
    if not source or not any(item["id"] == entry for item in source["entries"]):
        raise ValueError("cueOverride 需明确指定已绑定的实例和源条目 entry")
    local = binding.setdefault("overrides", {})
    if _clear(edit, "target", "entry"):
        local.pop(entry, None)
        return
    updates = {k: edit[k] for k in ("text", "style", "hidden") if k in edit}
    if not updates:
        raise ValueError("cueOverride 需要 text、style、hidden 或 clear:true")
    if isinstance(updates.get("style"), dict):
        updates["style"] = {**(local.get(entry, {}).get("style") or {}), **updates["style"]}
    value = {**local.get(entry, {}), **updates}
    local[entry] = CueOverride.model_validate(value).model_dump(exclude_none=True)


def apply(doc, edit, root=None):
    op = edit["op"]
    if op not in COMMANDS or edit.keys() - {"op", *COMMANDS[op].split()}:
        raise ValueError(f"源字幕操作字段无效 {op}")
    if op in {"cueSource", "cueFix"}:
        _source(doc, edit, root)
        return
    owner = _owners(doc).get(edit.get("target"))
    if not owner:
        raise ValueError("请使用主视频 layer:ID 或对白音轨 audio:ID")
    if op == "cueBind":
        _bind(doc, owner, edit)
    else:
        _override(doc, owner, edit)


def for_analysis(doc):
    """A batch can edit sound before its captions have been regenerated."""
    return Project.model_validate(doc, context=DEFER_CUE_PROJECTION)


def _appearance(main, style):
    width, height = main["width"], main["height"]
    values = dict(fontSize=round(min(width * .055, height * .052), 3), fill="#FFFFFF", align="center",
                  maxWidth=round(width * .90, 3), x=width / 2, y=round(height * .86, 3))
    values.update({k: v for k, v in style.items() if v is not None})
    return values


def _previous_style(owners, ref):
    binding = owners[ref.target]["cueBinding"]
    override = binding.get("overrides", {}).get(ref.entry, {})
    return {**binding["style"], **(override.get("style") or {})}


def _materialize(line, main, owner, row, old_main, previous):
    """Update only controlled fields. Native graphics edits on an existing row survive retiming."""
    if row is None:
        scene = (owner.get("group") or line.ref.source).split("/")[0]
        row = {"id": line.key, "type": "text", "group": scene + "/对白字幕", "cueRef": line.ref.model_dump()}
        old = {}
    else:
        old = _appearance(old_main, _previous_style(previous, line.ref))
    current = _appearance(main, line.style)
    for key in sorted(current.keys() | old.keys()):
        if current.get(key) == old.get(key):
            continue
        if key in {"x", "y"}:
            row.setdefault("transform", {})[key] = current[key]
        elif key in current:
            row[key] = current[key]
        else:
            row.pop(key, None)
    row.pop("start", None)
    row.update({"in": line.start, "out": line.end, "text": line.text, "enabled": line.enabled})
    return row


def refresh(doc, original):
    """Regenerate only bound text rows once, before the final atomic edit validation."""
    if not doc.get("cueSources") and not original.get("cueSources"):
        return
    main = doc["compositions"]["main"]
    old_main = original["compositions"]["main"]
    before = {l["id"]: l for l in old_main["layers"] if l.get("cueRef")}
    existing = {l["id"]: l for l in main["layers"] if l.get("cueRef")}
    fields = ("type", "cueRef", "text", "enabled", "in", "start", "out")
    if before.keys() != existing.keys() or any(
            old.get(k) != existing[key].get(k) for key, old in before.items() for k in fields):
        raise ValueError(EDIT_HINT)
    project = for_analysis(doc)
    owners, previous = _owners(doc), _owners(original)
    rendered = {}
    for line in projections(project):
        rendered[line.key] = _materialize(line, main, owners[line.ref.target], existing.get(line.key), old_main, previous)
    # Preserve the stack order of every existing text layer. New lines enter on top.
    layers = main["layers"]
    layers[:] = [l for l in layers if not l.get("cueRef") or l["id"] in rendered]
    layers.extend(row for key, row in rendered.items() if key not in existing)


def report(path, project, options, *, tasks=None):
    from .speech_plan import review
    if isinstance(project, str):
        from motionforge.schema import load_project
        project = load_project(path)
    if isinstance(project, dict):
        project = Project.model_validate(project)
    if not isinstance(options, dict) or type(options.get("checkMedia", False)) is not bool:
        raise ValueError("cues options 需要对象，checkMedia 需要布尔值")
    out = review(project, {k: v for k, v in options.items() if k != "checkMedia"})
    if out["mode"] == "list":
        if options.get("checkMedia"):
            raise ValueError("请按单一字幕源 source 核对原片")
        return out
    source = project.cueSources[out["source"]]
    cuts = out["mode"] == "map" and out["removed"]["total"]
    if source.mediaCheck and (options.get("checkMedia") or cuts):
        from motionforge.core.cue_media import matched, original_check
        actual = original_check(Path(path).parent if path else None, project.assets[source.assetId])
        out["mediaCheck"] = matched(source.mediaCheck, actual)
    elif options.get("checkMedia"):
        raise ValueError("此字幕源未登记内容摘要，请先核实原话并用 cueSource checkMedia:true 登记新版")
    else:
        out["mediaCheck"] = dict(status="notChecked" if source.mediaCheck else "notRecorded")
        if cuts:
            out["warning"] = "未登记原片内容摘要，仅按源条目试算，执行剪辑前请先核实素材版本"
    return out
