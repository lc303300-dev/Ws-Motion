"""Plans and inputs for the four image folders. Nothing here submits a generation."""
from fractions import Fraction
from pathlib import Path
from typing import get_args

from motionforge.schema.drama import Aspect, Material
from motionforge.schema.project import resolve_asset
from . import story_episode as episode
from .story_provenance import fingerprint

TEMPLATE = Path(__file__).resolve().parent / "web" / "character-template.png"
TEMPLATE_SHA = "bbbecf46cb5162e0c1f0d27d4fb15791dec52ff382735c81b8d20c98defc653b"
SEVEN_TEMPLATE = TEMPLATE.with_name("character-template-seven.png")
SEVEN_SHA = "ef84ec14e2b800305fd7c6c8d90e0b4239616d4144d3d2aeb17d1438e2ab5964"
KINDS = ("character", "scene", "shot", "prop")
RATIOS = {value: float(Fraction(value.replace(":", "/"))) for value in get_args(Aspect)}
SLOTS = {"character": "portrait", "scene": "location", "shot": "composition", "prop": "object"}


def integrate_plan(doc, ep, edit):
    """Agent suggestions fill gaps, never rename, re-enable, select or overwrite a user's row."""
    kinds = edit["kinds"]
    rows = edit["cards"]
    if not isinstance(kinds, list) or not kinds or not all(
            k in KINDS or (k == "reference" and ep.get("ad")) for k in kinds):
        raise ValueError("请检查需整理的资料种类")
    if not (ep["pages"] or (ep.get("ad") or {}).get("rows")) or episode.script_hash(ep) != edit["scriptHash"]:
        raise ValueError("本集脚本有变化，请重新读取脚本后再整理")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        raise ValueError("每次可整理 1–128 行")
    old = {c["id"]: c for c in ep["materials"]}
    names = {(c["kind"], c["name"]) for c in old.values()}
    seen = set()
    suggestions = []
    for row in rows:
        if not isinstance(row, dict) or row.keys() - {"id", "name", "kind", "description", "recipe", "tasks"}:
            raise ValueError("整理只可填写名称、要求和参考，不能替用户选图")
        card = Material.model_validate(row)
        if card.tasks and (ep.get("ad") or not episode.content(ep, "execution")):
            raise ValueError("仅短剧已有执行脚本时可以指定镜头组")
        if card.tasks and set(card.tasks) - {t.name for t in episode.layout(ep)}:
            raise ValueError("请核对执行脚本里的镜头组编号")
        if card.kind not in kinds or card.id in seen:
            raise ValueError("请核对这次整理的种类和卡号")
        seen.add(card.id)
        current = old.get(card.id)
        if current is not None:
            if current["kind"] != card.kind or current["name"] != card.name or current.get("disabled"):
                raise ValueError(f"「{card.name}」已停用或卡号不符，请核对原卡")
            patch = {"id": card.id}
            if not current.get("description", "").strip() and card.description:
                patch["description"] = card.description
            if card.tasks and not current.get("tasks"):
                patch["tasks"] = card.tasks
            if card.recipe:
                before = current.get("recipe") or {}
                image = recipe_for(current).get("imageId") or card.recipe.imageId
                links = before.get("links") or card.recipe.links
                if image or links:
                    patch["recipe"] = dict(before, imageId=image, links=links)
        else:
            if (card.kind, card.name) in names or card.id.startswith("linked-"):
                raise ValueError(f"「{card.name}」已存在或编号被占用，请沿用原卡号")
            names.add((card.kind, card.name))
            patch = dict(row)
            if card.kind != "reference":
                patch["recipe"] = row.get("recipe") or dict(imageId=None, links=[])
        suggestions.append(patch)
    for patch in suggestions:
        episode.apply(doc, {"op": "storyCard", "episode": ep["name"], "card": patch})
    disabled = {c["id"] for c in ep["materials"] if c.get("disabled")}
    for row in suggestions:
        if disabled.intersection((row.get("recipe") or {}).get("links", [])):
            raise ValueError("不能把已停用的卡分配给新镜头")


def project_ratio(doc):
    canvas = doc["meta"]["renderCanvas"]
    aspect = canvas["width"] / canvas["height"]
    return min(RATIOS, key=lambda label: abs(RATIOS[label] - aspect))


def ratio(doc, ep, kind, refs=()):
    if kind == "character" and refs and refs[0].get("variant") == "seven":
        return "3:4"
    if kind == "prop":
        return "1:1"
    if kind == "shot" or (ep.get("ad") and kind == "scene"):
        return ep.get("shotRatio") or project_ratio(doc)
    return "16:9"


def recipe_for(card):
    # A manually uploaded, already selected picture is also the original guide until explicitly cleared.
    return card.get("recipe") or dict(imageId=card.get("assetId"), links=[])


def inputs(ep, card, by_id, banned):
    """Ordered roles, matching the exact order the image tool will receive."""
    kind = card["kind"]
    recipe = recipe_for(card)
    result = []
    if kind == "character":
        # Keep existing three-view receipts and accepted candidate signatures intact.
        template = dict(role="template")
        if recipe.get("template") == "seven":
            template["variant"] = "seven"
        result.append(template)
    image = recipe.get("imageId")
    if image:
        result.append(dict(role=SLOTS[kind], assetId=image))
    if ep.get("sceneStyleId") and (kind == "scene" or (ep.get("ad") and kind == "shot")):
        result.append(dict(role="style", assetId=ep["sceneStyleId"]))
    for link in recipe.get("links", []):
        ref = by_id.get(link)
        if not ref or ref.get("disabled") or ref.get("medium") or ref["kind"] not in ("character", "scene", "prop","reference"):
            raise ValueError(f"「{card['name']}」引用的卡已停用或移除，请更换")
        if not ref.get("assetId"):
            raise ValueError(f"请先为「{ref['name']}」选择一张图，再生成「{card['name']}」")
        result.append(dict(role=ref["kind"], card=link, name=ref["name"], assetId=ref["assetId"]))
    # A guide pinned to its own row remains usable after the first candidate replaces
    # the uploaded original. Other rows still must use the currently chosen version.
    own = {c["assetId"] for c in card.get("candidates", [])}
    if any(item.get("assetId") in banned and not (
        item["role"] == SLOTS[kind] and image in own
        and not any(c.get("disabled") and c.get("assetId") == image for c in ep["materials"])
    ) for item in result):
        raise ValueError(f"「{card['name']}」的参考已停用或被替换，请重新选择")
    return result


def signature(doc, ep, card, refs):
    return episode.digest([card["id"], card["kind"], card["name"], card.get("description", ""),
                           ratio(doc, ep, card["kind"], refs), refs])


def problems(doc, ep):
    """Return only actionable problems, without loading media while browsing."""
    from .story_materials import disabled_assets
    by_id = {c["id"]: c for c in ep["materials"]}
    banned = disabled_assets(doc, ep["name"])
    warnings, earlier = {}, {}
    for key, card in by_id.items():
        if card["kind"] not in KINDS or card.get("disabled"):
            continue
        try:
            expected = signature(doc, ep, card, inputs(ep, card, by_id, banned))
        except ValueError as error:
            expected = None
            warnings[key] = str(error)
        old = {v["assetId"] for v in card.get("candidates", []) if v.get("source")}
        old.difference_update(v["assetId"] for v in card.get("candidates", []) if v.get("source") == expected)
        if old:
            earlier[key] = sorted(old)
    return warnings, earlier


def resolve_inputs(doc, root, refs, *, verify=True):
    """Resolve only server-side project IDs and packaged, hash-checked templates."""
    result = []
    for ref in refs:
        if ref["role"] == "template":
            variant = ref.get("variant", "three")
            if variant not in ("three", "seven"):
                raise ValueError("请从已有的角色模板中选择")
            path, expected = (SEVEN_TEMPLATE, SEVEN_SHA) if variant == "seven" else (TEMPLATE, TEMPLATE_SHA)
        else:
            asset = doc.get("assets", {}).get(ref["assetId"])
            if not asset or asset["type"] != "image":
                raise ValueError("缺少参考图片，请核对当前项目")
            path = resolve_asset(root, asset["src"])
        if not path.is_file() or (verify and not path.stat().st_size):
            raise ValueError("参考文件不可用，请重新选择")
        actual = fingerprint(path)
        if ref["role"] == "template" and actual != expected:
            raise ValueError("角色卡模板有变化，请检查模板")
        result.append(dict(**ref, path=str(path), sha256=actual))
    return result


def available():
    """Only offer the explicitly enabled paid image route, never infer a fallback."""
    from .api_settings import APISettings
    return any(item["providerId"] == "dreamina-cli"
               for item in APISettings().catalog()["byCategory"]["image"])
