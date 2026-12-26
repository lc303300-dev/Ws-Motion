"""Generate instrumental candidates for a confirmed MotionForge task."""
import hashlib
import io
import json
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, urlopen

import av

from motionforge.io import atomic_json
from motionforge.studio.api_settings import APISettings, ATLAS_BASE, _NoRedirect
from .video_backgrounds import read_approval, read_json

DEFAULT_MODEL = "sound"


def _api(key, path, body=None):
    request = Request(
        f"{ATLAS_BASE}/api/v1/model/{path}",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8") if body else None,
        headers={"Authorization": f"Bearer {key.get_secret_value()}",
                 "Content-Type": "application/json", "User-Agent": "MotionForge/0.1"},
    )
    with build_opener(_NoRedirect).open(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))
    data = result.get("data", result) if isinstance(result, dict) else None
    if not isinstance(data, dict):
        raise ValueError("Atlas Cloud 未返回有效的配乐任务")
    return data


def _download(url, folder, index):
    if not isinstance(url, str) or urlsplit(url).scheme != "https":
        raise ValueError("Suno 未返回有效的音频地址")
    # Signed media URLs never receive the model API credential.
    with urlopen(url, timeout=60) as response:
        data = response.read(100_000_001)
    if len(data) > 100_000_000:
        raise ValueError("配乐文件超出 100 MB")
    with av.open(io.BytesIO(data)) as media:
        extension = media.format.name.split(",")[0]
        if extension == "mov":
            extension = "m4a"
        if extension not in {"mp3", "wav", "m4a", "flac", "ogg", "aac"} or not media.streams.audio:
            raise ValueError("配乐文件格式无效")
        if next(media.decode(audio=0), None) is None:
            raise ValueError("配乐文件没有音频帧")
    target = folder / f"candidate-{index}.{extension}"
    target.write_bytes(data)
    return target.name


def generate(task, prompt, *, model=None, wait=600, instrumental=True):
    work = task / "02-work"
    plan = read_approval(work / "intake.json")
    audio = plan["audio"]
    if not audio["generateMusic"] or audio["musicProvided"]:
        raise ValueError("仅在已确认生成新配乐且未沿用音乐时制作配乐")
    if type(instrumental) is not bool:
        raise ValueError("instrumental 须为布尔值")
    model = model or DEFAULT_MODEL
    prompt = prompt.strip()
    if not 1 <= len(prompt) <= 3000 or wait < 0:
        raise ValueError("配乐提示词须为 1 至 3000 字符，等待时间不能为负")
    if model == "sound":
        if not instrumental:
            raise ValueError("Sound 配乐支持纯器乐。歌唱需求请先与用户确认，不能自动改为器乐")
        # Sound is hosted by the Agent. A local CLI cannot submit plugin calls.
        seconds = max(.1, round(plan["duration"]*10)/10)
        result = dict(provider="sound", status="agent_required", submitted=False,
                      skill="audiogen:generate-audio", seconds=seconds,
                      directory=str(work / "music" / "sound"))
        if seconds > 180:
            return dict(result, prompt=prompt, next="按 Sound 技能的 continuations 指引规划长配乐")
        return dict(result, tool="generate_audio",
                    arguments=dict(seconds=seconds, caption=dict(description="原创纯器乐配乐，"+prompt)))
    if not re.fullmatch(r"suno/chirp-v[0-9][a-z0-9.-]*", model):
        raise ValueError("请使用 sound 或用户明确指定的 Suno Chirp 模型")
    body = {"model": model, "prompt": prompt, "instrumental": instrumental, "custom": False}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()
    folder = work / "music" / digest[:16]
    folder.mkdir(parents=True, exist_ok=True)
    state = folder / "job.json"
    resume = state.exists()
    if resume:
        job = read_json(state)
        if job.get("files") and all((folder / name).is_file() for name in job["files"]):
            return {**job, "directory": str(folder)}
    key = APISettings().atlas_audio_key()
    if not resume:
        # Reserve before the billable POST, including when the response is lost.
        state.touch(exist_ok=False)
        job = {"request": body, "status": "submitting"}
        atomic_json(state, job)
        result = _api(key, "generateAudio", body)
        job.update(id=result.get("id"), status=result.get("status", "pending"))
        atomic_json(state, job)
    prediction = job.get("id")
    if not isinstance(prediction, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", prediction):
        raise RuntimeError(f"缺少配乐任务 ID，请先核对 Atlas Cloud 记录，避免重复扣费。{state}")
    deadline = time.monotonic() + wait
    while True:
        result = _api(key, f"prediction/{prediction}")
        status = job["status"] = result.get("status")
        atomic_json(state, job)
        if status in {"completed", "succeeded", "success"}:
            outputs = result.get("outputs")
            if not isinstance(outputs, list) or not outputs:
                raise ValueError("Suno 未返回配乐文件")
            job["files"] = [_download(url, folder, i) for i, url in enumerate(outputs, 1)]
            atomic_json(state, job)
            return {**job, "directory": str(folder)}
        if status not in {"created", "pending", "queued", "processing", "running", "starting"}:
            raise RuntimeError(f"Atlas Cloud 配乐任务 {prediction} 状态异常：{status}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"配乐任务 {prediction} 仍在生成，重复原命令可继续查询")
        time.sleep(min(5, remaining))
