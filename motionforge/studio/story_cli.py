"""Local Studio image batches. One shared pool for folders and storyboard shots."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
from threading import Event, Lock

from fastapi import HTTPException

from motionforge.io import atomic_json
from motionforge.schema.project import resolve_asset
from . import codex_images as cli, review, story_draw, story_episode, story_library, story_materials, story_workshop
from .cut_edits import compile_edits
from .story_provenance import fingerprint

log = logging.getLogger(__name__)


def shot_input(doc, root, ident):
    """A shot request is pinned to an actual take and, if requested, the exact selected source."""
    from .story_images import shot_brief
    matches = [(s, t) for s in doc.get("story", []) for t in s.get("takes", []) if t.get("taskId") == ident]
    if len(matches) != 1 or matches[0][1].get("assetId") or matches[0][1].get("status") != "pending":
        raise ValueError("镜头已移除或不再等待生成。")
    shot, take = matches[0]
    inputs = []
    for ref in take.get("refs", []):
        asset = doc["assets"][ref["assetId"]]
        if asset["type"] not in ("image", "video"):
            raise ValueError("请用图片或已采用的视频作为画面参考。")
        if shot.get("episode") and ref["assetId"] in story_materials.disabled_assets(doc,shot["episode"]):
            raise ValueError("原参考已停用。")
        path = resolve_asset(root, asset["src"])
        if not path.is_file():
            raise ValueError("参考文件缺失。")
        inputs.append((path, asset["type"], fingerprint(path)))
    signature = story_episode.digest([shot["id"], shot_brief(shot), take, shot.get("selected") if inputs else None,
                                      [v[2] for v in inputs]])
    return signature, take, inputs


def _source(doc, root, info, ident, folder, *, validate=False):
    if "draw" in info:
        task = next(t for t in info["draw"] if t["taskId"] == ident)
        ep = story_episode.find_episode(doc, info["episode"])
        card = next((c for c in ep["materials"] if c["id"] == task["card"] and not c.get("disabled")), None)
        if not card:
            raise ValueError("角色或素材已移除。")
        if any(c["taskId"] == ident for c in card.get("candidates", [])):
            raise ValueError("已回填的结果不会重复生成。")
        story_materials.check_task(doc, info["episode"], card, task, root)
        refs = story_workshop.resolve_inputs(doc, root, task["inputs"])
        prompt = story_draw.prompt(card, refs, task["ratio"], info["drawing"]["note"])
        return prompt, task["ratio"], [Path(v["path"]) for v in refs]
    signature, take, refs = shot_input(doc, root, ident)
    if signature != info["sources"][ident]:
        raise ValueError("本镜要求或参考已变更。")
    images = []
    for idx, (path, kind, _) in enumerate(refs):
        if kind == "video" and not validate:
            from .source_library import frame
            stat = path.stat()
            still = folder / f"reference-{idx}.jpg"
            still.write_bytes(frame(path, kind, (stat.st_mtime_ns, stat.st_size), 0, False))
            path = still
        images.append(path)
    return take["prompt"], take["ratio"], images


@dataclass
class _Batch:
    store: object
    sheet: Path
    project: str
    receipt: str
    info: dict
    remaining: int
    stop: Event = field(default_factory=Event)
    issues: dict = field(default_factory=dict)
    running: set = field(default_factory=set)
    finished: int = 0
    reason: str = "已停止排队"


def _record(batch):
    with review.writer_lock(batch.sheet):
        sheet = review.read_sheet(batch.sheet, batch.project)
        item = next((r for r in sheet.rounds if r.id == batch.receipt), None)
        if not item or item.state != "queued":
            return
        item.motion["imageIssues"] = batch.issues
        total = len(batch.issues) + batch.finished + batch.remaining
        item.reply = f"Codex CLI · {batch.finished}/{total} 张已返回"
        if batch.issues:
            item.reply += " · " + next(iter(batch.issues.values()))
        if not batch.remaining:
            item.state = "received" if batch.finished else "failed"
        sheet.revision += 1
        atomic_json(batch.sheet, sheet.model_dump())


def _attach(batch, ident, folder, image):
    store = batch.store
    root = store.path.parent
    with store.lock:
        store._check(None)
        _source(store.document, root, batch.info, ident, folder, validate=True)
        docs, ops, copies, _ = story_library.prepare(
            store.document, root, [dict(taskId=ident, file=str(image))],
            materials=batch.info if "draw" in batch.info else None)
        if not ops:
            raise ValueError("已归档")
        revision = store.revision
        story_library.copy_results(copies)
        store.edit(ops, revision)
        if store.digest() != review.fingerprint(docs):
            raise ValueError("归档后工程有更新，请核对。")


def _mark_failed(batch, ident, reason):
    if "draw" in batch.info:
        return
    store = batch.store
    with store.lock:
        store._check(None)
        for shot in store.document.get("story", []):
            for take in shot.get("takes", []):
                if take.get("taskId") != ident or take.get("assetId") or take.get("status") != "pending":
                    continue
                _, ops, _, _ = compile_edits(store.document, [dict(op="storyTake", shot=shot["id"],
                    take=dict(id=take["id"],status="failed",error=reason))])
                store.edit(ops, store.revision)
                return


class ImageBatches:
    def __init__(self):
        self.capacity = cli.PARALLEL
        self.pool = ThreadPoolExecutor(max_workers=self.capacity, thread_name_prefix="studio-image")
        self.active = {}
        self.lock = Lock()
        self.shutdown = Event()

    def check(self):
        if self.shutdown.is_set():
            raise HTTPException(503, "Studio 正在关闭，请稍后再试。")
        try:
            return cli.preflight()
        except cli.ImageError as exc:
            raise HTTPException(503, str(exc)) from exc

    def progress(self, project):
        with self.lock:
            return {key: dict(running=sorted(batch.running),
                              waiting=0 if batch.stop.is_set() else batch.remaining-len(batch.running))
                    for key, batch in self.active.items() if batch.project == project}

    def start(self, store, path, project, item, exe):
        info = item.motion
        ids = [t["taskId"] for t in info["draw"]] if "draw" in info else info["taskIds"]
        if (item.state != "queued" or info.get("project") != project or
                info["drawing"].get("permission") != cli.PERMISSION or
                not 2 <= len(ids) <= 128 or len(ids) != len(set(ids)) or
                not all(re.fullmatch(r"(?:card|img)-[a-f0-9]{32}-\d+", key) for key in ids)):
            raise HTTPException(422, "请核对 Codex CLI 生图批次。")
        batch = _Batch(store, path, project, item.id, info, len(ids))
        directory = store.path.parent.parent / "02-work" / "codex-images" / item.id
        with self.lock:
            if item.id in self.active:
                raise HTTPException(409, "这批已在队列中。")
            if self.shutdown.is_set():
                batch.issues = {k: "Studio 正在关闭，未提交。" for k in ids}
                batch.remaining = 0
                _record(batch)
                raise HTTPException(503, "Studio 正在关闭。")
            try:
                if directory.resolve() != directory:
                    raise ValueError("输出目录异常")
                directory.mkdir(parents=True, exist_ok=False)
            except (OSError, ValueError) as exc:
                batch.issues = {k: "请检查本批次的归档目录。" for k in ids}
                batch.remaining = 0
                _record(batch)
                raise HTTPException(409, "无法建立独立的生图目录，未提交。") from exc
            self.active[item.id] = batch
            for ident in ids:
                self.pool.submit(self._run, batch, ident, exe, directory / ident)

    def _run(self, batch, ident, exe, folder):
        store = batch.store
        issue = ""
        image = None
        try:
            if batch.stop.is_set() or self.shutdown.is_set():
                issue = batch.reason
                return
            if folder.resolve() != folder:
                raise ValueError("输出目录异常")
            folder.mkdir(exist_ok=False)
            with store.lock:
                store._check(None)
                params = _source(store.document, store.path.parent, batch.info, ident, folder)
            with self.lock:
                if batch.stop.is_set() or self.shutdown.is_set():
                    issue = batch.reason
                    return
                batch.running.add(ident)
            image = cli.run(exe, *params, folder, self.shutdown)
            _attach(batch, ident, folder, image)
        except cli.ImageError as exc:
            issue = str(exc)
            # A quota or login error should not start dozens of further threads.
            batch.reason = "同批 CLI 异常，尚未启动"
            batch.stop.set()
        except (ValueError, KeyError, OSError, StopIteration):
            issue = "参考或卡片有变化，已保留输出" if image else "请核对要求、参考和工程版本"
        except Exception:
            log.exception("Image worker failed for %s", ident)
            issue = "生成或归档中断，请核对本轮记录"
            batch.stop.set()
        finally:
            if issue:
                try:
                    _mark_failed(batch, ident, issue)
                except (KeyError, ValueError, OSError):
                    log.warning("Take changed while closing %s", ident)
            with self.lock:
                batch.running.discard(ident)
                if issue:
                    batch.issues[ident] = issue
                else:
                    batch.finished += 1
                batch.remaining -= 1
                if not batch.remaining:
                    self.active.pop(batch.receipt, None)
                try:
                    _record(batch)
                except (ValueError, OSError, HTTPException):
                    log.exception("Could not persist image progress for %s", ident)

    def stop(self, path, project, key):
        with self.lock:
            batch = self.active.get(key)
            if batch and (batch.project, batch.sheet) == (project, path):
                batch.stop.set()
                return dict(stopping=True, finished=batch.finished)
        # An abrupt shutdown can leave a durable receipt but no worker. Explicitly release it.
        with review.writer_lock(path):
            sheet = review.read_sheet(path, project)
            item = next((r for r in sheet.rounds if r.id == key), None)
            if not item or ((item.motion or {}).get("drawing") or {}).get("permission") != cli.PERMISSION:
                raise HTTPException(404, "没有找到这批 Codex CLI 任务。")
            if item.state == "queued":
                item.state, item.reply = "failed", "队列已中断，请核对已完成的图片。"
                sheet.revision += 1
                atomic_json(path, sheet.model_dump())
        return dict(stopping=False)

    def close(self):
        self.shutdown.set()
        with self.lock:
            for batch in self.active.values():
                batch.reason = "Studio 已关闭，请核对本轮结果"
                batch.stop.set()
        self.pool.shutdown(wait=True)
