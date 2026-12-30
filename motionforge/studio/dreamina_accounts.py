"""Profile-scoped Dreamina CLI access. Credentials stay in the CLI's own store."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit
from uuid import uuid4


class AccountError(ValueError):
    pass


def chrome_executable():
    for prefix in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if folder := os.environ.get(prefix):
            path = Path(folder) / "Google/Chrome/Application/chrome.exe"
            if path.is_file():
                return str(path)
    if sys.platform == "darwin":
        path = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if path.is_file():
            return str(path)
    return shutil.which("chrome.exe" if os.name == "nt" else "google-chrome")


def open_page(browser, url, *, canvas=False):
    # Login URLs come only from auth login. Agent-supplied links are restricted
    # to the official HTTPS canvas site and never passed to a shell.
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or any(c in url for c in ("\\", "\r", "\n", "\x00"))
                or (canvas and parts.netloc != "jimeng.jianying.com")):
            raise AccountError("无效的即梦页面地址。")
        if browser == "chrome":
            path = chrome_executable()
            if not path:
                raise AccountError("找不到 Google Chrome，请安装 Chrome 或在设置中选择系统默认浏览器。")
            subprocess.Popen([path, url], encoding="utf-8", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif browser == "default":
            if os.name == "nt":
                os.startfile(url)
            elif not webbrowser.open(url):
                raise AccountError("无法打开系统默认浏览器。")
        else:
            raise AccountError("请在设置中选择即梦浏览器。")
    except AccountError:
        raise
    except (ValueError, OSError, webbrowser.Error):
        raise AccountError("无法打开指定浏览器，请检查设置。") from None


def arguments(executable, profile, args):
    # Never let a prompt, title or forwarded option supply a second global flag.
    if any(arg.partition("=")[0] in {"--profile", "--region", "--non-interactive"} for arg in args):
        raise AccountError("即梦账号和登录参数只能由 Studio 设置指定。")
    return [executable, "--non-interactive", "--profile", profile, *args]


VIDEO_UPSCALE_MODEL = "video_upscale_mediakit_fast"
UPSCALE_CLI = Path(__file__).resolve().parents[2] / ".motionforge/tools/dreamina/1.6.1/dreamina-canvas.exe"
UPSCALE_SHA256 = "01ab780c7f63081fc004d3466d56266f0195c6e1c0dc0699464588dea69487fc"


def business_command(cli, args):
    """Use the verified workspace CLI for model-aware upscale on older Windows installs."""
    args = agent_args(list(args)) if args else []
    video = args[:3] == ["node", "upscale", "video"]
    if (video or args[:2] == ["model", "upscale"]) and UPSCALE_CLI.is_file():
        with UPSCALE_CLI.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != UPSCALE_SHA256:
                raise AccountError("工作区即梦超清工具校验失败，已停止调用。")
        cli = str(UPSCALE_CLI)
    if video:
        flags = {arg.partition("=")[0] for arg in args[3:]}
        if "--model" not in flags:
            args.extend(["--model", VIDEO_UPSCALE_MODEL])
        if "--resolution" not in flags:
            args.extend(["--resolution", "2K"])
    return cli, args


def agent_args(args):
    if not args or (args[0] not in {"canvas", "director", "model", "node", "operation", "resource",
                                    "schema", "version", "voice", "workflow", "team", "space"}
                    and args not in (["auth", "status"], ["auth", "account"])):
        raise AccountError("请使用即梦业务命令。登录和切换账号仅限 Studio 设置。")
    return args


def _auth(executable, profile, command, *flags):
    argv = arguments(executable, profile, ["--format", "json", "auth", command, *flags])
    try:
        process = subprocess.run(argv, capture_output=True, encoding="utf-8", timeout=22 if command == "wait" else 10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result = json.loads(process.stdout)
        if command == "wait" and (result.get("error") or {}).get("code") == 40011:
            return {"status": "pending"}
        if not process.returncode and result.get("ok") is True and isinstance(result.get("data"), dict):
            return result["data"]
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        pass
    # Error strings and subprocess exceptions may contain device codes.
    raise AccountError("无法核验即梦账号，请检查网络和登录状态后重试。")


def identify(executable, profile, expected=None):
    status = _auth(executable, profile, "status")
    if status.get("loggedIn") is not True or status.get("profile") != profile:
        raise AccountError("指定的即梦账号未登录，请在设置中重新登录。")
    account = _auth(executable, profile, "account")
    uid = str(account.get("userId", ""))
    if not uid.isascii() or not uid.isdigit() or not uid.strip("0"):
        raise AccountError("即梦未返回有效的账号 ID，已停止调用。")
    key = hashlib.sha256(f"{profile}:{uid}".encode("utf-8")).hexdigest()
    if expected is not None and key != expected:
        raise AccountError("即梦登录身份已改变，已停止调用。请在设置中重新核对账号。")
    name = str(account.get("displayName") or "即梦用户")[:80]
    return {"profile": profile, "label": f"{name} · 尾号 {uid[-4:]}", "key": key}


class Login:
    """One temporary device challenge per Studio instance, never written to settings."""

    def __init__(self):
        self.lock = Lock()
        self.pending = None

    def start(self, executable, profile, browser):
        with self.lock:
            data = _auth(executable, profile, "login")
            self.pending = None
            if data.get("status") in {"reused", "logged_in"}:
                return {"account": identify(executable, profile)}
            challenge = data.get("challenge")
            if data.get("status") != "authorization_required" or not isinstance(challenge, dict):
                raise AccountError("即梦没有返回登录授权，请重试。")
            url = challenge.get("verificationUriComplete") or challenge.get("verificationUri")
            device = challenge.get("deviceCode")
            if not isinstance(url, str) or not isinstance(device, str) or not device:
                raise AccountError("即梦授权信息不完整，请重试。")
            open_page(browser, url)
            ticket = uuid4().hex
            self.pending = (ticket, profile, device, time.monotonic() + 600)
            return {"ticket": ticket, "userCode": challenge.get("userCode", "")}

    def wait(self, executable, ticket):
        with self.lock:
            if not self.pending or ticket != self.pending[0] or time.monotonic() >= self.pending[3]:
                raise AccountError("登录请求已失效，请重新登录。")
            _, profile, device, _ = self.pending
            data = _auth(executable, profile, "wait", "--device-code", device, "--timeout", "12s")
            if data.get("status") == "pending":
                return {"pending": True}
            self.pending = None
            if data.get("status") != "logged_in":
                raise AccountError("即梦登录未完成，请重新登录。")
            return {"account": identify(executable, profile)}
