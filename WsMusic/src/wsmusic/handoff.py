"""Neutral file handoff. No host process or preference changes."""

from pathlib import Path
import shutil
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED
from . import audio
from .host import TARGET, MANUAL
from .build import check, manifest, digest
from .score import read, save


def pack(root, target):
    if target.exists() or target.suffix.lower() != ".zip":
        raise ValueError("Specify a new .zip path")
    check(root)
    score = read(root / "score.json")
    b = read(root / "brief.json")
    palette = read(root / "template.json")
    rows = ["track,stem,midi,instrument,send_baked"]
    for t in score["tracks"]:
        name = t["id"]
        rows.append(f'{name},stems/{name}.wav,midi/{name}.mid,"{palette[t["preset"]]["live"]}",yes')
    guide = f"""# {b["id"]} · {TARGET} 文件交接

这是一套可导入的制作素材。音频由 WsMusic 离线渲染，实际后端与采样来源见 manifest.json。
轨道建议见 tracks.csv，音色映射仅供替换时参考。tempo.json 以四分音符为单位。

1. 新建 Set 并另存。起点 1.1.1，初速度 {score["tempo"][0][1]} BPM，拍号 {score["meter"][0][1]}/{score["meter"][0][2]}。按 tempo.json 核对变化。
2. 先单独试导一条 MIDI，分配乐器，核对开头四小节。要还原现有混音，把 stems 下所有 WAV 放在各自独立音轨，全部对齐 1.1.1，关闭 Warp 和自动淡变。空间返回已经分摊进各轨。
3. 各轨零增益相加可复原 premaster.wav。对比用的 master.wav、premaster.wav 和对应 MIDI 应静音。换音色时仅选一个同名声部发声。MIDI 不包含宿主设备、混音或全部演奏细节。
4. 在 Arrangement 选中从零到 {b["duration_samples"] / b["sample_rate"]:g} 秒，选择 Main 导出立体声 WAV，{b["sample_rate"]} Hz，24 bit，关闭归一化和循环，校验峰值。收集并保存 Set。原生版本此后为精修依据。
5. 在已安装 WsMusic 的终端执行 wsmusic return 解包目录 --wav 新混音.wav --source "{TARGET} 及实际插件清单" --out 全新目录。保留原始导出，切勿覆盖原工程。

[{TARGET} 文件及导出手册]({MANUAL})
"""
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        out = Path(tmp) / "music.zip"
        with ZipFile(out, "w", compression=ZIP_DEFLATED, compresslevel=2) as z:
            for row in read(root / "manifest.json")["files"]:
                z.write(root / row["path"], row["path"])
            for name in ("manifest.json", "qc.json", "review.md"):
                z.write(root / name, name)
            z.writestr("tracks.csv", "\n".join(rows))
            z.writestr("README.md", guide)
            import json

            z.writestr(
                "tempo.json", json.dumps({k: score[k] for k in ("tempo", "meter", "ppq")}, indent=2)
            )
        with ZipFile(out) as z:
            if z.testzip():
                raise ValueError("Corrupted archive")
        out.rename(target)
    return dict(package=str(target), sha256=digest(target))


def receive(root, wav, target, source):
    if target.exists():
        raise FileExistsError("Choose a new version")
    check(root)
    b = read(root / "brief.json")
    import json

    if wav.suffix.lower() != ".wav":
        raise ValueError("Return a WAV file")
    stream = json.loads(
        audio.run("ffprobe", "-v", "error", "-show_streams", "-of", "json", wav).stdout
    )["streams"]
    if (
        len(stream) != 1
        or stream[0]["codec_name"] != "pcm_s24le"
        or stream[0]["channels"] != 2
        or int(stream[0]["sample_rate"]) != b["sample_rate"]
    ):
        raise ValueError("Return a 24-bit stereo PCM WAV at project rate")
    original = digest(wav)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "return"
        stage.mkdir()
        for name in ["brief.json", "cues.json"]:
            shutil.copyfile(root / name, stage / name)
        # Canonical RIFF for Python 3.11 even when the DAW wrote WAVE_FORMAT_EXTENSIBLE
        audio.run(
            "ffmpeg",
            "-loglevel",
            "error",
            "-xerror",
            "-i",
            wav,
            "-c:a",
            "copy",
            "-f",
            "s24le",
            stage / "pcm",
        )
        import wave

        with wave.open(str(stage / "master.wav"), "wb") as f:
            f.setparams((2, 3, b["sample_rate"], 0, "NONE", ""))
            f.writeframes((stage / "pcm").read_bytes())
        (stage / "pcm").unlink()
        if original != digest(wav):
            raise ValueError("Source changed during return")
        audio.mp3(stage / "master.wav", stage / "preview.mp3")
        manifest(
            stage,
            b,
            "external PCM",
            dict(description=source, original_sha256=digest(wav)),
            "Verify host instrument rights",
        )
        qc = check(stage)
        save(stage / "qc.json", qc)
        (stage / "review.md").write_text("外部回传。机器检查见 qc.json，回听待确认。", encoding="utf-8")
        stage.rename(target)
    return qc