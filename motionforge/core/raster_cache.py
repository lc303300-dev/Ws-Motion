"""Byte-bounded LRU for four-channel Skia raster images and their metadata."""

import weakref
from collections import OrderedDict

import skia


def cpu_image(info, pixels, row_bytes):
    """Borrow pixels for synchronous CPU draws, pinning them to the Python image."""
    # MakeRasterData does not take a Python reference. Never return this
    # to a recording canvas that could retain the native image independently.
    view = memoryview(pixels)
    image = skia.Image.MakeRasterData(info, view, row_bytes)
    weakref.finalize(image, view.release)
    return image


class RasterCache:
    def __init__(self, max_bytes, max_items=256):
        self.max_bytes = max_bytes
        self.max_items = max_items
        self._entries = OrderedDict()
        self.bytes = 0

    def __len__(self):
        return len(self._entries)

    def clear(self):
        self._entries.clear()
        self.bytes = 0

    def get(self, key):
        entry = self._entries.get(key)
        if entry is not None:
            self._entries.move_to_end(key)
            return entry[0]
        return None

    def put(self, key, image, *metadata):
        size = image.width() * image.height() * 4
        value = (image, *metadata) if metadata else image
        old = self._entries.pop(key, None)
        if old is not None:
            self.bytes -= old[1]
        if size <= self.max_bytes:
            self._entries[key] = value, size
            self.bytes += size
            while self.bytes > self.max_bytes or len(self._entries) > self.max_items:
                self.bytes -= self._entries.popitem(last=False)[1][1]
        return value
