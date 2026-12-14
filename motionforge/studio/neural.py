"""Non-destructive neural video jobs. Applying a result uses Studio's normal patch/undo flow."""
from threading import Event, Lock, Thread
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import Field

from motionforge.export.neural import executable, process
from motionforge.schema.project import Model, NeuralSettings


class RequestNR(Model):
    layer: str
    revision: int
    time: float = Field(ge=0)
    mode: Literal["frame","clip","full"]
    settings: NeuralSettings


def install_neural(app, workspace):
    lock = Lock()
    jobs = {}

    def work(item, job, source_id, asset, layer, req):
        def progress(text):
            with lock:
                job["message"] = text
        try:
            data, file = process(item.root, source_id, asset, layer, req, job["stop"], progress)
            with lock:
                if job["stop"].is_set():
                    job.update(status="cancelled", message="已取消")
                else:
                    job.update(status="ready", message="已复用缓存" if data["cached"] else "验帧通过",
                               data=data, file=file)
        except Exception as error:
            with lock:
                job.update(status="cancelled" if job["stop"].is_set() else "failed",
                           message=str(error)[:900] or "神经渲染失败")

    @app.post("/api/neural")
    def submit(body: RequestNR, project: str | None = None):
        item = workspace(project)
        _, doc, rev, _, _, error = item.store.state()
        if rev != body.revision or error:
            raise HTTPException(409, "工程已更改，请刷新后再试")
        layer = next((l for l in doc.compositions["main"].layers if l.id == body.layer), None)
        if not layer or layer.type != "video":
            raise HTTPException(422, "请选择主时间轴的视频图层")
        try:
            executable()
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        asset = doc.assets[layer.assetId]
        source_id = asset.neural.sourceId if asset.neural else layer.assetId
        key = uuid4().hex
        with lock:
            if any(j["status"] == "running" for j in jobs.values()):
                raise HTTPException(409, "显卡正在处理另一个神经渲染任务，请稍后再试")
            while len(jobs) >= 64:
                jobs.pop(next(iter(jobs)))
            jobs[key] = job = dict(status="running", root=item.root, stop=Event(), message="准备渲染")
        Thread(target=work, args=(item,job,source_id,doc.assets[source_id],layer,body), daemon=True).start()
        return {"id": key}

    def get(key, project):
        root = workspace(project).root
        with lock:
            job = jobs.get(key)
            if not job or job["root"] != root:
                raise HTTPException(404, "找不到本工程的渲染任务")
            return job

    @app.get("/api/neural/{key}")
    def poll(key: str, project: str | None = None):
        job = get(key,project)
        with lock:
            return {k:job.get(k) for k in ("status","message","data")}

    @app.post("/api/neural/{key}/cancel")
    def cancel(key: str, project: str | None = None):
        job = get(key,project)
        job["stop"].set()
        return {"ok":True}

    @app.get("/api/neural/{key}/compare")
    def compare(key: str, project: str | None = None):
        job = get(key,project)
        if job["status"] != "ready" or not job["file"].is_file():
            raise HTTPException(404, "对比预览尚未就绪")
        return FileResponse(job["file"], media_type="video/mp4")
