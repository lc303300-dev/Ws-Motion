# -*- coding: utf-8 -*-
"""pagespec.py — 生成 `pages.spec.json`（蓝图 §5.2 外置几何真值）。

MOTION.md 只写人可读决策，坐标大表一律外置到本文件，用「路径 + sha256」引用。

## 每个 block 的字段与来源标签

| 字段 | 来源 | 标签 |
|---|---|---|
| `text` | `.ai` story.text | observed |
| `lines[].x / baseline` | `.ai` lines[].x/y + frame matrix | observed |
| `lines[].positions[]` | `.ai` lines[].positions | observed |
| `size_px` | `.ai` chars[].size × scale | observed |
| `hscale / vscale` | `.ai` chars[] | observed |
| `font` | `.ai` chars[].font | observed |
| `weight` | `.ai` 名义名解析（PDF 嵌入名退化） | **inferred** |
| `fill.kind / fill.rgb` | full.png vs bg.png 实测 | observed |
| `ink`（墨迹 bbox） | full.png vs bg.png 实测 | observed |
| `mask` / `mask_box` | 实测硬 alpha 裁切 | observed |

## 关键：字号恒等于设计字号，hscale 只压字形

历史 bug：`size × hscale` 被当成 font-size 用，字宽对了但**字高多 40%**。
正确做法是 `font-size = size`，`transform: scale(hscale, vscale)` 单独压字形。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

import numpy as np

from . import geometry, pixels, vfont


def _hash_json(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def build_page(page_no, data, plan, frame, full_png, bg_png, assets_dir,
               doc=None, page=None, offset=None):
    """算出一页的全部 block 规格 + 需要的切图素材。"""
    from PIL import Image

    ab, stories = geometry.page_stories(data, page_no, offset)

    # offset 模式：story 坐标是 PGF 全局系，ruler 取 -offset 才能折算成 PDF 页坐标
    if offset:
        ruler = (-float(offset[0]), -float(offset[1]))
    else:
        ruler = geometry.ruler_of(ab)
    F = np.asarray(Image.open(full_png).convert("RGB")).astype(np.int16)
    B = np.asarray(Image.open(bg_png).convert("RGB")).astype(np.int16)
    isc = frame.isc
    r2c = frame.r2c
    os.makedirs(assets_dir, exist_ok=True)

    blocks, skipped = [], []
    for bi, s in enumerate(stories):
        c0 = s["chars"][0] if s.get("chars") else {}
        fam = c0.get("font")
        if fam not in plan:
            skipped.append({"i": bi, "why": "no-font", "font": fam,
                            "text": str(s.get("text", ""))[:24]})
            continue
        text = str(s.get("text", "")).replace("\r", "\n")
        lines = text.split("\n")
        while lines and lines[-1] == "":
            lines.pop()
        if not lines:
            skipped.append({"i": bi, "why": "empty-text"})
            continue

        size_pt = c0.get("size", 32) or 32
        bb = geometry.story_bbox_pt(s, ruler, size_pt, top_at_baseline=True)
        if not bb:
            skipped.append({"i": bi, "why": "no-bbox", "text": text[:24]})
            continue
        pad = 10
        box = (max(0, int(round(bb[0] * isc)) - pad),
               max(0, int(round(bb[1] * isc)) - pad),
               min(F.shape[1], int(round(bb[2] * isc)) + pad),
               min(F.shape[0], int(round(bb[3] * isc)) + pad))
        if box[2] <= box[0] or box[3] <= box[1]:
            skipped.append({"i": bi, "why": "empty-box", "text": text[:24]})
            continue

        # ---- 颜色：实测优先
        rec = (0.42, 0.0, 0.0)
        fill = c0.get("fill")
        if isinstance(fill, dict) and fill.get("space") == "rgb":
            rec = tuple(fill["values"][:3])
        is_image_fill = fill is None
        kind, rgb = pixels.decide_fill(F, B, box, rec)
        if kind == "none":
            skipped.append({"i": bi, "why": "no-glyph-pixels", "text": text[:24]})
            continue

        fill_spec = {"kind": kind, "rgb": rgb,
                     "recorded": "rgb(%d,%d,%d)" % tuple(round(c * 255) for c in rec),
                     "provenance": "observed"}

        # ---- 字形蒙版（扫光用）
        mfn = "hl_p%02d_b%02d.png" % (page_no, bi)
        mbox = pixels.cut_mask(F, B, box, os.path.join(assets_dir, mfn))
        mask = None
        if mbox:
            mask = {
                "file": "assets/" + mfn,
                "box": [round(v / r2c, 2) for v in mbox],   # render -> canvas
                "provenance": "observed",
            }
        else:
            mfn = None

        # ---- 墨迹 bbox（canvas 空间）
        m = pixels.glyph_mask(F, B, box)
        ib = pixels.ink_bbox(m)
        ink = None
        if ib:
            ink = [round((box[0] + ib[0]) / r2c, 2), round((box[1] + ib[1]) / r2c, 2),
                   round((box[0] + ib[2]) / r2c, 2), round((box[1] + ib[3]) / r2c, 2)]

        # ---- 纹理填充（image-fill 或实测判为 texture）
        tex = None
        if is_image_fill and doc is not None and page is not None:
            tex = _embedded_texture(doc, page, s, ruler, assets_dir, page_no, bi,
                                    frame)
            if tex:
                fill_spec["kind"] = "image-fill"
        if tex is None and kind == "texture":
            fn = "tex_p%02d_b%02d.png" % (page_no, bi)
            got = pixels.cut_texture(F, B, box, os.path.join(assets_dir, fn))
            if got is None:
                fill_spec["kind"] = "solid"
            else:
                tex = {"file": "assets/" + fn,
                       "box": [round(v / r2c, 2) for v in got],
                       "provenance": "observed"}

        # ---- 逐行、逐字
        line_starts, acc = [], 0
        for l in lines:
            line_starts.append(acc)
            acc += len(l) + 1

        runs = s.get("chars", [])
        ai_lines = s.get("lines", [])
        fm = s["frames"][0]["matrix"]
        out_lines = []
        for li, ln in enumerate(ai_lines):
            if li >= len(lines):
                break
            txt = lines[li]
            positions = ln.get("positions", [])
            base_off = line_starts[li] if li < len(line_starts) else 0
            glyphs = []
            for gi, ch in enumerate(txt):
                if gi >= len(positions):
                    continue
                off = base_off + gi
                run = None
                for r in runs:
                    if r["start"] <= off < r["start"] + r["len"]:
                        run = r
                        break
                if run is None:
                    run = runs[0] if runs else {}
                rf = run.get("font") or fam
                if rf not in plan:
                    rf = fam
                fplan = plan[rf]
                rsize = run.get("size") or size_pt
                rh = run.get("horizontalScale") or 1
                rv = run.get("verticalScale") or 1
                glyphs.append({
                    "ch": ch,
                    "x": round((ln["x"] + positions[gi] + fm[4] - ruler[0]) * frame.scale, 2),
                    "size_px": round(rsize * frame.scale, 3),
                    "font": rf,
                    "hscale": round(rh, 6),
                    "vscale": round(rv, 6),
                })
            out_lines.append({
                "text": txt,
                "baseline": round((ln["y"] + fm[5] - ruler[1]) * frame.scale, 2),
                "x": round((ln["x"] + fm[4] - ruler[0]) * frame.scale, 2),
                "glyphs": glyphs,
            })

        if not any(l["glyphs"] for l in out_lines):
            skipped.append({"i": bi, "why": "no-glyphs", "text": text[:24]})
            continue

        blocks.append({
            "id": "b%02d" % bi,
            "index": bi,
            "text": text,
            "lines": out_lines,
            "size_pt": size_pt,
            "size_px": round(size_pt * frame.scale, 3),
            "font": fam,
            "weight": plan[fam]["targetCss"],
            "weightName": plan[fam]["targetName"],
            "weightProvenance": plan[fam]["provenance"],
            "fill": fill_spec,
            "texture": tex,
            "mask": mask,
            "ink": ink,
            "provenance": {
                "geometry": "observed",
                "fill": "observed",
                "weight": plan[fam]["provenance"],
            },
        })

    spec = {
        "schema": 1,
        "page": page_no,
        "artboard": {"index": ab["i"], "rulerOrigin": list(ruler),
                     "width": frame.w_pt, "height": frame.h_pt},
        "frame": frame.as_dict(),
        "blocks": blocks,
        "skipped": skipped,
    }
    spec["sha256"] = _hash_json(spec)
    return spec


def _embedded_texture(doc, page, story, ruler, assets_dir, page_no, bi, frame):
    """image-filled 标题：把设计者真正用的那张图取出来。

    金色标题其实是「字形裁切 + 内嵌金箔图」。直接采扁平化页面会把背后
    红色舞台混进去，把标题洗灰；用内嵌图才保住金箔的明暗走向。
    """
    infos = page.get_image_info(xrefs=True)
    fm = story["frames"][0]["matrix"]
    l0 = story["lines"][0]
    x0 = (l0["x"] + fm[4] - ruler[0]) * frame.scale
    y0 = (l0["y"] + fm[5] - ruler[1]) * frame.scale
    best = None
    for im in infos:
        ib = [v * frame.scale for v in im["bbox"]]
        area = (ib[2] - ib[0]) * (ib[3] - ib[1])
        if area > frame.canvas_w * frame.canvas_h * 0.6:
            continue
        if ib[0] - 20 <= x0 <= ib[2] + 20 and ib[1] - 80 <= y0 <= ib[3] + 80:
            if best is None or area < best[1]:
                best = (im, area, ib)
    if not best:
        return None
    im, _area, ib = best
    info = doc.extract_image(im["xref"])
    fn = "img_p%02d_b%02d.%s" % (page_no, bi, info["ext"])
    with open(os.path.join(assets_dir, fn), "wb") as fh:
        fh.write(info["image"])
    return {"file": "assets/" + fn,
            "box": [round(v, 2) for v in ib],
            "kind": "embedded",
            "provenance": "observed"}


def save(spec, out_path):
    json.dump(spec, open(out_path, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    return spec["sha256"]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(__doc__)
