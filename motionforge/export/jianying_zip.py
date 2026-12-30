"""Portable Jianying delivery with bundled originals or a verified relink list."""
import csv
import hashlib
import io
import json
import math
import tempfile
import zipfile
from fractions import Fraction
from pathlib import Path

import av

from motionforge.core import cut_color
from motionforge.core.animation import source_time
from motionforge.core.media_video import video_clock
from motionforge.export.archives import ArchiveWriter
from motionforge.export.interchange import instances
from motionforge.export.jianying import create_draft
from motionforge.export.native_grade import editing_copy
from motionforge.io import file_digest, publish_new
from motionforge.versions import delivery_for, version_name


def _rate(fps):
    value = Fraction(fps).limit_denominator(100000)
    return [value.numerator, value.denominator]


def _table(project, root):
    rows = io.StringIO()
    writer = csv.writer(rows)
    writer.writerow(["片段", "序列入点秒", "序列出点秒", "原片名", "原片入点秒", "原片出点秒", "倍速", "时间处理"])
    files, sources = {}, {}
    for use in sorted(instances(project), key=lambda x:x.start):
        if use.layer.type != "video":
            continue
        layer = use.layer
        if layer.assetId not in files:
            path = cut_color.original(root, project.assets[layer.assetId])
            files[layer.assetId] = path, *video_clock(path)[1:]
        path, duration, rate = files[layer.assetId]
        start = source_time(layer, use.start-use.origin, duration, rate)
        if layer.timeRemap or layer.loop:
            end = source_time(layer, use.end-use.origin, duration, rate)
            mode = "时间重映射" if layer.timeRemap else "循环"
        else:
            end = start + (use.end-use.start)*layer.playbackRate
            mode = "倒放" if layer.playbackRate < 0 else ""
            if layer.playbackRate == 0 or end < -1e-7 or (duration and end > duration + .001):
                mode += "定格"
            end = max(0., min(duration, end) if duration else end)
        writer.writerow(["'"+use.path, use.start, use.end, "'"+path.name, round(start, 8),
                         round(end, 8), "" if layer.timeRemap else layer.playbackRate, mode])
        info = sources.setdefault(path, dict(name=path.name, seconds=duration, fps=_rate(rate), uses=[]))
        entry = dict(useId=use.path, assetId=layer.assetId, timelineSeconds=[use.start, use.end],
                     sourceSeconds=[start, end], speed=None if layer.timeRemap else layer.playbackRate,
                     timing=mode, availableFrames=None)
        if duration and not mode and layer.playbackRate > 0:
            factor = project.meta.fps / layer.playbackRate
            entry["availableFrames"] = [max(0, math.floor(v*factor + 1e-7)) for v in (start, duration-end)]
        info["uses"].append(entry)
    return rows.getvalue(), sources


# Static script only. Never interpolate titles or user-controlled paths into executable code.
_RELINK = r"""
$ErrorActionPreference = 'Stop'
function Get-WsMotionDigest([string]$FilePath) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $inputFile = [IO.File]::OpenRead($FilePath)
        try { return [BitConverter]::ToString($sha.ComputeHash($inputFile)).Replace('-', '') }
        finally { $inputFile.Dispose() }
    }
    finally { $sha.Dispose() }
}
$folder = Join-Path $PSScriptRoot 'Draft-CODE'
$content = Join-Path $folder 'draft_content.json'
$meta = Join-Path $folder 'draft_meta_info.json'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$root = $PSScriptRoot.Replace('\','/').TrimEnd('/')
$path = $root + '/Draft-CODE'
$data = [IO.File]::ReadAllText($content, $utf8)
$info = [IO.File]::ReadAllText($meta, $utf8)
if (!$info.Contains('"draft_fold_path": "Draft-CODE"')) { throw '仅适用于首次打开前的新草稿' }
$manifest = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'media-manifest.json'), $utf8))
if ((Get-WsMotionDigest $content) -ne $manifest.contentSha256 -or
    (Get-WsMotionDigest $meta) -ne $manifest.metaSha256) { throw '草稿已改变，请勿覆盖手动修改' }
foreach ($item in $manifest.files) {
    if ($item.path -notmatch '^Resources/(?:Originals/)?[^/\\:]+$') { throw '无效的原片位置' }
    $source = Join-Path $folder $item.path
    if (!(Test-Path -LiteralPath $source -PathType Leaf) -or
        (Get-Item -LiteralPath $source).Length -ne $item.bytes -or
        (!$item.included -and (Get-WsMotionDigest $source) -ne $item.sha256)) {
        throw ('缺少原片或内容不符，请核对 ' + $item.path)
    }
}
$data = $data.Replace('"path": "Resources/', '"path": "'+$path+'/Resources/')
$info = $info.Replace('"file_Path": "Resources/', '"file_Path": "'+$path+'/Resources/')
$info = $info.Replace('"draft_fold_path": "Draft-CODE"', '"draft_fold_path": "'+$path+'"')
$info = $info.Replace('"draft_root_path": "."', '"draft_root_path": "'+$root+'"')
[IO.File]::WriteAllText($content,$data,$utf8)
[IO.File]::WriteAllText($meta,$info,$utf8)
Write-Host '素材路径已更新'
"""
_GUIDE = """退出剪映专业版，将 Draft 文件夹、media-manifest.json 和 relink.ps1 并排解压到剪映草稿保存目录。不要改名或覆盖其他草稿。
Windows 首次打开前，右键 relink.ps1，选择使用 PowerShell 运行，再启动剪映。
如无法运行或提示素材缺失，在剪映中重新链接到草稿内 Resources 文件夹。字体请在剪映中下载思源中宋。
图文按层保留位移、缩放和透明度，字幕及音轨可编辑。烘焙画面需回源修改。
media-manifest.json 记录原片身份、源与时间线秒区间及按工程帧率估算的前后余量。实际拉长后请核对时间和调色。
若有 aligned-sources.json，时间线已引用对齐到 24 fps 的无重编码副本，原片与副本的路径见该文件。
片段调节数值按剪映量程换算。若 LUT 名称显示无，请按 clip-grades.json 从 Resources/LUT 导入对应文件。
曲线效果合入片段 LUT，若需调整控制点，请回到 WsMotion 修改后重新导出。
"""
_FULL = "包含引用的完整原片和剪点之外的画面及原声，请确认分享范围。\n"
_LIGHT = """不含引用的原始视频，仍含独立音轨、图文、烘焙画面和调色资源。
运行 relink.ps1 前，按 media-manifest.json 的 files 清单将已有原片复制到 Draft 文件夹内的 path 位置。
若 Resources 文件夹不存在请新建。原片重名时请按清单分别命名，脚本按大小和 SHA-256 核验每个文件。
"""


def _pack(folder, target, table, cancel, report, settings, *, originals, sources, manifest):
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
        guide = _FULL if manifest["includeMedia"] else _LIGHT
        archive.writestr("使用说明.txt", (guide + _GUIDE).replace("Draft ", name + " ").encode("utf-8-sig"))
        archive.writestr("镜头对照.csv", table.encode("utf-8-sig"))
        if settings:
            archive.writestr("neural-settings.json", json.dumps(settings, ensure_ascii=False, indent=2))
        archive.writestr("relink.ps1", _RELINK.replace("CODE", code).encode("utf-8-sig"))
        archive.write(folder / "draft_cover.jpg", name + "/draft_cover.jpg")
        grades = folder.parent / "clip-grades.json"
        if grades.exists():
            archive.write(grades, "clip-grades.json")
        paths, used = {}, set()
        items = []
        for kind in ("videos", "audios", "effects"):
            for item in data["materials"].get(kind, []):
                if kind == "effects" and item.get("type") != "lut":
                    continue
                src, sep, extra = item["path"].partition(";") if kind == "effects" else (item["path"], "", "")
                items.append((Path(src), item, kind, sep + extra))
        for info, source in originals:
            items.append((source, {}, "original", ""))
        writer = ArchiveWriter((src for src, *_ in items), cancel, report)
        omitted = set() if manifest["includeMedia"] else sources.keys() & writer.sources.files.keys()
        if not manifest["includeMedia"]:
            for src, _, kind, _ in items:
                if kind == "videos" and src not in omitted and src.parent != folder.parent / "graphics":
                    raise ValueError("无法辨认视频来源，未交付轻量包。")
                if kind == "audios":
                    # An audio track may reference the full camera file.
                    with av.open(str(src), options={"protocol_whitelist": "file"}) as media:
                        if media.streams.video:
                            raise ValueError("音轨引用视频文件，请先使用独立音频。未交付轻量包。")
            writer.total -= sum(writer.sources.files[src].st_size for src in omitted)
        metadata = archive.namelist()
        for src, item, kind, suffix in items:
            if src not in paths:
                filename = src.name
                while filename.casefold() in used:
                    filename = "_" + filename
                used.add(filename.casefold())
                if kind == "effects":
                    filename = "LUT/" + filename
                elif kind == "original":
                    filename = "Originals/" + filename
                paths[src] = "Resources/" + filename
                if src not in omitted:
                    writer.copy(archive, src, name + "/" + paths[src])
                if src in sources:
                    record = dict(sources[src], path=paths[src], included=src not in omitted,
                                  bytes=writer.sources.files[src].st_size)
                    if src in omitted:
                        record.update(sha256=file_digest(src, cancel))
                    else:
                        record.update(crc32=writer.written[name + "/" + paths[src]][2])
                    manifest["files"].append(record)
            item["path"] = paths[src] + suffix
        if originals:
            aligned = [dict(info, original=paths[source], file=paths[folder.parent / "graphics" / info["file"]])
                       for info, source in originals]
            metadata.append("aligned-sources.json")
            archive.writestr(metadata[-1], json.dumps(aligned, ensure_ascii=False, indent=2))
        for group in meta.get("draft_materials",[]):
            for entry in group.get("value",[]):
                if "file_Path" in entry:
                    entry["file_Path"]=paths[Path(entry["file_Path"])]
        report("finalizing")
        for kind, obj in (("content", data), ("meta_info", meta)):
            metadata.append(f"{name}/draft_{kind}.json")
            raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
            manifest["contentSha256" if kind == "content" else "metaSha256"] = hashlib.sha256(raw).hexdigest()
            archive.writestr(metadata[-1], raw,
                             compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)
        metadata.append("media-manifest.json")
        archive.writestr(metadata[-1], json.dumps(manifest, ensure_ascii=False, indent=2))
    writer.verify(target, metadata=metadata)


def export_zip(path, project, report, cancel, publish, *, target=None, originals_only=False, include_media=True):
    if type(include_media) is not bool:
        raise ValueError("请明确是否包含原片。")
    source_digest = hashlib.sha256(project.model_dump_json().encode("utf-8")).hexdigest()
    project, settings = editing_copy(project, originals_only)
    root = path.parent.resolve()
    delivery = target.parent if target else delivery_for(path)
    delivery.mkdir(parents=True, exist_ok=True)
    cache = root / ".cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temp, tempfile.TemporaryDirectory(dir=delivery, prefix=".studio-") as staging:
        work = Path(temp)
        table, sources = _table(project, root)
        cancel()
        draft = create_draft(path, snapshot=project, delivery=work, cancel=cancel, portable=True)
        if draft["alignedSources"] and not include_media:
            raise ValueError("此版包含帧率对齐副本，直接重连原片会改变时间。未交付轻量包。")
        isolated = set(draft["isolatedLayers"])
        for info in sources.values():
            for use in info["uses"]:
                if use["useId"] in isolated:
                    use.update(availableFrames=None, timing="烘焙画面")
        folder = Path(draft["folder"])
        target = target or delivery / f"剪映工程-{folder.parent.name}.zip"
        pending = Path(staging) / "draft.zip"
        originals = [(info, cut_color.original(root, project.assets[info["assetId"]]))
                     for info in draft["alignedSources"]]
        manifest = dict(schemaVersion=1, source="native", version=version_name(path) or "主版",
                        snapshotSha256=source_digest, draftId=draft["id"], includeMedia=include_media,
                        fps=_rate(project.meta.fps), durationSeconds=draft["duration"], interval="[in,out)",
                        isolatedLayers=draft["isolatedLayers"], neuralSettingsOnly=bool(settings), files=[])
        _pack(folder, pending, table, cancel, report, settings, originals=originals, sources=sources,
              manifest=manifest)
        cancel()
        publish()
        if target.exists():
            raise FileExistsError("打包期间出现同名文件，请更换名称")
        publish_new(pending, target)
        return dict(output=str(target), shots=draft["shots"], subtitles=draft["subtitles"],
                    includeMedia=include_media, requiresRelink=sum(not row["included"] for row in manifest["files"]),
                    draftId=draft["id"], manifest="media-manifest.json", hostVerified=False,
                    tracks=draft["tracks"], neuralShots=draft["neuralShots"],
                    neuralSettings="neural-settings.json" if settings else None,
                    isolatedLayers=draft["isolatedLayers"], alignedSources=draft["alignedSources"],
                    audioFades=draft["audioFades"])
