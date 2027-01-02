"""Version-shared metadata reads and single-flight proxy generation."""

import hashlib
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from threading import Lock

from motionforge.core.media_video import ProxyBudgetExceeded, native_preview, proxy_target
from motionforge.core.render_plan import timeline_assets, timeline_look_files
from motionforge.schema.project import resolve_asset


def file_stamp(path):
    info = path.stat()
    return info.st_size, info.st_mtime_ns, info.st_ino


def media_token(src, stamp):
    return hashlib.sha256(repr((src, stamp)).encode("utf-8")).hexdigest()[:16]


class Metadata:
    """Deduplicate probes across all versions, including concurrent first opens."""

    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="studio-media")
        self.lock = Lock()
        self.entries = OrderedDict()

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)

    def read(self, root, sources, probe):
        return self._read(root, sources, lambda src, stamp: probe(resolve_asset(root, src)))

    def read_sources(self, sources, probe):
        """The source library has already resolved and authorized these paths."""
        return self._read(None, sources, lambda path, kind_stamp: probe(path, *kind_stamp))

    def _read(self, root, sources, probe):
        pending = {}
        with self.lock:
            for src, stamp in sources.items():
                key = root, src, stamp
                if key not in self.entries:
                    self.entries[key] = self.pool.submit(probe, src, stamp)
                self.entries.move_to_end(key)
                pending[src] = key, self.entries[key]
            while len(self.entries) > 1024:
                self.entries.popitem(last=False)
        output = {}
        for src, (key, future) in pending.items():
            try:
                output[src] = future.result()
            except Exception:
                # Failures while copying or recording a file are not permanent.
                with self.lock:
                    if self.entries.get(key) is future:
                        self.entries.pop(key)
        return output


class ProxyPaths(dict):
    generation = 0


class ProjectMedia:
    """Monitor referenced files without walking unused takes on every timer tick."""

    def __init__(self, root):
        self.root = root
        self.proxies = ProxyPaths()
        self.web_proxies = {}
        self.lock = Lock()
        self.snapshot = None
        self.stamps = {}
        self.proxy_stamps = {}
        self.assets = {}
        self.inputs = ()
        self.pending = set()
        self.skip_background = {}
        self.failed_until = {}
        self.checked = 0

    def _forget(self, src):
        self.proxies.pop(src, None)
        self.web_proxies.pop(src, None)
        self.proxy_stamps.pop(src, None)
        self.failed_until.pop(src, None)
        self.skip_background.pop(src, None)

    def _restore(self, asset, stamp):
        """Reuse a finished proxy on the first scrub, before any background work."""
        src = asset.src
        try:
            source = resolve_asset(self.root, src)
            if asset.sourceKey:
                self.proxies[src] = source
                self.proxy_stamps[src] = stamp
                return
            directory = self.root / ".cache/proxy"
            for alpha, cache in ((False, self.proxies), (True, self.web_proxies)):
                path = proxy_target(source, directory, alpha=alpha)
                if path.is_file() and path.stat().st_size:
                    cache[src] = path
                    self.proxy_stamps[src] = stamp
                    return
        except (OSError, ValueError):
            pass  # Fallback to the original or the normal background builder.

    def refresh(self, project, *, force=False):
        with self.lock:
            now = time.monotonic()
            if self.snapshot is project and not force and now - self.checked < 2:
                return False
            if self.snapshot is not project:
                self.assets = timeline_assets(project)
                self.inputs = tuple(dict.fromkeys(
                    [asset.src for asset in self.assets.values()] + timeline_look_files(project, self.assets)))
                self.snapshot = project
            self.checked = now
            stamps = {}
            for src in self.inputs:
                try:
                    stamps[src] = file_stamp(self.root / src)
                except OSError:
                    stamps[src] = None
            changed = any(src in stamps and stamps[src] != old for src, old in self.stamps.items())
            for src in self.stamps.keys() - stamps.keys():
                self._forget(src)
            for asset in self.assets.values():
                src = asset.src
                if asset.type != "video":
                    continue
                stamp = stamps[src]
                cached = self.proxies.get(src) or self.web_proxies.get(src)
                if cached and self.proxy_stamps.get(src) == stamp and cached.is_file():
                    continue
                if cached or self.stamps.get(src) != stamp:
                    self._forget(src)
                    if stamp:
                        self._restore(asset, stamp)
            self.stamps = stamps
            if changed:
                self.proxies.generation += 1
            return changed

    def describe(self, project, metadata, probe):
        self.refresh(project)
        with self.lock:
            stamps = self.stamps
            videos = {a.src: stamps[a.src] for a in self.assets.values() if a.type == "video" and stamps.get(a.src)}
        tokens = {src: media_token(src, stamp) for src, stamp in stamps.items() if stamp}
        return tokens, metadata.read(self.root, videos, probe)

    def candidates(self, project, limit):
        self.refresh(project)
        with self.lock:
            rows = []
            for name, asset in self.assets.items():
                src = asset.src
                if (asset.type != "video" or not self.stamps.get(src) or src in self.pending
                        or src in self.proxies or src in self.web_proxies
                        or self.skip_background.get(src) == self.stamps[src]
                        or self.failed_until.get(src, 0) > time.monotonic()):
                    continue
                if asset.sourceKey:
                    continue
                self.pending.add(src)
                rows.append((name, asset))
                if len(rows) >= limit:
                    break
            return rows

    def finished(self, src, success):
        with self.lock:
            self.pending.discard(src)
            if not success:
                self.failed_until[src] = time.monotonic() + 15

    def ready_proxy(self, src, stamp, *, web=False):
        """A read-only lookup for consumers that must not trigger a transcode."""
        with self.lock:
            cached = self.proxies.get(src) or (web and self.web_proxies.get(src))
            if cached and self.proxy_stamps.get(src) == stamp and cached.is_file():
                return cached
        return None

    def get_proxy(self, src, source, build, alpha, *, on_demand=None):
        """Serialize only the same media, even across project versions."""
        if on_demand:
            stamp = file_stamp(source)
            if cached := self.ready_proxy(src, stamp, web=True):
                return cached
            # A browser-decodable source must never wait for a background transcode.
            if not _requires_proxy(source, stamp, on_demand):
                return None
        with _PROXY_LOCKS[hash(source) % len(_PROXY_LOCKS)]:
            stamp = file_stamp(source)
            with self.lock:
                if self.proxy_stamps.get(src) == stamp:
                    result = self.proxies.get(src) or self.web_proxies.get(src)
                    if result and result.is_file():
                        return result
                else:
                    self._forget(src)
            directory = self.root / ".cache/proxy"
            background = on_demand is None
            try:
                if background and native_preview(source):
                    with self.lock:
                        self.skip_background[src] = stamp
                    return None
                regular = build(source, directory, background=background)
                result = regular or alpha(source, directory, background=background)
            except ProxyBudgetExceeded:
                if background:
                    with self.lock:
                        self.skip_background[src] = stamp
                return None
            if result is None or file_stamp(source) != stamp:
                return None
            with self.lock:
                (self.proxies if regular else self.web_proxies)[src] = result
                # Only refresh() updates the watcher's baseline. Otherwise an
                # early browser range request can hide an in-place replacement.
                self.proxy_stamps[src] = stamp
                self.failed_until.pop(src, None)
            return result


_PROXY_LOCKS = tuple(Lock() for _ in range(64))


@lru_cache(maxsize=512)
def _requires_proxy(source, stamp, probe):
    return probe(source)
