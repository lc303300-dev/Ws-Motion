"""Advertising plans. Stable public shot numbers, frame-accurate beats and explicit generation units."""
from copy import deepcopy

from motionforge.dreamina_credits import receipt_limit
from motionforge.schema.drama import AdPlan, Material
from motionforge.schema.story import Shot

from . import story_episode as scripts

LABELS = {"brief": "创意脚本", "execution": "镜头卡", "prompts": "即梦 AI 脚本", "materials": "广告片素材"}
MODES = {"video": "图生视频", "bridge": "衔接动作", "black": "后期黑场", "edit": "局部剪辑"}


def groups(plan):
    """A bridge extends the preceding take, never a second paid job."""
    result = []
    for row in plan["rows"]:
        if row["mode"] == "bridge":
            result[-1].append(row)
        else:
            result.append([row])
    return result


def bindings(ep, rows, prompt="", *, strict=False):
    from .story_materials import ordered_mentions
    cards = {c["id"]: c for c in ep.get("materials", [])}
    ids = dict.fromkeys(key for row in rows for key in row["refs"])
    ids.update(dict.fromkeys(ordered_mentions(ep, prompt, strict=strict)))
    if ids.keys() - cards.keys():
        raise ValueError("分镜仍引用已停用或已移除的卡，请先核对")
    return [cards[key] for key in ids]


def basis(ep, rows, prompt):
    cards = bindings(ep, rows, prompt)
    return scripts.digest([ep["ad"]["fps"], ep.get("shotRatio"), rows,
                           [[c["id"], c["name"], c.get("assetId"), bool(c.get("disabled"))] for c in cards]])


def create_shots(ep, units):
    """Only create the requested group covers. A direct-to-video group never needs a card."""
    cards = {c["id"]: c for c in ep["materials"]}
    selections = {g[0]["code"]: g for g in groups(ep["ad"]) if g[0]["mode"] == "video"}
    if (not isinstance(units, list) or not units or any(not isinstance(c, str) for c in units)
            or set(units) - selections.keys()):
        raise ValueError("请指定要做镜头卡的视频组镜号")
    for code in dict.fromkeys(units):
        group = selections[code]
        refs = list(dict.fromkeys(k for row in group for k in row["refs"]))
        if any(cards[k]["kind"] == "shot" for k in refs):
            continue
        if len(refs) > 32 or any(cards[k].get("disabled") or cards[k].get("medium") for k in refs):
            raise ValueError(f"请核对镜 {code} 的参考图")
        key = "ad-shot-" + scripts.digest([ep["name"], code])[:24]
        if key in cards:
            raise ValueError(f"镜 {code} 已有同号卡，选用原卡或手动新建即可")
        row = group[0]
        text = "\n".join(s for s in (row["action"] or row["title"], row["camera"]) if s)
        card = Material(id=key, name=f"{code} {row['title']}", description=text,
                        kind="shot", recipe=dict(links=refs)).model_dump()
        ep["materials"].append(card)
        cards[key] = card
        # The group now uses the resulting key image. Its sources stay in the recipe, not on the video.
        for part in group:
            part["refs"] = []
        row["refs"] = [key]


def add_images(ep, ids):
    """Turn explicitly imported key images into independent groups; existing slots remain in place."""
    import re
    ad = ep["ad"]
    attached = {k for r in ad["rows"] for k in r["refs"]}
    codes = {r["code"].lower() for r in ad["rows"]}
    cards = {c["id"]: c for c in ep["materials"]}
    rows = list(ad["rows"])
    for key in ids:
        if key in attached:
            continue
        card = cards[key]
        if card["kind"] != "shot" or card.get("disabled"):
            raise ValueError("只能加入有效镜头卡")
        name = card["name"]
        found = re.match(r"^(?:镜头?|[sS])?\s*(\d{1,6}[a-zA-Z]?)(?:[.、_\s-]|$)", name)
        code = found[1] if found else ""
        if not code or code.lower() in codes:
            n = 1
            while f"{n:02}" in codes:
                n += 1
            code = f"{n:02}"
        codes.add(code.lower())
        rows.append(dict(code=code, title=name[:180], frames=max(1, round(ad["fps"]*3)), refs=[key]))
        attached.add(key)
    update(ep, dict(rows=rows), ad["fps"])


def update(ep, edit, fps):
    before = ep.get("ad") or {}
    current = dict(before)
    current.setdefault("fps", fps)
    for field in ("fps", "rows", "notes"):
        if field in edit:
            current[field] = edit[field]
    # Prompts remain attached to their original code across reordering. Never recycle by index.
    plan = AdPlan.model_validate(dict(current, prompts={}, bases={})).model_dump()
    heads = {g[0]["code"]: g for g in groups(plan) if g[0]["mode"] == "video"}
    changes = edit.get("prompts", {})
    if not isinstance(changes, dict) or changes.keys() - heads.keys():
        raise ValueError("即梦提示词请按视频镜号填写，衔接动作随前镜，后期镜头不发送")
    if "shotRatio" in edit:
        ep["shotRatio"] = edit["shotRatio"]
    ep["ad"] = plan
    if set(k for row in plan["rows"] for k in row["refs"]) - {c["id"] for c in ep["materials"]}:
        raise ValueError("分镜引用了不存在的卡，请先添加或取消引用")
    if "createShots" in edit:
        create_shots(ep, edit["createShots"])
    for code, rows in heads.items():
        prompt = changes.get(code, before.get("prompts", {}).get(code, ""))
        if not isinstance(prompt, str) or "\0" in prompt:
            raise ValueError("提示词需要是文字")
        if prompt.strip():
            plan["prompts"][code] = prompt.strip()
            plan["bases"][code] = (basis(ep, rows, prompt) if code in changes
                                   else before.get("bases", {}).get(code, ""))
    AdPlan.model_validate(plan)


def states(ep):
    result = {}
    ad = ep["ad"]
    if ad["rows"]:
        result["execution"] = "draft"
    if ad["prompts"]:
        changed = any(ad["bases"].get(g[0]["code"]) != basis(ep, g, text) for g in groups(ad)
                      if (text := ad["prompts"].get(g[0]["code"])))
        result["prompts"] = "changed" if changed else "draft"
    return result


def material_checks(doc, name):
    """Expose the same reference warnings as the picker without offering disabled media for use."""
    from . import story_materials, story_workshop
    ep = scripts.detail(doc, name, include_disabled=True)
    warnings, earlier = story_workshop.problems(doc, ep)
    replaced = {}
    for key, uses in story_materials.usage(doc, ep).items():
        old = [u for u in uses if u["origin"] == "replaced" and u["episode"] == name]
        if old:
            replaced[key] = old
    return dict(inputWarnings=warnings, earlierImages=earlier, replacedUses=replaced,
                disabledIds=[c["id"] for c in ep["materials"] if c.get("disabled")])


def preview(ep, *, strict=False):
    ad = ep["ad"]
    if not ad["rows"]:
        raise ValueError("请先添加广告分镜")
    result, frame, number = [], 0, 1
    for rows in groups(ad):
        row = rows[0]
        mode, code = row["mode"], row["code"]
        prompt = ad["prompts"].get(code, "")
        cards = bindings(ep, rows, prompt, strict=strict)
        refs = []
        missing = []
        seen = set()
        for c in cards:
            if c.get("medium"):
                if strict:
                    raise ValueError(f"镜 {code} 的参考片只供分析，请使用图片或去掉提示词中的视频引用")
                missing.append(c["name"] + "（参考片不提交）")
            elif c.get("disabled") or not c.get("assetId"):
                missing.append(c["name"] + ("（停用）" if c.get("disabled") else "（缺图）"))
            elif c["assetId"] not in seen:
                refs.append(dict(assetId=c["assetId"], label=c["name"][:256]))
                seen.add(c["assetId"])
        beats, start = [], frame
        for part in rows:
            beats.append(dict(number=number, seconds=part["frames"]/ad["fps"],
                              action=part["action"] or part["title"], camera=part["camera"],
                              purpose=part["transition"]))
            number += 1
            frame += part["frames"]
        stale = bool(prompt and ad["bases"].get(code) != basis(ep, rows, prompt))
        result.append(dict(id=f"{ep['name']}/{code}", unit=code, title=f"镜 {code} · {row['title']}",
                           mode=mode, cards=[c["id"] for c in cards], codes=[r["code"] for r in rows], start=start, end=frame,
                           seconds=(frame-start)/ad["fps"], beats=beats, prompt=prompt, refs=refs, stale=stale,
                           characters=[c["name"] for c in cards if c["kind"]=="character" and not c.get("disabled")],
                           missing=missing, materials=len(cards), bound=len(refs)))
    return dict(seconds=frame/ad["fps"], frames=frame, fps=ad["fps"], shots=number-1,
                videos=sum(g["mode"] == "video" for g in result),
                prompts=bool(ad["prompts"]), groups=result)


def generation(ep, units, assets):
    from motionforge.importers.dreamina_refs import image_parts
    if not units or len(set(units)) != len(units):
        raise ValueError("请勾选要生成的广告镜头组")
    plan = preview(ep, strict=True)
    selected = [g for g in plan["groups"] if g["unit"] in units and g["mode"] == "video"]
    if len(selected) != len(units):
        raise ValueError("仅能生成视频组，衔接动作和后期节点不能单独提交")
    selected_refs = []
    for group in selected:
        label = group["title"]
        if not group["prompt"] or group["missing"] or group["stale"]:
            raise ValueError(label + " 的提示词、参考或分镜有变化，请核对后再生成")
        if len(group["refs"]) > 1 or any(sign in group["prompt"] for sign in ("@", "＠")):
            try:
                image_parts(group["prompt"], group["refs"])
            except ValueError as exc:
                raise ValueError(f"{label} · {exc}") from exc
        selected_refs.extend(ref["assetId"] for ref in group["refs"])
    if assets != list(dict.fromkeys(selected_refs)):
        raise ValueError("勾选的镜头与用图不符，请重新核对")
    return dict(units=[g["unit"] for g in selected], script=scripts.digest(selected),
                assets=assets, provider="即梦", maxCredits=receipt_limit({}), requireQuote=True, autoPick=False,
                shots=[dict(code=g["unit"], shot=g["id"], frames=g["end"]-g["start"],
                            refs=[r["assetId"] for r in g["refs"]]) for g in selected])


def _active(take):
    return bool(take.get("assetId") or take.get("submitId") or take.get("status") != "pending")


def publish(doc, ep, batch):
    """Refresh layout without relabelling or overwriting delivered material."""
    from .story import ordered
    ad = ep["ad"]
    plan = preview(ep, strict=True)
    old = ordered(doc)
    previous = {row["id"]: row for row in old if row.get("episode") == ep["name"] and row.get("ad")}
    occupied = {row["id"] for row in old if row["id"] not in previous}
    fresh = []
    for g, rows in zip(plan["groups"], groups(ad), strict=True):
        code = g["unit"]
        key = g["id"]
        if key in occupied:
            raise ValueError(f"{key} 已被其他镜头占用")
        if g["missing"] and any("（停用）" in m for m in g["missing"]):
            raise ValueError(f"镜 {code} 仍在引用已停用的卡")
        row = deepcopy(previous.get(key) or dict(id=key, episode=ep["name"], takes=[]))
        timing = dict(mode=g["mode"], codes=g["codes"], fps=ad["fps"], frames=g["end"]-g["start"])
        if row.get("ad") and any(row["ad"][k] != timing[k] for k in ("mode", "codes")) and (
                row.get("layerId") or any(_active(t) for t in row["takes"])):
            raise ValueError(f"镜 {code} 已有关联画面，不可改成另一组，请为新组单独编号")
        label = "文生视频" if g["mode"] == "video" and not g["cards"] else MODES[g["mode"]]
        summary = [label, f"{g['seconds']:.3f}".rstrip("0").rstrip(".")+" 秒"]
        summary.extend(f"接镜 {r['code']} · {r['title']}" for r in rows[1:])
        if rows[-1]["transition"]:
            summary.append(rows[-1]["transition"])
        row.update(title=g["title"], summary=" · ".join(summary)[:4000], characters=g["characters"],
                   unit=code, beats=g["beats"], ad=timing)
        if g["mode"] == "video":
            segments, at = [], 0
            for part in rows:
                end = at + part["frames"]
                segments.append(dict(id=part["code"], title=f"镜 {part['code']} · {part['title']}",
                                     start=at/ad["fps"], end=end/ad["fps"]))
                at = end
            take = dict(id=batch, label=batch, batch=batch, status="pending", provider="即梦",
                        taskId=f"{key}/{batch}", prompt=g["prompt"], refs=g["refs"], segments=segments)
            existing = next((t for t in row["takes"] if t["id"] == batch), None)
            if not existing:
                row["takes"].append(take)
            elif existing.get("taskId") != take["taskId"]:
                raise ValueError(f"镜 {code} 已有同名候选，请改批次名")
            elif _active(existing):
                if existing.get("prompt","") != take["prompt"] or existing.get("refs",[]) != take["refs"]:
                    raise ValueError(f"镜 {code} 已有回执或成片，请另建批次以保留原版")
            else:
                existing.update(take)
        elif g["mode"] == "edit" and g["refs"]:
            asset = g["refs"][0]["assetId"]
            if not any(t.get("assetId")==asset for t in row["takes"]):
                row["takes"].append(dict(id="local-"+scripts.digest(asset)[:16], assetId=asset, label="剪辑用图",
                                         status="ready", refs=g["refs"]))
        Shot.model_validate(row)
        fresh.append(row)
    for key in previous.keys() - {row["id"] for row in fresh}:
        row = previous[key]
        if row.get("layerId") or row.get("selected") or any(_active(t) for t in row["takes"]):
            raise ValueError(f"{key} 已有成片或关联剪辑，不能移除，请另存新方案")
    # Insert the revised run where this spot starts. Preserve the order of all other work.
    first = next((i for i, row in enumerate(old) if row["id"] in previous), len(old))
    doc["story"] = old[:first] + fresh + [row for row in old[first:] if row["id"] not in previous]
    doc.pop("storyFollowTimeline", None)
    ep.update(batch=batch, published=scripts.board_stamp(ep))
