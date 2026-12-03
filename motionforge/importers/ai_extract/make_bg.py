# -*- coding: utf-8 -*-
"""make_bg.py — 单页产出 (full.png, bg.png)，供 `bgrender.py` 调用。

    python make_bg.py <ai> <page 1-based> <out_dir>
                      [--render-w 3840]
                      [--comment-image Im5 ...]
                      [--redact-box X0,Y0,X1,Y1 ...]
                      [--glyph-box X0,Y0,X1,Y1 ...]

`full.png` = 设计稿原样渲染（颜色与墨迹的真值）
`bg.png`   = 同页抹掉全部文字后的渲染

`--render-w` **必填语义**：历史上靠环境变量 `AI_RENDER_W`（默认 2440），
一旦调用方忘了注入就会静默产出 2440 宽的图，与 1920 画布的换算全错。
本版把宽度显式化：命令行优先，其次环境变量，最后才回落到 3840。

`--redact-box` 与 `--glyph-box` 的差别（p04 实测）：

    IF_TOUCHED + 整字形框 -> 把底下红色色板一起删掉
    IF_COVERED + 整字形框 -> 色板保留、字消失   <-- 用这个
    IF_COVERED + 整行框   -> 同结果，但可能误删「只是包含这一行」的大图框
"""
from __future__ import annotations

import os
import re
import sys

import fitz


def _flag_values(argv, flag):
    if flag not in argv:
        return []
    i = argv.index(flag)
    out = []
    for tok in argv[i + 1:]:
        if tok.startswith("--"):
            break
        out.append(tok)
    return out


def parse_boxes(argv, flag):
    boxes = []
    for tok in _flag_values(argv, flag):
        try:
            x0, y0, x1, y1 = (float(v) for v in tok.split(","))
        except ValueError:
            continue
        boxes.append(fitz.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
    return boxes


def layer_blocks(t):
    """把内容流按 `/OC /MCn BDC ... EMC` 切成图层块：[(name, start, end)]。"""
    import re
    res = []
    for m in re.finditer(r"/OC\s*/(MC\d+)\s*BDC", t):
        pos, name = m.start(), m.group(1)
        j = m.end()
        depth = 1
        n = len(t)
        while depth > 0 and j < n:
            b = t.find("BDC", j)
            e = t.find("EMC", j)
            if e < 0:
                j = n
                break
            if 0 <= b < e:
                depth += 1
                j = b + 3
            else:
                depth -= 1
                j = e + 3
        res.append((name, pos, j))
    return res


def main(argv):
    if len(argv) < 4:
        print(__doc__)
        return 2
    ai, page_no, out = argv[1], int(argv[2]), argv[3]
    rw_vals = _flag_values(argv, "--render-w")
    if rw_vals:
        target_w = int(float(rw_vals[0]))
        src = "cli"
    else:
        env = os.environ.get("AI_RENDER_W")
        target_w = int(env) if env else 3840
        src = "env" if env else "default"
        print("WARN --render-w 未显式传入，回落 %d（来源 %s）" % (target_w, src))

    comment = _flag_values(argv, "--comment-image")
    boxes = parse_boxes(argv, "--redact-box")
    glyph_boxes = parse_boxes(argv, "--glyph-box")
    os.makedirs(out, exist_ok=True)

    doc = fitz.open(ai)
    page = doc[page_no - 1]
    scale = target_w / page.rect.width
    print("page %d  %.2f x %.2f pt  render_w=%d  scale=%.6f"
          % (page_no, page.rect.width, page.rect.height, target_w, scale))

    page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).save(
        os.path.join(out, "full.png"))

    # ---- 图层式出图：AI 标准导出会把「文字」单独放一层（MC2）。
    # 直接隐藏该层再渲染，就不需要任何 redact —— 零残留、零双影。
    hide = _flag_values(argv, "--hide-layers")
    hide_mode = (hide[0] if hide else "auto").strip()
    hid = []
    if hide_mode != "none":
        # `/OC /MCn BDC` 里的 MCn 是资源名，要经 Resources/Properties 换到 OCG xref
        props = doc.xref_get_key(page.xref, "Resources/Properties")[1] or ""
        mc2xref = dict(re.findall(r"/(MC\d+)\s+(\d+)\s+0\s+R", props))
        ocgs = doc.get_ocgs() or {}
        targets = (["MC2"] if "MC2" in mc2xref else []) if hide_mode == "auto" \
                  else [x.strip() for x in hide_mode.split(",") if x.strip()]
        hide_x = [int(mc2xref[n]) for n in targets if n in mc2xref]
        if hide_x:
            keep_x = [x for x in ocgs if x not in hide_x]
            # set_layer 只改 /OCProperties 字典，不刷新已打开文档的渲染状态，
            # 必须 tobytes 序列化后重新 open 一次才真正生效。
            d2 = fitz.open(ai)
            d2.set_layer(-1, basestate="OFF", on=keep_x, off=hide_x)
            rdoc = fitz.open("pdf", d2.tobytes())
            rdoc[page_no - 1].get_pixmap(
                matrix=fitz.Matrix(scale, scale), alpha=False).save(
                os.path.join(out, "bg.png"))
            rdoc.close()
            d2.close()
            hid = targets
            print("  hide layers: %s（OCG 状态 + 重载，跳过 redact）" % ",".join(hid))

    if hid:
        print("  saved", out)
        return 0

    if comment:
        xref = page.get_contents()[0]
        txt = doc.xref_stream(xref).decode("latin-1")
        for name in comment:
            token = "/%s Do" % name
            if token in txt:
                txt = txt.replace(token, "%" + token, 1)
                print("  commented out", token)
            else:
                print("  WARN token not found:", token)
        doc.update_stream(xref, txt.encode("latin-1"))
        page = doc[page_no - 1]

    # ---- 文字抹除：**三路并集**，缺一路就抹不干净（p03 实测）
    #
    # ① texttrace 的字符 bbox
    #    快，但对 `TJ` 数组分段 + 负 Tc/Tw 的块会**漏行**：p03 标题两行，
    #    texttrace 只报了第一行（21 字，y 140–204），第二行 y 177–323 没报，
    #    于是 bg.png 里留下下半截字，与 DOM 文字叠成双影。
    #
    # ② rawdict 的 span bbox
    #    按 Tm 矩阵算，覆盖整段（p03: y 76.9–323.1），能补上 texttrace 漏的行。
    #
    # ③ rawdict 的逐字 origin + 字号推算的框
    #    兜底：某些块 rawdict 的 bbox 只贴字形轮廓，基线以下的降部会漏。
    spans = []
    for sp in page.get_texttrace():
        chars = sp.get("chars", [])
        if not chars:
            continue
        r = fitz.Rect(min(c[3][0] for c in chars), min(c[3][1] for c in chars),
                      max(c[3][2] for c in chars), max(c[3][3] for c in chars))
        spans.append((r, "texttrace"))
    n_tt = len(spans)

    for b in page.get_text("rawdict")["blocks"]:
        if b.get("type") != 0:
            continue
        for ln in b.get("lines", []):
            for sp in ln.get("spans", []):
                chars = sp.get("chars", [])
                if not chars:
                    continue
                if sp.get("bbox"):
                    spans.append((fitz.Rect(sp["bbox"]), "rawdict-span"))
                size = float(sp.get("size") or 0)
                if size > 0:
                    for c in chars:
                        ox, oy = c["origin"]
                        spans.append((fitz.Rect(ox - size * 0.08, oy - size * 1.05,
                                                ox + size * 1.05, oy + size * 0.32),
                                      "rawdict-char"))
    print("  text erase boxes: texttrace=%d  rawdict=%d  合计=%d"
          % (n_tt, len(spans) - n_tt, len(spans)))

    # ---- 转曲文字（outlined text）：PDF 里没有 text 算子，只有"每字一条填充路径"
    #
    # 实测 p05：「宝山站 / 合生汇AMLL / 金茂锦棠 / 金茂棠前」等是 **29 条深棕色
    # 填充路径**（`fill=(0.439,0.224,0.078)`，每条约 34×33pt）。text redaction
    # 完全碰不到它们 → 底图残留整片字，A0 判 BLOCKED。
    #
    # 判据：填充色 + 单字尺寸。页面上同一种颜色出现 ≥4 次、且每条都在
    # 4..80pt 见方，基本就是转曲文字色（背景色块通常更大或数量更少）。
    from collections import Counter
    cnt = Counter()
    cand = []
    for d in page.get_drawings():
        fill = d.get("fill")
        if fill is None:
            continue
        r = d["rect"]
        if r.width > 80 or r.height > 80 or r.width < 4 or r.height < 4:
            continue
        key = tuple(round(float(v), 3) for v in fill)
        cnt[key] += 1
        cand.append((key, r))
    if cnt:
        key, n = cnt.most_common(1)[0]
        if n >= 4:
            got = [r for k, r in cand if k == key]
            print("  [glyph-path] 转曲文字 fill=%s  命中 %d 条（阈值 4）" % (key, len(got)))
            glyph_boxes.extend(got)

    # 字形 bbox 是"墨迹紧框"，中文左边缘/降部常差 1–2pt，不外扩会漏边留残字
    # （p05「宝」只剩右半、p08「前」残留，都是这个原因）
    REDACT_PAD = 2.0
    for r, kind in spans:
        page.add_redact_annot(
            r + (-REDACT_PAD, -REDACT_PAD, REDACT_PAD, REDACT_PAD), fill=None)

    for r in boxes:
        print("  [outlined] (%.1f,%.1f,%.1f,%.1f)" % (r.x0, r.y0, r.x1, r.y1))
        page.add_redact_annot(r + (-1.0, -1.0, 1.0, 1.0), fill=None)
    for r in glyph_boxes:
        page.add_redact_annot(r + (-1.0, -1.0, 1.0, 1.0), fill=None)
    if glyph_boxes:
        print("  [glyph] %d boxes registered" % len(glyph_boxes))

    if boxes or glyph_boxes:
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE,
                              graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED)
    else:
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)

    page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).save(
        os.path.join(out, "bg.png"))
    print("  saved", out)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv))
