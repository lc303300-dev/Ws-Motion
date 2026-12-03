# -*- coding: utf-8 -*-
"""collage_border.py — 为手账/拼贴抠图 RGBA PNG 外扩抗锯齿彩色描边（兼容 Windows 中文路径）。

用法:
    python tasks/_reference/tools/collage_border.py <src_png> <dst_png> \
        [--color #7da6c1] [--radius 14.5] [--pad 16] [--ref-w 544.5] [--center-pt 372.75,4098.0]

说明:
    - 统一使用 PIL.Image.open / save，避免 Windows 下 cv2.imread 遇中文路径静默返回 None。
    - 使用 cv2.distanceTransform(DIST_L2) 生成平滑抗锯齿外描边，并用预乘 Alpha 叠至底层。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import cv2
import numpy as np
from PIL import Image


def parse_hex_color(hex_str: str) -> tuple[float, float, float]:
    """解析 #RRGGBB 为 (R, G, B) 浮点三元组。"""
    s = hex_str.strip().lstrip("#")
    if len(s) != 6:
        raise ValueError(f"Expected #RRGGBB color, got: {hex_str!r}")
    return (float(int(s[0:2], 16)), float(int(s[2:4], 16)), float(int(s[4:6], 16)))


def add_cutout_border(
    src_path: str,
    dst_path: str,
    color_hex: str = "#7da6c1",
    radius: float = 14.5,
    pad: int = 16,
    ref_w: float = 0.0,
    center_pt: tuple[float, float] | None = None,
) -> dict:
    """为透明抠图外扩均匀抗锯齿描边，返回尺寸与可选 pt 坐标。"""
    rgba = np.asarray(Image.open(src_path).convert("RGBA"))
    bgra = cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA)
    orig_h, orig_w = bgra.shape[:2]

    canvas = cv2.copyMakeBorder(bgra, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0))
    alpha_f = canvas[:, :, 3].astype(np.float32) / 255.0

    outside = (alpha_f < 0.5).astype(np.uint8)
    dist = cv2.distanceTransform(outside, cv2.DIST_L2, 5)
    border_a = np.maximum(np.clip(radius + 0.5 - dist, 0.0, 1.0), alpha_f)

    r, g, b = parse_hex_color(color_hex)
    border_bgr = np.array([b, g, r], dtype=np.float32)
    fg_a = alpha_f[:, :, None]
    bg_a = border_a[:, :, None]

    out_rgb = canvas[:, :, :3].astype(np.float32) * fg_a + border_bgr[None, None, :] * bg_a * (1.0 - fg_a)
    out_a = fg_a + bg_a * (1.0 - fg_a)
    safe_a = np.where(out_a > 1e-4, out_a, 1.0)

    out = np.zeros_like(canvas, dtype=np.uint8)
    out[:, :, :3] = np.clip(out_rgb / safe_a, 0, 255).astype(np.uint8)
    out[:, :, 3] = np.clip(out_a[:, :, 0] * 255.0, 0, 255).astype(np.uint8)

    out_rgba = cv2.cvtColor(out, cv2.COLOR_BGRA2RGBA)
    os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
    Image.fromarray(out_rgba, "RGBA").save(dst_path)

    new_h, new_w = out.shape[:2]
    info = {
        "srcSize": [orig_w, orig_h],
        "dstSize": [new_w, new_h],
        "color": color_hex,
        "radius": radius,
        "pad": pad,
        "dstPath": os.path.abspath(dst_path),
    }
    if ref_w > 0:
        scale = ref_w / float(orig_w)
        pt_w = round(new_w * scale, 2)
        pt_h = round(new_h * scale, 2)
        if center_pt is not None:
            pt_x = round(center_pt[0] - pt_w / 2.0, 2)
            pt_y = round(center_pt[1] - pt_h / 2.0, 2)
            info["pt"] = [pt_x, pt_y, pt_w, pt_h]
        else:
            info["ptSize"] = [pt_w, pt_h]
    return info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Add anti-aliased cutout border to an RGBA PNG.")
    ap.add_argument("src_png")
    ap.add_argument("dst_png")
    ap.add_argument("--color", default="#7da6c1")
    ap.add_argument("--radius", type=float, default=14.5)
    ap.add_argument("--pad", type=int, default=16)
    ap.add_argument("--ref-w", type=float, default=0.0, help="Original stage width in pt before adding border")
    ap.add_argument("--center-pt", default="", help="Optional 'cx,cy' stage center in pt to preserve")
    a = ap.parse_args(argv)

    center = None
    if a.center_pt.strip():
        parts = [float(x.strip()) for x in a.center_pt.split(",")]
        if len(parts) != 2:
            raise SystemExit("--center-pt expects 'cx,cy'")
        center = (parts[0], parts[1])

    res = add_cutout_border(a.src_png, a.dst_png, a.color, a.radius, a.pad, a.ref_w, center)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
