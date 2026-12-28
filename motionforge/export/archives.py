"""Streaming delivery archives and on-disk input checks shared by Studio exports."""

import os
from pathlib import Path
import zipfile
import zlib

CHUNK_SIZE = 8 * 1024 * 1024


class SourceFiles:
    """Keep inexpensive file identities while an export is queued or streaming."""

    def __init__(self, paths=()):
        self.files = {}
        for path in paths:
            self.watch(path)

    def watch(self, path: Path):
        if path not in self.files:
            self.files[path] = path.stat()
        return self.files[path]

    def check(self, path, current=None):
        original = self.files[path]
        if current is None:
            try:
                current = path.stat()
            except OSError as exc:
                raise ValueError(f"导出期间素材不可用，未交付：{path.name}") from exc
        if (original.st_size != current.st_size or original.st_mtime_ns != current.st_mtime_ns
                or not os.path.samestat(original, current)):
            raise ValueError(f"排队或导出期间素材已变化，未交付：{path.name}")

    def verify(self, cancel):
        for path in self.files:
            cancel()
            self.check(path)


class ArchiveWriter:
    """Copy unique media once, then check ZIP metadata and decode small entries."""

    def __init__(self, paths, cancel, report):
        self.sources = SourceFiles(paths)
        self.cancel = cancel
        self.report = report
        self.written = {}
        self.done = 0
        self.total = sum(s.st_size for s in self.sources.files.values())
        self.buffer = memoryview(bytearray(min(CHUNK_SIZE, max(4096, self.total))))

    def copy(self, archive, src, name, compression=zipfile.ZIP_STORED):
        self.cancel()
        info = zipfile.ZipInfo.from_file(src, name, strict_timestamps=False)
        info.compress_type = compression
        if compression == zipfile.ZIP_DEFLATED:
            if hasattr(info, "compress_level"):
                info.compress_level = 1
            else:  # Python 3.11/3.12 ignore ZipFile.compresslevel for explicit ZipInfo.
                info._compresslevel = 1
        crc = size = 0
        with src.open("rb", buffering=0) as stream:
            self.sources.check(src, os.fstat(stream.fileno()))
            with archive.open(info, "w", force_zip64=True) as writer:
                while count := stream.readinto(self.buffer):
                    self.cancel()
                    block = self.buffer[:count]
                    crc = zlib.crc32(block, crc)
                    size += count
                    writer.write(block)
                    self.done += count
                    self.report("rendering", self.done, max(self.total, 1))
            self.sources.check(src, os.fstat(stream.fileno()))
        if size != self.sources.files[src].st_size:
            raise ValueError(f"素材读取不完整，未交付：{src.name}")
        self.written[name] = (compression, size, crc)

    def verify(self, target, *, metadata=()):
        self.report("verifying")
        with zipfile.ZipFile(target) as archive:
            entries = archive.infolist()
            names = set(archive.namelist())
            if len(entries) != len(names) or names != set(self.written).union(metadata):
                raise RuntimeError("工程包条目清单不一致。")
            for idx, entry in enumerate(entries):
                self.cancel()
                self.report("verifying", idx, len(entries))
                expected = self.written.get(entry.filename)
                if expected is not None:
                    if (entry.compress_type, entry.file_size, entry.CRC) != expected:
                        raise RuntimeError(f"工程包条目校验失败：{entry.filename}")
                    # No second disk pass over multi-GB stored originals.
                    if entry.compress_type == zipfile.ZIP_STORED and entry.file_size > 2 * 1024**2:
                        continue
                with archive.open(entry) as stream:
                    while stream.readinto(self.buffer):
                        self.cancel()
        self.sources.verify(self.cancel)
