# -*- coding: utf-8 -*-
"""psd_layers.py — 纯 Python 读取 PSD 图层精确 bbox，并支持对齐设计师导出的分图层 PNG 文件夹。

用法:
    1) 仅检视 PSD 画布与各层精确 bbox（零外部 psd-tools 依赖）:
       python tasks/_reference/tools/psd_layers.py inspect <file.psd> [--json out.json]

    2) 将 <file.psd> + <exported_layers_dir/*.png> 整组合体精对位到目标参考图，输出透明分层 PNG 与位置清单:
       python tasks/_reference/tools/psd_layers.py align <file.psd> <layers_dir> <target_img> <out_dir> \
           [--prefix layer_] [--stage-scale 1.3333333333] [--bg-rgb 204,221,233]

说明:
    - 对复合插画/前后景遮挡元素，优先向设计师索取分层 .psd + 导出的透明图层文件夹，
      严禁在复杂叠加场景强行靠视觉近似割图。
    - 全程使用 PIL.Image 读写 PNG，避免 Windows 中文路径下 cv2.imread 返回 None。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import struct
import sys

import cv2
import numpy as np
from PIL import Image


def parse_psd_layers(path: str) -> tuple[tuple[int, int], list[dict]]:
    """纯 struct 解析 PSD 画布宽高及底层到顶层各图层的精确 (left, top, right, bottom) 边界。"""
    with open(path, "rb") as f:
        sig, ver = struct.unpack(">4sH", f.read(6))
        if sig != b"8BPS" or ver != 1:
            raise ValueError(f"Unsupported PSD header: sig={sig!r} ver={ver}")
        f.read(6)
        _ch, h, w, _depth, _cm = struct.unpack(">HIIHH", f.read(14))
        c_len = struct.unpack(">I", f.read(4))[0]
        f.read(c_len)
        r_len = struct.unpack(">I", f.read(4))[0]
        f.read(r_len)
        _lmi_len = struct.unpack(">I", f.read(4))[0]
        _li_len = struct.unpack(">I", f.read(4))[0]
        layer_cnt = abs(struct.unpack(">h", f.read(2))[0])

        layers = []
        for idx in range(layer_cnt):
            top, left, bottom, right = struct.unpack(">iiii", f.read(16))
            n_ch = struct.unpack(">H", f.read(2))[0]
            f.read(n_ch * 6)
            f.read(8)
            flags_data = f.read(4)
            visible = not bool(flags_data[2] & 0x02)
            extra_len = struct.unpack(">I", f.read(4))[0]
            extra_start = f.tell()
            m_len = struct.unpack(">I", f.read(4))[0]
            f.read(m_len)
            b_len = struct.unpack(">I", f.read(4))[0]
            f.read(b_len)
            n_len = struct.unpack(">B", f.read(1))[0]
            name = f.read(n_len).decode("gbk", errors="replace")
            # Pascal string padded to 4-byte boundary; followed by Additional Layer Info blocks (look for 8BIM luni UTF-16BE)
            pad_rem = (4 - ((1 + n_len) % 4)) % 4
            if pad_rem:
                f.read(pad_rem)
            extra_end = extra_start + extra_len
            while f.tell() + 12 <= extra_end:
                sig_tag = f.read(4)
                if sig_tag not in (b"8BIM", b"8B64"):
                    break
                key = f.read(4)
                blk_len = struct.unpack(">I", f.read(4))[0]
                blk_pos = f.tell()
                if key == b"luni" and blk_len >= 4:
                    u_cnt = struct.unpack(">I", f.read(4))[0]
                    raw_u = f.read(min(blk_len - 4, u_cnt * 2))
                    uni_name = raw_u.decode("utf-16-be", errors="replace").rstrip("\x00")
                    if uni_name:
                        name = uni_name
                    break
                f.seek(blk_pos + ((blk_len + 3) & ~3))
            f.seek(extra_end)
            layers.append({
                "index": idx + 1,
                "name": name,
                "visible": visible,
                "bbox": [left, top, right, bottom],
                "size": [max(0, right - left), max(0, bottom - top)],
            })
    return (w, h), layers


def _load_rgba_bgra(path: str) -> np.ndarray:
    rgba = np.asarray(Image.open(path).convert("RGBA"))
    return cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA)


def _load_rgb_bgr(path: str) -> np.ndarray:
    rgb = np.asarray(Image.open(path).convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def _save_bgra(path: str, bgra: np.ndarray) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    rgba = cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGBA)
    Image.fromarray(rgba, "RGBA").save(path)


def align_composite(
    target_bgr: np.ndarray,
    comp_bgra: np.ndarray,
    rough_scale: float,
    bg_bgr: np.ndarray,
) -> tuple[float, int, int, float]:
    """0.5x 粗搜 + 1.0x 精修全局缩放与平移，返回 (scale, ox, oy, mae)。"""
    th, tw = target_bgr.shape[:2]
    ch, cw = comp_bgra.shape[:2]
    t_f = target_bgr.astype(np.float32)

    ds = 0.5
    th_d, tw_d = max(16, int(round(th * ds))), max(16, int(round(tw * ds)))
    t_d = cv2.resize(target_bgr, (tw_d, th_d), interpolation=cv2.INTER_AREA).astype(np.float32)

    best_score = -1e9
    best_coarse = (rough_scale, 0, 0)
    for s in np.linspace(rough_scale * 0.78, rough_scale * 1.25, 31):
        sd = s * ds
        nw_d, nh_d = max(8, int(round(cw * sd))), max(8, int(round(ch * sd)))
        rs_d = cv2.resize(comp_bgra, (nw_d, nh_d), interpolation=cv2.INTER_AREA)
        a_bin = (rs_d[:, :, 3] > 30).astype(np.uint8) * 255
        if (a_bin > 0).sum() < 60:
            continue
        pad_d = max(90, nw_d - tw_d + 40, nh_d - th_d + 40)
        canvas = np.zeros((th_d + 2 * pad_d, tw_d + 2 * pad_d, 3), dtype=np.float32)
        canvas[:, :] = bg_bgr
        canvas[pad_d:pad_d + th_d, pad_d:pad_d + tw_d] = t_d
        res = cv2.matchTemplate(canvas.astype(np.uint8), rs_d[:, :, :3], cv2.TM_CCOEFF_NORMED, mask=a_bin)
        res[~np.isfinite(res)] = -1.0
        _, maxv, _, maxl = cv2.minMaxLoc(res)
        ox_d, oy_d = maxl[0] - pad_d, maxl[1] - pad_d
        comp_d = np.zeros((th_d, tw_d, 3), dtype=np.float32)
        comp_d[:, :] = bg_bgr
        ix0, iy0 = max(0, ox_d), max(0, oy_d)
        ix1, iy1 = min(tw_d, ox_d + nw_d), min(th_d, oy_d + nh_d)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        lx0, ly0 = ix0 - ox_d, iy0 - oy_d
        lx1, ly1 = lx0 + (ix1 - ix0), ly0 + (iy1 - iy0)
        af = rs_d[ly0:ly1, lx0:lx1, 3:4].astype(np.float32) / 255.0
        comp_d[iy0:iy1, ix0:ix1] = rs_d[ly0:ly1, lx0:lx1, :3].astype(np.float32) * af + bg_bgr * (1.0 - af)
        score = maxv * 60.0 - float(np.abs(t_d - comp_d).mean()) * 4.0
        if score > best_score:
            best_score = score
            best_coarse = (s, int(round(ox_d / ds)), int(round(oy_d / ds)))

    bs, bx, by = best_coarse
    best = (bs, bx, by, 1e9)
    for s in np.linspace(bs * 0.96, bs * 1.04, 17):
        nw, nh = int(round(cw * s)), int(round(ch * s))
        rs = cv2.resize(comp_bgra, (nw, nh), interpolation=cv2.INTER_AREA)
        for dy in range(-8, 9, 2):
            for dx in range(-8, 9, 2):
                nx, ny = bx + dx, by + dy
                comp_full = np.zeros((th, tw, 3), dtype=np.float32)
                comp_full[:, :] = bg_bgr
                ix0, iy0 = max(0, nx), max(0, ny)
                ix1, iy1 = min(tw, nx + nw), min(th, ny + nh)
                if ix1 <= ix0 or iy1 <= iy0:
                    continue
                lx0, ly0 = ix0 - nx, iy0 - ny
                lx1, ly1 = lx0 + (ix1 - ix0), ly0 + (iy1 - iy0)
                af = rs[ly0:ly1, lx0:lx1, 3:4].astype(np.float32) / 255.0
                comp_full[iy0:iy1, ix0:ix1] = rs[ly0:ly1, lx0:lx1, :3].astype(np.float32) * af + bg_bgr * (1.0 - af)
                mae = float(np.abs(t_f - comp_full).mean())
                if mae < best[3]:
                    best = (s, nx, ny, mae)
    return best


def cmd_inspect(psd_path: str, json_out: str) -> int:
    (w, h), layers = parse_psd_layers(psd_path)
    out = {"psd": os.path.abspath(psd_path), "canvas": [w, h], "layerCount": len(layers), "layers": layers}
    if json_out:
        os.makedirs(os.path.dirname(os.path.abspath(json_out)), exist_ok=True)
        json.dump(out, open(json_out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    if json_out and __package__:
        from motionforge.agent_output import COMMAND, compact
        if COMMAND.get():
            print(compact({"canvas":[w,h], "layerCount":len(layers), "output":str(json_out)}))
            return 0
    print(f"PSD {w}x{h}, {len(layers)} layers:")
    for lyr in layers:
        print(f"  #{lyr['index']:02d} {'[vis]' if lyr['visible'] else '[hid]'} {lyr['name']}: bbox={lyr['bbox']} size={lyr['size']}")
    return 0


def cmd_align(
    psd_path: str,
    layers_dir: str,
    target_path: str,
    out_dir: str,
    prefix: str,
    stage_scale: float,
    bg_rgb: tuple[int, int, int],
) -> int:
    (cw, ch), layers = parse_psd_layers(psd_path)
    pngs = sorted(glob.glob(os.path.join(layers_dir, "*.png")))
    if len(pngs) != len(layers):
        raise SystemExit(f"PNG count ({len(pngs)}) != PSD layer count ({len(layers)}) in {layers_dir}")

    comp_bgra = np.zeros((ch, cw, 4), dtype=np.uint8)
    layer_imgs = []
    for png, lyr in zip(pngs, layers):
        im = _load_rgba_bgra(png)
        layer_imgs.append((im, lyr))
        # Blend full-canvas pre-composite bottom-to-top
        l, t, r, b = lyr["bbox"]
        if im.shape[1] == (r - l) and im.shape[0] == (b - t):
            roi = comp_bgra[t:b, l:r].astype(np.float32)
            src = im.astype(np.float32)
        else:
            roi = comp_bgra.astype(np.float32)
            src = im.astype(np.float32)
            l, t, r, b = 0, 0, cw, ch
        af = src[:, :, 3:4] / 255.0
        comp_bgra[t:b, l:r, :3] = np.clip(src[:, :, :3] * af + roi[:, :, :3] * (1.0 - af), 0, 255).astype(np.uint8)
        comp_bgra[t:b, l:r, 3:4] = np.clip(src[:, :, 3:4] + roi[:, :, 3:4] * (1.0 - af), 0, 255).astype(np.uint8)

    target_bgr = _load_rgb_bgr(target_path)
    th, tw = target_bgr.shape[:2]
    rough = tw / float(cw)
    bg_bgr = np.array([bg_rgb[2], bg_rgb[1], bg_rgb[0]], dtype=np.float32)
    s, ox, oy, mae = align_composite(target_bgr, comp_bgra, rough, bg_bgr)

    os.makedirs(out_dir, exist_ok=True)
    manifest = {"psd": os.path.abspath(psd_path), "scale": round(s, 6), "offset": [ox, oy], "meanDiff": round(mae, 3), "layers": []}
    for i, (im, lyr) in enumerate(layer_imgs, 1):
        # Extract tight non-transparent bbox inside layer image
        ys, xs = np.where(im[:, :, 3] > 2)
        if len(xs) == 0:
            continue
        x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        crop = im[y0:y1, x0:x1]
        nw = max(2, int(round(crop.shape[1] * s)))
        nh = max(2, int(round(crop.shape[0] * s)))
        scaled = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_AREA)
        out_name = f"{prefix}{i:02d}.png"
        _save_bgra(os.path.join(out_dir, out_name), scaled)

        l_orig, t_orig = lyr["bbox"][0], lyr["bbox"][1]
        px_x = int(round(ox + (l_orig + x0) * s))
        px_y = int(round(oy + (t_orig + y0) * s))
        manifest["layers"].append({
            "file": out_name,
            "psdName": lyr["name"],
            "px": [px_x, px_y, nw, nh],
            "pt": [round(px_x / stage_scale, 2), round(px_y / stage_scale, 2), round(nw / stage_scale, 2), round(nh / stage_scale, 2)],
        })

    json.dump(manifest, open(os.path.join(out_dir, "layers_manifest.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"Aligned {len(manifest['layers'])} layers (scale={s:.4f}, offset=({ox},{oy}), meanDiff={mae:.3f}) -> {out_dir}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Inspect PSD layer bboxes & align exported layer PNGs.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect PSD canvas & layer bboxes")
    p_ins.add_argument("psd_path")
    p_ins.add_argument("--json", default="")

    p_aln = sub.add_parser("align", help="Align exported PSD layer PNG folder against target image")
    p_aln.add_argument("psd_path")
    p_aln.add_argument("layers_dir")
    p_aln.add_argument("target_img")
    p_aln.add_argument("out_dir")
    p_aln.add_argument("--prefix", default="layer_")
    p_aln.add_argument("--stage-scale", type=float, default=4.0 / 3.0)
    p_aln.add_argument("--bg-rgb", default="204,221,233")

    a = ap.parse_args(argv)
    if a.cmd == "inspect":
        return cmd_inspect(a.psd_path, a.json)
    bg = tuple(int(x.strip()) for x in a.bg_rgb.split(","))
    return cmd_align(a.psd_path, a.layers_dir, a.target_img, a.out_dir, a.prefix, a.stage_scale, bg)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
