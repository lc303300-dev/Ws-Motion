# -*- coding: utf-8 -*-
"""pixels.py — 颜色判定、字形蒙版裁切（蓝图 §7 断言 A1–A3 的数值来源）。

## 颜色：从渲染实测，不信 `.ai` 的 `fill`

Illustrator 对「实际由位图/阴影/图案绘制」的文字会写占位色：

    rgb(0,0,0)     金色标题被写成纯黑（p03）
    rgb(107,0,0)   另一种占位（p02 历史任务）

判据：`bg.png` 是同页抹字后的渲染，所以 `|full - bg| > 10` 的像素就是字形。
取这些像素的**中位数**与 `.ai` 记录的 fill 比：

    每通道差 ≤ 18  -> solid，直接用 CSS color
    差 > 18        -> texture，用带字形 alpha 的裁切图 + background-clip:text

**不要**用最亮像素判（会把米色纸纹当字形，实测 3.393→5.938）。
**不要**用 chroma spread 判（白字压红印章时抗锯齿边 chroma 很宽，误判成纹理）。

## alpha：`(d - 3) / 25` 是残影根因之一（蓝图 §1 第 6 条）

历史 `build_pages.py:97` 的 `soft_alpha` 用 `(d-3)/25` 软阈值，而同文件第 51 行
的字形判定用 `MASK_THRESH=10`。两套阈值不一致的结果是：抗锯齿边缘（d 在 3–28
之间）在蒙版里被算成「半透明字形」，扫光经过时**把字边照亮**，形成残影。

本版把 alpha 做成**硬阈值**，与墨迹判定同一个数：

    alpha = 1 if d >= MASK_THRESH else 0

蓝图 §7 断言 A3 要求 `alpha 阈值 ≥ 128`，即二值蒙版；实测这也让扫光只在
字形实心内部移动，边缘不再被点亮。
"""
from __future__ import annotations

import os
import sys

import numpy as np

# 墨迹判定与 alpha 必须共用同一个阈值（历史 bug 就出在两套数不一致）
MASK_THRESH = 10
# 单色 / 纹理 判定的容差（每通道）
SOLID_TOL = 18
# 少于这么多字形像素就认为「这块没有可见墨迹」（空白块）
MIN_GLYPH_PX = 40


def glyph_mask(F, B, box, thresh=MASK_THRESH):
    """字形布尔蒙版（在 render 空间，box 为 render 像素）。"""
    x0, y0, x1, y1 = box
    d = np.abs(F[y0:y1, x0:x1].astype(np.int16) - B[y0:y1, x0:x1].astype(np.int16))
    return d.max(axis=2) > thresh


def ink_bbox(mask):
    ys, xs = np.where(mask)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def decide_fill(F, B, box, recorded_rgb):
    """返回 (kind, rgb)。kind ∈ {'solid','texture','none'}。

    `texture` 只表示「.ai 记录的色不可信」，具体用纹理还是实测单色由调用方决定。
    """
    m = glyph_mask(F, B, box)
    if int(m.sum()) < MIN_GLYPH_PX:
        return "none", None
    x0, y0, x1, y1 = box
    cols = F[y0:y1, x0:x1][m]
    med = np.median(cols, axis=0)
    rec = np.array(recorded_rgb) * 255.0
    rgb = (int(round(med[0])), int(round(med[1])), int(round(med[2])))
    same = float(np.abs(med - rec).max()) <= SOLID_TOL
    return ("solid" if same else "texture"), rgb


def alpha_mask(F, B, box, thresh=MASK_THRESH):
    """二值 alpha（0/1），与 glyph_mask 同阈值 —— 这是 A3 断言要求的硬蒙版。"""
    x0, y0, x1, y1 = box
    d = np.abs(F[y0:y1, x0:x1].astype(np.int16) - B[y0:y1, x0:x1].astype(np.int16))
    return (d.max(axis=2) >= thresh).astype(np.float32)


def soft_alpha(F, B, box):
    """保留旧行为仅供 A3 对照（历史残影复现用）。**新代码不要调用。**"""
    x0, y0, x1, y1 = box
    d = np.abs(F[y0:y1, x0:x1].astype(np.int16) - B[y0:y1, x0:x1].astype(np.int16))
    return np.clip((d - 3.0) / 25.0, 0.0, 1.0)


def cut_mask(F, B, box, out_path):
    """裁出白色 + 硬 alpha 的蒙版 PNG（扫光层用它裁字形）。"""
    from PIL import Image
    a = alpha_mask(F, B, box)
    ib = ink_bbox(a > 0.5)
    if ib is None:
        return None
    x0, y0 = box[0], box[1]
    ix0, iy0, ix1, iy1 = ib
    al = (a[iy0:iy1, ix0:ix1] * 255).astype(np.uint8)
    rgba = np.dstack([np.full(al.shape + (3,), 255, np.uint8), al])
    Image.fromarray(rgba, "RGBA").save(out_path, optimize=True)
    return (x0 + ix0, y0 + iy0, x0 + ix1, y0 + iy1)


def cut_texture(F, B, box, out_path, blur=0):
    """裁出「设计稿真实画在字形里的纹理」RGBA（金箔等）。

    实测 meanDiff 对照（历史 PIPELINE-NOTES §6）：

        字形 alpha 裁切 RGBA        1.08–1.24  <-- 唯一稳的
        单色（中位数）              3.2
        纵向多段渐变                3.3–4.2
        全矩形裁切（无遮罩）        3.1
        反解 un-mix                 4.2
    """
    from PIL import Image, ImageFilter
    a = alpha_mask(F, B, box)
    ib = ink_bbox(a > 0.5)
    if ib is None:
        return None
    x0, y0, x1, y1 = box
    ix0, iy0, ix1, iy1 = ib
    crop = F[y0 + iy0:y0 + iy1, x0 + ix0:x0 + ix1].astype(np.uint8)
    alpha = (a[iy0:iy1, ix0:ix1] * 255).astype(np.uint8)
    rgba = np.dstack([crop, alpha])
    im = Image.fromarray(rgba, "RGBA")
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(radius=blur))
    im.save(out_path, optimize=True)
    return (x0 + ix0, y0 + iy0, x0 + ix1, y0 + iy1)


def sample_glyph_color(full_png, bbox_px, fallback):
    """从真值渲染采字形颜色（仅用于占位色兜底路径）。

    浅底 -> 深墨是对的，直接用文件里的 fill。
    深底 -> 可见字形必须是亮簇，取 95 分位以上的均值。
    """
    from PIL import Image
    if not os.path.exists(full_png):
        return fallback, "no-full.png"
    a = np.asarray(Image.open(full_png).convert("RGB")).astype(int)
    x0, y0, x1, y1 = (int(v) for v in bbox_px)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(a.shape[1], x1), min(a.shape[0], y1)
    if x1 <= x0 or y1 <= y0:
        return fallback, "empty-box"
    reg = a[y0:y1, x0:x1]
    lum = reg.mean(axis=2)
    bg_med = float(np.median(lum))
    if bg_med >= 140:
        return fallback, "light-bg keep %.0f" % bg_med
    bright = reg[lum >= np.percentile(lum, 95)]
    if len(bright) < 50:
        return fallback, "too-few-bright"
    m = bright.mean(axis=0) / 255.0
    return (float(m[0]), float(m[1]), float(m[2])), "dark-bg use bright %.0f" % bg_med


def color_is_placeholder(rgb):
    """rgb(107,0,0) 是 Illustrator 对「位图/阴影绘制文字」的占位色。"""
    if rgb is None:
        return False
    r, g, b = rgb
    return abs(r - 0.41961) < 0.02 and g < 0.02 and b < 0.02


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print("MASK_THRESH=%d SOLID_TOL=%d" % (MASK_THRESH, SOLID_TOL))
