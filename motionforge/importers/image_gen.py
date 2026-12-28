"""Generate an image via an authorized AI Services API (fallback when Agent built-in image model is unavailable)."""
import base64
import io
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from PIL import Image

from motionforge.io import replace_file
from motionforge.studio.api_settings import APISettings, SettingsError, _NoRedirect


def _post_json(url: str, key: str, body: dict, timeout: int) -> dict:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "MotionForge/0.1",
    }
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers=headers,
    )
    with build_opener(_NoRedirect).open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def _download_bytes(url: str, timeout: int = 60) -> bytes:
    request = Request(url, headers={"User-Agent": "MotionForge/0.1"})
    with build_opener(_NoRedirect).open(request, timeout=timeout) as response:
        return response.read()


def _sanitize_http_error(error: HTTPError) -> str:
    try:
        detail = error.read().decode("utf-8", errors="replace")[:300]
        detail = re.sub(r"sk-[A-Za-z0-9_-]+", "[REDACTED]", detail)
    except Exception:
        detail = ""
    finally:
        error.close()
    return f"HTTP {error.code}: {detail}" if detail else f"HTTP {error.code}"


def _extract_from_chat(payload: dict) -> bytes | None:
    choices = payload.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return None
    message = choices[0].get("message") or {}
    content = message.get("content")
    texts = []
    if isinstance(content, str):
        texts.append(content)
    elif isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "image_url":
                img_url = part.get("image_url")
                url = img_url.get("url") if isinstance(img_url, dict) else img_url
                if isinstance(url, str):
                    texts.append(url)
            elif isinstance(part.get("text"), str):
                texts.append(part["text"])
    blob = "\n".join(texts)
    match_b64 = re.search(r"data:image/[a-zA-Z0-9.+-]+;base64,([A-Za-z0-9+/=\r\n]+)", blob)
    if match_b64:
        return base64.b64decode(match_b64.group(1))
    match_url = re.search(r"https?://[^\s)\"'<>]+", blob)
    if match_url:
        return _download_bytes(match_url.group(0))
    return None


def _save_image_atomic(output: Path, raw: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(raw)) as img:
        img.verify()
    with Image.open(io.BytesIO(raw)) as img:
        width, height = img.size
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(f".{output.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(raw)
        replace_file(tmp, output)
    finally:
        tmp.unlink(missing_ok=True)
    return width, height


def generate(
    output: Path,
    prompt: str,
    *,
    model: str | None = None,
    provider_id: str | None = None,
    size: str | None = None,
    timeout: int = 120,
) -> dict:
    cleaned = prompt.strip()
    if not 1 <= len(cleaned) <= 4000:
        raise SettingsError("图片提示词须为 1 至 4000 字符。")
    provider, secret, resolved_model = APISettings().resolve_api(
        "image", provider_id=provider_id, model=model
    )
    if not resolved_model:
        raise SettingsError("请先在设置的 AI 服务中选择图片模型或通过 --model 指定。")
    key = secret.get_secret_value()
    base_url = provider["baseUrl"].rstrip("/")
    gen_body: dict = {"model": resolved_model, "prompt": cleaned, "n": 1}
    if size:
        gen_body["size"] = size

    errors = []
    endpoint = None
    raw = None

    try:
        payload = _post_json(f"{base_url}/images/generations", key, gen_body, timeout)
        data = payload.get("data") or []
        if data and isinstance(data[0], dict):
            item = data[0]
            if item.get("b64_json"):
                raw = base64.b64decode(item["b64_json"])
            elif item.get("url"):
                raw = _download_bytes(item["url"])
        if raw:
            endpoint = "/images/generations"
        else:
            errors.append("/images/generations: 响应中未包含图片数据")
    except HTTPError as error:
        errors.append(f"/images/generations: {_sanitize_http_error(error)}")
    except (OSError, URLError, ValueError) as error:
        errors.append(f"/images/generations: {type(error).__name__}: {error}")

    if raw is None:
        try:
            payload = _post_json(
                f"{base_url}/chat/completions",
                key,
                {"model": resolved_model, "messages": [{"role": "user", "content": cleaned}]},
                timeout,
            )
            raw = _extract_from_chat(payload)
            if raw:
                endpoint = "/chat/completions"
            else:
                errors.append("/chat/completions: 响应中未解析出图片")
        except HTTPError as error:
            errors.append(f"/chat/completions: {_sanitize_http_error(error)}")
        except (OSError, URLError, ValueError) as error:
            errors.append(f"/chat/completions: {type(error).__name__}: {error}")

    if raw is None:
        raise RuntimeError("API 生图失败：" + "；".join(errors))

    target = Path(output).resolve()
    width, height = _save_image_atomic(target, raw)
    return {
        "ok": True,
        "providerId": provider["id"],
        "provider": provider["name"],
        "model": resolved_model,
        "endpoint": endpoint,
        "path": str(target),
        "width": width,
        "height": height,
        "bytes": len(raw),
    }
