# -*- coding: utf-8 -*-
"""fonts.py — 字体解析、字重决定、跨页共享（蓝图 §8 铁律 1 + §5.2 第 6 节）。

## 三个实测结论（决定本模块的写法）

1. **字重来自 `.ai` 的名义名，不信 PDF 嵌入名。**
   薛总那套 deck 的 PDF 对**所有**文字块都嵌 `SourceHanSansSCVF-ExtraLight`，
   但设计实际是 Regular/Medium。按嵌入名取 250 会让笔画只有一半粗细
   （历史最大 meanDiff 来源）。所以 `.ai` 名义名优先，嵌入名只做兜底。
   由此字重必须标 **`inferred`**（蓝图 §5.2：退化元数据禁标 `observed`）。

2. **不实例化，只钳位。**
   拿到「想要 700」后，不再 `instantiateVariableFont`，而是查 fvar 的
   `wght` 区间，把 700 钳进 `[min,max]` 写成 CSS `font-weight`。浏览器插值。
   `extralight`→200 在 250..900 的字体上会被钳成 250（历史 bug 的修法）。

3. **字体索引缓存不能放 pipeline 目录。**
   历史 `_font_index.json` 写在脚本旁，属于产物污染。改放
   `tasks\\_cache\\fonts\\index.json`。
"""
from __future__ import annotations

import json
import os
import sys

from . import vfont

HERE = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
INDEX_PATH = os.path.join(WORKSPACE, "tasks", "_cache", "fonts", "index.json")

if sys.platform == "win32":
    DEFAULT_FONT_DIRS = [
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\Fonts"),
        r"C:\Windows\Fonts",
    ]
elif sys.platform == "darwin":
    DEFAULT_FONT_DIRS = [
        os.path.expanduser("~/Library/Fonts"),
        "/Library/Fonts",
        "/System/Library/Fonts",
        "/System/Library/Fonts/Supplemental",
    ]
else:
    DEFAULT_FONT_DIRS = [
        os.path.expanduser("~/.local/share/fonts"),
        "/usr/local/share/fonts",
        "/usr/share/fonts",
    ]

# 「想要的字重」→ CSS 数值（可变字体再按 fvar 区间钳位）
WANT_WEIGHT_CSS = {
    "thin": 100, "extralight": 200, "light": 300, "normal": 400,
    "regular": 400, "book": 400, "medium": 500, "semibold": 600,
    "demibold": 600, "bold": 700, "extrabold": 800, "heavy": 900, "black": 900,
}

_GB_TEXT = []


def _gb2312_text():
    """GB2312 汉字区（6763 字），供 common 档覆盖日常改字。"""
    if _GB_TEXT:
        return _GB_TEXT[0]
    chars = []
    for hi in range(0xB0, 0xF8):
        for lo in range(0xA1, 0xFF):
            try:
                chars.append(bytes([hi, lo]).decode("gb2312"))
            except Exception:
                pass
    _GB_TEXT.append("".join(chars))
    return _GB_TEXT[0]


INDEX_VERSION = 3
_CACHE = {}


def _norm(s):
    return "".join(c for c in str(s).lower() if c.isalnum())


def _font_files(d):
    out = []
    try:
        if os.name == "nt":
            for f in os.listdir(d):
                if f.lower().endswith((".otf", ".ttf", ".ttc")):
                    out.append(os.path.join(d, f))
        else:
            for root, _, files in os.walk(d):
                for f in sorted(files):
                    if f.lower().endswith((".otf", ".ttf", ".ttc", ".otc")):
                        out.append(os.path.join(root, f))
    except OSError:
        pass
    return out


def _dir_sig(d):
    try:
        st = os.stat(d)
        return [int(st.st_mtime), len(_font_files(d))]
    except OSError:
        return None


def _load_index():
    try:
        data = json.load(open(INDEX_PATH, encoding="utf-8"))
    except Exception:
        return None
    return data if data.get("version") == INDEX_VERSION else None


def _save_index(data):
    os.makedirs(os.path.dirname(INDEX_PATH), exist_ok=True)
    try:
        json.dump(data, open(INDEX_PATH, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
    except Exception:
        pass


def _build_index(doc_dirs, sys_dirs, force=False):
    """扫一次目录，按**精确 PS 名**建索引；目录签名不变则复用缓存。

    doc_dirs（AI 打包的 `Fonts\\`）永远排在 sys_dirs 之前。
    """
    sig = {"doc": {d: _dir_sig(d) for d in doc_dirs},
           "sys": {d: _dir_sig(d) for d in sys_dirs}}
    if not force:
        cached = _load_index()
        if cached and cached.get("sig") == sig:
            return cached
    entries = {"doc": [], "sys": []}
    for bucket, dirs in (("doc", doc_dirs), ("sys", sys_dirs)):
        for d in dirs:
            for p in _font_files(d):
                for ps, fam, idx in vfont.face_list(p):
                    if not ps:
                        continue
                    entries[bucket].append({
                        "ps": ps, "norm": _norm(ps), "family": fam,
                        "path": p, "faceIndex": idx,
                    })
    data = {"version": INDEX_VERSION, "sig": sig, "entries": entries}
    _save_index(data)
    return data


def _with_map(data):
    data["map"] = {"doc": {}, "sys": {}}
    for bucket in ("doc", "sys"):
        for e in data["entries"][bucket]:
            data["map"][bucket].setdefault(e["norm"], e)
    return data


def _index(doc_dirs, force=False):
    key = ("idx",) + tuple(doc_dirs)
    if not force and key in _CACHE:
        return _CACHE[key]
    data = _with_map(_build_index(list(doc_dirs), DEFAULT_FONT_DIRS, force=force))
    _CACHE[key] = data
    return data


def find_font(want, extra_dirs=None, refresh=False):
    """按**精确 PS 名**找字体文件：AI 打包目录优先，其次系统目录。

    返回文件路径；找不到返回 None —— **不做模糊回退**，由上层报 not_found。
    """
    doc_dirs = [d for d in (extra_dirs or []) if d and os.path.isdir(d)]
    data = _index(doc_dirs, force=refresh)
    target = _norm(str(want).split("+", 1)[-1])
    for bucket in ("doc", "sys"):
        hit = data["map"][bucket].get(target)
        if hit:
            return hit["path"]
    return None


def find_face(want, extra_dirs=None, refresh=False):
    """同 find_font，但返回完整条目（含 faceIndex / family），供精确取 face。"""
    doc_dirs = [d for d in (extra_dirs or []) if d and os.path.isdir(d)]
    data = _index(doc_dirs, force=refresh)
    target = _norm(str(want).split("+", 1)[-1])
    for bucket in ("doc", "sys"):
        hit = data["map"][bucket].get(target)
        if hit:
            return dict(hit)
    return None


def font_candidates(want, extra_dirs=None, limit=6):
    """命中失败时给线索：同族（去字重后同前缀）的其他 face，**不自动替换**。"""
    doc_dirs = [d for d in (extra_dirs or []) if d and os.path.isdir(d)]
    data = _index(doc_dirs)
    base = vfont.strip_weight(str(want).split("+", 1)[-1])
    out = []
    for bucket in ("doc", "sys"):
        for e in data["entries"][bucket]:
            if vfont.strip_weight(e["ps"]) == base:
                out.append("%s (%s)" % (e["ps"], os.path.basename(e["path"])))
            if len(out) >= limit:
                return out
    return out


def embedded_weight_map(ai_path, page_no):
    """PDF 实际嵌入的字重后缀（按家族 stem 归并）。

    仅作兜底信号 —— 见模块文档第 1 条，本 deck 会全部退化成一个值。
    """
    out = {}
    try:
        import fitz
        doc = fitz.open(ai_path)
        pg = doc[page_no - 1]
        for f in pg.get_fonts(full=True):
            base = str(f[3]).split("+")[-1]
            w = vfont.weight_of(base)
            if not w:
                continue
            out.setdefault(vfont.strip_weight(base), w)
        doc.close()
    except Exception as e:
        print("    WARN embedded_weight_map:", e)
    return out


def resolve_weight(want, emb):
    """决定该块用哪个字重：名义名优先，嵌入名兜底。

    返回 (weight_name, css_value, provenance)
      provenance = "inferred"（.ai 名义名）| "observed_degraded"（仅嵌入名）
    蓝图 §5.2：退化元数据禁标 observed，所以两者都按 inferred 处理，
    只有 L1 在 MOTION.md 里拍板后才升级为 decided。
    """
    nom = vfont.weight_of(want)
    real = emb.get(vfont.strip_weight(want)) if emb else None
    name = nom or real or "regular"
    css = WANT_WEIGHT_CSS.get(name, 400)
    prov = "inferred" if nom else "observed_degraded"
    return name, css, prov


def build_font_plan(ai_path, data, pages, cache_dir, project_fonts_dir=None,
                    flavor=None, font_mode="common", offsets=None):
    """为「整本要处理的页」建一次字体计划。

    font_mode:
      · full   = 整份字体不裁（大字体极慢/极大，仅在字体小或必须全字符时用）
      · common = 全本文案 ∪ GB2312 6763 常用字（默认；Studio 改常规文案不缺字）
      · subset = 只覆盖当前文案（原型/占位用，改新字会掉）

    返回 (plan, warnings)：
      plan = {want_ps: {file, faceIndex, ps, family, cssWeight, targetCss,
                        provenance, dst, variable, axes, chars, cached, seconds}}

    关键：**全本去重字符**，每字体只子集化一次；所有页共用同一份子集。
    """
    extra = [project_fonts_dir] if project_fonts_dir else []
    emb_by_page = {}
    wanted = []
    for p in pages:
        emb_by_page[p] = embedded_weight_map(ai_path, p)
        ab, stories = page_stories(data, p, (offsets or {}).get(p))
        for s in stories:
            for c in s.get("chars", []):
                f = c.get("font")
                if f and f not in wanted:
                    wanted.append(f)

    # 全本字符集（去重后排序，保证缓存键稳定）
    all_text = set()
    for p in pages:
        _ab, stories = page_stories(data, p, (offsets or {}).get(p))
        for s in stories:
            t = str(s.get("text", "")).replace("\r", "").replace("\n", "")
            all_text.update(t)
    # 基础标点数字 + 空格，避免 Studio 里小改文案就掉字
    all_text.update(" 0123456789.,:;%()-—·、。，：；％“”‘’《》")
    if font_mode == "common":
        all_text.update(_gb2312_text())
    chars = "".join(sorted(all_text))
    print("    FONT_MODE: %s  字符集 %d" % (font_mode, len(all_text)))

    plan, warnings = {}, []
    fc = vfont.FontCache(cache_dir)
    for want in wanted:
        src = find_font(want, extra)
        if not src:
            cand = font_candidates(want, extra)
            warnings.append({"font": want, "issue": "not_found", "candidates": cand})
            print("    WARN 字体未找到：%s%s" % (
                want, ("  疑似同族：" + ", ".join(cand)) if cand else ""))
            continue
        # 字重：取所有页里出现的第一个判定（同一字体在各页名义名一致）
        wname, wcss, prov = ("regular", 400, "inferred")
        for p in pages:
            wname, wcss, prov = resolve_weight(want, emb_by_page[p])
            break
        try:
            if font_mode == "full":
                # full 不转格式（59MB 字体转 woff2 要十几分钟），直接复制/导出 face
                ext = os.path.splitext(src)[1].lower()
                if ext == ".ttc":
                    probe = vfont.pick_face(src, want)
                    ext = ".otf" if (probe is not None and "CFF " in probe) else ".ttf"
                dst = os.path.join(cache_dir, "%s.full%s" % (vfont.norm(want), ext))
                info = vfont.embed_full(src, want, dst, flavor=None)
            else:
                info = fc.get(src, want, chars, flavor=flavor)
        except Exception as e:
            warnings.append({"font": want, "issue": "pack_failed", "detail": str(e)})
            print("    WARN 字体打包失败 %s：%s" % (want, e))
            continue

        # 按 fvar 区间钳位（禁实例化）
        probe = vfont.pick_face(src, want)
        target = vfont.clamp_weight(probe, wcss) if probe is not None else wcss
        info = dict(info)
        info.update({
            "file": src,
            "want": want,
            "targetCss": target,
            "targetName": wname,
            "provenance": prov,
            "chars": len(set(chars)),
        })
        plan[want] = info
        print("    字体 %-32s -> %-22s wght=%s%s  css=%g  %s  %.2fs%s"
              % (want, os.path.basename(info["dst"]), info["cssWeight"],
                 " (VF)" if info["variable"] else "",
                 target, "钳位" if target != wcss else "",
                 info["seconds"],
                 "  [缓存]" if info.get("cached") else ""))
    return plan, warnings


def advance_map(path, chars, face_index=0):
    """{ch: advance_em}，供整段排版的 letter-spacing 反算。

    CJK 通常 1.0，拉丁/标点各有值；读不到的字按 1.0 兜底。
    对 `.ttc` 字体集传入 face_index（fontNumber）以读取准确字面宽度。
    """
    from fontTools.ttLib import TTFont
    out = {}
    try:
        p = str(path)
        if p.lower().endswith(".ttc"):
            f = TTFont(p, fontNumber=face_index or 0, lazy=True)
        else:
            f = TTFont(p, lazy=True)
        upm = f["head"].unitsPerEm
        cmap = f.getBestCmap() or {}
        hmtx = f["hmtx"].metrics
        for ch in set(chars):
            gn = cmap.get(ord(ch))
            if gn and gn in hmtx:
                out[ch] = hmtx[gn][0] / upm
    except Exception:
        pass
    return out


def page_stories(data, page, offset=None):
    """第 page 页（1-based）的 artboard + 落在该画板内的 stories。

    统一走 `geometry.page_stories`（画板尺寸从 left/right/top/bottom 换算，
    `ai-file` 不提供 width/height）。
    """
    from .geometry import page_stories as _ps
    return _ps(data, page, offset)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        print("用法: python -m lib.fonts <字体名>")
        raise SystemExit(2)
    p = find_font(sys.argv[1])
    print(p or "NOT FOUND")
