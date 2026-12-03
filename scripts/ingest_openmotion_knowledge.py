"""Extract portable motion notes from the local read-only OpenMotion library."""

import argparse
import json
import math
import re
import shutil
from pathlib import Path

from motionforge.io import atomic_text


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("F:/LiuCan/AI/DSH/openmotion-suite/OpenMotion/library")
ROUTING = re.compile(r"openmotion[_.-](?:media|assets|project|tool)|\b(?:MCP|GSAP|DOM|HTML|CSS|JSON-RPC|npm)\b", re.I)
WEB_LINK = re.compile(r"!?\[([^\]]*)\]\((?:https?://|/|\.).*?\)|https?://[^\s)\]>]+")


def cleaned(text):
    text = re.sub(r"(?ms)^\s*```[^\n]*\n.*?^\s*```[^\n]*\n?", "", text)
    output = []
    for line in text.splitlines():
        if ROUTING.search(line) or line.lstrip().startswith("<"):
            continue
        line = WEB_LINK.sub(lambda match: match[1] or "", line)
        output.append(line.rstrip().replace("`", ""))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(output)).strip()


def sections(markdown):
    pieces = re.split(r"(?m)^##\s+(.+?)\s*$", markdown)
    return {label.strip(): cleaned(body) for label, body in zip(pieces[1::2], pieces[2::2])}


def recipe(path, root):
    document = path.read_text(encoding="utf-8-sig")
    heading = re.search(r"(?m)^#\s+(.+)$", document)
    title = heading[1].strip().removeprefix("OpenMotion · ") if heading else path.parent.name
    use = re.search(r"(?mi)^\*\*Use for:\*\*\s*(.+)$", document)
    description = re.search(r"(?ms)^description:\s*[>|-]*\s*(.*?)(?=^---|^\w+:)", document)
    blocks = {label.casefold(): description for label, description in sections(document).items()}
    record = {"id": path.parent.name, "title": title,
              "use_for": cleaned(use[1] if use else description[1].strip().removeprefix("OpenMotion — ") if description else ""),
              **{key: blocks.get(key, "") for key in ("look", "motion", "inputs", "avoid", "review")},
              "source": path.relative_to(root).as_posix()}
    return record


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}


def tags_for(entry, original):
    values = []
    for field in ("motionTags", "visualPresentation", "promotionalUseCases", "category"):
        raw = original.get(field)
        if isinstance(raw, str):
            values.extend(re.split(r"[,，、;；]", raw))
        elif isinstance(raw, list):
            values.extend(raw)
    for field in ("industries", "colors"):
        values.extend(entry.get(field) or [])
    return list(dict.fromkeys(value.strip() for value in values if isinstance(value, str) and value.strip()))


def timing_rows(markdown):
    rows = []
    for line in cleaned(markdown).splitlines():
        if not line.lstrip().startswith("|"):
            continue
        columns = [piece.strip() for piece in line.strip().strip("|").split("|")]
        if len(columns) < 2 or not re.search(r"\d", columns[0]):
            continue
        if re.search(r"[s秒:–—~-]", columns[0]) and columns[1]:
            rows.append({"time": columns[0], "beat": " · ".join(piece for piece in columns[1:] if piece)})
    return rows


def narrative_rows(timeline):
    rows = []
    for stage in timeline.get("narrativeStages", []):
        start, end = stage.get("start"), stage.get("end")
        label = cleaned(stage.get("label") or stage.get("title") or "")
        if isinstance(start, (int, float)) and isinstance(end, (int, float)) and start < end and label:
            rows.append({"time": f"{start:.4g}–{end:.4g}s", "beat": label,
                         "status": stage.get("status", "source annotation")})
    return rows


def storyboard(directory, root):
    package = read_json(directory / "template.json")
    entry = package.get("entry", package)
    original = entry.get("original", {})
    path = directory / "source/motion.md"
    markdown = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    manifest = read_json(directory / "source/manifest.json")
    dimension = manifest.get("canvas", {})
    width, height = dimension.get("width") or entry.get("width"), dimension.get("height") or entry.get("height")
    aspect = None
    if width and height:
        divisor = math.gcd(int(width), int(height))
        if divisor:
            aspect = f"{int(width)//divisor}:{int(height)//divisor}"
    raw = manifest.get("durationSeconds") or original.get("durationSeconds")
    try:
        duration = float(raw) if raw not in ("", None) else None
        if duration is not None and not math.isfinite(duration):
            duration = None
    except (TypeError, ValueError):
        duration = None
    blocks = sections(markdown)
    visual = [cleaned(original.get("styleDescription") or "")]
    adaptations = []
    for label, body in blocks.items():
        if re.search(r"配色|字体|视觉|画面|字形|构图|材质|look|visual|color|typography", label, re.I):
            visual.append(body)
        if re.search(r"改编|替换|适配|复用|还原|检验|adapt|replace|reuse|review", label, re.I):
            adaptations.append(body)
    review = cleaned(original.get("reviewFocus") or "")
    if review:
        adaptations.append(review)
    timing = timing_rows(markdown)
    timing_source = "source/motion.md" if timing else "source/timeline.json"
    if not timing:
        timing = narrative_rows(read_json(directory / "source/timeline.json"))
    heading = re.search(r"(?m)^#\s+(.+)$", markdown)
    return {"id": directory.name, "title_zh": original.get("templateName") or (heading[1] if heading else directory.name),
            "tags": tags_for(entry, original), "aspect": aspect, "duration": duration, "fps": manifest.get("fps"),
            "summary": cleaned(original.get("summary") or ""), "visual_system": [part for part in visual if part],
            "timing_table": timing, "timing_source": timing_source if timing else None,
            "adaptation_rules": [part for part in adaptations if part],
            "source": directory.relative_to(root).as_posix()}


def jsonl(destination, records):
    atomic_text(destination, "".join(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
                                     for record in records))


def ingest(source, output):
    source = source.resolve(strict=True)
    output = output.resolve()
    if output.is_relative_to(source.parent):
        raise ValueError("knowledge output must be outside the read-only OpenMotion source tree")
    recipes = [recipe(path, source) for path in sorted(source.glob("skills/*/SKILL.md"))]
    boards = [storyboard(path, source) for path in sorted(source.glob("templates/catalog/motion-*")) if path.is_dir()]
    if not recipes or not boards:
        raise ValueError("the source library is missing skills or motion templates")
    for item in recipes:
        sections_md = "\n\n".join(f"## {key.title().replace('_', ' ')}\n\n{item[key]}" for key in (
            "use_for", "look", "motion", "inputs", "avoid", "review") if item[key])
        card = f"# {item['title']}\n\n{sections_md}\n\nOpenMotion · {item['source']} · Apache-2.0\n"
        atomic_text(output / "recipes/cards" / (item["id"] + ".md"), card)
    recipe_index = [{**item, **{field: item[field][:260] for field in ("look", "motion", "inputs", "avoid", "review")}}
                    for item in recipes]
    jsonl(output / "recipes/recipes_index.jsonl", recipe_index)
    jsonl(output / "storyboards/storyboards_index.jsonl", boards)
    shutil.copyfile(source.parent / "LICENSE", output / "LICENSE-OPENMOTION.txt")
    atomic_text(output / "NOTICE.md", "# OpenMotion 来源与许可\n\n"
                "动效配方与分镜索引整理自本机 OpenMotion 的 `library/skills` 与 `library/templates/catalog`。"
                "保留配方出处、视觉规律、节奏和可迁移约束。文本依据上游 Apache-2.0 授权整理。\n\n"
                "上游授权全文见 [LICENSE-OPENMOTION.txt](LICENSE-OPENMOTION.txt)。"
                "原始商业参考片及品牌素材的权利归原权利人。\n")
    return {"recipes": len(recipes), "storyboards": len(boards), "cards": len(recipes),
            "storyboardsWithTiming": sum(bool(record["timing_table"]) for record in boards),
            "output": str(output)}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, default=SOURCE)
    cli.add_argument("--output", type=Path, default=ROOT / "knowledge")
    args = cli.parse_args()
    print(json.dumps(ingest(args.source, args.output), ensure_ascii=False, indent=2))
