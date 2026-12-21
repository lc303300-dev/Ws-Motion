"""Portable, self-contained Jianying delivery from a Studio snapshot."""
import csv
import io
import json
import tempfile
import zipfile
from pathlib import Path

from motionforge.export import cut_fx
from motionforge.export.jianying import create_draft, placement
from motionforge.schema.project import Asset
from motionforge.versions import delivery_for


def _plates(project, root, work, report, cancel):
    comp = project.compositions["main"]
    shots = sorted((l for l in comp.layers if l.enabled and l.type == "video"), key=lambda l: l.start)
    fps = project.meta.fps
    if not shots or fps != int(fps):
        raise ValueError("剪映交接需要视频主轨和整数帧率")
    effects = {}
    for layer, fx, start, end in cut_fx.ranges(project):
        if layer.id in effects or (start, end) != (round(layer.start*fps), round((layer.out or project.meta.duration)*fps)):
            raise ValueError(f"{layer.id} 请先在 AI 效果条边界分割片段")
        effects[layer.id] = fx
    last = 0
    for layer in shots:
        placement(layer, comp.width, comp.height)
        if layer.start < last:
            raise ValueError("剪映交接仅支持单层主画面，请先处理重叠镜头")
        last = layer.out or project.meta.duration
        if any(abs(t*fps - round(t*fps)) > 1e-5 for t in (layer.start, last)):
            raise ValueError(f"{layer.id} 剪点未对齐项目帧率")
    table = io.StringIO()
    rows = csv.writer(table)
    rows.writerow(["剪映素材", "序列入点秒", "序列出点秒", "原片名", "原片入点秒", "已应用倍速"])
    assets = {k: a for k, a in project.assets.items() if a.type != "video"}
    for i, layer in enumerate(shots):
        report("rendering", i, len(shots))
        fx = effects.get(layer.id)
        end = layer.out or project.meta.duration
        a, b = round(layer.start*fps), round(end*fps)
        key = f"shot-{i+1:04d}"
        while key in assets:
            key += "_"
        plate = work / (key + ".mp4")
        source = cut_fx.cut_color.original(root, project.assets[layer.assetId])
        rows.writerow([plate.name, layer.start, end, "'" + source.name, layer.mediaStart,
                       "曲线" if layer.timeRemap else layer.playbackRate])
        base = work / "input.mp4" if fx else plate
        dims = cut_fx.write_input(project, root, layer, a, b, base, None, cancel, delivery=not fx)
        if fx:
            cut_fx.enhance(work, base, plate, fx.settings, fx.amount, dims, b-a, cancel)
            if layer.finishMix is not None:
                from motionforge.export.cut_finish import refine
                with cut_fx._gpu:
                    refine(root, base, plate, layer.finishMix, dims, b-a, cancel)
            base.unlink()
        assets[key] = Asset(type="video", src=plate.relative_to(root).as_posix(), fps=fps, duration=(b-a)/fps)
        layer.assetId, layer.mediaStart, layer.playbackRate = key, 0, 1
        layer.timeRemap = layer.grade = layer.finishMix = None
        layer.loop = layer.reverseTrim = False
    project.assets = assets
    project.adjustments = []
    return table.getvalue(), len(effects)


# Static script only. Never interpolate titles or user-controlled paths into executable code.
_RELINK = r"""
$ErrorActionPreference = 'Stop'
$folder = Join-Path $PSScriptRoot 'Draft-CODE'
$content = Join-Path $folder 'draft_content.json'
$meta = Join-Path $folder 'draft_meta_info.json'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$root = $PSScriptRoot.Replace('\','/').TrimEnd('/')
$path = $root + '/Draft-CODE'
$data = [IO.File]::ReadAllText($content, $utf8)
$info = [IO.File]::ReadAllText($meta, $utf8)
if (!$info.Contains('"draft_fold_path": "Draft-CODE"')) { throw '仅适用于首次打开前的新草稿' }
$data = $data.Replace('"path": "Resources/', '"path": "'+$path+'/Resources/')
$info = $info.Replace('"draft_fold_path": "Draft-CODE"', '"draft_fold_path": "'+$path+'"')
$info = $info.Replace('"draft_root_path": "."', '"draft_root_path": "'+$root+'"')
[IO.File]::WriteAllText($content,$data,$utf8)
[IO.File]::WriteAllText($meta,$info,$utf8)
Write-Host '素材路径已更新'
"""
_GUIDE = """退出剪映专业版，将 Draft 文件夹和 relink.ps1 并排解压到剪映草稿保存目录。不要改名或覆盖其他草稿。
Windows 首次打开前，右键 relink.ps1，选择使用 PowerShell 运行，再启动剪映。
如无法运行或提示素材缺失，在剪映中重新链接到草稿内 Resources 文件夹。字体请在剪映中下载思源中宋。
仅包含选用区间。调色、变速及启用的增强已写入镜头。图文为分组静帧，淡入淡出简化，字幕及音轨可编辑。
"""


def _pack(folder, target, table, cancel):
    code = folder.parent.name
    name = "Draft-" + code
    data, meta = [json.loads((folder / f"draft_{k}.json").read_text(encoding="utf-8"))
                  for k in ("content", "meta_info")]
    meta.update(draft_fold_path=name, draft_root_path=".")
    for text in data["materials"]["texts"]:
        label = json.loads(text["content"])
        for style in label["styles"]:
            if style.get("font"):
                style["font"]["path"] = ""
        text["content"] = json.dumps(label, ensure_ascii=False)
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("使用说明.txt", _GUIDE.replace("Draft ", name + " ").encode("utf-8-sig"))
        archive.writestr("镜头对照.csv", table.encode("utf-8-sig"))
        archive.writestr("relink.ps1", _RELINK.replace("CODE", code).encode("utf-8-sig"))
        archive.write(folder / "draft_cover.jpg", name + "/draft_cover.jpg")
        paths = {}
        for kind in ("videos", "audios"):
            for item in data["materials"][kind]:
                cancel()
                src = Path(item["path"])
                if src not in paths:
                    filename = src.name if src.suffix.lower() == ".mp4" else f"media-{len(paths)}{src.suffix}"
                    paths[src] = "Resources/" + filename
                    archive.write(src, name + "/" + paths[src])
                item["path"] = paths[src]
        for kind, obj in (("content", data), ("meta_info", meta)):
            archive.writestr(f"{name}/draft_{kind}.json", json.dumps(obj, ensure_ascii=False, indent=2))


def export_zip(path, project, report, cancel, publish, *, target=None):
    root = path.parent.resolve()
    delivery = target.parent if target else delivery_for(path)
    delivery.mkdir(parents=True, exist_ok=True)
    cache = root / ".cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temp, tempfile.TemporaryDirectory(dir=delivery, prefix=".studio-") as staging:
        work = Path(temp)
        snapshot = project.model_copy(deep=True)
        table, enhanced = _plates(snapshot, root, work, report, cancel)
        report("finalizing")
        draft = create_draft(path, snapshot=snapshot, delivery=work)
        folder = Path(draft["folder"])
        target = target or delivery / f"剪映工程-{folder.parent.name}.zip"
        pending = Path(staging) / "draft.zip"
        _pack(folder, pending, table, cancel)
        report("verifying")
        with zipfile.ZipFile(pending) as archive:
            for i, entry in enumerate(archive.infolist()):
                report("verifying", i, len(archive.filelist))
                with archive.open(entry) as stream:
                    while stream.read(1024**2):
                        cancel()
        publish()
        if target.exists():
            raise FileExistsError("打包期间出现同名文件，请更换名称")
        pending.rename(target)
        return dict(output=str(target), shots=draft["shots"], subtitles=draft["subtitles"],
                    tracks=draft["tracks"], neuralShots=enhanced)
