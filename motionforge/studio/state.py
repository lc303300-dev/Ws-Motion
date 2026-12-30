"""Revisioned JSON Patch, atomic persistence and undo/redo for the Studio."""

import copy
import threading
from pathlib import Path

from motionforge.io import atomic_json, writer_lock
from motionforge.schema import Project, read_spec


class Conflict(ValueError):
    pass


def pointer(value):
    if not isinstance(value, str) or not value.startswith("/"):
        raise ValueError("a JSON Patch path must start with /")
    return [key.replace("~1", "/").replace("~0", "~") for key in value[1:].split("/")]


def position(container, name, *, add=False):
    if isinstance(container, list):
        if name == "-" and add:
            return len(container)
        if not name.isascii() or not name.isdecimal() or (name != "0" and name.startswith("0")):
            raise ValueError("invalid JSON Patch list index")
        i = int(name)
        if i >= len(container) + int(add):
            raise ValueError("JSON Patch list index is outside the array")
        return i
    if not isinstance(container, dict):
        raise ValueError("JSON Patch path must point into an object or an array")
    if not add and name not in container:
        raise ValueError(f"JSON Patch property does not exist: {name}")
    return name


def owner(document, address, *, detach=False):
    node = document
    for key in address[:-1]:
        index = position(node, key)
        child = node[index]
        if detach and isinstance(child, (dict, list)):
            child = node[index] = child.copy()
        node = child
    return node, address[-1]


def apply_patch(document: dict, operations: list):
    """Public callers receive an independent, freely mutable document."""
    return _patch(document, operations, share=False)


def _patch(document, operations, *, share):
    """Store snapshots are read-only. Copy the branches written by each edit."""
    if not isinstance(operations, list):
        raise ValueError("JSON Patch operations must be an array")
    if len(operations) > 128:
        raise ValueError("at most 128 edits can be applied at once")
    result = document.copy() if share else copy.deepcopy(document)
    for operation in operations:
        if not isinstance(operation, dict):
            raise ValueError("each JSON Patch operation must be an object")
        kind = operation.get("op")
        path = pointer(operation.get("path"))
        if kind in {"copy", "move"}:
            source = pointer(operation.get("from"))
            if kind == "move" and len(path) > len(source) and path[:len(source)] == source:
                raise ValueError("cannot move a node inside itself")
            src, leaf = owner(result, source, detach=share and kind == "move")
            index = position(src, leaf)
            value = src.pop(index) if kind == "move" else copy.deepcopy(src[index])
            kind = "add"
        elif kind in {"add", "replace", "test"}:
            if "value" not in operation:
                raise ValueError(f"JSON Patch {kind} requires a value")
            value = copy.deepcopy(operation["value"])
        elif kind != "remove":
            raise ValueError(f"unsupported JSON Patch operation: {kind}")
        target, leaf = owner(result, path, detach=share and kind != "test")
        index = position(target, leaf, add=kind == "add")
        if kind == "remove":
            del target[index]
        elif kind == "test":
            if target[index] != value:
                raise Conflict("JSON Patch test failed")
        elif kind == "add" and isinstance(target, list):
            target.insert(index, value)
        else:
            target[index] = value
    return result


class ProjectStore:
    def __init__(self, path: Path):
        self.path = path.resolve(strict=True)
        self.lock = threading.RLock()
        self.signature = self._signature()
        self.document = read_spec(path)
        self.project = Project.model_validate(self.document)
        self.revision = 0
        self.last_receipt = None
        self.undo = []
        self.redo = []
        self.external_error = None

    def _signature(self):
        stat = self.path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino

    def reload(self):
        with self.lock:
            try:
                signature = self._signature()
                if signature == self.signature:
                    self.external_error = None
                    return False
                data = read_spec(self.path)
                project = Project.model_validate(data)
            except (ValueError, OSError) as error:
                self.external_error = str(error)
                return False
            self.external_error = None
            self.signature = signature
            if data == self.document:
                return False
            self.document, self.project = data, project
            self.revision += 1
            self.undo.clear()
            self.redo.clear()
            return True

    def snapshot(self):
        with self.lock:
            return self.project, self.revision

    def state(self):
        with self.lock:
            return self.document, self.project, self.revision, bool(self.undo), bool(self.redo), self.external_error

    def digest(self):
        from .review import fingerprint
        with self.lock:
            if getattr(self, "_digest_revision", None) != self.revision:
                self._digest = fingerprint(self.document)
                self._digest_revision = self.revision
            return self._digest

    def _commit(self, updated, checked, *, operation="edit", request_id=None, intent=None, guard=None):
        from . import native_log
        journal = self.path.parent.name == "project"
        if request_id is not None and not journal:
            raise Conflict("请求回执需要任务内的版本")
        with native_log.lock(self.path) if journal else writer_lock(self.path):
            if self._signature() != self.signature:
                raise Conflict("另一个窗口已更新工程，请核对变化")
            if guard:
                from .continuity import guard_digest
                scope, expected = guard
                if not scope or not expected or guard_digest(self.path, self.document, scope) != expected:
                    raise Conflict("决定或素材已变化，请重新试算")
            receipt = None
            if journal:
                receipt = native_log.prepare(self.path, self.document, updated, operation, request_id, intent)
            if updated != self.document:
                try:
                    atomic_json(self.path, updated)
                except OSError:
                    if receipt:
                        try:
                            if (self._signature() == self.signature and
                                    native_log.fingerprint(read_spec(self.path)) == receipt["before"]):
                                native_log.write_record(native_log.record_file(self.path, receipt["requestId"]),
                                                        dict(receipt, state="notApplied"))
                        except (OSError, ValueError):
                            pass  # Outcome unknown. Keep the durable pending receipt.
                    raise
                self.document, self.project = updated, checked
                self.signature = self._signature()
                self.revision += 1
            if receipt:
                try:
                    if native_log.fingerprint(read_spec(self.path)) == receipt["after"]:
                        receipt = native_log.finish(self.path, receipt)
                except (OSError, ValueError):
                    # The edit already happened. Never encourage another submission.
                    pass
                self.last_receipt = native_log.summary(receipt)

    def _check(self, revision):
        self.reload()
        if self.external_error:
            raise Conflict("The project file changed outside Studio and is temporarily invalid.")
        if revision is not None and self.revision != revision:
            raise Conflict("The project has a newer revision. Refresh and retry the edit.")

    def _validate(self, updated):
        # Only reuse layers when their *input dictionaries* are identical.
        # Reordering, insertions and edits still pass through schema validation.
        # The project validator always checks references and cycles globally.
        comps = updated.get("compositions")
        if not isinstance(comps, dict):
            return Project.model_validate(updated)
        prepared = comps.copy()
        for name, comp in comps.items():
            previous = self.document["compositions"].get(name)
            if previous is None or not isinstance(comp, dict):
                continue
            model = self.project.compositions[name]
            if previous is comp:
                prepared[name] = model
            elif isinstance(comp.get("layers"), list):
                before = previous["layers"]
                layers = [model.layers[i] if i < len(before) and before[i] is raw else raw
                          for i, raw in enumerate(comp["layers"])]
                prepared[name] = {**comp, "layers": layers}
        return Project.model_validate({**updated, "compositions": prepared})

    def edit(self, operations, revision=None, *, request_id=None, intent=None, operation="edit", guard=None):
        with self.lock:
            self._check(revision)
            updated = _patch(self.document, operations, share=True)
            checked = self._validate(updated)
            if updated != self.document:
                previous = self.document
                self._commit(updated, checked, operation=operation, request_id=request_id, intent=intent, guard=guard)
                self.undo.append(previous)
                del self.undo[:-80]
                self.redo.clear()
            elif request_id:
                self._commit(updated, checked, operation=operation, request_id=request_id, intent=intent, guard=guard)

    def restore(self, *, backwards, revision, request_id=None, intent=None):
        with self.lock:
            self._check(revision)
            source, target = (self.undo, self.redo) if backwards else (self.redo, self.undo)
            if source:
                previous = self.document
                updated = source[-1]
                self._commit(updated, self._validate(updated), operation="undo" if backwards else "redo",
                             request_id=request_id, intent=intent)
                source.pop()
                target.append(previous)

    def temporary(self, operations, revision):
        with self.lock:
            if revision is not None and self.revision != revision:
                raise Conflict("preview revision expired")
            updated = _patch(self.document, operations, share=True)
            return self._validate(updated), self.revision
