"""Ephemeral, version-scoped page state. All socket operations run on the ASGI loop."""
import asyncio
import time
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field

from .review import fingerprint

TTL = 6
TIMEOUT = 4


class Snapshot(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    seq: int = Field(ge=1)
    revision: int = Field(ge=0)
    fingerprint: str
    mode: Literal["cut", "motion", "story", "mcp"]
    frame: int = Field(ge=0)
    fps: float = Field(gt=0)
    selected: list[str] = Field(max_length=1024)
    tool: str
    panel: str
    zoom: float
    playing: bool
    focused: bool
    busy: bool


class Command(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    sessionId: str
    seq: int
    commandId: str = Field(min_length=1, max_length=100)
    op: Literal["seek", "select", "panel", "zoom", "play", "pause", "refresh"]
    value: int | float | str | list[str] | None = None

    def check(self):
        v = self.value
        if not {
            "seek": type(v) is int and v >= 0,
            "select": isinstance(v, list) and len(v) <= 1024,
            "panel": v in ("shot", "grade", "media", "lut", "neural", "speed", "sound"),
            "zoom": isinstance(v, (int, float)) and 1 <= v <= 64,
            "play": v is None, "pause": v is None, "refresh": v is None
        }[self.op]:
            raise HTTPException(422, "invalid command value")


class Page:
    def __init__(self, ws, project):
        self.ws, self.project = ws, project
        self.id = uuid4().hex
        self.snapshot = None
        self.seen = {}
        self.pending = None
        self.preview = None

    def report(self):
        return dict(self.snapshot, sessionId=self.id, projectId=self.project,
                    updatedAt=self.updated, stale=time.monotonic() - self.last > TTL,
                    seconds=self.snapshot["frame"] / self.snapshot["fps"])

    def receive(self, msg):
        snap = Snapshot.model_validate(msg["state"]).model_dump()
        if self.snapshot == snap:
            self.updated, self.last = time.time(), time.monotonic()
            return
        if self.snapshot and snap["seq"] <= self.snapshot["seq"]:
            return
        self.snapshot = snap
        self.updated, self.last = time.time(), time.monotonic()
        if self.pending and msg.get("commandId") == self.pending[0]:
            future = self.pending[1]
            if not future.done():
                future.set_result(dict(commandId=self.pending[0], ok=msg.get("ok") is True,
                                       reason=str(msg.get("reason", ""))[:300], state=self.report()))


def install(app, workspace):
    pages = {}

    @app.websocket("/ws/agent")
    async def connect(ws: WebSocket, project: str):
        origin = ws.headers.get("origin")
        if origin and urlsplit(origin).netloc != ws.headers.get("host"):
            return await ws.close(code=1008)
        workspace(project)
        page = Page(ws, project)
        await ws.accept()
        await ws.send_json(dict(sessionId=page.id, projectId=project))
        pages[page.id] = page
        try:
            while True:
                page.receive(await ws.receive_json())
        except WebSocketDisconnect:
            pass
        except (KeyError, TypeError, ValueError):
            await ws.close(code=1008)
        finally:
            pages.pop(page.id, None)
            if page.pending and not page.pending[1].done():
                page.pending[1].set_result(dict(ok=False, commandId=page.pending[0], reason="disconnected"))

    def find(project, sid=None, seq=None):
        matches = [p for p in pages.values() if p.project == project and p.snapshot
                   and (sid is None or sid == p.id)]
        if len(matches) != 1:
            raise HTTPException(409, "ambiguous session" if matches else "disconnected or wrong version")
        p = matches[0]
        if p.report()["stale"] or (seq is not None and p.snapshot["seq"] != seq):
            raise HTTPException(409, "stale state or sequence")
        return p

    @app.get("/api/agent/sessions")
    async def sessions(project: str):
        return {"sessions": [p.report() for p in pages.values() if p.project == project and p.snapshot]}

    @app.get("/api/agent/state")
    async def current(project: str, sessionId: str | None = None):
        return find(project, sessionId).report()

    @app.post("/api/agent/control")
    async def control(project: str, body: Command):
        body.check()
        return await dispatch(project, body.model_dump())

    async def dispatch(project, message):
        p = find(project, message["sessionId"], message["seq"])
        command_id = message["commandId"]
        if p.pending or p.snapshot["busy"] or command_id in p.seen:
            raise HTTPException(409, "busy or duplicate command")
        p.seen[command_id] = True
        if len(p.seen) > 512:
            del p.seen[next(iter(p.seen))]
        future = asyncio.get_running_loop().create_future()
        p.pending = command_id, future
        try:
            async with asyncio.timeout(TIMEOUT):
                await p.ws.send_json(dict(message, projectId=project,
                                          expiresAt=int((time.time()+TIMEOUT)*1000)))
                return await future
        except (TimeoutError, OSError, WebSocketDisconnect):
            raise HTTPException(504, "unknown outcome, query state before retry")
        finally:
            p.pending = None

    async def guard(project, context, operations):
        p = find(project, context["sessionId"], context["seq"])
        s = p.snapshot
        if (p.pending or s["busy"] or s["playing"] or s["mode"] != "cut"
                or s["selected"] != [context["key"]] or s["revision"] != context["revision"]
                or s["fingerprint"] != context["fingerprint"]):
            raise HTTPException(409, "selection or document changed, or page busy")
        digest = fingerprint(operations)
        if context.get("dryRun"):
            token = uuid4().hex
            p.preview = token, context["seq"], digest
            return {"previewId": token}
        if p.preview != (context.get("previewId"), context["seq"], digest):
            raise HTTPException(409, "repeat dryRun first")
        p.preview = None
        # Close the sampling gap before accepting a write. A page must confirm
        # the same snapshot, even if its next periodic report is still pending.
        ack = await dispatch(project, dict(sessionId=p.id, seq=s["seq"], commandId=uuid4().hex, op="verify"))
        if (not ack["ok"] or pages.get(p.id) is not p
                or p.snapshot != dict(s, seq=s["seq"] + 1)):
            raise HTTPException(409, "selection changed before commit")

    return guard
