"""One private stdio app-server per Studio lifespan. Only submit to a bound queue."""
import json
import os
import queue
import shutil
import subprocess
import threading
from functools import lru_cache
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]


class UnconfirmedSubmission(RuntimeError):
    """A queue write was attempted. Its acknowledgement was not received."""


@lru_cache(maxsize=1)
def _registered_cli(system_root):
    """Standard Windows accounts need not have permission to list WindowsApps."""
    shell = Path(system_root) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(shell), "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
         "(Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop).InstallLocation"],
        cwd=ROOT, capture_output=True, timeout=4, encoding="utf-8", errors="replace",
        check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for line in result.stdout.splitlines():
        location = Path(line.strip())
        if (location.is_absolute() and location.name.startswith("OpenAI.Codex_")
                and location.name.endswith("__2p2nqsd0c76g0")):
            cli = location / "app/resources/codex.exe"
            if cli.is_file():
                return cli
    # Only cache a successful discovery, so installing or repairing the app
    # while Studio is running does not require a Studio restart.
    raise FileNotFoundError("Codex desktop app unavailable")


def executable():
    configured = os.environ.get("CODEX_APP_RUNTIME_CLI_PATH", "").strip().strip('"')
    if configured:
        if Path(configured).is_file():
            return str(Path(configured).absolute())
        if not os.path.isabs(configured) and (installed := shutil.which(configured)):
            return str(Path(installed).absolute())
    found = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if found or os.name != "nt":
        return found
    # Launching Studio from Explorer does not inherit the desktop app's PATH.
    packages = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "WindowsApps"
    try:
        choices = (p for p in packages.glob("OpenAI.Codex_*__2p2nqsd0c76g0/app/resources/codex.exe")
                   if p.is_file())
        latest = max(choices, key=lambda p: p.stat().st_mtime_ns, default=None)
        if latest:
            return str(latest)
    except OSError:
        pass
    try:
        system = os.environ.get("SystemRoot", "C:/Windows")
        path = _registered_cli(system)
        if not path.is_file():
            _registered_cli.cache_clear()
            path = _registered_cli(system)
        return str(path)
    except (OSError, subprocess.SubprocessError):
        return None


@lru_cache(maxsize=4)
def supports_resume(exe):
    """Check help once. Never probe with a queue write."""
    try:
        result = subprocess.run([exe, "queue", "--help"], cwd=ROOT, capture_output=True, timeout=4,
                                encoding="utf-8", errors="replace",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return result.returncode == 0 and "--resume" in result.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def _read(process, replies):
    try:
        for line in process.stdout:
            try:
                packet = json.loads(line)
            except ValueError:
                continue
            if isinstance(packet, dict) and "id" in packet and "method" not in packet:
                replies.put(packet)
    except (ValueError, OSError):
        pass
    finally:
        replies.put(None)


class CodexQueue:
    def __init__(self, *, model_probe=None, studio_port=8765):
        self.model_probe = model_probe
        self.studio_port = studio_port
        self.lock = threading.Lock()
        self.process = None
        self.closed = False
        self.retry_after = 0
        self.resume_cli = None
        self.probed_cli = None
        self.queue_supported = True

    def _write(self, packet):
        self.process.stdin.write(json.dumps(packet, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def _request(self, method, params):
        key = str(uuid4())
        self._write(dict(id=key, method=method, params=params))
        answer = self.replies.get(timeout=5)
        if not answer or answer.get("id") != key:
            raise OSError("Codex connection lost")
        return answer

    def _stop(self):
        process, self.process = self.process, None
        if process is None:
            return
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        self.reader.join(timeout=1)
        process.stdout.close()

    def close(self):
        with self.lock:
            self.closed = True
            self._stop()

    def warm(self):
        with self.lock:
            return self._connect()

    def _read_only(self, method, params):
        """A closed pipe is safe to reconnect for reads, never for queue/add."""
        with self.lock:
            for attempt in range(2):
                if not self._connect():
                    raise OSError("无法启动本机 Codex，请检查安装路径和登录状态。")
                try:
                    reply = self._request(method, params)
                except (OSError, ValueError, queue.Empty) as exc:
                    self._stop()
                    if not attempt:
                        continue
                    raise OSError("连接超时，请重新连接本机 Codex。") from exc
                if "error" in reply:
                    code = (reply.get("error") or {}).get("code")
                    if code == -32601:
                        raise RuntimeError("当前 Codex 版本不支持此接口。")
                    raise RuntimeError("对话不可用，可能已归档或切换了账号。")
                return reply.get("result") or {}

    def thread_page(self, workspace=ROOT, *, search="", cursor=None):
        """Only offer interactive, non-archived chats in this account and workspace."""
        params = dict(cwd=str(workspace), archived=False, currentAccountOnly=True,
                      sortKey="updated_at", limit=50)
        if search:
            params["searchTerm"] = search
        if cursor:
            params["cursor"] = cursor
        result = self._read_only("thread/list", params)
        rows = []
        for row in result.get("data", []):
            if (not row.get("cwd") or row.get("ephemeral") or row.get("parentThreadId")
                    or row.get("archived") or row.get("canAcceptDirectInput") is False
                    or row.get("source") not in ("vscode", "cli", "appServer")):
                continue
            try:
                if Path(row["cwd"]).resolve() != workspace:
                    continue
                key = str(UUID(row["id"]))
                updated = int(row.get("updatedAt") or 0)
            except (KeyError, TypeError, ValueError, OSError):
                continue
            title = " ".join((row.get("name") or "").split())[:96] or "未命名对话"
            rows.append(dict(thread=key, title=title, updated=updated))
        following = result.get("nextCursor")
        return rows, following if following and following != cursor else None

    def check_thread(self, thread):
        # Avoid retrieving turns, queue contents, or previews for the UI.
        thread = str(UUID(thread))
        record = self._read_only("thread/read", dict(threadId=thread, includeTurns=False)).get("thread") or {}
        if record.get("id") != thread or record.get("archived") or record.get("canAcceptDirectInput") is False:
            raise RuntimeError("此对话不能接收消息，请切换对话。")
        self._read_only("thread/queue/list", dict(threadId=thread, limit=1))
        return record

    def contains_message(self, thread, message):
        """Positive proof after a lost ACK. Never expose, consume, or replay queued input."""
        # Each outgoing instruction contains the exact project token and a unique
        # receipt ID. An absent entry may already have been consumed by the agent.
        try:
            result = self._read_only("thread/queue/list", dict(threadId=str(UUID(thread)), limit=32))
            for entry in result.get("data", []):
                values = entry.get("input")
                if (isinstance(values, list) and len(values) == 1 and values[0].get("type") == "text"
                        and values[0].get("text") == message):
                    return True
        except (ValueError, OSError, RuntimeError, TypeError, AttributeError):
            pass
        return False

    def models(self):
        """List the signed-in account's visible models without starting a conversation."""
        with self.lock:
            if not self._connect():
                raise OSError("Codex unavailable")
            rows, cursor, seen = [], None, set()
            while cursor not in seen:
                seen.add(cursor)
                args = dict(limit=100, includeHidden=False)
                if cursor:
                    args["cursor"] = cursor
                try:
                    result = self._request("model/list", args).get("result") or {}
                except queue.Empty as exc:
                    self._stop()
                    raise OSError("Codex model list timed out") from exc
                rows.extend(result.get("data") or [])
                cursor = result.get("nextCursor")
                if not cursor:
                    return rows
            raise OSError("Incomplete Codex model list")

    def _connect(self):
        if self.closed or monotonic() < self.retry_after:
            return False
        if self.process and self.process.poll() is None:
            return True
        self._stop()
        exe, env = self.model_probe if self.model_probe else (executable(), None)
        if not exe:
            return False
        if not self.model_probe and exe != self.probed_cli:
            self.probed_cli = exe
            self.resume_cli = exe if supports_resume(exe) else None
            self.queue_supported = True
        try:
            self.process = subprocess.Popen(
                [exe, "app-server", "--stdio"], cwd=ROOT, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.replies = queue.Queue()
            self.reader = threading.Thread(target=_read, args=(self.process, self.replies), daemon=True)
            self.reader.start()
            hello = self._request("initialize", dict(clientInfo=dict(name="wsmotion", version="1.0"),
                                                     capabilities=dict(experimentalApi=True)))
            if "result" not in hello:
                raise OSError("Codex initialization failed")
            self._write({"method": "initialized", "params": {}})
            return True
        except (OSError, ValueError, queue.Empty):
            self._stop()
            self.retry_after = monotonic() + 3
            return False

    def submit(self, thread, message):
        """False means safe to use the old CLI. Never replay an unacknowledged write."""
        with self.lock:
            # The first click can beat Studio's asynchronous warmup. Connecting
            # may just have discovered a CLI which can wake a dormant chat.
            if not self.queue_supported or not self._connect() or self.resume_cli:
                return False
            try:
                reply = self._request("thread/queue/add", dict(
                    threadId=thread, clientUserMessageId=str(uuid4()),
                    input=[dict(type="text", text=message, text_elements=[])]))
            except (OSError, ValueError, queue.Empty) as exc:
                self._stop()
                raise subprocess.TimeoutExpired("thread/queue/add", 5) from exc
            if (reply.get("error") or {}).get("code") == -32601:
                self.queue_supported = False
                return False
            if not (reply.get("result") or {}).get("queuedSubmission"):
                if reply.get("error"):
                    raise RuntimeError("对话拒绝接收消息，请检查 Agent 连接。")
                raise UnconfirmedSubmission("未收到入队回执，请先核对对话。")
            return True
