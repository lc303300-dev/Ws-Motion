"""On-demand accounting for local task data. Never open media or follow links."""
from collections import Counter
import os
import shutil
import stat


def _group(parts):
    top, *rest = parts
    if top == ".motionforge":
        return "wsMJ" if rest[:1] == ["wsmj"] else "localState"
    if top.startswith("_deleting-"):
        return "interruptedDeletion"
    if top == "_trash":
        return "trash"
    if top.startswith("_"):
        return top if top in {"_archive", "_cache"} else "otherTaskData"
    if rest[:2] == ["project", ".cache"]:
        return "previewProxies" if rest[2:3] == ["proxy"] else "projectCache"
    if rest[:1] == ["02-work"]:
        return "blenderWork" if rest[1:2] == ["blender"] else "work"
    if rest[:1] == ["04-deliver"]:
        return "deliveries"
    return "projectsAndSources"


def usage(tasks):
    """Count shared files once in a separate bucket, independent of traversal order."""
    groups, folders = Counter(), Counter()
    shared = set()
    skipped = logical = 0

    def visit(path, parts):
        nonlocal skipped, logical
        try:
            # On Windows DirEntry.stat lacks the hard-link count and file ID.
            info = os.lstat(path)
            if (stat.S_ISLNK(info.st_mode) or
                    getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                skipped += 1
            elif stat.S_ISDIR(info.st_mode):
                with os.scandir(path) as items:
                    for entry in items:
                        visit(entry.path, (*parts, entry.name))
            elif stat.S_ISREG(info.st_mode):
                logical += info.st_size
                if info.st_nlink > 1 and info.st_ino:
                    key = info.st_dev, info.st_ino
                    if key in shared:
                        return
                    shared.add(key)
                    groups["sharedFiles"] += info.st_size
                else:
                    groups[_group(parts)] += info.st_size
                    folders[parts[0]] += info.st_size
        except OSError:
            skipped += 1

    visit(tasks, ())
    local = tasks.parent / ".motionforge"
    if os.path.lexists(local):
        visit(local, (local.name,))
    return dict(freeBytes=shutil.disk_usage(tasks.parent).free, logicalBytes=logical,
                uniqueBytes=groups.total(), skipped=skipped, largestGroups=dict(groups.most_common(6)),
                largestFolders=dict(folders.most_common(5)), groups=dict(groups.most_common()))
