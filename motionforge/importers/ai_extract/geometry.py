# -*- coding: utf-8 -*-
"""geometry.py — `.ai` 的版面真值（蓝图 §5.1 `observed` 字段的来源）。

## 为什么几何一律取 `.ai` 而不是 PDF

同一段文字，PDF 会给两个互相矛盾的尺寸（`rawdict` 76.231pt vs `texttrace`
64.569pt），而 `.ai` 的 story 模型是设计者实际排版用的那一套：

* `size` 就是 em（**不是** `size × hscale`，那是历史踩过的 40% 字高错误）；
* `hscale / vscale` 只作用于字形本身（CSS `transform: scale(ax, ay)`）；
* 逐字 x 偏移在 `lines[i].positions[]` 里，行尾还有一个收尾偏移。

## 三个换算系数（历史 bug 源头，必须分开）

    isc = 渲染宽 / W_PT        pt   -> render px（切像素数组用）
    r2c = 渲染宽 / CANVAS_W    render px -> canvas px（写 CSS 用）
    SCALE = CANVAS_W / W_PT    pt   -> canvas px（写 CSS 用）

历史 `build_pages.py:209` 注释里已点名：拿 `isc` 换算 canvas 坐标会让框缩小
11%、整体偏上偏左，静态验收照样 PASS（文字走另一条正确路径），但**扫光蒙版错位**。
本模块把三者做成显式函数，禁止调用方自己除。
"""
from __future__ import annotations

import os
import sys

# 薛总那套 deck 的画板尺寸（pt）。多画板/异形画板由 artboard_of() 动态取。
DEFAULT_W_PT = 1700.7900390625
DEFAULT_H_PT = 850.3939819335938

# Chromium 的 glyph box 在 line-height 里的居中与 PDF 基线模型有恒定差；
# 8 个画板实测都指向 -1px（p07 全页 dy 扫描：-1 -> 4.51，0 -> 5.20）。
BASELINE_NUDGE_PX = -1.0


class Frame:
    """一次任务的坐标换算上下文。"""

    def __init__(self, w_pt, h_pt, canvas_w, canvas_h, render_w):
        self.w_pt = float(w_pt)
        self.h_pt = float(h_pt)
        self.canvas_w = int(canvas_w)
        self.canvas_h = int(canvas_h)
        self.render_w = int(render_w)
        self.render_h = int(round(self.render_w * self.h_pt / self.w_pt))

    # --- 三个换算，各自只做一件事 -------------------------------------------
    def pt_to_render(self, v):
        return v * (self.render_w / self.w_pt)

    def pt_to_canvas(self, v):
        return v * (self.canvas_w / self.w_pt)

    def render_to_canvas(self, v):
        return v * (self.canvas_w / self.render_w)

    @property
    def isc(self):
        return self.render_w / self.w_pt

    @property
    def r2c(self):
        return self.render_w / self.canvas_w

    @property
    def scale(self):
        return self.canvas_w / self.w_pt

    def as_dict(self):
        return {
            "w_pt": self.w_pt, "h_pt": self.h_pt,
            "canvas_w": self.canvas_w, "canvas_h": self.canvas_h,
            "render_w": self.render_w, "render_h": self.render_h,
            "isc": round(self.isc, 6), "r2c": round(self.r2c, 6),
            "scale": round(self.scale, 6),
        }


def artboard_of(data, page_no):
    ab = data["artboards"][min(page_no - 1, len(data["artboards"]) - 1)]
    return ab


def artboard_wh(ab):
    """画板尺寸（pt）。

    注意：`ai-file` 给出的 artboard 只有 `left/right/top/bottom`（AI 坐标系，
    top 在数值上大于 bottom），**没有** `width/height`。历史脚本直接读
    `ab["width"]` 会在任何非本机产物上 KeyError —— 这里统一换算。
    """
    w = ab.get("width")
    h = ab.get("height")
    if w is None and "left" in ab and "right" in ab:
        w = float(ab["right"]) - float(ab["left"])
    if h is None and "top" in ab and "bottom" in ab:
        h = float(ab["top"]) - float(ab["bottom"])
    return (float(w) if w else DEFAULT_W_PT, float(h) if h else DEFAULT_H_PT)


def ruler_of(ab):
    """画板坐标原点：优先 rulerOrigin；新版 AI 导出没有它，用画板左下角。"""
    r = ab.get("rulerOrigin")
    if r:
        return (float(r[0]), float(r[1]))
    return (float(ab.get("left", 0) or 0), float(ab.get("bottom", 0) or 0))


def pdf_offsets(data, doc, pages):
    """求每页「PGF 坐标 -> PDF 页坐标」的偏移 (dx, dy)。

    背景：剪切蒙版里的文字在 PDF 导出时被轮廓化成 clip path，文本对象没了，
    但 AI 私有数据（PGF）里原文还在。要把这些字放回页面，必须知道该页画板
    在 PGF 坐标系里的原点。

    做法：用 PDF 文本与 PGF story 文本互相反查，得到已知页的偏移；再按
    「同列 dx 相同、同行 dy 相同」的网格规律补全缺失页。
    """
    import re

    def clean(s):
        s = (s or "").replace("\r", "").replace("\n", "")
        return re.sub(r"[\ue000-\uf8ff]", "", s).strip()

    known = {}
    for p in pages:
        if p < 1 or p > doc.page_count:
            continue
        pg = doc[p - 1]
        spans = []
        for b in pg.get_text("dict")["blocks"]:
            if b.get("type") != 0:
                continue
            for ln in b.get("lines", []):
                for sp in ln.get("spans", []):
                    org = sp.get("origin") or (sp["bbox"][0], sp["bbox"][1])
                    spans.append((clean(sp.get("text")), org[0], org[1]))
        for s in data.get("stories", []):
            k = clean(s.get("text"))
            if not k or len(k) < 3 or not s.get("lines") or not s.get("frames"):
                continue
            for t, x, y in spans:
                if t and (t == k or t[:6] == k[:6]
                          or (len(t) >= 3 and k.startswith(t))
                          or (len(k) >= 3 and t.startswith(k))):
                    m = s["frames"][0]["matrix"]
                    ln = s["lines"][0]
                    known[p] = (x - (ln["x"] + m[4]), y - (ln["y"] + m[5]))
                    break
            if p in known:
                break

    offsets = dict(known)
    rest = [p for p in pages if p not in offsets]
    if not rest:
        return offsets

    # 用已知页拟合网格：挑使「同列 dx / 同行 dy 一致」最多的列数
    best = None
    for ncol in range(1, min(8, len(pages)) + 1):
        cols, rows = {}, {}
        for p, (dx, dy) in known.items():
            cols.setdefault((p - 1) % ncol, []).append(dx)
            rows.setdefault((p - 1) // ncol, []).append(dy)
        score = sum(len(v) for v in cols.values() if len({round(x / 50) for x in v}) == 1)
        if best is None or score > best[1]:
            best = (ncol, score)
    ncol = best[0] if best else len(pages)

    cdx, rdy = {}, {}
    for p, (dx, dy) in known.items():
        cdx.setdefault((p - 1) % ncol, []).append(dx)
        rdy.setdefault((p - 1) // ncol, []).append(dy)
    cdx = {k: sum(v) / len(v) for k, v in cdx.items()}
    rdy = {k: sum(v) / len(v) for k, v in rdy.items()}
    cstep = ((max(cdx.values()) - min(cdx.values())) / (len(cdx) - 1)) if len(cdx) > 1 else 0.0
    rstep = ((max(rdy.values()) - min(rdy.values())) / (len(rdy) - 1)) if len(rdy) > 1 else 0.0

    for p in rest:
        c, r = (p - 1) % ncol, (p - 1) // ncol
        if c not in cdx and cdx:
            c = min(cdx, key=lambda k: abs(k - c))
        if r not in rdy and rdy:
            r = min(rdy, key=lambda k: abs(k - r))
        dx = cdx.get(c, 0.0) + (c - min(cdx)) * 0 if cdx else 0.0
        dy = rdy.get(r, 0.0) if rdy else 0.0
        offsets[p] = (dx, dy)
    return offsets


def page_stories(data, page_no, offset=None):
    """第 page_no 页（1-based）的 artboard + 落在该画板内的 stories。

    PDF 第 i 页 == 第 i 个画板（4 个页面实测成立）。归属判据：story 任一行
    的起点落在画板范围内（±2pt 容差）。
    """
    ab = data["artboards"][min(page_no - 1, len(data["artboards"]) - 1)]
    if offset:
        # offset 已经是「PDF 页坐标 - PGF 坐标」的全部位移，不能再减画板原点
        ox, oy = offset
    else:
        R = ruler_of(ab)
        ox, oy = -R[0], -R[1]
    W_PT, H_PT = artboard_wh(ab)
    inside = []
    for s in data["stories"]:
        if not s.get("frames"):
            continue
        m = s["frames"][0]["matrix"]
        ok = False
        for ln in s.get("lines", []):
            cx = ln["x"] + m[4] + ox
            cy = ln["y"] + m[5] + oy
            if -2 <= cx <= W_PT + 2 and -2 <= cy <= H_PT + 2:
                ok = True
                break
        if ok:
            inside.append(s)
    return ab, inside


def frame_for(data, page_no, canvas_w=1920, render_w=3840):
    """按画板真实尺寸建换算上下文（不写死 1700.79×850.39）。"""
    ab = artboard_of(data, page_no)
    w_pt, h_pt = artboard_wh(ab)
    canvas_h = int(round(canvas_w * h_pt / w_pt))
    return Frame(w_pt, h_pt, canvas_w, canvas_h, render_w)


def story_bbox_pt(story, ruler, size, top_at_baseline=True):
    """一个 story 的几何外框（pt）。只依赖 `.ai` 数据。

    用于「转曲文字」：Illustrator 有时把标题导成字形轮廓 + 阴影填充，
    没有 text 算子，PDF 的 redaction 完全看不见它，于是它会留在 bg.png 里
    跟 DOM 文字叠成双影。这里按 geometry 算出该擦的框。
    """
    m = story["frames"][0]["matrix"]
    lines = story.get("lines", [])
    if not lines:
        return None
    all_lines = str(story.get("text", "")).replace("\r", "\n").split("\n")
    x0 = y0 = float("inf")
    x1 = y1 = float("-inf")
    for idx, ln in enumerate(lines):
        lx = ln["x"] + m[4] - ruler[0]
        ly = ln["y"] + m[5] - ruler[1]
        pos = ln.get("positions") or []
        line_txt = all_lines[idx] if idx < len(all_lines) else ""
        width = (pos[len(line_txt)] if len(pos) > len(line_txt)
                 else (pos[-1] if pos else size * len(line_txt)))
        x0 = min(x0, lx)
        x1 = max(x1, lx + width)
        # pdf_offsets 按 origin（基线）对齐后，PGF line y 在两套路径下均为基线坐标；
        # 仅当外部显式传 top_at_baseline=False 时按顶部框处理。
        if top_at_baseline:
            y0 = min(y0, ly - size * 0.95)
            y1 = max(y1, ly + size * 0.30)
        else:
            y0 = min(y0, ly - size * 0.05)
            y1 = max(y1, ly + size * 1.20)
    if x0 == float("inf"):
        return None
    return (x0, y0, x1, y1)


def line_origins(story, ruler, scale):
    """每行基线的画布坐标 [(x, baselineY), ...]，供 find_span 消歧用。"""
    m = story["frames"][0]["matrix"]
    out = []
    for ln in story.get("lines", []):
        out.append(((ln["x"] + m[4] - ruler[0]) * scale,
                    (ln["y"] + m[5] - ruler[1]) * scale))
    return out


def glyph_offsets(story, line_index, char_index):
    """取某行某字的 x 偏移（pt）。positions 是逐行一份，不是全 story 一份。"""
    lines = story.get("lines", [])
    if line_index >= len(lines):
        return None
    pos = lines[line_index].get("positions") or []
    if char_index >= len(pos):
        return None
    return pos[char_index]


def outlined_boxes(stories, ruler, page, tol=6.0):
    """哪些 story 的文字**没有**以 text 算子画进 PDF —— 需要按几何擦除。"""
    drawn = []
    for sp in page.get_texttrace():
        ch = sp.get("chars", [])
        if not ch:
            continue
        drawn.append((min(c[3][0] for c in ch), min(c[3][1] for c in ch),
                      max(c[3][2] for c in ch), max(c[3][3] for c in ch)))
    out = []
    for s in stories:
        if not s.get("lines"):
            continue
        c0 = s["chars"][0] if s.get("chars") else {}
        size = c0.get("size", 32) or 32
        bb = story_bbox_pt(s, ruler, size)
        if not bb:
            continue
        x0, y0, x1, y1 = bb
        hit = False
        for dx0, dy0, dx1, dy1 in drawn:
            if dx1 > x0 - tol and dx0 < x1 + tol and dy1 > y0 - tol and dy0 < y1 + tol:
                hit = True
                break
        if not hit:
            out.append(bb)
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    f = Frame(DEFAULT_W_PT, DEFAULT_H_PT, 1920, 960, 3840)
    print(f.as_dict())
