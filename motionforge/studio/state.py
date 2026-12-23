"""Revisioned JSON Patch, atomic persistence and undo/redo for the Studio."""

import copy
import json
import threading
from pathlib import Path

from motionforge.io import atomic_json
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


def owner(document, address):
    node = document
    for key in address[:-1]:
        node = node[position(node, key)]
    return node, address[-1]


def apply_patch(document: dict, operations: list):
    if len(operations) > 128:
        raise ValueError("at most 128 edits can be applied at once")
    result = copy.deepcopy(document)
    for operation in operations:
        if not isinstance(operation, dict):
            raise ValueError("each JSON Patch operation must be an object")
        kind = operation.get("op")
        path = pointer(operation.get("path"))
        if kind in {"copy", "move"}:
            source = pointer(operation.get("from"))
            if kind == "move" and len(path) > len(source) and path[:len(source)] == source:
                raise ValueError("cannot move a node inside itself")
            src, leaf = owner(result, source)
            index = position(src, leaf)
            value = src.pop(index) if kind == "move" else copy.deepcopy(src[index])
            kind = "add"
        elif kind in {"add", "replace", "test"}:
            if "value" not in operation:
                raise ValueError(f"JSON Patch {kind} requires a value")
            value = copy.deepcopy(operation["value"])
        elif kind != "remove":
            raise ValueError(f"unsupported JSON Patch operation: {kind}")
        target, leaf = owner(result, path)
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
        self.document = read_spec(path)
        self.project = Project.model_validate(self.document)
        self.revision = 0
        self.signature = self._signature()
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

    def _commit(self, updated, checked):
        atomic_json(self.path, updated)
        self.document, self.project = updated, checked
        self.signature = self._signature()
        self.revision += 1

    def _check(self, revision):
        self.reload()
        if self.external_error:
            raise Conflict("The project file changed outside Studio and is temporarily invalid.")
        if revision is not None and self.revision != revision:
            raise Conflict("The project has a newer revision. Refresh and retry the edit.")

    def edit(self, operations, revision=None):
        with self.lock:
            self._check(revision)
            updated = apply_patch(self.document, operations)
            checked = Project.model_validate(updated)
            if updated != self.document:
                previous = self.document
                self._commit(updated, checked)
                self.undo.append(previous)
                del self.undo[:-80]
                self.redo.clear()

    def restore(self, *, backwards, revision):
        with self.lock:
            self._check(revision)
            source, target = (self.undo, self.redo) if backwards else (self.redo, self.undo)
            if source:
                previous = self.document
                updated = source[-1]
                self._commit(updated, Project.model_validate(updated))
                source.pop()
                target.append(previous)

    def temporary(self, operations, revision):
        with self.lock:
            if revision is not None and self.revision != revision:
                raise Conflict("preview revision expired")
            return Project.model_validate(apply_patch(self.document, operations)), self.revision
