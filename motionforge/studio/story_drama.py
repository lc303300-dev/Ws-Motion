"""Import the production team's existing checked drama plans without submitting jobs."""
import re

from motionforge.drama import SHOT, check_prompts


def episode_edits(edit, tasks):
    episode = edit["episode"].strip()
    batch = edit.get("batch", "初稿").strip()
    if not episode or not batch:
        raise ValueError("请填写集名与批次")
    prompts = edit.get("prompts", "").replace("\r\n", "\n")
    if prompts:
        check_prompts(tasks, prompts)
        bodies = re.split(r"^===T\d+[A-Za-z]?===[ \t]*$", prompts.strip(), flags=re.M)[1:]
    else:
        bodies = [""] * len(tasks)
    number = 1
    for task, prompt in zip(tasks, bodies, strict=True):
        group = f"{episode}/{task.name}"
        segments = []
        for line in prompt.partition("【镜头】")[2].partition("【一致性】")[0].splitlines():
            match = SHOT.fullmatch(line.strip())
            if match:
                segments.append(dict(id=f"S{number+len(segments):03}", title=match[4].strip()[:512],
                                     start=float(match[2]), end=float(match[3])))
        last = number + task.count - 1
        refs = f" · {task.materials} 份参考" if edit["script"] else ""
        yield dict(op="storyShot",id=group,title=f"{task.name} · {task.opening}",
                   episode=episode,scene=task.scene,characters=edit.get("characters",[]),
                   summary=f"第 {number}–{last} 镜 · {task.seconds:g} 秒"+refs)
        yield dict(op="storyTake",shot=group,take=dict(
            id=batch,taskId=f"{group}/{batch}",label=batch,batch=batch,provider="即梦" if edit["script"] else "",
            status="pending",prompt=prompt.strip(),segments=segments))
        number=last+1
