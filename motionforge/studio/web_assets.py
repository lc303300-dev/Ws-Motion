"""One immutable URL tree per version of the native Studio modules."""
from collections import OrderedDict
import hashlib
from threading import Lock

from starlette.responses import Response

from .build_id import source_stamps

_TYPES = {".css": "text/css", ".js": "text/javascript", ".html": "text/html", ".json": "application/json"}


class WebAssets:
    """Keep relative module imports intact, including late imports by an open page."""

    def __init__(self, root):
        self.root = root
        self.lock = Lock()
        self.stamps = None
        self.versions = OrderedDict()

    def _refresh(self):
        stamps = dict(source_stamps(self.root, tuple(_TYPES)))
        if stamps == self.stamps:
            return
        files = {}
        digest = hashlib.sha256()
        for path in sorted(stamps):
            name = path.relative_to(self.root).as_posix()
            content = path.read_bytes()
            digest.update(name.encode("utf-8") + b"\0")
            digest.update(hashlib.sha256(content).digest())
            files[name] = content, _TYPES[path.suffix]
        self.version = digest.hexdigest()[:24]
        self.versions[self.version] = files
        self.versions.move_to_end(self.version)
        if len(self.versions) > 2:
            self.versions.popitem(last=False)
        self.stamps = stamps

    def page(self, name, *, cut=False):
        with self.lock:
            self._refresh()
            version = self.version
            html, mime = self.versions[version][name]
        if cut:
            # Load both cut-only subtrees in parallel with the main module.
            links = b''.join(b'<link rel="modulepreload" href="/static/js/' + file + b'">'
                             for file in (b'source-bin.js', b'cut-effects.js'))
            html = html.replace(b"</head>", links + b"</head>")
        return Response(html.replace(b"/static/", f"/_studio/{version}/".encode("ascii")),
                        media_type=mime, headers={"Cache-Control": "no-store"})

    def asset(self, version, name):
        with self.lock:
            if not self.versions:
                self._refresh()
            entry = self.versions.get(version, {}).get(name)
        if not entry or entry[1] == "text/html":
            return Response(status_code=404)
        return Response(entry[0], media_type=entry[1],
                        headers={"Cache-Control": "private, max-age=31536000, immutable"})
