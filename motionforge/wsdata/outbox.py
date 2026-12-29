"""Reconcile published archives at Studio startup and deliver missing packages."""
import json
import os
import re
import subprocess
import sys
import time

from motionforge.io import atomic_json, file_digest, writer_lock
from .archive import ROOT, local
from .upload import HOST, PACKAGE_ID, upload
from . import https

PENDING = ("queued", "retry")
CHECKSUM = re.compile("[a-f0-9]{64}")


def directory(root):
    folder = root / ".motionforge" / "wsdata"
    if folder.resolve() != folder:
        raise ValueError("上传队列目录不能为链接")
    return folder


def read_job(path):
    local(path, path.parent)
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not PACKAGE_ID.fullmatch(path.stem) or not isinstance(data, dict)
            or not isinstance(data.get("sha256"), str) or not CHECKSUM.fullmatch(data["sha256"])
            or data.get("state") not in (*PENDING, "failed", "verified")
            or (data["state"] == "verified" and data.get("readback") is not True)):
        raise ValueError("上传记录无效")
    return data


def jobs(root):
    for path in sorted(directory(root).glob("pkg_*.json")):
        try:
            yield path, read_job(path)
        except (OSError, ValueError):
            yield path, {"state": "invalid"}


def status(root=ROOT):
    paired = https.configured(root)
    result = dict(ok=True, host=https.HOST if paired else HOST,
                  startup="paused" if https.paused(root) else "latest" if paired else "packages",
                  uploads=[dict(job, packageId=path.stem) for path, job in jobs(root)])
    report = directory(root) / "latest.json"
    if https.settings(root).is_file():
        import hashlib
        result["device"] = hashlib.sha256(https.credential(root).encode()).hexdigest()[:16]
    elif paired:
        result["registration"] = "pending"
    if report.is_file():
        result["latest"] = json.loads(local(report, root).read_text(encoding="utf-8"))
    return result


def start(module="outbox"):
    subprocess.Popen(
        [sys.executable, "-B", "-X", "utf8", "-m", "motionforge.wsdata." + module],
        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=os.name != "nt", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )


def discover(root):
    """Backfill missing orders once per launch, never traversing private subfolders."""
    folder = root / "outputs" / "wsdata"
    if folder.resolve() != folder or not folder.is_dir():
        return
    queue = directory(root)
    for package in folder.glob("pkg_*.wsdata"):
        if not PACKAGE_ID.fullmatch(package.stem) or package.suffix != ".wsdata":
            continue
        path = queue / (package.stem + ".json")
        try:
            local(package, folder)
            with writer_lock(path, wait=False):
                if path.exists():
                    job = read_job(path)
                    if job["state"] != "failed":
                        continue
                    # A restored archive can retry, but never rebind a recorded ID.
                    if file_digest(package) != job["sha256"]:
                        continue
                else:
                    job = dict(sha256=file_digest(package))
                # upload() verifies the private copy, ID and digest before any SFTP.
                atomic_json(path, dict(state="queued", sha256=job["sha256"]))
        except (OSError, ValueError):
            continue  # Another Studio, a link or a bad record cannot block the rest.


def resume():
    try:
        if https.paused(ROOT):
            return
        discover(ROOT)
        if any(job["state"] in PENDING for _, job in jobs(ROOT)):
            start()
        if https.configured(ROOT):
            start("latest")
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # Keep the durable orders for the next create or Studio startup.


def enqueue(result, *, root=ROOT):
    host = https.HOST if https.configured(root) else HOST
    ident, digest = result["packageId"], result["sha256"]
    if not PACKAGE_ID.fullmatch(ident) or not CHECKSUM.fullmatch(digest):
        raise ValueError("无效的归档编号或摘要")
    path = directory(root) / (ident + ".json")
    # Never hold up a local create while another process is transferring this ID.
    try:
        with writer_lock(path, wait=False):
            if path.exists():
                previous = read_job(path)
                if previous["sha256"] != digest:
                    return dict(state="failed", reason="digest_conflict", host=host)
                if previous["state"] == "verified":
                    return dict(previous, host=host)
            atomic_json(path, dict(sha256=digest, state="queued"))
    except (BlockingIOError, PermissionError):
        previous = read_job(path)
        if previous["sha256"] != digest:
            raise ValueError("上传记录与归档不一致")
        return dict(previous, host=host)
    try:
        start()
    except (OSError, subprocess.SubprocessError):
        return dict(state="queued", host=host, reason="worker_unavailable")
    return dict(state="queued", host=host)


def deliver(path, root):
    # Re-read under the OS lock. A terminated worker leaves an eligible order.
    with writer_lock(path, wait=False):
        job = read_job(path)
        if job["state"] not in PENDING or https.paused(root):
            return False
        package = root / "outputs" / "wsdata" / (path.stem + ".wsdata")
        try:
            receipt = upload(package, root=root, host=HOST, expected_id=path.stem,
                             expected_digest=job["sha256"])
        except ValueError as exc:
            job.update(state="failed", reason=str(exc))
        except FileNotFoundError:
            if package.is_file():
                job.update(state="retry", reason="sftp_unavailable")
            else:
                job.update(state="failed", reason="package_missing")
        except (RuntimeError, OSError):
            job.update(state="retry", reason="transfer_failed")
        else:
            job = dict(state="verified", sha256=receipt["sha256"], action=receipt["action"],
                       readback=receipt["readback"], remote=receipt["remote"])
            if "cleanupPending" in receipt:
                job["cleanupPending"] = receipt["cleanupPending"]
        atomic_json(path, job)
        return job["state"] == "retry"


def drain(root=ROOT):
    for delay in (0, 15, 60):
        if delay:
            time.sleep(delay)
        retry = False
        for path, job in jobs(root):
            if job["state"] in PENDING:
                try:
                    retry |= deliver(path, root)
                except (OSError, ValueError):
                    continue  # Busy or unreadable orders must not block other packages.
        if not retry:
            break


if __name__ == "__main__":
    drain()
