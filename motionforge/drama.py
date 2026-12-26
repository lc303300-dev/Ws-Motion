"""Offline checks for WsMotion's short drama production guide."""
import math
import re
from dataclasses import dataclass

HEADER = "任务 镜号 时长 场景卡 素材数 开场景别 场景切换 切换桥 镜数 景别数 校验".split()
BLOCKS = "风格 布光锁定 参考 设定 特殊要求 导演 故事背景 画面内容 镜头 一致性 限定".split()
CONSTANT = set(BLOCKS) - {"参考", "故事背景", "画面内容", "镜头"}
SHOT = re.compile(r"镜头([一二三四五])（\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*秒）：(.+)")


@dataclass(frozen=True)
class Task:
    name: str
    count: int
    seconds: float
    opening: str
    scene: str
    materials: int


def parse_tasks(text):
    tasks = []
    active = found = False
    last = 0
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line.startswith("|"):
            active = False
            continue
        cells = [v.strip() for v in line.strip("|").split("|")]
        if cells == HEADER:
            if found:
                raise ValueError("任务级硬约束表重复")
            active = found = True
            continue
        if not active or all(re.fullmatch(r":?-+:?", v) for v in cells):
            continue
        if len(cells) != len(HEADER) or not all(cells):
            raise ValueError(f"第 {n} 行需完整填写 11 列")
        name, shots, duration, scene, assets, opening, switch, bridge, count, sizes, status = cells
        if not re.fullmatch(r"T\d+[A-Za-z]?", name) or any(t.name == name for t in tasks):
            raise ValueError(f"第 {n} 行任务编号无效或重复 {name}")
        span = re.fullmatch(r"(\d+)(?:\s*[-－—~]\s*(\d+))?", shots)
        if not span or int(span[1]) != last + 1:
            raise ValueError(f"{name} 镜号应从 {last + 1} 连续开始")
        end = int(span[2] or span[1])
        if not count.isdecimal() or int(count) != end - last or not 1 <= int(count) <= 5:
            raise ValueError(f"{name} 镜数与范围不符或超限")
        last = end
        if not re.fullmatch(r"\d+(?:\.\d+)?[s秒]?", duration):
            raise ValueError(f"{name} 时长格式错误")
        seconds = float(duration.rstrip("s秒"))
        if not (0 < seconds <= 2 if count == "1" else 4 <= seconds <= 15):
            raise ValueError(f"{name} 单镜插入限 2 秒以内，多镜任务需 4–15 秒")
        if not assets.isdecimal() or int(assets) < 1 or not sizes.isdecimal() or not 1 <= int(sizes) <= int(count):
            raise ValueError(f"{name} 素材数或景别数错误")
        changed = bool(tasks and tasks[-1].scene != scene)
        if switch not in ({"是"} if changed else {"否", "—", "-"}):
            raise ValueError(f"{name} 场景切换与场景卡不符")
        if opening not in {"特写", "承接", "中全景", "全景"} or (not tasks and opening == "承接"):
            raise ValueError(f"{name} 开场景别错误")
        if changed and (opening != "特写" or "特写" not in bridge or not re.search("脚|手|脸|面部|眼|衣摆", bridge)):
            raise ValueError(f"{name} 换场需人物局部特写切换桥")
        if status in {"❌", "失败", "不通过"}:
            raise ValueError(f"{name} 仍标有未通过项")
        tasks.append(Task(name, int(count), seconds, opening, scene, int(assets)))
    if not tasks:
        raise ValueError("未找到 11 列任务级硬约束表或任务为空")
    return tasks


def check_prompts(tasks, text):
    parts = re.split(r"^===(T\d+[A-Za-z]?)===[ \t]*$", text.strip(), flags=re.M)
    if parts[0].strip() or parts[1::2] != [t.name for t in tasks]:
        raise ValueError("提示词任务编号或顺序与执行脚本不一致")
    constants = {}
    for task, body in zip(tasks, parts[2::2], strict=True):
        tag = task.name
        content, _, sound = body.strip().partition("【声音】")
        fields = re.split(r"【([^】\n]+)】", content)
        if fields[0].strip() or fields[1::2] != BLOCKS or not all(v.strip() for v in fields[2::2]):
            raise ValueError(f"{tag} 需按顺序填写 11 个区块")
        if not sound.strip() or "【" in sound:
            raise ValueError(f"{tag} 缺少独立的末尾声音说明或存在多余区块")
        blocks = dict(zip(BLOCKS, map(str.strip, fields[2::2]), strict=True))
        for key in CONSTANT:
            if constants.setdefault(key, blocks[key]) != blocks[key]:
                raise ValueError(f"{tag} 常量块 {key} 与首段不一致")
        lines = [s.strip() for s in blocks["镜头"].splitlines() if s.strip()]
        if len(lines) != task.count:
            raise ValueError(f"{tag} 镜数不符")
        previous = 0
        for i, line in enumerate(lines):
            m = SHOT.fullmatch(line)
            if not m or m[1] != "一二三四五"[i] or float(m[2]) != previous or float(m[3]) <= previous:
                raise ValueError(f"{tag} 第 {i+1} 镜编号或时间戳错误")
            if not i and not m[4].strip().startswith(task.opening):
                raise ValueError(f"{tag} 首镜未按执行脚本写开场景别")
            previous = float(m[3])
        if previous != max(4, task.seconds):
            raise ValueError(f"{tag} 末镜时间与生成时长不符")
        refs = re.findall(r"@图片(\d+)", body)
        if not re.search(r"@图片\d+", blocks["镜头"]) or any(not 1 <= int(r) <= task.materials for r in refs):
            raise ValueError(f"{tag} 缺少逐镜图片绑定或编号越界")
        if re.search(r'["“”]', blocks["画面内容"]) or re.search(
            r"(?<!@)图片\s*\d|帧率|码率|\d+\s*fps|\.(?:png|jpe?g|webp|mp4|mov)\b|\d秒?\s*[|｜]", body, re.I
        ):
            raise ValueError(f"{tag} 检查台词位置、素材引用、文件名、分镜标题及技术参数")
        if not 1500 <= len(re.sub(r"\s", "", body)) <= 4000:
            raise ValueError(f"{tag} 短剧模板每段需 1500–4000 个非空白字符")


def check_command(args):
    tasks = parse_tasks(args.script.read_text(encoding="utf-8-sig"))
    total = sum(t.seconds for t in tasks)
    target = args.target_seconds
    if target is not None and (not math.isfinite(target) or target <= 0 or abs(total - target) > 1):
        raise ValueError(f"成片合计 {total:g} 秒与目标 {target} 秒不符，容差 1 秒")
    if args.prompts:
        check_prompts(tasks, args.prompts.read_text(encoding="utf-8-sig"))
    scope = "任务表和提示词" if args.prompts else "任务表"
    print(f"{scope}结构通过，{len(tasks)} 个任务，成片 {total:g} 秒，生成 {sum(max(4,t.seconds) for t in tasks):g} 秒")
    return 0
