"""Compare validated timelines by stable IDs without loading either version's footage."""
from collections import defaultdict

from motionforge.core.timebase import frame_count


def reordered(before, after):
    """A new cut doesn't count as a move of every cut that follows it."""
    common = before.keys() & after.keys()
    left = (key for key in before if key in common)
    right = (key for key in after if key in common)
    return {key for a, b in zip(left, right, strict=True) if a != b for key in (a, b)}


def _source_changed(layer, assets):
    return layer.assetId in assets or (layer.sourceInk is not None and layer.sourceInk.assetId in assets)


def dependencies(before, after):
    """Propagate changes through reused precomps, including removed references."""
    assets = {key for key in before.assets.keys() | after.assets.keys()
              if before.assets.get(key) != after.assets.get(key)}
    comps = {key for key in before.compositions.keys() | after.compositions.keys()
             if key != "main" and before.compositions.get(key) != after.compositions.get(key)}
    parents = defaultdict(set)
    for project in (before, after):
        for cid, comp in project.compositions.items():
            if cid == "main":
                continue
            for layer in comp.layers:
                if _source_changed(layer, assets):
                    comps.add(cid)
                if layer.compId:
                    parents[layer.compId].add(cid)
    queue = list(comps)
    while queue:
        for parent in parents[queue.pop()] - comps:
            comps.add(parent)
            queue.append(parent)
    return assets, comps


def affected_layers(before, after):
    """Main-layer changes including dependent children of edited parents."""
    assets, comps = dependencies(before, after)
    left, right = ({x.id: x for x in doc.compositions["main"].layers} for doc in (before, after))
    changed = reordered(left, right)
    changed.update(key for key in left.keys() | right.keys() if left.get(key) != right.get(key))
    children = defaultdict(set)
    for layers in (left, right):
        for layer in layers.values():
            if _source_changed(layer, assets) or layer.compId in comps:
                changed.add(layer.id)
            if layer.parent:
                children[layer.parent].add(layer.id)
    queue = list(changed)
    while queue:
        for child in children[queue.pop()] - changed:
            changed.add(child)
            queue.append(child)
    for layers in (left, right):
        for key in changed:
            if key in layers:
                yield layers[key]


_FIELDS = (
    ("时段", "start out end dur"),
    ("素材", "assetId"),
    ("原片入点", "mediaStart"),
    ("变速", "playbackRate reverseTrim loop timeRemap"),
    ("亮度与颜色", "grade finishMix lut"),
    ("合成", "compId collapse"),
    ("位置与动画", "transform baseMatrix textAnimator"),
    ("尺寸", "width height fit"),
    ("文字", "text positionedText sourceInk"),
    ("排版", "fontId fontSize fontWeight letterSpacing lineHeight align maxWidth glyphScale preferFullFont"),
    ("绘制", "path fillRule fill stroke trim shimmer"),
    ("蒙版", "masks"),
    ("效果", "effects amount settings"),
    ("混合模式", "blend"),
    ("父级", "parent"),
    ("淡入淡出", "fadeIn fadeOut"),
    ("分组与名称", "group name comment"),
    ("导出", "excludeFromAlpha aeFallback aeOnlyHints"),
    ("类型", "type kind"),
)


def _reasons(old, new, moved, assets, comps):
    fields = {k for k in type(new).model_fields if getattr(new, k) != getattr(old, k)}
    reasons = []
    if "enabled" in fields:
        reasons.append("启用" if new.enabled else "停用")
        fields.remove("enabled")
    if "gainDb" in fields:
        reasons.append(f"音量 {old.gainDb:g} → {new.gainDb:g} dB")
        fields.remove("gainDb")
    if getattr(new, "assetId", None) in assets and "assetId" not in fields:
        reasons.append("素材记录")
    if getattr(new, "sourceInk", None) and new.sourceInk.assetId in assets and "sourceInk" not in fields:
        reasons.append("文字原图")
    if getattr(new, "compId", None) in comps and "compId" not in fields:
        reasons.append("子合成内容")
    if moved:
        reasons.append("顺序")
    for label, keys in _FIELDS:
        names = keys.split()
        if not fields.isdisjoint(names):
            fields.difference_update(names)
            reasons.append(label)
    if fields:
        reasons.append("属性")
    return reasons


def _timing(row, meta, kind):
    if row is None:
        return None
    end = (row.out or meta.duration) if kind == "layer" else (row.start + row.dur if kind == "audio" else row.end)
    first = frame_count(row.start, meta.fps)
    last = frame_count(min(end, meta.duration), meta.fps) - 1
    return {"start": row.start, "end": end, "firstFrame": first, "lastFrame": last,
            "enabled": row.enabled, **({"assetId": row.assetId} if getattr(row, "assetId", None) else {})}


def _sections(before, after):
    changed = []
    for label, fields in (("片名", ("title",)), ("帧率", ("fps",)), ("时长", ("duration",)),
                          ("画布", ("designCanvas", "renderCanvas", "backgroundColor", "transparent")),
                          ("质检区间", ("stillWindows", "motionWindows"))):
        if any(getattr(before.meta, k) != getattr(after.meta, k) for k in fields):
            changed.append(label)
    for label, attr in (("素材库", "assets"), ("字体", "fonts"), ("分镜", "story"), ("分镜联动", "storyFollowTimeline"),
                        ("剧集", "drama"), ("三维场景", "scenes3d"), ("AE 提示", "aeOnlyHints")):
        if getattr(before, attr) != getattr(after, attr):
            changed.append(label)
    return changed


def compare(before, after, *, offset=0, limit=50):
    """Return selected → current changes. An item's frame numbers use its own version's rate."""
    assets, comps = dependencies(before, after)
    sections = _sections(before, after)
    if comps:
        sections.append("子合成")
    counts = {"added": 0, "removed": 0, "changed": 0}
    items = []
    for kind, left, right in (("layer", before.compositions["main"].layers, after.compositions["main"].layers),
                              ("audio", before.audio.tracks, after.audio.tracks),
                              ("fx", before.adjustments, after.adjustments)):
        previous, current = ({row.id: row for row in rows} for rows in (left, right))
        order = reordered(previous, current)
        for key in previous.keys() | current.keys():
            old, new = previous.get(key), current.get(key)
            row = new or old
            status = "added" if old is None else "removed" if new is None else "changed"
            reasons = []
            if status == "changed":
                reasons = _reasons(old, new, key in order, assets, comps)
                if not reasons:
                    continue
            counts[status] += 1
            label = (getattr(row, "name", "") or getattr(row, "comment", "") or getattr(row, "text", "") or key)
            items.append({"key": kind + ":" + key, "name": " ".join(label.split())[:96],
                          "type": row.type if kind == "layer" else row.group if kind == "audio" else row.kind,
                          "status": status, "changes": reasons,
                          "before": _timing(old, before.meta, kind), "after": _timing(new, after.meta, kind)})
    items.sort(key=lambda item: ((item["after"] or item["before"])["start"], item["key"]))
    return {"sections": sections, "counts": counts, "total": len(items), "offset": offset,
            "items": items[offset:offset + limit]}
