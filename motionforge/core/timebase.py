"""Shared half-open frame boundaries. Studio serializes edits to nanoseconds."""

import math

# Compare cut points with a small tolerance, without changing the evaluation
# time of animations, audio or source frame clocks.
CUT_EPSILON = 1e-9


def frame_count(duration, fps):
    """Frames before an exclusive out point, also the first frame at/after an in point."""
    return math.ceil((duration - CUT_EPSILON) * fps)
