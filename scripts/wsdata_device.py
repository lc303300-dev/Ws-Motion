"""Operator utility. Register only a token digest on macmini-ts, never an SSH key."""
import argparse
import hashlib
import json
import re
import secrets
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def updater(file):
    """Generate an internal, untracked first-update launcher. Never log the invite."""
    code = file.read_text(encoding="utf-8").strip()
    if not re.fullmatch("[0-9a-f]{64}", code):
        raise ValueError("Invalid enrollment file")
    dest = ROOT / "outputs" / ("WsData-Team-" + file.stem + ".cmd")
    dest.parent.mkdir(exist_ok=True)
    if dest.resolve() != dest:
        raise ValueError("Invalid destination")
    script = r'''@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" goto :wrong
if not exist "motionforge\studio\server.py" goto :wrong
git branch --show-current | findstr /x /c:"main" >nul || goto :wrong
git remote get-url origin | findstr /i /x /l /c:"https://github.com/lc303300-dev/Ws-Motion.git" /c:"https://github.com/lc303300-dev/Ws-Motion" /c:"git@github.com:lc303300-dev/Ws-Motion.git" >nul || goto :wrong
echo WsMotion team update - automatic upload of latest saved projects including drafts to data.wsstudio.cc
git pull --ff-only origin main || goto :failed
".venv\Scripts\python.exe" -B -X utf8 scripts\wsdata_device.py activate "%~f0" || goto :failed
echo Ready. Start Studio again. Future updates only need git pull.
pause
exit /b 0
:wrong
echo Run this in the Ws-Motion main checkout with its Python environment.
:failed
echo Update stopped. Check the message above.
pause
exit /b 1
'''
    with dest.open("x", encoding="ascii", newline="\r\n") as f:
        f.write(script + "rem WsData-Enrollment " + code + "\n")
    print(dest)


def activate(launcher):
    from motionforge.io import atomic_text
    from motionforge.wsdata.https import configured, enrollment
    from motionforge.studio.neural_setup import status

    text = Path(launcher).read_text(encoding="ascii")
    match = re.search(r"^rem WsData-Enrollment ([a-f0-9]{64})$", text, flags=re.MULTILINE)
    if not match:
        raise ValueError("无效的团队更新文件")
    dest = enrollment(ROOT)
    if dest.resolve() != dest:
        raise ValueError("不支持链接目录")
    if not configured(ROOT):
        atomic_text(dest, match[1])
    print("启动 Studio 后将自动上传各工程最新保存的版本，包括草稿、提示词、审阅意见和无声画面。")
    print("AI 神经增强环境", status()["state"])


def bundle(file, team=False):
    patch = {}
    for name in ("__init__", "archive", "outbox", "upload", "latest", "https"):
        rel = f"motionforge/wsdata/{name}.py"
        original = [None]
        if name not in ("latest", "https"):
            original = []
            for rev in ("871fe2c", "3230e8b"):
                data = subprocess.check_output(["git", "show", f"{rev}:{rel}"], cwd=ROOT)
                original.append(hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest())
        patch[name+".py"] = dict(original=original, content=(ROOT / rel).read_text(encoding="utf-8"))
    prefix = ".motionforge/wsdata-setup-" + file.stem
    script = ("@echo off\r\ncd /d \"%~dp0\"\r\n"
              f'".venv\\Scripts\\python.exe" -B -X utf8 "{prefix}/install.py"\r\npause\r\n')
    dest = file.with_suffix(".zip")
    with zipfile.ZipFile(dest, "x", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"WsData-{file.stem}.cmd", script)
        z.write(file, prefix + ("/enroll.wsdevice" if team else "/workstation.wsdevice"))
        z.write(ROOT / "scripts/wsdata_receiver/install.py", prefix + "/install.py")
        z.writestr(prefix + "/client.json", json.dumps(patch, ensure_ascii=False))
    print(dest)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["issue", "revoke", "bundle", "team", "close", "block",
                                     "updater", "activate"])
    p.add_argument("name")
    args = p.parse_args()
    if args.action == "activate":
        import sys
        sys.path.insert(0, str(ROOT))
        return activate(args.name)
    if not re.fullmatch("[a-zA-Z0-9_-]{1,48}", args.name):
        p.error("Use a short device label with letters, digits, - or _")
    folder = ROOT / ".motionforge" / "wsdata-devices"
    file = folder / (args.name + ".wsdevice")
    if folder.resolve() != folder or file.resolve() != file:
        raise ValueError("Invalid directory")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.action == "bundle":
        return bundle(file)
    if args.action == "updater":
        return updater(file)
    team = args.action in ("team", "close")
    if args.action == "block":
        if not re.fullmatch("[a-f0-9]{16}", args.name):
            p.error("Use the 16 character device ID reported by wsdata status")
        sha = args.name
        command = "umask 077; touch WsData/receiver/devices/blocked-" + sha
    else:
        if args.action in ("team", "issue"):
            with file.open("x", encoding="utf-8") as f:
                file.chmod(0o600)
                f.write(secrets.token_hex(32))
        sha = hashlib.sha256(file.read_bytes()).hexdigest()
        remote = "WsData/receiver/devices/" + ("enroll-" if team else "") + sha
        command = (f"umask 077; printf %s '{args.name}' > {remote}" if args.action in ("team", "issue")
                   else f"unlink {remote}")
    subprocess.run(["ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                    "-oUpdateHostKeys=no", "-oClearAllForwardings=yes", "-oConnectTimeout=10",
                    "macmini-ts", command], check=True, encoding="utf-8", timeout=25)
    print(args.action, sha[:16])
    if args.action == "team":
        bundle(file, team=True)
        updater(file)


if __name__ == "__main__":
    main()
