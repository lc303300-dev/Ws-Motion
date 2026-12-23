"""Workspace API pool shared by Studio Lite and the stdio MCP server."""

import json
import os
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, ValidationError

Category = Literal["video", "image", "audio"]
CATEGORIES = ("video", "image", "audio")
DREAMINA_ID = "dreamina-cli"
ATLAS_BASE = "https://api.atlascloud.ai"
ATLAS_TEST = "/public/v1/model-usage"
SETTINGS_PATH = Path(__file__).resolve().parents[2] / ".motionforge" / "api-settings.sqlite3"


class SettingsError(ValueError):
    pass


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SaveProvider(Command):
    action: Literal["save"]
    id: str | None = None
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["atlas", "http"]
    categories: list[Category] = Field(min_length=1, max_length=3)
    baseUrl: str = Field(default="", max_length=500)
    testPath: str = Field(default="", max_length=250)
    apiKey: SecretStr | None = Field(default=None, max_length=4096)


class ToggleProvider(Command):
    action: Literal["toggle"]
    enabled: bool = Field(strict=True)
    id: str


class ProviderAction(Command):
    action: Literal["delete", "test"]
    id: str


COMMAND = TypeAdapter(Annotated[SaveProvider | ToggleProvider | ProviderAction, Field(discriminator="action")])


def dreamina_executable() -> str | None:
    filename = "dreamina-canvas.exe" if os.name == "nt" else "dreamina-canvas"
    found = shutil.which(filename)
    if found:
        return str(Path(found).resolve())
    for directory in (Path.home() / "bin", Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        if found := shutil.which(filename, path=str(directory)):
            return str(Path(found).resolve())
    return None


def _dreamina_provider(available):
    return {"id": DREAMINA_ID, "name": "即梦 CLI", "kind": "dreamina", "categories": list(CATEGORIES),
            "managed": True, "available": available, "hasKey": False}


def _probe_dreamina(executable):
    if not executable:
        return _result(False, "未检测到即梦 CLI。")
    try:
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        for command in ("status", "account"):
            process = subprocess.run(
                [executable, "--non-interactive", "--format", "json", "auth", command],
                capture_output=True, text=True, encoding="utf-8", timeout=6, **options,
            )
            result = json.loads(process.stdout)
            if command == "status" and not result.get("data", {}).get("loggedIn"):
                return _result(False, "即梦 CLI 尚未登录。请在本机完成即梦登录后重试。")
            if process.returncode or not result.get("ok"):
                return _result(False, "即梦 CLI 无法验证账号连接。请检查登录状态和网络。")
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return _result(False, "即梦 CLI 未能完成连接检查。")
    return _result(True, "即梦 CLI 已登录，账号服务可访问。")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _result(ok, message):
    return {"ok": ok, "message": message}


def _api_key(provider):
    key = provider["apiKey"]
    if not key and provider["kind"] == "atlas":
        return os.environ.get("ATLASCLOUD_API_KEY", "").strip()
    return key


def _probe_http(provider):
    key = _api_key(provider)
    atlas = provider["kind"] == "atlas"
    if not key and atlas:
        return _result(False, "请先填写 Atlas Cloud 模型 API Key。")
    headers = {"Accept": "application/json"}
    if atlas:
        headers["User-Agent"] = "MotionForge/0.1"
        today = datetime.now(UTC).date()
        yesterday = today - timedelta(days=1)
        url = f"{ATLAS_BASE}{ATLAS_TEST}?start_date={yesterday}&end_date={today}&scope=self"
    else:
        url = provider["baseUrl"] + provider["testPath"]
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        request = Request(url, headers=headers)
        with build_opener(_NoRedirect).open(request, timeout=8) as response:
            code = response.status
    except HTTPError as error:
        code = error.code
        error.close()
    except (OSError, URLError, ValueError):
        return _result(False, "连接失败。请检查网络、HTTPS 地址和服务状态。")
    if 200 <= code < 300:
        return _result(True, f"连接成功（HTTP {code}）。")
    if code == 401:
        return _result(False, "凭证未通过验证（HTTP 401）。")
    if code == 403:
        return _result(False, "服务拒绝了测试请求（HTTP 403）。请检查网络访问限制和测试接口权限。")
    return _result(False, f"测试接口返回 HTTP {code}。请检查地址和测试路径。")


def _http_address(command):
    if command.kind == "atlas":
        return ATLAS_BASE, ATLAS_TEST
    base = command.baseUrl.rstrip("/")
    try:
        parsed = urlsplit(base)
        port = parsed.port
    except ValueError:
        raise SettingsError("请输入有效的 HTTPS API 地址。") from None
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment or port == 0 or re.search(r"[\s\\?#]", base)):
        raise SettingsError("API 地址须使用 HTTPS，且不能包含账号、查询参数或片段。")
    path = command.testPath
    if not path.startswith("/") or path.startswith("//") or re.search(r"[\s\\?#]", path):
        raise SettingsError("请填写以 / 开头的只读测试路径，例如 /models。")
    return base, path


def _public(doc, cli):
    pool = [{**{key: value for key, value in row.items() if key != "apiKey"},
             "hasKey": bool(_api_key(row)), "hasStoredKey": bool(row["apiKey"]), "managed": False, "available": True}
            for row in doc["pool"].values()]
    if cli or DREAMINA_ID in doc["enabled"]:
        pool.insert(0, _dreamina_provider(bool(cli)))
    for row in pool:
        row["enabled"] = row["id"] in doc["enabled"]
    return {"pool": pool}


class APISettings:
    def __init__(self, path=SETTINGS_PATH):
        self.path = path

    def _connect(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDONLY, 0o600)
        os.close(fd)
        connection = sqlite3.connect(self.path)
        try:
            connection.execute("PRAGMA secure_delete = ON")
            connection.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, document TEXT NOT NULL)")
        except sqlite3.Error:
            connection.close()
            raise
        return connection

    @staticmethod
    def _load(connection):
        row = connection.execute("SELECT document FROM settings WHERE id = 1").fetchone()
        doc = json.loads(row[0]) if row else {"pool": {}}
        if "enabled" not in doc:
            old = doc.pop("selected", {})
            # Most recently enabled wins. Preserve the old music provider.
            doc["enabled"] = list(dict.fromkeys(old[k] for k in ("audio", "video", "image") if old.get(k)))
        return doc

    def read(self):
        with closing(self._connect()) as connection:
            return _public(self._load(connection), dreamina_executable())

    def dreamina_command(self):
        with closing(self._connect()) as connection:
            if DREAMINA_ID not in self._load(connection)["enabled"]:
                raise SettingsError("请先在设置的 API 池中开启即梦 CLI。")
        cli = dreamina_executable()
        if not cli:
            raise SettingsError("未检测到即梦 CLI。")
        return cli

    def atlas_audio_key(self) -> SecretStr:
        with closing(self._connect()) as connection:
            doc = self._load(connection)
        provider = next((row for key in doc["enabled"] if (row := doc["pool"].get(key))
                         and row["kind"] == "atlas" and "audio" in row["categories"]), None)
        if not provider:
            raise SettingsError("请先在设置的 API 池中开启支持音频的 Atlas Cloud。")
        key = _api_key(provider)
        if not key:
            raise SettingsError("所选 Atlas Cloud 配置缺少模型 API Key。")
        return SecretStr(key)

    def execute(self, data, *, studio=False):
        try:
            command = COMMAND.validate_python(data)
        except ValidationError:
            raise SettingsError("API 设置参数有误。请检查字段和格式。") from None
        cli = dreamina_executable()
        if not studio and command.action == "toggle":
            raise SettingsError("请由用户在设置的 API 池中操作开关。")
        if command.action == "test":
            if not studio:
                with closing(self._connect()) as connection:
                    if command.id not in self._load(connection)["enabled"]:
                        raise SettingsError("该服务未开启。")
            if command.id == DREAMINA_ID:
                return _probe_dreamina(cli)
            with closing(self._connect()) as connection:
                row = self._load(connection)["pool"].get(command.id)
            if not row:
                raise SettingsError("找不到该 API 配置。")
            return _probe_http(row)
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            doc = self._load(connection)
            changed_id = self._update(doc, command, cli)
            connection.execute("INSERT OR REPLACE INTO settings VALUES (1, ?)", (json.dumps(doc, ensure_ascii=False),))
        return {**_public(doc, cli), "changedId": changed_id}

    @staticmethod
    def _update(doc, command, cli):
        pool, enabled = doc["pool"], doc["enabled"]
        provider_id = command.id
        if command.action == "toggle":
            if provider_id not in pool and not (provider_id == DREAMINA_ID and (cli or provider_id in enabled)):
                raise SettingsError("找不到该 API 配置。")
            if provider_id in enabled:
                enabled.remove(provider_id)
            if command.enabled:
                enabled.insert(0, provider_id)
            return provider_id
        if provider_id == DREAMINA_ID:
            raise SettingsError("即梦 CLI 由本机自动检测。")
        if provider_id is not None and provider_id not in pool:
            raise SettingsError("找不到该 API 配置。")
        if command.action == "delete":
            del pool[provider_id]
            if provider_id in enabled:
                enabled.remove(provider_id)
        else:
            base, path = _http_address(command)
            provider_id = provider_id or uuid4().hex
            old = pool.get(provider_id, {})
            if old and (old["kind"] != command.kind or old["baseUrl"] != base):
                raise SettingsError("更换服务类型或 API 地址时，请新建配置。")
            key = old.get("apiKey", "")
            if command.apiKey is not None:
                key = command.apiKey.get_secret_value().strip()
                if key and not re.fullmatch(r"[!-~]+", key):
                    raise SettingsError("API Key 不能包含空格或换行。")
            categories = list(dict.fromkeys(command.categories))
            pool[provider_id] = {"id": provider_id, "name": command.name, "kind": command.kind,
                                 "categories": categories, "baseUrl": base, "testPath": path, "apiKey": key}
        return provider_id
