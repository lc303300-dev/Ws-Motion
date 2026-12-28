import { CUT_EPSILON } from "./media-time.js";
// Layers are in display priority order. Assign each elementary interval to
// its first covering layer, skipping ranges already filled by earlier layers.
// Both editors use the same half-open cuts, including holes between clips.
export function pictureSpans(entries, duration) {
  const points = new Set([0, duration]);
  for (const {start, end} of entries) {
    if (start > 0 && start < duration) points.add(start);
    if (end > 0 && end < duration) points.add(end);
  }
  const cuts = [...points].sort((a,b) => a-b);
  const index = new Map(cuts.map((t,i) => [t,i]));
  const owner = new Array(cuts.length - 1);
  const next = Uint32Array.from(cuts, (_,i) => i);
  function free(i) {
    while (next[i] !== i) {
      next[i] = next[next[i]];
      i = next[i];
    }
    return i;
  }
  for (const item of entries) {
    const lo = Math.max(0, item.start), hi = Math.min(duration, item.end);
    if (!(lo < hi)) continue;
    const stop = index.get(hi);
    for (let i = free(index.get(lo)); i < stop; i = next[i]) {
      owner[i] = item;
      next[i] = free(i+1);
    }
  }
  const spans = [];
  for (let i = 0; i < owner.length; i++) {
    const item = owner[i], last = spans.at(-1);
    if (last && last.item === item) last.end = cuts[i+1];
    else spans.push({item, start:cuts[i], end:cuts[i+1]});
  }
  return spans;
}

// Sorted, non-overlapping spans. -1 means the first span is still ahead.
export function spanIndex(spans, time) {
  let lo = 0, hi = spans.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (spans[mid].start <= time + CUT_EPSILON) lo = mid + 1;
    else hi = mid;
  }
  return lo - 1;
}
