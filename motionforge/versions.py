"""Named edits share their task's asset root but own their spec and delivery files."""

import json
import os
import re
import tempfile
from pathlib import Path

from motionforge.io import atomic_json, project_delivery_directory
from motionforge.schema import Project, read_spec


# Repository acceptance inputs listed in TASKS.md. Match task IDs only, never
# titles or content, so independent production copies remain editable.
REGRESSION_TASKS = frozenset({"golden", "20261204-0745-handoff"})


def regression_fixture_id(path: Path, tasks: Path) -> str | None:
    """Check active and archived paths as well as linked aliases."""
    root = tasks.resolve()
    for candidate in (path.absolute(), path.resolve()):
        if not candidate.is_relative_to(root):
            continue
        parts = candidate.relative_to(root).parts
        index = 2 if parts and parts[0].casefold() == "_archive" else 0
        if len(parts) > index and parts[index].casefold() in REGRESSION_TASKS:
            return parts[index].casefold()
    return None


def task_projects(tasks):
    candidates = list(tasks.glob("*/project/spec.json"))
    candidates.extend(tasks.glob("_archive/*/*/project/spec.json"))
    projects = {}
    for path in candidates:
        task = path.parent.parent.relative_to(tasks)
        if (len(task.parts) == 1 and task.name.startswith("_")) or regression_fixture_id(path, tasks):
            continue
        resolved = path.resolve()
        if resolved.is_relative_to(tasks) and resolved.is_file():
            projects[task.as_posix()] = resolved
    return projects


def split_key(key):
    base, _, name = key.partition("/versions/")
    return base, name


def version_key(base, name):
    return f"{base}/versions/{name}" if name else base


def valid_name(name):
    return (0 < len(name) <= 48 and name == name.strip() and not name.endswith(".")
            and not re.search(r'[\\/:*?"<>|\x00-\x1f]', name) and name != "主版本")


def version_name(path):
    match = re.fullmatch(r"spec\.v-(.+)\.json", path.name)
    return match[1] if match and valid_name(match[1]) else ""


def versions(main):
    yield "", main
    if main.name != "spec.json":
        return
    for path in sorted(main.parent.glob("spec.v-*.json")):
        name = version_name(path)
        if name and path.is_file() and path.resolve() == path:
            yield name, path


def version_entries(base, main):
    entries = []
    for name, path in versions(main):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = None
        entries.append({"id": version_key(base, name), "name": name or "主版本",
                        "path": str(path), "mtime": mtime})
    return entries


def create_version(source, name, *, document=None):
    if not valid_name(name):
        raise ValueError("请输入 1 到 48 个字符的版本名，不能使用主版本、路径符号或结尾的句点。")
    if source.name != "spec.json" and not version_name(source):
        raise ValueError("请选择任务内的主版本或已有版本。")
    main = source.with_name("spec.json")
    if not main.is_file() or main.resolve() != main:
        raise ValueError("找不到主版本。")
    if any(existing.casefold() == name.casefold() for existing, _ in versions(main)):
        raise FileExistsError("已有同名版本，请换一个名称。")
    data = read_spec(source) if document is None else document
    Project.model_validate(data)
    target = source.with_name(f"spec.v-{name}.json")
    # Publish a complete, independent file without ever replacing a competing write.
    fd, file = tempfile.mkstemp(dir=source.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        os.link(file, target)
    finally:
        Path(file).unlink(missing_ok=True)
    return target


def delivery_for(spec):
    root = project_delivery_directory(spec.parent)
    name = version_name(spec)
    return root / "versions" / f"v-{name}" if name else root


def library_roots(tasks, paths, *, titles=None, labels=None):
    """Only explicit task relationships group legacy projects. No guessing from titles."""
    def metadata(file):
        try:
            data = json.loads(file.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    overrides = metadata(tasks / "project-groups.json")
    if labels is not None and isinstance(overrides.get("labels"), dict):
        labels.update({key: value for key, value in overrides["labels"].items() if isinstance(value, str)})
    parents = {}
    for key, spec in paths.items():
        info = metadata(spec.parent.parent / "task.json")
        if titles is not None and isinstance(info.get("title"), str) and info["title"].strip():
            titles[key] = info["title"]
        source = overrides.get(key, info.get("sourceTask"))
        if isinstance(source, str) and source in paths:
            parents[key] = source
    roots = {}
    for key in paths:
        seen = set()
        parent = key
        while parent in parents and parent not in seen:
            seen.add(parent)
            parent = parents[parent]
        roots[key] = key if parent in seen else parent
    return roots


class Library:
    """Small index of task metadata. Specs and media stay unloaded until selected."""

    def __init__(self, tasks, paths):
        self.paths = paths
        self.titles = {}
        self.labels = {}
        self.roots = library_roots(tasks, paths, titles=self.titles, labels=self.labels)
        self.groups = {}
        self.trashed = set()
        self.trash_errors = set()
        ordered = sorted(paths, key=lambda key: (not key.startswith("_archive/"), Path(key).name[:8].isdigit(), key),
                         reverse=True)
        for key in ordered:
            self.groups.setdefault(self.roots[key], []).append(key)
            file = self.trash_file(key)
            if not file.is_file():
                continue
            try:
                names = json.loads(file.read_text(encoding="utf-8"))
                if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
                    raise ValueError("Invalid version list")
            except (OSError, ValueError):
                self.trash_errors.add(key)
                continue
            for name in names:
                if valid_name(name) or (not name and key != self.roots[key]):
                    self.trashed.add(version_key(key, name))

    def trash_file(self, base):
        return self.paths[base].parent / ".deleted-versions.json"

    def set_deleted(self, key, deleted):
        base, _ = split_key(key)
        if key == self.roots[base]:
            raise ValueError("主版本不能删除。")
        if base in self.trash_errors:
            raise ValueError("无法读取此任务的已删除版本记录，请先检查 .deleted-versions.json。")
        updated = self.trashed | {key} if deleted else self.trashed - {key}
        names = sorted(split_key(k)[1] for k in updated if split_key(k)[0] == base)
        atomic_json(self.trash_file(base), names)
        self.trashed = updated

    def title(self, key):
        if key not in self.titles:
            try:
                title = read_spec(self.paths[key])["meta"]["title"]
            except (OSError, ValueError, KeyError, TypeError):
                title = None
            self.titles[key] = title or Path(key).name
        return self.titles[key]

    def label(self, key):
        if self.roots.get(key, key) == key:
            return "主版本"
        return self.labels.get(key) or self.title(key)

    def check_name(self, key, name):
        if any(item["name"].casefold() == name.casefold() for item in self.entries(key)):
            raise FileExistsError("本项目已有同名版本，请换一个名称。")
        if any(item["name"].casefold() == name.casefold() for item in self.entries(key, deleted=True)):
            raise FileExistsError("同名版本在「已删除」中，请恢复它或换一个名称。")

    def entries(self, key, *, deleted=False):
        root = self.roots[key]
        result = []
        for base in self.groups[root]:
            for entry in version_entries(base, self.paths[base]):
                if (entry["id"] in self.trashed) != deleted:
                    continue
                if base != root and entry["id"] == base:
                    entry["name"] = self.label(base)
                entry.update(taskId=base, archived=base.startswith("_archive/"), canDelete=entry["id"] != root)
                result.append(entry)
        return result
