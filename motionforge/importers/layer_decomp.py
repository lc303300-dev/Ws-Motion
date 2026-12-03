# -*- coding: utf-8 -*-
"""layer_decomp.py — Atlas Cloud Seedream Layer Decomposition 标准化拆层、代理下载与原位拼接工具。

适用场景：
    1) .ai / PDF 中被拍扁的嵌入式合层位图或复杂前后景插画（先切片渲染并记录画板 box，确保宽/高 >= 512px）。
    2) 无源分层文件的纯位图 / AI 生图 / 3D 渲染素材 → 自动拆分为透明 RGBA 图层 + z_index + bounding_box。
    注意：活文字与精确矢量路径仍优先走 .ai / PDF 原生提取，不用本工具重绘。

子命令：
    1) 提交并拆层（默认走 127.0.0.1:7897 海外代理）：
       python tasks/_reference/tools/layer_decomp.py decompose <image_path> <out_dir> \
           [--prompt "..."] [--size auto] [--model bytedance/seedream-v5.0-pro/layer-decomposition] \
           [--target-box x,y,w,h] [--auto-upscale]

    2) 恢复已提交的 prediction_id（断线重连，不重复计费）：
       python tasks/_reference/tools/layer_decomp.py resume <prediction_id> <out_dir> \
           [--orig-image <image_path>] [--target-box x,y,w,h]

    3) 离线原位拼接与质量核验（零 API 调用）：
       python tasks/_reference/tools/layer_decomp.py compose <response_json> <layers_dir> <out_dir> \
           [--orig-image <image_path>] [--target-box x,y,w,h]

凭证读取优先级（禁止在仓库内硬编码 Key）：
    --api-key > 环境变量 ATLASCLOUD_API_KEY > --key-file / 环境变量 ATLASCLOUD_KEY_FILE
    > 工作区 .atlascloud.key > ~/Downloads/Key.txt
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import html
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

DEFAULT_MODEL = "bytedance/seedream-v5.0-pro/layer-decomposition"
DEFAULT_PROXY = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or "http://127.0.0.1:7897"
GENERATE_URL = "https://api.atlascloud.ai/api/v1/model/generateImage"
POLL_URL_TMPL = "https://api.atlascloud.ai/api/v1/model/prediction/{pred_id}"
USER_AGENT = "OpenMotionWork-LayerDecomp/1.0"


def load_api_key(cli_key: str | None = None, key_file: str | None = None) -> str:
    if cli_key:
        return cli_key.strip()
    env_key = os.environ.get("ATLASCLOUD_API_KEY", "").strip()
    if env_key:
        return env_key

    candidates: list[Path] = []
    if key_file:
        candidates.append(Path(key_file))
    if os.environ.get("ATLASCLOUD_KEY_FILE"):
        candidates.append(Path(os.environ["ATLASCLOUD_KEY_FILE"]))
    candidates.extend([
        Path(".atlascloud.key"),
        Path.home() / "Downloads" / "Key.txt",
    ])

    for p in candidates:
        if p.is_file():
            text = p.read_text(encoding="utf-8-sig").strip()
            for raw_line in text.splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    if "ATLAS" in k.upper() or "KEY" in k.upper():
                        val = v.strip().strip('"').strip("'")
                        if val:
                            return val
                else:
                    return line.strip('"').strip("'")
    raise RuntimeError(
        "未找到 Atlas Cloud API Key。请通过 --api-key、环境变量 ATLASCLOUD_API_KEY 或 --key-file 提供。"
    )


def build_opener(proxy: str | None) -> urllib.request.OpenerDirector:
    if proxy:
        return urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener()


def http_json(
    opener: urllib.request.OpenerDirector,
    url: str,
    headers: dict[str, str],
    payload: dict | None = None,
    timeout: int = 120,
    retries: int = 3,
) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    method = "POST" if data is not None else "GET"
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            try:
                return e.code, json.loads(body)
            except Exception:
                return e.code, {"error_body": body}
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(min(2 ** attempt, 6))
    return 0, {"net_error": str(last_err)}


def parse_target_box(raw: str | None) -> list[float] | None:
    if not raw:
        return None
    parts = [float(x.strip()) for x in raw.split(",")]
    if len(parts) != 4 or parts[2] <= 0 or parts[3] <= 0:
        raise ValueError(f"--target-box 必须为 x,y,w,h 且 w,h > 0，收到: {raw}")
    return parts


def prepare_image_data_uri(image_path: Path, auto_upscale: bool = False) -> tuple[str, tuple[int, int], tuple[int, int]]:
    if not image_path.is_file():
        raise FileNotFoundError(f"输入图片不存在: {image_path}")
    with Image.open(image_path) as im:
        orig_w, orig_h = im.size
        ratio = orig_w / max(1, orig_h)
        if not (1.0 / 16.0 <= ratio <= 16.0):
            raise ValueError(f"图片宽高比 {ratio:.3f} 超出接口允许范围 [1/16, 16]")

        min_dim = min(orig_w, orig_h)
        max_dim = max(orig_w, orig_h)
        if min_dim < 512:
            if not auto_upscale:
                raise ValueError(
                    f"图片尺寸 {orig_w}x{orig_h} 存在小于 512px 的边（Atlas Cloud 要求 >= 512x512）。"
                    "请提高渲染倍率或加 --auto-upscale。"
                )
            scale = 512.0 / min_dim
            new_w = int(round(orig_w * scale))
            new_h = int(round(orig_h * scale))
            if max(new_w, new_h) > 6000:
                raise ValueError(f"等比放大后 {new_w}x{new_h} 超过 6000px 上限")
            resized = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            resized.save(buf, format="PNG")
            raw_bytes = buf.getvalue()
            mime = "image/png"
            send_size = (new_w, new_h)
        elif max_dim > 6000:
            raise ValueError(f"图片尺寸 {orig_w}x{orig_h} 超过 6000x6000 上限")
        else:
            raw_bytes = image_path.read_bytes()
            ext = image_path.suffix.lower().lstrip(".")
            mime = {
                "png": "image/png",
                "jpg": "image/jpeg",
                "jpeg": "image/jpeg",
                "webp": "image/webp",
                "bmp": "image/bmp",
                "tiff": "image/tiff",
                "tif": "image/tiff",
                "gif": "image/gif",
            }.get(ext, "image/png")
            send_size = (orig_w, orig_h)

    if len(raw_bytes) > 30 * 1024 * 1024:
        raise ValueError(f"图片体积 {len(raw_bytes)} 字节超过 30MB 上限")
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    return f"data:{mime};base64,{b64}", (orig_w, orig_h), send_size


def download_layers(
    opener: urllib.request.OpenerDirector,
    outputs: list[str],
    layers_dir: Path,
    max_workers: int = 6,
) -> list[Path]:
    layers_dir.mkdir(parents=True, exist_ok=True)

    def _one(idx_url: tuple[int, str]) -> Path:
        idx, url = idx_url
        out = layers_dir / f"layer_{idx:02d}.png"
        if out.exists() and out.stat().st_size > 0:
            return out
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with opener.open(req, timeout=45) as resp:
                    out.write_bytes(resp.read())
                return out
            except Exception as e:
                last_err = e
                if attempt < 3:
                    time.sleep(attempt * 1.5)
        raise RuntimeError(f"下载 {out.name} 失败: {last_err}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        return list(ex.map(_one, enumerate(outputs)))


def build_manifest_and_reconstruct(
    response_json: dict,
    layers_dir: Path,
    out_dir: Path,
    orig_image: Path | None = None,
    target_box: list[float] | None = None,
    skip_base: bool = False,
) -> dict:
    data = response_json.get("data", response_json)
    outputs = data.get("outputs") or []
    layers_meta = data.get("layers") or []
    image_results = data.get("image_results") or []

    base_path = layers_dir / "layer_00.png"
    if not base_path.is_file():
        raise FileNotFoundError(f"找不到底图 {base_path}")

    with Image.open(base_path) as base_im:
        base_w, base_h = base_im.size
        canvas_full = base_im.convert("RGBA") if not skip_base else Image.new("RGBA", (base_w, base_h), (0, 0, 0, 0))

    canvas_fg_only = Image.new("RGBA", (base_w, base_h), (0, 0, 0, 0))

    entries = []
    indexed = []
    for idx in range(len(outputs)):
        meta = layers_meta[idx] if idx < len(layers_meta) else {"z_index": idx}
        indexed.append((int(meta.get("z_index", idx)), idx, meta))
    indexed.sort(key=lambda x: (x[0], x[1]))

    for z_idx, idx, meta in indexed:
        fpath = layers_dir / f"layer_{idx:02d}.png"
        with Image.open(fpath) as im:
            im_w, im_h = im.size
            im_mode = im.mode
            rgba = im.convert("RGBA") if idx > 0 else None

        bbox = meta.get("bounding_box") or {}
        abs_box = bbox.get("absolute")
        norm_box = bbox.get("normalized")

        entry: dict = {
            "index": idx,
            "file": f"layers/{fpath.name}",
            "z_index": z_idx,
            "name": meta.get("name") or ("base" if idx == 0 else f"layer_{idx:02d}"),
            "description": meta.get("description", ""),
            "background": (image_results[idx].get("background") if idx < len(image_results) else ("opaque" if idx == 0 else "transparent")),
            "image_size": [im_w, im_h],
            "image_mode": im_mode,
            "bytes": fpath.stat().st_size,
        }

        if idx == 0:
            entry["css_pct"] = {"left": 0.0, "top": 0.0, "width": 100.0, "height": 100.0}
            if target_box:
                entry["target_rect"] = target_box
        else:
            if abs_box and len(abs_box) == 4:
                x1, y1, x2, y2 = [int(v) for v in abs_box]
                bw, bh = max(1, x2 - x1), max(1, y2 - y1)
                entry["bounding_box"] = {"absolute": [x1, y1, x2, y2], "normalized": norm_box}
                if rgba is not None:
                    scaled = rgba.resize((bw, bh), Image.Resampling.LANCZOS)
                    canvas_full.alpha_composite(scaled, (x1, y1))
                    canvas_fg_only.alpha_composite(scaled, (x1, y1))
            elif norm_box and len(norm_box) == 4:
                nx1, ny1, nx2, ny2 = norm_box
                x1 = int(round(nx1 / 1000.0 * base_w))
                y1 = int(round(ny1 / 1000.0 * base_h))
                x2 = int(round(nx2 / 1000.0 * base_w))
                y2 = int(round(ny2 / 1000.0 * base_h))
                bw, bh = max(1, x2 - x1), max(1, y2 - y1)
                entry["bounding_box"] = {"absolute": [x1, y1, x2, y2], "normalized": norm_box}
                if rgba is not None:
                    scaled = rgba.resize((bw, bh), Image.Resampling.LANCZOS)
                    canvas_full.alpha_composite(scaled, (x1, y1))
                    canvas_fg_only.alpha_composite(scaled, (x1, y1))

            if norm_box and len(norm_box) == 4:
                nx1, ny1, nx2, ny2 = norm_box
                entry["css_pct"] = {
                    "left": round(nx1 / 10.0, 3),
                    "top": round(ny1 / 10.0, 3),
                    "width": round((nx2 - nx1) / 10.0, 3),
                    "height": round((ny2 - ny1) / 10.0, 3),
                }
                if target_box:
                    tx, ty, tw, th = target_box
                    entry["target_rect"] = [
                        round(tx + tw * (nx1 / 1000.0), 3),
                        round(ty + th * (ny1 / 1000.0), 3),
                        round(tw * ((nx2 - nx1) / 1000.0), 3),
                        round(th * ((ny2 - ny1) / 1000.0), 3),
                    ]
            elif abs_box and len(abs_box) == 4:
                x1, y1, x2, y2 = abs_box
                entry["css_pct"] = {
                    "left": round(x1 / base_w * 100.0, 3),
                    "top": round(y1 / base_h * 100.0, 3),
                    "width": round((x2 - x1) / base_w * 100.0, 3),
                    "height": round((y2 - y1) / base_h * 100.0, 3),
                }
                if target_box:
                    tx, ty, tw, th = target_box
                    entry["target_rect"] = [
                        round(tx + tw * (x1 / base_w), 3),
                        round(ty + th * (y1 / base_h), 3),
                        round(tw * ((x2 - x1) / base_w), 3),
                        round(th * ((y2 - y1) / base_h), 3),
                    ]

        entries.append(entry)

    reconstructed_path = out_dir / "reconstructed.png"
    reconstructed_fg_path = out_dir / "reconstructed_fg_only.png"
    canvas_full.save(reconstructed_path)
    canvas_fg_only.save(reconstructed_fg_path)

    metrics: dict = {}
    if orig_image and orig_image.is_file():
        with Image.open(orig_image) as orig_im:
            orig_rgba = orig_im.convert("RGBA")
            orig_has_alpha = orig_rgba.getchannel("A").getextrema()[0] < 250
            orig_resized = orig_rgba.resize((base_w, base_h), Image.Resampling.LANCZOS)

        # 白底合成后对比 RGB meanDiff（兼顾原图透明与非透明情况）
        bg = Image.new("RGBA", (base_w, base_h), (255, 255, 255, 255))
        a_orig = np.asarray(Image.alpha_composite(bg, orig_resized).convert("RGB"), dtype=np.float32)
        a_full = np.asarray(Image.alpha_composite(bg, canvas_full).convert("RGB"), dtype=np.float32)
        a_fg = np.asarray(Image.alpha_composite(bg, canvas_fg_only).convert("RGB"), dtype=np.float32)
        metrics["orig_has_transparency"] = bool(orig_has_alpha)
        metrics["mean_diff_full_on_white"] = round(float(np.abs(a_orig - a_full).mean()), 3)
        metrics["mean_diff_fg_only_on_white"] = round(float(np.abs(a_orig - a_fg).mean()), 3)

    manifest = {
        "prediction_id": data.get("id"),
        "model": data.get("model"),
        "base_size": [base_w, base_h],
        "target_box": target_box,
        "latency_ms": data.get("latency_ms"),
        "charge_status": data.get("charge_status"),
        "layer_count": len(entries),
        "metrics": metrics,
        "layers": entries,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    write_preview_html(manifest, out_dir / "preview.html")
    return manifest


def write_preview_html(manifest: dict, html_path: Path) -> None:
    bw, bh = manifest["base_size"]
    imgs_html = []
    controls_html = []
    for item in manifest["layers"]:
        idx = item["index"]
        z = item["z_index"]
        pct = item.get("css_pct", {"left": 0, "top": 0, "width": 100, "height": 100})
        name = html.escape(str(item["name"]))
        desc = html.escape(str(item.get("description", "")))
        style = (
            f"position:absolute;left:{pct['left']}%;top:{pct['top']}%;"
            f"width:{pct['width']}%;height:{pct['height']}%;z-index:{z};pointer-events:none;"
        )
        imgs_html.append(
            f'<img id="ly-{idx}" src="{html.escape(item["file"])}" alt="{name}" style="{style}" data-z="{z}">'
        )
        controls_html.append(
            f'<label class="row" title="{desc}">'
            f'<input type="checkbox" checked onchange="toggleLayer({idx}, this.checked)">'
            f'<span class="z">z={z}</span>'
            f'<span class="nm">{name}</span>'
            f'</label>'
        )

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>Layer Decomposition Preview · {html.escape(str(manifest.get("prediction_id") or ""))}</title>
<style>
  body {{ margin:0; font:13px/1.5 system-ui,sans-serif; background:#15181e; color:#e6edf3; display:flex; min-height:100vh; }}
  .stage-wrap {{ flex:1; display:flex; align-items:center; justify-content:center; padding:24px; background:repeating-conic-gradient(#232832 0% 25%, #1b1f27 0% 50%) 50%/20px 20px; }}
  .stage {{ position:relative; width:min(72vh, 540px); aspect-ratio:{bw}/{bh}; box-shadow:0 12px 40px rgba(0,0,0,.5); overflow:hidden; }}
  .panel {{ width:340px; padding:16px; background:#1b1f27; border-left:1px solid #2d333f; overflow:auto; }}
  .meta {{ font-size:12px; color:#9ba3b4; margin-bottom:12px; }}
  .row {{ display:flex; align-items:center; gap:8px; padding:6px 8px; border-radius:6px; cursor:pointer; }}
  .row:hover {{ background:#262c38; }}
  .z {{ font-family:monospace; color:#7ee787; min-width:34px; }}
  .nm {{ flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
</style>
</head>
<body>
  <div class="stage-wrap">
    <div class="stage">
      {"".join(imgs_html)}
    </div>
  </div>
  <div class="panel">
    <h3 style="margin:0 0 8px">拆层原位预览 ({manifest["layer_count"]} 层)</h3>
    <div class="meta">基准画布: {bw}×{bh}<br>指标: {html.escape(json.dumps(manifest.get("metrics", {}), ensure_ascii=False))}</div>
    {"".join(controls_html)}
  </div>
  <script>
    function toggleLayer(idx, on) {{
      const el = document.getElementById('ly-' + idx);
      if (el) el.style.display = on ? 'block' : 'none';
    }}
  </script>
</body>
</html>
"""
    html_path.write_text(doc, encoding="utf-8")


def poll_until_done(
    opener: urllib.request.OpenerDirector,
    api_key: str,
    pred_id: str,
    out_dir: Path,
    timeout_sec: int = 240,
) -> dict:
    poll_url = POLL_URL_TMPL.format(pred_id=pred_id)
    headers = {"Authorization": f"Bearer {api_key}", "User-Agent": USER_AGENT}
    t0 = time.time()
    deadline = t0 + timeout_sec
    last_status = None
    while time.time() < deadline:
        time.sleep(3)
        status_code, res = http_json(opener, poll_url, headers, None, timeout=60, retries=3)
        if status_code == 0:
            print(f"[poll net retry] {res.get('net_error')}", flush=True)
            continue
        p_data = res.get("data", res)
        cur = p_data.get("status")
        if cur and cur != last_status:
            print(f"[{time.time() - t0:.1f}s] status -> {cur}", flush=True)
            last_status = cur
        if cur in ("completed", "succeeded"):
            (out_dir / "response.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
            return res
        if cur in ("failed", "timeout", "cancelled", "canceled"):
            (out_dir / "response.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
            raise RuntimeError(
                f"Atlas Cloud 任务失败 (HTTP {status_code}, error_code={p_data.get('error_code')}): "
                f"{p_data.get('error') or res.get('message')}"
            )
        if status_code != 200:
            print(f"[poll HTTP {status_code}] {res}", flush=True)
    raise TimeoutError(f"轮询超时（>{timeout_sec}s），prediction_id={pred_id}，可用 resume 继续查结果。")


def cmd_decompose(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    layers_dir = out_dir / "layers"

    api_key = load_api_key(args.api_key, args.key_file)
    proxy = None if args.no_proxy else args.proxy
    opener = build_opener(proxy)
    target_box = parse_target_box(args.target_box)

    orig_path = Path(args.image)
    data_uri, orig_size, send_size = prepare_image_data_uri(orig_path, auto_upscale=args.auto_upscale)
    print(f"输入图片: {orig_path.name} ({orig_size[0]}x{orig_size[1]} -> 提交 {send_size[0]}x{send_size[1]}), proxy={proxy}", flush=True)

    payload = {
        "model": args.model,
        "prompt": args.prompt,
        "image": data_uri,
        "size": args.size,
        "output_format": args.output_format,
        "optimize_prompt_options": {"mode": args.optimize_mode},
        "enable_sync_mode": False,
        "enable_base64_output": False,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": USER_AGENT,
    }
    status_code, gen_res = http_json(opener, GENERATE_URL, headers, payload, timeout=120, retries=2)
    if status_code != 200:
        raise RuntimeError(f"提交失败 HTTP {status_code}: {json.dumps(gen_res, ensure_ascii=False)}")

    pred_id = (gen_res.get("data") or gen_res).get("id")
    if not pred_id:
        raise RuntimeError(f"未返回 prediction_id: {gen_res}")
    print(f"已提交 prediction_id={pred_id}", flush=True)

    final_res = poll_until_done(opener, api_key, pred_id, out_dir, timeout_sec=args.timeout)
    outputs = (final_res.get("data") or final_res).get("outputs") or []
    print(f"生成完成，共 {len(outputs)} 个图层，开始下载...", flush=True)
    download_layers(opener, outputs, layers_dir)
    manifest = build_manifest_and_reconstruct(
        final_res, layers_dir, out_dir, orig_image=orig_path, target_box=target_box, skip_base=args.skip_base
    )
    print(
        f"全部完成 -> {out_dir / 'manifest.json'} | layers={manifest['layer_count']} | "
        f"metrics={manifest['metrics']}",
        flush=True,
    )
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    layers_dir = out_dir / "layers"

    api_key = load_api_key(args.api_key, args.key_file)
    proxy = None if args.no_proxy else args.proxy
    opener = build_opener(proxy)
    target_box = parse_target_box(args.target_box)

    final_res = poll_until_done(opener, api_key, args.prediction_id, out_dir, timeout_sec=args.timeout)
    outputs = (final_res.get("data") or final_res).get("outputs") or []
    print(f"恢复成功，共 {len(outputs)} 个图层，开始下载...", flush=True)
    download_layers(opener, outputs, layers_dir)
    orig_path = Path(args.orig_image) if args.orig_image else None
    manifest = build_manifest_and_reconstruct(
        final_res, layers_dir, out_dir, orig_image=orig_path, target_box=target_box, skip_base=args.skip_base
    )
    print(f"全部完成 -> {out_dir / 'manifest.json'} | metrics={manifest['metrics']}", flush=True)
    return 0


def cmd_compose(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    response_json = json.loads(Path(args.response_json).read_text(encoding="utf-8"))
    layers_dir = Path(args.layers_dir)
    orig_path = Path(args.orig_image) if args.orig_image else None
    target_box = parse_target_box(args.target_box)
    manifest = build_manifest_and_reconstruct(
        response_json, layers_dir, out_dir, orig_image=orig_path, target_box=target_box, skip_base=args.skip_base
    )
    print(f"拼接完成 -> {out_dir / 'manifest.json'} | layers={manifest['layer_count']} | metrics={manifest['metrics']}", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Atlas Cloud Seedream Layer Decomposition 工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_common(p: argparse.ArgumentParser, need_auth: bool = True) -> None:
        if need_auth:
            p.add_argument("--api-key", default=None, help="Atlas Cloud API Key（不传则读环境变量/Key文件）")
            p.add_argument("--key-file", default=None, help="API Key 文件路径")
            p.add_argument("--proxy", default=DEFAULT_PROXY, help=f"代理地址（默认 {DEFAULT_PROXY}）")
            p.add_argument("--no-proxy", action="store_true", help="禁用代理直连")
            p.add_argument("--timeout", type=int, default=240, help="轮询超时秒数（默认 240）")
        p.add_argument("--orig-image", default=None, help="原图路径（用于计算还原 meanDiff）")
        p.add_argument("--target-box", default=None, help="原画板区域 x,y,w,h，自动输出 target_rect")
        p.add_argument("--skip-base", action="store_true", help="拼接校验时不叠加底图 layer_00（透明插画适用）")

    p_dec = sub.add_parser("decompose", help="提交图片执行云端图层拆解并生成原位清单")
    p_dec.add_argument("image", help="输入图片路径（宽高需在 512..6000px，最大 30MB）")
    p_dec.add_argument("out_dir", help="输出目录")
    p_dec.add_argument("--prompt", default="", help="可选拆分提示词或 <bbox>x1 y1 x2 y2</bbox>")
    p_dec.add_argument("--model", default=DEFAULT_MODEL, help=f"模型 ID（默认 {DEFAULT_MODEL}）")
    p_dec.add_argument("--size", default="auto", choices=["auto", "1K", "1.5K", "2K"], help="输出分辨率档位")
    p_dec.add_argument("--output-format", default="png", choices=["png", "jpeg"], help="底图格式")
    p_dec.add_argument("--optimize-mode", default="standard", choices=["standard", "fast"], help="提示词优化模式")
    p_dec.add_argument("--auto-upscale", action="store_true", help="当最小边 < 512px 时自动等比放大到 512px")
    add_common(p_dec, need_auth=True)

    p_res = sub.add_parser("resume", help="断点续查已提交的 prediction_id 并下载生成清单")
    p_res.add_argument("prediction_id", help="Atlas Cloud prediction ID")
    p_res.add_argument("out_dir", help="输出目录")
    add_common(p_res, need_auth=True)

    p_cmp = sub.add_parser("compose", help="离线读取 response.json + layers/ 重新生成 manifest/reconstructed/preview")
    p_cmp.add_argument("response_json", help="response.json 路径")
    p_cmp.add_argument("layers_dir", help="已下载的 layers 目录")
    p_cmp.add_argument("out_dir", help="输出目录")
    add_common(p_cmp, need_auth=False)

    args = parser.parse_args()
    if args.cmd == "decompose":
        return cmd_decompose(args)
    if args.cmd == "resume":
        return cmd_resume(args)
    if args.cmd == "compose":
        return cmd_compose(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
