"""Safe contiguous precomposition restructuring and timeline localization for AE export."""

from __future__ import annotations

import re
from dataclasses import dataclass

from motionforge.schema.project import Composition, Keys, Layer, Project, Transform

SPLIT_PREFIX = re.compile(r"^\s*([^｜|]+?)\s*[｜|]\s*(.+)$")
NUM_PREFIX = re.compile(r"^(\d+)(?:\s*(.+))?$")
SEQ_ID = re.compile(r"^(.*?)(?:[-_]\d+)+$")
GLYPH_NAME = re.compile(r"^(.*?)第\s*\d+\s*[行页字].*$")
SAFE_CID = re.compile(r"[^\w\u4e00-\u9fff-]+")


@dataclass(frozen=True)
class CompInfo:
    label: str
    folder: str
    kind: str  # "master" | "scene" | "component"


def _clean_label(name: str, prefixes: tuple[str, ...]) -> str:
    text = name.strip()
    match = SPLIT_PREFIX.match(text)
    if match:
        head, tail = match.group(1).strip(), match.group(2).strip()
        if tail and any(head == p or head.startswith(p) or p in head for p in prefixes):
            return tail
    return text


def _unique_cid(base: str, used: set[str]) -> str:
    slug = SAFE_CID.sub("_", base).strip("_") or "comp"
    candidate = slug
    index = 2
    while candidate in used:
        candidate = f"{slug}_{index}"
        index += 1
    used.add(candidate)
    return candidate


def _shift_keys(value, offset: float):
    if not isinstance(value, Keys) or offset == 0:
        return value
    shifted = []
    last_t = -1.0
    for key in value.k:
        t = max(0.0, round(key.t - offset, 9))
        if t <= last_t:
            t = round(last_t + 1e-6, 9)
        last_t = t
        shifted.append(key.model_copy(update={"t": t}))
    return value.model_copy(update={"k": shifted})


def _key_times(layer: Layer) -> list[float]:
    times: list[float] = []
    xf = layer.transform
    for field in (xf.x, xf.y, xf.scale, xf.rotation, xf.opacity, xf.skew):
        if isinstance(field, Keys):
            times.extend(k.t for k in field.k)
    if layer.trim:
        for field in (layer.trim.start, layer.trim.end, layer.trim.offset):
            if isinstance(field, Keys):
                times.extend(k.t for k in field.k)
    if layer.shimmer and isinstance(layer.shimmer.progress, Keys):
        times.extend(k.t for k in layer.shimmer.progress.k)
    return times


def _shift_layer(layer: Layer, offset: float, parent_duration: float, child_duration: float,
                 strip_prefixes: tuple[str, ...]) -> Layer:
    xf = layer.transform
    if offset:
        xf = xf.model_copy(update={
            "x": _shift_keys(xf.x, offset),
            "y": _shift_keys(xf.y, offset),
            "scale": _shift_keys(xf.scale, offset),
            "rotation": _shift_keys(xf.rotation, offset),
            "opacity": _shift_keys(xf.opacity, offset),
            "skew": _shift_keys(xf.skew, offset),
        })
    trim = layer.trim
    if offset and trim:
        trim = trim.model_copy(update={
            "start": _shift_keys(trim.start, offset),
            "end": _shift_keys(trim.end, offset),
            "offset": _shift_keys(trim.offset, offset),
        })
    shimmer = layer.shimmer
    if offset and shimmer:
        shimmer = shimmer.model_copy(update={"progress": _shift_keys(shimmer.progress, offset)})
    start = max(0.0, round(layer.start - offset, 9))
    eff_out = layer.out if layer.out is not None else parent_duration
    out_val = max(start + 1e-6, round(eff_out - offset, 9))
    out = None if abs(out_val - child_duration) < 1e-6 else min(child_duration, out_val)
    clean_name = _clean_label(layer.name or layer.id, strip_prefixes) if strip_prefixes else (layer.name or layer.id)
    return layer.model_copy(update={
        "name": clean_name,
        "start": start,
        "out": out,
        "transform": xf,
        "trim": trim,
        "shimmer": shimmer,
    })


def _parent_components(layers: list[Layer]) -> list[int]:
    """Return connected component index per layer under parent links."""
    id_to_idx = {layer.id: i for i, layer in enumerate(layers)}
    parent = list(range(len(layers)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, layer in enumerate(layers):
        if layer.parent and layer.parent in id_to_idx:
            ra, rb = find(i), find(id_to_idx[layer.parent])
            if ra != rb:
                parent[rb] = ra
    return [find(i) for i in range(len(layers))]


def _parse_group_path(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    parts = [p.strip() for p in raw.split("/") if p.strip()]
    return tuple(parts[:2])


def _scene_tag(layer: Layer) -> tuple[str, str, str] | None:
    """Return (merge_key, display_prefix, sub_tag) from layer name prefix."""
    match = SPLIT_PREFIX.match(layer.name or "")
    if not match:
        return None
    prefix = match.group(1).strip()
    num = NUM_PREFIX.match(prefix)
    if num:
        code = num.group(1).zfill(2)
        title = (num.group(2) or "").strip()
        return f"num:{code}", code, title
    return f"tag:{prefix}", prefix, ""


def _component_label(layers: list[Layer], fallback: str) -> str:
    names = []
    for layer in layers:
        m = SPLIT_PREFIX.match(layer.name or "")
        names.append(m.group(2).strip() if m else (layer.name or layer.id))
    # Single-char sequence like 只 / 此 / 一 / 府
    if all(len(n) == 1 for n in names) and 2 <= len(names) <= 8:
        return "".join(names) + "文字组"
    stems = [GLYPH_NAME.match(n).group(1).strip(" ｜|，,·") for n in names if GLYPH_NAME.match(n)]
    if len(stems) == len(names) and len(set(stems)) == 1 and stems[0]:
        return stems[0] + "文字组"
    return fallback


def _detect_subclusters(layers: list[Layer]) -> list[str | None]:
    """Identify contiguous dense component clusters (glyph runs, live clip runs) within a scene."""
    n = len(layers)
    sub: list[str | None] = [None] * n
    # 1) Contiguous layers sharing a distinct sub-prefix within the same scene number (e.g. "05 实景" inside "05 府系进化")
    prefixes = []
    codes = set()
    for layer in layers:
        m = SPLIT_PREFIX.match(layer.name or "")
        p = m.group(1).strip() if m else ""
        prefixes.append(p)
        nm = NUM_PREFIX.match(p) if p else None
        if nm:
            codes.add(nm.group(1).zfill(2))
    dominant = max(set(prefixes), key=prefixes.count) if prefixes else ""
    if len(codes) <= 1:
        i = 0
        while i < n:
            p = prefixes[i]
            j = i + 1
            while j < n and prefixes[j] == p:
                j += 1
            if p and p != dominant and (j - i) >= 3:
                num = NUM_PREFIX.match(p)
                label = ((num.group(2) or p) if num else p) + "序列"
                for k in range(i, j):
                    sub[k] = label
            i = j

    # 2) Contiguous sequential-ID fragments (e.g. home-glyph-1-01 .. 3-04, end-white-right-1 .. 4)
    stems: list[str | None] = []
    for layer in layers:
        m = SEQ_ID.match(layer.id)
        if not m:
            stems.append(None)
            continue
        stem = m.group(1)
        # Collapse multi-part trailing numbers like home-glyph-1-01 -> home-glyph
        m2 = SEQ_ID.match(stem)
        stems.append(m2.group(1) if m2 else stem)

    i = 0
    while i < n:
        s = stems[i]
        j = i + 1
        while j < n and stems[j] == s:
            j += 1
        if s and (j - i) >= 4 and all(sub[k] is None for k in range(i, j)):
            label = _component_label(layers[i:j], f"{s}组")
            for k in range(i, j):
                sub[k] = label
        i = j
    return sub


def _infer_groups(layers: list[Layer]) -> list[tuple[str, ...]]:
    """Infer scene and component groups for legacy flat multi-shot timelines without altering Z-order."""
    n = len(layers)
    tags = [_scene_tag(layer) for layer in layers]
    if sum(1 for t in tags if t is not None) < max(4, n // 2):
        # Not prefix-structured; try pure sequential component clustering
        subs = _detect_subclusters(layers)
        return [(s,) if s else () for s in subs]

    # Split a tag if it has a huge Z-order gap (> 12 layers) so wrapper tags never swallow the comp
    spans: dict[str, list[int]] = {}
    for idx, tag in enumerate(tags):
        if tag is not None:
            spans.setdefault(tag[0], []).append(idx)

    run_tags: list[tuple[str, str, str] | None] = [None] * n
    for key, indices in spans.items():
        seg_id = 0
        prev = indices[0]
        for idx in indices:
            if idx - prev > 12:
                seg_id += 1
            t = tags[idx]
            run_tags[idx] = (f"{key}#{seg_id}", t[1], t[2])
            prev = idx

    # Compute contiguous interval [first, last] per run_tag and merge overlapping intervals
    intervals: dict[str, list[int]] = {}
    for idx, rt in enumerate(run_tags):
        if rt is not None:
            if rt[0] not in intervals:
                intervals[rt[0]] = [idx, idx]
            else:
                intervals[rt[0]][1] = idx

    ordered = sorted(intervals.items(), key=lambda kv: (kv[1][0], kv[1][1]))
    merged_groups: list[tuple[int, int, list[str]]] = []
    for rkey, (lo, hi) in ordered:
        if (hi - lo + 1) >= int(n * 0.85) and len(ordered) > 1:
            # Skip merging a mega-span tag
            merged_groups.append((lo, hi, [rkey]))
            continue
        if merged_groups and lo <= merged_groups[-1][1] and (merged_groups[-1][1] - merged_groups[-1][0] + 1) < int(n * 0.85):
            plo, phi, pkeys = merged_groups[-1]
            merged_groups[-1] = (plo, max(phi, hi), [*pkeys, rkey])
        else:
            merged_groups.append((lo, hi, [rkey]))

    # Map each run_tag -> readable scene name
    rkey_to_scene: dict[str, str] = {}
    for lo, hi, rkeys in merged_groups:
        rkey_set = set(rkeys)
        codes: list[str] = []
        titles: list[str] = []
        for idx in range(lo, hi + 1):
            rt = run_tags[idx]
            if rt and rt[0] in rkey_set:
                if rt[1] not in codes:
                    codes.append(rt[1])
                if rt[2] and rt[2] not in titles:
                    titles.append(rt[2])
        if all(c.isdigit() for c in codes) and len(codes) > 1:
            code_part = f"{codes[0]}-{codes[-1]}"
            scene_name = f"{code_part}_{'_'.join(titles[:3])}" if titles else code_part
        elif codes:
            # Single scene code (e.g. "05" with ["府系进化", "实景"]): pick first title
            scene_name = f"{codes[0]}_{titles[0]}" if titles else codes[0]
        else:
            scene_name = "场景"
        for rk in rkeys:
            rkey_to_scene[rk] = scene_name

    # Assign level-1 scene name to each layer
    scene_paths: list[str | None] = [
        rkey_to_scene[run_tags[i][0]] if run_tags[i] is not None else None for i in range(n)
    ]

    # Within each contiguous scene run, detect component subclusters
    result: list[tuple[str, ...]] = [() for _ in range(n)]
    i = 0
    while i < n:
        sc = scene_paths[i]
        j = i + 1
        while j < n and scene_paths[j] == sc:
            j += 1
        if sc is not None and (j - i) >= 2:
            subs = _detect_subclusters(layers[i:j])
            for k in range(i, j):
                result[k] = (sc, subs[k - i]) if subs[k - i] else (sc,)
        elif sc is not None:
            for k in range(i, j):
                result[k] = (sc,)
        i = j
    return result


def _enforce_parent_closure(layers: list[Layer], paths: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    """Ensure parent-linked chains stay in the same group."""
    comps = _parent_components(layers)
    by_comp: dict[int, list[int]] = {}
    for idx, cid in enumerate(comps):
        by_comp.setdefault(cid, []).append(idx)
    fixed = list(paths)
    for indices in by_comp.values():
        if len(indices) <= 1:
            continue
        distinct = {fixed[i] for i in indices}
        if len(distinct) > 1:
            # Pick shallowest common prefix or non-empty majority
            non_empty = [fixed[i] for i in indices if fixed[i]]
            chosen = non_empty[0] if len(set(non_empty)) == 1 else ()
            for i in indices:
                fixed[i] = chosen
    return fixed


def _extract_level(
    layers: list[Layer],
    paths: list[tuple[str, ...]],
    parent_cid: str,
    parent_duration: float,
    parent_width: int,
    parent_height: int,
    used_cids: set[str],
    compositions: dict[str, Composition],
    comp_meta: dict[str, CompInfo],
    start_offsets: dict[tuple[str, str], float],
    report: list[str],
    strip_prefixes: tuple[str, ...],
    depth: int,
) -> list[Layer]:
    paths = _enforce_parent_closure(layers, paths)
    # Count how many contiguous runs each top-level group has
    runs: list[tuple[str | None, int, int]] = []
    i = 0
    while i < len(layers):
        top = paths[i][0] if paths[i] else None
        j = i + 1
        while j < len(layers) and (paths[j][0] if paths[j] else None) == top:
            j += 1
        runs.append((top, i, j))
        i = j

    run_counts: dict[str, int] = {}
    for top, lo, hi in runs:
        if top is not None and (hi - lo) >= 2:
            run_counts[top] = run_counts.get(top, 0) + 1

    seen_run: dict[str, int] = {}
    used_layer_ids = {l.id for l in layers}
    new_layers: list[Layer] = []
    for top, lo, hi in runs:
        slice_layers = layers[lo:hi]
        slice_paths = paths[lo:hi]
        # Keep singletons inline to avoid useless 1-layer precomps
        if top is None or len(slice_layers) < 2:
            new_layers.extend(slice_layers)
            continue

        seen_run[top] = seen_run.get(top, 0) + 1
        label = top if run_counts[top] == 1 else f"{top}_{seen_run[top]}"
        cid = _unique_cid(label, used_cids)

        # Determine local time bounds (include keyframes so shifted keys stay >= 0)
        all_times: list[float] = []
        in_times: list[float] = []
        out_times: list[float] = []
        for lyr in slice_layers:
            in_times.append(lyr.start)
            eff_out = lyr.out if lyr.out is not None else parent_duration
            out_times.append(eff_out)
            all_times.append(lyr.start)
            all_times.append(eff_out)
            all_times.extend(_key_times(lyr))

        min_t = max(0.0, min(all_times))
        max_t = max(all_times)
        clip_in = max(min_t, min(in_times))
        clip_out = min(parent_duration, max(out_times))
        if clip_out <= clip_in:
            new_layers.extend(slice_layers)
            continue
        sub_duration = max(1e-3, round(max_t - min_t, 9))

        # Prefixes to strip from child layer names
        code_hint = top.split("_", 1)[0]
        child_strips = tuple(dict.fromkeys([*strip_prefixes, top, code_hint, *([top.split("_", 1)[1]] if "_" in top else [])]))
        shifted_layers = [_shift_layer(lyr, min_t, parent_duration, sub_duration, child_strips) for lyr in slice_layers]
        deeper_paths = [p[1:] for p in slice_paths]
        final_sub_layers = _extract_level(
            shifted_layers,
            deeper_paths,
            cid,
            sub_duration,
            parent_width,
            parent_height,
            used_cids,
            compositions,
            comp_meta,
            start_offsets,
            report,
            child_strips,
            depth + 1,
        )

        compositions[cid] = Composition(width=parent_width, height=parent_height, duration=sub_duration, layers=final_sub_layers)
        kind = "scene" if depth == 0 else "component"
        folder = "scenes" if depth == 0 else "components"
        comp_meta[cid] = CompInfo(label=label, folder=folder, kind=kind)

        precomp_id = f"comp-{cid}"
        while precomp_id in used_layer_ids:
            precomp_id += "_"
        used_layer_ids.add(precomp_id)

        start_offsets[(parent_cid, precomp_id)] = min_t
        new_layers.append(Layer(
            id=precomp_id,
            name=label,
            type="precomp",
            compId=cid,
            collapse=True,
            **{"in": clip_in},
            out=None if abs(clip_out - parent_duration) < 1e-6 else clip_out,
            mediaStart=max(0.0, round(clip_in - min_t, 9)),
            transform=Transform(),
        ))
        report.append(f"Precomp [{folder}] '{label}': {len(slice_layers)} layers -> {sub_duration:.2f}s (at {clip_in:.2f}s..{clip_out:.2f}s)")

    return new_layers


def restructure_for_ae(project: Project) -> tuple[Project, dict[str, CompInfo], dict[tuple[str, str], float], list[str]]:
    """Build an AE-friendly multi-precomp view of project without changing rendered pixels."""
    compositions = dict(project.compositions)
    used_cids = set(compositions.keys())
    comp_meta: dict[str, CompInfo] = {
        cid: CompInfo(label=cid, folder="components", kind="component") for cid in compositions if cid != "main"
    }
    start_offsets: dict[tuple[str, str], float] = {}
    report: list[str] = []

    main = compositions["main"]
    has_explicit_precomp = any(l.type == "precomp" and l.enabled and l.aeFallback is None for l in main.layers)
    has_explicit_groups = any(l.group for l in main.layers)

    if has_explicit_groups:
        paths = [_parse_group_path(l.group) for l in main.layers]
    elif not has_explicit_precomp and len(main.layers) >= 6:
        paths = _infer_groups(main.layers)
    else:
        paths = [() for _ in main.layers]

    if any(paths):
        new_main_layers = _extract_level(
            main.layers,
            paths,
            "main",
            main.duration,
            main.width,
            main.height,
            used_cids,
            compositions,
            comp_meta,
            start_offsets,
            report,
            (),
            depth=0,
        )
        compositions["main"] = main.model_copy(update={"layers": new_main_layers})

    restructured = project.model_copy(update={"compositions": compositions})
    return restructured, comp_meta, start_offsets, report
