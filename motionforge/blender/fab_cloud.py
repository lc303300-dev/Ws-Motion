"""Read-only Fab web client and bounded, single-file Megascans imports."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import tempfile
from urllib.parse import urlsplit, urlencode
from urllib.request import HTTPRedirectHandler, build_opener
from uuid import UUID
from zipfile import ZipFile, BadZipFile

from motionforge.io import atomic_json
from . import fab, fab_session

SELLER = "45ea3429-f62c-4f17-aa15-5bb9dfcd0079"
FORMATS = {"texture-set","fbx","gltf"}
MIB = 1024**2
ALLOWED = {".fbx",".glb",".gltf",".bin",".jpg",".jpeg",".png",".tif",".tiff",".exr",
           ".json",".txt",".webp",".ktx2",".tga",".hdr",".pdf",".xml",".mtl",".obj"}


def uid(value):
    try:
        return str(UUID(str(value)))
    except ValueError:
        raise ValueError("请传入完整的 Fab UUID") from None


def listing(row):
    if row.get("user",{}).get("uid") != SELLER:
        raise ValueError("来源不属于 Quixel Megascans")
    key = uid(row["uid"])
    images = [img for t in row.get("thumbnails",[]) for img in t.get("images",[])
              if img.get("url","").startswith("https://media.fab.com/")]
    preview = min(images,key=lambda img:abs(img.get("width",0)-640),default={}).get("url")
    return dict(uid=key,title=row["title"],url="https://www.fab.com/listings/"+key,
                thumbnail=preview.split("?")[0] if preview else None)


def search(get, query, limit, cursor=None):
    if not 1 <= limit <= 50:
        raise ValueError("单页 1–50 项")
    params = dict(seller="Quixel Megascans",q=" ".join(fab.keywords(query)),count=limit)
    if cursor:
        params["cursor"] = cursor
    page = get("/i/listings/search?"+urlencode(params))
    rows = [listing(row) for row in page["results"] if row.get("user",{}).get("uid")==SELLER]
    if rows:
        states = get("/i/users/me/listings-states?"+urlencode([("listing_ids",r["uid"]) for r in rows]))
        owned = {s["uid"]:s.get("acquired") for s in states}
        for row in rows:
            row["owned"] = owned.get(row["uid"])
    return dict(query=params["q"],results=rows,nextCursor=(page.get("cursors") or {}).get("next"))


def inspect(get, key):
    key = uid(key)
    base = "/i/listings/"+key
    item = listing(get(base))
    state = get("/i/users/me/listings-states/"+key)
    if item["uid"] != key or state.get("uid") != key:
        raise ValueError("Fab 返回的资产编号不一致")
    item.update(owned=state.get("acquired") is True, files=[])
    if item["owned"]:
        for group in get(base+"/asset-formats"):
            fmt = group["assetFormatType"]["code"]
            if fmt not in FORMATS:
                continue
            for file in group.get("files",[]):
                name = file["name"]
                if not name.lower().endswith(".zip"):
                    continue
                match = re.search(r"_(raw|high|mid|low|[1248]k)\.zip$",name,re.I)
                tier = match[1].lower() if match else "other"
                tier = {"8k":"raw","4k":"high","2k":"mid","1k":"low"}.get(tier,tier)
                item["files"].append(dict(fileId=uid(file["uid"]),format=fmt,quality=tier,
                                          name=name,bytes=int(file["fileSize"])))
    return item


def download_plan(get, key, file_id, max_bytes, fmt=None, quality=None):
    item = inspect(get,key)
    if not item["owned"]:
        raise ValueError("Fab 未确认当前账户持有该资产，已停止")
    if file_id:
        matches = [f for f in item["files"] if f["fileId"] == uid(file_id)]
    else:
        matches = [f for f in item["files"] if f["format"]==fmt and f["quality"]==quality]
    if len(matches) != 1:
        raise ValueError("请从 files 中选取该资产唯一的 --file-id")
    file = matches[0]
    if not 0 < file["bytes"] <= max_bytes:
        raise ValueError("文件为空或超出 --max-mib 限额")
    return item,file


def signed_url(get, item, file):
    base = f"/i/listings/{item['uid']}/asset-formats/{file['format']}/files/{file['fileId']}"
    for info in get(base+"/download-info")["downloadInfo"]:
        url = info.get("downloadUrl","")
        if info.get("type") == "binary" and valid_cdn(url):
            return url
    raise ValueError("Fab 未提供受支持的 Epic 直链")


def valid_cdn(url):
    p = urlsplit(url)
    return (p.scheme=="https" and p.hostname and p.hostname.endswith((".epicgamescdn.com",".epicgames.com",".fab.com"))
            and not p.username and not p.password and p.port in (None,443))


class EpicRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not valid_cdn(newurl):
            raise ValueError("下载重定向超出 Epic 域名")
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def transfer(url, dest, expected):
    if not valid_cdn(url):
        raise ValueError("下载来源不符合要求")
    sha = hashlib.sha256()
    total = 0
    try:
        with build_opener(EpicRedirect).open(url,timeout=60) as response, dest.open("xb") as out:
            while block := response.read(MIB):
                total += len(block)
                if total > expected:
                    raise ValueError("下载长度超出文件清单")
                sha.update(block)
                out.write(block)
    except Exception:
        raise ValueError("Epic 文件传输失败，未发布缓存。请检查网络与剩余空间") from None
    if total != expected:
        raise ValueError("下载不完整")
    return sha.hexdigest()


def unpack(archive, directory, max_bytes):
    with ZipFile(archive) as z:
        members = z.infolist()
        total = sum(entry.file_size for entry in members)
        if (not 0 < total <= max_bytes or len(members)>10000 or
                total+64*MIB > shutil.disk_usage(directory).free):
            raise ValueError("解压大小、文件数或磁盘空间异常")
        for entry in members:
            if entry.is_dir():
                continue
            name = entry.filename.replace(chr(92),"/")
            parts = name.split("/")
            if (any(s in ("",".","..") or ":" in s or s.endswith((" ",".")) or Path(s).is_reserved()
                    for s in parts) or stat.S_ISLNK(entry.external_attr>>16) or entry.flag_bits&1):
                raise ValueError("压缩包含不安全路径、链接或加密文件")
            if Path(name).suffix.lower() not in ALLOWED:
                continue
            target = directory.joinpath(*parts)
            target.parent.mkdir(parents=True,exist_ok=True)
            with z.open(entry) as src,target.open("xb") as dst:
                shutil.copyfileobj(src,dst,MIB)


def receive(item,file,url,root):
    folder = root/item["uid"]/file["format"]/file["quality"]
    if folder.exists() or folder.is_symlink():
        raise ValueError("该质量档已有文件，请先核对索引")
    root.parent.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(root.parent).free < file["bytes"]+64*MIB:
        raise ValueError("下载空间不足")
    with tempfile.TemporaryDirectory(dir=root.parent,prefix="incoming-") as temp:
        archive = Path(temp)/"asset.zip"
        sha = transfer(url,archive,file["bytes"])
        new = Path(temp)/item["uid"]/file["format"]/file["quality"]
        payload = new/"asset_extracted"
        payload.mkdir(parents=True)
        try:
            unpack(archive,payload,min(file["bytes"]*100,8192*MIB))
        except BadZipFile as exc:
            raise ValueError("ZIP 校验失败") from exc
        atomic_json(new/"metadata",dict(listing=dict(uid=item["uid"],title=item["title"]),
            isQuixel=True, fileId=file["fileId"], archiveSha256=sha, preview=item.get("thumbnail")))
        entry = fab.package(Path(temp).resolve(),new/"metadata")
        if (entry["conflicts"] or (file["format"]!="gltf" and "color" not in entry["maps"])
                or (file["format"]!="texture-set" and not entry["models"])):
            raise ValueError("解压结果缺少模型、底色或包含多套同名通道")
        folder.parent.mkdir(parents=True,exist_ok=True)
        new.rename(folder)
    return sha


def command(args,locations):
    if args.operation=="cloud":
        return fab_session.run(lambda get:search(get,args.query,args.limit,args.cursor))
    key = uid(args.query)
    if args.operation=="files":
        return fab_session.run(lambda get:inspect(get,key))
    if (args.file_id and (args.format or args.quality)) or (not args.file_id and not (args.format and args.quality)):
        raise ValueError("请指定 --file-id 或同时指定 --format 与 --quality")
    file_id = uid(args.file_id) if args.file_id else None
    if not 1 <= args.max_mib <= 4096:
        raise ValueError("--max-mib 范围为 1–4096")
    root = fab.CACHE/"downloads"
    def plan(get):
        item,file = download_plan(get,key,file_id,args.max_mib*MIB,args.format,args.quality)
        package_key = f"{key}/{file['format']}/{file['quality']}"
        for e in fab.index(locations)["entries"]:
            if e["key"]==package_key and e.get("fileId")==file["fileId"]:
                if e["conflicts"] or (file["format"]!="gltf" and "color" not in e["maps"]) or (
                        file["format"]!="texture-set" and not e["models"]):
                    raise ValueError("本地同号资产不完整，请检查缓存")
                return item,file,None
        return item,file,signed_url(get,item,file)
    item,file,url = fab_session.run(plan)
    if url:
        receive(item,file,url,root)
    doc = fab.index(list(dict.fromkeys([root,*locations])))
    return dict(owned=True,reused=not url,file=file,
                packages=[e["key"] for e in doc["entries"] if e.get("fileId")==file["fileId"]])
