"""Project-local scripts, cards and the explicit transition from writing to the storyboard."""
import json
import re
from copy import deepcopy
from hashlib import sha256

from motionforge.drama import HEADER, Task, parse_tasks
from motionforge.schema.drama import Episode, Material
from motionforge.schema.story import Beat, Shot
from .story_drama import episode_edits

STAGES = {
    "brief": "创意脚本",
    "novel": "小说式脚本",
    "outline": "故事大纲", "diagnosis": "剧本诊断", "dialogue": "台词稿",
    "director": "导演分镜", "execution": "执行脚本", "style": "风格与布光",
    "prompts": "即梦 AI 脚本", "delivery": "画板交付",
}
SKILLS = {
    "novel":"drama-mode",
    "diagnosis": "drama-diagnose", "dialogue": "drama-dialogue",
    "director": "drama-director-script", "execution": "drama-exec-script",
    "style": "drama-style-pack", "prompts": "drama-prompt", "delivery": "drama-shoot",
    "materials": "drama-mode", "outline": "drama-mode",
}
INPUTS = {
    "brief": (),
    "novel": (),
    "outline": (), "diagnosis": ("outline",), "dialogue": ("outline", "diagnosis"),
    "director": ("outline", "dialogue"), "execution": ("novel", "director", "dialogue", "materials"),
    "style": ("materials",), "prompts": ("execution", "style", "materials"),
    "delivery": ("prompts", "materials"),
}
COMMANDS = {
    "storyAd": "episode fps shotRatio rows notes prompts createShots",
    "storyDraft": "episode stage text",
    "storyApprove": "episode stage approved",
    "storyCard": "episode card",
    "storyCardPlan": "episode cards scriptHash kinds",
    "storyLook": "episode sceneStyleId shotRatio",
    "storyRemoveCard": "episode id",
    "storyPublish": "episode batch ends",
}
HELP = {
    "storyAd": "Create or update an advertising spot. Use episode for the spot name. rows replaces the ordered plan: [{code,title,frames,mode?:video|bridge|black|edit,action?,camera?,transition?,caption?,refs?:[card IDs]}]. prompts patches {videoCode:text}. Bridges join the previous video. createShots:[lead codes] optionally puts the current refs into a shot-card recipe and uses one card per named group. One reference can guide many angles. rationale? describes why this group uses its refs. No publish, charge or timeline edit.",
    "storyDraft": "Save one script for an episode. stage: novel, execution or prompts for drama. Use brief for ads. No publication or generation.",
    "storyApprove": "Record an explicit user decision on an existing episode page, stage and approved true/false. Never self-approve.",
    "storyCardPlan": "Fill 1-128 cards from one script, using the request's scriptHash and kinds. cards=[{id,kind,name,description?,tasks?:[drama task IDs],recipe?:{imageId?,links?:[card IDs],template?:three|seven}}]. Reuse IDs. Never replaces existing user inputs or selected images. No generation.",
    "storyLook": "Set this episode's sceneStyleId (project image, null to clear) or shotRatio (e.g. 3:4).",
    "storyCard": "Upsert an episode reference {id,kind:character|scene|shot|prop|voice|reference,name,description?,assetId?,tasks?:[T01],disabled?,recipe?:{imageId?,links?:[card IDs],template?:three|seven}}. Ads use reference for project images or medium:video for analysis only. Voice and tasks are drama-only. Template is character-only, default three (16:9), seven (3:4). Preserve other recipe fields. No generation.",
    "storyRemoveCard": "Remove one episode material card by id. Never deletes assets or existing candidates.",
    "storyPublish": "Project a checked execution page to storyboard groups. For director-only layout, supply ends (last shot numbers of each group). Use batch for a fresh candidate. No submission, pick or timeline edit.",
}
DIRECTOR = "镜号 时长 摄影角度 景别 画面内容 场景 声音 备注 叙事目的".split()
EXECUTION = "镜 时长 场景卡 台词 画面要点 任务".split()


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(raw.encode("utf-8")).hexdigest()


def content(ep, stage):
    return ep.get("pages", {}).get(stage, {}).get("text", "")


def references(ep):
    return [{k:v for k,v in card.items() if k not in ("candidates", "disabled", "aliases", "recipe")}
            for card in ep.get("materials", []) if not card.get("disabled")]


def source_stamp(ep, stage):
    # Include the inputs of any intervening pages. Reviewing the current page can then
    # acknowledge the actual sources even when an optional intermediate draft is stale.
    stamps = {}

    def include(key):
        if key in stamps:
            return
        stamps[key] = references(ep) if key == "materials" else content(ep, key)
        if key in INPUTS and stamps[key]:
            for dependency in INPUTS[key]:
                include(dependency)

    for source in INPUTS[stage]:
        include(source)
    return digest(stamps)


def board_stamp(ep):
    if ep.get("ad"):
        return digest([ep["ad"], ep.get("shotRatio"), references(ep)])
    return digest([content(ep, s) for s in ("director", "execution", "prompts")] +
                  [references(ep), ep.get("ends", [])])


def find_episode(doc, name):
    saved = next((ep for ep in doc.get("drama", []) if ep["name"] == name), None)
    if saved is not None:
        return saved
    if any(s.get("episode") == name and name for s in doc.get("story", [])):
        return {"name": name}
    raise ValueError("没有找到这集")


def index(doc):
    episodes = {ep["name"]: ep for ep in doc.get("drama", [])}
    groups = {}
    for s in doc.get("story", []):
        if name := s.get("episode"):
            groups.setdefault(name, []).append(s)
            episodes.setdefault(name, {"name": name})
    result = []
    for name, ep in episodes.items():
        states = {}
        for stage in STAGES:
            page = ep.get("pages", {}).get(stage)
            if page:
                stale = page.get("basedOn") != source_stamp(ep, stage)
                states[stage] = "changed" if stale else "approved" if page.get("approved") else "draft"
        shots = groups.get(name, [])
        result.append(dict(name=name, states=states, groups=len(shots), selected=sum(bool(s.get("selected")) for s in shots),
                           cards=sum(not c.get("disabled") for c in ep.get("materials", [])), batch=ep.get("batch", ""),
                           current=bool(shots and ep.get("published") == board_stamp(ep))))
        if ep.get("ad"):
            from .story_ad import states as ad_states
            states.update(ad_states(ep))
            result[-1].update(production="ad", frames=sum(r["frames"] for r in ep["ad"]["rows"]),
                              fps=ep["ad"]["fps"], shotCount=len(ep["ad"]["rows"]))
    return result


def script_hash(ep):
    texts = {k: page.get("text", "") for k, page in ep.get("pages", {}).items()}
    if ep.get("ad"):
        texts["ad"] = ep["ad"]
    return digest(texts)


def detail(doc, name, stage=None, *, include_disabled=False):
    ep = find_episode(doc, name)
    if stage and stage not in {*STAGES, "materials"}:
        raise ValueError("未知的剧本环节")
    pages = {k: v for k, v in ep.get("pages", {}).items() if not stage or k == stage}
    cards = ep.get("materials", []) if stage in (None, "", "materials") else []
    if not include_disabled:
        cards = [c for c in cards if not c.get("disabled")]
    result = dict(name=name, pages=pages, materials=cards, batch=ep.get("batch", ""), ends=ep.get("ends", []))
    if ep.get("ad"):
        result.update(production="ad", shotRatio=ep.get("shotRatio"))
        if stage in (None, "", "execution", "prompts"):
            result["ad"] = ep["ad"]
    if stage in (None, "", "materials"):
        result.update(sceneStyleId=ep.get("sceneStyleId"), shotRatio=ep.get("shotRatio"), scriptHash=script_hash(ep))
    return result


def _table(text, header):
    active = False
    result = []
    for n, line in enumerate(text.splitlines(), 1):
        raw = line.strip().replace("｜", "|")
        if not raw or ("|" not in raw and "\t" not in raw):
            active = False
            continue
        cells = [c.strip().replace(r"\|", "|") for c in re.split(r"(?<!\\)\||\t", raw.removeprefix("|").removesuffix("|"))]
        if cells == header:
            active = True
            continue
        if cells in (DIRECTOR, EXECUTION, HEADER):
            active = False
            continue
        if not active or all(re.fullmatch(r":?-+:?", c) for c in cells):
            continue
        if len(cells) != len(header):
            raise ValueError(f"{header[0]}表第 {n} 行应有 {len(header)} 列")
        values = dict(zip(header, cells, strict=True))
        number = re.fullmatch(r"(?:镜头?|S)?\s*0*(\d+)", cells[0], re.I)
        if not number or int(number[1]) != len(result)+1:
            raise ValueError(f"第 {n} 行镜号需要从 1 开始连续排列")
        seconds = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:s|秒)?", cells[1], re.I)
        if not seconds or not 0 < float(seconds[1]) < 36000:
            raise ValueError(f"第 {n} 行时长需要填写正数秒")
        values.update(number=int(number[1]), seconds=float(seconds[1]), line=n)
        result.append(values)
    return result


def director_rows(text):
    return _table(text, DIRECTOR)


def _beats(ep, tasks):
    from_director = director_rows(content(ep, "director"))
    rows = _table(content(ep, "execution"), EXECUTION)
    count = sum(task.count for task in tasks)
    for values, label in ((rows, "执行分镜"), (from_director, "导演分镜")):
        if values and len(values) != count:
            raise ValueError(f"{label}有 {len(values)} 镜，任务表有 {count} 镜，请核对")
    number = 0
    result = {}
    for task in tasks:
        parts = []
        for _ in range(task.count):
            execution = rows[number] if rows else {}
            director = from_director[number] if from_director else {}
            if execution and (execution["任务"] != task.name or execution["场景卡"] != task.scene):
                raise ValueError(f"第 {number+1} 镜的任务或场景与 {task.name} 不符")
            number += 1
            parts.append(Beat(number=number, seconds=execution.get("seconds") or director.get("seconds"),
                action=execution.get("画面要点") or director.get("画面内容", ""),
                sound=execution.get("台词") or director.get("声音", ""),
                camera=" · ".join(filter(None, [director.get(k) for k in ("景别", "摄影角度", "备注")])),
                purpose=director.get("叙事目的", "")).model_dump())
        if rows and abs(sum(p["seconds"] for p in parts) - task.seconds) > .01:
            raise ValueError(f"{task.name} 各镜时长与任务合计不同")
        result[task.name] = parts
    return result

def layout(ep):
    """Director-only grouping is a local storyboard, never a fabricated execution script."""
    if script := content(ep, "execution"):
        return parse_tasks(script)
    rows = director_rows(content(ep, "director"))
    ends = ep.get("ends")
    if not rows or not ends or ends[-1] != len(rows):
        raise ValueError("请先把分镜分组，或打开已有的执行脚本")
    tasks = []
    begin = 0
    for i, end in enumerate(ends, 1):
        if not 1 <= end-begin <= 5 or end > len(rows):
            raise ValueError("请按镜号顺序分组，每组 1 至 5 镜")
        items = rows[begin:end]
        scene = " / ".join(dict.fromkeys(item["场景"] for item in items if item["场景"]))[:256]
        tasks.append(Task(f"T{i:02}",len(items),round(sum(v["seconds"] for v in items), 6),
                          items[0]["景别"] or f"第 {begin+1} 镜", scene, 0))
        begin = end
    return tasks


def plan(ep, batch, characters=None):
    script, prompts = content(ep, "execution"), content(ep, "prompts")
    tasks = layout(ep)
    if prompts and not script:
        raise ValueError("需要执行脚本才能核对即梦提示词。请先整理执行脚本。")
    beats = _beats(ep, tasks)
    cards = [c for c in ep.get("materials", []) if not c.get("disabled")]
    unknown = {t for c in cards for t in c.get("tasks", [])} - set(beats)
    if unknown:
        raise ValueError(f"资料关联了不存在的组 {sorted(unknown)[0]}")
    commands = iter(episode_edits(dict(episode=ep["name"], script=script, prompts=prompts,
                                      batch=batch, characters=characters or []),tasks))
    result = []
    for task in tasks:
        shot, take = next(commands), next(commands)["take"]
        shot.pop("op")
        parts = beats[task.name]
        shot.update(unit=task.name, beats=parts)
        title = next((p["action"] for p in parts if p["action"]), "")
        if title:
            shot["title"] = f"{task.name} · {title[:100]}"
        linked = [c for c in cards if task.name in c.get("tasks", [])]
        shot["characters"] = list(dict.fromkeys(shot["characters"] + [
            c["name"] for c in linked if c["kind"] == "character"]))
        take["refs"] = [dict(assetId=c["assetId"], label=c["name"]) for c in linked
                        if c.get("assetId")]
        # Use the original times only when they account for the whole group.
        if not take["segments"] and all(p.get("seconds") for p in parts) and abs(
                sum(p["seconds"] for p in parts) - task.seconds) <= .01:
            at = 0.
            for part in parts:
                end = round(at + part["seconds"], 6)
                take["segments"].append(dict(id=f"S{part['number']:03}", start=at, end=end,
                    title=(part["action"] or f"第 {part['number']} 镜")[:200]))
                at = end
        result.append((shot, take))
    return result


def preview(ep):
    if ep.get("ad"):
        from .story_ad import preview as ad_preview
        return ad_preview(ep)
    pairs = plan(ep, ep.get("batch") or "初稿")
    tasks = layout(ep)
    return dict(seconds=round(sum(t.seconds for t in tasks), 3), shots=sum(t.count for t in tasks),
                prompts=bool(content(ep, "prompts")), manual=not content(ep,"execution"), groups=[
                    dict(id=s["id"], title=s["title"], unit=s["unit"], scene=s["scene"], beats=s["beats"],
                         seconds=t.seconds, materials=t.materials, bound=len(take["refs"]))
                    for (s, take), t in zip(pairs, tasks, strict=True)])


def _publish(doc, ep, batch, characters=None):
    from .story import ordered
    if not isinstance(batch, str) or not 1 <= len(batch.strip()) <= 120 or "/" in batch or "\0" in batch:
        raise ValueError("请填写批次名")
    batch = batch.strip()
    if ep.get("ad"):
        from .story_ad import publish
        return publish(doc, ep, batch)
    pairs = plan(ep, batch, characters)
    shots = ordered(doc)
    lookup = {s["id"]: s for s in shots}
    group_ids = {s["id"] for s, _ in pairs}
    linked = [s for s in shots if s.get("episode") == ep["name"] and s.get("unit")]
    if any(s["id"] not in group_ids for s in linked):
        raise ValueError("新稿少了已经在画布上的组，请保留原组或另建一集")
    for incoming, take in pairs:
        key = incoming["id"]
        row = lookup.get(key)
        if not row:
            row = dict(incoming, takes=[])
            shots.append(row)
        else:
            if row.get("episode") != ep["name"] or row.get("unit", incoming["unit"]) != incoming["unit"]:
                raise ValueError(f"{key} 已被其他镜头使用")
            if not row.get("unit") and not any((t.get("taskId") or "").startswith(key+"/") for t in row.get("takes", [])):
                raise ValueError(f"{key} 没有可核对的原任务，请另建一集")
            numbers = [p["number"] for p in row.get("beats", [])]
            if numbers and numbers != [p["number"] for p in incoming["beats"]]:
                raise ValueError(f"{key} 已经上画布，不能把原候选换到不同的镜头组")
            # Preserve edits made on the board when refreshing an episode.
            old_action = next((b["action"] for b in row.get("beats", []) if b.get("action")), "")
            original = f"{incoming['unit']} · {old_action[:100]}"
            if row.get("title") != original and not (not old_action and row.get("title", "").startswith(incoming["unit"]+" · ")):
                incoming["title"] = row["title"]
            if row.get("summary") and not re.fullmatch(r"第 \d+–\d+ 镜 · [\d.]+ 秒(?: · \d+ 份参考)?", row["summary"]):
                incoming["summary"] = row["summary"]
            if not incoming["characters"]:
                incoming["characters"] = row.get("characters", [])
            row.update(incoming)
        old = next((v for v in row["takes"] if v["id"] == batch), None)
        if old is None:
            row["takes"].append(take)
        elif old.get("taskId") != take["taskId"]:
            raise ValueError(f"{key} 已有同名候选，请改批次名")
        elif old.get("assetId") or old.get("submitId") or old.get("status") != "pending":
            if any(old.get(k, default) != take.get(k, default) for k, default in (("prompt", ""), ("refs", []))):
                raise ValueError(f"{key} 已有回执或成片，修改后请新建批次")
        else:
            old.update(take)
        Shot.model_validate(row)
    doc["story"] = shots
    doc.pop("storyFollowTimeline", None)
    ep.update(batch=batch, published=board_stamp(ep))


def apply(doc, edit):
    op = edit["op"]
    name = Episode(name=edit["episode"]).name
    episodes = doc.setdefault("drama", [])
    ep = next((s for s in episodes if s["name"] == name), None)
    if op == "storyAd" and not (ep or {}).get("ad") and (
            ep is not None or any(s.get("episode")==name for s in doc.get("story", []))):
        raise ValueError("已有同名短剧，请另取广告片名")
    if ep is None:
        if op not in ("storyAd", "storyDraft", "storyCard", "storyDrama", "storyLook"):
            raise ValueError("请先保存本集剧本或资料")
        ep = dict(name=name, pages={}, materials=[])
        episodes.append(ep)
    pages = ep.setdefault("pages", {})
    materials = ep.setdefault("materials", [])
    if op == "storyAd":
        from .story_ad import update
        update(ep, edit, doc.get("meta", {}).get("fps", 25))
    elif op == "storyDrama":
        if ep.get("ad"):
            raise ValueError("同名广告片已存在")
        if any(s.get("episode") == name for s in doc.get("story", [])) or content(ep, "execution"):
            raise ValueError("该集已存在，请在短剧页更新原稿或新建批次")
        for stage, field in (("execution", "script"), ("prompts", "prompts")):
            if edit.get(field):
                apply(doc, dict(op="storyDraft", episode=name, stage=stage, text=edit[field]))
        _publish(doc, ep, edit.get("batch", "初稿"), edit.get("characters"))
    elif op == "storyPublish":
        if "ends" in edit:
            ends = edit["ends"]
            if content(ep, "execution"):
                raise ValueError("本集已有执行脚本，请在那里核对镜头组")
            if not isinstance(ends,list) or not ends or not all(type(v) is int for v in ends):
                raise ValueError("请填写各组的最后一镜")
            ep["ends"] = ends
        if content(ep, "execution"):
            ep.pop("ends", None)
        _publish(doc, ep, edit.get("batch") or ep.get("batch") or "初稿")
    elif op == "storyLook":
        if not {"sceneStyleId", "shotRatio"}.intersection(edit):
            raise ValueError("请指定场景风格图或镜头画幅")
        for field in ("sceneStyleId", "shotRatio"):
            if field in edit:
                ep[field] = edit[field]
    elif op == "storyCardPlan":
        from .story_workshop import integrate_plan
        integrate_plan(doc, ep, edit)
    elif op == "storyRemoveCard":
        old = next((c for c in materials if c["id"] == edit["id"]), None)
        if not old:
            raise ValueError("没有找到这张资料卡")
        materials.remove(old)
    elif op == "storyCard":
        incoming = edit["card"]
        if not isinstance(incoming, dict):
            raise ValueError("请填写资料卡")
        existing = next((c for c in materials if c["id"] == incoming["id"]), None)
        fields={**(existing or {}), **deepcopy(incoming)}
        if existing and existing["name"] != fields.get("name"):
            fields["aliases"] = list(dict.fromkeys([existing["name"], *existing.get("aliases", [])]))[:32]
        previous=(existing or {}).get("assetId")
        if existing and not fields.get("recipe") and fields.get("assetId") != previous and any(
                c["assetId"] == fields.get("assetId") and c.get("source") for c in existing.get("candidates", [])):
            fields["recipe"] = dict(imageId=previous, links=[])
        if previous and previous != fields.get("assetId"):
            items=list(fields.get("candidates",[]))
            if not any(c["assetId"]==previous for c in items):
                items.append(dict(taskId="ref-"+digest(previous)[:24],assetId=previous))
            fields["candidates"]=items
        value = Material.model_validate(fields).model_dump()
        if existing:
            existing.update(value)
        else:
            materials.append(value)
    else:
        stage = edit["stage"]
        if ep.get("ad") and stage != "brief":
            raise ValueError("广告分镜和逐镜提示词请按镜号用 storyAd 保存")
        if stage not in STAGES:
            raise ValueError("没有此剧本环节")
        if op == "storyDraft":
            if not isinstance(edit["text"], str):
                raise ValueError("正文需要是文字")
            value = edit["text"].replace("\r\n", "\n").strip()
            if not value or "\0" in value:
                raise ValueError("请填写剧本内容")
            if value != content(ep, stage):
                pages[stage] = dict(text=value, basedOn=source_stamp(ep, stage), approved=False)
        elif op == "storyApprove":
            if stage not in pages or type(edit["approved"]) is not bool:
                raise ValueError("请指定已有稿件和确认状态")
            if edit["approved"]:
                if stage in ("execution", "prompts"):
                    draft = deepcopy(ep)
                    if stage == "execution":
                        draft["pages"].pop("prompts", None)
                    preview(draft)
                if stage == "director" and not director_rows(content(ep, stage)):
                    raise ValueError("导演分镜还缺九列镜头表，可以先保存为草稿")
                pages[stage]["basedOn"] = source_stamp(ep, stage)
            pages[stage]["approved"] = edit["approved"]
    Episode.model_validate(ep)
