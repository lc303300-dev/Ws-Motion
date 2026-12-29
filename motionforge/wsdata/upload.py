"""Transfer one validated WsData archive to a private SFTP folder."""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

from motionforge.io import file_digest, file_version
from .archive import ROOT, local, verify

HOST = "macmini-ts"
PACKAGE_ID = re.compile(r"pkg_[a-f0-9]{32}")


def batch(folder, host, remote, *commands):
    # All SFTP operands are generated internally. Never interpolate local user paths.
    args = ["sftp", "-b", "-", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
            "-oUpdateHostKeys=no", "-oClearAllForwardings=yes", "-oConnectTimeout=10",
            "-oServerAliveInterval=15", "-oServerAliveCountMax=3", host]
    data = "\n".join([f"cd {remote}", *commands, "bye", ""]).encode("ascii")
    try:
        result = subprocess.run(args, input=data, capture_output=True, cwd=folder, timeout=600,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("SFTP 超时，请复核同一归档的回读结果") from exc
    if result.returncode:
        error = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise RuntimeError("SFTP 失败，" + (error[-1][:240] if error else "请检查 SSH 和目标目录"))


def upload(package, *, host, check=False, root=ROOT, expected_id=None, expected_digest=None):
    if host != HOST:
        raise ValueError("只接受已配置的 Mac mini SSH 别名")
    path = local(Path(package).absolute(), root)
    if path.suffix != ".wsdata":
        raise ValueError("请指定单个 .wsdata 包")
    remote = "WsData/checks" if check else "WsData/inbox"
    parent = root / "outputs"
    if parent.resolve() != parent:
        raise ValueError("临时目录不允许使用链接")
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".wsdata-send-") as work:
        folder = Path(work)
        copy = folder / "source.wsdata"
        before = file_version(path.stat())
        shutil.copyfile(path, copy)
        checked = verify(copy, root=root)
        ident = checked["packageId"]
        if not isinstance(ident,str) or not PACKAGE_ID.fullmatch(ident):
            raise ValueError("归档编号不符合规范")
        digest = file_digest(copy)
        if ((expected_id is not None and ident != expected_id)
                or (expected_digest is not None and digest != expected_digest)):
            raise ValueError("归档与排队时不一致，未上传")
        if file_version(path.stat()) != before or file_digest(path) != digest:
            raise ValueError("归档在准备上传时发生变化")
        from . import https
        key = https.credential(root)
        if key:
            return dict(https.send(copy, key, remote.split("/")[-1], ident, digest),
                        unredacted=checked.get("unredacted", False))
        final = ident + ".wsdata"
        pending = "." + uuid4().hex + ".part"

        def run(*commands):
            batch(folder, host, remote, *commands)

        def matches(name):
            other = folder / name
            return (other.is_file() and other.stat().st_size == checked["bytes"]
                    and file_digest(other) == digest)

        # Missing is allowed. Refuse to overwrite a different package, even in a race.
        cleanup = False
        run(f"-get {final} existing")
        if (folder / "existing").exists():
            if not matches("existing"):
                raise ValueError("Mac mini 同编号归档与本地不同，保留双方文件")
            action = "reused"
        else:
            try:
                run(f"put source.wsdata {pending}", f"chmod 600 {pending}", f"get {pending} staged")
                if not matches("staged"):
                    raise ValueError("临时文件回读不一致，未发布")
                # SFTP hard-link publication fails if the destination already exists.
                run(f"ln {pending} {final}", f"get {final} published")
                if not matches("published"):
                    raise ValueError("正式文件回读不一致，请核查服务器上的同名文件")
                action = "uploaded"
            finally:
                try:
                    run(f"rm {pending}")
                except (OSError, RuntimeError):
                    cleanup = True
        result = dict(ok=True, action=action, host=host, remote=f"~/{remote}/{final}",
                      packageId=ident, sha256=digest, bytes=checked["bytes"], readback=True,
                      unredacted=checked.get("unredacted", False))
        if cleanup:
            result["cleanupPending"] = f"~/{remote}/{pending}"
        return result
