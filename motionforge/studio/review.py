"""Version-local review notes. Never patch a ProjectStore or its undo history."""

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from motionforge.core.timebase import frame_count
from motionforge.io import atomic_json, writer_lock
from motionforge.studio.review_images import attachment, save_images, save_media, media_path
from motionforge.versions import regression_fixture_id, split_key, version_key, version_name


def fingerprint(document):
    data = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)
    fingerprint: str
    action: Literal["add", "import", "edit", "resolve", "reopen", "delete"]
    images: list[str] = Field(default_factory=list, max_length=20)
    videos: list[str] = Field(default_factory=list, max_length=20)
    documents: list[str] = Field(default_factory=list, max_length=20)
    messageCount: int = Field(default=1, ge=1, le=10000)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,64}$")
    frame: int | None = Field(default=None, ge=0)
    endFrame: int | None = Field(default=None, gt=0, exclude_if=lambda v: v is None)
    target: str | None = Field(default=None, min_length=1, max_length=520, exclude_if=lambda v: v is None)
    text: str | None = Field(default=None, max_length=10000)
    shot: str | None = Field(default=None, max_length=65536)


class IntervalAnchor(BaseModel):
    start: float = Field(ge=0)
    length: float = Field(gt=0)
    source: str = Field(pattern=r"^[0-9a-f]{64}$")
    timing: str = Field(pattern=r"^[0-9a-f]{64}$")
    content: str = Field(pattern=r"^[0-9a-f]{64}$")


class Note(BaseModel):
    id: str
    shot: str | None = None
    frame: int | None = Field(ge=0)
    endFrame: int | None = Field(default=None, gt=0, exclude_if=lambda v: v is None)
    target: str | None = Field(default=None, min_length=1, max_length=520, exclude_if=lambda v: v is None)
    anchor: IntervalAnchor | None = Field(default=None, exclude_if=lambda v: v is None)
    images: list[str] = Field(default_factory=list)
    videos: list[str] = Field(default_factory=list)
    documents: list[str] = Field(default_factory=list)
    messageCount: int = 1
    fps: float = Field(gt=0)
    seconds: float | None = Field(ge=0)
    duration: float = Field(gt=0)
    fingerprint: str
    text: str
    status: Literal["pending", "resolved"]
    createdAt: str
    updatedAt: str


class Round(BaseModel):
    id: str
    createdAt: str
    fingerprint: str
    notes: list[Note]
    state: Literal["sending", "queued", "received", "failed"]
    acknowledged: bool = False
    deliveryUncertain: bool = False
    motion: dict | None = None
    thread: str = ""
    reply: str = ""

    def in_progress(self, now):
        if self.state == "queued":
            return True
        if self.state != "sending" and not self.deliveryUncertain:
            return False
        try:
            return (now - datetime.fromisoformat(self.createdAt)).total_seconds() < 360
        except (ValueError, TypeError):
            return False


class Sheet(BaseModel):
    projectId: str
    revision: int = Field(default=0, ge=0)
    notes: list[Note] = Field(default_factory=list)
    rounds: list[Round] = Field(default_factory=list)


def review_path(spec: Path, tasks: Path, key: str):
    task = spec.parent.parent
    base, _ = split_key(key)
    if (base == "." or not task.is_relative_to(tasks) or spec.parent.name != "project"
            or task.relative_to(tasks).as_posix() != base or regression_fixture_id(spec, tasks)
            or version_key(base, version_name(spec)) != key or spec.resolve() != spec):
        raise HTTPException(403, "仅任务库中的制作版本可以保存审阅意见，临时工程与验收样例不可写。")
    path = task / "02-work" / "review" / spec.name
    # On Windows a concurrent first mkdir can race non-strict resolve().
    # Recheck the complete path before rejecting it. Never accept a link.
    if path.resolve() != path and path.resolve() != path:
        raise HTTPException(403, "审阅文件不能使用链接路径。")
    return path


def read_sheet(path, key):
    # Windows may transiently deny reads while another worker replaces the sheet.
    for delay in (.01, .025, .05, .1, None):
        try:
            data = path.read_bytes()
            break
        except FileNotFoundError:
            return Sheet(projectId=key)
        except PermissionError:
            if os.name != "nt" or delay is None:
                raise
            time.sleep(delay)
    sheet = Sheet.model_validate_json(data, strict=True)
    if sheet.projectId != key:
        raise HTTPException(409, "审阅文件与当前版本不匹配，请核对文件。")
    # Studio may have been closed between persisting a reservation and recording
    # its reply. Do not require a second send to unblock the UI after a restart.
    now = datetime.now(timezone.utc)
    for item in sheet.rounds:
        if item.state == "sending" and not item.in_progress(now):
            item.state = "failed"
            item.deliveryUncertain = bool(item.thread)
            item.reply = "上次发送中断，请先核对接收对话。" if item.thread else "只读审阅已中断，意见已保留。"
    return sheet


def apply_change(sheet, change, meta, digest, *, doc=None, spec=None):
    if sheet.revision != change.revision or digest != change.fingerprint:
        raise HTTPException(409, "意见或工程已更新，请核对后重试。")
    note = next((n for n in sheet.notes if n.id == change.id), None)
    text = (change.text or "").strip()
    imported = change.action == "import"
    if (change.images or change.videos or change.documents or change.messageCount != 1) and not imported:
        raise HTTPException(422, "仅导入意见可附图。")
    if imported and change.frame is not None:
        raise HTTPException(422, "聊天意见不绑定帧。")
    if change.action != "add" and (change.target is not None or change.endFrame is not None):
        raise HTTPException(422, "仅新增时间线意见可指定目标和结束帧。")
    if imported and not text and change.images:
        text = "请查看所附截图。"
    if change.action in ("add", "import", "edit") and not text:
        raise HTTPException(422, "请填写意见。")
    now = datetime.now(timezone.utc).isoformat()
    if change.action in ("add", "import"):
        if note or any(n.id == change.id for r in sheet.rounds for n in r.notes):
            raise HTTPException(409, "该意见已存在，请核对列表。")
        if not imported and (change.frame is None or change.frame >= frame_count(meta.duration, meta.fps)):
            raise HTTPException(422, "帧号超出当前片长。")
        anchor = None
        if change.endFrame is not None and not change.frame < change.endFrame <= frame_count(meta.duration, meta.fps):
            raise HTTPException(422, "结束帧须晚于起点且不超过当前片长。")
        if change.target is not None:
            from .review_intervals import bind
            anchor = bind(spec, doc, change)
        sheet.notes.append(Note(id=change.id, frame=change.frame, shot=None if imported else change.shot,
                                target=change.target, endFrame=change.endFrame, anchor=anchor,
                                fps=meta.fps, duration=meta.duration,
                                seconds=None if imported else change.frame / meta.fps, fingerprint=digest, text=text,
                                status="pending", messageCount=change.messageCount, createdAt=now, updatedAt=now))
        sheet.notes.sort(key=lambda n: n.seconds if n.seconds is not None else float("inf"))
    elif not note:
        raise HTTPException(409, "该意见已被删除，请核对列表。")
    elif change.action == "delete":
        sheet.notes.remove(note)
    else:
        if change.action == "edit":
            note.text = text
        else:
            note.status = "resolved" if change.action == "resolve" else "pending"
        note.updatedAt = now
    sheet.revision += 1


def sheet_view(sheet, doc, spec, *, digest=None):
    """A proposed interval is a read-time annotation, never a rewrite of the user's note."""
    data = sheet.model_dump()
    notes = [n for group in (data, *data["rounds"]) for n in group["notes"]
             if n.get("target") is not None or n.get("endFrame") is not None]
    if notes:
        from motionforge.io import read_spec
        from .review_intervals import suggest
        if doc is None:
            doc = read_spec(spec)
        suggest(notes, spec, doc, digest or fingerprint(doc))
    return data


def review(store, tasks, key, change=None):
    path = review_path(store.path, tasks, key)
    try:
        with store.lock:
            store.reload()
            digest = fingerprint(store.document)
            if change is None:
                sheet = read_sheet(path, key)
            else:
                if store.external_error:
                    raise HTTPException(409, "工程暂时无法读取，请修复后重试。")
                with writer_lock(path):
                    sheet = read_sheet(path, key)
                    removed = [attachment(path, name) for n in sheet.notes if n.id == change.id
                               and change.action == "delete" for name in n.images]
                    removed += [media_path(path, name) for n in sheet.notes if n.id == change.id
                                and change.action == "delete" for name in n.documents + n.videos]
                    if any(n.id == change.id for r in sheet.rounds for n in r.notes):
                        removed = []
                    apply_change(sheet, change, store.project.meta, digest, doc=store.document, spec=store.path)
                    created = []
                    try:
                        if change.action == "import":
                            note = next(n for n in sheet.notes if n.id == change.id)
                            if change.images:
                                note.images = save_images(path, change.images, created)
                            note.videos = save_media(path, change.videos, created, video=True)
                            note.documents = save_media(path, change.documents, created, video=False)
                        atomic_json(path, sheet.model_dump())
                    except Exception:
                        for image in created:
                            image.unlink(missing_ok=True)
                        raise
                    for image in removed:
                        image.unlink(missing_ok=True)
            from motionforge.studio.review_thread import bound_thread, tag
            return {**sheet_view(sheet, store.document, store.path, digest=digest),
                    "fingerprint": digest, "destination": tag(bound_thread(tasks, key)),
                    "shotTracking": True,
                    "path": path.relative_to(tasks.parent).as_posix()}
    except ValidationError as error:
        raise HTTPException(422, "审阅文件格式异常，已保留原文件。") from error
    except OSError as error:
        raise HTTPException(503, "无法读写审阅文件，请检查文件权限和磁盘空间后重试。") from error
