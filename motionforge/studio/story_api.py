"""Small version-aware canvas projection and same-origin user actions."""
from functools import lru_cache
from threading import BoundedSemaphore
from typing import Literal
from weakref import ref

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from . import codex_images, review, review_rounds, review_thread, story, story_library
from .cut_edits import compile_edits
from .media_cache import file_stamp
from .state import Conflict
from motionforge.core.timebase import frame_count
from motionforge.schema.project import resolve_asset
from motionforge.schema.story import Segment, Span
from .story_images import ImageRequest, submit
from .story_workshop import project_ratio


class Decision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int
    fingerprint: str
    op: Literal["storyPick", "storySync", "storyAssemble", "storyEpisodeCut", "storySegments", "storyBackup"]
    episode: str = ""
    append: bool = False
    backup: bool | None = None
    segments: list[Segment] | None = Field(default=None,max_length=160)
    trim: Span | None = None
    useTrim: bool = False
    shot: str
    takeId: str | None
    dryRun: bool = True


class Attachment(BaseModel):
    model_config = ConfigDict(strict=True,extra="forbid")
    fingerprint: str
    revision: int
    shot: str
    assetId: str | None = None
    key: str | None = None
    sourceRevision: str = Field(default="", pattern="^[a-f0-9]{24}$")
    purpose: Literal["picture","reference","audio"]="picture"
    adopt: bool = False
    segments: list[Segment] | None = Field(default=None,max_length=160)
    trim: Span | None = None
    dryRun: bool = True


class Plan(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int
    fingerprint: str
    requestId: str = Field(pattern="^[a-f0-9]{32}$")
    mode: Literal["shots","drama"]
    content: str = Field(min_length=1,max_length=500000)
    episode: str = Field(default="",max_length=120)
    characters: list[str] = Field(default_factory=list,max_length=64)
    prompts: str = Field(default="",max_length=1500000)
    dryRun: bool = True

    def edits(self, doc):
        shots = story.ordered(doc)
        if self.mode == "drama":
            if any(s.get("episode")==self.episode.strip() and s.get("episode") for s in shots):
                raise ValueError("该集已存在。可换集名，已有镜头需要追加候选时请交给 Agent。")
            return [dict(op="storyDrama",episode=self.episode.strip(),script=self.content,
                         prompts=self.prompts.strip(),characters=self.characters)]
        titles = [s.strip() for s in self.content.splitlines() if s.strip()]
        if not 1<=len(titles)<=128 or any(len(s)>512 for s in titles):
            raise ValueError("请输入 1–128 个镜头名，每行一镜，每行最多 512 字。")
        if self.prompts:
            raise ValueError("仅短剧导入支持执行提示词")
        edits = []
        if shots and not doc.get("story"):
            edits.append(dict(op="storyShot",id=shots[0]["id"]))
        for n, title in enumerate(titles):
            edits.append(dict(op="storyShot",id=f"plan-{self.requestId}-{n}",title=title,
                              episode=self.episode,characters=self.characters))
        return edits


class Feedback(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    fingerprint: str
    destination: str
    requestId: str = Field(pattern="^[a-f0-9]{32}$")
    seconds: float = Field(ge=0)
    segment: Segment | None = None
    protect: str = Field(default="",max_length=600)
    text: str = Field(min_length=1, max_length=4000)


class Mention(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    token: str = Field(min_length=2, max_length=520)
    key: str = Field(min_length=1, max_length=512)


class Message(Feedback):
    shot: str
    takeId: str | None
    mentions: list[Mention] = Field(default_factory=list, max_length=32)
    sourceTask: str = Field(default="", max_length=512)


class SourceMessage(Feedback):
    sourceKey: str = Field(pattern="^[a-f0-9]{24}$")
    sourceRevision: str = Field(default="", pattern="^[a-f0-9]{24}$")


def original_note(store, key, body, now, entry):
    """Review a local generation before a user decides whether it belongs in the story."""
    from .media_import import probe_import
    path, receipt = entry
    text = body.text.strip()
    if not text or "\0" in text:
        raise HTTPException(422, "请输入修改意见。")
    try:
        source = probe_import(path,"video","original.mp4")
    except (OSError, ValueError) as error:
        raise HTTPException(422, "原片无法读取，请刷新。") from error
    fps, duration = source.fps or store.project.meta.fps, source.duration
    seconds = round(body.seconds, 6)
    part = body.segment
    if (not duration or seconds > duration + .001 or
            (part and (part.end > duration + 1/fps or not part.start <= seconds <= part.end))):
        raise HTTPException(422, "请核对原片内的位置。")
    take = {k:receipt[k] for k in ("label","taskId","provider","prompt","batch","task") if k in receipt}
    take.update(kind="video",duration=duration,fps=fps)
    context = dict(kind="story", project=key, revision=store.revision, fingerprint=body.fingerprint,
                   sourceKey=body.sourceKey, id=None, name=receipt["label"], take=take,
                   shot=None, assetId=None, edit=None, protect=body.protect.strip(),
                   seconds=seconds, frame=round(seconds*fps), fps=fps)
    if part:
        context["segment"]=part.model_dump()
    note = review.Note(id=body.requestId, frame=context["frame"], seconds=seconds, fps=fps, duration=duration,
                       fingerprint=body.fingerprint, text=text, status="pending",
                       createdAt=now.isoformat(), updatedAt=now.isoformat())
    return [note],context


def snapshot(store, key, body, now, *, catalog=None):
    try:
        shots = story.board(store.document)
        shot = story.find(shots, body.shot)
        take = story.find(shot["takes"]+shot["resources"], body.takeId) if body.takeId else None
    except ValueError as error:
        raise HTTPException(409, "镜头或候选已变化，请核对。") from error
    text = body.text.strip()
    if not text or "\0" in text:
        raise HTTPException(422, "请输入修改意见。")
    media = take or {}
    fps = media.get("fps") or store.project.meta.fps
    duration = media.get("duration")
    planned = not media.get("assetId") and body.segment is not None
    if ((duration and body.seconds > duration + 1/fps)
            or (media.get("kind") not in ("video","audio") and body.seconds and not planned)):
        raise HTTPException(422, "请核对候选片内位置。")
    seconds = round(body.seconds, 6)
    context = dict(kind="story", project=key, fingerprint=body.fingerprint, revision=store.revision,
                   protect=body.protect.strip(), edit=story.edit_context(store.document,shots,shot,take,seconds),
                   id=shot["id"], name=shot["title"], assetId=media.get("assetId"),
                   seconds=seconds, frame=round(seconds*fps), fps=fps, take=take,
                   shot={k: v for k, v in shot.items() if k not in ("takes","resources")})
    if body.segment:
        segment = body.segment.model_dump()
        if segment not in media.get("segments", []) or not body.segment.start <= seconds <= body.segment.end:
            raise HTTPException(409,"组内镜头已变化，请重新定位后发送")
        context["segment"]=segment
        context["planned"]=planned
    context["sources"] = {asset_id: store.project.assets[asset_id].src
                          for asset_id in [media.get("assetId"), *(r["assetId"] for r in media.get("refs", []))]
                          if asset_id}
    if body.mentions or body.sourceTask:
        from .story_provenance import review_links
        try:
            review_links(context, store, catalog, key, shot, take, body)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
    note = review.Note(id=body.requestId, frame=context["frame"], seconds=seconds, fps=fps,
                       duration=duration or max(body.segment.end if body.segment else seconds, store.project.meta.duration),
                       fingerprint=body.fingerprint, text=text, status="pending",
                       createdAt=now.isoformat(), updatedAt=now.isoformat())
    return [note], context


def install(app, workspace, tasks, initial_id, local_review, bridge, catalog):
    from . import drama_api, story_cli, story_episode, story_provenance, story_trace
    app.state.image_batches = story_cli.ImageBatches()
    drama_api.install(app, workspace, tasks, local_review, bridge, catalog)
    render_slots = BoundedSemaphore(2)
    inbox = story_library.Inbox()
    previews = story_trace.PreviewFiles()

    @app.get("/api/story/deliveries")
    def story_deliveries(project: str, key: str = ""):
        store = workspace(project).store
        items = story_trace.lookup(catalog(),project,key,detail=bool(key),previews=previews)
        with store.lock:
            store.reload()
            return dict(items=items, fingerprint=None if store.external_error else store.digest())

    @app.get("/api/story/movie")
    def story_movie(project: str, token: str):
        workspace(project)
        path = previews.resolve(catalog(), project, token)
        if not path:
            raise HTTPException(404, "交付文件已变化，请刷新后核对。")
        return FileResponse(path, media_type=story_trace.MOVIE_TYPES[path.suffix.lower()],
                            headers={"Cache-Control":"private, no-cache","X-Content-Type-Options":"nosniff"})

    @app.post("/api/story/plan")
    def append_story_plan(request: Request, project: str, body: Plan):
        local_review(request)
        store = workspace(project).store
        try:
            with store.lock:
                store._check(body.revision)
                if store.digest() != body.fingerprint:
                    raise Conflict("版本已变化")
                doc = store.document
                existing = {s["id"] for s in story.ordered(doc)}
                updated, ops, _, _ = compile_edits(doc, body.edits(doc))
                rows = [s for s in story.ordered(updated) if s["id"] not in existing]
                if not rows:
                    raise ValueError("计划已存在，请刷新核对")
                if not body.dryRun:
                    store.edit(ops, body.revision)
                return dict(dryRun=body.dryRun, count=len(rows), first=rows[0]["id"],
                            names=[s["title"] for s in rows[:5]],
                            parts=sum(len(t.get("segments",[])) for s in rows for t in s.get("takes",[])))
        except Conflict as exc:
            raise HTTPException(409,"工程已变化，请重新打开并核对。") from exc
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc

    @app.post("/api/story/images")
    def request_story_images(request: Request,project: str,body: ImageRequest):
        local_review(request)
        return submit(workspace(project).store,tasks,project,body,bridge(),app.state.image_batches)

    @app.post("/api/story/images/stop")
    def stop_story_images(request: Request, project: str, key: str):
        local_review(request)
        store = workspace(project).store
        path = review.review_path(store.path, tasks, project)
        return app.state.image_batches.stop(path, project, key, store)

    @app.get("/api/story/library")
    def story_library_index(project: str, since: str = ""):
        store = workspace(project).store
        with store.lock:
            store.reload()
            doc, digest = store.document, store.digest()
        return inbox.index(doc, catalog(), project, digest, since)

    @app.get("/api/story/reference")
    def submitted_reference(project: str, key: str):
        workspace(project)
        path = story_provenance.Sources(catalog(), project, only=key).files.get(key)
        if not path:
            raise HTTPException(404, "未找到可核对的原始参考文件。")
        return FileResponse(path, headers={"Cache-Control": "private, no-cache",
                                          "X-Content-Type-Options": "nosniff"})

    def historical(project,key,revision=""):
        entry=next(((path,row) for token,path,row in story_library.historical(catalog(),project) if token==key),None)
        if not entry:
            raise HTTPException(404,"历史生成记录已变化，请刷新")
        if revision and revision != entry[1]["sourceRevision"]:
            raise HTTPException(409, "原片或生成记录已更新，请刷新后核对。")
        return entry

    @app.get("/api/story/history")
    def historical_media(project: str,key: str, sourceRevision: str = ""):
        workspace(project)
        path = inbox.resolve(catalog(), project, key, sourceRevision)
        if not path:
            raise HTTPException(404, "原片已变化，请刷新")
        return FileResponse(path,media_type="video/mp4", headers={"Cache-Control": "private, no-cache"})

    @app.get("/api/story/thumbnail")
    def story_thumbnail(project: str, key: str = "", asset: str = "", reference: str = "",
                        sourceRevision: str = ""):
        from .source_library import frame
        item = workspace(project)
        if sum(map(bool, (key, asset, reference))) != 1:
            raise HTTPException(422,"请指定一份素材。")
        try:
            if reference:
                from .media_import import import_name
                path = story_provenance.Sources(catalog(), project, only=reference).files.get(reference)
                if not path:
                    raise ValueError
                kind = import_name(path.name)[1]
            elif key:
                path = inbox.resolve(catalog(),project,key,sourceRevision)
                kind = "video"
            else:
                with item.store.lock:
                    media = item.store.project.assets[asset]
                    kind = media.type
                    path = resolve_asset(item.root,media.src)
            if not path or kind not in ("video","image"):
                raise ValueError
            data = frame(path, kind, file_stamp(path), 0, True)
        except (KeyError,OSError,ValueError,IndexError,ArithmeticError) as error:
            raise HTTPException(404,"缩略图不可用") from error
        return Response(data, media_type="image/jpeg", headers={"Cache-Control":
                        "private, max-age=1800" if (key and sourceRevision) or reference else "private, no-cache"})

    @app.post("/api/story/attach")
    def attach_story(project:str,body:Attachment,request:Request):
        local_review(request)
        store=workspace(project).store
        if bool(body.key)==bool(body.assetId):
            raise HTTPException(422,"请选择一份素材")
        entry=historical(project,body.key,body.sourceRevision) if body.key else None
        try:
            with store.lock:
                store._check(body.revision)
                if store.digest()!=body.fingerprint:
                    raise Conflict("版本变化")
                doc=store.document
            ops,copies,take=story_library.attach(doc,store.path.parent,body.shot,body.assetId,entry,body.purpose)
            if body.adopt or body.segments is not None or body.trim:
                from .state import apply_patch
                if body.purpose != "picture":
                    raise ValueError("只支持采用画面候选")
                # First registration, source marks and the pick form a single undo step.
                edits = []
                if body.segments is not None or body.trim:
                    edits.append(dict(op="storySegments",shot=body.shot,takeId=take,
                                      **body.model_dump(include={"segments","trim"},exclude_none=True)))
                if body.adopt:
                    edits.append(dict(op="storyPick",shot=body.shot,takeId=take))
                _,extra,_,_=compile_edits(apply_patch(doc,ops),edits)
                ops.extend(extra)
            if not body.dryRun:
                story_library.copy_results(copies)
                store.edit(ops,body.revision)
            return dict(takeId=take,shot=body.shot,dryRun=body.dryRun)
        except Conflict as error:
            raise HTTPException(409,"工程已变化，请重新核对") from error
        except (ValueError,OSError,KeyError) as error:
            raise HTTPException(422,str(error)) from error

    @app.get("/api/story")
    def get_story(project: str | None = None, since: str = ""):
        from motionforge.versions import split_key
        key = initial_id if project is None else project
        base, branch = split_key(key)
        item = workspace(key)
        store = item.store
        store.reload()
        item.refresh_media(force=not since)
        path = None
        destination = ""
        try:
            path = review.review_path(store.path, tasks, key)
            destination = review_thread.tag(review_thread.bound_thread(tasks, key))
        except HTTPException as error:
            if error.status_code != 403:
                raise
        stamp = path.stat() if path and path.exists() else None
        running = app.state.image_batches.progress(key)
        batch_enabled = bool(codex_images.authorization())
        with store.lock:
            if store.external_error:
                raise HTTPException(409, "工程正在更新，画布已保留。")
            digest = store.digest()
            cursor = f"{digest}.{store.revision}.{destination}.{stamp.st_mtime_ns if stamp else 0}.{int(batch_enabled)}"
            if running:
                cursor += "." + story_episode.digest(running)
            if since == cursor:
                return {"unchanged": True}
            canvas = store.project.meta.renderCanvas
            result = dict(project=key, revision=store.revision, fingerprint=digest, cursor=cursor,
                          mediaGeneration=item.media_generation,
                          imageBatchEnabled=batch_enabled, imageConcurrency=app.state.image_batches.capacity,
                          cardRatio=project_ratio(store.document),
                          portrait=canvas.height>canvas.width, canAssemble=story.can_assemble(store.document),
                          hasEdit=story.has_edit(store.document),
                          title=store.project.meta.title, versionName=branch or catalog().label(base),
                          planned=bool(store.project.story) and not store.project.storyFollowTimeline,
                          fps=store.project.meta.fps, duration=store.project.meta.duration,
                          shots=story.board(store.document), destination=destination,
                          referenceCards=story_provenance.cards(store.document),
                          episodes=story_episode.index(store.document), scriptRequests=[],
                          canUndo=bool(store.undo), canRedo=bool(store.redo), rounds=[],batches=[])
            doc = store.document
        directory = catalog()
        story_provenance.Sources(directory, key).apply(directory, key, store.path.parent, doc, result["shots"])
        if path:
            for r in review.read_sheet(path, key).rounds:
                if (r.motion or {}).get("kind")=="drama":
                    result["scriptRequests"].append(dict(id=r.id, requestId=r.notes[0].id,
                        episode=r.motion["episode"], stage=r.motion["stage"], text=r.notes[0].text,
                        draw=[v["card"] for v in r.motion.get("draw",[])],
                        taskIds=[v["taskId"] for v in r.motion.get("draw",[])],
                        drawRoute=(r.motion.get("drawing") or {}).get("route"),
                        **running.get(r.id, {"running": [], "waiting": None}),
                        imageIssues=r.motion.get("imageIssues",{}),
                        prepare=(r.motion.get("prepare") or {}).get("kinds", []),
                        generate=bool(r.motion.get("generate")),
                        state=r.state, deliveryUncertain=r.deliveryUncertain, reply=r.reply, acknowledged=r.acknowledged, createdAt=r.createdAt))
                if (r.motion or {}).get("kind")=="storyImages":
                    result["batches"].append(dict(id=r.id,batch=r.motion["name"],taskIds=r.motion["taskIds"],
                        drawRoute=(r.motion.get("drawing") or {}).get("route"),
                        imageIssues=r.motion.get("imageIssues",{}),
                        **running.get(r.id, {"running": [], "waiting": None}),
                        reply=r.reply,state=r.state, deliveryUncertain=r.deliveryUncertain,acknowledged=r.acknowledged,
                        createdAt=r.createdAt))
                if (r.motion or {}).get("kind") == "story":
                    take = r.motion.get("take") or {}
                    result["rounds"].append(dict(id=r.id, requestId=r.notes[0].id, shot=r.motion["id"],
                        sourceKey=r.motion.get("sourceKey"), taskId=take.get("taskId"),
                        takeId=take.get("id"), label=take.get("label"), seconds=r.motion["seconds"],
                        text=r.notes[0].text, state=r.state, deliveryUncertain=r.deliveryUncertain, acknowledged=r.acknowledged, reply=r.reply,
                        segment=r.motion.get("segment"), createdAt=r.createdAt, protect=r.motion.get("protect",""),
                        revision=r.motion.get("revision"), fingerprint=r.fingerprint, edit=r.motion.get("edit")))
        return result

    @lru_cache(maxsize=64)
    def shot_preview(handle, shot, revision, proxies):
        # Never pin a closed project or its decoders in the JPEG cache.
        from motionforge.renderer.skia_engine import Renderer
        from .server import encode_preview
        item = handle()
        with item.store.lock:
            spec, current = item.store.snapshot()
            if current != revision:
                raise HTTPException(409, "画面已变化")
            layers = story.ordered(item.store.document)
            layer_id = next((s.get("layerId") for s in layers if s["id"] == shot), None)
        clip = next((layer for layer in spec.compositions["main"].layers if layer.id == layer_id), None)
        if clip is None:
            raise HTTPException(404, "镜头不可用")
        fps = spec.meta.fps
        first = frame_count(clip.start, fps)
        stop = frame_count(min(clip.out or spec.meta.duration, spec.meta.duration), fps)
        if stop <= first:
            raise HTTPException(404, "镜头没有可见帧")
        at = (first + (stop - first) // 2) / fps
        canvas = spec.meta.renderCanvas
        with render_slots, Renderer(spec, item.root, preview=True, proxy_paths=dict(proxies)) as renderer:
            surface, _ = renderer.render(at, scale=min(1, 720/max(canvas.width, canvas.height)))
            return encode_preview(surface, 86)

    @app.get("/api/story/frame")
    def story_frame(project: str, shot: str, revision: int):
        item = workspace(project)
        item.store.reload()
        item.refresh_media(force=True)
        spec, current = item.store.snapshot()
        if current != revision or item.store.external_error:
            raise HTTPException(409, "画面已变化")
        proxies = tuple((key, proxy) for key, media in spec.assets.items()
                        if media.type == "video" and (proxy := item.proxies.get(media.src)))
        data = shot_preview(ref(item), shot, revision, proxies)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})

    @app.get("/api/story/detect")
    def detect_story(project: str, shot: str = "", takeId: str = "", fingerprint: str = "", key: str = "",
                     sourceRevision: str = ""):
        from .story_detect import suggest
        store=workspace(project).store
        with store.lock:
            store.reload()
            if store.external_error or store.digest()!=fingerprint:
                raise HTTPException(409,"工程已变化，请重新打开分镜")
            if key:
                if shot or takeId:
                    raise HTTPException(422,"请指定一份素材。")
                path=historical(project,key,sourceRevision)[0]
            else:
                try:
                    take=story.find(story.find(story.board(store.document),shot)["takes"],takeId)
                    if take.get("kind")!="video":
                        raise ValueError("需要已完成的视频")
                    path=resolve_asset(store.path.parent,store.project.assets[take["assetId"]].src)
                except (ValueError,OSError) as exc:
                    raise HTTPException(422,"原片不可用") from exc
        try:
            return suggest(path, file_stamp(path))
        except (OSError,ValueError,IndexError,ArithmeticError) as exc:
            raise HTTPException(422,"自动识别未完成，请手动标记剪点") from exc

    @app.post("/api/story")
    def decide_story(body: Decision, project: str):
        store = workspace(project).store
        with store.lock:
            try:
                store._check(body.revision)
                if store.digest() != body.fingerprint:
                    raise Conflict("工程已变化，请核对后再试。")
                edit = body.model_dump(include={"op", "shot", "takeId"})
                if body.op=="storyBackup":
                    edit["backup"]=body.backup
                if body.op=="storySegments":
                    edit.update(body.model_dump(include={"segments","trim"},exclude_unset=True))
                if body.op=="storySync" and body.useTrim:
                    edit["useTrim"]=True
                if body.op == "storyAssemble":
                    edit = {"op": body.op, "stillSeconds": 3}
                if body.op == "storyEpisodeCut":
                    edit = dict(op=body.op,episode=body.episode,append=body.append,stillSeconds=3)
                updated, ops, changed, _ = compile_edits(store.document, [edit])
                if body.op in {"storyAssemble","storyEpisodeCut"}:
                    original_count = len(store.document["compositions"]["main"]["layers"])
                    added = updated["compositions"]["main"]["layers"][original_count:]
                    for layer in added:
                        if layer.get("assetId"):
                            resolve_asset(store.path.parent, store.project.assets[layer["assetId"]].src)
                    if not body.dryRun:
                        store.edit(ops, body.revision)
                    return dict(dryRun=body.dryRun, changed=changed, duration=updated["meta"]["duration"],
                                count=len(added), start=added[0]["in"])
                shot = story.find(story.board(updated), body.shot)
                if body.takeId:
                    take = story.find(shot["takes"], body.takeId)
                    resolve_asset(store.path.parent, store.project.assets[take["assetId"]].src)
                if not body.dryRun and ops:
                    store.edit(ops, body.revision)
                return dict(dryRun=body.dryRun, changed=changed, selected=shot["selected"],
                            clip=shot["clip"], revision=store.revision)
            except Conflict as error:
                raise HTTPException(409, "工程已更新，请重新核对。") from error
            except (ValueError, OSError) as error:
                raise HTTPException(422, str(error)) from error

    @app.post("/api/story/message")
    def story_message(request: Request, project: str, body: Message | SourceMessage):
        local_review(request)
        def make_note(store,key,request,now):
            return snapshot(store,key,request,now,catalog=catalog())
        if isinstance(body,SourceMessage):
            def make_note(store,key,request,now):
                return original_note(store,key,request,now,historical(key,request.sourceKey,request.sourceRevision))
        path, item = review_rounds.reserve(workspace(project).store, tasks, project, body,
                                           motion=True, make_note=make_note)
        return review_rounds.queue_receipt(path, project, item, tasks, bridge())
