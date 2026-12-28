// Mirrors motionforge/core/timebase.py. Edits round time to nanoseconds.
export const CUT_EPSILON = 1e-9;
export const frameCount = (seconds, fps) => Math.ceil((seconds - CUT_EPSILON) * fps);

// Only bias the HTMLMediaElement seek, never the timeline or export clock.
// WebM timestamps round to milliseconds (e.g. 2/30 s is stored as 67 ms).
// At a frame boundary aim just inside it. Preserve precise off-grid trims.
export function videoSeekTime(seconds, fps) {
  if (Number.isInteger(seconds)) return seconds;
  const frame = seconds * fps;
  const boundary = fps > 0 && Math.abs(frame - Math.round(frame)) < .00001;
  return (Math.ceil(seconds * 1e6) + (boundary ? 510 : 2)) / 1e6;
}
