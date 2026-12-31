"""Install the optional WsMJ application into workspace-private storage."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

SOURCE = Path(__file__).resolve().parent
HOME = SOURCE.parents[1] / ".motionforge/wsmj"
TRAY = "releases/WsMJ.Tray.exe"
FILES = ("tray", "upload", "batch", "architecture", ".agents")
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def version():
    digest = hashlib.sha256()
    for path in sorted(SOURCE.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(path.relative_to(SOURCE).as_posix().encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()


def checked_run(command, root, timeout):
    subprocess.run(command, cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
                   encoding="utf-8", errors="replace", timeout=timeout, check=True,
                   creationflags=FLAGS, env={**os.environ, "BUN_INSTALL_AUTO": "disable"})


def dependencies(root):
    lock = json.loads((SOURCE / "dependencies.json").read_text(encoding="utf-8"))
    cache = HOME.parent / "wsmj-downloads"
    cache.mkdir(exist_ok=True)
    for name, (url, integrity) in lock.items():
        archive = cache / url.split("/")[-1]
        expected = base64.b64decode(integrity.removeprefix("sha512-"), validate=True)

        def verified():
            if not archive.is_file():
                return False
            with archive.open("rb") as stream:
                return hashlib.file_digest(stream, "sha512").digest() == expected

        if not verified():
            checked_run([str(Path(os.environ["SystemRoot"]) / "System32/curl.exe"),
                         "-q", "--fail", "--silent", "--show-error", "--retry", "2",
                         "--max-time", "240", "--output", str(archive), url], root, 750)
        if not verified():
            raise ValueError("插件依赖校验失败，请重新启用。")
        with tarfile.open(archive, "r:gz") as bundle:
            for entry in bundle:
                if not entry.isfile() or not entry.name.startswith("package/"):
                    continue
                if name == "bun":
                    if entry.name != "package/bin/bun.exe":
                        continue
                    target = root / "bun.exe"
                else:
                    base = root / "vendor" / name
                    target = (base / entry.name[8:]).resolve()
                    if not target.is_relative_to(base.resolve()):
                        raise ValueError("无效的插件依赖路径。")
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(entry) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)


def fixed_poll_interval(root):
    # The pinned client increases even a configured 15s delay to 20s after two polls.
    # Apply only to the private install, after archive verification, before the smoke test.
    path = root / "vendor/@thenavidm/midjourney-mcp-cli/dist/api/jobs.js"
    source = path.read_bytes()
    backoff = b"const interval = Math.min(baseInterval * Math.pow(1.5, Math.max(0, poll - 1)), 20_000);"
    if source.count(backoff) != 1:
        raise ValueError("WsMJ 轮询实现已变化，请核对依赖版本。")
    path.write_bytes(source.replace(backoff, b"const interval = baseInterval;"))


def prepare(root):
    for directory in FILES:
        shutil.copytree(SOURCE / directory, root / directory)
    for name in ("bunfig.toml", "tsconfig.json"):
        shutil.copyfile(SOURCE / name, root / name)
    dependencies(root)
    fixed_poll_interval(root)
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    checked_run([powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", "tray/build.ps1"], root, 60)
    checked_run([root / "bun.exe", "upload/smoke.mjs"], root, 45)


def current():
    stamp = HOME / "installed.txt"
    return (stamp.is_file() and stamp.read_text(encoding="utf-8") == version()
            and all((HOME / p).is_file() for p in (
                TRAY, "bun.exe", "tray/start-browser.mjs", "upload/server.mjs",
                "vendor/@thenavidm/midjourney-mcp-cli/dist/transport/cdp.js")))


def configure(enable, *, update_only=False):
    import msvcrt
    # The lock also covers CLI vs Studio. Data directories are never swapped.
    HOME.mkdir(parents=True, exist_ok=True)
    with (HOME / "install.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        if update_only:
            from .controller import authorized
            if not enable or not authorized():
                raise ValueError("WsMJ 未授权，无法更新。")
        if not enable:
            (HOME / "enabled").unlink(missing_ok=True)
            return
        if not current():
            with tempfile.TemporaryDirectory(dir=HOME.parent) as tmp:
                stage = Path(tmp) / "new"
                backup = Path(tmp) / "old"
                backup.mkdir()
                revision = version()
                prepare(stage)
                if version() != revision:
                    raise ValueError("插件源码已变化，请重新启用。")
                (stage / "installed.txt").write_text(revision, encoding="utf-8")
                moved = []
                try:
                    for name in ("releases", "bun.exe", "vendor", "bunfig.toml",
                                 "tsconfig.json", *FILES, "installed.txt"):
                        if update_only and name == "releases" and (HOME / TRAY).is_file() and all(
                            (HOME / p.relative_to(stage)).is_file() and
                            (HOME / p.relative_to(stage)).read_bytes() == p.read_bytes()
                            for p in (stage / "tray").rglob("*") if p.is_file()
                        ):
                            continue
                        entry = stage / name
                        dest = HOME / entry.name
                        if dest.exists():
                            dest.rename(backup / dest.name)
                        moved.append(dest)
                        entry.rename(dest)
                except OSError:
                    for dest in reversed(moved):
                        if dest.exists():
                            dest.rename(stage / dest.name)
                        if (backup / dest.name).exists():
                            (backup / dest.name).rename(dest)
                    raise
        for folder in ("references", "outputs", "logs", "prompts", "briefs", ".local"):
            (HOME / folder).mkdir(exist_ok=True)
        if not update_only:
            (HOME / "enabled").touch()
