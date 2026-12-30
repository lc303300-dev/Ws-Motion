"""Build an offline Windows handoff from a verified original-media Jianying draft."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

BASE = "##_draftpath_placeholder_0E685133-18CE-45ED-8CB8-2904A212EC80_##/"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def payload(folder, output, library):
    receipt = read(folder.parent / "verified.json")
    content = folder / "draft_content.json"
    data = read(content)
    meta = read(folder / "draft_meta_info.json")
    if (not receipt["verified"] or receipt["mode"] != "originals"
            or Path(receipt["folder"]) != folder or digest(content) != receipt["contentSha256"]
            or receipt["id"] != data["id"] or meta["draft_id"] != data["id"]):
        raise ValueError("需要已核验且未经修改的原片草稿")
    if re.search(r"@(ID|TITLE|ROOT|FOLDER|NOW|BUNDLE|NAME\d+|PATH\d+)@", json.dumps([data, meta])):
        raise ValueError("工程文字包含交接包保留标记")
    data.update(id="@ID@", name="@TITLE@")
    meta.update(draft_id="@ID@", draft_name="@TITLE@", draft_fold_path="@FOLDER@",
                draft_root_path="@ROOT@", draft_cover="draft_cover.jpg",
                tm_draft_create="@NOW@", tm_draft_modified="@NOW@")
    mat = data["materials"]
    for item in mat["texts"]:
        label = json.loads(item["content"])
        for style in label["styles"]:
            if style.get("font"):
                style["font"]["path"] = ""
        item["content"] = json.dumps(label, ensure_ascii=False)
    files = {"draft_cover.jpg": folder / "draft_cover.jpg"}
    paths, used = {}, set()
    kinds = {".wav": "audio", ".png": "image", ".mp4": "video", ".mov": "video"}
    for item in mat["videos"] + mat["audios"]:
        src = Path(item["path"])
        if src not in paths:
            kind = kinds.get(src.suffix.lower())
            if not kind or src.name.casefold() in used:
                raise ValueError(f"不支持的素材格式或文件重名 {src.name}")
            used.add(src.name.casefold())
            rel = f"materials/{kind}/{src.name}"
            paths[src] = BASE + rel
            if kind != "video":
                files[rel] = src
        item["path"] = paths[src]
    for group in meta["draft_materials"]:
        for entry in group["value"]:
            if "file_Path" in entry:
                entry["file_Path"] = paths[Path(entry["file_Path"])]

    luts = {}
    for fx in mat["effects"]:
        if fx["type"] == "lut":
            src = Path(fx["path"].partition(";")[0])
            i = luts.setdefault(src, len(luts))
            fx.update(name=f"@NAME{i}@", path=f"@PATH{i}@")
        elif fx.get("path", "").endswith("/DefaultAdjustBundle"):
            fx["path"] = "@BUNDLE@"
    if not luts:
        raise ValueError("没有片段 LUT")
    previews = {}
    for row in read(library / "LutImportCfg.json"):
        cube = Path(row["path"])
        image = cube.with_suffix(".jpeg")
        if (cube.suffix.lower() == ".cube" and cube.is_file() and image.is_file()
                and all(p.resolve().is_relative_to(library.resolve()) for p in (cube, image))):
            previews[digest(cube)] = image
    for src, i in luts.items():
        preview = previews.get(digest(src))
        if not preview:
            raise ValueError(f"请先在制作端剪映导入 {src.name} 以生成预览图")
        files[f"Resources/LUT/look-{i}.cube"] = src
        files[f"Resources/LUT/look-{i}.jpeg"] = preview
    with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED, compresslevel=2) as archive:
        for rel, src in files.items():
            archive.write(src, rel)
        for key, obj in (("content", data), ("meta_info", meta)):
            body = json.dumps(obj, ensure_ascii=False).replace('"@NOW@"', '@NOW@')
            if re.search(r'[A-Za-z]:[/\\]', body):
                raise ValueError("仍含制作端绝对路径，请检查草稿")
            archive.writestr(f"draft_{key}.json", body)


def build(folder, target):
    from motionforge.studio.local_apps import require_enabled
    require_enabled("jianying")
    if target.exists() or target.suffix.lower() != ".exe":
        raise ValueError("请指定未占用的 .exe 文件名")
    title = target.stem
    if not re.fullmatch(r"[\w ·（）()-]{1,80}", title) or title != title.strip():
        raise ValueError("请使用简短的中文、字母、数字或连字符命名")
    library = Path(os.environ["LOCALAPPDATA"]) / "JianyingPro/User Data/Resources/Lut"
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        work = Path(tmp)
        payload(folder, work / "payload.zip", library)
        (work / "title.txt").write_text(title, encoding="utf-8")
        subprocess.run([str(csc), "/nologo", "/target:winexe", "/platform:x64", "/codepage:65001",
                        "/optimize+", "/r:System.IO.Compression.dll", "/r:System.Web.Extensions.dll",
                        "/r:System.Windows.Forms.dll", "/resource:payload.zip,payload", "/resource:title.txt,title",
                        "/out:handoff.exe", str(Path(__file__).resolve().with_name("JianyingHandoff.cs"))],
                       cwd=work, check=True, encoding="utf-8", env={**os.environ, "TEMP": tmp, "TMP": tmp})
        (work / "handoff.exe").rename(target)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="已核验的原片草稿文件夹")
    parser.add_argument("output", type=Path, help="新 .exe 路径，文件名将用作草稿名")
    args = parser.parse_args()
    build(args.folder.resolve(), args.output.resolve())
