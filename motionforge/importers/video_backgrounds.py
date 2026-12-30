"""Apply generated backgrounds or explicitly planned local motion."""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from threading import Lock
from uuid import NAMESPACE_URL, uuid4, uuid5

from motionforge.importers.dreamina_prompt import MarkdownPrompt, video_prompt
from motionforge.intake import approval
from motionforge.dreamina_credits import CURRENT, CreditError, CreditLedger, assess_batch, quote_expired, target_id
from motionforge.io import atomic_json, replace_file, writer_lock
from motionforge.schema import Project
from motionforge.studio.api_settings import APISettings, SettingsError

MODEL = "seedance_2.6_flash"
RESOLUTION = "720p"
GENERATION_MODES = ("first_last_frame", "m2v")
AUTO_CREDIT_CEILING = CURRENT.video


def batch_limits(items):
    """Apply the workspace ceiling once, across the complete quoted batch."""
    if assess_batch(items)["reasonCode"] != "within-limit":
        return {}
    return {row["page"]: row["minimumCreditCeiling"] for row in items}


RATIOS = {"21:9", "16:9", "4:3", "1:1", "3:4", "9:16"}
MAX_BYTES = 500_000_000


class BackgroundError(Exception):
    def __init__(self, code, *, minimum_credit=None):
        super().__init__(code)
        self.minimum_credit = minimum_credit


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save_json(path, data):
    atomic_json(path, data)


def shot_prompt(plan, page, duration=None):
    try:
        return video_prompt(plan["shots"][page]["prompt"], duration=duration,
                            sound_effects=plan["audio"]["generateSoundEffects"])
    except ValueError as exc:
        raise ValueError(f"{page} 的提示词无效：{exc}") from exc


def read_approval(path):
    plan = approval(read_json(path))
    shots = plan.get("shots", {})
    if not isinstance(shots, dict):
        raise ValueError("shots 须按 Illustrator 画板编号记录")
    for page, shot in shots.items():
        if (not re.fullmatch(r"p\d{2,}", page) or not isinstance(shot, dict)
                or shot.get("mode") not in ("static", "camera", "generate")):
            raise ValueError(f"{page} 须指定 static、camera 或 generate")
        if shot["mode"] == "generate":
            if not plan["videoBackground"]:
                raise ValueError(f"{page} 的生成需要用户授权和有效镜头提示词")
            if ("prompt" in shot) == ("promptFile" in shot):
                raise ValueError(f"{page} 须在 prompt 与 promptFile 中选择一项")
            if "promptFile" in shot:
                name = shot["promptFile"]
                root = Path(path).resolve().parent
                if not isinstance(name, str) or not re.fullmatch(r"[\w./-]+\.md", name, re.I):
                    raise ValueError(f"{page} 的 promptFile 须为相对 Markdown 路径")
                source = (root / name).resolve()
                if Path(name).anchor or not source.is_relative_to(root) or not source.is_file():
                    raise ValueError(f"{page} 的 promptFile 须在开工记录目录内且存在")
                shot["prompt"] = MarkdownPrompt(source.read_text(encoding="utf-8-sig"))
            shot_prompt(plan, page)
            for field in ("slowMotion", "interpolate60"):
                if type(shot.get(field, False)) is not bool:
                    raise ValueError(f"{page} 的 {field} 须为布尔值")
            for field in ("model", "resolution"):
                if field in shot and not isinstance(shot[field], str):
                    raise ValueError(f"{page} 的 {field} 须采用即梦 CLI 模型目录中的参数")
                if field in shot and not re.fullmatch(r"[a-zA-Z0-9_.-]+", shot[field]):
                    raise ValueError(f"{page} 的 {field} 须采用即梦 CLI 模型目录中的参数")
            if "lastFrame" in shot and (not isinstance(shot["lastFrame"], str)
                    or not re.fullmatch(r"[\w-]+\.(?:png|jpe?g)", shot["lastFrame"], re.IGNORECASE)):
                raise ValueError(f"{page} 的 lastFrame 须为画板素材目录下的 PNG 或 JPEG 文件名")
            if "generationMode" in shot and (not isinstance(shot["generationMode"], str)
                    or shot["generationMode"] not in GENERATION_MODES):
                raise ValueError(f"{page} 的 generationMode 须为 first_last_frame 或 m2v")
        if "creditCeiling" in shot and (type(shot["creditCeiling"]) is not int or shot["creditCeiling"] <= 0):
            raise ValueError(f"{page} 的积分上限须为用户批准的正整数")
        if "start" in shot and (type(shot["start"]) not in (int, float)
                                or not math.isfinite(shot["start"]) or shot["start"] < 0):
            raise ValueError(f"{page} 的运镜入点须为非负秒数")
        zoom = shot.get("zoom", 1.016)
        if type(zoom) not in (int, float) or not 1 <= zoom <= 1.3:
            raise ValueError(f"{page} 的运镜缩放须在 1 到 1.3 之间")
        for axis in ("xPercent", "yPercent"):
            offset = shot.get(axis, 0)
            if type(offset) not in (int, float) or not abs(offset) <= (zoom - 1) * 50 + 1e-6:
                raise ValueError(f"{page} 的 {axis} 超过缩放可覆盖的范围")
    return plan


def validate_timeline(plan, pages, duration, fps):
    if not pages or fps <= 0 or not math.isfinite(duration) or duration <= 0:
        raise ValueError("无法从源文件确定有效的画板与时间轴")
    if set(plan.get("shots", {})) - pages.keys():
        raise ValueError("开工问答中的镜头包含未选中的画板")
    if not math.isclose(len(pages) * duration, plan["duration"], abs_tol=1 / fps):
        raise ValueError("画板数乘以每页时长与已确认的成片时长不一致")
    for page, shot in plan.get("shots", {}).items():
        if shot.get("start", 0) >= duration * 0.9:
            raise ValueError(f"{page} 的运镜入点须早于镜头时长的 90%")
    rw, rh = map(int, plan["ratio"].split(":"))
    for page, (width, height) in pages.items():
        if abs(height - width * rh / rw) > 1:
            raise ValueError(f"{page} 的画板比例与已确认比例不一致")


def run_json(args, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise BackgroundError("底图生成等待已到时限")
    try:
        process = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=remaining)
    except subprocess.TimeoutExpired:
        raise BackgroundError("命令等待已到时限") from None
    try:
        response = json.loads(process.stdout.strip() or process.stderr)
    except ValueError:
        raise BackgroundError(f"{Path(args[0]).name} 未返回 JSON（退出码 {process.returncode}）") from None
    if not isinstance(response, dict):
        raise BackgroundError(f"{Path(args[0]).name} 返回了无法识别的响应结构")
    if process.returncode or response.get("ok") is False:
        # Report codes only. Provider messages can contain signed asset URLs.
        error = response.get("error") or {}
        code = error.get("code", "") if isinstance(error, dict) else ""
        code = str(code) if re.fullmatch(r"[\w.-]{1,80}", str(code)) else str(process.returncode)
        confirmation = response.get("creditConfirmation")
        minimum = confirmation.get("minimumCreditCeiling") if isinstance(confirmation, dict) else None
        raise BackgroundError(code, minimum_credit=minimum if type(minimum) is int else None)
    return response.get("data", response)


def records(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from records(child)
    elif isinstance(value, list):
        for child in value:
            yield from records(child)


def video_resource(data):
    for item in records(data):
        state = str(item.get("status") or item.get("state") or "").lower()
        if state in {"failed", "canceled", "cancelled"}:
            raise BackgroundError(f"即梦任务 {state}")
        if state in {"queued", "accepted", "running", "pending", "processing", "submitted"}:
            continue
        resource = item.get("mainResourceId") or item.get("outputResourceId") or item.get("resourceId")
        if isinstance(resource, str) and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", resource):
            return resource
    raise BackgroundError("即梦操作未返回视频资源")


def node_id(key):
    alphabet = "0123456789abcdefghjkmnpqrstvwxyz"
    bits = uuid5(NAMESPACE_URL, key).int
    return "node_" + "".join(alphabet[(bits >> shift) & 31] for shift in range(45, -1, -5))


def download_video(cli, project, resource, target):
    partial = target.with_suffix(".download")
    try:
        cli("resource", "download", resource, "--project-id", project, "--output", str(partial))
        if not partial.is_file():
            raise BackgroundError("CLI 未保存视频文件")
        if partial.stat().st_size > MAX_BYTES:
            raise BackgroundError("视频超过素材大小限制")
        replace_file(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def smooth_resource(cli, state, state_path, deadline):
    """Recover post-edit by its own submit ID, never resubmit an uncertain operation."""
    project, node = state["projectId"], state["videoNodeId"]
    if not state.get("smoothSubmitId"):
        data = cli("node", "show", "--project-id", project, "--node-id", node)
        sources = (row.get("node", {}) for row in data.get("nodes", []))
        video = next((r.get("video", {}) for source in sources
                      if source.get("nodeId") == node and source.get("status") == "success"
                      for r in source.get("resources", []) if r.get("resourceId") == state["resourceId"]), None)
        if video is None:
            raise BackgroundError("未找到与原片一致的即梦补帧节点")
        if (video.get("effectiveFps") or video.get("fps") or 0) >= 60:
            return state["resourceId"]
        state["smoothSubmitId"] = str(uuid4())
        save_json(state_path, state)
        cli("node", "interpolate", "video", "--project-id", project, "--node-id", node,
            "--fps", "60", "--submit-id", state["smoothSubmitId"])
    output = cli("operation", "wait", state["smoothSubmitId"], "--project-id", project,
                 "--timeout", f"{max(1, int(deadline - time.monotonic() - 1))}s")
    if output.get("state") != "succeeded":
        raise BackgroundError("即梦免费补帧尚未成功")
    return video_resource(output)


def check_video(path, ratio, duration, fps, deadline, *, smooth=False):
    data = run_json(["ffprobe", "-v", "error", "-select_streams", "v:0",
                     "-show_entries", "stream=width,height,duration,pix_fmt,codec_name,avg_frame_rate:format=duration",
                     "-of", "json", str(path)], deadline)
    streams = data.get("streams", [])
    if not streams:
        raise BackgroundError("素材没有可解码的视频流")
    stream = streams[0]
    if smooth:
        if stream.get("avg_frame_rate") == "0/0" or Fraction(stream.get("avg_frame_rate") or "0") < 60:
            raise BackgroundError("即梦下载素材未达到 60 fps")
    seconds = float(stream.get("duration") or data.get("format", {}).get("duration") or 0)
    if seconds < duration - 0.5 / fps:
        raise BackgroundError("生成素材比镜头短")
    width, height = map(int, ratio.split(":"))
    if abs(stream["width"] * height / width - stream["height"]) > 2:
        raise BackgroundError("视频底图画幅不匹配")
    if stream.get("codec_name") != "h264" or stream.get("pix_fmt") != "yuv420p":
        raise BackgroundError("视频底图需要 H.264 和 yuv420p 以便 Studio 预览")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise BackgroundError("视频验证已到时限")
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-t", str(duration),
                    "-map", "0:v:0", "-an", "-f", "null", "-"],
                   check=True, capture_output=True, timeout=remaining, encoding="utf-8", errors="replace")


def _failure(exc, *, submitted=False):
    if isinstance(exc, CreditError):
        return exc.code
    if isinstance(exc, SettingsError):
        return "account-mismatch" if "账号" in str(exc) else "service-unavailable"
    code = str(exc).lower()
    if "auth_" in code:
        return "account-unavailable"
    if "insufficient" in code or "balance" in code:
        return "insufficient-credits"
    if "credit" in code or "confirmation_required" in code or "not_quotable" in code:
        return "quote-rejected"
    if submitted:
        return "check-original"
    return "preparation-failed"


def _expired(state):
    return quote_expired(state.get("quoteExpiresAt"))


def generate(plan, gfx_dir, work_dir, title, duration, fps, budget, *, project_assets=None):
    plan = approval(plan)
    # Serialize page receipts and canvas identity, including recovery after a crashed process.
    with writer_lock(Path(work_dir) / "video-backgrounds" / "submission.json", wait=False):
        return _generate(plan, gfx_dir, work_dir, title, duration, fps, budget, project_assets=project_assets)


def _generate(plan, gfx_dir, work_dir, title, duration, fps, budget, *, project_assets=None):
    """Return per-page results. The caller can build packaging motion in parallel."""
    gfx_dir, root = Path(gfx_dir), Path(work_dir) / "video-backgrounds"
    root.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + budget
    shots = plan.get("shots", {})
    pages = [page for page, shot in shots.items() if shot["mode"] == "generate"]
    # Check all timings before creating a canvas or uploading any other page.
    prompts = {page: shot_prompt(plan, page, duration) for page in pages}
    ratio = plan["ratio"]
    project = str(uuid5(NAMESPACE_URL, root.resolve().as_uri()))
    canvas = {}
    canvas_path = root / "canvas.json"
    account_lock = Lock()
    settings = APISettings()

    def cli(*args):
        # Old canvases have no account receipt. Pin on the first successful remote
        # call only, so reusing a local video needs no login or network access.
        if not canvas.get("accountKey"):
            with account_lock:
                if not canvas.get("accountKey"):
                    argv, key = settings.dreamina_command(args)
                    data = run_json(argv, deadline)
                    canvas["accountKey"] = key
                    if canvas_path.exists():
                        save_json(canvas_path, canvas)
                    return data
        argv, _ = settings.dreamina_command(args, expected=canvas["accountKey"])
        return run_json(argv, deadline)

    def result(page, status, **data):
        return {"page": page, "status": status, **data}

    def prepare(page):
        try:
            folder = gfx_dir / page
            meta = read_json(folder / "gfx.json")
            source = folder / "bg_pure.png"
            if not source.is_file() or meta.get("mode") == "single_layer_fallback":
                return result(page, "fallback", reason="没有可安全分离的独立底图")
            last_frame = shots[page].get("lastFrame")
            if last_frame and not (folder / last_frame).is_file():
                return result(page, "fallback", reason="没有找到已指定的尾帧")
        except (ValueError, OSError):
            return result(page, "fallback", reason="无法读取画板底图")
        return None

    ledger = CreditLedger(work_dir)
    approvals = {}

    def refresh_quote(state, path):
        quote = cli("node", "quote", "--project-id", project, "--node-id", state["videoNodeId"])
        if not isinstance(quote, dict):
            raise CreditError("quote-unknown", "即梦未返回有效报价")
        amount = quote.get("totalMaxCredits")
        state.update(creditPending=True, minimumCreditCeiling=amount if type(amount) is int else None,
                     confirmationRequired=quote.get("confirmationRequired") is not False,
                     quoteExpiresAt=0 if quote.get("expired") else quote.get("expiresAt", quote.get("quoteExpiresAt")))
        save_json(path, state)

    def authorize(pending):
        # Complete every required confirmation before dispatching any paid node.
        # Tokens are deliberately transient. A price change invalidates the whole attempt.
        requests = {}
        for row in pending:
            page = row["page"]
            path = root / f"{page}.json"
            state = read_json(path)
            minimum = row["minimumCreditCeiling"]
            if _expired(state):
                raise CreditError("quote-expired", "即梦报价已过期，请重新核价")
            args = []
            if state.get("confirmationRequired", True) or "creditCeiling" in shots[page]:
                try:
                    confirm = cli("node", "confirm", "--project-id", project, "--node-id", row["nodeId"],
                                  "--credit-ceiling", str(minimum))
                except BackgroundError as exc:
                    if exc.minimum_credit is None:
                        raise
                    state["quoteExpiresAt"] = 0
                    save_json(path, state)
                    raise CreditError("quote-changed", "即梦报价已变化，请重新核对整批") from None
                if not isinstance(confirm, dict):
                    raise CreditError("quote-unknown", "即梦未返回有效确认结果")
                if confirm.get("totalMaxCredits", minimum) != minimum:
                    state["quoteExpiresAt"] = 0
                    save_json(path, state)
                    raise CreditError("quote-changed", "即梦报价已变化，请重新核对整批")
                token = confirm.get("creditConfirmationToken")
                if not isinstance(token, str) or not token:
                    raise BackgroundError("即梦未返回可用积分确认结果")
                args = ["--credit-token", token]
            approvals[page] = (args, row["submitId"], row["nodeId"], minimum, state["input"])
            requests[row["submitId"]] = dict(page=page, input=state["input"], quotedCredits=minimum,
                                              target=target_id(project, row["nodeId"]))
        if len(requests) != len(pending):
            raise CreditError("duplicate-id", "镜头提交号重复，请核实原回执")
        if not canvas.get("accountKey"):
            _, canvas["accountKey"] = settings.dreamina_command()
            save_json(canvas_path, canvas)
        ledger.reserve(canvas["accountKey"], requests)

    def one(page):
        status = prepare(page)
        if status:
            return status
        source = gfx_dir / page / "bg_pure.png"
        smooth = shots[page].get("interpolate60") is True
        suffix = "-60.mp4" if smooth else ".mp4"
        target = (Path(project_assets) / page / "assets" / ("bg-video" + suffix)
                  if project_assets else root / (page + suffix))
        target.parent.mkdir(parents=True, exist_ok=True)
        state_path = root / f"{page}.json"
        shot = shots[page]
        text = prompts[page]
        model = shot.get("model", MODEL)
        resolution = shot.get("resolution", RESOLUTION)
        gen_mode = shot.get("generationMode", "first_last_frame")
        sources = [("image", source)]
        if "lastFrame" in shot:
            sources.append(("last-image", source.with_name(shot["lastFrame"])))
        state = {"projectId": project, "submitId": str(uuid5(NAMESPACE_URL, f"{project}/{page}/run"))}
        legacy = False
        try:
            with source.open("rb") as image_file:
                digest = hashlib.file_digest(image_file, "sha256")
            last_digest = b""
            if len(sources) == 2:
                with sources[1][1].open("rb") as last_file:
                    last_digest = hashlib.file_digest(last_file, "sha256").digest()

            def fingerprint(prompt_text):
                key = digest.copy()
                key.update(json.dumps([model, ratio, duration, prompt_text], ensure_ascii=False).encode("utf-8"))
                if resolution != RESOLUTION:
                    key.update(resolution.encode("utf-8"))
                if gen_mode != "first_last_frame":
                    key.update(gen_mode.encode("utf-8"))
                key.update(last_digest)
                return key.hexdigest()

            current_input = fingerprint(text)
            if state_path.exists():
                state = read_json(state_path)
                if not isinstance(state, dict):
                    return result(page, "fallback", reason="提交记录无法识别")
                if canvas.get("projectId") and state.get("projectId", project) != project:
                    raise CreditError("identity-mismatch", "提交记录与原画布不符，保留原记录待核对")
                # Older nodes were quoted with the original prompt. Resume those jobs unchanged.
                legacy = (isinstance(shot["prompt"], str) and "audioNote" not in state
                          and (state.get("submissionStarted") or state.get("creditPending"))
                          and state.get("input") == fingerprint(shot["prompt"]))
                if state.get("input") != current_input and not legacy:
                    raise BackgroundError("已提交的镜头参数发生变化，保留原提交，待复核")
            if not target.exists():
                if not state.get("submissionStarted") and not state.get("creditPending"):
                    def key(kind):
                        return str(uuid5(NAMESPACE_URL, f"{project}/{page}/{kind}"))

                    video = node_id(key("video"))
                    image_nodes = []
                    for kind, path in sources:
                        image = node_id(key(kind))
                        resource = key("source" if kind == "image" else "last-source")
                        cli("resource", "upload", "--project-id", project, "--resource-id", resource,
                            "--file", str(path), "--type", "image")
                        label = "首帧" if kind == "image" else "尾帧"
                        cli("node", "create", "image", "--project-id", project, "--node-id", image,
                            "--update-id", key(f"{kind}-update"), "--submit-id", key(f"{kind}-import"),
                            "--resource-id", resource, "--import-kind", "local_upload", "--title", f"{page} {label}")
                        image_nodes.append(image)
                    refs = [arg for image in image_nodes for arg in ("--ref", f"node:{image}")]
                    if gen_mode == "m2v":
                        prompt = "".join(f"参考 {{{{node:{image}}}}}。" for image in image_nodes)
                    else:
                        prompt = f"以 {{{{node:{image_nodes[0]}}}}} 为首帧。"
                        if len(image_nodes) == 2:
                            prompt += f"以 {{{{node:{image_nodes[1]}}}}} 为尾帧。"
                    state.update({"imageNodeId": image_nodes[0], "videoNodeId": video, "input": current_input,
                                  "audioNote": text.rsplit("\n", 1)[-1], "prompt": f"{prompt}\n{text}",
                                  "model":model,"resolution":resolution,"ratio":ratio})
                    if len(image_nodes) == 2:
                        state["lastImageNodeId"] = image_nodes[1]
                    cli("node", "create", "video", "--project-id", project, "--node-id", video,
                        "--update-id", key("video-update"), "--title", f"{page} 视频底图",
                        "--model", model, "--mode", gen_mode, *refs,
                        "--ratio", ratio, "--duration", str(max(4, math.ceil(duration))),
                        "--resolution", resolution, "--count", "1", "--prompt", f"{prompt}\n{text}")
                    save_json(state_path, state)
                    refresh_quote(state, state_path)
                elif state.get("creditPending") and page not in approvals and (
                        _expired(state) or type(state.get("minimumCreditCeiling")) is not int):
                    refresh_quote(state, state_path)

                if state.get("creditPending"):
                    minimum = state.get("minimumCreditCeiling")
                    if page not in approvals:
                        return result(page, "quoted", minimumCreditCeiling=minimum,
                                      nodeId=state["videoNodeId"], submitId=state["submitId"])
                    node = state["videoNodeId"]
                    credit_args, *approved = approvals[page]
                    if approved != [state["submitId"], node, minimum, state["input"]]:
                        raise CreditError("request-changed", "提交依据已变，请复核原任务")
                    if _expired(state):
                        ledger.finish(canvas["accountKey"], state["submitId"], evidence="not-submitted")
                        raise CreditError("quote-expired", "即梦报价已过期，请重新核价")
                    ledger.begin(canvas["accountKey"], state["submitId"])
                    state.pop("creditPending")
                    state.pop("submitError", None)
                    state.update(submissionStarted=True, creditStatus="reserved", quotedCredits=minimum)
                    save_json(state_path, state)
                    try:
                        cli("node", "run", "--project-id", project, "--node-id", node,
                            "--submit-id", state["submitId"], *credit_args)
                    except SettingsError:
                        # Blocked before launch. Keep the original quote resumable.
                        state.pop("submissionStarted")
                        state["creditPending"] = True
                        ledger.finish(canvas["accountKey"], state["submitId"], evidence="not-submitted")
                        state["creditStatus"] = "released"
                        save_json(state_path, state)
                        raise
                    except BackgroundError as exc:
                        state["submitError"] = str(exc)
                        save_json(state_path, state)
                        raise

                if not state.get("resourceId"):
                    error = state.get("submitError", "")
                    if any(term in error for term in ("credit", "confirmation_required", "not_quotable",
                                                      "invalid_command", "invalid_generation_input",
                                                      "auth_unavailable")):
                        raise BackgroundError(error)
                    remaining = deadline - time.monotonic()
                    if remaining < 2:
                        raise BackgroundError(state.get("submitError") or "等待视频已到时限")
                    try:
                        output = cli("operation", "wait", state["submitId"], "--project-id", project,
                                     "--timeout", f"{max(1, int(remaining - 1))}s")
                        state["resourceId"] = video_resource(output)
                        actual = output.get("actualCredits")
                        if state.get("creditStatus") == "reserved" and type(actual) is int and actual >= 0:
                            ledger.finish(canvas["accountKey"], state["submitId"], evidence="operation",
                                          actual=actual)
                            state.update(creditStatus="settled", actualCredits=actual)
                        save_json(state_path, state)
                    except BackgroundError:
                        if state.get("submitError"):
                            raise BackgroundError(state["submitError"]) from None
                        raise
                resource = state["resourceId"]
                if smooth:
                    original = target.with_name(target.name.removesuffix("-60.mp4") + ".mp4")
                    if not original.exists():
                        download_video(cli, project, resource, original)
                    resource = smooth_resource(cli, state, state_path, deadline)
                download_video(cli, project, resource, target)
            check_video(target, ratio, duration, fps, deadline, smooth=smooth)
            # Link only the original output to the accepted job. A smooth derivative is a different file.
            original = target.with_name(target.name.removesuffix("-60.mp4") + ".mp4") if smooth else target
            task = Path(work_dir).resolve().parent
            if (state.get("resourceId") and state.get("videoNodeId") and not legacy and state.get("prompt")
                    and original.is_file() and original.resolve().is_relative_to(task)):
                relative = original.resolve().relative_to(task).as_posix()
                if state.get("storySource") != relative:
                    state["storySource"] = relative
                    save_json(state_path, state)
            credits = {k: state[k] for k in ("creditStatus", "quotedCredits", "actualCredits") if k in state}
            return result(page, "generated", file=str(target), submitId=state["submitId"], **credits)
        except (BackgroundError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            reason = str(exc) if isinstance(exc, (BackgroundError, SettingsError, CreditError)) else type(exc).__name__
            credits = {k: state[k] for k in ("creditStatus", "quotedCredits", "actualCredits") if k in state}
            return result(page, "fallback", reason=reason, reasonCode=_failure(exc, submitted=state.get("submissionStarted")),
                          submitId=state.get("submitId"), **credits)

    def submit_batch(pool, generated):
        pending = [r for r in generated if r["status"] == "quoted"]
        if not pending:
            return generated
        blockers = [r["page"] for r in generated if r["status"] not in {"quoted", "generated"}]
        costs = []
        for row in pending:
            page = row["page"]
            cost = {"minimumCreditCeiling": row["minimumCreditCeiling"]}
            if "creditCeiling" in shots[page]:
                cost["creditCeiling"] = shots[page]["creditCeiling"]
            costs.append(cost)
        # Resuming a subset must not reset the price of an already quoted batch.
        # An explicitly changed static/camera choice drops only an unsent node.
        for state_path in root.glob("p[0-9]*.json"):
            previous = read_json(state_path)
            if not isinstance(previous, dict):
                raise CreditError("identity-missing", "原任务提交记录无法识别")
            if previous.get("submissionStarted") or (previous.get("creditPending") and state_path.stem not in shots):
                costs.append(dict(minimumCreditCeiling=previous.get("quotedCredits",
                                                                     previous.get("minimumCreditCeiling")),
                                  expiresAt=previous.get("quoteExpiresAt") if previous.get("creditPending") else None))
        assessment = assess_batch(costs, blockers=blockers)
        code = assessment["reasonCode"]
        if code == "within-limit":
            try:
                authorize(pending)
            except (BackgroundError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                assessment["reasonCode"] = _failure(exc)
                message = str(exc) if isinstance(exc, (BackgroundError, SettingsError, CreditError)) else type(exc).__name__
                for row in pending:
                    row.update(status="blocked", reason=message, **assessment)
                return generated
            updated = {r["page"]: r for r in pool.map(one, approvals)}
            return [updated.get(r["page"], r) for r in generated]
        for row in pending:
            if blockers:
                row.update(status="blocked", reason="同批其他镜头未就绪，先核对原任务", batchBlockedBy=blockers)
            elif code in ("quote-unknown", "quote-expired"):
                row.update(status="blocked", reason="整批报价不明或已过期，请复核报价")
            else:
                row.update(status="needs-credit", reason="整批报价超限" if code == "over-limit" else "单镜报价超出批准范围")
            row.update(assessment)
        return generated

    eligible = [page for page in pages if prepare(page) is None]
    if pages and (ratio not in RATIOS or duration > 15):
        generated = [result(page, "fallback", reason="画幅或单镜头时长超出默认模型规格") for page in pages]
    else:
        try:
            if eligible:
                if canvas_path.exists():
                    canvas = read_json(canvas_path)
                    if not isinstance(canvas, dict):
                        raise CreditError("identity-missing", "画布回执无效，请核对原任务")
                    project = canvas.get("projectId") or project
                else:
                    if any(root.glob("p[0-9]*.json")):
                        raise CreditError("identity-missing", "原画布回执缺失，请核对原任务")
                    title = re.sub(r"^\d{8}\s*·\s*", "", title.strip())
                    payload = cli("canvas", "create", f"{datetime.now():%Y%m%d} · {title}", "--project-id", project)
                    created = next((item for item in records(payload) if item.get("projectId") == project), {})
                    canvas.update(projectId=project, webUrl=created.get("webUrl"))
                    save_json(canvas_path, canvas)
                    if canvas.get("webUrl"):
                        try:
                            settings.open_dreamina_canvas(canvas["webUrl"], canvas["accountKey"])
                        except (ValueError, OSError) as exc:
                            print(f"画布已创建，未自动打开页面。{exc}", flush=True)
                if canvas.get("webUrl"):
                    print(f"DREAMINA_CANVAS_URL: {canvas['webUrl']}", flush=True)
            with ThreadPoolExecutor(max_workers=3) as pool:
                generated = list(pool.map(one, pages))
                generated = submit_batch(pool, generated)
        except (BackgroundError, OSError, ValueError, subprocess.SubprocessError) as exc:
            reason = str(exc) if isinstance(exc, (BackgroundError, SettingsError)) else type(exc).__name__
            generated = [result(page, "fallback", reason=reason, reasonCode=_failure(exc)) for page in pages]
    return {"canvas": canvas, "shots": {item["page"]: item for item in generated}}


def run_pipeline(plan_path, motion_dir, gfx_dir, work_dir, title, budget):
    plan = read_approval(plan_path)
    motion_dir = Path(motion_dir).resolve(strict=True)
    work_dir = Path(work_dir).resolve()
    paths = sorted(motion_dir.glob("p*/spec.json"))
    projects = {path.parent.name: Project.model_validate(read_json(path)) for path in paths}
    if not projects:
        raise ValueError("底图工程目录内没有逐画板工程")
    pairs = {(project.meta.duration, project.meta.fps) for project in projects.values()}
    if len(pairs) != 1:
        raise ValueError("逐画板工程须使用统一的镜头长度和帧率")
    duration, fps = pairs.pop()
    pages = {page: (doc.meta.designCanvas.width, doc.meta.designCanvas.height) for page, doc in projects.items()}
    validate_timeline(plan, pages, duration, fps)
    output = generate(plan, gfx_dir or work_dir / "gfx", work_dir, title, duration, fps, budget, project_assets=motion_dir)
    apply_backgrounds(plan, output, motion_dir, duration)
    report = work_dir / "video-backgrounds.json"
    save_json(report, output)
    return {**output, "report": str(report)}


def _camera_transform(width, height, duration, shot):
    start = shot.get("start", 0)
    end = max(start + .01, duration * .9)
    zoom = shot.get("zoom", 1.016) * 100

    def curve(a, b):
        return {"k": [{"t": start, "v": a, "ease": "ease-in-out"}, {"t": end, "v": b}]}

    return {"anchor": [width / 2, height / 2], "scale": curve([100, 100], [zoom, zoom]),
            "x": curve(width / 2, width * (.5 + shot.get("xPercent", 0) / 100)),
            "y": curve(height / 2, height * (.5 + shot.get("yPercent", 0) / 100))}


def _is_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _is_auto_camera_transform(transform, width, height, duration, shot):
    if not isinstance(transform, dict):
        return False
    if transform == _camera_transform(width, height, duration, shot):
        return True
    if set(transform.keys()) != {"anchor", "scale", "x", "y"}:
        return False
    anchor = transform["anchor"]
    if (not isinstance(anchor, (list, tuple)) or len(anchor) != 2
            or not all(_is_number(v) for v in anchor)
            or abs(anchor[0] - width / 2) > 1e-6 or abs(anchor[1] - height / 2) > 1e-6):
        return False
    times = []
    for axis in ("scale", "x", "y"):
        track = transform[axis]
        if not isinstance(track, dict) or set(track.keys()) != {"k"}:
            return False
        keys = track["k"]
        if not isinstance(keys, list) or len(keys) != 2:
            return False
        k0, k1 = keys
        if (not isinstance(k0, dict) or set(k0.keys()) != {"t", "v", "ease"}
                or k0.get("ease") != "ease-in-out"
                or not isinstance(k1, dict) or set(k1.keys()) != {"t", "v"}):
            return False
        t0, t1 = k0["t"], k1["t"]
        if not (_is_number(t0) and _is_number(t1) and t0 >= 0):
            return False
        if abs(t1 - max(t0 + .01, duration * .9)) > 1e-6:
            return False
        times.append((t0, t1))
    if any(abs(t[0] - times[0][0]) > 1e-6 or abs(t[1] - times[0][1]) > 1e-6 for t in times[1:]):
        return False
    s0, s1 = transform["scale"]["k"][0]["v"], transform["scale"]["k"][1]["v"]
    if (not isinstance(s0, (list, tuple)) or len(s0) != 2
            or not isinstance(s1, (list, tuple)) or len(s1) != 2
            or not all(_is_number(v) for v in (*s0, *s1))):
        return False
    if abs(s0[0] - 100) > 1e-6 or abs(s0[1] - 100) > 1e-6:
        return False
    if abs(s1[0] - s1[1]) > 1e-6 or not (100 - 1e-6 <= s1[0] <= 130 + 1e-6):
        return False
    x0, x1 = transform["x"]["k"][0]["v"], transform["x"]["k"][1]["v"]
    y0, y1 = transform["y"]["k"][0]["v"], transform["y"]["k"][1]["v"]
    if not all(_is_number(v) for v in (x0, x1, y0, y1)):
        return False
    if abs(x0 - width / 2) > 1e-6 or abs(y0 - height / 2) > 1e-6:
        return False
    return True


def apply_backgrounds(plan, results, motion_dir, duration):
    """Replace a project's background asset or add local motion through spec transforms."""
    for page, shot in plan.get("shots", {}).items():
        mode = shot["mode"]
        entry = results.setdefault("shots", {}).get(page, {})
        footage = entry.get("file") if mode == "generate" and entry.get("status") == "generated" else None
        if mode == "generate" and not footage:
            pending = {**entry, "applied": "unchanged"}
            if not entry.get("status") or entry["status"] == "generated":
                pending.update(status="blocked", reason="缺少生成视频，保留原工程")
            results["shots"][page] = pending
            continue
        src = None
        if footage:
            try:
                candidate = Path(footage).resolve(strict=True)
                if not candidate.is_file():
                    raise FileNotFoundError(footage)
                src = candidate
            except OSError:
                results["shots"][page] = {
                    **entry,
                    "status": "blocked",
                    "reason": "生成视频文件已失效或不存在，保留原工程",
                    "applied": "unchanged",
                }
                continue
        folder = Path(motion_dir) / page
        path = folder / "spec.json"
        spec = read_json(path)
        composition = spec["compositions"]["main"]
        candidates = [layer for layer in composition["layers"] if layer["type"] in {"image", "video"}
                      and layer["id"] in {"background", "bg", "plate"}]
        if not candidates:
            raise ValueError(f"{page} 找不到可替换的视频底图图层")
        layer = candidates[0]
        extra = {}
        w, h = composition["width"], composition["height"]
        if footage:
            name = "bg-video-60.mp4" if shot.get("interpolate60") is True else "bg-video.mp4"
            target = (folder / "assets" / name).resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            if src != target:
                partial = target.with_name(f".{uuid4().hex}.tmp.mp4")
                try:
                    shutil.copyfile(src, partial)
                    replace_file(partial, target)
                finally:
                    partial.unlink(missing_ok=True)
            asset_id = "seedance-background"
            spec["assets"][asset_id] = {"type": "video", "src": "assets/" + name}
            layer.update(type="video", assetId=asset_id, fit="cover")
        if footage or mode == "static":
            if layer.get("transform"):
                if _is_auto_camera_transform(layer["transform"], w, h, duration, shot):
                    layer.pop("transform", None)
                    extra["clearedAutoCamera"] = True
                else:
                    extra["transformWarning"] = "保留既有自定义 transform，请确认是否会与底图叠加运镜"
        elif mode == "camera":
            layer["transform"] = _camera_transform(w, h, duration, shot)
        Project.model_validate(spec)
        atomic_json(path, spec)
        results["shots"][page] = {**entry, **extra, "applied": "video" if footage else
                                  ("static" if mode == "static" else "camera")}
