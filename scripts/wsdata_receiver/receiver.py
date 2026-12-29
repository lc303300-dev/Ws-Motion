"""Single-process, upload-only endpoint behind the existing HTTPS tunnel."""
import hashlib
import os
import re
import shutil
import threading
import time
import tempfile
import zipfile
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
PREFIX = "/wsdata/v1"
DATA = Path("/data")
DEVICES = Path("/devices")
REGISTERED = Path("/registered")
CHUNK = 4 * 1024**2
MAX_SIZE = 2 * 1024**3
LOCK = threading.Lock()


def digest_header(request):
    value = request.headers.get("authorization", "")
    if not re.fullmatch(r"Bearer [a-f0-9]{64}", value):
        raise HTTPException(401)
    return hashlib.sha256(value[7:].encode("ascii")).hexdigest()


def device(request):
    key = digest_header(request)
    if (DEVICES / ("blocked-" + key[:16])).exists() or not (
            (DEVICES / key).is_file() or (REGISTERED / key).is_file()):
        raise HTTPException(401)
    return key


@app.get(PREFIX + "/health")
def health():
    return {"service": "wsdata", "version": 1}


@app.post(PREFIX + "/check")
def check(request: Request):
    return {"device": device(request)[:16], "ok": True}


@app.post(PREFIX + "/register")
def register(request: Request):
    if "authorization" not in request.headers:
        if not (DEVICES / "public-enrollment").is_file():
            raise HTTPException(401)
        invite = "public"
    else:
        invite = digest_header(request)
        if not (DEVICES / ("enroll-" + invite)).is_file():
            raise HTTPException(401)
    key = request.headers.get("x-device-digest", "")
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise HTTPException(400)
    if (DEVICES / ("blocked-" + key[:16])).exists():
        raise HTTPException(403)
    with LOCK:
        dest = REGISTERED / key
        if not dest.exists():
            if (DEVICES / key).exists():
                raise HTTPException(409)
            if sum(1 for _ in REGISTERED.iterdir()) >= 1000:
                raise HTTPException(429)
            with tempfile.NamedTemporaryFile("w", dir=REGISTERED, encoding="utf-8",
                                             delete=False, prefix=".pending-") as f:
                f.write(invite[:16])
            os.replace(f.name, dest)
    return {"device": key[:16], "ok": True}


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def valid_manifest(file, ident):
    # Never extract or decode uploaded media. Bound the manifest decompression.
    try:
        with zipfile.ZipFile(file) as z:
            info = z.getinfo("manifest.json")
            if info.file_size > 1024**2 or info.compress_type not in (0, 8):
                return False
            doc = json.loads(z.read(info))
            return (doc["package_id"] == ident and doc["format"] in
                    ("wsdata_local_1", "wsdata_local_2", "wsdata_local_3")
                    and {"snapshot.json", "parameters.json"} <= set(z.namelist()))
    except Exception:
        return False


def store(key, box, ident, sha, size, offset, body):
    folder = DATA / box
    registration = REGISTERED / key
    if registration.is_file() and registration.read_text(encoding="utf-8") == "public":
        # Untrusted senders never see or reserve names in the operator inbox.
        if not (DEVICES / "public-enrollment").is_file():
            raise HTTPException(403)
        folder = folder / "public" / key[:16]
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    final = folder / (ident + ".wsdata")
    partial = folder / f".{key}.{ident}.{sha}.part"
    with LOCK:
        action = "reused"
        if not final.exists():
            if offset == -1:
                for old in folder.glob(f".{key}.*.part"):
                    if time.time() - old.stat().st_mtime > 86400:
                        old.unlink()
            current = partial.stat().st_size if partial.exists() else 0
            if current < size:
                if offset != current:
                    return {"offset": current}
                if not body or offset + len(body) > size:
                    raise HTTPException(400)
                if shutil.disk_usage(folder).free < 5 * 1024**3 + len(body):
                    raise HTTPException(507)
                with partial.open("ab") as f:
                    os.chmod(partial, 0o600)
                    f.write(body)
                    f.flush()
                    os.fsync(f.fileno())
                current += len(body)
                if current < size:
                    return {"offset": current}
            if current != size or digest(partial) != sha or not valid_manifest(partial, ident):
                partial.unlink(missing_ok=True)
                raise HTTPException(422)
            try:
                os.link(partial, final)
                action = "uploaded"
            except FileExistsError:
                pass
        if final.stat().st_size != size or digest(final) != sha:
            raise HTTPException(409)
        partial.unlink(missing_ok=True)
        return dict(action=action, readback=True, sha256=sha, packageId=ident, bytes=size,
                    remote=final.relative_to(DATA).as_posix())


@app.post(PREFIX + "/{box}/{ident}")
async def receive(request: Request, box: str, ident: str):
    key = device(request)
    sha = request.headers.get("x-sha256", "")
    try:
        size = int(request.headers["x-size"])
        offset = int(request.headers["x-offset"])
        # A proxy may omit Content-Length for an empty offset query.
        length = int(request.headers.get("content-length", "0"))
    except (KeyError, ValueError):
        raise HTTPException(400)
    if (box not in ("inbox", "checks") or not re.fullmatch(r"pkg_[a-f0-9]{32}", ident)
            or not re.fullmatch("[a-f0-9]{64}", sha) or not 0 < size <= MAX_SIZE
            or not -1 <= offset < size or not 0 <= length <= CHUNK
            or (offset == -1) != (length == 0)):
        raise HTTPException(400)
    body = bytearray()
    async for block in request.stream():
        if len(body) + len(block) > length:
            raise HTTPException(400)
        body.extend(block)
    if len(body) != length:
        raise HTTPException(400)
    return await run_in_threadpool(store, key, box, ident, sha, size, offset, body)
