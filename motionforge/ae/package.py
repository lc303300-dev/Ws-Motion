"""Collect AE media at the same final paths used for authoring and verification."""
from contextlib import contextmanager, suppress
from pathlib import Path

from motionforge.ae.spec2ae import Compiler
from motionforge.io import atomic_json, publish_new, publish_with_reports


@contextmanager
def stage_assets(compiled, output, progress, *, exclusive):
    """AE imports final paths. Roll back only files added by this export if it fails."""
    src = compiled / "assets"
    dest = output / "assets"
    created = []
    installed = []
    try:
        folders = [output, dest]
        if (src / "color").is_dir():
            folders.append(dest / "color")
        for directory in folders:
            if directory.is_symlink() or directory.resolve() != directory.parent.resolve() / directory.name:
                raise ValueError(f"工程目录不能是链接：{directory.name}")
            if (exclusive and directory == output) or not directory.exists():
                directory.mkdir()
                created.append(directory)
        files = [p for p in src.rglob("*") if p.is_file() and p.relative_to(src).as_posix() != "color/handoff.json"]
        for index, source in enumerate(files, start=1):
            target = dest / source.relative_to(src)
            if not target.parent.resolve().is_relative_to(dest.resolve()) or target.is_symlink():
                raise ValueError(f"素材目录越界：{target.name}")
            if not target.parent.exists():
                target.parent.mkdir()
                created.append(target.parent)
            if target.exists():
                # Reusable source files were verified in Compiler._snapshot.
                # Only generated LUTs can still have duplicate output names.
                if target.parent.name != "color" or target.read_bytes() != source.read_bytes():
                    raise FileExistsError(f"已有不同内容的素材：{target.name}")
                continue
            publish_new(source, target)
            installed.append((target, Compiler._signature(target)))
            if progress:
                progress("packaging", index, len(files))
        yield
    except BaseException:
        for path, signature in reversed(installed):
            with suppress(OSError):
                if not path.is_symlink() and path.resolve().is_relative_to(dest.resolve()) and Compiler._signature(path) == signature:
                    path.unlink()
        for directory in reversed(created):
            with suppress(OSError):
                directory.rmdir()
        raise


def publish_legacy(work, output, staged, result):
    """Keep the named project, verified data and audit. Omit JSX, queues and test frames."""
    verification = result.get("verification", {})
    report = {"engine": "legacy", **{k: result[k] for k in ("buildSeconds", "renderSeconds") if k in result}}
    reports = []
    for key, name in (("audit", "native_audit.txt"), ("log", "ae_build_log.txt")):
        result.pop(key, None)
        if (work / name).is_file():
            reports.append((work / name, output / name))
            result[key] = str(output / name)
    if verification:
        compare = verification.pop("compare", "")
        if compare:
            source = Path(compare)
            if source.is_file() and source.resolve().is_relative_to(work.resolve()):
                reports.append((source, output / "compare.png"))
                verification["compare"] = str(output / "compare.png")
        report["verification"] = dict(verification)
        verification["report"] = str(output / "export-report.json")
    result.pop("manifest", None)
    result.pop("frames", None)
    target = output / (output.name + ".aep")
    atomic_json(work / "export-report.json", report)
    reports.append((work / "export-report.json", output / "export-report.json"))
    publish_with_reports(staged, target, reports)
    result["aep"] = str(target)
