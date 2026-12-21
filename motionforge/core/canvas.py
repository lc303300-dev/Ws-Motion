"""Plan encoder-safe render canvases from a design artboard.

Every project keeps its artboard pixels in ``meta.designCanvas`` so imported
coordinates stay exact, and encodes at a standard ``meta.renderCanvas``. MP4
(yuv420p) and WebM (yuva420p) require even sides, and a 1920 longest edge keeps
vertical 9:16 at 1080×1920 instead of inheriting an artboard width such as 1125.
"""

import math

from motionforge.core.defaults import LONG_EDGE

SCHEMA_MAX = 16384


def _side(value, limit):
    """Round up to the next even integer and clamp to the schema range."""
    side = int(math.ceil(value))
    side += side % 2
    return max(2, min(limit, side))


def even_sides(width, height):
    """Return width/height rounded up to even integers."""
    for value in (width, height):
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("canvas dimensions must be positive numbers")
    return _side(width, SCHEMA_MAX), _side(height, SCHEMA_MAX)


def fit_long_edge(width, height, long_edge=LONG_EDGE):
    """Scale the design canvas so its longest edge is long_edge, sides even."""
    if not isinstance(long_edge, int) or not 2 <= long_edge <= SCHEMA_MAX:
        raise ValueError(f"long edge must be an integer in 2..{SCHEMA_MAX}")
    limit = long_edge - long_edge % 2
    for value in (width, height):
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("canvas dimensions must be positive numbers")
    scale = limit / max(width, height)
    return _side(width * scale, limit), _side(height * scale, limit)


def render_canvas(width, height, *, long_edge=LONG_EDGE, width_override=None):
    """Pick the render canvas for an artboard, honouring an explicit width."""
    if width_override is not None:
        return even_sides(width_override, round(width_override * height / width))
    return fit_long_edge(width, height, long_edge)


def plan(design, long_edge=LONG_EDGE):
    """Describe how an artboard maps onto its render canvas."""
    width, height = design["width"], design["height"]
    render_width, render_height = fit_long_edge(width, height, long_edge)
    return {
        "design": {"width": width, "height": height},
        "render": {"width": render_width, "height": render_height},
        "longEdge": max(width, height),
        "renderLongEdge": max(render_width, render_height),
        "even": render_width % 2 == 0 and render_height % 2 == 0,
        "factor": render_width / width,
    }
