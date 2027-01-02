"""Read-only recovery decisions. No provider client, execution, retry, adoption or credit mutation."""
from contextlib import closing
import json
from math import isfinite
from pathlib import Path
import re
import sqlite3

from motionforge.dreamina_credits import CreditLedger, target_id
from motionforge.io import file_digest, file_version, regular_file
from motionforge.versions import split_key
from . import api_settings, native_log, review, story_draw, story_library, story_materials


def _access(account):
    """Check local permissions without creating settings, logging in, or probing a disabled service."""
    path = api_settings.SETTINGS_PATH
    if not path.is_file():
        return "serviceUnavailable"
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            settings = api_settings.APISettings._load(db)
        if api_settings.DREAMINA_ID not in settings["enabled"]:
            return "serviceDisabled"
        selected = api_settings._selected(settings)
        if not selected or selected.get("key") != account:
            return "accountMismatch"
        return "configured"
    except (sqlite3.Error, OSError, ValueError, AttributeError, KeyError, TypeError):
        return "serviceUnavailable"


def _local(spec, doc, asset):
    if not asset:
        return "unknown"
    state, stamp = native_log.asset_state(spec, doc.get("assets", {}).get(asset))
    if state == "local":
        return "unverified" if stamp[0] else "empty"
    return state if state in {"missing", "unreadable"} else "unbound"


def _decode(path, kind):
    """Use only in-process local decoders. Do not hand a local playlist to a network reader."""
    if kind == "image":
        story_library.probe_import(path, kind, "local" + path.suffix.lower())
        return {"decoded": "image"}
    import av
    from motionforge.core.media_video import decode_video, stream_duration
    try:
        with path.open("rb") as source, av.open(source, options={"protocol_whitelist": "none"}) as media:
            streams = getattr(media.streams, kind)
            if not streams or kind == "video" and streams[0].disposition & streams[0].disposition.attached_pic:
                raise ValueError("noStream")
            stream = streams[0]
            frames = decode_video(media, stream) if kind == "video" else media.decode(stream)
            count = 0
            for frame in frames:
                if frame.is_corrupt:
                    raise ValueError("corrupt")
                count += 1
            if not count or kind == "video" and stream.frames and count != stream.frames:
                raise ValueError("incomplete")
            duration = stream_duration(media, stream)
            if not isfinite(duration) or duration <= 0:
                raise ValueError("duration")
            return dict(decoded=kind, frames=count, duration=duration)
    except av.FFmpegError:
        raise ValueError("decode") from None


def _verify(row, spec, doc, *, asset=None, path=None, expected=None, required=0):
    """Verify one existing result. The content ID is what storyFiles would derive, never a write."""
    try:
        if asset:
            entry = doc.get("assets", {}).get(asset)
            if not entry or not entry.get("src"):
                raise ValueError("unbound")
            src = Path(entry["src"])
            if src.anchor or ".." in src.parts or expected and expected != entry.get("type"):
                raise ValueError("unbound")
            path = spec.parent / src
            expected = entry.get("type")
        if not path:
            return
        before = path.lstat()
        if (not regular_file(before) or not 0 < before.st_size <= 1024**3 or path.resolve() != path):
            raise ValueError("file")
        _, kind = story_library.import_name(path.name)
        if kind != expected:
            raise ValueError("type")
        sha = file_digest(path)
        content_id = "story-" + sha[:32]
        if asset and re.fullmatch(r"story-[a-f0-9]{32}", asset) and content_id != asset:
            row.update(next="checkReceipt", retrieval="conflict", reason="assetContentChanged")
            return
        candidate = _decode(path, kind)
        if (required and candidate.get("duration", 0) + 1e-6 < required
                or path.resolve() != path or file_version(before) != file_version(path.lstat())):
            raise ValueError("incomplete")
    except (OSError, ValueError, RuntimeError):
        row.update(next="checkReceipt", retrieval="invalid", reason="localCheckFailed")
        return
    row.update(retrieval="checkedLocal", next="reviewCandidate",
               candidate=dict(candidate, assetId=asset or content_id, registered=bool(asset), sha256=sha))


def _local_take(row, spec, project, doc, take, original):
    if row.get("reason") in {"sourceConflict", "originProject", "conflictingEvidence"}:
        return
    required = max((take.get("trim") or {}).get("end", 0),
                   max((s["end"] for s in take.get("segments", ())), default=0))
    if take.get("assetId"):
        if row["retrieval"] == "unverified":
            _verify(row, spec, doc, asset=take["assetId"], required=required)
        return
    if (take.get("provider") not in ("即梦", "dreamina-cli", "dreamina")
            or take.get("purpose", "picture") != "picture" or not row.get("submitId")
            or row.get("reason") in {"unboundProviderOrTarget", "invalidLedger", "noOriginalReceipt"}
            or row["generation"] in {"notSubmitted", "cancelled", "rejected", "failed"}):
        return
    if split_key(project)[1] and not take.get("originProject"):
        row.update(next="checkVersion", reason="missingOriginProject")
        return
    # Match the original inbox's exact submission, never the latest member of a project family.
    if original:
        hits = [original["local"]] if "local" in original else []
    else:
        hits = [(p, meta) for p, _, _, meta, _ in story_library._records(spec.parent.parent / "02-work")
                if meta["taskId"] == row["submitId"] and p.resolve() == p and p.is_file()]
    if not hits:
        return
    nodes = [r["nodeId"] for r in take.get("refs", ()) if r.get("nodeId")]
    if (len(hits) != 1 or take.get("prompt") and take["prompt"] != hits[0][1]["prompt"]
            or nodes and hits[0][1].get("nodes") != nodes):
        row.update(next="checkReceipt", reason="sourceConflict")
        return
    _verify(row, spec, doc, path=hits[0][0], expected="video", required=required)


def _original(work, submit, credit):
    """Use the existing local receipt parser. Never follow a path or download URL from it."""
    from motionforge.importers.video_backgrounds import BackgroundError, video_resource
    page = credit.get("page")
    if not isinstance(page, str) or not re.fullmatch(r"[\w-]{1,128}", page) or page.startswith("spec"):
        return {}
    matches = []
    for folder in (work / "video-backgrounds", work / "film", work):
        path = folder / (page + ".json")
        if path.resolve() != path or not path.is_file():
            continue
        info = path.stat()
        parsed = story_library.receipt(path, info.st_mtime_ns, info.st_size, info.st_ino)
        if not parsed or parsed[0]["taskId"] != submit:
            continue
        raw = path.read_text(encoding="utf-8-sig")
        if story_library.identifier(raw) != parsed[1]:
            return {"conflict": True}
        data = json.loads(raw)
        project, node = data.get("projectId"), data.get("videoNodeId") or data.get("node")
        if (not isinstance(project, str) or not project or not isinstance(node, str) or not node
                or credit.get("target") != target_id(project, node, credit.get("operation", "video"))
                or data.get("input", credit.get("input")) != credit.get("input")
                or data.get("accountKey", credit.get("accountKey")) != credit.get("accountKey")):
            return {"conflict": True}
        state = str(data.get("state", "")).lower()
        result = {"failed": state in ("failed", "cancelled", "canceled"),
                  "expired": data.get("urlExpired") is True or data.get("reasonCode") == "url-expired"}
        try:
            video_resource({"resourceId": data.get("resourceId")})
            result["resource"] = True
        except BackgroundError:
            pass
        candidate = path.with_suffix(".mp4")
        if data.get("storySource"):
            if folder.name != "video-backgrounds" or not parsed[0].get("storySource"):
                return {"conflict": True}
            rel = Path(parsed[0]["storySource"])
            if (not rel.parts or rel.parts[0] not in ("project", "02-work") or ":" in str(rel)
                    or ".." in rel.parts or rel.suffix.lower() != ".mp4"):
                return {"conflict": True}
            candidate = work.parent / rel
        if candidate.resolve() == candidate and candidate.is_file():
            result["file"] = "unverified" if candidate.stat().st_size else "empty"
            result["local"] = (candidate, parsed[0])
        matches.append(result)
    return {"conflict": True} if len(matches) > 1 else matches[0] if matches else {}


def _decision(spec, project, doc, shot, take, credits, access, evidence=None):
    """A paid operation, an available file and a user's choice each have separate evidence."""
    row = dict(taskId=take["taskId"], generation="unknown", retrieval=_local(spec, doc, take.get("assetId")),
               settlement="unknown", adoption="unselected", next="checkReceipt")
    if shot:
        row.update(shot=shot["id"], takeId=take["id"], purpose=take.get("purpose", "picture"),
                   registered=take.get("status", "ready"))
        if shot.get("selected") == take["id"]:
            row["adoption"] = "selected"
        elif take.get("backup"):
            row["adoption"] = "backup"
    else:
        row["adoption"] = "unknown"
    if take.get("originProject") and take["originProject"] != project:
        return dict(row, next="checkVersion", reason="originProject")
    if take.get("submitId"):
        row["submitId"] = take["submitId"]
    if row["retrieval"] == "unverified":
        row["next"] = "verifyLocal"
    if credits is None:
        return dict(row, reason="invalidLedger")
    submit = take.get("submitId") or take["taskId"]
    credit = credits.get(submit)
    if not credit:
        return dict(row, reason="noCreditReceipt" if take.get("submitId") else "noSubmitReceipt")
    row.update(submitId=submit, settlement=credit["creditStatus"], quotedCredits=credit["quotedCredits"])
    if credit["creditStatus"] == "settled":
        row["actualCredits"] = credit["actualCredits"]
    if (take.get("provider") not in ("即梦", "dreamina-cli", "dreamina") or not shot
            or take.get("purpose", "picture") != "picture"
            or credit.get("operation", "video") not in ("video", "story-video")):
        return dict(row, reason="unboundProviderOrTarget")
    try:
        original = _original(spec.parent.parent / "02-work", submit, credit)
    except (OSError, ValueError, TypeError, RuntimeError):
        original = {"conflict": True}
    if original.get("conflict"):
        return dict(row, next="checkReceipt", reason="sourceConflict")
    if evidence is not None:
        evidence.update(original)
    if original.get("file") and row["retrieval"] != "unverified":
        row["retrieval"] = original["file"]
    if original.get("resource"):
        row["generation"] = "result"
    elif original.get("failed"):
        row["generation"] = "failed"
    if original.get("failed") and (original.get("resource") or row["retrieval"] == "unverified"):
        return dict(row, next="checkReceipt", reason="conflictingEvidence")
    if credit["creditStatus"] == "released":
        evidence = credit.get("evidence")
        if original.get("resource") or row["retrieval"] == "unverified":
            return dict(row, next="checkReceipt", reason="conflictingEvidence")
        if evidence == "not-submitted":
            return dict(row, generation="notSubmitted", next="reviewAuthorization")
        if evidence in ("rejected", "cancelled"):
            return dict(row, generation=evidence, next="reviewFailure")
        return dict(row, reason="noReleaseEvidence")
    if row["retrieval"] == "unverified":
        return dict(row, next="verifyLocal")
    if original.get("failed"):
        return dict(row, next="reviewFailure")
    if original.get("expired"):
        row["retrieval"] = "expired"
    elif original.get("resource") and row["retrieval"] == "unknown":
        row["retrieval"] = "missing"
    if not credit.get("dispatchStarted"):
        return dict(row, reason="noDispatchEvidence")
    if not original:
        return dict(row, reason="noOriginalReceipt")
    account = credit.get("accountKey")
    if not isinstance(account, str) or not account:
        return dict(row, reason="noOriginalAccount")
    if account not in access:
        access[account] = _access(account)
    if access[account] != "configured":
        return dict(row, reason=access[account])
    # Only the original service can refresh an expired result. The report does neither action.
    return dict(row, next="retrieveOriginal" if original.get("resource") and not original.get("expired")
                else "queryOriginal")


def _cards(spec, project, doc, options, tasks):
    key, job = options.get("key"), options.get("job")
    if job and not key:
        raise ValueError("请同时提供资料卡回执 key 与原批次号 job")
    root = spec.parent.parent
    if tasks is None:
        tasks = root.parents[len(Path(split_key(project)[0]).parts)-1]
    path = review.review_path(spec, tasks, project)
    if not path.exists() and not job:
        return
    sheet = review.read_sheet(path, project).model_dump()
    if job:
        context = story_materials.receipt(sheet, project, key)
        files, info = story_draw.collect(doc, spec.parent, context, key, job)
        landed = {f["taskId"]: Path(f["file"]) for f in files}
        conflicts = {c["taskId"] for c in info["conflicts"]}
    else:
        landed, conflicts = {}, set()
    for item in sheet["rounds"]:
        data = item.get("motion") or {}
        if not data.get("draw") or (key and key != item["id"] and
                not any(t.get("taskId") == key for t in data["draw"])):
            continue
        try:
            context = story_materials.receipt(sheet, project, item["id"], status=True)
        except ValueError:
            continue
        ep = next((e for e in doc.get("drama", ()) if e["name"] == context["episode"]), {})
        cards = {c["id"]: c for c in ep.get("materials", ())}
        for task in context["draw"]:
            ident = task["taskId"]
            if key and key not in (item["id"], ident):
                continue
            row = dict(receipt=item["id"], episode=context["episode"], card=task["card"], taskId=ident,
                       generation="unknown", retrieval="unknown", settlement="unknown",
                       adoption="unselected", next="checkReceipt")
            card = cards.get(task["card"])
            result = next((v for v in (card or {}).get("candidates", ()) if v["taskId"] == ident), None)
            if result:
                row["retrieval"] = _local(spec, doc, result["assetId"])
                if result["assetId"] == card.get("assetId"):
                    row["adoption"] = "selected"
                if row["retrieval"] == "unverified":
                    row["next"] = "verifyLocal"
            elif not card or card.get("disabled") or ident in conflicts:
                row["reason"] = "targetConflict"
            elif context.get("closed"):
                row["reason"] = "closedReceipt"
            elif ident in landed:
                row.update(retrieval="unverified", next="verifyLocal", job=job)
            else:
                try:
                    story_materials.check_task(doc, context["episode"], card, task)
                    row["next"] = "storyDrawStatus"
                except (ValueError, KeyError):
                    row["reason"] = "targetConflict"
            if options.get("verifyLocal") and row["retrieval"] == "unverified":
                _verify(row, spec, doc, asset=result["assetId"] if result else None,
                        path=landed.get(ident), expected="image")
            yield row


def recovery(spec, project, doc, options, *, tasks=None):
    key = options.get("key")
    verify = options.get("verifyLocal", False)
    if type(verify) is not bool or verify and not key:
        raise ValueError("verifyLocal 需为布尔值，校验本地结果须指定原任务或回执 key")
    if options.get("job"):
        return list(_cards(spec, project, doc, options, tasks))
    work = spec.parent.parent / "02-work"
    ledger = CreditLedger(work)
    try:
        credits = ledger._read()["entries"] if ledger.path.resolve() == work / ledger.path.name else None
    except (OSError, ValueError):
        credits = None
    access = {}
    rows = []
    for shot in doc.get("story", ()):
        for take in shot.get("takes", ()):
            if not take.get("taskId") or key and key not in (take["taskId"], take.get("submitId")):
                continue
            original = {}
            row = _decision(spec, project, doc, shot, take, credits, access, original)
            if verify:
                _local_take(row, spec, project, doc, take, original)
            rows.append(row)
    if not key or not rows:
        rows.extend(_cards(spec, project, doc, options, tasks))
    if key and not rows:
        # Ledger-only identities are diagnostic. They do not bind a query to a storyboard slot.
        rows.append(_decision(spec, project, doc, None, {"taskId": key}, credits, access))
    return rows
