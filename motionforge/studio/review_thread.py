"""Local Codex thread binding and round receipts. No browser-supplied thread IDs."""
import argparse
import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path
from uuid import UUID

from motionforge.io import atomic_json
from motionforge.studio import codex_queue, review
from motionforge.versions import split_key, versions

TASKS = Path(__file__).resolve().parents[2] / "tasks"


def current_thread():
    value = os.environ.get("CODEX_THREAD_ID")
    if not value:
        raise ValueError("请从目标 Codex 对话运行此命令。")
    return str(UUID(value))


def tag(thread):
    return hashlib.sha256(thread.encode("ascii")).hexdigest()[:16] if thread else ""


def binding_file(tasks, project):
    name = hashlib.sha256(project.encode("utf-8")).hexdigest()
    path = tasks / "_cache" / "review-threads" / (name + ".json")
    if path.resolve() != path:
        raise ValueError("无效的对话绑定路径。")
    return path


def bound_thread(tasks, project):
    path = binding_file(tasks, project)
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["project"] != project:
        raise ValueError("版本与绑定不一致。")
    return str(UUID(data["thread"]))


def sheet_path(tasks, project):
    base, name = split_key(project)
    main = tasks / base / "project" / "spec.json"
    if not main.is_file() or main.resolve() != main or not main.is_relative_to(tasks):
        raise ValueError("项目不存在。")
    spec = dict(versions(main)).get(name)
    if not spec:
        raise ValueError("找不到此版本。")
    return review.review_path(spec, tasks, project)


def bind(tasks, project, clear=False):
    sheet = sheet_path(tasks, project)
    thread = current_thread()
    path = binding_file(tasks, project)
    with review.writer_lock(sheet):
        if clear:
            if bound_thread(tasks, project) != thread:
                raise ValueError("仅绑定对话可解除绑定。")
            path.unlink()
        else:
            atomic_json(path, {"thread": thread, "project": project})
    return "已解除绑定" if clear else "已绑定本对话"




def queue_message(thread, message, bridge=None):
    thread = str(UUID(thread))
    if bridge is not None and bridge.submit(thread, message):
        return
    exe = codex_queue.executable()
    if not exe:
        raise RuntimeError("找不到本机 Codex，请检查安装。")
    result = subprocess.run([exe, "queue", "--thread", thread, "--message", message],
                            cwd=TASKS.parent, capture_output=True, encoding="utf-8", errors="replace",
                            timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError("无法加入指定对话队列，请核对 Codex 版本和对话绑定。")


def queue(thread, project, item, bridge=None):
    # Encode the project key so it cannot add instructions or shell arguments.
    token = base64.urlsafe_b64encode(project.encode("utf-8")).decode("ascii").rstrip("=")
    source = ("剪辑" if "cut" in item.motion else "Motion") if item.motion else "审阅"
    instruction = ("明确的小修改直接执行，无需确认。微信改稿仍先确认，测试不改片。" if item.motion else
                   "只读核对材料，先列修改清单等用户确认，不改片、不生成。")
    message = (f"【WsMotion {source}】运行 .venv/Scripts/python.exe -m motionforge.studio.review_thread "
               f"read {token} {item.id} 读取本轮。{instruction}"
               "将 read 换成 reply，追加单个参数回写简短结果，并在这里回复。")
    queue_message(thread, message, bridge)


def receipt(tasks, project, round_id, reply=None):
    path = sheet_path(tasks, project)
    with review.writer_lock(path):
        sheet = review.read_sheet(path, project)
        item = next((r for r in sheet.rounds if r.id == round_id), None)
        if not item or item.thread != tag(current_thread()):
            raise ValueError("该轮不属于本对话。")
        if reply is None:
            if item.state in {"sending", "queued"} and not item.acknowledged:
                item.acknowledged = True
                item.state = "queued"
                sheet.revision += 1
                atomic_json(path, sheet.model_dump())
            if item.motion:
                return dict(**item.motion, text=item.notes[0].text)
            return dict(project=project, fingerprint=item.fingerprint, notes=[n.model_dump(exclude={"shot"}) for n in item.notes],
                        imageFolder=str(path) + ".images", mediaFolder=str(path) + ".media")
        if not reply.strip() or len(reply) > 20000:
            raise ValueError("回复应为 1–20000 字。")
        if item.state == "received" and item.reply == reply:
            return "已回写"
        if item.state not in {"queued", "sending"}:
            raise ValueError("本轮已结束，不能覆盖回执。")
        item.state, item.reply, item.acknowledged = "received", reply, True
        sheet.revision += 1
        atomic_json(path, sheet.model_dump())
        return "已回写"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ["bind", "unbind", "read", "reply"]:
        sub = commands.add_parser(action)
        sub.add_argument("project")
        if action in ("read", "reply"):
            sub.add_argument("round")
        if action == "reply":
            sub.add_argument("reply")
    args = parser.parse_args()
    if args.action in ("bind", "unbind"):
        print(bind(TASKS, args.project, args.action == "unbind"))
    else:
        project = base64.urlsafe_b64decode(args.project + "===").decode("utf-8")
        print(json.dumps(receipt(TASKS, project, args.round, getattr(args, "reply", None)), ensure_ascii=False))


if __name__ == "__main__":
    main()
