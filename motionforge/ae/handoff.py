"""Source-linked AE delivery with explicit, portable color and AI instructions."""

import hashlib

import numpy as np

from motionforge.core import cut_color
from motionforge.core.timebase import frame_count
from motionforge.io import atomic_json


def _sources(project):
    for cid, comp in project.compositions.items():
        for layer in comp.layers:
            if layer.type in {"video", "image"}:
                yield cid, comp, layer


def needs_sidecar(project):
    return any(fx.enabled and fx.amount for fx in project.adjustments) or any(
        (layer.grade.enabled if layer.grade else bool(project.assets[layer.assetId].inputLut))
        or layer.finishMix is not None for _, _, layer in _sources(project))


def _editable_color(layer, segments, fps, curves, mixers):
    """One editable effect for a whole layer, or leave the exact LUTs for handoff."""
    from motionforge.ae import color_curves, color_mixer

    if not segments or not any(table for _, table, _ in segments):
        return
    first = segments[0][1]
    if first and all(table == first for _, table, _ in segments):
        pins = cut_color.curve_key(layer.grade) if layer.grade else ()
        fitted = color_curves.plan(first, pins)
        if fitted:
            curves[layer.id] = fitted
            for _, _, item in segments:
                item.update(nativeCurves=True, maxChannelError8bit=round(fitted.max_error, 3))
            return
    if mixers is None:
        return
    steps = [(at, color_mixer.fit(table)) for at, table, _ in segments]
    if any(matrix is None for _, matrix in steps):
        return
    mixers[layer.id] = steps, fps
    for (_, matrix), (_, table, item) in zip(steps, segments):
        if table:
            item.update(nativeMixer=True, maxChannelError8bit=round(matrix.error, 3))


def collect_color(project, root, output, *, application="AE", linked_main=None, color_layers=(),
                  curves=None, mixers=None):
    """Copy the exact Studio RGB transforms, split where adjustment strips change."""
    if not needs_sidecar(project):
        return None
    adjustments = [fx for fx in project.adjustments if fx.enabled and fx.amount]
    looks = [t for fx in adjustments if fx.kind == "lut" for t in (fx.start, fx.end)]
    color = output / "assets" / "color"
    color.mkdir(parents=True, exist_ok=True)
    records = []
    sources = (_sources(project) if linked_main is None else
               (("main", project.compositions["main"], layer) for layer in linked_main))
    for cid, comp, layer in sources:
        if application != "AE" and not layer.enabled:
            continue
        start, end = layer.start, layer.out or comp.duration
        times = sorted({start, end, *(t for t in looks if start < t < end)})
        segments = []
        fps = project.meta.fps
        for left, right in zip(times, times[1:]):
            cube = cut_color.recipe(project, root, layer, left)
            item = {"comp": cid, "layer": layer.id, "start": left, "end": right}
            if cid == "main" and curves is not None and layer.id in color_layers:
                frame = frame_count(left, fps)
                if frame < frame_count(right, fps):
                    segments.append((frame, cube[0] if cube else None, item))
            if not cube and layer.finishMix is None:
                continue
            if cube:
                digest = hashlib.sha256(cube[0]).hexdigest()[:20]
                name = digest + ".cube"
                if not (color / name).exists():
                    table = np.frombuffer(cube[0], np.uint8).reshape(-1, 3) / 255
                    np.savetxt(color / name, table, fmt="%.8f", header=f"LUT_3D_SIZE {cut_color.SIZE}",
                               comments="", encoding="utf-8")
                item["lut"] = name
            if layer.grade:
                item["grade"] = layer.grade.model_dump(exclude_none=True)
            if layer.finishMix is not None:
                item["finishMix"] = layer.finishMix.model_dump()
            records.append(item)
        if segments:
            _editable_color(layer, segments, fps, curves, mixers)
    note = ("AE 使用独立原片。nativeCurves 和 nativeMixer 分别标明已应用的可编辑曲线和通道混合器。"
            "换用随附 LUT 前请关闭对应调色效果，避免重复调色。其他调色和神经增强未应用。"
            "LUT 按秒标注使用区间，包含输入与调色。" if curves or mixers else
            f"{application} 使用独立原片。下列调色和神经增强没有合并进画面。LUT 按秒标注使用区间，包含输入与调色。")
    atomic_json(color / "handoff.json", {
        "note": note,
        "layers": records, "adjustments": [fx.model_dump(exclude_none=True) for fx in adjustments],
    })
    return "assets/color/handoff.json"
