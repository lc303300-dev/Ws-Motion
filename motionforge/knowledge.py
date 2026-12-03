"""Search portable motion recipes and timing references without a service."""

import json
import re
import unicodedata
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1] / "knowledge"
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


def search(query, limit, root=ROOT):
    terms = re.findall(r"[A-Za-z0-9-]+|[\u3400-\u9fff]+", compact(query))
    if not terms or not 1 <= limit <= 50:
        raise ValueError("search requires a query and top between 1 and 50")
    ranked = []
    for category, path in (("recipe", root / "recipes/recipes_index.jsonl"),
                           ("storyboard", root / "storyboards/storyboards_index.jsonl")):
        for record in records(path):
            title = compact(record.get("title") or record["title_zh"])
            tags = compact(" ".join(record.get("tags", [])))
            body = compact(json.dumps(record, ensure_ascii=False))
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
    return [result for _, _, result in sorted(ranked, key=lambda item: item[:2])[:limit]]
