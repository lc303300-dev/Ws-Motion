# -*- coding: utf-8 -*-
"""bgclean.py — A0 (BG_CLEAN) 背景干净度前置门禁（蓝图 v4.3 增量 1）。

## 为什么必须有这条（把"肉眼看一眼 bg.png"机械化）

历史验收等整本跑完才发现「字没抹掉、DOM 文字压上去变双影」，
返工成本按整本轮次计。本闸门在**每页产出 bg.png 之后立刻**执行，
不通过直接阻断下游构建。

## 判据必须**双边**（单边一定会写反，这是踩过的坑）

记 `erased = |full − bg| > DIFF_STRONG`（= 该像素被**真实**抹掉了）：

| 状态 | full.png | bg.png | `erased` |
|---|---|---|---|
| **抹干净**（正确） | 有字 | 没字 | 文字区内**高** |
| **没抹掉**（p03 那种） | 有字 | 还有字 | 文字区内**≈ 0** |
| 背景无损（正确） | 一样 | 一样 | 块外 **0** |
| 误擦背景（错） | 有图案 | 被擦掉 | 块外**高** |

所以：

* **块内漏抹 BG_REDACT_MISS**：文字块 bbox 内 `erased / bbox_area` **低于下限**
  → 说明根本没抹掉。**不能用"超上限"判**——那会把抹干净的页全拦死、
  反而放 p03 过去（判据写反的典型后果）。
* **块外误抹 BG_OVER_ERASE**：所有文字块外扩安全边距以外，
  `erased` 占比 **超过上限** → 说明误擦了背景图案。

## 双阈值：本门禁最关键的一处修正

`bg.png` 是 PyMuPDF 直接渲染的，浏览器渲染的 `full.png` 与它**抗锯齿不同**，
照片高对比边缘（红色灯光、树影轮廓、金属反光）会稳定产生 10–30 的差值。
第一版用 `> 10` 单阈值，p04/p05/p06 稳定误报 `BG_OVER_ERASE`
（4.58% / 0.86% / 0.46%）；可视化确认红点全落在照片边缘，**并没有真被擦掉**。

实测差值分布是**双峰**的（p04/p05/p06 共 22 Mpx 统计）：

    抗锯齿残差峰： p50 0–1，p90 2–9
    真抹除峰：     p99 224–243，p99.9 230–255

所以用两个阈值各管一件事：

    DIFF_WEAK   = 10    用于**块内漏抹**（宁松：抹了但残差小不能判成没抹）
    DIFF_STRONG = 90    用于**块外误抹**（宁严：只抓真被擦掉的大差值）

实测效果：p04/p05/p06 块外误抹率 4.58%/0.86%/0.46% → **0.00%**；
p01/p02/p07–p10 仍 0.00%；p03 块内漏抹仍准确抓出（2.06%）。

## 合法差异区（不算误抹）

`image-filled text`（标题其实是内嵌图 + 字形裁切）在抹除时会
**注释掉整张纹理图**（历史 p02 的 `Im1`/`Im7`），那块区域必然产生
大面积 `erased`。这些区域按「该块 texture box」并入白名单，不参与
误抹统计。

## 阈值（本机 10 页 47 块实测分布定标，不是拍的）

实测「块内抹除率」：

    正常块  min 12.23%  p10 17.41%  中位 25.27%  max 39.26%
    p03 b01  2.06%   <-- 唯一离群（标题没抹掉）

所以下限取 **6%**（约为正常最低值 12.23% 的一半，留足余量又不漏
p03 这种 2% 的）：

    MIN_ERASE_RATIO_IN_BLOCK = 0.06   块内至少 6% 像素被抹掉
    MAX_ERASE_RATIO_OUTSIDE  = 0.002  块外至多 0.2% 像素被抹掉
    SAFE_MARGIN_PX           = 6      块外扩安全边距（canvas px）

注意：1% 的下限**拦不住 p03**（2.06% > 1%），第一版就是栽在这里。
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

MIN_ERASE_RATIO_IN_BLOCK = 0.06      # 实测正常块最低 12.23%，取一半作下限
MAX_ERASE_RATIO_OUTSIDE = 0.002
SAFE_MARGIN_PX = 6
DIFF_WEAK = 10       # 块内漏抹判定（宁松：抗锯齿残差可能压过真抹除）
DIFF_STRONG = 90     # 块外误抹判定（宁严：只抓真被擦掉的大差值）
DIFF_THRESH = DIFF_WEAK   # 向后兼容旧调用


def _load_rgb(path, size=None):
    from PIL import Image
    im = Image.open(path).convert("RGB")
    if size and im.size != size:
        im = im.resize(size, Image.LANCZOS)
    return np.asarray(im).astype(np.int16)


def check(page_no, stories, ruler, frame, full_png, bg_png,
          texture_boxes=None, min_in=MIN_ERASE_RATIO_IN_BLOCK,
          max_out=MAX_ERASE_RATIO_OUTSIDE, margin=SAFE_MARGIN_PX,
          quiet=False):
    """返回 dict{status, violations[], stats{}}。

    stories / ruler 来自 `.ai`（`observed` 真值），frame 提供 pt→render 换算。
    texture_boxes: [(x0,y0,x1,y1) canvas 坐标]，image-filled 块的合法抹除区。
    """
    if not (os.path.exists(full_png) and os.path.exists(bg_png)):
        return {"status": "FAIL",
                "violations": [{"code": "BG_MISSING", "detail": "缺 full.png/bg.png"}],
                "stats": {}}

    F = _load_rgb(full_png)
    B = _load_rgb(bg_png)
    if F.shape != B.shape:
        return {"status": "FAIL",
                "violations": [{"code": "BG_SIZE_MISMATCH",
                                "detail": "%s vs %s" % (F.shape, B.shape)}],
                "stats": {}}
    H, W = F.shape[:2]
    d = np.abs(F - B).max(axis=2)
    # 双阈值：块内用 WEAK（宁松），块外用 STRONG（宁严，只抓真被擦掉的）
    erased_in = (d > DIFF_WEAK)
    erased_out = (d > DIFF_STRONG)

    # ---- 文字块 bbox（pt -> render）
    from . import geometry
    isc = frame.isc
    blocks = []
    for i, s in enumerate(stories):
        c0 = s["chars"][0] if s.get("chars") else {}
        size = c0.get("size", 32) or 32
        bb = geometry.story_bbox_pt(s, ruler, size)
        if not bb:
            continue
        x0 = max(0, int(round(bb[0] * isc)))
        y0 = max(0, int(round(bb[1] * isc)))
        x1 = min(W, int(round(bb[2] * isc)))
        y1 = min(H, int(round(bb[3] * isc)))
        if x1 <= x0 or y1 <= y0:
            continue
        blocks.append({"i": i, "id": "b%02d" % i, "box": (x0, y0, x1, y1),
                       "text": str(s.get("text", ""))[:28].replace("\n", "\\n")})

    if not blocks:
        return {"status": "PASS", "violations": [],
                "stats": {"note": "该页无文字块", "blocks": 0}}

    # ---- 块内：漏抹检测
    violations = []
    per_block = []
    for b in blocks:
        x0, y0, x1, y1 = b["box"]
        area = (x1 - x0) * (y1 - y0)
        n = int(erased_in[y0:y1, x0:x1].sum())
        ratio = n / area if area else 0.0
        b["erased_px"] = n
        b["bbox_area"] = area
        b["ratio"] = round(ratio, 6)
        per_block.append(b)
        if ratio < min_in:
            violations.append({
                "code": "BG_REDACT_MISS",
                "blockId": b["id"],
                "text": b["text"],
                "detail": "块内仅 %.4f%% 像素被抹掉（下限 %.2f%%）→ 该块文字仍在 bg.png 里，"
                          "会与 DOM 文字叠成双影" % (ratio * 100, min_in * 100),
                "bbox_canvas": [round(v / isc, 1) for v in b["box"]],
                "erased_px": n, "bbox_area": area,
            })

    # ---- 块外：误抹检测
    allowed = np.zeros((H, W), bool)
    m = int(margin * isc)
    for b in blocks:
        x0, y0, x1, y1 = b["box"]
        allowed[max(0, y0 - m):min(H, y1 + m), max(0, x0 - m):min(W, x1 + m)] = True
    for tb in (texture_boxes or []):
        x0, y0, x1, y1 = [int(round(v * isc)) for v in tb]
        allowed[max(0, y0 - m):min(H, y1 + m), max(0, x0 - m):min(W, x1 + m)] = True

    outside = ~allowed
    out_total = int(outside.sum())
    out_erased = int((erased_out & outside).sum())
    out_ratio = out_erased / out_total if out_total else 0.0
    if out_ratio > max_out:
        violations.append({
            "code": "BG_OVER_ERASE",
            "detail": "文字块外有 %.4f%% 像素被抹掉（上限 %.2f%%，阈值 >%d）→ 误擦了背景图案"
                      % (out_ratio * 100, max_out * 100, DIFF_STRONG),
            "outside_px": out_total, "erased_px": out_erased,
        })

    stats = {
        "page": page_no,
        "renderSize": [W, H],
        "blocks": len(blocks),
        "minInRatio": min_in, "maxOutRatio": max_out, "marginCanvasPx": margin,
        "inBlockRatios": [{"id": b["id"], "ratio": b["ratio"],
                           "erased_px": b["erased_px"]} for b in per_block],
        "outside": {"total": out_total, "erased": out_erased,
                    "ratio": round(out_ratio, 6)},
    }
    if not quiet:
        worst = min(per_block, key=lambda b: b["ratio"])
        print("    A0 背景干净度：块内最低 %.4f%%（%s），块外抹除 %.4f%%"
              % (worst["ratio"] * 100, worst["id"], out_ratio * 100))
    return {"status": "PASS" if not violations else "FAIL",
            "violations": violations, "stats": stats}


def texture_boxes_from_spec(spec):
    """从 pages.spec.json 抽出 image-filled 块的合法抹除区（canvas 坐标）。"""
    out = []
    for b in spec.get("blocks", []):
        tex = b.get("texture")
        if tex and tex.get("box"):
            out.append(tuple(tex["box"]))
    return out


def main(argv=None):
    argv = argv or sys.argv[1:]
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
