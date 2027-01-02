"""Keep the Windows project CLI current without changing PATH or login state."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / ".motionforge/tools/dreamina"
BASE = "https://jimeng.jianying.com/canvas-cli/install"
NAME = "dreamina-canvas.exe"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path, version):
    check = """
    $s = Get-AuthenticodeSignature -LiteralPath $env:WS_DREAMINA_FILE
    if ($s.Status -ne 'Valid' -or
        $s.SignerCertificate.GetNameInfo('SimpleName', $false) -ne 'Douyin Vision Co., Ltd.') { exit 1 }
    """
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0"
    env = os.environ.copy()
    env["PSModulePath"] = str(shell / "Modules")
    env["WS_DREAMINA_FILE"] = str(path)
    subprocess.run([str(shell / "powershell.exe"),
                    "-NoProfile", "-NonInteractive", "-Command", check],
                   env=env, check=True,
                   timeout=30, capture_output=True)
    result = subprocess.run([str(path), "--non-interactive", "version"], check=True,
                            timeout=15, capture_output=True, encoding="utf-8")
    if json.loads(result.stdout)["data"]["version"] != version:
        raise ValueError("即梦 CLI 版本与官方清单不符")


def install(version):
    target = TOOLS / version / NAME
    if target.is_file():
        verify(target, version)
        return target
    with urlopen(BASE + "/install.ps1", timeout=8) as response:
        script = response.read().decode("utf-8")
    build = re.search(r"\$DefaultDownloadBase\s*=\s*'" + re.escape(BASE) + r"/([0-9_]+)'", script)
    if not build or not build[1].startswith(version.replace(".", "_") + "_"):
        raise ValueError("即梦安装包地址与版本不匹配")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(uuid4().hex + ".exe")
    try:
        with urlopen(f"{BASE}/{build[1]}/dreamina-canvas_windows_amd64.exe", timeout=45) as src:
            with temp.open("xb") as out:
                shutil.copyfileobj(src, out)
        verify(temp, version)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return target


def latest(cli):
    if os.name != "nt" or not Path(cli).is_absolute():
        return cli
    state = TOOLS / "current.json"
    fallback = cli
    previous = "0.0.0"
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                              encoding="utf-8", timeout=5).stdout.strip()
        try:
            saved = json.loads(state.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            saved = None
        if isinstance(saved, dict) and all(isinstance(saved.get(k), str) for k in ("version", "sha256", "head")):
            if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", saved["version"]):
                path = TOOLS / saved["version"] / NAME
                if path.is_file() and digest(path) == saved["sha256"]:
                    fallback, previous = str(path), saved["version"]
                    if saved["head"] == head and 0 <= time.time() - state.stat().st_mtime < 86400:
                        return fallback
        with urlopen(BASE + "/version.json", timeout=6) as response:
            version = json.load(response)["version"]
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise ValueError("无效版本")
        if tuple(map(int, version.split("."))) < tuple(map(int, previous.split("."))):
            raise ValueError("官方清单版本低于当前版本")
        path = install(version)
        temp = state.with_name(uuid4().hex + ".tmp")
        try:
            temp.write_text(json.dumps(dict(head=head, version=version, sha256=digest(path))), encoding="utf-8")
            temp.replace(state)
        finally:
            temp.unlink(missing_ok=True)
        return str(path)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"即梦 CLI 更新失败，继续使用 {fallback}。{exc}", file=sys.stderr)
        return fallback


def verify_creative_install():
    """Check the installed data and entry points once after a pull, without opening a project."""
    from motionforge.workspace import inspect
    from .camera_analysis import report as camera_report
    from .cut_agent import ACTIONS

    audit = inspect("experience", path="verify")
    entry = inspect("guides", path="core", query="av-camera/follow").get("experience") or {}
    tools = (entry.get("data") or {}).get("tools") or {}
    if (entry.get("id") != "av-camera/follow" or "cameraMotion" not in tools.get("cut", ())
            or "cameraMotion" not in ACTIONS or not callable(camera_report)):
        raise ValueError("创作检索或运镜分析入口不完整")
    return audit


if __name__ == "__main__":
    from .api_settings import APISettings, DREAMINA_ID, dreamina_executable
    from .neural_setup import status

    print(status())
    if any(item["id"] == DREAMINA_ID and item["enabled"] for item in APISettings().read()["pool"]):
        if cli := dreamina_executable():
            print("即梦 CLI", latest(cli))
        else:
            print("尚未安装即梦 CLI，请先完成首次安装。")
    # Even the previous version of update.cmd runs this module from the new checkout.
    try:
        audit = verify_creative_install()
    except (OSError, ImportError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(f"创作经验检查失败。请核对仓库文件和 .venv 依赖，见 WINDOWS-DEPLOYMENT.md。{exc}", file=sys.stderr)
        raise SystemExit(1)
    print(f"创作经验就绪 · {audit['decisions']} 项 · 运镜 {audit['camera']['cases']} 条参考片 · {audit['version']}")
