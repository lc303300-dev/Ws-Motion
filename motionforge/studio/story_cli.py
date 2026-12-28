"""Local Studio image batches. One shared pool for folders and storyboard shots."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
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
    waiting: set
    authorization: str | None = None
    stop: Event = field(default_factory=Event)
    issues: dict = field(default_factory=dict)
    running: set = field(default_factory=set)
    finished: int = 0
    reason: str = "已停止排队"
    owner: ExitStack = field(default_factory=ExitStack)
    writer: Lock = field(default_factory=Lock)


def _tasks(item, project):
    info = item.motion or {}
    draw = info.get("draw")
    prefix = "card" if draw else "img"
    ids = [row["taskId"] for row in draw] if draw else info.get("taskIds", [])
    if (info.get("project") != project or not item.notes
            or info.get("kind") != ("drama" if draw else "storyImages")
            or (info.get("drawing") or {}).get("permission") != cli.PERMISSION
            or not re.fullmatch(r"[a-f0-9]{32}", item.id)
            or not re.fullmatch(r"[a-f0-9]{32}", item.notes[0].id)
            or not 2 <= len(ids) <= 128 or len(ids) != len(set(ids))
            or not all(re.fullmatch(rf"{prefix}-{item.notes[0].id}-\d+", key) for key in ids)):
        raise HTTPException(422, "请核对 Codex CLI 生图批次。")
    return ids


def _output_dir(batch):
    directory = batch.store.path.parent.parent / "02-work" / "codex-images" / batch.receipt
    if directory.resolve() != directory or (directory / "queue.lock").resolve() != directory / "queue.lock":
        raise ValueError("输出目录异常")
    return directory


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


def _mark_failed(batch, failures):
    if "draw" in batch.info:
        return
    store = batch.store
    with store.lock:
        store._check(None)
        edits = []
        for shot in store.document.get("story", []):
            for take in shot.get("takes", []):
                ident = take.get("taskId")
                if (ident not in failures or take.get("assetId") or take.get("status") != "pending"
                        or take.get("originProject", batch.project) != batch.project):
                    continue
                edits.append(dict(op="storyTake", shot=shot["id"],
                                  take=dict(id=take["id"], status="failed", error=failures[ident])))
        if edits:
            _, ops, _, _ = compile_edits(store.document, edits)
            store.edit(ops, store.revision)


def _attached(store, info):
    if "draw" in info:
        try:
            episode = story_episode.find_episode(store.document, info["episode"])
        except ValueError:
            return set()
        return {row["taskId"] for card in episode["materials"] for row in card.get("candidates", [])
                if row.get("assetId")}
    return {take.get("taskId") for shot in store.document.get("story", []) for take in shot.get("takes", [])
            if take.get("assetId") and take.get("originProject", info["project"]) == info["project"]}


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
            cli.require_access()
            return cli.preflight()
        except cli.ImageError as exc:
            raise HTTPException(403 if exc.status == "未启用" else 503, str(exc)) from exc

    def disable(self):
        """Stop pending slots, preserving results from already launched workers."""
        with self.lock:
            current = cli.authorization()
            revoked = [b for b in self.active.values() if not current or b.authorization != current]
        for batch in revoked:
            self._finish(batch, stop="Codex CLI 已关闭，未启动余下图片")

    def progress(self, project):
        with self.lock:
            return {key: dict(running=sorted(batch.running),
                              waiting=len(batch.waiting))
                    for key, batch in self.active.items() if batch.project == project}

    def start(self, store, path, project, item, exe):
        ids = _tasks(item, project)
        batch = _Batch(store, path, project, item.id, item.motion, len(ids), set(ids), exe.authorization)
        try:
            with self.lock:
                if item.state != "queued" or item.id in self.active:
                    raise HTTPException(409, "这批已在队列中或已结束。")
                if self.shutdown.is_set():
                    raise RuntimeError("Studio 正在关闭。")
                with review.writer_lock(path):
                    sheet = review.read_sheet(path, project)
                    if not any(row.id == item.id and row.state == "queued" for row in sheet.rounds):
                        raise HTTPException(409, "这批任务已结束。")
                    directory = _output_dir(batch)
                    directory.mkdir(parents=True, exist_ok=False)
                    batch.owner.enter_context(review.writer_lock(directory / "queue", wait=False))
                self.active[item.id] = batch
                for ident in ids:
                    self.pool.submit(self._run, batch, ident, exe, directory / ident)
        except (OSError, ValueError, RuntimeError) as exc:
            shutting_down = self.shutdown.is_set()
            issue = "Studio 正在关闭，未提交。" if shutting_down else "请检查本批次的归档目录。"
            self._finish(batch, stop=issue)
            raise HTTPException(503 if shutting_down else 409, issue) from exc
    def _run(self, batch, ident, exe, folder):
        if batch.stop.is_set():
            return  # The stop operation has already claimed the entire waiting list.
        store = batch.store
        issue = ""
        stop = ""
        image = None
        try:
            if batch.stop.is_set() or self.shutdown.is_set():
                issue = batch.reason
                return
            if folder.resolve() != folder:
                raise ValueError("输出目录异常")
            folder.mkdir(exist_ok=False)
            with store.lock:
                if batch.stop.is_set():
                    return
                store._check(None)
                params = _source(store.document, store.path.parent, batch.info, ident, folder)
            with self.lock:
                if batch.stop.is_set() or self.shutdown.is_set():
                    issue = batch.reason
                    return
                cli.require_access(exe.authorization)
                batch.waiting.remove(ident)
                batch.running.add(ident)
            image = cli.run(exe, *params, folder, self.shutdown)
            _attach(batch, ident, folder, image)
        except cli.ImageError as exc:
            issue = str(exc)
            # A quota or login error should not start dozens of further threads.
            stop = "同批 CLI 异常，尚未启动"
        except (ValueError, KeyError, OSError, StopIteration):
            issue = "参考或卡片有变化，已保留输出" if image else "请核对要求、参考和工程版本"
        except Exception:
            log.exception("Image worker failed for %s", ident)
            issue = "生成或归档中断，请核对本轮记录"
            stop = "生成中断，未启动余下图片"
        finally:
            self._finish(batch, ident, issue, stop=stop)

    def _finish(self, batch, ident=None, issue="", *, stop=""):
        """Claim queued slots once. Revocation must not wait for a free CLI worker."""
        failures, returned = {}, 0
        with self.lock:
            if ident in batch.running or ident in batch.waiting:
                batch.waiting.discard(ident)
                batch.running.discard(ident)
                if issue:
                    failures[ident] = issue
                else:
                    returned = 1
            if stop and not batch.stop.is_set():
                batch.reason = stop
                batch.stop.set()
                failures.update(dict.fromkeys(sorted(batch.waiting), stop))
                batch.waiting.clear()
        if not failures and not returned:
            return
        # Keep project I/O outside the scheduler lock. One cancel is one
        # project edit and one receipt, even for a full 64-picture batch.
        if failures:
            try:
                _mark_failed(batch, failures)
            except (KeyError, ValueError, OSError):
                log.warning("Takes changed while closing %s", batch.receipt)
        # An unrelated batch must still be stoppable while a receipt waits
        # for another Studio writer. Only one writer advances each batch.
        with batch.writer:
            batch.issues.update(failures)
            batch.finished += returned
            batch.remaining -= len(failures) + returned
            try:
                _record(batch)
            except (ValueError, OSError, HTTPException):
                log.exception("Could not persist image progress for %s", batch.receipt)
            finally:
                if not batch.remaining:
                    batch.owner.close()
                    with self.lock:
                        self.active.pop(batch.receipt, None)

    def stop(self, path, project, key, store):
        with self.lock:
            batch = self.active.get(key)
        if batch and (batch.project, batch.sheet) == (project, path):
            self._finish(batch, stop="已停止排队")
            return dict(stopping=True, finished=batch.finished)
        # A missing local worker can also mean the queue is live on another
        # port. The OS releases this per-receipt lock even on an abrupt exit.
        with store.lock, review.writer_lock(path), ExitStack() as stack:
            sheet = review.read_sheet(path, project)
            item = next((r for r in sheet.rounds if r.id == key), None)
            if not item or ((item.motion or {}).get("drawing") or {}).get("permission") != cli.PERMISSION:
                raise HTTPException(404, "没有找到这批 Codex CLI 任务。")
            if item.state != "queued":
                return dict(stopping=False)
            ids = _tasks(item, project)
            batch = _Batch(store, path, project, key, item.motion, len(ids), set())
            try:
                directory = _output_dir(batch)
                if directory.is_dir():
                    stack.enter_context(review.writer_lock(directory / "queue", wait=False))
            except (ValueError, OSError) as exc:
                raise HTTPException(409, "队列仍在其他 Studio 中运行或目录不可用，未更改任务。") from exc
            try:
                store._check(None)
                done = _attached(store, item.motion).intersection(ids)
                issues = item.motion.get("imageIssues", {})
                failed = {i: issues.get(i) or "队列已中断，请核对本轮输出" for i in ids if i not in done}
                _mark_failed(batch, failed)
            except (KeyError, ValueError, OSError) as exc:
                raise HTTPException(409, "分镜已变化，未结束批次，请刷新后核对。") from exc
            item.motion["imageIssues"] = failed
            item.state = "received" if done else "failed"
            item.reply = f"队列已中断，已归档 {len(done)}/{len(ids)} 张，未重新生成。"
            sheet.revision += 1
            atomic_json(path, sheet.model_dump())
            return dict(stopping=False, finished=len(done), interrupted=len(failed))
    def close(self):
        self.shutdown.set()
        with self.lock:
            batches = list(self.active.values())
        for batch in batches:
            self._finish(batch, stop="Studio 已关闭，请核对本轮结果")
        self.pool.shutdown(wait=True)
