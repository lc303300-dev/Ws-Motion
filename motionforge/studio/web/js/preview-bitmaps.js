// Images, baked text, and glyph atlases share one working set. Protect the
// visible frame so a large stack never evicts itself while decoding.
export class PreviewBitmaps {
  constructor(limit = 128 * 1024 ** 2, maxItems = 400) {
    this.limit = limit;
    this.maxItems = maxItems;
    this.items = new Map();
    this.bytes = 0;
    this.frame = 0;
  }

  beginFrame() {
    this.frame++;
    this.drawing = true;
  }

  endFrame() {
    this.drawing = false;
    this.trim();
  }

  get(key) {
    const entry = this.items.get(key);
    if (entry) {
      if (this.drawing) entry.frame = this.frame;
      this.items.delete(key);
      this.items.set(key, entry);
    }
    return entry;
  }

  load(key, decode, ready) {
    const entry = {bitmap: null, failed: false, bytes: 0, frame: this.drawing ? this.frame : -1,
      controller: new AbortController()};
    this.items.set(key, entry);
    entry.promise = decode(entry, entry.controller.signal).then(bitmap => {
      if (this.items.get(key) !== entry) {
        bitmap.close();
        return;
      }
      entry.bitmap = bitmap;
      entry.bytes = 4 * bitmap.width * bitmap.height;
      this.bytes += entry.bytes;
      this.trim();
      if (this.items.get(key) === entry) ready();
      return entry;
    }).catch(() => {
      entry.failed = true;
      if (this.items.get(key) === entry) ready();
    });
    return entry;
  }

  trim() {
    if (this.drawing) return;
    for (const [key, entry] of this.items) {
      if (this.bytes <= this.limit && this.items.size <= this.maxItems) break;
      if (entry.frame !== this.frame) this.remove(key, entry);
    }
  }

  remove(key, entry) {
    this.items.delete(key);
    this.bytes -= entry.bytes;
    if (entry.bitmap) entry.bitmap.close();
    else entry.controller.abort();
  }

  reset(all) {
    for (const [key, entry] of this.items) {
      // In-flight bake calls are pinned to a specific server revision.
      if (all || entry.failed || (!entry.bitmap && key.startsWith("["))) this.remove(key, entry);
    }
  }
}
