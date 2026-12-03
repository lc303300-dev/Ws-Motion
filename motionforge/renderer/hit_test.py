"""Serialize design-space oriented bounds for the Studio overlay."""

from motionforge.core.timeline import point


def hit_box(state, bounds, composition):
    l, t, r, b = bounds
    layer = state.layer
    return {"id": layer.id, "composition": composition, "name": layer.name or layer.id, "type": layer.type,
            "vertices": [point(state.matrix, x, y) for x, y in ((l, t), (r, t), (r, b), (l, b))],
            "anchor": state.anchor, "parentMatrix": state.parent_matrix, "text": layer.text}
