"""Portable, self-contained Jianying delivery from a Studio snapshot."""
import csv
import io
import json
import tempfile
import zipfile
import zlib
from pathlib import Path

from motionforge.core import cut_color
from motionforge.export.jianying import create_draft
from motionforge.export.native_grade import check_editable
from motionforge.versions import delivery_for


def _table(project, root):
    rows = io.StringIO()
    writer = csv.writer(rows)
    writer.writerow(["片段", "序列入点秒", "序列出点秒", "原片名", "原片入点秒", "原片出点秒", "倍速"])
    files = {}
    for layer in sorted(project.compositions["main"].layers, key=lambda x:x.start):
        if layer.type != "video" or not layer.enabled:
            continue
        if layer.assetId not in files:
            files[layer.assetId] = cut_color.original(root, project.assets[layer.assetId])
        end = layer.out or project.meta.duration
        writer.writerow(["'"+layer.id, layer.start, end, "'"+files[layer.assetId].name, layer.mediaStart,
                         round(layer.mediaStart+(end-layer.start)*layer.playbackRate, 8), layer.playbackRate])
    return rows.getvalue()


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
$info = $info.Replace('"file_Path": "Resources/', '"file_Path": "'+$path+'/Resources/')
$info = $info.Replace('"draft_fold_path": "Draft-CODE"', '"draft_fold_path": "'+$path+'"')
$info = $info.Replace('"draft_root_path": "."', '"draft_root_path": "'+$root+'"')
[IO.File]::WriteAllText($content,$data,$utf8)
[IO.File]::WriteAllText($meta,$info,$utf8)
Write-Host '素材路径已更新'
"""
_GUIDE = """退出剪映专业版，将 Draft 文件夹和 relink.ps1 并排解压到剪映草稿保存目录。不要改名或覆盖其他草稿。
Windows 首次打开前，右键 relink.ps1，选择使用 PowerShell 运行，再启动剪映。
如无法运行或提示素材缺失，在剪映中重新链接到草稿内 Resources 文件夹。字体请在剪映中下载思源中宋。
包含引用的完整原片和剪点之外的画面及原声，请确认分享范围。图文为分组静帧，字幕及音轨可编辑。
片段调节数值按剪映量程换算。若 LUT 名称显示无，请按 clip-grades.json 从 Resources/LUT 导入对应文件。
曲线效果合入片段 LUT，若需调整控制点，请回到 WsMotion 修改后重新导出。
"""


def _pack(folder, target, table, cancel, report):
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
    written = {}
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("使用说明.txt", _GUIDE.replace("Draft ", name + " ").encode("utf-8-sig"))
        archive.writestr("镜头对照.csv", table.encode("utf-8-sig"))
        archive.writestr("relink.ps1", _RELINK.replace("CODE", code).encode("utf-8-sig"))
        archive.write(folder / "draft_cover.jpg", name + "/draft_cover.jpg")
        manifest = folder.parent / "clip-grades.json"
        if manifest.exists():
            archive.write(manifest, "clip-grades.json")
        paths, used = {}, set()
        media = [m for k in ("videos","audios") for m in data["materials"][k]]
        total = sum(src.stat().st_size for src in {Path(m["path"]) for m in media})
        done = 0
        for kind in ("videos", "audios", "effects"):
            for item in data["materials"].get(kind, []):
                if kind == "effects" and item.get("type") != "lut":
                    continue
                cancel()
                src = Path(item["path"].split(";",1)[0] if kind=="effects" else item["path"])
                if src not in paths:
                    filename = src.name
                    while filename.casefold() in used:
                        filename = "_" + filename
                    used.add(filename.casefold())
                    if kind=="effects":
                        filename = "LUT/"+filename
                    paths[src] = "Resources/" + filename
                    arcname = name + "/" + paths[src]
                    crc = 0
                    size = 0
                    with src.open("rb") as reader, archive.open(arcname,"w",force_zip64=True) as out:
                        while block := reader.read(8*1024**2):
                            cancel()
                            crc = zlib.crc32(block, crc)
                            size += len(block)
                            out.write(block)
                            done += len(block)
                            report("rendering",min(done,total),total)
                    written[arcname] = (size, crc & 0xFFFFFFFF)
                item["path"] = paths[src]+(";" + item["path"].partition(";")[2] if kind=="effects" else "")
        for group in meta.get("draft_materials",[]):
            for entry in group.get("value",[]):
                if "file_Path" in entry:
                    entry["file_Path"]=paths[Path(entry["file_Path"])]
        report("finalizing")
        for kind, obj in (("content", data), ("meta_info", meta)):
            archive.writestr(f"{name}/draft_{kind}.json", json.dumps(obj, ensure_ascii=False, indent=2))
    return written


def export_zip(path, project, report, cancel, publish, *, target=None):
    root = path.parent.resolve()
    delivery = target.parent if target else delivery_for(path)
    delivery.mkdir(parents=True, exist_ok=True)
    cache = root / ".cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temp, tempfile.TemporaryDirectory(dir=delivery, prefix=".studio-") as staging:
        work = Path(temp)
        check_editable(project)
        table = _table(project,root)
        cancel()
        draft = create_draft(path, snapshot=project, delivery=work)
        folder = Path(draft["folder"])
        target = target or delivery / f"剪映工程-{folder.parent.name}.zip"
        pending = Path(staging) / "draft.zip"
        written = _pack(folder, pending, table, cancel, report)
        report("verifying")
        with zipfile.ZipFile(pending) as archive:
            for i, entry in enumerate(archive.infolist()):
                report("verifying", i, len(archive.filelist))
                expected = written.get(entry.filename)
                if expected is not None:
                    size, crc = expected
                    if entry.file_size != size or (entry.CRC & 0xFFFFFFFF) != crc:
                        raise RuntimeError(f"剪映工程包校验失败：{entry.filename}")
                    if size > 2 * 1024 * 1024 and entry.compress_type == zipfile.ZIP_STORED:
                        continue
                with archive.open(entry) as stream:
                    while stream.read(1024**2):
                        cancel()
        publish()
        if target.exists():
            raise FileExistsError("打包期间出现同名文件，请更换名称")
        pending.rename(target)
        return dict(output=str(target), shots=draft["shots"], subtitles=draft["subtitles"],
                    tracks=draft["tracks"], neuralShots=0)
