# -*- coding: utf-8 -*-
"""vfont.py — 可变字体「保留轴单次子集化」（蓝图 §8 铁律 1，头号提速点）。

## 病根（本机实测）

历史 `gen_from_ai.py:234-239` 对 36.33 MB 的 `SourceHanSansSCVF` 执行
`TTFont(..., lazy=False)` + `instantiateVariableFont`，实测 **~60s / 字重**，
10 页里每页再存 3–5 份，占掉整本 17.11 分钟里的 ~15 分钟。更糟的是它
**既丢 `fvar` 轴、又没改 family/PS 名**（三个文件同名），浏览器根本分不清。

## 本模块的硬口径

1. **严禁 `instantiateVariableFont`**（全管线零调用，由 `assert_no_instantiate.py` 守门）。
2. **按真实 face 取字**：`.ttc` 里 `SourceHanSansSCVF` 在 **face[2]**，盲取 face 0
   会拿到日文 `SourceHanSansVF`。本模块按 PostScript 名匹配，匹配不到才回退。
3. **`lazy=True` 载入**：eager 载入 36 MB TTC 后子集化要 **18.9s**，lazy 只要 **1.0s**，
   输出字节完全一致（实测，见 probe_vf_subset.py）。
4. **只裁字形，保留轴表**：`fvar / gvar / HVAR / avar / STAT` 必须存活，
   CSS 用 `font-weight: <min> <max>` 驱动插值。
5. **全本去重字符，每字体只子集化一次**，跨页共享 1 份几十 KB 的子集。
6. 字重不写死：CSS 里 `font-weight` 落在 `[min,max]` 区间内自动钳位
   （修复历史 bug：`extralight: 200 < 250` 会回退成默认实例）。

## 实测基线（probe_vf_subset.py）

    SourceHanSansSCVF face[2]  wght 250..900
    36.3 MB --(1.12s)--> 35.4 KB TTF --(0.67s)--> 20.2 KB WOFF2
    fvar/gvar/HVAR/avar/STAT 全部存活
    三档字重墨量 21121 / 36428 / 44095（严格递增 = 真插值）
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys

from fontTools import subset
from fontTools.ttLib import TTCollection, TTFont

# 轴表白名单：子集化时绝不允许被丢掉
KEEP_TABLES = ("fvar", "gvar", "HVAR", "avar", "STAT", "MVAR", "cvar")

# 常见静态字重名 -> CSS 数值（仅用于静态字体；可变字体走 fvar 区间）
WEIGHT_CSS = {
    "thin": 100, "extralight": 200, "light": 300, "normal": 400, "regular": 400,
    "book": 400, "medium": 500, "semibold": 600, "demibold": 600, "bold": 700,
    "extrabold": 800, "heavy": 900, "black": 900,
}

_WEIGHT_ORDER = ("extralight", "semibold", "regular", "medium", "normal",
                 "light", "heavy", "bold", "black", "thin", "book", "demibold",
                 "extrabold")


# --------------------------------------------------------------------- naming
def norm(s):
    return "".join(c for c in str(s).lower() if c.isalnum())


def weight_of(name):
    n = norm(name)
    for w in sorted(_WEIGHT_ORDER, key=len, reverse=True):
        if n.endswith(w):
            return w
    return ""


def strip_weight(name):
    n = norm(name)
    w = weight_of(name)
    return n[: -len(w)] if w else n


def ps_name(font):
    return next((r.toUnicode() for r in font["name"].names if r.nameID == 6), "")


def family_name(font):
    return next((r.toUnicode() for r in font["name"].names if r.nameID == 1), "")


# ------------------------------------------------------------------ discovery
def faces(path):
    """列出文件里的所有 face（.ttc 多 face / 单字体 1 个）。"""
    path = str(path)
    try:
        if path.lower().endswith(".ttc"):
            coll = TTCollection(path, lazy=True)
            return list(coll.fonts)
        return [TTFont(path, lazy=True, fontNumber=0)]
    except Exception:
        return []


def face_info(path):
    return [(ps_name(f), family_name(f)) for f in faces(path)]


def face_list(path):
    """列出文件里每个 face 的 (PS 名, family 名, faceIndex)。

    建索引专用：只读 name/fvar 表（lazy），不碰 cmap/glyf。
    `.ttc` 的 faceIndex 就是 TTCollection 里的下标，供后续精确取字。
    对于可变字体，同时索引 fvar 命名实例的 PostScript 名（如 SourceHanSansSCVF-Regular）。
    """
    out = []
    seen = set()
    path = str(path)
    try:
        if path.lower().endswith(".ttc"):
            coll = TTCollection(path, lazy=True)
            items = list(enumerate(coll.fonts))
        else:
            items = [(0, TTFont(path, lazy=True, fontNumber=0))]
        for i, f in items:
            ps0 = ps_name(f)
            fam = family_name(f)
            if ps0 and (ps0, i) not in seen:
                seen.add((ps0, i))
                out.append((ps0, fam, i))
            if "fvar" in f and "name" in f:
                name_tbl = f["name"]
                for inst in f["fvar"].instances:
                    ps_id = getattr(inst, "postscriptNameID", 0xFFFF)
                    if ps_id and ps_id != 0xFFFF:
                        ps_inst = name_tbl.getDebugName(ps_id)
                        if ps_inst and (ps_inst, i) not in seen:
                            seen.add((ps_inst, i))
                            out.append((ps_inst, fam, i))
    except Exception:
        pass
    return out


def match_font(want, entries):
    """**精确** PS 名匹配（去子集前缀）；不做任何模糊回退。

    病根：旧版按 strip_weight 去掉字重后模糊比对，还会对 "vf" 特判，
    于是 `SourceHanSansSC-Bold` 可能被随便一个同族 face 顶替，静默换字。
    现在只认全名一致；找不到就让上层报 `not_found` 并列出候选。
    """
    target = norm(str(want).split("+", 1)[-1])
    return any(norm(str(ps).split("+", 1)[-1]) == target for ps, _fam in entries)


def pick_face(path, want):
    """在文件里挑出 PostScript 名最匹配的那一个 face（禁盲取 face 0）。"""
    all_faces = faces(path)
    if not all_faces:
        return None
    for f in all_faces:
        if norm(ps_name(f)) == norm(want):
            return f
    for f in all_faces:
        if strip_weight(ps_name(f)) == strip_weight(want) and "vf" in strip_weight(want):
            return f
    for f in all_faces:
        if strip_weight(ps_name(f)) == strip_weight(want) and \
                weight_of(ps_name(f)) == weight_of(want):
            return f
    return all_faces[0]


# ------------------------------------------------------------------ variation
def axis_ranges(font):
    """返回 {tag: (min, default, max)}；非可变字体返回 {}。"""
    fvar = font.get("fvar")
    if not fvar:
        return {}
    return {a.axisTag: (a.minValue, a.defaultValue, a.maxValue) for a in fvar.axes}


def is_variable(font):
    return font.get("fvar") is not None


def weight_span(font):
    """CSS `font-weight` 该写的值。

    可变字体 -> "250 900"（区间，浏览器插值）
    静态字体 -> "400"（单值）
    """
    rng = axis_ranges(font)
    if "wght" in rng:
        lo, _def, hi = rng["wght"]
        return "%g %g" % (lo, hi)
    for tag in ("weight",):
        if tag in rng:
            lo, _def, hi = rng[tag]
            return "%g %g" % (lo, hi)
    return str(css_weight_of(font))


def css_weight_of(font):
    w = weight_of(ps_name(font)) or weight_of(family_name(font))
    return WEIGHT_CSS.get(w, 400)


def clamp_weight(font, wanted):
    """把期望字重钳到 fvar 允许区间内（修 `extralight: 200 < 250` 回退 bug）。"""
    rng = axis_ranges(font)
    if "wght" in rng:
        lo, _def, hi = rng["wght"]
        return max(lo, min(hi, wanted))
    return wanted


# -------------------------------------------------------------------- subsetting
def subset_keep_axes(font, text, dst, flavor=None):
    """只裁字形，保留可变轴表。**不调用 instantiateVariableFont。**

    flavor: None -> .ttf/.otf；'woff2' -> 压缩（需 brotli）
    """
    opts = subset.Options()
    opts.layout_features = ["*"]
    opts.name_IDs = ["*"]
    opts.name_legacy = True
    opts.notdef_outline = True
    opts.recalc_bounds = True
    opts.recalc_timestamp = False
    # 关键：DSIG 是签名，必须丢；轴表一个都不许丢
    opts.drop_tables += ["DSIG"]
    opts.drop_tables = [t for t in opts.drop_tables if t not in KEEP_TABLES]
    opts.desubroutinize = False

    ss = subset.Subsetter(options=opts)
    ss.populate(text=text)
    ss.subset(font)
    if flavor:
        font.flavor = flavor
    subset.save_font(font, dst, opts)
    return dst


def wait_file(path, tries=20, delay=0.05):
    """刚写出的字体可能短暂缺失/被占用（杀软扫描、句柄未刷）。"""
    import time
    for _ in range(tries):
        if os.path.exists(path) and os.path.getsize(path) > 0:
            try:
                with open(path, "rb") as fh:
                    fh.read(1)
                return True
            except OSError:
                pass
        time.sleep(delay)
    return False


def verify_axes(path):
    """断言子集化后的字体轴表齐全，返回 (ok, detail)。"""
    f = TTFont(path, lazy=True)
    detail = {t: (t in f) for t in ("fvar", "gvar", "HVAR", "avar", "STAT")}
    ok = detail["fvar"] or not is_variable(f)
    # 可变字体必须五表齐全（gvar 仅 TrueType 轮廓才有，CFF2 用 CFF2 表）
    if is_variable(f):
        has_glyf = "glyf" in f
        need = ["fvar", "HVAR", "avar", "STAT"] + (["gvar"] if has_glyf else [])
        ok = all(detail.get(t, "CFF2" in f if t == "gvar" else False) for t in need)
    return ok, detail


def embed_full(src_path, want, dst_path, flavor=None):
    """**不裁字**：整份字体（或 ttc 里的目标 face）原样导出。

    单 face 文件且不转格式时直接 copy（最快）；ttc 或要求 woff2 时导出目标 face。
    返回结构与 subset_once 一致，上层可无差别使用。
    """
    import shutil
    import time
    t0 = time.time()
    face = pick_face(src_path, want)
    if face is None:
        raise RuntimeError("字体文件里读不出任何 face：%s" % src_path)
    idx = None
    for i, f in enumerate(faces(src_path)):
        if ps_name(f) == ps_name(face):
            idx = i
            break

    is_ttc = str(src_path).lower().endswith(".ttc")
    if flavor == "woff2":
        try:
            import brotli  # noqa: F401
        except ImportError:
            flavor = None
    if not is_ttc and not flavor:
        shutil.copy2(src_path, dst_path)
    else:
        if flavor:
            face.flavor = flavor
        face.save(dst_path)

    if not wait_file(dst_path):
        raise RuntimeError("字体未落盘：%s" % dst_path)

    probe = TTFont(dst_path, lazy=True)
    ok, detail = verify_axes(dst_path)
    if not ok:
        raise RuntimeError("轴表丢失：%s -> %s" % (dst_path, detail))
    return {
        "dst": dst_path,
        "faceIndex": idx,
        "ps": ps_name(probe),
        "family": family_name(probe),
        "cssWeight": weight_span(probe),
        "variable": is_variable(probe),
        "axes": axis_ranges(probe),
        "bytes": os.path.getsize(dst_path),
        "seconds": round(time.time() - t0, 2),
        "flavor": flavor or "truetype",
    }


def subset_once(src_path, want, text, dst_path, flavor=None):
    """一次拿到「某字体某字重的全本子集」。

    返回 dict：{dst, faceIndex, ps, family, cssWeight, variable, axes, bytes, seconds}
    同字体只应调用一次（由上层按字体名去重）。
    """
    import time
    t0 = time.time()
    face = pick_face(src_path, want)
    if face is None:
        raise RuntimeError("字体文件里读不出任何 face：%s" % src_path)
    idx = None
    all_faces = faces(src_path)
    for i, f in enumerate(all_faces):
        if ps_name(f) == ps_name(face):
            idx = i
            break

    if flavor == "woff2":
        try:
            import brotli  # noqa: F401
        except ImportError:
            flavor = None       # 无 brotli 时退回 TTF，不让整条管线挂掉

    subset_keep_axes(face, text, dst_path, flavor=flavor)
    if not wait_file(dst_path):
        raise RuntimeError("子集字体未落盘：%s" % dst_path)

    probe = TTFont(dst_path, lazy=True)
    ok, detail = verify_axes(dst_path)
    if not ok:
        raise RuntimeError("轴表在子集化中丢失：%s -> %s" % (dst_path, detail))

    return {
        "dst": dst_path,
        "faceIndex": idx,
        "ps": ps_name(probe),
        "family": family_name(probe),
        "cssWeight": weight_span(probe),
        "variable": is_variable(probe),
        "axes": axis_ranges(probe),
        "bytes": os.path.getsize(dst_path),
        "seconds": round(time.time() - t0, 2),
        "flavor": flavor or "truetype",
    }


# ------------------------------------------------------------------ font cache
class FontCache:
    """全本字体缓存：同一字体（按源文件 + PS 名 + 字符集哈希）只子集化一次。"""

    def __init__(self, cache_dir):
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self.manifest_path = os.path.join(cache_dir, "manifest.json")
        self.manifest = {}
        if os.path.exists(self.manifest_path):
            try:
                self.manifest = json.load(open(self.manifest_path, encoding="utf-8"))
            except Exception:
                self.manifest = {}

    def _key(self, src, want, text):
        h = hashlib.sha256()
        h.update(os.path.abspath(src).encode("utf-8"))
        h.update(b"\0")
        h.update(str(want).encode("utf-8"))
        h.update(b"\0")
        h.update("".join(sorted(set(text))).encode("utf-8"))
        return h.hexdigest()[:16]

    def get(self, src, want, text, flavor=None):
        key = self._key(src, want, text)
        ext = ".woff2" if flavor == "woff2" else ".ttf"
        dst = os.path.join(self.cache_dir, "%s%s" % (key, ext))
        rec = self.manifest.get(key)
        if rec and os.path.exists(dst):
            rec = dict(rec)
            rec["cached"] = True
            return rec
        info = subset_once(src, want, text, dst, flavor=flavor)
        info["cached"] = False
        info["source"] = os.path.abspath(src)
        info["want"] = want
        info["chars"] = len(set(text))
        self.manifest[key] = info
        json.dump(self.manifest, open(self.manifest_path, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        return info


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 3:
        print("用法: python vfont.py <font-file> <want-ps-name> [text]")
        raise SystemExit(2)
    src, want = sys.argv[1], sys.argv[2]
    text = sys.argv[3] if len(sys.argv) > 3 else "ABC中文0123"
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_vfont_probe.ttf")
    info = subset_once(src, want, text, out)
    if os.environ.get("MOTIONFORGE_PRETTY") == "1":
        print(json.dumps(info, ensure_ascii=False, indent=1))
    else:
        print(json.dumps(info, ensure_ascii=False, separators=(",", ":")))
