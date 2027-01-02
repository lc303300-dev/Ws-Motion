"""Read a card receipt from the active project. Native tasks and WsMedia never share consent."""
import hashlib
import json
from math import isfinite
from pathlib import Path
import re

from motionforge.dreamina_credits import PAID_IMAGES, receipt_limit
from motionforge.io import atomic_json
from . import story_materials as materials
from . import story_workshop as workshop
from .story_episode import find_episode

OUTPUT_ROOT = Path(__file__).resolve().parents[2] / "outputs"

ROLES = {
    "template": "中性素体模板，仅限定三联版式、机位与站姿中轴",
    "portrait": "角色照片，仅供人物身份、表情、发型和服装",
    "location": "项目原效果图，保留建筑体块、空间布局、立面和材质关系",
    "style": "全局风格，仅供色调、光线、空气和质感，不改变项目结构",
    "object": "道具外观，保留形状、比例、材质、结构和使用痕迹",
    "composition": "构图参考，仅取机位、景别、透视和主体位置",
    "character": "角色卡，锁定人物身份、发型、体态、衣着",
    "scene": "场景卡，锁定本场空间、材质和光线",
    "prop": "道具卡，锁定外观和尺度",
    "reference": "项目原图，核对产品外观、真实结构、尺度和材质；不照搬构图",
}


def prompt(card, refs, aspect, note):
    """Turn explicit asset roles into instructions, independent of filenames and card order."""
    kind = card["kind"]
    name = card["name"]
    brief = card.get("description", "").strip()
    seven = kind == "character" and refs and refs[0].get("variant") == "seven"
    roles = dict(ROLES, template="七视图排版模板，只提供格位、景别和站姿") if seven else ROLES
    bindings = [f"参考图{i} · {r['name']+' · ' if r.get('name') else ''}{roles[r['role']]}"
                for i, r in enumerate(refs, 1)]
    if seven:
        head = [
            "3:4 竖版七视图真人定妆卡。一张竖画幅内是同一位演员的七个视角，上四下三。"
            "第一张 layout-reference 只锁定版式、景别、朝向和站姿。人物形象、服饰、头发与材质完全取自人物设定"
            + ("和第二张人物照片。第二张只取身份和造型，忽略其原本姿势、版面与背景。" if len(refs) > 1 else "。"),
            "纯白无缝背景，平视长焦，小幅自然张臂，双手放松。去除人台全部灰模特征，按实际年龄与体型还原真人皮肤、五官和发丝。"
            "允许发型和衣摆自然伸出轮廓。无分格线、文字、标志与水印。",
            "上排从左到右依次是正面全身、面向画面左方的严格侧面全身、正背全身、正面腰部以上近景。"
            "前三位等高、鞋底完整，第四位占约三分之一画宽，头部放大约一半，肩膀和双臂完整，腰线和三双鞋底对齐在画高约59%处。",
            "下排从左到右为正脸、朝画面左方的四分之三脸、朝画面左方的正侧脸。三张头肩特写等宽、头顶齐平、大小一致，"
            "裁至锁骨下缘。排间留白约画高6%，不超过8%。",
        ]
        tail = ["七个视角保持同一张脸、发际线、发尾层次、肤色、服装与配饰位置。服装正侧背结构连续，光照与焦距观感统一。"]
    elif kind == "character":
        identity = "char_ref" if len(refs) > 1 else "the written character description"
        head = [
            "16:9 横向角色设定卡。第一张 template_ref 只锁版式与站姿。左 25% 正面全身，中 25% 同人背面全身，右 50% 正面头肩特写。"
            "浅灰白无缝棚拍背景，轻微自然明暗变化，无分割线、文字、色条或水印。"
            "完全去掉素体的几何切面、石膏质感和无五官头部，按角色还原结构、皮肤、毛发和真实织物。",
            "Completely discard the bald, hairless head contour of template_ref; allow the character's full hairstyle, "
            f"bangs, volume, and long hair strands from {identity} to expand freely beyond the mannequin's head "
            "and shoulder boundaries across all three panels.",
            f"Match hair volume and strand length exactly to {identity}: not shrunk inside the head contour, "
            "not exaggerated beyond it.",
            "按人物的实际年龄、体型和风格覆写素体比例。衣服、鞋和发饰可以超出素体边界。",
        ]
        if len(refs) > 1:
            head.append("第二张 char_ref 仅提供身份与造型。忽略原参考的版面、小窗和文本，不引入第三个人的面部。")
        tail = ["正面锁定发型轮廓、分缝、脸型与全身服饰。背面延续发尾、扎发、衣领、包带和鞋跟，左右饰物按观察方向对应。"
                "右侧特写保持同样的刘海、鬓角、发色和五官比例。三格同一身份、同一套服装。"]
    elif kind == "scene":
        head = [f"{aspect} 场景设定卡，地点为「{name}」。完整的单幅空镜，场景不带人物。"]
        tail = ["保持可信的空间尺度、动线、物件位置和光源方向，交代清楚前中后景。"]
    elif kind == "prop":
        head = [f"1:1 单件道具设定图，主体为「{name}」。"]
        tail = ["清楚呈现轮廓、材质、连接结构和尺度，完整入画，背景简洁，没有手部遮挡。"]
    else:
        head = [f"{aspect} 单幅镜头画面「{name}」，只画该镜头的一个时刻。"]
        tail = ["人物、空间和道具保持各自卡片的设定。严格执行镜头的景别、动作和视线关系。"
                "以这组最能传达意图的一个瞬间为视觉参考，注重光影层次、构图留白与材质。"
                "不画连续故事板，不将设定卡版式、三视图、字幕或参考图小窗带入画面。"]
    subject = ("人物设定 · "+name) if kind == "character" else ""
    return "\n".join(v for v in (*head, *bindings, subject, brief, note, *tail) if v)


def job_key(manifest):
    """WsMedia batch_image 0.3.2 normalizes these fields before assigning a job key."""
    groups = [
        dict(id=row["id"], prompt=row["prompt"].strip(), candidates=1, image_ratio=row["image_ratio"],
             reference_images=row["reference_images"], original_image=None)
        for row in sorted(manifest["groups"], key=lambda r: r["id"])
    ]
    actual = dict(groups=groups, image_resolution=None, image_provider=manifest["image_provider"],
                  repaint=False, concurrency=manifest["concurrency"])
    return hashlib.sha256(json.dumps(actual, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:24]


def _path(root, key, job):
    path = root.parent / "02-work" / "story-batches" / f"{key}-{job}.json"
    if not isinstance(job, str) or not re.fullmatch("[a-f0-9]{24}", job) or not key.isalnum() or path.resolve() != path:
        raise ValueError("请核对本轮批次号和清单目录")
    return path


def collect(doc, root, context, key, job):
    """Gather landed first slots only, bound to one approved manifest and project receipt."""
    if not context or context.get("drawing", {}).get("permission") != PAID_IMAGES:
        raise ValueError("批次号只适用于本轮显式确认的 WsMedia 生图")
    path = _path(root, key, job)
    if not path.is_file():
        raise ValueError("本回执没有这个批次号，请核对原始 job_key")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    tasks = context["draw"]
    if (job_key(manifest) != job or manifest["image_provider"] != "dreamina-image" or
            [g["id"] for g in manifest["groups"]] != [t["taskId"] for t in tasks]):
        raise ValueError("批次与回执不匹配，不能回填")
    folder = OUTPUT_ROOT / job
    if folder.resolve() != folder:
        raise ValueError("请使用项目输出目录中的原批次")
    cards = {c["id"]: c for c in find_episode(doc, context["episode"])["materials"] if not c.get("disabled")}
    files, waiting, conflicts, returned = [], [], [], []
    for task in tasks:
        card, ident = cards.get(task["card"]), task["taskId"]
        if any(c["taskId"] == ident for c in (card or {}).get("candidates", [])):
            returned.append(ident)
            continue
        if context.get("closed"):
            raise ValueError("本回执已结束，请先核对未回填的任务")
        if not re.fullmatch("card-[a-f0-9]{32}-[1-9][0-9]*", ident):
            raise ValueError("工作台任务号不正确")
        slot = folder / ident
        try:
            if not card:
                raise ValueError("已停用或移除")
            materials.check_task(doc, context["episode"], card, task, root)
            if slot.resolve() != slot:
                raise ValueError("结果目录不能使用链接")
            matches = [f for f in slot.glob(ident+"-01.*") if f.stem == ident+"-01"
                       and f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}]
            if not matches:
                waiting.append(ident)
                continue
            if len(matches) != 1 or matches[0].resolve() != matches[0] or not matches[0].is_file():
                raise ValueError("无法确定唯一有效的结果")
            files.append(dict(taskId=ident, file=str(matches[0])))
        except (ValueError, OSError) as error:
            conflicts.append(dict(taskId=ident, message=str(error)))
    meta = dict(job=job, waiting=waiting, conflicts=conflicts, alreadyReturned=returned)
    return files, meta


def _manifest(context, root, key, rows, quote):
    if context.get("drawing", {}).get("permission") != PAID_IMAGES:
        raise ValueError("本轮只允许 Agent 内置生图，不能改用付费服务")
    if not workshop.available():
        raise ValueError("即梦图片服务已关闭或不可用，不转用其他渠道")
    if not rows or any(row["state"] != "pending" for row in rows):
        raise ValueError("本轮已有结果或输入有变化，请核对原批次，不要重新提交")
    ceiling = receipt_limit(context["drawing"], images=True)
    if type(quote) not in (float, int) or not isfinite(quote) or quote < 0:
        raise ValueError("即梦图片整批报价不明，请先核对报价")
    if quote > ceiling:
        raise ValueError(f"即梦图片整批报价 {quote} 积分，超过本次 {ceiling} 积分上限")
    manifest = dict(image_provider="dreamina-image", concurrency=10, groups=[
        dict(id=r["taskId"], image_ratio=r["ratio"], candidates=1, prompt=r["prompt"],
             reference_images=[item["path"] for item in r["inputs"]]) for r in rows])
    job = job_key(manifest)
    path = _path(root, key, job)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, manifest)
    return dict(manifest_path=str(path), job=job, provider=manifest["image_provider"], concurrency=10,
                quotedCredits=quote, maxCredits=ceiling, submitted=False, taskIds=[row["taskId"] for row in rows])


def batches(doc, root, sheet, project, request):
    key = request.get("key", "")
    context = materials.receipt(sheet, project, key, status=True)
    opened = not context["closed"]
    progress = sheet.get("imageProgress", {}).get(key)
    mode = request.get("mode", "queue")
    if mode not in {"queue", "manifest", "status"}:
        raise ValueError("请选择 queue、manifest 或 status")
    first, count = request.get("offset", 0), request.get("limit", 10)
    if type(first) != int or type(count) != int or first < 0 or not 1 <= count <= 128:
        raise ValueError("请核对任务范围")
    ep = find_episode(doc, context["episode"])
    cards = {c["id"]: c for c in ep["materials"] if not c.get("disabled")}
    policy = context.get("drawing", {})
    rows = []
    for pos, task in enumerate(context["draw"]):
        card = cards.get(task["card"])
        row = {k:task[k] for k in ("card", "kind", "name", "ratio", "taskId")}
        rows.append(row)
        candidate = next((c for c in (card or {}).get("candidates", []) if c["taskId"] == task["taskId"]), None)
        if candidate:
            row.update(state="returned", assetId=candidate["assetId"])
        elif task["taskId"] in context.get("imageIssues", {}):
            row.update(state="blocked", message=context["imageIssues"][task["taskId"]])
        elif not opened:
            row.update(state="closed")
        elif policy.get("route") == "codex":
            if progress is None:
                row.update(state="interrupted", message="队列无活动进程，请在工作台核对原批次。")
            elif task["taskId"] in progress["running"]:
                row.update(state="running")
            else:
                row.update(state="waiting")
        elif not card:
            row.update(state="blocked", message="卡已停用或移除")
        else:
            try:
                materials.check_task(doc, ep["name"], card, task, root)
                row["state"] = "pending"
                if mode == "manifest" or mode == "queue" and first <= pos < first + count:
                    refs = workshop.resolve_inputs(doc, root, task.get("inputs", []))
                    row.update(inputs=refs, prompt=prompt(card, refs, row["ratio"], policy.get("note", "")))
            except (ValueError, OSError) as error:
                row.update(state="blocked", message=str(error))
    result = dict(episode=ep["name"], route=policy.get("route", "builtin"), total=len(rows),
                  returned=sum(r["state"] == "returned" for r in rows),
                  pending=sum(r["state"] == "pending" for r in rows),
                  blocked=sum(r["state"] == "blocked" for r in rows))
    if policy.get("route") == "codex":
        result.update(handledByStudio=True, closed=not opened,
                      running=sum(r["state"] == "running" for r in rows),
                      waiting=sum(r["state"] == "waiting" for r in rows),
                      interrupted=sum(r["state"] == "interrupted" for r in rows))
    if mode == "status":
        result["closed"] = not opened
        errors = [r for r in rows if r["state"] in ("blocked", "interrupted")]
        if errors:
            result["issues"] = [{k: r[k] for k in ("taskId", "state", "message")} for r in errors[:3]]
    elif mode == "manifest":
        result.update(_manifest(context, root, key, rows, request.get("quotedCredits")))
    else:
        result.update(jobs=rows[first:first+count], nextOffset=first+count if first+count < len(rows) else None)
    return result
