"""Upload-only workstations. Never follow redirects with device credentials."""
import hashlib
import http.client
import json
import re
import secrets
from pathlib import Path

from motionforge.io import atomic_text, writer_lock
from .archive import ROOT, local

HOST = "data.wsstudio.cc"
PREFIX = "/wsdata/v1"
CHUNK = 4 * 1024**2


def settings(root):
    return root / ".motionforge" / "wsdata" / "device.key"


def enrollment(root):
    return settings(root).with_name("enroll.key")


def configured(root):
    return settings(root).is_file() or enrollment(root).is_file()


def public_invite(root):
    invite = enrollment(root)
    if not invite.is_file() or invite.resolve() != invite:
        return False
    try:
        return local(invite, root).read_text(encoding="utf-8").strip() == "public"
    except (OSError, ValueError):
        return False


def activate(root):
    target = settings(root)
    if target.parent.resolve() != target.parent:
        raise ValueError("WsData 目录不能为链接")
    with writer_lock(target.with_name("enable")):
        target.with_name("paused").unlink(missing_ok=True)
        if not configured(root):
            atomic_text(enrollment(root), "public")


def register(root):
    invite = enrollment(root)
    with writer_lock(invite):
        if not invite.exists():
            return
        if settings(root).exists():
            raise ValueError("设备已配对，请移除重复的登记文件")
        code = local(invite, root).read_text(encoding="utf-8").strip()
        if code != "public" and not re.fullmatch("[a-f0-9]{64}", code):
            raise ValueError("WsData 登记文件错误")
        pending = invite.with_name("pending.key")
        if not pending.exists():
            atomic_text(pending, secrets.token_hex(32))
        key = local(pending, root).read_text(encoding="utf-8").strip()
        if not re.fullmatch("[a-f0-9]{64}", key):
            raise ValueError("WsData 本机凭证格式错误")
        sha = hashlib.sha256(key.encode()).hexdigest()
        result = post(None if code == "public" else code, "/register", {"X-Device-Digest": sha})
        if result.get("device") != sha[:16] or result.get("ok") is not True:
            raise RuntimeError("WsData 登记失败")
        pending.replace(settings(root))
        invite.unlink()


def credential(root):
    file = settings(root)
    if not file.exists() and enrollment(root).exists():
        register(root)
    if not file.exists():
        return None
    value = local(file, root).read_text(encoding="utf-8").strip()
    if not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("WsData 设备凭证格式错误")
    return value


def post(key, route, headers=None, body=b""):
    connection = http.client.HTTPSConnection(HOST, timeout=100)
    try:
        connection.request("POST", PREFIX + route, body, {
            **({"Authorization": "Bearer " + key} if key else {}),
            "Content-Type": "application/octet-stream",
            **(headers or {})})
        response = connection.getresponse()
        if response.status == 401:
            raise RuntimeError("WsData 设备未授权")
        if response.status == 409:
            raise ValueError("Mac mini 同编号归档与本地不同，保留双方文件")
        if response.status == 422:
            raise ValueError("接收端拒绝了归档内容或摘要")
        if response.status != 200:
            raise RuntimeError(f"WsData HTTPS {response.status}")
        result = json.loads(response.read(4096))
        if not isinstance(result, dict):
            raise RuntimeError("无效的接收端响应")
        return result
    except (http.client.HTTPException, json.JSONDecodeError, UnicodeError) as exc:
        raise RuntimeError("WsData HTTPS 响应异常") from exc
    finally:
        connection.close()


def pair(file, root=ROOT):
    target = settings(root)
    invite = enrollment(root)
    replacing = not target.exists() and public_invite(root)
    if target.resolve() != target or (configured(root) and not replacing):
        raise ValueError("设备已配对或配置路径异常，未覆盖")
    key = Path(file).read_text(encoding="utf-8").strip()
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("无效的设备文件")
    result = post(key, "/check")
    if result.get("ok") is not True or result.get("device") != hashlib.sha256(key.encode()).hexdigest()[:16]:
        raise RuntimeError("设备验证失败")
    atomic_text(target, key)
    if replacing:
        invite.unlink(missing_ok=True)
        invite.with_name("pending.key").unlink(missing_ok=True)
    return dict(result, host=HOST, startup="latest")


def send(path, key, box, ident, sha):
    size = path.stat().st_size
    if not 0 < size <= 2 * 1024**3:
        raise ValueError("HTTPS 单包上限为 2 GiB")
    route = f"/{box}/{ident}"
    offset = -1
    with path.open("rb") as f:
        while True:
            if offset >= 0:
                f.seek(offset)
            body = b"" if offset == -1 else f.read(CHUNK)
            result = post(key, route, {"X-Size": str(size), "X-Offset": str(offset),
                                       "X-SHA256": sha}, body)
            if "offset" not in result:
                break
            next_offset = result["offset"]
            if type(next_offset) is not int or not offset < next_offset < size:
                raise RuntimeError("续传位置错误")
            offset = next_offset
    if (result.get("packageId") != ident or result.get("bytes") != size
            or result.get("readback") is not True or result.get("sha256") != sha
            or result.get("action") not in ("uploaded", "reused")):
        raise RuntimeError("远端回执校验失败")
    name = f"{box}/{ident}.wsdata"
    public = f"{box}/public/{hashlib.sha256(key.encode()).hexdigest()[:16]}/{ident}.wsdata"
    remote = result.get("remote", name)
    if remote not in (name, public):
        raise RuntimeError("远端目录与设备不匹配")
    return dict(ok=True, host=HOST, action=result["action"], readback=True,
                remote=f"~/WsData/{remote}", packageId=ident, sha256=sha, bytes=size)
