"""Interruptible helper processes with bounded diagnostics for local exports."""
import subprocess
import time


def run_checked(cmd, cancel, cwd, *, timeout=21600):
    if cancel:
        cancel()
    with subprocess.Popen([str(arg) for arg in cmd], cwd=cwd, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        deadline = time.monotonic() + timeout
        try:
            while True:
                if cancel:
                    cancel()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("处理超时")
                try:
                    out, err = proc.communicate(timeout=min(.2, remaining) if cancel else remaining)
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            proc.communicate()
            raise
        if proc.returncode:
            raise RuntimeError((err.strip() or out.strip() or f"退出码 {proc.returncode}")[-800:])
        return out
