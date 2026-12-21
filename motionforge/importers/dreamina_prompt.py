"""Local shot direction for Dreamina. No provider calls or asset binding."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

AGENT_TEMPLATE = "<!-- motionforge:agent-template -->"


class Direction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True,
                              str_min_length=1, allow_inf_nan=False, hide_input_in_errors=True)


class Beat(Direction):
    end: float | None = Field(default=None, gt=0)
    action: str
    reaction: str | None = None
    sound: str | None = None


class Shot(Direction):
    intent: str
    opening: str
    camera: str
    beats: list[Beat] = Field(min_length=1)
    ending: str
    continuity: str | None = None

    def compose(self, duration: float | None, sound_effects: bool) -> str:
        lines = [self.intent, self.opening, self.camera]
        start = 0.0
        timed = self.beats[0].end is not None
        for index, beat in enumerate(self.beats, 1):
            if (beat.end is not None) != timed:
                raise ValueError("动作节拍须全部填写 end 或全部省略")
            prefix = ""
            if beat.end is not None:
                if beat.end <= start:
                    raise ValueError(f"第 {index} 拍的结束时间 end 须逐拍递增")
                if duration is not None and beat.end > duration:
                    raise ValueError(f"第 {index} 拍超出单镜头时长 {duration:g} 秒")
                prefix = f"[{start:g}–{beat.end:g} 秒] "
                start = beat.end
            parts = [beat.action, beat.reaction, beat.sound if sound_effects else None]
            lines.append(prefix + " ".join(part for part in parts if part))
        lines.append(self.ending)
        if self.continuity:
            lines.append(self.continuity)
        return "\n".join(lines)


_RANGE = re.compile(r"\[(\d+(?:\.\d+)?)\s*[-–~]\s*(\d+(?:\.\d+)?)\s*(?:秒|s)(?:｜([^\]]+))?\]", re.I)


@dataclass(frozen=True)
class MarkdownPrompt:
    source: str

    def compose(self, duration: float | None, sound_effects: bool) -> str:
        """Keep editable Chinese section names. Only level-one titles are local notes."""
        if AGENT_TEMPLATE in self.source:
            raise ValueError("Agent 模板仅供编写提示词，请改用单镜头成稿")
        lines = []
        last = 0.0
        for number, raw in enumerate(self.source.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("# "):
                continue
            if line.startswith("音效｜"):
                if sound_effects:
                    lines.append(line)
                continue
            if line.startswith("["):
                match = _RANGE.fullmatch(line)
                if not match:
                    raise ValueError(f"第 {number} 行请单独写 [0–2秒｜动作名]")
                start, end = map(float, match.group(1, 2))
                if start != last or not math.isfinite(end) or end <= start:
                    raise ValueError(f"第 {number} 行时间段须从 {last:g} 秒开始并递增")
                if duration is not None and end > duration:
                    raise ValueError(f"第 {number} 行超出单镜头时长 {duration:g} 秒")
                last = end
            lines.append(line)
        if not any(not line.startswith(("【", "[", "音效｜", "备注：")) for line in lines):
            raise ValueError("请在标题下填写镜头正文")
        return "\n".join(lines)


_AUDIO_NOTE = re.compile(
    r"(?:备注[ \t]*[:：-]?[ \t]*)?(?:仅|不)生成音效[ \t]*[,，][ \t]*不生成音乐[。.]?[ \t]*$",
    re.MULTILINE,
)


def video_prompt(prompt: str | dict | MarkdownPrompt, *, sound_effects: bool = True,
                 duration: float | None = None) -> str:
    """Render either a shot or existing prose, preserving the latter for resumable quotes."""
    if duration is not None and (not math.isfinite(duration) or duration <= 0):
        raise ValueError("单镜头时长须为正数")
    if isinstance(prompt, MarkdownPrompt):
        prompt = prompt.compose(duration, sound_effects)
    elif not isinstance(prompt, str):
        prompt = Shot.model_validate(prompt).compose(duration, sound_effects)
    if AGENT_TEMPLATE in prompt:
        raise ValueError("Agent 模板仅供编写提示词，请改用单镜头成稿")
    body = _AUDIO_NOTE.sub("", prompt.replace("\r\n", "\n")).strip()
    if not body:
        raise ValueError("声音备注之外还需填写镜头提示词")
    note = "仅生成音效，不生成音乐" if sound_effects else "不生成音效，不生成音乐"
    text = f"{body}\n备注：{note}"
    if len(text) > 3400:
        raise ValueError("镜头提示词含声音备注后不能超过 3400 字符")
    return text
