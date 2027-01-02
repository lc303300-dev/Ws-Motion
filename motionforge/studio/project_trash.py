"""Reversible, same-volume moves for a complete project and all its task folders."""

import gc
import os
from pathlib import Path
import re
import shutil
import stat
import time
from contextlib import suppress
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field

from motionforge.io import atomic_json, read_spec
from motionforge.versions import regression_fixture_id, task_projects


class TrashSelection(BaseModel):
    token: str = Field(pattern=r"^(?:old-)?[a-f0-9]{32}$")
    taskIds: list[str]


def _retry_readonly_unlink(func, path, exc_info):
    """Retry only ordinary, unshared Windows files in the confirmed deletion."""
    error = exc_info[1]
    if os.name != "nt" or func is not os.unlink or getattr(error, "winerror", None) != 5:
        raise error
    info = os.lstat(path)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not info.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY):
        raise error
    os.chmod(path, stat.S_IWRITE)
    try:
        func(path)
    except OSError:
        os.chmod(path, info.st_mode)
        raise


def _exact(root, path):
    if path == root or not path.is_relative_to(root) or path.resolve() != path or path.is_symlink():
        raise ValueError("任务目录不在指定位置，已停止操作")
    return path


def _folder(root, key):
    rel = Path(key)
    valid = len(rel.parts) == 1 or (len(rel.parts) == 3 and rel.parts[0] == "_archive")
    if (not valid or rel.anchor or rel.as_posix() != key or rel.name.startswith("_")
            or any(part in (".", "..") or "\\" in part or ":" in part for part in rel.parts)
            or regression_fixture_id(root / rel, root)):
        raise ValueError("无效的任务目录")
    return _exact(root, root / rel)


def _move_group(src, dest, keys):
    """Validate the whole group before the first move, roll back in reverse order."""
    pairs = [(_folder(src, key), _folder(dest, key)) for key in keys]
    for old, new in pairs:
        if not old.is_dir() or os.path.lexists(new):
            raise HTTPException(409, f"目录已变化或目标已存在，未覆盖文件：{new.name}")
    moved = []
    try:
        for old, new in pairs:
            new.parent.mkdir(parents=True, exist_ok=True)
            _exact(src, old)
            _exact(dest, new)
            if os.path.lexists(new):
                raise FileExistsError(new)
            old.rename(new)
            moved.append((old, new))
    except (OSError, ValueError) as error:
        failed = []
        for old, new in reversed(moved):
            try:
                _exact(src, old)
                _exact(dest, new)
                if os.path.lexists(old):
                    raise FileExistsError(old)
                new.rename(old)
            except (OSError, ValueError):
                failed.append(str(new))
        if failed:
            raise HTTPException(409, "部分目录仍在回收位置，请核对 " + "、".join(failed)) from error
        raise HTTPException(409, f"无法移动项目目录，未删除文件：{error}") from error


def _cleanup(folder, keys, legacy=False):
    """Remove only known, empty staging parents, never a remaining task."""
    data = folder if legacy else folder / "items"
    for key in keys:
        parent = (data / key).parent
        while parent != data and parent.is_relative_to(data):
            with suppress(OSError):
                parent.rmdir()
            parent = parent.parent
    with suppress(OSError):
        data.rmdir()
    if not legacy and not any(os.path.lexists(data / key) for key in keys):
        with suppress(OSError):
            (folder / "receipt.json").unlink(missing_ok=True)
            folder.rmdir()


class ProjectTrash:
    """Caller serializes catalog changes with the project lock."""

    def __init__(self, tasks):
        self.tasks = tasks.resolve()
        self.root = self.tasks / "_trash" / "projects"

    def put(self, title, keys):
        return self._stage(self.tasks, title, keys, time.time())

    def _stage(self, source, title, keys, deleted_at):
        token = uuid4().hex
        receipt = dict(token=token, title=title, taskIds=keys, deletedAt=deleted_at)
        try:
            folder = _exact(self.tasks, self.root / token)
            data = folder / "items"
            folder.mkdir(parents=True)
            try:
                data.mkdir()
                atomic_json(folder / "receipt.json", receipt)
                _move_group(source, data, keys)
            except Exception:
                _cleanup(folder, keys)
                raise
        except (ValueError, OSError) as error:
            raise HTTPException(409, f"无法移入回收站：{error}") from error
        return TrashSelection(token=token, taskIds=keys)

    def _entry(self, token):
        legacy = token.startswith("old-")
        if not re.fullmatch(r"(old-)?[0-9a-f]{32}", token):
            raise ValueError("查不到这条回收记录")
        path = self.tasks / ("_deleting-" + token[4:]) if legacy else self.root / token
        folder = _exact(self.tasks, path)
        if not folder.is_dir():
            raise ValueError("找不到回收目录")
        if legacy:
            # An older Studio could stop after moving the project but before
            # deleting all files. Never finish such a deletion automatically.
            data = folder
            keys = sorted(task_projects(folder))
            title, when = (keys[0] if keys else ""), folder.stat().st_mtime
        else:
            data = _exact(folder, folder / "items")
            receipt = _exact(folder, folder / "receipt.json")
            if receipt.stat().st_size > 1024**2:
                raise ValueError("回收记录异常")
            info = read_spec(receipt)
            if info["token"] != token:
                raise ValueError("回收记录不匹配")
            keys, title, when = info["taskIds"], info["title"], info["deletedAt"]
        if not isinstance(keys, list) or not keys or len(keys) != len(set(keys)) or not isinstance(title, str):
            raise ValueError("回收记录缺少项目资料")
        blocked = None
        count = 0
        for key in keys:
            source = _folder(data, key)
            target = _folder(self.tasks, key)
            if os.path.lexists(target):
                blocked = "原位置已存在同名目录，无法恢复"
            spec = _exact(source, source / "project" / "spec.json")
            if not spec.is_file():
                blocked = "缺少主版工程，无法完整恢复"
            else:
                count += 1 + sum(1 for f in spec.parent.glob("spec.v-*.json") if f.is_file())
        row = dict(token=token, taskIds=keys, deletedAt=float(when), title=title or keys[0],
                   versions=count, interrupted=legacy, blocked=blocked, canPurge=True)
        return folder, data, row

    def entries(self):
        rows = []
        names = [p.name for p in self.root.glob("*")] if self.root.resolve() == self.root else []
        names += ["old-" + p.name[10:] for p in self.tasks.glob("_deleting-*")]
        for token in names:
            with suppress(OSError, ValueError, TypeError, KeyError):
                rows.append(self._entry(token)[2])
        return sorted(rows, key=lambda row: row["deletedAt"], reverse=True)

    def restore(self, selection):
        folder, data, row = self._selected(selection)
        if row["blocked"]:
            raise HTTPException(409, row["blocked"])
        _move_group(data, self.tasks, row["taskIds"])
        _cleanup(folder, row["taskIds"], row["interrupted"])
        return row["taskIds"]

    def _selected(self, selection):
        try:
            folder, data, row = self._entry(selection.token)
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise HTTPException(409, "回收记录已变化，请刷新后核对") from error
        if row["taskIds"] != selection.taskIds:
            raise HTTPException(409, "项目目录列表已变化，请刷新后核对")
        return folder, data, row

    def purge(self, selection):
        folder, data, row = self._selected(selection)
        if row["interrupted"]:
            # Legacy discovery depends on spec.json. Give the confirmed folders
            # a receipt first so a failure after deleting the spec is retryable.
            staged = self._stage(data, row["title"], row["taskIds"], row["deletedAt"])
            _cleanup(folder, row["taskIds"], legacy=True)
            folder, data, row = self._selected(staged)
        # Permanently delete only the explicitly confirmed task folders. No
        # recursive deletion of the receipt folder or unrelated additions.
        for key in row["taskIds"]:
            for attempt in range(6):
                try:
                    path = _folder(data, key)
                    _exact(self.tasks, path)
                    if path.exists():
                        shutil.rmtree(path, onerror=_retry_readonly_unlink)
                    break
                except OSError as error:
                    if attempt == 5:
                        raise HTTPException(409, f"删除未完成，剩余文件仍在回收站：{error}") from error
                    time.sleep(.1)
                    gc.collect()
        _cleanup(folder, row["taskIds"])
