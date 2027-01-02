"""Bind image requests to explicit episode materials, independently of shots."""
import re

from .story_episode import content, detail, digest, find_episode


def disabled_assets(doc, episode):
    cards = find_episode(doc, episode).get("materials", [])
    stale = {v["assetId"] for c in cards for v in c.get("candidates", [])}
    stale.update(c["assetId"] for c in cards if c.get("disabled") and c.get("assetId"))
    return stale - {
        c["assetId"] for c in cards if not c.get("disabled") and c.get("assetId")}


def ordered_mentions(ep, text, *, strict=False, ambiguous=None):
    """An explicit @name is a script link. A character's name in the story alone is not."""
    names = {}
    for card in ep["materials"]:
        for name in {card["name"], card["id"]}:
            names.setdefault(name, set()).add(card["id"])
    current = set(names)
    for card in ep["materials"]:
        for old in card.get("aliases", []):
            if old not in current:
                names.setdefault(old, set()).add(card["id"])
    if not names or ("@" not in text and "＠" not in text):
        return ()
    pattern = r"[@＠](" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + r")(?![a-zA-Z0-9_-])"
    result = {}
    for name in re.findall(pattern, text):
        if len(names[name]) == 1:
            result.update(dict.fromkeys(names[name]))
        elif strict:
            raise ValueError(f"@{name} 有同名素材。请在资源库双击名称改名，再重新选择。")
        elif ambiguous is not None:
            ambiguous.update(names[name])
    return tuple(result)


def mentions(ep, text, *, strict=False):
    return set(ordered_mentions(ep, text, strict=strict))


def usage(doc, ep):
    """Resolve the actual selected take separately from a spare, an assignment or a script mention."""
    uses = {card["id"]: [] for card in ep["materials"]}
    if not uses:
        return uses
    by_asset, by_unit, old_assets = {}, {}, {}
    for card in ep["materials"]:
        if card.get("assetId"):
            by_asset.setdefault(card["assetId"], set()).add(card["id"])
        for old in card.get("candidates", []):
            if old["assetId"] != card.get("assetId"):
                old_assets.setdefault(old["assetId"], set()).add(card["id"])
        for unit in card.get("tasks", []):
            by_unit.setdefault(unit, set()).add(card["id"])
    for card in ep["materials"]:
        if card["kind"] in ("shot","prop","scene") and not card.get("disabled"):
            for key in (card.get("recipe") or {}).get("links", []):
                if key in uses:
                    uses[key].append(dict(label=card["name"], origin="shotCard", card=card["id"]))
    layers = {v["id"]: v.get("assetId") for v in doc["compositions"]["main"]["layers"]}
    for i, shot in enumerate(doc.get("story", []), 1):
        take_list = [t for t in shot.get("takes", []) if t.get("purpose", "picture") == "picture"]
        clip = layers.get(shot.get("layerId"))
        current = (next((t for t in take_list if t["id"] == shot.get("selected")), None)
                   or next((t for t in take_list if clip and t.get("assetId") == clip), None)
                   or (None if clip else next((t for t in take_list if t.get("assetId")), None)))
        unit = shot.get("unit") or f"镜 {i:02d}"
        base = dict(shot=shot["id"], episode=shot.get("episode", ""), label=unit, title=shot.get("title", ""))
        assigned = set()
        if shot.get("episode") == ep["name"]:
            assigned.update(by_unit.pop(unit, ()))
        for take in take_list:
            live = take is current or take.get("status") in ("pending", "generating") or (
                clip and take.get("assetId") == clip)
            refs = {key for r in take.get("refs", []) for key in by_asset.get(r["assetId"], ())}
            for key in refs:
                if live:
                    assigned.discard(key)
                uses[key].append(dict(base, take=take["id"], version=take.get("label") or take["id"],
                                      origin="take" if live else "previous"))
            if live:
                for ref in take.get("refs", []):
                    asset = ref["assetId"]
                    if asset in by_asset:
                        continue
                    for key in old_assets.get(asset, []):
                        uses[key].append(dict(base, take=take["id"], version=take.get("label") or take["id"],
                                              origin="replaced", assetId=asset))
        for key in assigned:
            uses[key].append(dict(base, origin="plan"))
    for unit, keys in by_unit.items():
        for key in keys:
            uses[key].append(dict(label=unit, origin="plan"))
    for key, row in script_uses(ep):
        uses[key].append(row)
    return uses


def script_uses(ep, *, ambiguous=None):
    """Script references remain plans, independent of choices made on the board."""
    if ep.get("ad"):
        for row in ep["ad"]["rows"]:
            label = "镜 " + row["code"] + " · " + row["title"]
            for key in row["refs"]:
                yield key, dict(label=label, origin="execution", code=row["code"])
            for key in ordered_mentions(ep, ep["ad"]["prompts"].get(row["code"], ""), ambiguous=ambiguous):
                yield key, dict(label=label, origin="prompts", code=row["code"])
    for stage, label in (("brief","创意脚本"), ("prompts", "即梦 AI 脚本"), ("execution", "执行脚本"), ("novel", "小说式脚本")):
        for key in ordered_mentions(ep, content(ep, stage), ambiguous=ambiguous):
            yield key, dict(label=label, origin=stage)


def source(card):
    return digest([card[k] for k in ("id","name","kind")] + [card.get("description",""),card.get("assetId")])


def jobs(doc, episode, cards, request_id, *, root=None):
    from . import story_workshop as work
    ep = find_episode(doc, episode)
    materials = {card["id"]:card for card in ep.get("materials", []) if not card.get("disabled")}
    if not 1 <= len(cards) <= 128 or len(cards) != len(set(cards)):
        raise ValueError("请勾选 1–128 张不重复的资料卡")
    banned = disabled_assets(doc, episode)
    result = []
    for i, key in enumerate(cards, 1):
        card = materials.get(key)
        if not card or card["kind"] not in work.KINDS:
            raise ValueError("只能为本集未停用的角色、场景、镜头和道具卡生图")
        refs = work.inputs(ep, card, materials, banned)
        task = dict(card=key, kind=card["kind"], name=card["name"], source=source(card),
                    signature=work.signature(doc, ep, card, refs), inputs=refs,
                    ratio=work.ratio(doc, ep, card["kind"], refs), taskId=f"card-{request_id}-{i}",
                    reference=work.recipe_for(card).get("imageId"))
        if root is not None:
            task["hashes"] = [r["sha256"] for r in work.resolve_inputs(doc, root, refs, verify=False)]
        result.append(task)
    return result


def check_task(doc, name, card, task, root=None):
    from . import story_workshop as work
    if source(card) != task["source"]:
        raise ValueError("资料卡在请求后已修改，请核对本轮任务")
    if "signature" in task:
        current = jobs(doc, name, [card["id"]], "check", root=root)[0]
        if current["signature"] != task["signature"]:
            raise ValueError("参考、构图或画幅在请求后已修改，请核对模板和本轮任务")
        if root is not None and task.get("hashes") != current["hashes"]:
            raise ValueError("原参考文件有变化，请核对后再操作")


def receipt(sheet, project, key, *, status=False):
    item = next((r for r in sheet["rounds"] if r["id"]==key), None)
    context = item and item.get("motion") or {}
    failed_cli = (status and item and item["state"] == "failed"
                  and (context.get("drawing") or {}).get("route") == "codex")
    if (context.get("kind")!="drama" or context.get("stage")!="materials" or not context.get("draw")
            or context.get("project")!=project or (not failed_cli and item["state"] not in {"queued","received"})):
        raise ValueError("请核对本项目资料卡生图回执")
    return dict(context, closed=item["state"]!="queued")


def candidate(doc, context, task, asset_id, kind, root=None):
    if kind!="image":
        raise ValueError("资料卡生图任务只接收图片")
    name = context["episode"]
    cards = detail(doc,name,"materials")["materials"]
    card = next((c for c in cards if c["id"]==task["card"]), None)
    if card is None:
        raise ValueError("这张资料卡已移除")
    candidates = list(card.get("candidates",[]))
    existing = next((c for c in candidates if c["taskId"]==task["taskId"]), None)
    if existing:
        if existing["assetId"]!=asset_id:
            raise ValueError("这张图已经回填，不能覆盖原结果")
    else:
        if context.get("closed"):
            raise ValueError("本轮已结束，不能加入新候选")
        check_task(doc, name, card, task, root)
        candidates.append(dict(taskId=task["taskId"], assetId=asset_id, source=task.get("signature","")))
    return dict(op="storyCard", episode=name, card=dict(id=card["id"],candidates=candidates))
