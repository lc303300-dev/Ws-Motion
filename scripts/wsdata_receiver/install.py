"""Run from a workstation's WsMotion root using its existing Python environment."""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path


def install(root, source):
    folder = root / "motionforge" / "wsdata"
    server = root / "motionforge" / "studio" / "server.py"
    if folder.resolve() != folder or not server.is_file() or "wsdata.outbox import resume" not in server.read_text(encoding="utf-8"):
        raise ValueError("请先更新到支持 WsData 启动补传的 WsMotion 版本。")
    if (root / ".motionforge").resolve() != root / ".motionforge":
        raise ValueError("配置目录不能为链接。")
    invite = source / "enroll.wsdevice"
    team = invite.exists()
    target = root / ".motionforge/wsdata/enroll.key"
    if target.resolve() != target or target.exists() or (target.parent / "device.key").exists():
        raise ValueError("本机已经登记或路径异常，未更改配置。")
    patch = json.loads((source / "client.json").read_text(encoding="utf-8"))
    changes = {}
    for name, entry in patch.items():
        if Path(name).name != name or not name.endswith(".py"):
            raise ValueError("客户端文件名异常")
        dest = folder / name
        if dest.resolve() != dest:
            raise ValueError("客户端路径不能为链接。")
        before = dest.read_bytes() if dest.exists() else None
        normalized = before.replace(b"\r\n", b"\n") if before is not None else None
        data = entry["content"].encode("utf-8")
        if normalized == data:
            continue
        if (hashlib.sha256(normalized).hexdigest() if normalized is not None else None) not in entry["original"]:
            raise ValueError(f"{name} 存在其他修改，已停止。请保留原有工作并合并更新。")
        compile(data, name, "exec")
        changes[dest] = (before, data)
    backup = root / ".motionforge" / f"wsdata-backup-{time.time_ns()}"
    backup.mkdir()
    for dest, (before, _) in changes.items():
        if before is not None:
            (backup / dest.name).write_bytes(before)
    written = []
    try:
        for dest, (_, data) in changes.items():
            written.append(dest)
            dest.write_bytes(data)
        if team:
            target.parent.mkdir(parents=True, exist_ok=True)
            invite.replace(target)
        else:
            subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "motionforge",
                            "wsdata", "pair", str(source / "workstation.wsdevice")],
                           cwd=root, check=True, encoding="utf-8")
    except BaseException:
        for dest in written:
            previous = changes[dest][0]
            if previous is None:
                dest.unlink(missing_ok=True)
            else:
                dest.write_bytes(previous)
        raise
    if not team:
        (source / "workstation.wsdevice").unlink()
    print("更新完成。下次启动 Studio 时会自动登记，并归档上传每个工程最新保存的版本，包括草稿。")
    print("完整归档包含提示词、审阅意见及无声画面。请勿公开安装包或提交到 Git。")
    from motionforge.studio.neural_setup import status
    print("AI 神经增强环境", status()["state"])


if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd()))
    install(Path.cwd(), Path(__file__).resolve().parent)
