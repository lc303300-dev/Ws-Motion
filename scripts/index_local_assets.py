#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机三维素材库索引（默认根目录 D:\\C4D_Ku）。

只读扫描原始素材库；索引、缓存缩略图、报告全部写入工作区数据目录（默认 tasks/_cache/C4D_Ku）。
子命令：
  scan    扫描/增量重扫素材库，生成 SQLite + JSONL + 盘点报告
  preview 生成天空包带编号的轻量预览（HTML + 映射 JSON + 缓存缩图）
  search  从缓存检索素材（中英文别名，输出有限条结果，支持 --json）

用法示例：
  ./.venv/Scripts/python.exe scripts/index_local_assets.py scan
  ./.venv/Scripts/python.exe scripts/index_local_assets.py preview --category sky
  ./.venv/Scripts/python.exe scripts/index_local_assets.py search "清晨 逆光" --limit 6
  ./.venv/Scripts/python.exe scripts/index_local_assets.py search "Morning_05" --json
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sqlite3
import stat as stat_mod
import statistics
import struct
import sys
import time
from datetime import datetime
from pathlib import Path

DEFAULT_ROOT = r"D:\C4D_Ku"
DEFAULT_DATA = "tasks/_cache/C4D_Ku"
INDEX_VERSION = 2
# 元数据解析器版本：解析逻辑变更时递增，让旧记录在未改动文件上也会重新解析
READER_VERSION = 2
REPO_ROOT = Path(__file__).resolve().parents[1]

ARCHIVE_EXTS = {".rar", ".zip", ".7z", ".tar", ".gz", ".bz2", ".xz"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
HDR_EXTS = {".exr", ".hdr"}
VIDEO_EXTS = {".mov", ".mp4", ".mkv", ".webm", ".avi", ".m4v"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg"}
FAB_TEX_EXTS = IMAGE_EXTS | HDR_EXTS | {".tga", ".psd"}
FAB_MODEL_EXTS = {".fbx", ".obj", ".gltf", ".glb", ".blend"}
REPARSE_FLAG = 0x400

# 文件记录的标准字段。未知值留空：字符串为空，数值/分辨率为 null。
DEFAULTS = {
    "rel_path": "",
    "abs_path": "",
    "root": "",
    "name": "",
    "ext": "",
    "bytes": 0,
    "mtime": "",
    "mtime_ns": 0,
    "category": "other",
    "subcategory": "",
    "kind": "",
    "search_text": "",
    "resolution": None,
    "resolution_source": "",
    "channels": "",
    "channels_source": "",
    "bit_depth": None,
    "format": "",
    "format_source": "",
    "fps": None,
    "duration": None,
    "sample_rate": None,
    "group_id": "",
    "group_kind": "",
    "group_role": "",
    "numbered_group_id": "",
    "sequence_id": "",
    "material_id": "",
    "channel_role": "",
    "channel_label": "",
    "original_suffix": "",
    "normal_direction": "",
    "fab_asset_key": "",
    "fab_source": "",
    "fab_cache": False,
    "fab_backup": False,
    "fab_role": "",
    "importable": None,
    "preview_id": "",
    "preview_path": "",
    "preview_kind": "",
    "sky_analysis": None,
    "status": "ok",
    "parse_skipped": "",
    "errors": [],
    "extra": {},
    "search_extra": [],
    "reader_version": READER_VERSION,
}

CATEGORY_LABELS = {
    "sky": "天空",
    "texture": "纹理",
    "water": "水波纹",
    "pbr": "PBR",
    "fab": "Fab",
    "c4d": "C4D",
    "blender": "Blender",
    "vfx": "太空视觉素材",
    "audio": "音频",
    "script": "分镜脚本",
    "archive": "压缩包",
    "other": "其它",
}


# ---------------------------------------------------------------------------
# 中英文别名与领域词
# ---------------------------------------------------------------------------

SYNONYM_SETS = [
    ["清晨", "早晨", "早上", "morning", "sunrise", "dawn"],
    ["日出", "sunrise", "dawn"],
    ["日落", "黄昏", "傍晚", "sunset", "dusk", "evening"],
    ["夜晚", "夜间", "晚上", "夜景", "夜空", "night", "nighttime"],
    ["中午", "正午", "noon", "midday"],
    ["下午", "afternoon"],
    ["阴天", "多云", "cloudy", "overcast"],
    ["晴天", "晴朗", "sunny", "clear"],
    ["暴风雨", "风暴", "stormy", "storm"],
    ["耶稣光", "光柱", "godrays", "god rays"],
    ["室内", "棚拍", "摄影棚", "studio", "indoor"],
    ["天空", "环境光", "environment", "sky", "hdri", "hdr", "skies"],
    ["太空", "宇宙", "space", "cosmos", "orbital"],
    ["星球", "行星", "planet", "planets"],
    ["星云", "nebula", "nebulae"],
    ["太阳", "sun", "solar"],
    ["星空", "星星", "stars", "starfield", "epic sky"],
    ["湖", "湖面", "湖泊", "lake"],
    ["海上", "海面", "海洋", "ocean", "sea"],
    ["加勒比", "caribbean"],
    ["岸边", "海岸", "岸", "shore"],
    ["泳池", "水池", "pool"],
    ["水波", "水波纹", "波纹", "水", "water", "ripple", "shui"],
    ["位移", "置换", "displacement", "disp", "vdisp"],
    ["序列", "序列帧", "动态序列帧", "sequence", "frames"],
    ["木纹", "木头", "木材", "wood", "muwen", "woodgrain"],
    ["布料", "布", "织物", "fabric", "cloth", "buliao"],
    ["石材", "石头", "石", "stone", "marble"],
    ["岩墙", "岩石", "岩石墙", "rock wall", "rock", "wall"],
    ["砖墙", "砖", "brick", "bricks"],
    ["粗糙", "粗糙度", "rough", "roughness"],
    ["划痕", "scratches", "scratch"],
    ["污渍", "脏污", "斑点", "blemish", "stain", "stains", "smudge", "grunge"],
    ["遮罩", "图形遮罩", "mask", "masks"],
    ["法线", "normal", "norm", "nrm", "normal map"],
    ["高度", "height"],
    ["金属", "金属度", "metal", "metallic", "metalness"],
    ["ao", "环境遮蔽", "ambient occlusion", "遮蔽"],
    ["光泽", "反射光泽度", "gloss", "glossiness"],
    ["反射", "reflection", "reflect", "reflective"],
    ["不透明度", "透明度", "opacity", "alpha", "translucency"],
    ["漫反射", "基础色", "颜色", "basecolor", "base color", "albedo", "diffuse", "color"],
    ["纸张", "纸", "paper"],
    ["质感", "质感纹理", "纹理", "贴图", "texture", "textures", "tex", "grunge"],
    ["fab", "vaultcache", "fablibrary"],
    ["混凝土", "水泥", "concrete"],
    ["破损", "破碎", "损坏", "broken", "damage", "damaged", "cracks"],
    ["地板", "地面", "floor", "flooring"],
    ["草", "草地", "草丛", "草簇", "草木", "grass", "grasses", "ribbon grass", "grass clumps", "clumps", "vegetation", "foliage", "plant", "plants"],
    ["模型", "mesh", "model", "models", "fbx"],
    ["缓存", "vaultcache", "fablibrary", "cache"],
    ["音乐", "配乐", "music", "audio", "bgm"],
    ["音频", "声音", "音效", "audio", "sound", "sfx"],
    ["视频", "video", "mov", "mp4"],
    ["短片", "short"],
    ["长篇", "full", "long"],
    ["分镜", "分镜头", "分镜头脚本", "storyboard", "脚本", "script"],
    ["压缩包", "压缩档", "archive", "rar", "7z", "zip"],
    ["预设", "preset", "presets"],
    ["c4d", "cinema 4d", "cinema4d", "渲染设置", "rendersettings", "render settings"],
    ["360skies", "insydium"],
    ["ultimate skies", "greyscalegorilla"],
    ["pg skies"],
    ["hdri skies", "skies pack 25", "hdri-skies-com"],
    ["rendercrate", "space and planet"],
]

EXTRA_ALIASES = {
    "逆光": ["sunrise", "sunset", "backlight", "low sun", "sun low"],
    "阳光": ["sunny", "sunlight", "sun"],
    "云": ["cloud", "clouds", "cloudy"],
    "体积云": ["cloud", "clouds"],
    "hdri skies": ["skies pack 25"],
    "skies pack 25": ["hdri skies"],
    "清晨": ["早晨"],
}

SKY_DOMAIN_TOKENS = {
    "清晨", "早晨", "早上", "morning", "逆光", "日出", "日落", "黄昏", "傍晚", "夜晚", "夜景",
    "night", "中午", "下午", "阴天", "多云", "cloudy", "晴天", "sunny", "暴风雨", "stormy",
    "耶稣光", "光柱", "godrays", "室内", "棚拍", "studio", "天空", "环境光", "hdri", "hdr",
    "sky", "skies", "太空", "宇宙", "space", "orbital", "planet", "星云", "nebula", "太阳", "sun",
    "星空", "stars", "360skies", "insydium", "ultimate skies", "greyscalegorilla", "pg skies",
    "hdri skies", "skies pack 25", "rendercrate",
}
MATERIAL_DOMAIN_TOKENS = {
    "木纹", "wood", "muwen", "布料", "fabric", "cloth", "buliao", "石材", "stone", "marble",
    "砖墙", "brick", "bricks", "粗糙", "rough", "roughness", "划痕", "scratch", "scratches",
    "污渍", "blemish", "stain", "smudge", "grunge", "遮罩", "mask", "法线", "normal", "nrm",
    "高度", "height", "金属", "metal", "metallic", "ao", "光泽", "gloss", "反射", "reflection",
    "不透明度", "opacity", "漫反射", "basecolor", "albedo", "diffuse", "纸张", "paper", "质感",
    "texture", "tex", "岩墙", "rock wall", "rock", "草木", "grass", "植物", "plant", "混凝土",
    "concrete", "破损", "broken", "地板", "floor", "fab", "草木", "草丛",
}
WATER_DOMAIN_TOKENS = {"湖面", "lake", "湖", "湖泊", "海面", "ocean", "海", "海洋", "岸", "shore",
                       "泳池", "pool", "水波", "水波纹", "water", "ripple", "位移", "置换",
                       "displacement", "disp", "vdisp", "序列", "sequence", "动态序列帧"}
AUDIO_DOMAIN_TOKENS = {"音乐", "配乐", "music", "bgm", "音频", "音效", "audio", "sound", "sfx",
                       "短片", "short", "长篇", "full"}


def _build_aliases():
    aliases = {}
    for group in SYNONYM_SETS:
        for word in group:
            bucket = aliases.setdefault(word, [])
            for other in group:
                if other != word and other not in bucket:
                    bucket.append(other)
    for word, others in EXTRA_ALIASES.items():
        bucket = aliases.setdefault(word, [])
        for other in others:
            if other not in bucket:
                bucket.append(other)
    return aliases


ALIASES = _build_aliases()


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------

def setup_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def iso_mtime(ts):
    try:
        return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")
    except Exception:
        return ""


def human_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"


def rel_to_abs(root, rel):
    return os.path.normpath(os.path.join(str(root), *rel.split("/")))


def manifest_paths(data_dir: Path):
    return {
        "db": data_dir / "index.sqlite",
        "jsonl": data_dir / "assets.jsonl",
        "groups": data_dir / "groups.json",
        "materials": data_dir / "materials.json",
        "report": data_dir / "report.md",
        "sky_dir": data_dir / "sky",
        "sky_html": data_dir / "sky" / "sky_previews.html",
        "sky_json": data_dir / "sky" / "sky_previews.json",
        "thumbs": data_dir / "sky" / "thumbs",
    }


def new_record():
    rec = json.loads(json.dumps(DEFAULTS, ensure_ascii=False))
    return rec


def add_error(rec, message):
    errs = rec.setdefault("errors", [])
    if len(errs) < 12:
        errs.append(message)


def regex_term(term):
    return re.compile(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])")


def match_text(text, term):
    if not term:
        return False
    if term.isascii() and len(term) <= 2:
        return regex_term(term).search(text) is not None
    return term in text


# ---------------------------------------------------------------------------
# 分类
# ---------------------------------------------------------------------------

def classify(rel, name, ext):
    """返回 (category, subcategory, kind)。只看路径/文件名，不读内容。"""
    parts = rel.split("/")
    top = parts[0] if parts else ""
    low = rel.lower()

    if top == "HDIR":
        pkg = parts[1] if len(parts) > 2 else ""
        if ext in ARCHIVE_EXTS:
            return "archive", pkg or "HDIR", "archive"
        if ext in HDR_EXTS:
            return "sky", pkg, "hdri"
        if ext == ".dng":
            return "sky", pkg, "backplate_raw"
        if ext in (".jpg", ".jpeg", ".png"):
            if "thumbnail" in low:
                return "sky", pkg, "thumbnail"
            if "backplate" in low:
                return "sky", pkg, "backplate_preview"
            if "preview" in low:
                return "sky", pkg, "preview_image"
            return "sky", pkg, "image"
        if ext == ".pdf":
            return "sky", pkg, "catalog"
        return "sky", pkg, "meta"

    if top == "Tex":
        sub = parts[1] if len(parts) > 1 else ""
        if ext in ARCHIVE_EXTS:
            return "archive", sub, "archive"
        if ext == ".c4d":
            return "c4d", sub, "scene"
        if "动态序列帧" in rel and ext in (".png", ".exr"):
            return "water", "水波纹/动态序列帧", "water_sequence_frame"
        if sub == "水波纹":
            return "water", "水波纹/单张纹理" if "单张纹理" in rel else "水波纹/混合贴图", "texture"
        if ext in IMAGE_EXTS or ext in HDR_EXTS:
            return "texture", sub, "texture"
        if ext in VIDEO_EXTS:
            return "texture", sub, "video"
        if ext == ".txt":
            return "texture", sub, "doc"
        if ext == ".url":
            return "texture", sub, "shortcut"
        return "texture", sub, "auxiliary"

    if top == "PBR":
        sub = "/".join(parts[1:-1]) if len(parts) > 2 else (parts[1] if len(parts) > 1 else "")
        if ext == ".mat":
            return "c4d", sub, "material"
        if ext in IMAGE_EXTS or ext in HDR_EXTS:
            return "pbr", sub, "texture"
        return "pbr", sub, "auxiliary"

    if top == "Fab":
        if len(parts) > 2 and parts[1] == "VaultCache":
            asset_dir = parts[3] if len(parts) > 3 else (parts[2] if len(parts) > 2 else "")
            sub = "VaultCache/FabLibrary" + ("/" + asset_dir if asset_dir and asset_dir != "FabLibrary" else "")
        else:
            sub = parts[1] if len(parts) > 1 else ""
        if ext in ARCHIVE_EXTS:
            return "archive", sub, "archive"
        if ext == ".json":
            return "fab", sub, "sidecar"
        if ext in FAB_MODEL_EXTS:
            return "fab", sub, "model"
        if ext in FAB_TEX_EXTS:
            if "thumbnail" in name.lower() or name.lower().startswith("thumb"):
                return "fab", sub, "thumbnail"
            return "fab", sub, "texture"
        if name == "metadata":
            return "fab", sub, "metadata"
        if ext == ".db":
            return "fab", "VaultCache/FabLibrary", "database"
        return "fab", sub, "auxiliary"

    if top == "C4D":
        sub = parts[1] if len(parts) > 1 else "C4D"
        if ext in (".svg",):
            return "c4d", sub, "icon"
        if ext == ".meta":
            return "c4d", sub, "metadata"
        return "c4d", sub, "asset_database"

    if top == "Blender":
        sub = "/".join(parts[1:3]) if len(parts) > 3 else (parts[1] if len(parts) > 1 else "Blender")
        pkg = parts[1] if len(parts) > 2 else ""
        if ext in ARCHIVE_EXTS:
            return "archive", sub, "archive"
        if ext == ".blend":
            return "blender", sub, "blend"
        if ext == ".blend1":
            return "blender", sub, "blend_backup"
        if ext in (".obj", ".fbx", ".gltf", ".glb"):
            return "blender", sub, "model"
        if ext in IMAGE_EXTS:
            if pkg and "Mountain" in pkg:
                return "blender", sub, "terrain_texture"
            return "blender", sub, "texture"
        if ext in HDR_EXTS:
            return "blender", sub, "terrain_heightmap" if pkg and "Mountain" in pkg else "hdri"
        if ext in VIDEO_EXTS:
            return "blender", sub, "tutorial_video"
        if ext == ".pdf":
            return "blender", sub, "document"
        return "blender", sub, "auxiliary"

    if top == "PNG":
        sub = "/".join(parts[1:3]) if len(parts) > 3 else (parts[1] if len(parts) > 1 else "PNG")
        if ext in ARCHIVE_EXTS:
            return "archive", "PNG/ASTRA-Space Pack", "archive"
        if ext in VIDEO_EXTS:
            return "vfx", sub, "space_video"
        if ext in IMAGE_EXTS:
            return "vfx", sub, "space_image"
        return "vfx", sub, "auxiliary"

    if top == "Music":
        sub = "/".join(parts[1:-1]) if len(parts) > 2 else "Music"
        if ext in ARCHIVE_EXTS:
            return "archive", sub, "archive"
        if ext in AUDIO_EXTS:
            return "audio", sub, "audio"
        return "audio", sub, "auxiliary"

    if top == "分镜头脚本":
        if ext in (".ai",):
            return "script", "分镜头脚本", "vector_ai"
        if ext in IMAGE_EXTS:
            return "script", "分镜头脚本", "image"
        return "script", "分镜头脚本", "auxiliary"

    if ext in ARCHIVE_EXTS:
        return "archive", top, "archive"
    return "other", top, "other"


# ---------------------------------------------------------------------------
# 元数据读取（Pillow / OpenEXR / OpenCV / PyAV 延迟导入）
# ---------------------------------------------------------------------------

def _openexr():
    import OpenEXR  # type: ignore
    return OpenEXR


def _pil():
    from PIL import Image  # type: ignore
    return Image


def _tiff_ifd_dims(path, max_ifds=50):
    """只读 TIFF/DNG 的 IFD 与 SubIFD，返回所有 (w,h)。seek 读取，不载入整文件。"""
    try:
        with open(path, "rb") as f:
            hdr = f.read(8)
            if len(hdr) < 8 or hdr[:2] not in (b"II", b"MM"):
                return None
            bo = "<" if hdr[:2] == b"II" else ">"
            if struct_unpack_h(bo, hdr, 2) != 42:
                return None
            offsets = [struct_unpack_i(bo, hdr, 4)]
            seen = set()
            out = []
            while offsets and len(seen) < max_ifds:
                off = offsets.pop(0)
                if not off or off in seen:
                    continue
                seen.add(off)
                f.seek(off)
                raw = f.read(2)
                if len(raw) < 2:
                    continue
                n = struct_unpack_h(bo, raw, 0)
                if n > 1000:
                    continue
                raw = f.read(n * 12 + 4)
                info = {}
                for i in range(n):
                    p = i * 12
                    if p + 12 > len(raw):
                        break
                    tag, typ, cnt = struct_unpack_h(bo, raw, p), struct_unpack_h(bo, raw, p + 2), struct_unpack_i(bo, raw, p + 4)
                    if tag in (256, 257, 330):
                        info[tag] = (typ, cnt, raw[p + 8:p + 12])

                def _val(entry):
                    typ, cnt, v = entry
                    if typ == 3 and cnt == 1:
                        return struct_unpack_h(bo, v, 0)
                    if typ == 4 and cnt == 1:
                        return struct_unpack_i(bo, v, 0)
                    return None

                if 256 in info and 257 in info:
                    wv, hv = _val(info[256]), _val(info[257])
                    if wv and hv:
                        out.append((wv, hv))
                if 330 in info:
                    typ, cnt, v = info[330]
                    if typ == 4:
                        if cnt == 1:
                            offsets.append(struct_unpack_i(bo, v, 0))
                        elif cnt <= 16:
                            so = struct_unpack_i(bo, v, 0)
                            f.seek(so)
                            arr = f.read(cnt * 4)
                            if len(arr) == cnt * 4:
                                offsets.extend(struct_unpack_i(bo, arr, k * 4) for k in range(cnt))
                nxt = raw[n * 12:n * 12 + 4]
                if len(nxt) == 4:
                    no = struct_unpack_i(bo, nxt, 0)
                    if no:
                        offsets.append(no)
            return out
    except OSError:
        return None


def struct_unpack_h(bo, data, off):
    return struct.unpack_from(bo + "H", data, off)[0]


def struct_unpack_i(bo, data, off):
    return struct.unpack_from(bo + "I", data, off)[0]


PIL_MODES = {
    "L": ("L", 8), "LA": ("LA", 8), "RGB": ("RGB", 8), "RGBA": ("RGBA", 8),
    "CMYK": ("CMYK", 8), "P": ("P", 8), "1": ("L", 1), "I": ("L", 32),
    "I;16": ("L", 16), "I;16B": ("L", 16), "I;16L": ("L", 16), "F": ("L", 32),
    "LAB": ("LAB", 8), "YCbCr": ("YCbCr", 8), "PA": ("PA", 8),
}


def read_metadata(rec):
    """读取文件头/旁车元数据并写回 rec。单个文件失败只记录错误，不抛出。"""
    p = rec["abs_path"]
    ext = rec["ext"].lower()
    kind = rec["kind"]
    name = rec["name"]
    low = rec["rel_path"].lower()

    try:
        if rec["category"] == "sky" and kind == "hdri":
            if ext == ".exr" or _is_openexr_file(p):
                _read_exr(rec, p, fallback_format="HDR (OpenEXR 容器)" if ext != ".exr" else "EXR")
            elif ext == ".hdr":
                _read_hdr(rec, p)
            else:
                rec["format"] = ext.lstrip(".").upper()
                rec["format_source"] = "ext"
        elif ext == ".dng":
            _read_dng(rec, p)
        elif ext in IMAGE_EXTS:
            _read_pil_image(rec, p)
        elif ext in (".wav",):
            _read_wav(rec, p)
        elif ext in (".mp3", ".flac", ".aac", ".m4a", ".ogg") or (ext in VIDEO_EXTS and kind in ("space_video",)):
            _read_av(rec, p)
        elif ext in VIDEO_EXTS:
            _read_av(rec, p)
        elif kind == "sidecar" and rec["category"] == "fab":
            _read_fab_json(rec, p)
        elif kind == "metadata" and rec["category"] == "c4d":
            _read_c4d_meta(rec, p)
        elif kind == "asset_database" and name == "asset.info":
            _read_asset_info(rec, p)
        elif ext == ".ai":
            _read_ai(rec, p)
        elif ext == ".c4d":
            rec["format"] = "Cinema 4D scene"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "C4D 工程内容未解析，需 Cinema 4D 原软件"
        elif ext == ".mat":
            rec["format"] = "Cinema 4D material (.mat)"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "C4D 材质内容未解析，需 Cinema 4D 原软件"
        elif ext == ".blend":
            rec["format"] = "Blender scene"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "Blender 工程内容未解析；需 Blender 打开"
        elif ext == ".blend1":
            rec["format"] = "Blender backup (.blend1)"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "Blender 备份文件，仅登记路径"
        elif ext == ".obj":
            rec["format"] = "Wavefront OBJ mesh"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "模型内容未解析（仅登记路径、大小与修改时间）"
        elif ext == ".zip":
            rec["format"] = "ZIP archive"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "压缩档仅登记，未解包"
        elif ext == ".fbx":
            rec["format"] = "FBX mesh"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "模型内容未解析（仅登记路径、大小与修改时间）"
        elif ext in ARCHIVE_EXTS:
            rec["format"] = ext.lstrip(".").upper() + " archive"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "压缩档仅登记，未解包"
        elif ext == ".pdf":
            rec["format"] = "PDF"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "PDF 内容未解析"
        elif ext == ".url":
            rec["format"] = "Windows shortcut (.url)"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "未打开快捷方式"
        elif ext == ".txt":
            rec["format"] = "TXT"
            rec["format_source"] = "ext"
            rec["parse_skipped"] = "文本内容未解析"
        elif ext == ".gif":
            _read_pil_image(rec, p)
        else:
            if ext:
                rec["format"] = ext.lstrip(".").upper()
                rec["format_source"] = "ext"
            if rec.get("kind") in ("meta", "auxiliary", "database", "metadata"):
                rec["parse_skipped"] = rec.get("parse_skipped") or "非媒体/元数据文件，仅登记路径"
                if rec.get("kind") == "metadata" and rec["category"] == "fab":
                    rec["parse_skipped"] = "Fab 缓存元数据，未解析"
    except Exception as e:  # 单个坏文件不阻断全库
        rec["status"] = "unreadable"
        add_error(rec, f"{type(e).__name__}: {e}")


def _is_openexr_file(path):
    try:
        with open(path, "rb") as f:
            head = f.read(4)
        return head == b"\x76\x2f\x31\x01"
    except OSError:
        return False


def _read_exr(rec, path, fallback_format="EXR"):
    ox = _openexr()
    inf = ox.InputFile(path)
    try:
        hdr = inf.header()
        dw = hdr.get("dataWindow")
        if dw is None:
            raise ValueError("EXR 缺少 dataWindow")
        w = int(dw.max.x - dw.min.x + 1)
        h = int(dw.max.y - dw.min.y + 1)
        if w <= 0 or h <= 0:
            raise ValueError("EXR dataWindow 尺寸无效")
        rec["resolution"] = [w, h]
        rec["resolution_source"] = "exr_header"
        chans = hdr.get("channels") or {}
        if not chans:
            raise ValueError("EXR 缺少 channels")
        names = list(chans.keys())
        order = {"R": 0, "G": 1, "B": 2, "A": 3, "Y": 4, "X": 5, "Z": 6}
        names_sorted = sorted(names, key=lambda n: (order.get(n, 50), n))
        rec["channels"] = "".join(names_sorted)
        rec["channels_source"] = "exr_header" if names else ""
        types = []
        for ch in chans.values():
            s = str(ch).split()[0].upper()
            types.append(s)
        if types:
            rec["bit_depth"] = 16 if "HALF" in types else (32 if "FLOAT" in types or "UINT" in types else None)
        comp = str(hdr.get("compression", ""))
        m = re.search(r"([A-Z0-9_]+)_COMPRESSION", comp)
        comp_name = m.group(1) if m else ""
        if comp_name == "NO":
            comp_name = "NONE"
        ptype = types[0] if types else ""
        rec["format"] = fallback_format + (" " + ptype if ptype else "") + (" " + comp_name if comp_name else "")
        rec["format_source"] = "exr_header"
    finally:
        try:
            inf.close()
        except Exception:
            pass


def _read_hdr(rec, path):
    with open(path, "rb") as f:
        head = f.read(4096)
    if not (head.startswith(b"#?RADIANCE") or head.startswith(b"#?RGBE")):
        raise ValueError("HDR 文件头不是 Radiance/RGBE")
    m = re.search(rb"[+-]Y\s+(\d+)\s+[+-]X\s+(\d+)", head)
    if not m:
        raise ValueError("HDR 文件头未找到分辨率")
    h, w = int(m.group(1)), int(m.group(2))
    rec["resolution"] = [w, h]
    rec["resolution_source"] = "hdr_header"
    rec["channels"] = "RGB"
    rec["channels_source"] = "hdr_header"
    rec["bit_depth"] = 32
    fmt = "HDR RGBE"
    if b"FORMAT=32-bit_rle_rgbe" in head:
        fmt = "HDR RGBE (32-bit RLE)"
    rec["format"] = fmt
    rec["format_source"] = "hdr_header"


def _read_dng(rec, path):
    dims = _tiff_ifd_dims(path)
    if not dims:
        raise ValueError("TIFF/DNG IFD 未解析出尺寸")
    w, h = max(dims, key=lambda wh: wh[0] * wh[1])
    rec["resolution"] = [w, h]
    rec["resolution_source"] = "tiff_header"
    rec["format"] = "DNG (TIFF/RAW)"
    rec["format_source"] = "tiff_header"
    rec["channels"] = ""
    rec["bit_depth"] = None


def _read_pil_image(rec, path):
    import warnings
    Image = _pil()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", getattr(Image, "DecompressionBombWarning", Warning))
        with Image.open(path) as im:
            w, h = im.size
            mode = im.mode
            fmt = im.format or rec["ext"].lstrip(".").upper()
            n_frames = getattr(im, "n_frames", 1)
    ch, bits = PIL_MODES.get(mode, (mode, None))
    rec["resolution"] = [int(w), int(h)]
    rec["resolution_source"] = "pil_header"
    rec["channels"] = ch
    rec["channels_source"] = "pil_header"
    rec["bit_depth"] = bits
    rec["format"] = f"{fmt} {mode}"
    if n_frames and n_frames > 1:
        rec["format"] += f" ({n_frames} frames)"
    rec["format_source"] = "pil_header"


def _read_wav(rec, path):
    import wave
    with wave.open(path, "rb") as w:
        nch, rate, nframes, sampwidth = w.getnchannels(), w.getframerate(), w.getnframes(), w.getsampwidth()
    rec["channels"] = str(nch)
    rec["channels_source"] = "wave_header"
    rec["sample_rate"] = int(rate)
    rec["bit_depth"] = int(sampwidth * 8)
    rec["duration"] = round(nframes / float(rate), 3) if rate else None
    rec["format"] = f"WAV PCM {sampwidth * 8}-bit {rate} Hz {nch}ch"
    rec["format_source"] = "wave_header"


def _read_av(rec, path):
    try:
        import av  # type: ignore
    except Exception as e:
        rec["parse_skipped"] = "缺少 PyAV，视频/音频头未读取"
        add_error(rec, f"PyAV 不可用: {e}")
        return
    with av.open(path) as c:
        dur = float(c.duration) / 1_000_000 if c.duration else None
        if c.streams.video:
            vs = c.streams.video[0]
            cc = vs.codec_context
            rec["resolution"] = [int(cc.width), int(cc.height)]
            rec["resolution_source"] = "av_header"
            try:
                rec["fps"] = round(float(vs.average_rate), 3) if vs.average_rate else None
            except Exception:
                rec["fps"] = None
            if dur is None:
                try:
                    if vs.duration and vs.time_base:
                        dur = float(vs.duration * vs.time_base)
                except Exception:
                    pass
            rec["duration"] = round(dur, 3) if dur is not None else None
            codec = cc.name or ""
            rec["format"] = f"{rec['ext'].lstrip('.').upper()} {codec}".strip()
            rec["format_source"] = "av_header"
            rec["extra"]["has_audio"] = bool(c.streams.audio)
            rec["extra"]["video_codec"] = codec
        elif c.streams.audio:
            au = c.streams.audio[0]
            ac = au.codec_context
            rec["channels"] = str(ac.channels) if ac.channels else ""
            rec["channels_source"] = "av_header" if ac.channels else ""
            try:
                rec["sample_rate"] = int(ac.sample_rate) if ac.sample_rate else None
            except Exception:
                rec["sample_rate"] = None
            rec["duration"] = round(dur, 3) if dur is not None else None
            codec = (ac.name or "").replace("float", "")
            rec["format"] = f"{rec['ext'].lstrip('.').upper()} {codec}".strip()
            rec["format_source"] = "av_header"
            rec["extra"]["audio_codec"] = codec
        else:
            rec["format"] = rec["ext"].lstrip(".").upper()
            rec["format_source"] = "ext"


def _read_fab_json(rec, path):
    with open(path, "r", encoding="utf-8-sig") as f:
        d = json.load(f)
    name = d.get("name") or ""
    fid = d.get("id") or ""
    tags = [str(t) for t in (d.get("tags") or [])]
    sem = d.get("semanticTags") or {}
    sem_words = []
    if isinstance(sem, dict):
        for k in ("asset_type", "contains", "descriptive", "color", "environment", "material", "name", "3d_mesh"):
            v = sem.get(k)
            if isinstance(v, list):
                sem_words.extend(str(x) for x in v if isinstance(x, (str, int, float)))
            elif isinstance(v, str):
                sem_words.append(v)
    info = {
        "id": fid,
        "name": name,
        "tags": tags,
        "semantic_words": sorted(set(sem_words))[:80],
        "highest_available_res": d.get("highest_available_res"),
        "texture_type": d.get("texture_type"),
        "map_roles": sorted({str(m.get("type")) for m in (d.get("maps") or []) if isinstance(m, dict) and m.get("type")}),
        "campaign": (d.get("pack") or {}).get("name") if isinstance(d.get("pack"), dict) else None,
    }
    rec["extra"]["fab_info"] = info
    rec["format"] = "Fab asset JSON"
    rec["format_source"] = "json"
    rec["parse_skipped"] = ""


def _read_c4d_meta(rec, path):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        txt = f.read(200000)
    # strings_en-US.meta 里同时含字段名和值，取含中文或形如渲染设置的字符串值
    strings = re.findall(r'"content"\s*:\s*"([^"]{1,120})"', txt)
    cands = [s for s in strings if re.search(r"[\u4e00-\u9fff]", s)]
    # 排除 JSON 键名形态的内容，保留最靠后的中文值（name 字段）
    title = ""
    if cands:
        # strings_en-US.meta 通常最后一个是名称
        title = cands[-1]
    rec["extra"]["c4d_title"] = title
    rec["format"] = "Cinema 4D asset metadata (Maxon JSON)"
    rec["format_source"] = "json"
    if title:
        rec["channel_label"] = title
    rec["parse_skipped"] = "C4D 二进制/内部对象结构未解析，仅提取名称等文本线索；需原软件确认"


def _read_asset_info(rec, path):
    try:
        with open(path, "rb") as f:
            raw = f.read(256)
        txt = raw.decode("utf-8", errors="replace")
        rec["extra"]["asset_info_text"] = txt.replace("\r", "").replace("\n", " | ")[:200]
        m = re.search(r"(net\.maxon\.assettype\.[\w.]+)", txt)
        if m:
            rec["extra"]["maxon_asset_type"] = m.group(1)
            rec["format"] = "Maxon " + m.group(1)
            rec["format_source"] = "header"
        rec["parse_skipped"] = "Maxon 资产数据库条目，需 Cinema 4D / Maxon 原软件读取"
    except OSError as e:
        rec["errors"].append(f"{type(e).__name__}: {e}")


def _read_ai(rec, path):
    with open(path, "rb") as f:
        head = f.read(16)
    if head.startswith(b"%PDF"):
        rec["format"] = "Adobe Illustrator (PDF-compatible)"
    elif head.startswith(b"%!PS"):
        rec["format"] = "Adobe Illustrator (PostScript)"
    else:
        rec["format"] = "Adobe Illustrator"
    rec["format_source"] = "magic"
    rec["parse_skipped"] = "AI 画面尺寸与矢量内容未解析，需 Illustrator"


# ---------------------------------------------------------------------------
# 通道角色解析（材质集 / Fab / 3d66Mat）
# ---------------------------------------------------------------------------

CN_CHANNELS = {
    "不透明度": "opacity",
    "反射": "reflection",
    "反射光泽度": "roughness",
    "法线": "normal",
    "漫反射": "basecolor",
    "置换": "displacement",
    "高度": "height",
    "粗糙度": "roughness",
    "金属度": "metallic",
    "ao": "ao",
    "环境遮蔽": "ao",
    "光泽度": "gloss",
}

FAB_CHANNEL_ORDER = [
    "Billboard_BaseColor", "Billboard_Normal", "Billboard_Opacity", "Billboard_Translucency",
    "BaseColor", "Normal", "Roughness", "AO", "Bump", "Cavity", "Displacement", "Gloss",
    "Specular", "Opacity", "Translucency",
]
FAB_CHANNEL_ROLE = {
    "Billboard_BaseColor": "billboard_basecolor",
    "Billboard_Normal": "billboard_normal",
    "Billboard_Opacity": "billboard_opacity",
    "Billboard_Translucency": "billboard_translucency",
    "BaseColor": "basecolor", "Normal": "normal", "Roughness": "roughness", "AO": "ao",
    "Bump": "bump", "Cavity": "cavity", "Displacement": "displacement", "Gloss": "gloss",
    "Specular": "specular", "Opacity": "opacity", "Translucency": "translucency",
}
ROLE_ORDER = ["basecolor", "normal", "roughness", "ao", "bump", "cavity", "displacement", "gloss",
              "specular", "reflection", "opacity", "translucency", "height", "metallic",
              "billboard_basecolor", "billboard_normal", "billboard_opacity", "billboard_translucency"]

RE_3D66 = re.compile(r"^(3d66Mat-\d+)-(.+?)-maps-(\d+)(\.[^.]+)$", re.IGNORECASE)


def parse_3d66_name(name):
    m = RE_3D66.match(name)
    if not m:
        return None
    prefix, cn, idx, suffix = m.groups()
    role = CN_CHANNELS.get(cn, "")
    return {
        "material_prefix": prefix,
        "channel_label": cn,
        "channel_role": role,
        "maps_index": idx,
        "original_suffix": name[len(prefix):],
        "suffix_ext": suffix,
    }


def parse_fab_texture_name(name, asset_display_names=()):
    stem, ext = os.path.splitext(name)
    # 先匹配 Billboard 变体
    for cn in FAB_CHANNEL_ORDER:
        if cn.startswith("Billboard"):
            m = re.search(r"(?:^|_)(" + re.escape(cn) + r")$", stem)
            if m:
                # original_suffix: 从通道词所在 token 起（含分辨率前缀）保留
                parts = stem.split("_")
                # 找到通道词起始 token 索引
                tokens = cn.split("_")
                for i in range(len(parts) - len(tokens) + 1):
                    if parts[i:i + len(tokens)] == tokens:
                        orig = "_".join(parts[i:]) + ext
                        return {"channel_label": cn, "channel_role": FAB_CHANNEL_ROLE[cn],
                                "original_suffix": orig}
    for cn in FAB_CHANNEL_ORDER:
        if cn.startswith("Billboard"):
            continue
        m = re.search(r"(?:^|_)(" + re.escape(cn) + r")$", stem)
        if m:
            parts = stem.split("_")
            tokens = cn.split("_")
            for i in range(len(parts) - len(tokens) + 1):
                if parts[i:i + len(tokens)] == tokens:
                    # 尽量保留 分辨率/billboard 类前缀（如 4K、Mid_2K）
                    start = i
                    if start >= 1 and re.fullmatch(r"\d+[Kk]|[0-9]+[kK]|High|Mid|Low|[\d]+[Kk]_?[A-Za-z]*", parts[start - 1]):
                        start = i - 1
                    orig = "_".join(parts[start:]) + ext
                    return {"channel_label": cn, "channel_role": FAB_CHANNEL_ROLE[cn],
                            "original_suffix": orig}
    return None


# ---------------------------------------------------------------------------
# 文件遍历（不跟随链接/联接/重解析点）
# ---------------------------------------------------------------------------

def walk_root(root: Path):
    files = []
    issues = []
    stack = [(str(root), "")]
    while stack:
        abs_dir, rel_dir = stack.pop()
        try:
            entries = list(os.scandir(abs_dir))
        except OSError as e:
            issues.append({"scope": "dir", "rel_path": rel_dir or ".", "reason": f"目录不可读: {type(e).__name__}: {e}"})
            continue
        for entry in entries:
            rel = entry.name if not rel_dir else rel_dir + "/" + entry.name
            try:
                st = entry.stat(follow_symlinks=False)
                is_reparse = bool(getattr(st, "st_file_attributes", 0) & REPARSE_FLAG) or entry.is_symlink()
                if is_reparse:
                    try:
                        is_dir = stat_mod.S_ISDIR(st.st_mode) or entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_dir = False
                    issues.append({"scope": "link", "rel_path": rel, "reason": "符号链接/目录联接/重解析点，未跟随" + ("（目录）" if is_dir else "（文件）")})
                    continue
                if stat_mod.S_ISDIR(st.st_mode):
                    stack.append((entry.path, rel))
                elif stat_mod.S_ISREG(st.st_mode):
                    files.append((entry.path, rel, st))
                else:
                    issues.append({"scope": "file", "rel_path": rel, "reason": "非普通文件（设备/管道等），跳过"})
            except OSError as e:
                issues.append({"scope": "file", "rel_path": rel, "reason": f"stat 失败: {type(e).__name__}: {e}"})
    files.sort(key=lambda x: x[1].lower())
    return files, issues


# ---------------------------------------------------------------------------
# 组构建：动画序列 / 编号组 / 材质集 / Fab 资产
# ---------------------------------------------------------------------------

RE_NUMBERED = re.compile(r"^(.*?)(\d+)(\.[^.]+)$")


def _base_fields(rel, abs_path, st, root):
    name = rel.rsplit("/", 1)[-1]
    ext = os.path.splitext(name)[1].lower()
    category, subcategory, kind = classify(rel, name, ext)
    rec = new_record()
    rec.update({
        "rel_path": rel,
        "abs_path": abs_path,
        "root": str(root),
        "name": name,
        "ext": ext,
        "bytes": int(st.st_size),
        "mtime": iso_mtime(st.st_mtime),
        "mtime_ns": int(st.st_mtime_ns),
        "category": category,
        "subcategory": subcategory,
        "kind": kind,
    })
    return rec


def _template_from(rel, prefix, width, ext_text):
    d = rel.rsplit("/", 1)[0] if "/" in rel else ""
    stem = prefix + ("%0" + str(width) + "d") + ext_text
    return (d + "/" + stem) if d else stem


def _numbered_candidates(recs):
    buckets = {}
    for rec in recs:
        if rec["name"] == ".DS_Store":
            continue
        m = RE_NUMBERED.match(rec["name"])
        if not m:
            continue
        prefix, digits, ext_text = m.groups()
        if len(digits) > 8:
            continue
        d = rec["rel_path"].rsplit("/", 1)[0] if "/" in rec["rel_path"] else ""
        buckets.setdefault((d, prefix, len(digits), ext_text.lower()), []).append((int(digits), rec))
    out = []
    for (d, prefix, width, ext_key), items in buckets.items():
        if len(items) < 3:
            continue
        nums = sorted({n for n, _ in items})
        if len(nums) != len(items):  # 编号重复，不归组
            continue
        span = nums[-1] - nums[0] + 1
        if span > len(nums) + max(2, len(nums) // 3):
            continue
        out.append(((d, prefix, width, ext_key), items, nums))
    return out


def build_groups(recs):
    """给每条 rec 写入分组字段，返回 (groups, materials)。原地修改 recs。
    主组优先级：动态序列 > 3d66 材质集 > Fab 资产 > 编号文件组；编号组总是记录在 numbered_group_id。"""
    for rec in recs:
        for k in ("group_id", "group_kind", "group_role", "numbered_group_id", "sequence_id",
                  "material_id", "channel_role", "channel_label", "original_suffix", "normal_direction",
                  "fab_asset_key", "fab_source", "fab_cache", "fab_backup", "fab_role", "importable",
                  "search_extra", "preview_id", "preview_path", "preview_kind", "sky_analysis",
                  "preview_package", "panorama"):
            v = DEFAULTS.get(k)
            if isinstance(v, list):
                v = []
            elif isinstance(v, dict):
                v = {}
            rec[k] = v

    groups = {}
    materials = {}
    primary = {}

    def set_primary(rec, gid, kind, role):
        if primary.get(rec["rel_path"]):
            return
        primary[rec["rel_path"]] = gid
        rec["group_id"] = gid
        rec["group_kind"] = kind
        rec["group_role"] = role

    # ---- 1. 编号组 / 动画序列 -------------------------------------------
    numbered_groups = {}
    for key, items, nums in _numbered_candidates(recs):
        d, prefix, width, ext_key = key
        items_sorted = sorted(items, key=lambda x: x[0])
        first_rec = items_sorted[0][1]
        last_rec = items_sorted[-1][1]
        ext_text = os.path.splitext(first_rec["name"])[1]
        nums_set = set(nums)
        missing = [n for n in range(nums[0], nums[-1] + 1) if n not in nums_set]
        is_anim = all(r["category"] == "water" and r["kind"] == "water_sequence_frame" for _, r in items_sorted)
        dir_name = d.rsplit("/", 1)[-1] if d else ""
        gid = ("seq:" if is_anim else "num:") + (d or ".") + "/" + prefix + "#" + str(width) + ext_key
        gname = dir_name if (is_anim and dir_name) else (prefix + "#" * width + ext_text)
        template = _template_from(first_rec["rel_path"], prefix, width, ext_text)
        members = [r["rel_path"] for _, r in items_sorted]
        info = {
            "group_id": gid,
            "kind": "animation_sequence" if is_anim else "numbered_group",
            "name": gname,
            "category": first_rec["category"],
            "number_width": width,
            "first_frame": nums[0],
            "last_frame": nums[-1],
            "count": len(nums),
            "span": nums[-1] - nums[0] + 1,
            "missing_count": len(missing),
            "missing_frames": missing[:100],
            "template": template,
            "example_file": first_rec["rel_path"],
            "first_file": first_rec["rel_path"],
            "last_file": last_rec["rel_path"],
            "sample_files": [items_sorted[0][1]["rel_path"],
                             items_sorted[len(items_sorted) // 2][1]["rel_path"],
                             last_rec["rel_path"]],
            "members": members,
        }
        if is_anim:
            pool = next((c for c in ("Caribbean", "Ocean", "Lake", "Shore", "Pool") if c in gname), "")
            disp = next((c for c in ("Water_VDisp", "Water_Disp") if c in gname), "")
            info.update({
                "water_body": pool,
                "displacement_type": disp,
                "fps": None,
                "max_number": max(nums),
                "note": "FIGMENT WATER 水波纹位移贴图动态序列帧（索引按实际连续编号统计，最大编号 " + str(max(nums)) + "）；不是天空素材",
            })
            groups[gid] = info
            for n, rec in items_sorted:
                rec["group_id"] = gid
                rec["group_kind"] = "animation_sequence"
                rec["group_role"] = "frame"
                rec["sequence_id"] = gid
                rec["numbered_group_id"] = gid
                primary[rec["rel_path"]] = gid
                rec["search_extra"].append(gname)
                rec["search_extra"].append("sequence 序列 动态序列帧")
                if pool:
                    rec["search_extra"].append(pool)
                if disp:
                    rec["search_extra"].append(disp.replace("_", " "))
        else:
            info["note"] = "编号文件组（同前后缀连续编号），不是动画序列；保留逐文件记录"
            if first_rec["category"] == "sky":
                info["note"] = "同包固定编号天空变体组（独立编号，不是动画序列）"
            numbered_groups[gid] = info
            for n, rec in items_sorted:
                rec["numbered_group_id"] = gid
                rec["search_extra"].append(gname)

    # ---- 2. 3d66Mat 材质集 ----------------------------------------------
    mat_dirs = {}
    for rec in recs:
        info = parse_3d66_name(rec["name"])
        if info and rec["category"] in ("texture", "pbr"):
            d = rec["rel_path"].rsplit("/", 1)[0] if "/" in rec["rel_path"] else ""
            mat_dirs.setdefault(d, []).append(rec)
    for d, items in mat_dirs.items():
        if len(items) < 2:
            continue
        mid = "mat:" + d
        name = d.rsplit("/", 1)[-1] if d else "material"
        files_in_set = [r for r in recs if (r["rel_path"].rsplit("/", 1)[0] if "/" in r["rel_path"] else "") == d]
        channels = {}
        for rec in files_in_set:
            info = parse_3d66_name(rec["name"])
            if not info:
                continue
            role = info["channel_role"] or "other"
            rec["channel_role"] = role
            rec["channel_label"] = info["channel_label"]
            rec["original_suffix"] = info["original_suffix"]
            if role == "normal":
                rec["normal_direction"] = "unknown"
            channels.setdefault(role, {"role": role, "label": info["channel_label"], "files": []})
            channels[role]["files"].append({
                "rel_path": rec["rel_path"], "abs_path": rec["abs_path"],
                "original_suffix": info["original_suffix"], "channel_label": info["channel_label"],
                "maps_index": info["maps_index"], "bytes": rec["bytes"],
                "resolution": rec["resolution"], "ext": rec["ext"],
            })
        ch_list = []
        for role in sorted(channels, key=lambda r: (ROLE_ORDER.index(r) if r in ROLE_ORDER else 99, r)):
            c = channels[role]
            c["normal_direction"] = "unknown" if role == "normal" else None
            ch_list.append(c)
        mat_info = {
            "material_id": mid,
            "group_id": mid,
            "kind": "material_set",
            "name": name,
            "category": files_in_set[0]["category"],
            "source": "3d66Mat PBR 材质集（按原始通道后缀归并）",
            "source_dir": d,
            "subcategory": files_in_set[0]["subcategory"],
            "channels": ch_list,
            "normal_direction": "unknown",
            "project_files": [
                {"rel_path": r["rel_path"], "abs_path": r["abs_path"], "ext": r["ext"], "kind": r["kind"]}
                for r in files_in_set if not parse_3d66_name(r["name"])
            ],
            "member_count": len(files_in_set),
            "notes": "normal_direction 为 unknown：未从法线像素判定 DirectX/OpenGL 方向；原始通道后缀保留在 original_suffix",
        }
        materials[mid] = mat_info
        groups[mid] = mat_info
        for rec in files_in_set:
            set_primary(rec, mid, "material_set", rec.get("channel_role") or "auxiliary")
            rec["material_id"] = mid
            if not rec["channel_role"]:
                rec["group_role"] = "project_file"
            rec["search_extra"].extend([name, files_in_set[0]["subcategory"]])
            if rec["channel_label"]:
                rec["search_extra"].append(rec["channel_label"])
            if rec["channel_role"]:
                rec["search_extra"].append(rec["channel_role"])

    # ---- 3. Fab 资产 -----------------------------------------------------
    fab_assets = {}
    for rec in recs:
        if rec["category"] != "fab":
            continue
        parts = rec["rel_path"].split("/")
        if len(parts) >= 4 and parts[1] == "VaultCache":
            if parts[2] != "FabLibrary":
                continue
            asset_dir = parts[3]
            key = "VaultCache/FabLibrary/" + asset_dir
            source = "cache"
        elif len(parts) >= 2:
            asset_dir = parts[1]
            key = asset_dir
            source = "direct"
        else:
            continue
        fab_assets.setdefault(key, {"dir": asset_dir, "source": source, "recs": []})["recs"].append(rec)

    for key, adata in fab_assets.items():
        gid = "fab:" + key
        members = adata["recs"]
        asset_dir = adata["dir"]
        display = asset_dir.rsplit("-", 1)[0] if "-" in asset_dir else asset_dir
        short_id = asset_dir.rsplit("-", 1)[-1] if "-" in asset_dir else ""
        tags = []
        fab_info = None
        channels = {}
        models = []
        sidecars = []
        importable_count = 0
        is_cache = adata["source"] == "cache"
        for rec in members:
            backup = "备份" in rec["rel_path"] or "@" in rec["name"]
            rec["fab_asset_key"] = key
            rec["fab_source"] = adata["source"]
            rec["fab_cache"] = is_cache
            rec["fab_backup"] = backup
            ext = rec["ext"]
            role = "other"
            if rec["kind"] == "sidecar":
                role = "sidecar"
                sidecars.append(rec["rel_path"])
                if rec.get("extra", {}).get("fab_info"):
                    fab_info = rec["extra"]["fab_info"]
            elif rec["kind"] == "thumbnail":
                role = "thumbnail"
            elif rec["kind"] == "metadata":
                role = "metadata"
            elif rec["kind"] == "model" or ext in FAB_MODEL_EXTS:
                role = "model"
                models.append({"rel_path": rec["rel_path"], "abs_path": rec["abs_path"], "ext": ext})
            elif ext in FAB_TEX_EXTS:
                role = "texture"
                channel_info = parse_fab_texture_name(rec["name"])
                if channel_info:
                    rec["channel_role"] = channel_info["channel_role"]
                    rec["channel_label"] = channel_info["channel_label"]
                    rec["original_suffix"] = channel_info["original_suffix"]
                    if channel_info["channel_role"] in ("normal", "billboard_normal"):
                        rec["normal_direction"] = "unknown"
                    channels.setdefault(channel_info["channel_role"], {
                        "role": channel_info["channel_role"], "label": channel_info["channel_label"], "files": []})
                    channels[channel_info["channel_role"]]["files"].append({
                        "rel_path": rec["rel_path"], "abs_path": rec["abs_path"],
                        "original_suffix": channel_info["original_suffix"],
                        "channel_label": channel_info["channel_label"],
                        "bytes": rec["bytes"], "resolution": rec["resolution"], "ext": ext,
                    })
            rec["fab_role"] = role
            can_import = (not is_cache) and (not backup) and role in ("texture", "model")
            rec["importable"] = bool(can_import)
            if can_import:
                importable_count += 1
            rec["search_extra"].extend([asset_dir, short_id])
            if is_cache:
                rec["search_extra"].append("VaultCache FabLibrary cache 缓存")
        if fab_info:
            display = fab_info.get("name") or display
            short_id = fab_info.get("id") or short_id
            tags = sorted(set(list(fab_info.get("tags") or []) + list(fab_info.get("semantic_words") or [])))
        ch_list = []
        for role in sorted(channels, key=lambda r: (ROLE_ORDER.index(r) if r in ROLE_ORDER else 99, r)):
            c = channels[role]
            c["normal_direction"] = "unknown" if role in ("normal", "billboard_normal") else None
            ch_list.append(c)
        for rec in members:
            set_primary(rec, gid, "fab_asset", rec["fab_role"])
            rec["material_id"] = gid
            rec["search_extra"].extend([display, short_id, rec["fab_role"]])
        info = {
            "group_id": gid,
            "material_id": gid,
            "kind": "fab_asset",
            "name": display,
            "asset_dir": asset_dir,
            "short_id": short_id,
            "category": "fab",
            "fab_source": adata["source"],
            "fab_cache": is_cache,
            "importable_count": importable_count,
            "channels": ch_list,
            "models": models,
            "sidecars": sidecars,
            "tags": tags[:120],
            "member_count": len(members),
            "normal_direction": "unknown",
            "notes": (
                "VaultCache/FabLibrary 缓存资产：不是可直接导入的目录，优先使用同名直接资产；"
                if is_cache else "Fab 直接资产目录，贴图/FBX 可直接导入；JSON 为 Fab 元数据旁车。"
            ),
            "member_rel_paths": sorted(r["rel_path"] for r in members),
        }
        materials[gid] = info
        groups[gid] = info
        # 组级检索词：Fab 标签/通道词放在组上，成员文件不必各自重复
        ch_terms = " ".join(
            f"{c.get('label', '')} {c.get('role', '')} " + " ".join(f.get("original_suffix", "") for f in c.get("files", []))
            for c in ch_list
        )
        info["search_text"] = " ".join(str(x) for x in [display, asset_dir, short_id, "fab", ch_terms] + tags if x).lower()

    # ---- 4. 编号文件组：只给还没有主组的文件设主组 ----------------
    for gid, info in numbered_groups.items():
        groups[gid] = info
        for rel in info["members"]:
            rec = next((r for r in recs if r["rel_path"] == rel), None)
            if rec is not None:
                set_primary(rec, gid, "numbered_group", "variant")

    # 不属于任何组时给稳定回退 group_id，便于统一查询
    for rec in recs:
        if not rec["group_id"]:
            rec["group_id"] = "file:" + rec["rel_path"]
            rec["group_kind"] = "single"
            rec["group_role"] = "single"
    return groups, materials


def _group_summary(info):
    """写 groups.json 的概要：去掉巨大成员列表，保留逐文件可追溯的关联字段。"""
    out = {k: v for k, v in info.items() if k not in ("members", "member_rel_paths")}
    if "members" in info:
        out["members_count"] = len(info["members"])
    if "member_rel_paths" in info:
        out["members_count"] = len(info["member_rel_paths"])
    return out


# ---------------------------------------------------------------------------
# 检索词
# ---------------------------------------------------------------------------

def make_search_text(rec, group_info=None):
    parts = [
        rec.get("name", ""), rec.get("rel_path", ""), rec.get("category", ""),
        rec.get("subcategory", ""), rec.get("kind", ""), rec.get("channel_label", ""),
        rec.get("channel_role", ""), rec.get("original_suffix", ""), rec.get("format", ""),
        CATEGORY_LABELS.get(rec.get("category", ""), ""),
    ]
    parts.extend(str(x) for x in rec.get("search_extra") or [])
    extra = rec.get("extra") or {}
    if extra.get("fab_info"):
        fi = extra["fab_info"]
        parts.extend([str(fi.get("name") or ""), str(fi.get("id") or "")])
        parts.extend(fi.get("tags") or [])
        parts.extend(fi.get("semantic_words") or [])
        parts.extend(fi.get("map_roles") or [])
    if extra.get("c4d_title"):
        parts.append(str(extra["c4d_title"]))
    text = " ".join(str(p) for p in parts if p).lower()
    return re.sub(r"\s+", " ", text)


# ---------------------------------------------------------------------------
# 数据库与导出
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE files (
    rel_path TEXT PRIMARY KEY,
    abs_path TEXT,
    category TEXT,
    subcategory TEXT,
    kind TEXT,
    name TEXT,
    ext TEXT,
    bytes INTEGER,
    mtime TEXT,
    resolution_w INTEGER,
    resolution_h INTEGER,
    channels TEXT,
    format TEXT,
    group_id TEXT,
    group_kind TEXT,
    sequence_id TEXT,
    material_id TEXT,
    preview_id TEXT,
    preview_path TEXT,
    preview_kind TEXT,
    status TEXT,
    search_text TEXT,
    json TEXT
);
CREATE INDEX idx_files_category ON files(category);
CREATE INDEX idx_files_group ON files(group_id);
CREATE INDEX idx_files_sequence ON files(sequence_id);
CREATE INDEX idx_files_preview ON files(preview_id);
CREATE TABLE groups (group_id TEXT PRIMARY KEY, kind TEXT, name TEXT, category TEXT, json TEXT);
CREATE INDEX idx_groups_kind ON groups(kind);
CREATE TABLE materials (material_id TEXT PRIMARY KEY, name TEXT, category TEXT, source_dir TEXT, json TEXT);
CREATE TABLE issues (scope TEXT, rel_path TEXT, reason TEXT);
"""


def write_db_temp(tmp_path: Path, recs, groups, materials, issues, meta):
    if tmp_path.exists():
        tmp_path.unlink()
    con = sqlite3.connect(str(tmp_path))
    try:
        con.executescript(SCHEMA)
        con.executemany(
            "INSERT INTO files (rel_path, abs_path, category, subcategory, kind, name, ext, bytes, mtime, resolution_w, resolution_h, channels, format, group_id, group_kind, sequence_id, material_id, preview_id, preview_path, preview_kind, status, search_text, json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(
                r["rel_path"], r["abs_path"], r["category"], r["subcategory"], r["kind"], r["name"],
                r["ext"], r["bytes"], r["mtime"],
                (r["resolution"][0] if r.get("resolution") else None),
                (r["resolution"][1] if r.get("resolution") else None),
                r["channels"], r["format"], r["group_id"], r["group_kind"], r["sequence_id"],
                r["material_id"], r["preview_id"], r["preview_path"], r["preview_kind"],
                r["status"], r["search_text"], json.dumps(r, ensure_ascii=False),
            ) for r in recs],
        )
        con.executemany(
            "INSERT INTO groups (group_id, kind, name, category, json) VALUES (?,?,?,?,?)",
            [(g["group_id"], g["kind"], g["name"], g["category"], json.dumps(g, ensure_ascii=False)) for g in groups.values()],
        )
        con.executemany(
            "INSERT INTO materials (material_id, name, category, source_dir, json) VALUES (?,?,?,?,?)",
            [(m["material_id"], m["name"], m.get("category", ""), m.get("source_dir", m.get("asset_dir", "")), json.dumps(m, ensure_ascii=False)) for m in materials.values()],
        )
        con.executemany(
            "INSERT INTO issues (scope, rel_path, reason) VALUES (?,?,?)",
            [(i.get("scope", ""), i.get("rel_path", ""), i.get("reason", "")) for i in issues],
        )
        con.executemany("INSERT INTO meta (key, value) VALUES (?,?)",
                        [(k, v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)) for k, v in meta.items()])
        con.commit()
    finally:
        con.close()


def write_text_atomic(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def export_jsonl_from_db(con, path: Path):
    tmp = path.with_name(path.name + ".tmp")
    n = 0
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for (j,) in con.execute("SELECT json FROM files ORDER BY rel_path"):
            f.write(j + "\n")
            n += 1
    os.replace(tmp, path)
    return n


def export_sidecars(con, data_dir: Path):
    paths = manifest_paths(data_dir)
    groups = []
    for (j,) in con.execute("SELECT json FROM groups ORDER BY kind, group_id"):
        groups.append(_group_summary(json.loads(j)))
    write_text_atomic(paths["groups"], json.dumps({"groups": groups}, ensure_ascii=False, indent=1))
    mats = []
    for (j,) in con.execute("SELECT json FROM materials ORDER BY material_id"):
        mats.append(_group_summary(json.loads(j)))
    write_text_atomic(paths["materials"], json.dumps({"materials": mats}, ensure_ascii=False, indent=1))


def read_old_index(db_path: Path):
    """返回 (old_files_by_rel, old_meta) 或 (None, {})。只读，不修改。"""
    if not db_path.exists():
        return None, {}
    try:
        con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        try:
            meta_rows = con.execute("SELECT key, value FROM meta").fetchall()
            meta = {k: v for k, v in meta_rows}
            if meta.get("index_version") != str(INDEX_VERSION):
                return None, meta
            old = {}
            for (j,) in con.execute("SELECT json FROM files"):
                r = json.loads(j)
                old[r["rel_path"]] = r
            return old, meta
        finally:
            con.close()
    except Exception:
        return None, {}


def load_preview_map(data_dir: Path):
    p = manifest_paths(data_dir)["sky_json"]
    if not p.exists():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return {e["source_rel"]: e for e in d.get("previews", [])}
    except Exception:
        return {}


def apply_previews(recs, data_dir: Path):
    """把已生成的预览映射回写到文件记录（仅当源文件指纹匹配）。返回应用条数。"""
    pmap = load_preview_map(data_dir)
    if not pmap:
        return 0
    n = 0
    for rec in recs:
        e = pmap.get(rec["rel_path"])
        if not e:
            continue
        if e.get("source_size") != rec["bytes"] or e.get("source_mtime_ns") != rec["mtime_ns"]:
            continue
        _apply_preview_entry(rec, e)
        n += 1
    return n


def _apply_preview_entry(rec, e):
    rec["preview_id"] = e.get("preview_id", "")
    rec["preview_path"] = e.get("preview_abs", "")
    rec["preview_kind"] = e.get("preview_kind", "")
    rec["sky_analysis"] = e.get("brightest")
    rec["preview_package"] = e.get("package", "")
    rec["panorama"] = e.get("panorama", None)
    # search text 加入预览编号（SK-001 / sk001）
    if rec["preview_id"]:
        extra = rec.setdefault("search_extra", [])
        for tok in (rec["preview_id"].lower(), rec["preview_id"].lower().replace("-", "")):
            if tok not in extra:
                extra.append(tok)
        rec["search_text"] = make_search_text(rec)


# ---------------------------------------------------------------------------
# 盘点报告
# ---------------------------------------------------------------------------

def write_report(data_dir: Path):
    paths = manifest_paths(data_dir)
    if not paths["db"].exists():
        return
    con = sqlite3.connect(str(paths["db"]))
    try:
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
        last = json.loads(meta.get("last_scan", "{}"))
        cat_rows = con.execute("SELECT category, COUNT(*), SUM(bytes) FROM files GROUP BY category ORDER BY COUNT(*) DESC").fetchall()
        ext_rows = con.execute("SELECT ext, COUNT(*) FROM files GROUP BY ext ORDER BY COUNT(*) DESC LIMIT 12").fetchall()
        status_rows = con.execute("SELECT status, COUNT(*) FROM files GROUP BY status").fetchall()
        fmt_rows = con.execute("SELECT format, COUNT(*) FROM files WHERE format != '' GROUP BY format ORDER BY COUNT(*) DESC LIMIT 8").fetchall()
        group_rows = con.execute("SELECT kind, COUNT(*) FROM groups GROUP BY kind").fetchall()
        total = con.execute("SELECT COUNT(*), COALESCE(SUM(bytes),0) FROM files").fetchone()
        skipped_parse = con.execute("SELECT COUNT(*) FROM files WHERE json LIKE '%\"parse_skipped\": \"%' AND json NOT LIKE '%\"parse_skipped\": \"\"%'").fetchone()[0]
        issues = con.execute("SELECT scope, rel_path, reason FROM issues LIMIT 40").fetchall()
        issue_count = con.execute("SELECT COUNT(*) FROM issues").fetchone()[0]
        previews = con.execute("SELECT COUNT(*) FROM files WHERE preview_id != ''").fetchone()[0]
        unreadable = con.execute("SELECT rel_path, json FROM files WHERE status != 'ok' ORDER BY rel_path LIMIT 12").fetchall()
        seqs = con.execute("SELECT json FROM groups WHERE kind = 'animation_sequence' ORDER BY name").fetchall()
        mat_count = con.execute("SELECT COUNT(*) FROM materials WHERE json LIKE '%\"kind\": \"material_set\"%'").fetchone()[0]
        fab_count = con.execute("SELECT COUNT(*) FROM materials WHERE json LIKE '%\"kind\": \"fab_asset\"%'").fetchone()[0]
        next_preview = meta.get("next_preview_no", "")
        root = meta.get("root", "")
        kind_rows = con.execute("SELECT kind, COUNT(*) FROM files GROUP BY kind ORDER BY COUNT(*) DESC LIMIT 20").fetchall()
        pbr_files = con.execute("SELECT rel_path FROM files WHERE category IN ('pbr','texture') AND json LIKE '%\"channel_role\": \"%' ORDER BY rel_path").fetchall()
        fab_direct = con.execute("SELECT COUNT(*) FROM files WHERE json LIKE '%\"fab_source\": \"direct\"%'").fetchone()[0]
        fab_cache = con.execute("SELECT COUNT(*) FROM files WHERE json LIKE '%\"fab_source\": \"cache\"%'").fetchone()[0]
        unparsed_cats = con.execute("SELECT category, COUNT(*) FROM files WHERE json LIKE '%\"parse_skipped\": \"%' AND json NOT LIKE '%\"parse_skipped\": \"\"%' GROUP BY category ORDER BY COUNT(*) DESC").fetchall()
        unparsed_kinds = con.execute("SELECT kind, COUNT(*) FROM files WHERE json LIKE '%\"parse_skipped\": \"%' AND json NOT LIKE '%\"parse_skipped\": \"\"%' AND category NOT IN ('water','sky') GROUP BY kind ORDER BY COUNT(*) DESC").fetchall()
    finally:
        con.close()

    lines = ["# C4D_Ku 本机素材库盘点", ""]
    lines.append(f"- 根目录：`{root}`（只读，未写回）")
    lines.append(f"- 文件总数：{total[0]}，合计 {human_size(total[1])}；数据：`{paths['db']}`、`{paths['jsonl']}`")
    if last:
        lines.append(f"- 最近扫描：{last.get('finished_at', '')}，耗时 {last.get('seconds', '')} 秒；"
                     f"复用 {last.get('reused', '')}，新解析 {last.get('parsed', '')}（新增 {last.get('added', '')} / 修改 {last.get('modified', '')}），删除 {last.get('removed', '')}，"
                     f"跳过链接/联接 {last.get('skipped_links', '')}")
    lines.append("")
    lines.append("## 类别")
    lines.append("")
    lines.append("| 类别 | 文件数 | 大小 |")
    lines.append("| --- | ---: | ---: |")
    for cat, n, b in cat_rows:
        lines.append(f"| {cat}（{CATEGORY_LABELS.get(cat, '')}） | {n} | {human_size(b or 0)} |")
    lines.append("")
    lines.append("## 格式（前 12 扩展名 / 前 8 格式）")
    lines.append("")
    lines.append("- 扩展名：" + "，".join(f"{e or '(无)'} {n}" for e, n in ext_rows))
    lines.append("- 格式：" + "，".join(f"{f} {n}" for f, n in fmt_rows))
    lines.append("")
    lines.append("## 分组")
    lines.append("")
    gd = dict(group_rows)
    lines.append(f"- 动画序列组：{gd.get('animation_sequence', 0)}；编号文件组（非动画）：{gd.get('numbered_group', 0)}；"
                 f"材质集：{mat_count}；Fab 资产：{fab_count}")
    for (j,) in seqs:
        g = json.loads(j)
        lines.append(f"  - {g['name']}：{g['count']} 帧，{g['first_frame']}..{g['last_frame']}，缺 {g['missing_count']}，"
                     f"模板 `{g['template']}`，{g.get('water_body', '')} {g.get('displacement_type', '')}")
    lines.append("")
    lines.append("## 天空预览")
    lines.append("")
    try:
        next_n = int(next_preview)
    except (TypeError, ValueError):
        next_n = 0
    lines.append(f"- 带预览编号的天空原件：{previews}（已分配编号至 SK-{str(next_n - 1).zfill(3) if next_n > 1 else '000'}）")
    lines.append(f"- 页面：`{paths['sky_html']}`；编号/原件映射：`{paths['sky_json']}`；缓存缩图：`{paths['thumbs']}`")
    lines.append("- 编号反查：`search SK-001`（或 `search sk001`）返回对应原件与预览路径。最亮方向只是亮度峰值位置，不判定为太阳。")
    lines.append("")
    lines.append("## 类型细分")
    lines.append("")
    lines.append("- 文件 kind：" + "，".join(f"{k} {n}" for k, n in kind_rows))
    lines.append(f"- Fab：直接资产 {fab_direct} 个文件；VaultCache/FabLibrary 缓存 {fab_cache} 个文件（缓存归并进同名 Fab 资产，缓存文件 importable=false）")
    lines.append("- PBR/纹理通道文件：")
    for (rel,) in pbr_files[:40]:
        lines.append(f"  - `{rel}`")
    lines.append("")
    lines.append("## 无法读取 / 跳过范围")
    lines.append("")
    lines.append("- 状态：" + "，".join(f"{s} {n}" for s, n in status_rows))
    lines.append(f"- 仅登记路径、未解析内容的文件（parse_skipped）：{skipped_parse}")
    lines.append(f"- 扫描问题记录：{issue_count} 条（链接/联接跳过 {last.get('skipped_links', '')}）")
    for scope, rel, reason in issues[:15]:
        lines.append(f"  - [{scope}] `{rel}`：{reason}")
    if unreadable:
        lines.append("- 元数据读取失败样例：")
        for rel, rec_json in unreadable:
            try:
                r = json.loads(rec_json)
                errs = r.get("errors") or []
                msg = "; ".join(errs) if isinstance(errs, list) else str(errs)
                if not msg:
                    msg = r.get("parse_skipped", "")
            except Exception:
                msg = str(rec_json)
            lines.append(f"  - `{rel}`：{msg}")
    lines.append("- 未解析（仅登记路径/元数据）按类别：" + "，".join(f"{c} {n}" for c, n in unparsed_cats))
    lines.append("- 水波纹/天空的帧与贴图本体按序列/缩图说明使用，未逐文件解析；其余类别未解析的 kind：" + "，".join(f"{k} {n}" for k, n in unparsed_kinds))
    lines.append("")
    lines.append("## 说明")
    lines.append("")
    lines.append("- 原始库只读：不改名、不移动、不删除、不写回、不生成旁车文件，不运行库内程序/快捷方式；不跟随符号链接、目录联接和重解析点。")
    lines.append("- 元数据区分来源：`resolution_source` / `channels_source` / `format_source` 取 `exr_header`、`hdr_header`、`pil_header`、`tiff_header`、`av_header`、`wave_header`、`json`、`header`、`magic`、`ext`；未知值为 null 或空串。")
    lines.append("- 动画序列仅认 `Tex/水波纹/动态序列帧` 下的连续编号帧；天空编号、背板连拍、LOD、贴图编号等记为编号文件组（numbered_group），不是动画序列。")
    lines.append("- C4D 二进制数据库/预设、DNG RAW 渲染、压缩包、模型几何内容仅登记和读取头部/文本线索，需原软件。")
    lines.append("- 缓存、缩略图、绝对路径清单与报告只保存在本机 `tasks/_cache/`，不入 Git；本机授权不等于允许对外再分发。")
    write_text_atomic(paths["report"], "\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------

def cmd_scan(args):
    root = Path(args.root).resolve()
    data_dir = Path(args.data).resolve()
    paths = manifest_paths(data_dir)
    if not root.is_dir():
        print(f"错误：根目录不存在或不可读：{root}；保留上次索引不动。", file=sys.stderr)
        return 1
    t0 = time.perf_counter()
    data_dir.mkdir(parents=True, exist_ok=True)
    old_files, old_meta = (None, {}) if args.force else read_old_index(paths["db"])
    if args.force:
        old_files, old_meta = None, old_meta
    files, issues = walk_root(root)
    skipped_links = sum(1 for i in issues if i["scope"] == "link")
    recs = []
    reused = added = modified = parsed = 0
    old_keys = set(old_files.keys()) if old_files else set()
    new_keys = set()
    last_progress = time.perf_counter()
    for idx, (abs_path, rel, st) in enumerate(files):
        base = _base_fields(rel, abs_path, st, root)
        new_keys.add(rel)
        oldrec = old_files.get(rel) if old_files else None
        if (oldrec and oldrec.get("bytes") == st.st_size and oldrec.get("mtime_ns") == int(st.st_mtime_ns)
                and oldrec.get("reader_version") == READER_VERSION):
            rec = dict(oldrec)
            rec["abs_path"] = base["abs_path"]
            rec["root"] = base["root"]
            rec["mtime"] = base["mtime"]
            rec["mtime_ns"] = base["mtime_ns"]
            rec["bytes"] = base["bytes"]
            rec["name"] = base["name"]
            rec["ext"] = base["ext"]
            rec["category"] = base["category"]
            rec["subcategory"] = base["subcategory"]
            rec["kind"] = base["kind"]
            reused += 1
        else:
            rec = base
            read_metadata(rec)
            parsed += 1
            if args.force and oldrec is not None:
                pass  # --force 重解析全部：不计入新增/修改
            elif oldrec is None:
                added += 1
            else:
                modified += 1
        recs.append(rec)
        if not args.quiet and (idx + 1) % 500 == 0:
            print(f"  扫描进度 {idx + 1}/{len(files)}（复用 {reused}，新解析 {parsed}）", file=sys.stderr)
    removed = len(old_keys - new_keys) if old_files else 0
    try:
        import warnings
        warnings.simplefilter("ignore", getattr(_pil(), "DecompressionBombWarning", Warning))
    except Exception:
        pass
    safe_parse = len(recs)
    # 分组（基于当前文件集重建）
    groups, materials = build_groups(recs)
    # 检索词
    for rec in recs:
        rec["search_text"] = make_search_text(rec)
    preview_applied = apply_previews(recs, data_dir)
    # 写库（临时库成功后原子替换；失败保留上次成功索引）
    scan_seconds = round(time.perf_counter() - t0, 2)
    meta = dict(old_meta) if old_meta else {}
    meta.update({
        "index_version": str(INDEX_VERSION),
        "root": str(root),
        "data_dir": str(data_dir),
        "last_scan": {
            "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "seconds": scan_seconds,
            "total": len(recs), "reused": reused, "parsed": parsed,
            "added": added, "modified": modified, "removed": removed,
            "skipped_links": skipped_links, "issues": len(issues),
            "full_rescan": bool(args.force),
        },
        "next_preview_no": meta.get("next_preview_no", 1),
    })
    tmp_db = paths["db"].with_name("index.sqlite.tmp")
    try:
        write_db_temp(tmp_db, recs, groups, materials, issues, meta)
        # 校验临时库可读后再替换
        chk = sqlite3.connect(str(tmp_db))
        n_chk = chk.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        chk.close()
        if n_chk != len(recs):
            raise RuntimeError(f"临时索引行数不符：{n_chk} != {len(recs)}")
        os.replace(tmp_db, paths["db"])
    except Exception as e:
        try:
            if tmp_db.exists():
                tmp_db.unlink()
        except OSError:
            pass
        print(f"错误：写入索引失败：{type(e).__name__}: {e}；保留上次成功索引。", file=sys.stderr)
        return 1
    con = sqlite3.connect(str(paths["db"]))
    try:
        export_jsonl_from_db(con, paths["jsonl"])
        export_sidecars(con, data_dir)
    finally:
        con.close()
    try:
        write_report(data_dir)
    except Exception as e:
        print(f"警告：报告写入失败：{e}", file=sys.stderr)
    total_seconds = round(time.perf_counter() - t0, 2)
    summary = {
        "root": str(root), "data_dir": str(data_dir),
        "files": len(recs), "reused": reused, "parsed": parsed,
        "added": added, "modified": modified, "removed": removed,
        "skipped_links": skipped_links, "issues": len(issues),
        "groups": {k: sum(1 for g in groups.values() if g["kind"] == k) for k in sorted({g["kind"] for g in groups.values()})},
        "previews_applied": preview_applied,
        "seconds": total_seconds, "scan_seconds": scan_seconds,
        "db": str(paths["db"]), "jsonl": str(paths["jsonl"]), "report": str(paths["report"]),
    }
    print(f"扫描完成：{len(recs)} 个文件，复用 {reused}，解析 {parsed}（新增 {added}，修改 {modified}），删除 {removed}；跳过链接/联接 {skipped_links}；耗时 {total_seconds} 秒。")
    print("数据：" + str(paths["db"]))
    print("JSONL：" + str(paths["jsonl"]))
    print("报告：" + str(paths["report"]))
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------

def expand_query_token(token):
    """把一个原始查询词展开成 alias 候选；返回 (候选列表, 是否拆成多个词项)。"""
    low = token.lower()
    # 预览编号：SK-012 / sk012 / SK012 → sk-012 + sk012（两者都在 search_text 里）
    m = re.fullmatch(r"(?i)sk[-_ ]?(\d+)", token)
    if m:
        return [["sk-" + m.group(1).zfill(3), "sk" + m.group(1).zfill(3)]], False
    if low in ALIASES:
        return [[token] + ALIASES[low]], False
    # 含下划线/数字的复合词（如 Morning_05）不拆别名，保持精确
    if "_" in token or any(ch.isdigit() for ch in token) or not re.search(r"[\u4e00-\u9fff]", token):
        return [["morning" in low and token or token]], False
    # 中文无空格长词：尝试按词典子串拆成多个词项
    matched = []
    rest = token
    keys = sorted([k for k in ALIASES if re.search(r"[\u4e00-\u9fff]", k) and len(k) >= 2], key=len, reverse=True)
    i = 0
    pieces = []
    while i < len(token):
        found = None
        for k in keys:
            if token.startswith(k, i):
                found = k
                break
        if found:
            pieces.append(found)
            i += len(found)
        else:
            # 找下一个可匹配词，未匹配的字并入邻近
            j = i + 1
            while j < len(token) and not any(token.startswith(k, j) for k in keys):
                j += 1
            if j < len(token):
                # 剩余前缀并入下一个由词典匹配的词；此处直接跳过该字
                i = j
            else:
                break
    if len(pieces) >= 2:
        return [[p] + ALIASES.get(p, []) for p in pieces], True
    return [[token]], False


def build_term_groups(query):
    raw_tokens = [t for t in re.split(r"\s+", query.strip()) if t]
    groups = []
    for tok in raw_tokens:
        subs, split = expand_query_token(tok)
        for cand in subs:
            # 去重并降低空项
            seen = []
            for c in cand:
                c = c.strip().lower() if c.strip().isascii() else c.strip()
                if c and c not in seen:
                    seen.append(c)
            if seen:
                groups.append(seen)
    return raw_tokens, groups


def priority_adjust(rec):
    adj = 0.0
    low = rec["rel_path"].lower()
    ext = rec["ext"]
    if "thumbnail" in low or rec["kind"] == "thumbnail":
        adj -= 4.0
    if rec["name"].lower().endswith("_sm.exr") or rec["name"].lower().endswith("_sm.hdr"):
        adj -= 4.0
    if rec["kind"] in ("backplate_jpg", "backplate_preview", "backplate_raw"):
        adj -= 1.5
    if rec["category"] == "fab":
        if "vaultcache" in low or rec.get("fab_cache"):
            adj -= 2.5
        if rec.get("fab_backup"):
            adj -= 2.0
    if rec["status"] != "ok":
        adj -= 3.0
    if ext in ARCHIVE_EXTS or rec["category"] in ("archive",):
        adj -= 2.0
    if rec["category"] == "c4d" and rec["kind"] == "asset_database":
        adj -= 0.5
    if rec["category"] == "sky" and rec["kind"] == "hdri":
        adj += 1.0
    if rec["category"] == "water" and rec["kind"] == "water_sequence_frame":
        adj += 0.5
    if rec["category"] == "texture" and rec["kind"] == "texture" and rec["name"].upper().startswith("T_"):
        adj += 1.0
    if rec["category"] == "blender" and rec["kind"] == "blend_backup":
        adj -= 1.5
    if rec["category"] == "fab" and rec["kind"] == "sidecar":
        adj -= 1.0
    if rec["kind"] in ("meta", "doc", "shortcut", "auxiliary"):
        adj -= 0.5
    return adj


def score_record(rec, raw_tokens, term_groups, group=None):
    name_l = rec["name"].lower()
    path_l = rec["rel_path"].lower()
    stext = rec.get("search_text", "").lower()
    gtext = (group or {}).get("search_text", "")
    if gtext:
        stext = stext + " " + gtext
    cat = (rec.get("category", "") + " " + rec.get("kind", "") + " " + rec.get("format", "")).lower()
    total = 0.0
    covered = 0
    matched = []
    for group in term_groups:
        best = 0.0
        best_term = None
        for idx, term in enumerate(group):
            tl = term.lower()
            if not tl:
                continue
            w = 0.0
            if match_text(name_l, tl):
                w = 8.0 if idx == 0 else 6.0
            elif match_text(path_l, tl):
                w = 4.0 if idx == 0 else 3.0
            elif tl in stext:
                w = 2.5
            elif match_text(cat, tl):
                w = 2.0
            else:
                continue
            if idx == 0:
                w += 1.0
            if w > best:
                best, best_term = w, term
        if best > 0:
            total += best
            covered += 1
            matched.append(best_term)
    if total <= 0:
        return 0.0, []
    total += 18.0 * covered
    if covered == len(term_groups):
        total += 6.0
    stem = os.path.splitext(name_l)[0]
    low_raw = {t.lower() for t in raw_tokens}
    for raw in raw_tokens:
        rl = raw.lower()
        if rl and rl in name_l:
            total += 3.0 if (stem == rl or name_l == rl) else 1.5
    if low_raw & SKY_DOMAIN_TOKENS and rec["category"] == "sky":
        total += 4.0
    if low_raw & MATERIAL_DOMAIN_TOKENS and rec["category"] in ("texture", "pbr", "fab"):
        total += 3.0
    if low_raw & WATER_DOMAIN_TOKENS and rec["category"] == "water":
        total += 4.0
    if low_raw & {"木纹", "wood", "muwen"} and rec["category"] in ("texture", "pbr", "fab", "blender") and rec["kind"] not in ("blend_backup",):
        total += 4.0
    if low_raw & {"古代渔村", "渔村", "watervillage"} and "古代渔村" in rec["rel_path"]:
        total += 6.0
        if rec["kind"] in ("blend", "model"):
            total += 3.0
        if rec["kind"] == "auxiliary":
            total -= 1.0
    if low_raw & {"纸张", "paper"} and rec["category"] in ("texture", "pbr", "fab"):
        total += 3.0
    if low_raw & AUDIO_DOMAIN_TOKENS and rec["category"] == "audio":
        total += 3.0
    if low_raw & {"c4d", "预设", "渲染设置"} and rec["category"] == "c4d":
        total += 3.0
    return total + priority_adjust(rec), matched


def load_index(data_dir: Path):
    paths = manifest_paths(data_dir)
    if not paths["db"].exists():
        raise FileNotFoundError(f"索引不存在：{paths['db']}；请先运行 scan")
    con = sqlite3.connect(f"file:{paths['db'].as_posix()}?mode=ro", uri=True)
    try:
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
        recs = [json.loads(j) for (j,) in con.execute("SELECT json FROM files")]
        groups = {}
        for (j,) in con.execute("SELECT json FROM groups"):
            g = json.loads(j)
            groups[g["group_id"]] = g
    finally:
        con.close()
    return meta, recs, groups


def _role_sort(rec):
    role = rec.get("channel_role") or rec.get("fab_role") or ""
    return ROLE_ORDER.index(role) if role in ROLE_ORDER else 99


def _compact_file(rec):
    return {
        "rel_path": rec["rel_path"],
        "abs_path": rec["abs_path"],
        "name": rec["name"],
        "ext": rec["ext"],
        "bytes": rec["bytes"],
        "mtime": rec["mtime"],
        "category": rec["category"],
        "kind": rec["kind"],
        "role": rec.get("group_role") or rec.get("channel_role") or "",
        "channel_role": rec.get("channel_role", ""),
        "channel_label": rec.get("channel_label", ""),
        "original_suffix": rec.get("original_suffix", ""),
        "resolution": rec.get("resolution"),
        "resolution_source": rec.get("resolution_source", ""),
        "channels": rec.get("channels", ""),
        "format": rec.get("format", ""),
        "status": rec.get("status", "ok"),
        "errors": rec.get("errors", []),
        "group_id": rec.get("group_id", ""),
        "numbered_group_id": rec.get("numbered_group_id", ""),
    }


def _file_result(rec, score, matched, recs_by_rel, groups, offline):
    g = groups.get(rec.get("group_id", ""))
    res = _compact_file(rec)
    res.update({
        "kind": "file",
        "score": round(score, 2),
        "matched_terms": matched,
        "available": (not offline) and rec.get("status") == "ok",
        "preview_id": rec.get("preview_id", ""),
        "preview_path": rec.get("preview_path", ""),
        "preview_kind": rec.get("preview_kind", ""),
        "sky_analysis": rec.get("sky_analysis"),
        "parse_skipped": rec.get("parse_skipped", ""),
        "group": None,
    })
    # 附编号组/所属组摘要
    if g:
        res["group"] = {
            "group_id": g.get("group_id"), "kind": g.get("kind"), "name": g.get("name"),
            "count": g.get("count") or g.get("member_count"),
            "note": g.get("note", ""),
        }
    # 编号组内位置
    ngid = rec.get("numbered_group_id")
    if ngid and ngid in groups and groups[ngid].get("kind") == "numbered_group":
        ng = groups[ngid]
        m = RE_NUMBERED.match(rec["name"])
        if m:
            res["numbered_group"] = {
                "group_id": ngid, "name": ng.get("name"),
                "number": int(m.group(2)), "first_frame": ng.get("first_frame"),
                "last_frame": ng.get("last_frame"), "count": ng.get("count"),
                "template": ng.get("template"),
                "note": "编号文件组，非动画序列",
            }
    return res


def _sequence_result(group, best_rec, score, matched, recs_by_rel):
    seq = {k: group.get(k) for k in (
        "group_id", "name", "category", "first_frame", "last_frame", "count", "missing_count",
        "missing_frames", "template", "example_file", "first_file", "last_file", "sample_files",
        "number_width", "water_body", "displacement_type", "fps", "note",
    )}
    first = recs_by_rel.get(group["first_file"]) or best_rec
    last = recs_by_rel.get(group["last_file"]) or first
    res = _compact_file(first)
    res.update({
        "kind": "sequence",
        "score": round(score, 2),
        "matched_terms": matched,
        "available": True,
        "sequence": seq,
        "sequence_id": group["group_id"],
        "files_dir": first["rel_path"].rsplit("/", 1)[0] if "/" in first["rel_path"] else "",
        "example_file": group["example_file"],
        "first_file": group["first_file"],
        "last_file": group["last_file"],
        "example_abs_path": first["abs_path"],
        "last_abs_path": last["abs_path"],
        "member_count": group.get("count"),
        "preview_id": "", "preview_path": "", "preview_kind": "", "sky_analysis": None,
    })
    return res


def _material_result(group, best_rec, score, matched, recs_by_rel):
    is_fab = group.get("kind") == "fab_asset"
    material = {
        "material_id": group.get("material_id") or group.get("group_id"),
        "name": group.get("name"),
        "kind": group.get("kind"),
        "channels": group.get("channels", []),
        "normal_direction": group.get("normal_direction", "unknown"),
        "notes": group.get("notes", ""),
        "source_dir": group.get("source_dir", ""),
        "member_count": group.get("member_count"),
    }
    if is_fab:
        material.update({
            "asset_dir": group.get("asset_dir"), "short_id": group.get("short_id"),
            "fab_source": group.get("fab_source"), "fab_cache": group.get("fab_cache"),
            "importable_count": group.get("importable_count"),
            "models": group.get("models", []), "sidecars": group.get("sidecars", []),
            "tags": group.get("tags", []),
        })
    res = _compact_file(best_rec)
    res.update({
        "kind": "fab_asset" if is_fab else "material_set",
        "score": round(score, 2),
        "matched_terms": matched,
        "available": True,
        "material": material,
        "source_dir_abs": best_rec["abs_path"].rsplit("\\", 1)[0] if "\\" in best_rec["abs_path"] else "",
        "preview_id": "", "preview_path": "", "preview_kind": "", "sky_analysis": None,
    })
    # 材质集代表文件优先 basecolor（更直观），其余不变
    return res


def search_index(data_dir: Path, query: str, limit=6, category_filter="", root_override=""):
    t0 = time.perf_counter()
    meta, recs, groups = load_index(data_dir)
    index_root = meta.get("root", str(DEFAULT_ROOT))
    root_path = Path(index_root)
    if root_override:
        try:
            if Path(root_override).resolve() != root_path.resolve():
                raise ValueError(f"--root 与索引根目录不一致：{root_override} != {index_root}；请重新 scan 该根目录")
        except OSError:
            raise ValueError(f"--root 无效：{root_override}")
    offline = not root_path.is_dir()
    raw_tokens, term_groups = build_term_groups(query)
    if not term_groups:
        return {"query": query, "results": [], "count": 0, "elapsed_ms": 0.0, "offline": offline, "index_root": index_root}
    recs_by_rel = {r["rel_path"]: r for r in recs}
    scored = []
    for rec in recs:
        if category_filter and rec.get("category") != category_filter:
            continue
        g = groups.get(rec.get("group_id", ""))
        sc, matched = score_record(rec, raw_tokens, term_groups, g)
        if sc <= 0:
            continue
        agg_kind = g.get("kind") if (g and g.get("kind") in ("animation_sequence", "material_set", "fab_asset")) else None
        key = ("group", g["group_id"]) if agg_kind else ("file", rec["rel_path"])
        scored.append((sc, key, rec, matched, agg_kind, g))
    # 聚合：组内取最高分成员；每个组只出现一次
    best_by_key = {}
    for sc, key, rec, matched, agg_kind, g in scored:
        cur = best_by_key.get(key)
        if cur is None or sc > cur[0] or (sc == cur[0] and _role_sort(rec) < _role_sort(cur[1])):
            best_by_key[key] = (sc, rec, matched, agg_kind, g)
    results = []
    for key, (sc, rec, matched, agg_kind, g) in best_by_key.items():
        if agg_kind == "animation_sequence":
            results.append((_sequence_result(g, rec, sc, matched, recs_by_rel), sc))
        elif agg_kind in ("material_set", "fab_asset"):
            results.append((_material_result(g, rec, sc, matched, recs_by_rel), sc))
        else:
            results.append((_file_result(rec, sc, matched, recs_by_rel, groups, offline), sc))
    results.sort(key=lambda x: (-x[1], x[0].get("abs_path", "").lower()))
    total_candidates = len(best_by_key)
    results = [r for r, _ in results[:limit]]
    elapsed = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "query": query,
        "limit": limit,
        "count": len(results),
        "total_candidates": total_candidates,
        "elapsed_ms": elapsed,
        "offline": offline,
        "index_root": index_root,
        "index_files": len(recs),
        "results": results,
    }


def format_result_text(idx, r):
    lines = []
    kind = r.get("kind")
    cat = r.get("category", "")
    cat_label = CATEGORY_LABELS.get(cat, cat)
    head = f"{idx}. "
    if kind == "sequence":
        s = r["sequence"]
        head += f"[动态序列] {s['name']}  {s['count']} 帧 ({s['first_frame']}..{s['last_frame']})，缺 {s['missing_count']}"
        if s.get("water_body"):
            head += f"；水体 {s['water_body']}；{s.get('displacement_type', '')}"
        lines.append(head)
        lines.append(f"   示例帧: {r['example_abs_path']}")
        lines.append(f"   首/末帧: {r['first_file']} / {r['last_file']}")
        lines.append(f"   路径模板: {s['template']}")
        if s.get("missing_frames"):
            lines.append(f"   缺帧号: {s['missing_frames']}")
        lines.append(f"   所属组: {s['group_id']}；匹配: {', '.join(r.get('matched_terms', []))}；分数 {r.get('score')}")
    elif kind in ("material_set", "fab_asset"):
        m = r["material"]
        if kind == "fab_asset":
            src = "VaultCache 缓存" if m.get("fab_cache") else "直接资产"
            head += f"[Fab 资产·{src}] {m.get('name')} (短 ID {m.get('short_id')})，{m.get('member_count')} 个文件"
        else:
            head += f"[材质集] {m.get('name')}（{cat_label}），{m.get('member_count')} 个文件"
        lines.append(head)
        lines.append(f"   目录: {r['source_dir_abs']}")
        chs = []
        for c in m.get("channels", []):
            files = c.get("files", [])
            suffix = files[0].get("original_suffix", "") if files else ""
            chs.append(f"{c.get('label')}({c.get('role')})×{len(files)} [{suffix}]")
        lines.append("   通道: " + ("；".join(chs) if chs else "（无通道识别）"))
        if kind == "fab_asset" and m.get("models"):
            lines.append(f"   模型: {len(m['models'])} 个 FBX/模型文件；可直接导入 {m.get('importable_count')} 个")
        lines.append(f"   法线方向: {m.get('normal_direction', 'unknown')}；匹配: {', '.join(r.get('matched_terms', []))}；分数 {r.get('score')}")
    else:
        label = f"{cat_label}"
        if cat == "sky":
            label += {"hdri": "·HDRI", "thumbnail": "·缩略图", "backplate_raw": "·背板 RAW", "backplate_preview": "·背板 JPG"}.get(r.get("kind", ""), "·" + str(r.get("kind", "")))
        else:
            label += "·" + str(r.get("kind", ""))
        head += f"[{label}] {r['name']}"
        if r.get("preview_id"):
            head += f"  {r['preview_id']}"
        lines.append(head)
        lines.append(f"   路径: {r['abs_path']}")
        facts = []
        if r.get("resolution"):
            facts.append(f"{r['resolution'][0]}x{r['resolution'][1]} ({r.get('resolution_source', '')})")
        if r.get("format"):
            facts.append(r["format"])
        if r.get("channels"):
            facts.append(f"通道 {r['channels']}")
        facts.append(human_size(r.get("bytes", 0)))
        lines.append("   " + "；".join(facts))
        if r.get("channel_label") or r.get("original_suffix"):
            lines.append(f"   通道: {r.get('channel_label')}({r.get('channel_role')}) 后缀 {r.get('original_suffix')}" + (f"；法线方向: {r.get('normal_direction') or '未知'}" if r.get("channel_role") == "normal" else ""))
        if r.get("preview_id"):
            pk = "现成预览" if r.get("preview_kind") == "existing" else "缓存缩图"
            lines.append(f"   预览: {r.get('preview_path')} ({pk})")
            sa = r.get("sky_analysis") or {}
            if isinstance(sa, dict) and sa.get("brightest_azimuth_deg") is not None:
                lines.append(f"   最亮方向: 方位 {sa['brightest_azimuth_deg']}°，高度 {sa['brightest_elevation_deg']}°（亮度峰值，未判定太阳）")
            elif sa is None or (isinstance(sa, dict) and sa.get("note")):
                pass
        if r.get("numbered_group"):
            ng = r["numbered_group"]
            lines.append(f"   编号组: {ng['name']} 第 {ng['number']} 个（{ng['first_frame']}..{ng['last_frame']}，共 {ng['count']}；独立编号变体组，非动画序列）")
        elif r.get("group") and r["group"].get("kind") == "numbered_group":
            lines.append(f"   编号组: {r['group']['name']}（独立编号变体组，非动画序列）")
        if r.get("parse_skipped"):
            lines.append(f"   未解析: {r['parse_skipped']}")
        if r.get("errors"):
            lines.append(f"   错误: {'; '.join(r['errors'])}")
        if not r.get("available"):
            lines.append("   可用性: 原盘离线或元数据读取失败（仅缓存记录）")
        lines.append(f"   匹配: {', '.join(r.get('matched_terms', []))}；分数 {r.get('score')}")
    return "\n".join(lines)


def cmd_search(args):
    data_dir = Path(args.data).resolve()
    query = " ".join(args.query)
    try:
        if args.offset < 0 or args.limit < 1 or (args.fields and not args.json):
            raise ValueError("offset >= 0, limit > 0, --fields 需配合 --json")
        payload = search_index(data_dir, query, limit=args.limit+args.offset, category_filter=args.category or "", root_override=args.root or "")
        payload["results"] = payload["results"][args.offset:]
        payload.update(limit=args.limit, offset=args.offset, count=len(payload["results"]))
        if args.fields:
            fields = {s.strip() for s in args.fields.split(",")} | {"abs_path","rel_path","name","category"}
            payload["results"] = [{k:v for k,v in item.items() if k in fields} for item in payload["results"]]
    except Exception as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        return 0
    print(f"查询: {query}  |  结果 {args.offset+1}..{args.offset+payload['count']} / 候选 {payload['total_candidates']}  |  "
          f"索引文件 {payload['index_files']}  |  耗时 {payload['elapsed_ms']} ms" + ("  |  原盘离线：是（返回缓存）" if payload["offline"] else ""))
    if not payload["results"]:
        print("（无结果。可尝试更短的关键词或查看索引中的类别。）")
        return 0
    for i, r in enumerate(payload["results"], 1):
        print(format_result_text(i, r))
    return 0


# ---------------------------------------------------------------------------
# preview --category sky
# ---------------------------------------------------------------------------

def _package_rank(name):
    order = ["360Skies Insydium 3K", "Greyscalegorilla HDRI Pack Ultimate Skies 4k EXR",
             "PG Skies v5 - 20 HDRI", "HDRI Skies Pack 25", "CY", "Space and Planet HDRI"]
    return (order.index(name) if name in order else 99, name)


def _is_small_render(name):
    stem = os.path.splitext(name)[0].lower()
    return stem.endswith("_sm") or stem.endswith("_small") or stem.endswith("_thumb")


def _find_existing_thumb(rec, recs_by_rel):
    """查找同包现成全景缩图（不改名）。360Skies/GSG 的 Thumbnails 同名 jpg。"""
    rel = rec["rel_path"]
    parts = rel.split("/")
    if len(parts) < 3 or parts[0] != "HDIR":
        return ""
    stem = os.path.splitext(rec["name"])[0]
    candidates = []
    # sibling Thumbnails 目录：HDIR/<pkg>/<...>/HDRI(S)/x.exr -> HDIR/<pkg>/<...>/Thumbnails/x.jpg
    for i in range(len(parts) - 1, 1, -1):
        cand = "/".join(parts[:i] + ["Thumbnails", stem + ".jpg"])
        candidates.append(cand)
    # 同目录同名 jpg
    candidates.append("/".join(parts[:-1]) + "/" + stem + ".jpg")
    for c in candidates:
        r = recs_by_rel.get(c)
        if r is not None and r.get("kind") == "thumbnail":
            return r["rel_path"]
    # 直接查磁盘（缓存未含 thumb 索引的情况，例如手工增删）
    root = Path(rec["root"])
    for c in candidates:
        p = Path(rel_to_abs(root, c))
        if p.is_file():
            return c
    return ""


def _read_exr_array_small(path):
    import numpy as np
    ox = _openexr()
    f = ox.File(path, separate_channels=True)
    chs = f.channels()
    names = list(chs.keys())
    arrs = []
    for key in ("R", "G", "B"):
        if key in chs:
            arrs.append(chs[key].pixels)
    if not arrs and names:
        raw = chs[names[0]].pixels
        arrs = [raw, raw, raw]
    if len(arrs) == 1:
        arrs = arrs * 3
    smalls = []
    for raw in arrs[:3]:
        smalls.append(_block_downsample(raw, 640).astype(np.float32))
    del chs, f
    return np.stack(smalls, axis=-1)


def _read_hdr_array_small(path, rec):
    """读 HDR/EXR 线性 RGB 小图（宽度约 ≤640），返回 float32 (H,W,3) 或抛出异常。"""
    import numpy as np
    ext = rec["ext"].lower()
    if ext == ".exr":
        return _read_exr_array_small(path)
    if _is_openexr_file(path):
        return _read_exr_array_small(path)
    import cv2
    im = cv2.imread(path, cv2.IMREAD_ANYDEPTH | cv2.IMREAD_REDUCED_COLOR_4)
    if im is None:
        im = cv2.imread(path, cv2.IMREAD_ANYDEPTH)
    if im is None:
        raise ValueError("OpenCV 无法解码 HDR")
    if im.ndim == 2:
        im = np.stack([im, im, im], axis=-1)
    if im.shape[2] >= 4:
        im = im[:, :, :3]
    # OpenCV 返回 BGR
    rgb = im[:, :, ::-1].astype(np.float32, copy=True)
    rgb = rgb[:, :, :3]
    small = _block_downsample(rgb, 640)
    return small.astype(np.float32)


def _block_downsample(arr, target_w=640):
    import numpy as np
    h, w = arr.shape[:2]
    if w <= target_w:
        return arr.astype(np.float32) if arr.dtype != np.float32 else arr
    factor = max(1, int(round(w / target_w)))
    while factor > 1 and (h // factor) * 2 > (w // factor) * 2 + 2 and False:
        break
    th, tw = h // factor, w // factor
    crop = arr[:th * factor, :tw * factor]
    if crop.ndim == 2:
        small = crop.reshape(th, factor, tw, factor).mean(axis=(1, 3))
    else:
        small = crop.reshape(th, factor, tw, factor, crop.shape[2]).mean(axis=(1, 3))
    return small.astype(np.float32)


def _analyze_and_render(rec, out_jpg: Path):
    """读取 HDR 源，计算最亮方向并把色调映射缩图写到 out_jpg。返回 (analysis, thumb_info)。"""
    import numpy as np
    rgb = _read_hdr_array_small(rec["abs_path"], rec)
    rgb = np.nan_to_num(rgb, nan=0.0, posinf=0.0, neginf=0.0)
    rgb = np.clip(rgb, 0.0, None)
    H, W = rgb.shape[:2]
    lum = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
    max_l = float(lum.max()) if lum.size else 0.0
    p90 = float(np.percentile(lum, 90)) if lum.size else 0.0
    p999 = float(np.percentile(lum, 99.9)) if lum.size else 0.0
    scale = 1.0 / p90 if p90 > 1e-6 else (0.8 / max_l if max_l > 1e-6 else 1.0)
    res = rec.get("resolution")
    panorama = bool(res and res[1] and abs(res[0] / res[1] - 2.0) <= 0.05)
    analysis = None
    if panorama and lum.size:
        thr = np.percentile(lum, 99.9)
        mask = lum >= thr
        ys, xs = np.nonzero(mask)
        if xs.size:
            wts = lum[ys, xs].astype(np.float64)
            wsum = float(wts.sum())
            if wsum > 0:
                xm = float((xs * wts).sum() / wsum)
                ym = float((ys * wts).sum() / wsum)
            else:
                xm, ym = float(xs.mean()), float(ys.mean())
            az = (xm + 0.5) / W * 360.0 - 180.0
            el = 90.0 - (ym + 0.5) / H * 180.0
            analysis = {
                "panorama": True,
                "brightest_azimuth_deg": round(az, 1),
                "brightest_elevation_deg": round(el, 1),
                "method": "降采样后亮度前 0.1% 像素加权中心；等距柱状 az=-180..180（0 为图像中央），el=+90 天顶",
                "max_luminance": round(max_l, 6),
                "p99_9_luminance": round(p999, 6),
                "downsample_wh": [int(W), int(H)],
                "bright_fraction": round(float(mask.mean()), 6),
                "note": "最亮方向只是筛选线索，不代表太阳；可能是云层亮部、高光、月亮或棚灯。低分辨率/极点畸变带来偏差（约数度）。",
                "is_sun_confirmed": None,
            }
    elif not panorama:
        analysis = {
            "panorama": False,
            "note": "不是 2:1 等距柱状全景，不做最亮方向估算",
            "is_sun_confirmed": None,
        }
    # 色调映射：Reinhard 1-exp(-x*scale) + gamma 2.2
    mapped = 1.0 - np.exp(-rgb * scale)
    mapped = np.power(np.clip(mapped, 0.0, 1.0), 1.0 / 2.2)
    arr8 = np.clip(mapped * 255.0 + 0.5, 0, 255).astype(np.uint8)
    Image = _pil()
    im = Image.fromarray(arr8, "RGB")
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_jpg.with_name(out_jpg.name + ".tmp")
    im.save(tmp, format="JPEG", quality=85, optimize=True)
    os.replace(tmp, out_jpg)
    return analysis, {"tone_map": "1-exp(-rgb*scale), scale=1/p90(luminance), gamma 2.2", "thumb_wh": [int(W), int(H)]}


def _preview_candidates(recs):
    out = []
    seen = set()
    for rec in recs:
        if rec.get("category") != "sky" or rec.get("kind") != "hdri":
            continue
        if rec.get("ext") not in (".exr", ".hdr"):
            continue
        if _is_small_render(rec["name"]):
            continue
        if rec["rel_path"] in seen:
            continue
        seen.add(rec["rel_path"])
        out.append(rec)
    return out


def cmd_preview(args):
    if args.category and args.category != "sky":
        print(f"错误：preview 目前只支持 --category sky（收到 {args.category}）。", file=sys.stderr)
        return 1
    data_dir = Path(args.data).resolve()
    paths = manifest_paths(data_dir)
    if not paths["db"].exists():
        print(f"错误：索引不存在：{paths['db']}；请先运行 scan。", file=sys.stderr)
        return 1
    con = sqlite3.connect(str(paths["db"]))
    try:
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
        recs = [json.loads(j) for (j,) in con.execute("SELECT json FROM files")]
    finally:
        con.close()
    root = Path(meta.get("root", str(DEFAULT_ROOT)))
    if not root.is_dir():
        print(f"错误：原盘离线或根目录不可读：{root}；保留已有预览与索引，不覆盖。", file=sys.stderr)
        return 1
    recs_by_rel = {r["rel_path"]: r for r in recs}
    cands = _preview_candidates(recs)
    cands.sort(key=lambda r: (_package_rank(r.get("subcategory", "")), r["name"].lower(), r["rel_path"].lower()))

    # 读取已有映射：保留稳定编号
    old_entries = {}
    if paths["sky_json"].exists():
        try:
            old_data = json.loads(paths["sky_json"].read_text(encoding="utf-8"))
            old_entries = {e["source_rel"]: e for e in old_data.get("previews", [])}
        except Exception:
            old_entries = {}
    next_no = meta.get("next_preview_no")
    try:
        next_no = int(next_no) if next_no else None
    except (TypeError, ValueError):
        next_no = None
    if not next_no:
        nums = [int(re.sub(r"\D", "", e.get("preview_id", "")) or 0) for e in old_entries.values()]
        next_no = max(nums + [0]) + 1

    paths["thumbs"].mkdir(parents=True, exist_ok=True)
    entries = []
    generated = reused = existing = 0
    errors = []
    newly_assigned = 0
    t_start = time.perf_counter()
    for idx, rec in enumerate(cands, 1):
        rel = rec["rel_path"]
        prev = old_entries.get(rel)
        pid = prev.get("preview_id") if prev and prev.get("preview_id") else ""
        if not pid:
            pid = f"SK-{next_no:03d}"
            next_no += 1
            newly_assigned += 1
        pkg = rec.get("subcategory", "")
        # 源文件指纹
        src_size, src_mtime = rec["bytes"], rec["mtime_ns"]
        existing_thumb_rel = _find_existing_thumb(rec, recs_by_rel)
        generated_abs = paths["thumbs"] / f"{pid}.jpg"
        old_fp = (prev or {}).get("source_size"), (prev or {}).get("source_mtime_ns")
        fingerprint_ok = old_fp == (src_size, src_mtime) and prev is not None and "brightest" in prev
        entry = None
        if fingerprint_ok and not args.force:
            # 复用分析结果；校验预览文件仍在
            use_existing = existing_thumb_rel and prev.get("preview_kind") == "existing"
            gen_exists = generated_abs.is_file() and prev.get("preview_kind") == "generated"
            if use_existing or prev.get("preview_kind") == "existing":
                # 若源旁车现成预览消失，退回缓存生成
                if prev.get("preview_kind") == "existing" and not Path(rel_to_abs(root, prev.get("preview_rel", ""))).is_file():
                    use_existing = False
                if use_existing:
                    entry = dict(prev)
                    entry["preview_kind"] = "existing"
                    entry["preview_rel"] = existing_thumb_rel
                    entry["preview_abs"] = str(Path(rel_to_abs(root, existing_thumb_rel)))
                    entry["html_src"] = Path(entry["preview_abs"]).as_uri()
                    reused += 1
                    existing += 1
            if entry is None and gen_exists:
                entry = dict(prev)
                entry["preview_kind"] = "generated"
                entry["preview_rel"] = f"sky/thumbs/{pid}.jpg"
                entry["preview_abs"] = str(generated_abs)
                entry["html_src"] = generated_abs.as_uri()
                reused += 1
                generated += 1
        if entry is None:
            # 需要解码源：计算方向和/或生成缩图
            if existing_thumb_rel and not args.force:
                # 现成预览：仍解码源做最亮方向（缓存分析）；不写缓存缩图
                try:
                    analysis, _ = _analyze_and_render(rec, generated_abs.with_name(f"{pid}.analysis.tmp.jpg"))
                    tmpj = generated_abs.with_name(f"{pid}.analysis.tmp.jpg")
                    if tmpj.exists():
                        tmpj.unlink()
                except Exception as e:
                    # 源解码失败：仍使用现成预览，方向留空并记录错误
                    analysis = {"panorama": None, "note": f"源解码失败，最亮方向未估算：{type(e).__name__}: {e}"}
                    add_error(rec, f"preview decode: {type(e).__name__}: {e}")
                    errors.append((rel, str(e)))
                entry = {
                    "preview_id": pid, "package": pkg, "name": rec["name"],
                    "source_rel": rel, "source_abs": rec["abs_path"],
                    "source_size": src_size, "source_mtime_ns": src_mtime,
                    "preview_kind": "existing", "preview_rel": existing_thumb_rel,
                    "preview_abs": str(Path(rel_to_abs(root, existing_thumb_rel))),
                    "resolution": rec.get("resolution"), "format": rec.get("format", ""),
                    "bytes": rec.get("bytes", 0), "panorama": bool(analysis.get("panorama")) if analysis else None,
                    "brightest": analysis, "tone_map": None,
                    "html_src": "file:///" + str(Path(rel_to_abs(root, existing_thumb_rel))).replace("\\", "/").lstrip("/"),
                }
                generated += 0
                existing += 1
            else:
                try:
                    analysis, tinfo = _analyze_and_render(rec, generated_abs)
                    entry = {
                        "preview_id": pid, "package": pkg, "name": rec["name"],
                        "source_rel": rel, "source_abs": rec["abs_path"],
                        "source_size": src_size, "source_mtime_ns": src_mtime,
                        "preview_kind": "generated", "preview_rel": f"sky/thumbs/{pid}.jpg",
                        "preview_abs": str(generated_abs),
                        "resolution": rec.get("resolution"), "format": rec.get("format", ""),
                        "bytes": rec.get("bytes", 0), "panorama": bool(analysis.get("panorama")) if analysis else None,
                        "brightest": analysis, "tone_map": tinfo.get("tone_map"),
                        "html_src": generated_abs.as_uri(),
                    }
                    generated += 1
                except Exception as e:
                    errors.append((rel, f"{type(e).__name__}: {e}"))
                    add_error(rec, f"preview render: {type(e).__name__}: {e}")
                    entry = {
                        "preview_id": pid, "package": pkg, "name": rec["name"],
                        "source_rel": rel, "source_abs": rec["abs_path"],
                        "source_size": src_size, "source_mtime_ns": src_mtime,
                        "preview_kind": "", "preview_rel": "", "preview_abs": "",
                        "resolution": rec.get("resolution"), "format": rec.get("format", ""),
                        "bytes": rec.get("bytes", 0), "panorama": None,
                        "brightest": {"panorama": None, "note": f"源解码失败/未生成缓存缩图：{type(e).__name__}: {e}"},
                        "tone_map": None, "html_src": "",
                        "error": f"{type(e).__name__}: {e}",
                    }
        entry["package"] = pkg
        entry["name"] = rec["name"]
        entries.append(entry)
        # 回写 rec（在内存中）
        if entry.get("preview_kind"):
            rec["preview_id"] = pid
            rec["preview_path"] = entry["preview_abs"]
            rec["preview_kind"] = entry["preview_kind"]
            rec["sky_analysis"] = entry.get("brightest")
            rec["preview_package"] = pkg
            rec["panorama"] = entry.get("panorama")
            extra = rec.setdefault("search_extra", [])
            for tok in (pid.lower(), pid.lower().replace("-", "")):
                if tok not in extra:
                    extra.append(tok)
        rec["search_text"] = make_search_text(rec)
        if not args.quiet and idx % 20 == 0:
            print(f"  天空预览进度 {idx}/{len(cands)}（复用 {reused}，缓存缩图 {generated}，现成 {existing}）", file=sys.stderr)

    # 写预览映射 JSON
    generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
    map_data = {
        "generated_at": generated_at,
        "root": str(root),
        "source_count": len(entries),
        "existing_count": sum(1 for e in entries if e.get("preview_kind") == "existing"),
        "generated_count": sum(1 for e in entries if e.get("preview_kind") == "generated"),
        "numbering": "SK-001 起，按包与文件名排序；编号稳定保留，已删除文件的编号不复用",
        "note": "最亮方向由 HDR 降采样亮度前 0.1% 像素加权中心估算，不是太阳判定；方位 az=-180..180°（0 为图像中央），高度 el=+90 顶。现成预览直接引用原库 Thumbnails；其余缩图为工作区缓存的色调映射 JPEG（非原色）。",
        "previews": entries,
    }
    write_text_atomic(paths["sky_json"], json.dumps(map_data, ensure_ascii=False, indent=1))
    write_sky_html(paths, map_data)

    # 写回索引（事务）
    meta["next_preview_no"] = str(next_no)
    meta["sky_preview"] = json.dumps({
        "generated_at": generated_at, "count": len(entries),
        "existing": map_data["existing_count"], "generated": map_data["generated_count"],
        "errors": len(errors),
    }, ensure_ascii=False)
    con = sqlite3.connect(str(paths["db"]))
    try:
        con.execute("BEGIN IMMEDIATE")
        for r in cands:
            con.execute("UPDATE files SET preview_id=?, preview_path=?, preview_kind=?, json=?, search_text=? WHERE rel_path=?",
                        [r.get("preview_id", ""), r.get("preview_path", ""), r.get("preview_kind", ""),
                         json.dumps(r, ensure_ascii=False), r.get("search_text", ""), r["rel_path"]])
        for k, v in (("next_preview_no", meta["next_preview_no"]), ("sky_preview", meta["sky_preview"])):
            con.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
        con.commit()
        export_jsonl_from_db(con, paths["jsonl"])
        export_sidecars(con, data_dir)
    finally:
        con.close()
    try:
        write_report(data_dir)
    except Exception as e:
        print(f"警告：报告写入失败：{e}", file=sys.stderr)
    elapsed = round(time.perf_counter() - t_start, 2)
    summary = {
        "category": "sky", "count": len(entries),
        "existing": map_data["existing_count"], "generated": map_data["generated_count"],
        "reused": reused, "newly_assigned": newly_assigned,
        "errors": [{"rel_path": r, "error": e} for r, e in errors],
        "seconds": elapsed,
        "html": str(paths["sky_html"]), "json": str(paths["sky_json"]), "thumbs": str(paths["thumbs"]),
    }
    print(f"天空预览完成：{len(entries)} 张（现成 {summary['existing']}，缓存缩图 {summary['generated']}）；本次复用 {reused}，错误 {len(errors)}；耗时 {elapsed} 秒。")
    print("HTML：" + str(paths["sky_html"]))
    print("映射：" + str(paths["sky_json"]))
    print("缩图：" + str(paths["thumbs"]))
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


def write_sky_html(paths, map_data):
    entries = map_data["previews"]
    pkgs = {}
    for e in entries:
        pkgs.setdefault(e.get("package", ""), []).append(e)
    order = sorted(pkgs.keys(), key=_package_rank)
    total = len(entries)
    css = """
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:#12151b;color:#e7e9ee;font:14px/1.5 "Microsoft YaHei","Segoe UI",sans-serif}
header{padding:18px 22px;border-bottom:1px solid #2a303c;position:sticky;top:0;background:#12151bf2;backdrop-filter:blur(4px);z-index:2}
h1{font-size:18px;margin:0 0 6px}
.sub{color:#9aa3b2;font-size:12px}
.controls{margin-top:10px;display:flex;gap:10px;flex-wrap:wrap;align-items:center}
input{background:#1c212b;border:1px solid #36404f;color:#e7e9ee;border-radius:6px;padding:7px 10px;width:320px;max-width:100%}
button{background:#232a36;border:1px solid #3a4557;color:#cfd6e2;border-radius:6px;padding:6px 10px;cursor:pointer}
button:hover{background:#2b3442}
main{padding:16px 22px 40px}
h2{font-size:15px;margin:26px 0 10px;color:#b8c2d3}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:14px}
.card{background:#181d26;border:1px solid #2a303c;border-radius:8px;overflow:hidden;display:flex;flex-direction:column}
.card img{width:100%;aspect-ratio:2/1;object-fit:cover;background:#0b0e13;display:block}
.meta{padding:10px 11px 11px;font-size:12px}
.pid{display:inline-block;font-weight:700;color:#ffe08a;font-size:13px;letter-spacing:.5px;margin-right:6px}
.name{font-weight:600;color:#e7e9ee;word-break:break-all}
.path{color:#93a0b5;word-break:break-all;margin:4px 0;font-size:11px}
.facts{color:#aeb9ca}
.dir{color:#9fb6d6;margin-top:3px}
.tag{display:inline-block;padding:1px 6px;border-radius:4px;background:#243040;color:#9ec5ff;margin-left:5px;font-size:11px}
.tag.warn{background:#3a2a16;color:#ffbd6b}
.notes{padding:0 22px;color:#9aa3b2;font-size:12px}
.notes code{color:#c9d6ea}
.copy{margin-top:5px;font-size:11px;padding:3px 7px}
"""

    parts = []
    parts.append("<!doctype html>")
    parts.append('<html lang="zh-CN"><head><meta charset="utf-8">')
    parts.append("<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">")
    parts.append(f"<title>C4D_Ku 天空预览（{total} 张）</title><style>{css}</style></head><body>")
    parts.append("<header>")
    parts.append(f"<h1>C4D_Ku 天空预览 <span class=\"tag\">{total} 张</span></h1>")
    parts.append(f"<div class=\"sub\">根目录 <code>{html.escape(map_data.get('root', ''))}</code> · 编号与原件映射：<code>sky_previews.json</code> · 生成 {html.escape(map_data.get('generated_at', ''))}</div>")
    parts.append("<div class=\"controls\"><input id=\"q\" type=\"search\" placeholder=\"筛选：编号 / 名称 / 包 / 路径（如 Morning、Lake 不是天空）\"><button onclick=\"document.getElementById('q').value='';filter()\">清空</button><span id=\"cnt\" class=\"sub\"></span></div>")
    parts.append("</header>")
    parts.append("<div class=\"notes\"><p>检索编号示例：<code>python scripts/index_local_assets.py search SK-001 --json</code>。现成预览直接引用原库 Thumbnails；其余为本机缓存缩图（色调映射，非原色）。最亮方向来自降采样亮度前 0.1% 像素加权中心，只作筛选线索，<b>不是太阳判定</b>（可能是云层亮部、高光或棚灯）；等距柱状方位 az=-180..180°（0 为图像中央），高度 el=+90° 为天顶，低分辨率与极点畸变会带来数度偏差。</p></div>")
    parts.append("<main>")
    for pkg in order:
        es = pkgs[pkg]
        parts.append(f"<section class=\"pkg\"><h2>{html.escape(pkg or '(未分组包)')} <span class=\"tag\">{len(es)} 张</span></h2><div class=\"grid\">")
        for e in es:
            pid = e.get("preview_id", "")
            name = e.get("name", "")
            src = e.get("source_abs", "")
            res = e.get("resolution")
            res_txt = f"{res[0]}×{res[1]}" if res else "分辨率未知"
            kind = "现成预览" if e.get("preview_kind") == "existing" else ("缓存缩图" if e.get("preview_kind") == "generated" else "无预览")
            b = e.get("brightest") or {}
            if b.get("brightest_azimuth_deg") is not None:
                dir_txt = f"最亮方向：方位 {b['brightest_azimuth_deg']}°，高度 {b['brightest_elevation_deg']}°（亮度峰值，未判定太阳）"
            elif b.get("note"):
                dir_txt = b["note"]
            else:
                dir_txt = "最亮方向：未估算"
            img_src = e.get("html_src") or e.get("preview_abs", "")
            img = html.escape(img_src) if img_src else ""
            s_text = " ".join([pid, name, pkg, src, e.get("format", ""), kind]).lower()
            parts.append(f"<article class=\"card\" data-s=\"{html.escape(s_text, quote=True)}\">")
            if img:
                parts.append(f"<a href=\"{img}\" target=\"_blank\"><img loading=\"lazy\" src=\"{img}\" alt=\"{html.escape(pid + ' ' + name, quote=True)}\"></a>")
            else:
                parts.append("<div style=\"aspect-ratio:2/1;display:flex;align-items:center;justify-content:center;color:#7b8598\">无缩图（源解码失败）</div>")
            parts.append("<div class=\"meta\">")
            parts.append(f"<div><span class=\"pid\">{html.escape(pid)}</span><span class=\"name\">{html.escape(name)}</span><span class=\"tag{' warn' if kind == '无预览' else ''}\">{kind}</span></div>")
            parts.append(f"<div class=\"path\">{html.escape(src)}</div>")
            parts.append(f"<div class=\"facts\">{res_txt} · {human_size(e.get('bytes', 0))} · {html.escape(e.get('format', ''))}</div>")
            parts.append(f"<div class=\"dir\">{html.escape(dir_txt)}</div>")
            parts.append(f"<button class=\"copy\" onclick=\"copyPath(this)\" data-p=\"{html.escape(src, quote=True)}\">复制原件路径</button>")
            parts.append("</div></article>")
        parts.append("</div></section>")
    parts.append("</main>")
    js = """
function filter(){
  var q=document.getElementById('q').value.trim().toLowerCase();
  var shown=0,total=0;
  document.querySelectorAll('.card').forEach(function(c){
    total++;
    var ok=!q||c.getAttribute('data-s').indexOf(q)>=0;
    c.style.display=ok?'':'none'; if(ok)shown++;
  });
  document.getElementById('cnt').textContent='显示 '+shown+' / '+total;
}
document.getElementById('q').addEventListener('input',filter);
function copyPath(btn){
  var t=btn.getAttribute('data-p')||'';
  function done(){var o=btn.textContent;btn.textContent='已复制';setTimeout(function(){btn.textContent=o;},900);}
  if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(t).then(done,function(){fallback();});}else{fallback();}
  function fallback(){var a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();try{document.execCommand('copy');done();}catch(e){}document.body.removeChild(a);}
}
filter();
"""
    parts.append(f"<script>{js}</script></body></html>")
    write_text_atomic(paths["sky_html"], "\n".join(parts))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=None, help="素材库根目录（默认 D:\\C4D_Ku）")
    common.add_argument("--data", default=DEFAULT_DATA, help="索引/缓存数据目录（默认 tasks/_cache/C4D_Ku）")
    common.add_argument("--quiet", action="store_true", help="减少进度输出")

    p = argparse.ArgumentParser(description="本机三维素材库索引（C4D_Ku）", parents=[common])
    sub = p.add_subparsers(dest="command")

    ps = sub.add_parser("scan", parents=[common], help="扫描/增量重扫素材库")
    ps.add_argument("--force", action="store_true", help="忽略旧元数据，全部重新解析")
    ps.add_argument("--json", action="store_true", help="额外输出 JSON 摘要")
    ps.set_defaults(func=cmd_scan)

    pp = sub.add_parser("preview", parents=[common], help="生成天空包预览 HTML/缩图")
    pp.add_argument("--category", default="sky", help="预览类别（目前仅 sky）")
    pp.add_argument("--force", action="store_true", help="强制重新解码源并生成缓存缩图")
    pp.add_argument("--json", action="store_true", help="额外输出 JSON 摘要")
    pp.set_defaults(func=cmd_preview)

    pq = sub.add_parser("search", parents=[common], help="从缓存检索素材")
    pq.add_argument("query", nargs="+", help="查询词（中英文别名）")
    pq.add_argument("--offset", type=int, default=0, help="跳过已读结果")
    pq.add_argument("--fields", help="仅输出指定 JSON 字段，逗号分隔")
    pq.add_argument("--limit", type=int, default=6, help="最多返回条数（默认 6）")
    pq.add_argument("--json", action="store_true", help="输出 JSON")
    pq.add_argument("--category", default="", help="限定类别（可选）")
    pq.set_defaults(func=cmd_search)
    return p


def main(argv=None):
    setup_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    if args.root is None:
        args.root = DEFAULT_ROOT
    if args.data is None:
        args.data = DEFAULT_DATA
    # 相对 data 路径按当前工作目录解析（默认 tasks/_cache/C4D_Ku 相对仓库）
    data = Path(args.data)
    if not data.is_absolute():
        data = (Path.cwd() / data).resolve()
    args.data = str(data)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
