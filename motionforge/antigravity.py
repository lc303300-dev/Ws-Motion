"""Permission-gated Gemini text requests via the user's Antigravity CLI."""
import argparse
import os
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from .studio import local_apps


class LoginRequired(ValueError):
    pass


_login_process = None


def open_login():
    """Called under the app switch lock after an explicit sign-in challenge."""
    global _login_process
    if os.name != "nt":
        return "未登录", "请在终端运行 agy 登录，然后测试连接。"
    if _login_process is None or _login_process.poll() is not None:
        local_apps.require_enabled("antigravity")
        exe = shutil.which("agy.exe")
        if not exe:
            return "未安装", "请安装 Antigravity CLI 并将 agy 加入 PATH。"
        try:
            _login_process = subprocess.Popen(
                [os.path.abspath(exe)], cwd=local_apps.APP_DIR,
                creationflags=subprocess.CREATE_NEW_CONSOLE)
        except OSError:
            return "未登录", "无法打开登录窗口，请在终端运行 agy 登录后测试连接。"
    return "等待登录", "请在 Antigravity 终端完成 Google 登录，返回设置页后将自动检测。"


def gemini_models(output):
    options = {}
    for line in output.splitlines():
        fields = line.split(maxsplit=1)
        if fields and re.fullmatch(r"gemini-[\w.-]+", fields[0]):
            options[fields[0]] = fields[-1]
    return options


def invoke(model=None, prompt=None):
    local_apps.require_enabled("antigravity")
    if prompt is not None:
        model = local_apps.cli_model("antigravity") or model
        if not model:
            raise ValueError("请在 AI 服务中选择 Gemini 模型，或使用 --model 指定。")
    exe = shutil.which("agy.exe" if os.name == "nt" else "agy")
    if not exe:
        raise FileNotFoundError("请安装 Antigravity CLI 并将 agy 加入 PATH。")
    args = ["models"]
    if model is not None:
        if not model.lower().startswith("gemini") or not prompt or not prompt.strip():
            raise ValueError("请指定 agy models 中的 Gemini 模型并提供非空提示词。")
        args = ["--mode", "plan", "--model", model, "-p", prompt]
    with TemporaryDirectory(dir=local_apps.APP_DIR) as folder:
        local_apps.require_enabled("antigravity")
        result = subprocess.run(
            [os.path.abspath(exe), *args], cwd=folder, stdin=subprocess.DEVNULL,
            capture_output=True, encoding="utf-8", errors="replace",
            timeout=180 if model else 15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if model is None:
        message = (result.stdout + " " + (result.stderr or "")).lower()
        if any(token in message for token in ("please sign in", "not signed in", "not logged in",
                                               "launch the cli without arguments to sign in")):
            raise LoginRequired("请在设置中重新开启 Antigravity CLI 或运行 agy 登录。")
    if result.returncode or not result.stdout.strip():
        raise ValueError("请求失败，请检查网络和账号权限，运行 agy models 核对模型。")
    return result.stdout.strip()


def status():
    try:
        models = invoke()
    except LoginRequired as exc:
        return "未登录", str(exc)
    except FileNotFoundError as exc:
        return "未安装", str(exc)
    except subprocess.TimeoutExpired:
        return "检测超时", "请在终端检查 agy models。"
    except (OSError, ValueError) as exc:
        return "未就绪", str(exc)
    options = gemini_models(models)
    if not options:
        return "未就绪", "agy models 未列出 Gemini，请检查登录和模型权限。"
    selected = local_apps.cli_model("antigravity")
    if selected and selected not in options:
        return "未就绪", "指定的 Gemini 模型已不可用，请重新选择。"
    return "已就绪", "已检测到 Gemini 模型，使用 Google 账号额度。"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--models", action="store_true")
    options.add_argument("--model", help="Gemini model from agy models. Read prompt from stdin.")
    args = parser.parse_args()
    try:
        local_apps.require_enabled("antigravity")
        print(invoke() if args.models else invoke(args.model, sys.stdin.buffer.read().decode("utf-8")))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.error("Gemini 调用超时。" if isinstance(exc, subprocess.TimeoutExpired) else str(exc))


if __name__ == "__main__":
    main()
