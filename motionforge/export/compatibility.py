"""One set of feature-loss checks shared by export and the read-only preflight."""
from motionforge.schema.temporal import has_temporal

EDITORS = ("ae", "premiere", "jianying")


def unsupported(project, route):
    reasons = []
    if route in EDITORS:
        if has_temporal(project):
            reasons.append("二维快门或双源转场需要本机合成，无法按原效果输出为可编辑轨道")
        if any(t.syncLayerId for t in project.audio.tracks):
            reasons.append("跟随画面变速的同期声需先混成独立音轨")
        if any(t.bandDuck for t in project.audio.tracks):
            reasons.append("当前目标工程无法还原分频让位，请先混音")
        if route == "ae" and any(t.gainEnvelope or t.duckEnvelope for t in project.audio.tracks):
            reasons.append("AE 交接不能保留音量包络，请先混音")
    return reasons


def require_editable(project, route):
    errors = unsupported(project, route)
    if errors:
        raise ValueError(f"{route} · "+" / ".join(errors))
