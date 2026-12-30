"""Local, version-checked actions for the short drama workbench."""
from datetime import datetime, timezone
from io import BytesIO
from uuid import uuid4
from typing import Literal
from zipfile import ZipFile, BadZipFile
from xml.etree.ElementTree import ParseError

from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from motionforge.dreamina_credits import EPISODE_VIDEO, PAID_IMAGES, policy_summary, receipt_limit
from motionforge.schema.drama import Category, EpisodeName, Stage, ImageKind
from . import codex_images, review, review_rounds, review_thread, story_ad, story_ad_import, story_episode as drama, story_handoff, story_materials, story_upload, story_workshop
from .cut_edits import compile_edits
from .state import Conflict


class ScriptChange(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int
    fingerprint: str
    episode: EpisodeName
    production: Literal["ad", "drama"] | None = None
    edits: list[dict] = Field(min_length=1, max_length=128)
    dryRun: bool = True


class DrawConsent(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    cards: list[str] = Field(min_length=1, max_length=128)
    permission: Literal["builtin-images-only", "codex-cli-builtin-images", PAID_IMAGES]
    note: str = Field(default="", max_length=2000)


class AgentImages(BaseModel):
    """The local Agent can request a batch only for existing, active cards."""
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int
    fingerprint: str
    episode: EpisodeName
    cards: list[str] = Field(min_length=2, max_length=128)
    note: str = Field(default="", max_length=2000)
    dryRun: bool = True
    requestId: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")
    previewId: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    permission: Literal["codex-cli-builtin-images"] | None = None


class CardPlan(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    kinds: list[ImageKind | Literal["reference"]] = Field(min_length=1, max_length=5)


class GenerateConsent(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    assets: list[str] = Field(max_length=512)
    units: list[str] | None = Field(default=None, min_length=1, max_length=512)
    permission: Literal[EPISODE_VIDEO]


class ScriptRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int
    fingerprint: str
    requestId: str = Field(pattern="^[a-f0-9]{32}$")
    destination: str
    episode: EpisodeName
    stage: Stage | Literal["materials"]
    text: str = Field(min_length=1, max_length=4000)
    prepare: CardPlan | None = None
    draw: DrawConsent | None = None
    generate: GenerateConsent | None = None


class AdDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(min_length=1, max_length=4_000_000)
    fps: float = Field(gt=0, le=240)


def docx_text(data):
    """Only parse document.xml. Preserve table cells, ignore macros, images and external links."""
    with ZipFile(BytesIO(data)) as archive:
        item = archive.getinfo("word/document.xml")
        if item.file_size > 10*1024**2:
            raise ValueError("文档正文过大")
        root = fromstring(archive.read(item), forbid_dtd=True)
    body = root.find("{*}body")
    if body is None:
        raise ValueError("没有正文")

    def paragraph(el):
        return "".join(tag.text or "" for tag in el.iterfind(".//{*}t"))

    lines = []
    for node in body:
        kind = node.tag.split("}")[-1]
        if kind == "p":
            lines.append(paragraph(node))
        elif kind == "tbl":
            for row in node.iterfind("{*}tr"):
                values = [" ".join(paragraph(p) for p in cell.iterfind("{*}p")) for cell in row.iterfind("{*}tc")]
                lines.append("| " + " | ".join(values) + " |")
            lines.append("")
    text = "\n".join(lines).strip()
    if not text or len(text) > 1500000:
        raise ValueError("请检查正文")
    return text


def request_context(store, key, body, now):
    text = body.text.strip()
    if not text or "\0" in text:
        raise HTTPException(422, "请写明这次要做什么。")
    if store.revision != body.revision:
        raise HTTPException(409, "工程已变化，请刷新后再发。")
    episode = next((ep for ep in drama.index(store.document) if ep["name"] == body.episode), None)
    if not episode:
        raise HTTPException(422, "请先保存本集的材料。")
    ad = episode.get("production") == "ad"
    if body.stage not in (story_ad.LABELS if ad else drama.SKILLS):
        raise HTTPException(422, "请检查所选创作模式和脚本环节")
    skill = "dreamina-ad" if ad else drama.SKILLS[body.stage]
    name = story_ad.LABELS[body.stage] if ad else drama.STAGES.get(body.stage, "人物与场景")
    extra = {"production": "ad"} if ad else {}
    if ad and body.stage == "execution":
        extra["planning"] = dict(kinds=["reference", "character", "scene", "prop", "shot"],
                                 scriptHash=drama.script_hash(drama.find_episode(store.document, body.episode)))
    if sum(v is not None for v in (body.draw, body.generate, body.prepare)) > 1:
        raise HTTPException(422, "请一次只处理整理、生图、视频生成中的一项。")
    if body.prepare is not None:
        if body.stage != "materials":
            raise HTTPException(422, "请从资料卡工作台发起整理")
        record = drama.find_episode(store.document, body.episode)
        if not ad and "reference" in body.prepare.kinds:
            raise HTTPException(422, "请检查当前创作模式的资料类型")
        stages = (list(episode["states"]) if ad else
                  [stage for stage in ("novel", "execution", "prompts", "director", "outline", "dialogue")
                   if drama.content(record, stage).strip()])
        if not stages:
            raise HTTPException(422, "请先写下本集的故事或脚本，再由 Agent 整理")
        extra["prepare"] = dict(kinds=list(dict.fromkeys(body.prepare.kinds)), stages=stages,
                                scriptHash=drama.script_hash(record))
        name = "按脚本整理资料卡"
    if body.generate is not None:
        if body.stage!="prompts" or body.draw:
            raise HTTPException(422,"只能从本集的即梦 AI 脚本进入生成。")
        try:
            extra["generate"]=story_handoff.generation(store,body.episode,body.generate.assets,body.generate.units)
            name="即梦视频生成"
        except (ValueError,OSError) as error:
            raise HTTPException(422,str(error)) from error
    if body.draw is not None:
        if body.stage != "materials":
            raise HTTPException(422,"请在资料卡里单独发起生图。")
        try:
            paid = body.draw.permission == PAID_IMAGES
            cli = body.draw.permission == codex_images.PERMISSION
            if cli and len(body.draw.cards) < 2:
                raise ValueError("单张请使用当前对话内置生图")
            if paid and not story_workshop.available():
                raise ValueError("当前未启用可用的即梦图片服务，请到设置核对。")
            extra["draw"] = story_materials.jobs(store.document, body.episode, body.draw.cards,
                                                 body.requestId, root=store.path.parent)
            extra["drawing"] = dict(route="wsmedia" if paid else "codex" if cli else "builtin", note=body.draw.note.strip(),
                                    permission=body.draw.permission, maxCredits=receipt_limit({}, images=True) if paid else 0,
                                    requireQuote=paid, autoPick=False)
            name = "资料卡生图"
            skill = "batch-image-generation" if paid else "default-image-generation" if ad else "drama-mode"
        except (OSError, ValueError) as error:
            raise HTTPException(422,str(error)) from error
    meta = store.project.meta
    note = review.Note(id=body.requestId, frame=0, seconds=0, fps=meta.fps, duration=meta.duration,
                       fingerprint=body.fingerprint, text=text, status="pending",
                       createdAt=now.isoformat(), updatedAt=now.isoformat())
    return [note], dict(kind="drama", name=name, project=key, revision=body.revision,
                        episode=body.episode, stage=body.stage, skill=skill, fingerprint=body.fingerprint,
                        states=episode["states"], cards=episode["cards"], groups=episode["groups"],**extra)


def script_info(doc, name):
    result = drama.detail(doc, name, include_disabled=True)
    result["creditPolicy"] = policy_summary()
    result["usage"] = story_materials.usage(doc, result)
    result["inputWarnings"], result["earlierImages"] = story_workshop.problems(doc, result)
    warnings = {}
    try:
        result["director"] = drama.director_rows(drama.content(result, "director"))
    except ValueError as error:
        warnings["director"] = str(error)
    if drama.content(result, "execution") or result.get("ends") or result.get("ad",{}).get("rows"):
        try:
            result["plan"] = drama.preview(result)
        except ValueError as error:
            warnings["plan"] = str(error)
    result["warnings"] = warnings
    return result


def install(app, workspace, tasks, local_review, bridge, catalog):
    @app.post("/api/story/ad/read")
    def read_ad(request: Request, body: AdDocument):
        local_review(request)
        try:
            return story_ad_import.parse(body.text, body.fps)
        except (KeyError, TypeError, AttributeError, ArithmeticError, ValueError, RecursionError) as error:
            raise HTTPException(422, "无法读取广告分镜，请检查文件和帧率。" + str(error)[:180]) from error

    @app.get("/api/story/drama/routes")
    def card_routes():
        return dict(wsmedia=story_workshop.available())

    @app.post("/api/story/drama/import")
    async def import_references(request: Request, project: str, episode: EpisodeName,
                                kind: Category, revision: int, fingerprint: str,
                                purpose: Literal["library", "materials", "guide", "style", "pack", "wall"] = "library", card: str = "",
                                production: Literal["drama", "ad"] = "drama"):
        local_review(request)
        return await story_upload.upload(workspace(project), request, episode, kind, revision, fingerprint,
                                         purpose=purpose, card_id=card, production=production)

    @app.get("/api/story/drama")
    def get_drama(project: str, episode: str = ""):
        store = workspace(project).store
        with store.lock:
            store.reload()
            if store.external_error:
                raise HTTPException(409, "工程正在更新，请稍后重试。")
            doc = store.document
            result = dict(revision=store.revision, fingerprint=store.digest(), episodes=drama.index(doc))
        if episode:
            try:
                result["episode"] = script_info(doc, episode)
            except ValueError as error:
                raise HTTPException(404, str(error)) from error
        return result

    @app.post("/api/story/drama")
    def change_drama(request: Request, project: str, body: ScriptChange):
        local_review(request)
        store = workspace(project).store
        try:
            edits = []
            for edit in body.edits:
                if edit.get("op") not in drama.COMMANDS or "episode" in edit:
                    raise ValueError("只可编辑本集的剧本、资料或镜头组")
                edits.append(dict(edit, episode=body.episode))
            with store.lock:
                store._check(body.revision)
                if store.digest() != body.fingerprint:
                    raise Conflict("工程版本变化")
                base, copies = store.document, {}
                if body.production == "ad" and not any(e["name"] == body.episode and e.get("ad") for e in base.get("drama", [])):
                    edits.insert(0, dict(op="storyAd", episode=body.episode))
                if body.production == "drama" and any(e.get("ad") and e["name"] == body.episode for e in base.get("drama", [])):
                    raise ValueError("已有同名广告片，请换一个剧集名")
                if any("fromReference" in edit for edit in edits):
                    from .story_provenance import Sources, adopt
                    base, copies = adopt(Sources(catalog(), project), base, store.path.parent, edits, body.episode)
                updated, ops, _, _ = compile_edits(base, edits)
                if copies:
                    ops.insert(0, dict(op="add", path="/assets", value=base["assets"]))
                row = next(s for s in drama.index(updated) if s["name"] == body.episode)
                result = dict(dryRun=body.dryRun, changed=bool(ops), summary=row)
                if any(edit["op"] == "storyPublish" for edit in edits):
                    result["plan"] = drama.preview(drama.detail(updated, body.episode, include_disabled=True))
                if ops and not body.dryRun:
                    if copies:
                        from .story_library import copy_results
                        copy_results(copies)
                    store.edit(ops, body.revision)
                result["revision"] = store.revision
                return result
        except Conflict as error:
            raise HTTPException(409, "本集或工程版本已更新，请先核对最新内容。") from error
        except (ValueError, TypeError, KeyError) as error:
            raise HTTPException(422, str(error).replace("第 1 项剪辑失败 ", "")[:450]) from error

    def dispatch(store, project, body, make_note=request_context):
        cli = body.draw is not None and body.draw.permission == codex_images.PERMISSION
        if cli:
            exe = app.state.image_batches.check()
        path, item = review_rounds.reserve(store, tasks, project, body, motion=True,
                                           make_note=make_note, local_images=cli)
        if cli:
            app.state.image_batches.start(store, path, project, item, exe)
            return {"queued": True, "receipt": item.id, "route": "codex", "folder": item.motion["draw"][0]["kind"]}
        return review_rounds.queue_receipt(path, project, item, tasks, bridge())

    @app.post("/api/story/drama/request")
    def send_drama_request(request: Request, project: str, body: ScriptRequest):
        local_review(request)
        return dispatch(workspace(project).store, project, body)

    @app.post("/api/agent/story-images")
    def generate_story_cards(request: Request, project: str, body: AgentImages):
        if (not request.client or request.client.host not in ("127.0.0.1", "::1")
                or request.url.hostname not in ("localhost", "127.0.0.1", "::1")
                or "origin" in request.headers or "sec-fetch-site" in request.headers
                or request.headers.get("content-type") != "application/json"
                or request.headers.get("x-wsmotion-agent") != "storyGenerate"):
            raise HTTPException(403, "请从本机 Agent 或 Studio 资料卡发起。")
        if not body.dryRun and not (body.requestId and body.previewId and body.permission == codex_images.PERMISSION):
            raise HTTPException(422, "需要用户明确要求生图，并传入试算的请求号和版本。")
        store = workspace(project).store
        intent = ScriptRequest(revision=body.revision, fingerprint=body.fingerprint, episode=body.episode,
            requestId=body.requestId or uuid4().hex, stage="materials",
            destination=review_thread.tag(review_thread.bound_thread(tasks, project)),
            text=f"按对话要求生成 {len(body.cards)} 张候选，保留原图。\n{body.note}".strip(),
            draw=DrawConsent(cards=body.cards, permission=codex_images.PERMISSION, note=body.note))

        def preview_id(context):
            return drama.digest([project, body.episode, body.revision, body.fingerprint,
                                 context["drawing"], context["draw"]])

        def verified(store, key, current, now):
            notes, context = request_context(store, key, current, now)
            if preview_id(context) != body.previewId:
                raise HTTPException(409, "生图要求、模板或参考有变化，请重新试算。")
            return notes, context

        if not body.dryRun:
            return dict(dryRun=False, **dispatch(store, project, intent, verified))
        with store.lock:
            store.reload()
            if store.external_error or body.fingerprint != store.digest():
                raise HTTPException(409, "工程已变化，请重新核对。")
            _, context = request_context(store, project, intent, datetime.now(timezone.utc))
        rows = [dict(card=t["card"], name=t["name"], kind=t["kind"], ratio=t["ratio"],
                     references=len(t["inputs"])) for t in context["draw"]]
        enabled = bool(codex_images.authorization())
        return dict(dryRun=True, queued=False, route="codex", total=len(rows), jobs=rows, folder=rows[0]["kind"],
                    imageBatchEnabled=enabled, **({} if enabled else {"notice":codex_images.DISABLED}),
                    parallel=min(len(rows), app.state.image_batches.capacity) if enabled else 0,
                    requestId=intent.requestId, previewId=preview_id(context))

    @app.post("/api/story/drama/docx")
    async def read_drama_docx(request: Request):
        local_review(request)
        data = bytearray()
        async for chunk in request.stream():
            if len(data)+len(chunk) > 24*1024**2:
                raise HTTPException(413, "文档过大，请仅复制所需正文。")
            data.extend(chunk)
        try:
            return {"text": docx_text(data)}
        except (KeyError, ValueError, OSError, RuntimeError, BadZipFile, ParseError, DefusedXmlException) as error:
            raise HTTPException(422, "未读取到可用的 Word 正文，请检查文件或直接粘贴。") from error
