"""Local chat picker. The browser can select a short-lived choice, never a thread ID."""

from secrets import token_urlsafe
from pathlib import Path
from threading import Lock
from time import monotonic

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from motionforge.studio import review, review_thread


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")
    search: str = Field(default="", max_length=96)
    page: str | None = Field(default=None, min_length=20, max_length=80)


class Select(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=20, max_length=80)
    shared: bool = False


class Connections:
    def __init__(self, tasks):
        self.tasks = tasks
        self.lock = Lock()
        self.choices = {}
        self.pages = {}

    def state(self, project):
        return (review_thread.bound_thread(self.tasks, project), review_thread.project_thread(self.tasks, project))

    def health(self, project, bridge):
        """Probe a saved binding without enumerating chats or returning their IDs."""
        current, _ = self.state(project)
        if not current:
            return dict(destination="", healthy=False)
        tag = review_thread.tag(current)
        try:
            info = bridge.check_thread(current)
            title = ""
            if isinstance(info, dict) and info.get("cwd") and Path(info["cwd"]).resolve() == self.tasks.parent:
                title = " ".join((info.get("name") or "").split())[:96]
            return dict(destination=tag, healthy=True, title=title)
        except (OSError, RuntimeError, ValueError) as exc:
            return dict(destination=tag, healthy=False, problem=str(exc))

    def options(self, project, bridge, search="", page=None):
        current, default = self.state(project)
        search = search.strip()
        scope = (project, search, current, default)
        cursor = following = None
        if page:
            with self.lock:
                start = self.pages.get(page)
            if not start or start[0] <= monotonic() or start[1] != scope:
                raise HTTPException(409, "对话列表已变化，请刷新列表。")
            cursor = start[2]
        healthy, problem = False, ""
        try:
            rows, following = bridge.thread_page(self.tasks.parent, search=search, cursor=cursor)
        except (OSError, RuntimeError, ValueError) as exc:
            # Disconnecting a stale recipient must still work while offline.
            if not current and not default:
                raise
            rows, problem = [], str(exc)
        available = {row["thread"] for row in rows}
        try:
            launcher = review_thread.current_thread()
        except ValueError:
            launcher = None
        if current and not problem:
            try:
                bridge.check_thread(current)
                healthy = True
            except (OSError, RuntimeError, ValueError) as exc:
                problem = str(exc)
        now = monotonic()

        def token(thread):
            key = token_urlsafe(24)
            self.choices[key] = (now + 300, project, current, default, thread)
            return key

        with self.lock:
            self.pages = {k: value for k, value in self.pages.items() if value[0] > now}
            next_page = None
            if following:
                if len(self.pages) >= 128:
                    self.pages.pop(next(iter(self.pages)))
                next_page = token_urlsafe(24)
                self.pages[next_page] = (now + 300, scope, following)
            self.choices = {key: value for key, value in self.choices.items() if value[0] > now}
            while len(self.choices) > 512:
                self.choices.pop(next(iter(self.choices)))
            choices = [dict(token=token(row["thread"]), title=row["title"], updated=row["updated"],
                            selected=row["thread"] == current, shared=row["thread"] == default,
                            launcher=row["thread"] == launcher) for row in rows]
            choices.sort(key=lambda c: (not c["selected"], not c["shared"], not c["launcher"]))
            return dict(connected=bool(current), healthy=healthy, problem=problem, choices=choices,
                        hasDefault=bool(default), inherited=bool(current and current == default
                            and not review_thread.binding_file(self.tasks, project).exists()),
                        disconnect=token(None) if current or default else "",
                        currentListed=current in available, nextPage=next_page)

    def select(self, project, bridge, selection):
        with self.lock:
            choice = self.choices.pop(selection.token, None)
        if not choice or choice[0] <= monotonic() or choice[1] != project:
            raise HTTPException(409, "对话列表已过期，请刷新后重新选择。")
        _, _, current, default, target = choice
        if target:
            bridge.check_thread(target)
        path = review_thread.sheet_path(self.tasks, project)
        with review.writer_lock(review_thread.default_file(self.tasks, project)), review.writer_lock(path):
            if self.state(project) != (current, default):
                raise HTTPException(409, "接收对话已变化，请刷新列表。")
            if not target and selection.shared and current != default:
                raise HTTPException(409, "当前版本有单独的对话，请先断开本版本。")
            review_thread.set_binding(self.tasks, project, target, shared=selection.shared)
            return {"destination": review_thread.tag(review_thread.bound_thread(self.tasks, project))}


def install(app, workspace, tasks, local_review, get_bridge):
    connections = Connections(tasks)

    def ready(request, project):
        local_review(request)
        workspace(project)
        bridge = get_bridge()
        if bridge is None:
            raise HTTPException(503, "Agent 服务正在启动，请稍后重试。")
        return bridge

    @app.post("/api/agent/health")
    def agent_health(request: Request, project: str):
        return connections.health(project, ready(request, project))

    @app.post("/api/agent/conversations")
    def agent_conversations(request: Request, project: str, body: Search):
        bridge = ready(request, project)
        try:
            return connections.options(project, bridge, body.search, body.page)
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(503, str(exc)) from None

    @app.post("/api/agent/connection")
    def agent_connection(request: Request, project: str, body: Select):
        bridge = ready(request, project)
        try:
            return connections.select(project, bridge, body)
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(503, str(exc)) from None
