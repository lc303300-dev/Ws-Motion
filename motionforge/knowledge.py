"""Search portable motion recipes and timing references without a service."""

import json
import math
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1] / "knowledge"
CATALOG = os.environ.get("OPENMOTION_CATALOG")
CASE_ID = re.compile(r"motion-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
SYNONYMS = {"地图": ("map", "cartography", "地铁", "轨道", "地理", "地标", "线路", "路线"),
            "科技": ("tech", "technology", "科技感", "数字", "数据", "future", "futuristic"),
            "文字": ("type", "typography", "字幕", "标题", "text"),
            "地产": ("建筑", "人居", "楼盘", "architecture", "real estate"),
            "产品": ("product", "品牌", "演示")}


def compact(value):
    return unicodedata.normalize("NFKC", value).casefold()


def records(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def has(word, value):
    if word.isascii():
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", value))
    return word in value


def case_asset(case, name, catalog=CATALOG):
    if not catalog or CASE_ID.fullmatch(case) is None:
        return None
    root = Path(catalog).expanduser().resolve()
    directory = (root / case / "source").resolve()
    path = (directory / name).resolve()
    if directory.is_relative_to(root) and path.is_relative_to(directory) and path.is_file():
        return path
    return None


def dynamic_reference(case, catalog=CATALOG):
    manifest = case_asset(case, "manifest.json", catalog)
    if manifest is None:
        return None
    demo, original = None, None
    try:
        items = json.loads(manifest.read_text(encoding="utf-8-sig")).get("demos") or []
        for item in sorted(items, key=lambda row: row.get("id") != "sequence"):
            src, duration = item.get("src"), item.get("duration")
            if isinstance(src, str) and src.startswith("demos/") and src.endswith(".html") \
                    and isinstance(duration, (int, float)) and math.isfinite(duration) and duration > .15 \
                    and item.get("status") == "authored" and case_asset(case, src, catalog):
                demo = {"url": f"/reference-assets/{case}/{src}", "duration": duration}
                break
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    try:
        metadata = json.loads((manifest.parent.parent / "template.json").read_text(encoding="utf-8-sig"))
        entry = metadata.get("entry", metadata).get("original", {})
        for url in (entry.get("videoPreview"), entry.get("sourceVideoUrl")):
            if isinstance(url, str) and (parts := urlsplit(url)).scheme == "https" \
                    and parts.netloc == "r.open-design.ai" and parts.path.startswith("/files/"):
                original = url
                break
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    if original or demo:
        board = case_asset(case, "preview.html", catalog)
        return {"demo": demo, "original": original, "board": f"/reference-assets/{case}/preview.html" if board else None}
    return None


def _brief_record(result):
    keep = ("type", "id", "score", "matched", "title", "title_zh", "aspect", "duration", "fps", "summary", "use_for", "preview")
    out = {k: result[k] for k in keep if k in result}
    if "tags" in result and isinstance(result["tags"], list):
        out["tags"] = result["tags"][:6]
    return out


def lookup(item_id, root=ROOT):
    for category, path in (("recipe", root / "recipes/recipes_index.jsonl"),
                           ("storyboard", root / "storyboards/storyboards_index.jsonl")):
        for record in records(path):
            if record.get("id") == item_id:
                item = {"type": category, **record}
                if category == "storyboard":
                    item["preview"] = dynamic_reference(record["id"])
                return item
    raise ValueError(f"knowledge item not found: {item_id}")


def search(query, limit, root=ROOT, *, dynamic=False, brief=False):
    terms = re.findall(r"[A-Za-z0-9-]+|[\u3400-\u9fff]+", compact(query))
    if not terms or not 1 <= limit <= 50:
        raise ValueError("search requires a query and top between 1 and 50")
    ranked = []
    for category, path in (("recipe", root / "recipes/recipes_index.jsonl"),
                           ("storyboard", root / "storyboards/storyboards_index.jsonl")):
        for record in records(path):
            title = compact(record.get("title") or record["title_zh"])
            tags = compact(" ".join(record.get("tags", [])))
            fields = ("summary", "visual_system", "timing_table") if category == "storyboard" else ("use_for", "look", "motion")
            body = compact(" ".join(str(record.get(field, "")) for field in fields))
            score, matched = 0.0, []
            for index, term in enumerate(terms):
                aliases = SYNONYMS.get(term, ())
                strength = 12 * has(term, title) + 7 * has(term, tags) + 4 * has(term, body)
                strength += max((5 * has(alias, title) + 3 * has(alias, tags) + 2 * has(alias, body)
                                 for alias in aliases), default=0)
                if strength:
                    matched.append(term)
                    score += strength * (1.25 if index == 0 else 1)
            if score:
                score += 3 * (len(matched) - 1)
                ranked.append((-score, record["id"], {"type": category, "score": round(score, 2), "matched": matched, **record}))
    results = []
    for _, _, result in sorted(ranked, key=lambda item: item[:2]):
        if result["type"] == "storyboard":
            result["preview"] = dynamic_reference(result["id"])
        if dynamic and not result.get("preview"):
            continue
        results.append(_brief_record(result) if brief else result)
        if len(results) == limit:
            break
    return results
