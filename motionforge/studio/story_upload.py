"""Import a folder drop as one Studio history entry, without touching the edit."""
from collections import Counter
from copy import deepcopy
from pathlib import PureWindowsPath
from tempfile import SpooledTemporaryFile
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool

from . import story_ad_import, story_episode
from .media_import import import_name, probe_import
from .state import Conflict

MAX_BYTES = 1024 ** 3
HEADER_BYTES = 1024 ** 2


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=512, pattern=r"^[^\x00-\x1f/\\]+$")
    size: int = Field(ge=0, le=MAX_BYTES)
    slot: str = Field(default="", max_length=64)


def check(store, revision, fingerprint):
    store._check(revision)
    if store.digest() != fingerprint:
        raise Conflict("工程已更新")


def copy_file(stream, path, size):
    with path.open("xb") as target:
        while size:
            part = stream.read(min(size, 1024 ** 2))
            if not part:
                raise ValueError("文件传输不完整")
            target.write(part)
            size -= len(part)


def assign_inputs(draft, episode, results, purpose, card_id, kind):
    """Drop onto one row, or match one unfilled row per filename, never by its list position."""
    if purpose == "style":
        story_episode.apply(draft, dict(op="storyLook", episode=episode, sceneStyleId=results[0][0]["assetId"]))
        return 0
    record = next((ep for ep in draft["drama"] if ep["name"] == episode), {})
    saved, episode_is_ad = record.get("materials", []), bool(record.get("ad"))
    mixed = purpose == "materials"
    names = Counter(card["name"] for card, _ in results if not card.get("medium"))
    filled = 0
    for incoming, _ in results:
        card = incoming
        if episode_is_ad and purpose in ("library", "materials") and not incoming.get("medium"):
            # A general drop may fill a unique empty slot across folders. Never guess
            # between same-named inputs, replace a selection or adopt a pending candidate.
            matches = [c for c in saved if (mixed or c["kind"] == kind) and not c.get("medium")
                       and c["name"] == incoming["name"]]
            if len(matches) == 1 and names[incoming["name"]] == 1:
                target, = matches
                if not (target.get("assetId") or target.get("disabled") or target.get("candidates")):
                    incoming.update(id=target["id"], kind=target["kind"])
                    filled += 1
        if purpose == "guide":
            matches = [row for row in saved if row["kind"] == kind and not row.get("disabled") and
                       (row["id"] == card_id if card_id else row["name"] == incoming["name"])]
            if card_id and not matches:
                raise ValueError("对应的资料卡已移除或停用，请刷新")
            if len(matches) > 1:
                raise ValueError(f"「{incoming['name']}」有多张同名卡，请直接拖到对应行")
            if matches:
                target, = matches
                if not card_id and (target.get("assetId") or (target.get("recipe") or {}).get("imageId")):
                    raise ValueError(f"「{target['name']}」已有参考，请直接拖到该行替换")
                card = dict(id=target["id"], recipe=dict(target.get("recipe") or {}, imageId=incoming["assetId"]))
                incoming["id"] = target["id"]
            else:
                card = dict(id=incoming["id"], kind=kind, name=incoming["name"],
                            recipe=dict(imageId=incoming["assetId"]))
        story_episode.apply(draft, dict(op="storyCard", episode=episode, card=card))
    return filled


def register(item, stream, episode, kind, revision, fingerprint, *, purpose="library", card_id="", production="drama"):
    # The browser sends one UTF-8 JSON line followed by the unmodified files in order.
    # Validate all lengths before creating any asset. Never trust the browser's media type.
    size = stream.tell()
    stream.seek(0)
    limit = 16*HEADER_BYTES if purpose == "pack" else HEADER_BYTES
    line = stream.readline(limit + 1)
    if not line.endswith(b"\n") or len(line) > limit:
        raise ValueError("文件列表过长或不完整")
    package = None
    try:
        if purpose == "pack" and production == "ad":
            import json
            header = json.loads(line)
            entries = TypeAdapter(list[Entry]).validate_python(header["files"])
            package = story_ad_import.parse(header["text"], header["fps"])
            slots = {c["id"]:PureWindowsPath(c["path"]).name for c in package["files"]}
            if len({e.slot for e in entries}) != len(entries) or any(slots.get(e.slot)!=e.name for e in entries):
                raise ValueError("文件与脚本不符")
        else:
            entries = TypeAdapter(list[Entry]).validate_json(line)
    except (ValidationError, KeyError, ValueError, AttributeError, TypeError, ArithmeticError, RecursionError) as error:
        raise ValueError("文件列表无效") from error
    if len(entries)>512 or (not entries and package is None) or sum(entry.size for entry in entries) != size - len(line):
        raise ValueError("文件数量或大小不匹配，请重新选择")
    wall = purpose == "wall" and production == "ad" and kind == "shot"
    mixed = purpose == "materials" and production == "ad" and kind == "reference"
    if ((purpose not in {"library", "style", "guide"} and package is None and not wall and not mixed) or (card_id and purpose != "guide")
            or (purpose != "library" and kind == "voice") or (purpose == "style" and kind != "scene")
            or ((purpose == "style" or card_id) and len(entries) != 1)
            or (kind=="reference" and purpose=="guide")):
        raise ValueError("请给每个参考位置单独选择一张图片")
    if purpose == "guide" and len({PureWindowsPath(e.name).stem for e in entries}) != len(entries):
        raise ValueError("有同名参考图，请分别拖到对应行")
    root, store = item.root.resolve(), item.store
    created, rejected, results = [], [], []
    committed = False
    try:
        for entry in entries:
            end = stream.tell() + entry.size
            try:
                name, media_type = import_name(entry.name)
                clip = production=="ad" and kind=="reference" and purpose in ("library","materials") and media_type=="video"
                expected = "video" if clip else "audio" if kind == "voice" else "image"
                if media_type != expected or not entry.size:
                    raise ValueError("类型不符或文件为空")
                key = "media-" + uuid4().hex
                folder = root / "assets" / "imports" / key
                if folder.resolve() != folder:
                    raise ValueError("素材目录不能使用链接")
                path = folder / name
                folder.mkdir(parents=True)
                created.append(path)
                copy_file(stream, path, entry.size)
                asset = probe_import(path, expected, path.relative_to(root).as_posix())
                card = dict(id=entry.slot if package else "card-" + uuid4().hex, kind=kind,
                            name=PureWindowsPath(entry.name).stem, assetId=key)
                if clip:
                    card["medium"] = "video"
                results.append((card, asset.model_dump(exclude_none=True)))
            except ValueError:
                rejected.append(entry.name)
            finally:
                stream.seek(end)
        with store.lock:
            check(store, revision, fingerprint)
            filled = 0
            if results or package:
                doc = store.document
                draft = {"drama": deepcopy(doc.get("drama", [])), "meta": doc["meta"], "story": doc.get("story",[])}
                assets = dict(doc.get("assets", {}))
                for card, asset in results:
                    assets[card["assetId"]] = asset
                if package:
                    story_ad_import.attach(draft, episode, package, {c["id"]:c["assetId"] for c,_ in results})
                else:
                    if production == "ad":
                        story_episode.apply(draft, dict(op="storyAd", episode=episode))
                    elif any(ep["name"]==episode and ep.get("ad") for ep in draft["drama"]):
                        raise ValueError("该名称属于广告片，请切换创作模式")
                    filled = assign_inputs(draft, episode, results, "library" if wall else purpose, card_id, kind)
                    if wall:
                        from .story_ad import add_images
                        add_images(story_episode.find_episode(draft, episode), [card["id"] for card, _ in results])
                if any(len(e.get("materials", [])) > 512 for e in draft["drama"]):
                    raise ValueError("每集最多保存 512 份参考，请先移除不用的资料")
                store.edit([dict(op="add", path="/assets", value=assets),
                            dict(op="add", path="/drama", value=draft["drama"])], revision)
                committed = True
            added = [c["assetId" if purpose == "style" else "id"] for c, _ in results]
            return dict(added=added, skipped=rejected, filled=filled,
                        revision=store.revision, fingerprint=store.digest())
    finally:
        kept = {c["assetId"] for c, _ in results} if committed else set()
        for path in created:
            if path.parent.name not in kept:
                path.unlink(missing_ok=True)
                path.parent.rmdir()


async def upload(item, request, episode, kind, revision, fingerprint, *, purpose="library", card_id="", production="drama"):
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "请拖入本地文件。")
    try:
        with item.store.lock:
            check(item.store, revision, fingerprint)
        with SpooledTemporaryFile(max_size=8 * 1024 ** 2, dir=item.root) as stream:
            async for chunk in request.stream():
                if stream.tell() + len(chunk) > MAX_BYTES + (16 if purpose=="pack" else 1)*HEADER_BYTES:
                    raise HTTPException(413, "本次文件超过 1 GB，请分批拖入。")
                await run_in_threadpool(stream.write, chunk)
            return await run_in_threadpool(register, item, stream, episode, kind, revision, fingerprint,
                                           purpose=purpose, card_id=card_id, production=production)
    except Conflict as error:
        raise HTTPException(409, "工程已更新，请核对后重新拖入。") from error
    except ValueError as error:
        raise HTTPException(422, str(error)[:240]) from error
    except OSError as error:
        raise HTTPException(422, "导入失败，请检查磁盘空间和文件名。") from error
