"""Explicit, user-initiated built-in image requests. No service credentials or external jobs."""
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field

from . import codex_images, review, review_rounds, review_thread, story
from .cut_edits import compile_edits
from .state import Conflict


class ImageRequest(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    fingerprint:str
    revision:int
    destination:str
    requestId:str=Field(pattern="^[a-f0-9]{32}$")
    shots:list[str]=Field(min_length=1,max_length=32)
    prompt:str=Field(max_length=3000)
    instructions:dict[str,str]=Field(default_factory=dict,max_length=32)
    reference:bool=True
    batch:str=Field(min_length=1,max_length=90)
    ratio:Literal["21:9","16:9","3:2","4:3","1:1","3:4","2:3","9:16"]
    count:int=Field(ge=1,le=4)
    purpose:Literal["picture","reference"]="reference"
    send:bool=False
    parallel:bool=False
    dryRun:bool=True


def shot_brief(shot):
    """Give each image worker the selected shot, even when the user supplied a shared brief."""
    parts = [f"单幅分镜画面「{shot['title']}」", shot.get("summary", "")]
    if shot.get("scene"):
        parts.append("场景 · " + shot["scene"])
    if shot.get("characters"):
        parts.append("人物 · " + "、".join(shot["characters"]))
    return "\n".join(filter(None, parts))


def build(doc,body):
    if (len(set(body.shots))!=len(body.shots) or len(body.shots)*body.count>64
            or set(body.instructions)-set(body.shots)):
        raise ValueError("请核对镜头，镜头不可重复，每批最多 64 张。")
    shots=story.board(doc)
    jobs=[]
    for shot_id in body.shots:
        shot=story.find(shots,shot_id)
        extra=body.instructions.get(shot_id,"").strip()
        prompt="\n".join(filter(None,(body.prompt.strip(),extra)))
        if not prompt or len(extra)>3000 or "\0" in prompt:
            raise ValueError("请填写统一要求或每镜要求，逐镜补充最多 3000 字。")
        if body.parallel:
            prompt = shot_brief(shot) + "\n本次画面要求\n" + prompt
        selected=next((v for v in shot["takes"] if shot["selected"] and v["id"]==shot["selected"]),None)
        for n in range(body.count):
            task=f"img-{body.requestId}-{len(jobs)+1}"
            refs=[dict(assetId=selected["assetId"],label="已采用画面")] if selected and body.reference else []
            jobs.append(dict(shot=shot_id,take=dict(id=task,taskId=task,purpose=body.purpose,
                             label=f"{body.batch} · {n+1}",prompt=prompt,ratio=body.ratio,refs=refs)))
    return dict(op="storyBatch",batch=body.batch,provider="Codex CLI" if body.parallel else "Agent 生图",jobs=jobs)


def submit(store,tasks,key,body,bridge,batches=None):
    if body.parallel:
        if not body.send or len(body.shots)*body.count < 2 or not batches:
            raise HTTPException(422, "Codex CLI 仅用于确认生成的多张图片。")
        if not body.dryRun:
            exe = batches.check()
    with store.lock:
        try:
            store._check(body.revision)
            if store.digest()!=body.fingerprint:
                raise Conflict("版本已变化")
            if body.send and not body.parallel and (
                    not body.destination or body.destination!=review_thread.tag(review_thread.bound_thread(tasks,key))):
                raise HTTPException(409,"请先核对目标对话。")
            if body.send:
                review.review_path(store.path,tasks,key)
            prefix=f"img-{body.requestId}-"
            if any(t.get("taskId","").startswith(prefix) for s in store.document.get("story",[])
                   for t in s.get("takes",[])):
                raise Conflict("批次已登记")
            command=build(store.document,body)
            for job in command["jobs"]:
                job["take"]["originProject"]=key
            updated,ops,_,_=compile_edits(store.document,[command])
            ids=[v["take"]["taskId"] for v in command["jobs"]]
            if body.parallel:
                from .story_cli import shot_input
                sources = {ident:shot_input(updated,store.path.parent,ident)[0] for ident in ids}
            answer=dict(requestId=body.requestId,taskIds=ids,dryRun=body.dryRun,queued=False)
            if body.dryRun:
                if body.parallel and not codex_images.authorization():
                    answer.update(imageBatchEnabled=False, warning=codex_images.DISABLED)
                return answer
            if not ops:
                raise Conflict("批次已登记")
            store.edit(ops,body.revision)
        except Conflict as error:
            raise HTTPException(409,"工程已变化，请查看制作台，勿重复提交。") from error
        except ValueError as error:
            raise HTTPException(422,str(error)) from error
        if not body.send:
            return answer
        def snapshot(store,key,request,now):
            meta=store.project.meta
            note=review.Note(id=request.requestId,frame=0,seconds=0,fps=meta.fps,
                duration=meta.duration,fingerprint=request.fingerprint,text=request.prompt.strip() or "使用各镜的独立画面要求",status="pending",
                createdAt=now.isoformat(),updatedAt=now.isoformat())
            context = dict(kind="storyImages",project=key,fingerprint=request.fingerprint,
                           name=request.batch,shots=request.shots,taskIds=ids,ratio=request.ratio,purpose=request.purpose)
            if request.parallel:
                context["drawing"]=dict(route="codex",permission=codex_images.PERMISSION,autoPick=False)
                context["sources"]=sources
            return [note],context
        try:
            path,item=review_rounds.reserve(store,tasks,key,body.model_copy(update={"fingerprint":store.digest()}),
                                           motion=True,make_note=snapshot,local_images=body.parallel)
        except HTTPException as error:
            return dict(answer,warning=f"批次已登记，未投递。{error.detail}")
    if body.parallel:
        batches.start(store,path,key,item,exe)
        return {**answer,"receipt":item.id,"queued":True,"route":"codex"}
    # The batch itself is already recorded. Retain its IDs even if delivery
    # failed, including the distinction between rejection and a lost receipt.
    result = review_rounds.deliver(path, key, item, tasks, bridge)
    return dict(answer, receipt=result.id, queued=result.state != "failed",
                deliveryUncertain=result.deliveryUncertain,
                warning=result.reply if result.state in {"failed", "queued"} else "")
