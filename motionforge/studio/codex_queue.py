"""One private stdio app-server per Studio lifespan. Only submit to a bound queue."""
import json
import os
import queue
import shutil
import subprocess
import threading
from pathlib import Path
from time import monotonic
from uuid import uuid4


def executable():
    return os.environ.get("CODEX_APP_RUNTIME_CLI_PATH") or shutil.which("codex.exe" if os.name == "nt" else "codex")


def _read(process, replies):
    try:
        for line in process.stdout:
            packet = json.loads(line)
            if "id" in packet and "method" not in packet:
                replies.put(packet)
    except (ValueError, OSError):
        pass
    finally:
        replies.put(None)


class CodexQueue:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.closed = False
        self.retry_after = 0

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
        exe = executable()
        if not exe:
            return False
        try:
            self.process = subprocess.Popen(
                [exe, "app-server", "--stdio"], cwd=Path(__file__).resolve().parents[2],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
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
            self.retry_after = monotonic() + 60
            return False

    def submit(self, thread, message):
        """False means safe to use the old CLI. Never replay an unacknowledged write."""
        with self.lock:
            if not self._connect():
                return False
            try:
                reply = self._request("thread/queue/add", dict(
                    threadId=thread, clientUserMessageId=str(uuid4()),
                    input=[dict(type="text", text=message, text_elements=[])]))
            except (OSError, ValueError, queue.Empty) as exc:
                self._stop()
                raise subprocess.TimeoutExpired("thread/queue/add", 5) from exc
            if (reply.get("error") or {}).get("code") == -32601:
                self._stop()
                self.retry_after = float("inf")
                return False
            if not (reply.get("result") or {}).get("queuedSubmission"):
                raise RuntimeError("未收到入队回执，请先核对对话。")
            return True
