"""Workspace API pool shared by Studio Lite and the stdio MCP server."""

import json
import os
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, ValidationError

from . import dreamina_accounts as dreamina

Category = Literal["video", "image", "audio"]
CATEGORIES = ("video", "image", "audio")
ModelCategory = Literal["video", "image", "audio", "text", "other"]
MODEL_CATEGORIES = ("video", "image", "audio", "text", "other")
DREAMINA_ID = "dreamina-cli"
ATLAS_BASE = "https://api.atlascloud.ai"
ATLAS_TEST = "/public/v1/model-usage"
ATLAS_MODELS = "/api/v1/models"
ATLAS_MODELS_FALLBACK = "/v1/models"
SETTINGS_PATH = Path(__file__).resolve().parents[2] / ".motionforge" / "api-settings.sqlite3"

_VIDEO_RE = re.compile(r"veo|kling|sora|seedance|\bwan[-_.]?\d|wanx|hailuo|minimax.*video|runway|luma|pika|vidu|pixverse|cogvideo|jimeng.*video|\bt2v\b|\bi2v\b|video", re.I)
_IMAGE_RE = re.compile(r"dall-e|gpt-image|imagen|flux|midjourney|stable-diffusion|sdxl|sd3|seedream|ideogram|recraft|kolors|qwen-image|nano-banana|gemini.*image|\bt2i\b|\bi2i\b|image|-3d\b", re.I)
_AUDIO_RE = re.compile(r"suno|chirp|\btts\b|whisper|eleven|audio|music|speech|voice|kokoro|udio", re.I)
_OTHER_RE = re.compile(r"embed|rerank|moderation|omni-moderation", re.I)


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
    models: list[str] | None = Field(default=None, max_length=2000)


class ToggleProvider(Command):
    action: Literal["toggle"]
    enabled: bool = Field(strict=True)
    id: str


class SetModels(Command):
    action: Literal["set_models"]
    id: str
    models: list[str] = Field(max_length=2000)


class ProviderAction(Command):
    action: Literal["delete", "test", "models"]
    id: str


Profile = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")]
Browser = Literal["default", "chrome"]


class LoginProfile(Command):
    action: Literal["dreamina_login"]
    profile: Profile
    browser: Browser = "default"


class WaitLogin(Command):
    action: Literal["dreamina_wait"]
    ticket: str = Field(pattern=r"^[a-f0-9]{32}$")


class ChangeAccount(Command):
    action: Literal["dreamina_select", "dreamina_remove"]
    profile: Profile
    key: str = Field(pattern=r"^[a-f0-9]{64}$")
    browser: Browser = "default"


COMMAND = TypeAdapter(Annotated[SaveProvider | ToggleProvider | SetModels | ProviderAction |
                                LoginProfile | WaitLogin | ChangeAccount, Field(discriminator="action")])


def dreamina_executable() -> str | None:
    filename = "dreamina-canvas.exe" if os.name == "nt" else "dreamina-canvas"
    found = shutil.which(filename)
    if found:
        return str(Path(found).resolve())
    for directory in (Path.home() / "bin", Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        if found := shutil.which(filename, path=str(directory)):
            return str(Path(found).resolve())
    return None


def _selected(doc):
    return doc.get("dreaminaAccounts", {}).get(doc.get("dreaminaProfile"))


def _dreamina_provider(doc, cli, studio):
    selected = _selected(doc)
    row = {"id": DREAMINA_ID, "name": "即梦 CLI", "kind": "dreamina", "group": "cli",
           "categories": list(CATEGORIES), "managed": True, "installed": bool(cli), "hasKey": False,
           "available": bool(cli and selected), "account": selected["label"] if selected else None,
           "browser": selected.get("browser", "default") if selected else None}
    if studio:
        row.update(accounts=list(doc.get("dreaminaAccounts", {}).values()), profile=doc.get("dreaminaProfile"))
        row["chromeInstalled"] = bool(dreamina.chrome_executable())
    return row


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


def _classify_model(raw: dict) -> ModelCategory:
    raw_type = str(raw.get("type") or "").strip().lower()
    if raw_type in ("video", "image", "audio", "text"):
        return raw_type  # type: ignore[return-value]
    modalities = raw.get("output_modalities")
    if isinstance(modalities, list):
        mod_names = {
            str(m.get("type") if isinstance(m, dict) else m).strip().lower()
            for m in modalities
        }
        for candidate in ("video", "image", "audio", "text"):
            if candidate in mod_names:
                return candidate  # type: ignore[return-value]
    tags = [str(t).lower() for t in (raw.get("categories") or [])] + [
        str(t).lower() for t in (raw.get("supported_endpoint_types") or [])
    ]
    joined_tags = " ".join(tags)
    if "video" in joined_tags:
        return "video"
    if "image" in joined_tags or "3d" in joined_tags:
        return "image"
    if any(tok in joined_tags for tok in ("audio", "speech", "tts", "music", "voice")):
        return "audio"
    if any(tok in joined_tags for tok in ("rerank", "embed", "moderation")):
        return "other"
    model_id = str(raw.get("model") or raw.get("id") or "")
    if _VIDEO_RE.search(model_id):
        return "video"
    if _IMAGE_RE.search(model_id):
        return "image"
    if _AUDIO_RE.search(model_id):
        return "audio"
    if _OTHER_RE.search(model_id):
        return "other"
    return "text"


def _normalize_models(payload) -> list[dict]:
    items = None
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        for key in ("data", "models"):
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
    if not isinstance(items, list):
        raise SettingsError("模型列表返回格式不受支持。")
    by_id: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("model") or item.get("id") or "").strip()
        if not model_id or model_id in by_id:
            continue
        name = str(item.get("displayName") or item.get("name") or model_id).strip()
        category = _classify_model(item)
        owner = str(item.get("organization") or item.get("owned_by") or "").strip()
        tags = [
            str(t).strip()
            for t in (item.get("categories") or item.get("supported_endpoint_types") or [])
            if t and str(t).strip()
        ][:4]
        by_id[model_id] = {
            "id": model_id,
            "name": name,
            "category": category,
            "owner": owner,
            "tags": tags,
        }
    order = {cat: idx for idx, cat in enumerate(MODEL_CATEGORIES)}
    return sorted(by_id.values(), key=lambda m: (order[m["category"]], m["name"].lower(), m["id"].lower()))


def _clean_model_ids(models) -> list[str]:
    return list(dict.fromkeys(item.strip() for item in models if isinstance(item, str) and item.strip()))


def _fetch_models(provider: dict) -> dict:
    key = _api_key(provider)
    atlas = provider["kind"] == "atlas"
    if not key and atlas:
        raise SettingsError("请先填写 Atlas Cloud 模型 API Key。")
    if atlas:
        urls = [f"{ATLAS_BASE}{ATLAS_MODELS}", f"{ATLAS_BASE}{ATLAS_MODELS_FALLBACK}"]
    else:
        base = provider["baseUrl"].rstrip("/")
        candidates = []
        if "model" in (provider.get("testPath") or "").lower():
            candidates.append(base + provider["testPath"])
        candidates.append(base + "/models")
        urls = list(dict.fromkeys(candidates))
    headers = {"Accept": "application/json", "User-Agent": "MotionForge/0.1"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    last_error = "未能拉取模型列表，请检查网络和服务地址。"
    for url in urls:
        try:
            request = Request(url, headers=headers)
            with build_opener(_NoRedirect).open(request, timeout=12) as response:
                body = response.read().decode("utf-8", errors="replace")
            payload = json.loads(body)
            models = _normalize_models(payload)
            counts = {cat: 0 for cat in MODEL_CATEGORIES}
            for model in models:
                counts[model["category"]] += 1
            return {
                "ok": True,
                "providerId": provider["id"],
                "models": models,
                "selected": list(provider.get("models") or []),
                "counts": counts,
            }
        except HTTPError as error:
            code = error.code
            error.close()
            if code == 401:
                last_error = "凭证未通过验证（HTTP 401）。"
                break
            if code == 403:
                last_error = "服务拒绝了模型列表请求（HTTP 403）。"
                break
            last_error = f"模型列表接口返回 HTTP {code}。"
        except SettingsError as error:
            last_error = str(error)
        except (OSError, URLError, ValueError):
            last_error = "模型列表连接失败或返回非 JSON 数据。"
    raise SettingsError(last_error)


def _public(doc, cli, *, studio=False):
    pool = [{**{key: value for key, value in row.items() if key != "apiKey"},
             "group": "api", "models": list(row.get("models") or []),
             "hasKey": bool(_api_key(row)), "hasStoredKey": bool(row["apiKey"]), "managed": False, "available": True}
            for row in doc["pool"].values()]
    if cli or DREAMINA_ID in doc["enabled"] or doc.get("dreaminaAccounts"):
        pool.insert(0, _dreamina_provider(doc, cli, studio))
    for row in pool:
        row["enabled"] = row["id"] in doc["enabled"]
    if studio:
        # Keep the existing permission markers authoritative. Listing providers
        # must never discover a disabled executable or start a model probe.
        from .local_apps import NATIVE, permission, cli_model
        for app, categories in (("codex", ["text", "image"]), ("antigravity", ["text"])):
            pool.append({"id": app + "-cli", "name": NATIVE[app], "group": "cli",
                         "kind": app, "localApp": app, "managed": True, "model": cli_model(app),
                         "categories": categories, "enabled": bool(permission(app))})
    return {"pool": pool}


class APISettings:
    def __init__(self, path=SETTINGS_PATH):
        self.path = path
        self._login = dreamina.Login()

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

    def read(self, *, studio=False):
        with closing(self._connect()) as connection:
            doc = self._load(connection)
        cli = dreamina_executable() if studio or DREAMINA_ID in doc["enabled"] else None
        return _public(doc, cli, studio=studio)

    def dreamina_account_key(self):
        """Local bookkeeping only. No executable lookup, network request or login."""
        with closing(self._connect()) as connection:
            doc = self._load(connection)
        selected = _selected(doc)
        if DREAMINA_ID not in doc["enabled"] or not selected:
            raise SettingsError("请先核对即梦开关和已选账号。")
        return selected["key"]

    def _dreamina_config(self):
        with closing(self._connect()) as connection:
            doc = self._load(connection)
            if DREAMINA_ID not in doc["enabled"]:
                raise SettingsError("请先在设置的 AI 服务中开启即梦 CLI。")
        cli = dreamina_executable()
        if not cli:
            raise SettingsError("未检测到即梦 CLI。")
        return cli, _selected(doc)

    def dreamina_command(self, args=(), *, expected=None):
        cli, selected = self._dreamina_config()
        if not selected:
            raise SettingsError("请先在设置 → AI 服务 → 即梦 CLI 指定 Agent 账号。")
        if expected is not None and expected != selected["key"]:
            raise SettingsError("此画布属于其他即梦账号，请切回原账号后继续。")
        try:
            executable, options = dreamina.business_command(cli, args)
            argv = dreamina.arguments(executable, selected["profile"], options)
            dreamina.identify(executable, selected["profile"], selected["key"])
        except dreamina.AccountError as exc:
            raise SettingsError(str(exc)) from None
        # The user may have switched or revoked access while the network probe ran.
        if self._dreamina_config() != (cli, selected):
            raise SettingsError("即梦账号设置已改变，已停止调用。")
        return argv, selected["key"]

    def open_dreamina_canvas(self, url, expected):
        _, selected = self._dreamina_config()
        if not selected or selected["key"] != expected:
            raise SettingsError("即梦账号已改变，未打开画布。")
        dreamina.open_page(selected.get("browser", "default"), url, canvas=True)

    def _account_action(self, command):
        if command.action != "dreamina_remove":
            cli, _ = self._dreamina_config()
            if getattr(command, "browser", None) == "chrome" and not dreamina.chrome_executable():
                raise SettingsError("未找到 Google Chrome，请安装后刷新或选择系统默认浏览器。")
            if command.action == "dreamina_login":
                return self._login.start(cli, command.profile, command.browser)
            if command.action == "dreamina_wait":
                return self._login.wait(cli, command.ticket)
            account = dreamina.identify(cli, command.profile, command.key)
            account["browser"] = command.browser
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            doc = self._load(connection)
            accounts = doc.setdefault("dreaminaAccounts", {})
            if command.action == "dreamina_remove":
                if accounts.get(command.profile, {}).get("key") != command.key:
                    raise SettingsError("账号列表已改变，请刷新。")
                del accounts[command.profile]
                if command.profile == doc.get("dreaminaProfile"):
                    doc.pop("dreaminaProfile")
            else:
                if DREAMINA_ID not in doc["enabled"]:
                    raise SettingsError("即梦 CLI 已关闭。")
                accounts[command.profile] = account
                doc["dreaminaProfile"] = command.profile
            connection.execute("INSERT OR REPLACE INTO settings VALUES (1, ?)", (json.dumps(doc, ensure_ascii=False),))
        return _public(doc, dreamina_executable(), studio=True)

    def catalog(self, pool=None) -> dict:
        """Project an existing public snapshot when returning pool and catalog together."""
        by_category: dict[str, list[dict]] = {cat: [] for cat in CATEGORIES}
        if pool is None:
            pool = self.read().get("pool", ())
        for row in pool:
            if not row.get("enabled") or not row.get("available"):
                continue
            group = row.get("group") or ("cli" if row.get("kind") == "dreamina" else "api")
            models = row.get("models") or []
            for cat in row.get("categories") or ():
                if cat not in by_category:
                    continue
                fallback = {"fallbackOnly": True} if (group == "api" and cat == "image") else {}
                base = {
                    "providerId": row["id"],
                    "provider": row.get("name", row["id"]),
                    "kind": row.get("kind", "http"),
                    "group": group,
                    **fallback,
                }
                if group == "api" and models:
                    for model_id in models:
                        by_category[cat].append({**base, "model": model_id})
                else:
                    by_category[cat].append({**base, "model": None})
        return {
            "byCategory": by_category,
            "policy": {"image": "default_agent_builtin_fallback_api"},
        }

    def resolve_api(
        self,
        category: Category,
        *,
        provider_id: str | None = None,
        model: str | None = None,
        provider_kind: str | None = None,
    ) -> tuple[dict, SecretStr, str | None]:
        label = {"video": "视频", "image": "图片", "audio": "音频"}[category]
        with closing(self._connect()) as connection:
            doc = self._load(connection)
        pool, enabled = doc["pool"], doc["enabled"]
        if provider_id is not None:
            row = pool.get(provider_id)
            if not row or provider_id not in enabled or (provider_kind and row["kind"] != provider_kind):
                raise SettingsError(f"请先在设置的 AI 服务中开启指定的{label} API。")
            if category not in (row.get("categories") or ()):
                raise SettingsError(f"所选 API 未勾选「{label}」分类。")
            allowed = row.get("models") or []
            if model and allowed and model not in allowed:
                raise SettingsError("该模型未在设置的 AI 服务中授权。")
            key = _api_key(row)
            if not key and row["kind"] == "atlas":
                raise SettingsError("所选 API 配置缺少模型 API Key。")
            resolved_model = model or (allowed[0] if allowed else None)
            public_row = {k: v for k, v in row.items() if k != "apiKey"}
            return public_row, SecretStr(key), resolved_model
        for pid in enabled:
            row = pool.get(pid)
            if not row or (provider_kind and row["kind"] != provider_kind) or category not in (row.get("categories") or ()):
                continue
            allowed = row.get("models") or []
            if model and allowed and model not in allowed:
                continue
            key = _api_key(row)
            if not key and row["kind"] == "atlas":
                continue
            resolved_model = model or (allowed[0] if allowed else None)
            public_row = {k: v for k, v in row.items() if k != "apiKey"}
            return public_row, SecretStr(key), resolved_model
        if model:
            raise SettingsError(f"未找到已开启且授权模型「{model}」的{label} API。")
        raise SettingsError(f"请先在设置的 AI 服务中开启支持「{label}」分类的 API。")

    def atlas_audio_key(self) -> SecretStr:
        with closing(self._connect()) as connection:
            doc = self._load(connection)
        provider = next((row for key in doc["enabled"] if (row := doc["pool"].get(key))
                         and row["kind"] == "atlas" and "audio" in row["categories"]), None)
        if not provider:
            raise SettingsError("请先在设置的 AI 服务中开启支持音频的 Atlas Cloud。")
        key = _api_key(provider)
        if not key:
            raise SettingsError("所选 Atlas Cloud 配置缺少模型 API Key。")
        return SecretStr(key)

    def execute(self, data, *, studio=False):
        try:
            command = COMMAND.validate_python(data)
        except ValidationError:
            raise SettingsError("API 设置参数有误。请检查字段和格式。") from None
        if isinstance(command, (LoginProfile, WaitLogin, ChangeAccount)):
            if not studio:
                raise SettingsError("只有用户可以在 Studio 设置中管理即梦账号。")
            try:
                return self._account_action(command)
            except dreamina.AccountError as exc:
                raise SettingsError(str(exc)) from None
        if not studio and command.action == "toggle":
            raise SettingsError("请由用户在设置的 AI 服务中操作开关。")
        if not studio and command.action == "set_models":
            raise SettingsError("请由用户在设置的 AI 服务中选择可用模型。")
        if command.action in ("test", "models"):
            if not studio:
                with closing(self._connect()) as connection:
                    if command.id not in self._load(connection)["enabled"]:
                        raise SettingsError("该服务未开启。")
            if command.id == DREAMINA_ID:
                if command.action == "models":
                    raise SettingsError("CLI 工具不支持远程拉取模型列表。")
                try:
                    self.dreamina_command()
                except SettingsError as exc:
                    return _result(False, str(exc))
                return _result(True, "即梦 CLI 已连接，账号与指定身份一致。")
            with closing(self._connect()) as connection:
                row = self._load(connection)["pool"].get(command.id)
            if not row:
                raise SettingsError("找不到该 API 配置。")
            return _fetch_models(row) if command.action == "models" else _probe_http(row)
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            doc = self._load(connection)
            if not studio and command.action == "save" and command.id in doc["enabled"]:
                old = doc["pool"].get(command.id, {})
                if (set(command.categories) - set(old.get("categories", ())) or
                        command.models is not None and _clean_model_ids(command.models) != old.get("models", [])):
                    raise SettingsError("请由用户在设置中变更已开启服务的授权范围。")
            cli = dreamina_executable() if studio or DREAMINA_ID in doc["enabled"] else None
            changed_id = self._update(doc, command, cli)
            connection.execute("INSERT OR REPLACE INTO settings VALUES (1, ?)", (json.dumps(doc, ensure_ascii=False),))
        return {**_public(doc, cli, studio=studio), "changedId": changed_id}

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
        if command.action == "set_models":
            if provider_id == DREAMINA_ID:
                raise SettingsError("CLI 工具不支持配置模型列表。")
            if provider_id not in pool:
                raise SettingsError("找不到该 API 配置。")
            pool[provider_id]["models"] = _clean_model_ids(command.models)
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
            models = list(old.get("models") or []) if command.models is None else _clean_model_ids(command.models)
            pool[provider_id] = {"id": provider_id, "name": command.name, "kind": command.kind,
                                 "categories": categories, "baseUrl": base, "testPath": path, "apiKey": key,
                                 "models": models}
        return provider_id
