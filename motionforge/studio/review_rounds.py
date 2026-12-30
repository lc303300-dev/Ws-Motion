"""Durable review submissions to the selected conversation."""
import subprocess
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from motionforge.io import atomic_json
from motionforge.studio import codex_queue, review, review_thread


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int
    fingerprint: str
    ids: list[str] = Field(min_length=1, max_length=500)
    destination: str = ""
    retryUnconfirmed: bool = False


def motion_note(store, key, body, now):
    meta = store.project.meta
    text = body.text.strip()
    if not text or "\x00" in text:
        raise HTTPException(422, "请输入消息。")
    if body.seconds > meta.duration:
        raise HTTPException(422, "播放位置超出片长。")
    context = dict(project=key, seconds=round(body.seconds, 6), fps=meta.fps,
                   frame=round(body.seconds * meta.fps), kind=body.kind)
    if body.kind != "canvas":
        items = ((store.document.get("audio") or {}).get("tracks", []) if body.kind == "audio"
                 else store.document["compositions"]["main"]["layers"])
        clip = next((c for c in items if c.get("id") == body.clipId), None)
        if not clip or not body.clipId:
            raise HTTPException(409, "选中项已变化，请重新选择。")
        context.update(id=body.clipId, name=clip.get("name") or clip.get("comment"),
                       group=clip.get("group"), assetId=clip.get("assetId") or
                       (clip.get("sourceInk") or {}).get("assetId"))
    note = review.Note(id=uuid4().hex, frame=context["frame"], seconds=context["seconds"], fps=meta.fps,
                       duration=meta.duration, fingerprint=body.fingerprint, text=text, status="pending",
                       createdAt=now.isoformat(), updatedAt=now.isoformat())
    if body.cut is not None:
        context["cut"] = {k: v for k, v in body.cut.model_dump().items() if v}
    if getattr(body, "finishing", False):
        context.update(finishing=True, fingerprint=body.fingerprint)
    return [note], context


def _recipient(tasks, key, destination):
    if not destination:
        raise HTTPException(409, "请先连接 Agent，再发送。")
    thread = review_thread.bound_thread(tasks, key)
    if not thread or review_thread.tag(thread) != destination:
        raise HTTPException(409, "接收对话已变化，请刷新意见后核对。")
    return thread


def reserve(store, tasks, key, body, *, motion=False, make_note=motion_note, local_images=False, bridge=None):
    path = review.review_path(store.path, tasks, key)
    # Probe outside the write lock. Recheck the binding under the lock before saving.
    if not motion and bridge is not None:
        thread = _recipient(tasks, key, body.destination)
        try:
            bridge.check_thread(thread)
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(503, "接收对话不可用，请先重连 Agent。") from exc
    with store.lock, review.writer_lock(path):
        store.reload()
        sheet = review.read_sheet(path, key)
        if (store.external_error or (not motion and sheet.revision != body.revision)
                or review.fingerprint(store.document) != body.fingerprint):
            raise HTTPException(409, "版本或意见已变化，请刷新核对。")
        if not local_images:
            _recipient(tasks, key, body.destination)
        now = datetime.now(timezone.utc)
        request_id = getattr(body, "requestId", None)
        if request_id and any(r.id == request_id or (r.notes and r.notes[0].id == request_id) for r in sheet.rounds):
            raise HTTPException(409, "该意见已有记录，请查看回执。")
        for item in sheet.rounds:
            data=item.motion or {}
            if (item.in_progress(now) and data.get("kind")=="drama"
                    and data.get("episode")==getattr(body,"episode",None)):
                plan = getattr(body, "prepare", None)
                if plan and set(plan.kinds).intersection((data.get("prepare") or {}).get("kinds", [])):
                    raise HTTPException(409, "这些卡片正在按脚本整理，请查看回执。")
                if getattr(body,"generate",None) and data.get("generate"):
                    raise HTTPException(409,"这一集已经发出生成请求，请先查看结果。")
                if getattr(body,"draw",None) and any(j["card"] in body.draw.cards for j in data.get("draw",[])):
                    raise HTTPException(409,"所选资料卡已有生图请求，请先查看回执。")
            if item.state == "sending":
                raise HTTPException(409, "上一轮正在处理。")
        context = None
        if motion:
            notes, context = make_note(store, key, body, now)
        else:
            sent = {(n.id, n.updatedAt) for r in sheet.rounds if r.state in {"queued", "received"} for n in r.notes}
            ids = set(body.ids)
            notes = [n for n in sheet.notes if n.id in ids and n.status == "pending"
                     and (n.id, n.updatedAt) not in sent]
            if len(notes) != len(body.ids):
                raise HTTPException(409, "所选意见已发送、重复或不再待处理。")
            if not body.retryUnconfirmed:
                uncertain = {(n.id, n.updatedAt) for r in sheet.rounds if r.deliveryUncertain for n in r.notes}
                if any((n.id, n.updatedAt) in uncertain for n in notes):
                    raise HTTPException(409, "所选意见上次送达情况不明，请先核对接收对话。")
        if local_images:
            from .codex_images import PERMISSION
            if not motion or (context.get("drawing") or {}).get("permission") != PERMISSION:
                raise HTTPException(422, "需要明确确认的 Codex CLI 生图请求。")
        # Motion can recover the receipt after a dropped POST response or a page reload.
        # Story/drama already use a separate request ID on their first note.
        receipt = request_id if motion and request_id and make_note is motion_note else uuid4().hex
        item = review.Round(id=receipt, createdAt=now.isoformat(), notes=notes,
                            fingerprint=body.fingerprint, state="queued" if local_images else "sending",
                            thread="" if local_images else body.destination, acknowledged=local_images, motion=context)
        sheet.rounds.append(item)
        sheet.revision += 1
        atomic_json(path, sheet.model_dump())
    return path, item


def deliver(path, key, item, tasks, bridge=None):
    state = "failed"
    uncertain = False
    try:
        thread = review_thread.bound_thread(tasks, key)
        if not thread or review_thread.tag(thread) != item.thread:
            raise RuntimeError("接收对话已变化，未发送。")
        notice = review_thread.queue(thread, key, item, bridge)
        state, reply = "queued", notice if isinstance(notice, str) else ""
    except (subprocess.TimeoutExpired, codex_queue.UnconfirmedSubmission):
        uncertain = True
        reply = "尚未确认是否入队，请先检查接收对话，避免重复发送。"
    except RuntimeError as error:
        reply = str(error)
    except (OSError, subprocess.SubprocessError, ValueError):
        reply = "Agent 启动失败或超时，意见已保留。"
    with review.writer_lock(path):
        sheet = review.read_sheet(path, key)
        target = next(r for r in sheet.rounds if r.id == item.id)
        if target.state == "sending":
            target.state, target.reply = state, reply
            target.deliveryUncertain = uncertain
            sheet.revision += 1
            atomic_json(path, sheet.model_dump())
        return target


def queue_receipt(path, key, item, tasks, bridge):
    """One delivery contract for messages, story reviews and script requests."""
    result = deliver(path, key, item, tasks, bridge)
    if result.state == "failed":
        raise HTTPException(504 if result.deliveryUncertain else 503, result.reply)
    response = {"queued": True, "receipt": result.id}
    if result.state == "queued" and result.reply:
        response["notice"] = result.reply
    return response
