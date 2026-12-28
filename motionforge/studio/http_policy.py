"""Studio response policy without buffering media bodies between ASGI tasks."""
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import FileResponse, JSONResponse


class MediaResponse(FileResponse):
    # Range handling stays with Starlette. Reduce the number of trips to a
    # worker thread for large local files and keep each read bounded.
    chunk_size = 512 * 1024


class LocalOrigin:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["method"] == "POST":
            headers = Headers(scope=scope)
            origin = headers.get("origin")
            if origin:
                try:
                    allowed = urlsplit(origin).netloc == headers.get("host")
                except ValueError:
                    allowed = False
                if not allowed:
                    blocked = JSONResponse({"detail": "Use the local Studio origin"}, status_code=403)
                    return await blocked(scope, receive, send)
        path = scope["path"]
        if path == "/" or path.startswith("/api/"):
            policy = "no-store"
        elif path.startswith("/static/"):
            policy = "no-cache"
        else:
            return await self.app(scope, receive, send)

        async def set_cache(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = policy
            await send(message)

        await self.app(scope, receive, set_cache)
