"""Timeline properties shared by Studio prefetch and movie rendering."""


def continuous_plate(project):
    """One uninterrupted video and at most one simple overlay at a time."""
    layers = [layer for layer in project.compositions["main"].layers if layer.enabled]
    duration = project.meta.duration
    if (not layers or layers[0].type != "video" or layers[0].start > 0 or (layers[0].out or duration) < duration
            or layers[0].effects or layers[0].masks or layers[0].timeRemap or layers[0].playbackRate != 1):
        return False
    overlays = sorted(layers[1:], key=lambda layer: layer.start)
    return (all(layer.type == "image" and layer.blend == "normal" and not any(e.tracks for e in layer.effects)
                and not layer.masks for layer in overlays)
            and all((a.out or duration) <= b.start for a, b in zip(overlays, overlays[1:])))


def per_frame_filters(project):
    """These filters cannot use a static image sprite and can dominate the render."""
    return any(layer.enabled and layer.effects and (
        layer.type != "image" or layer.masks or any(effect.tracks for effect in layer.effects)
    ) for comp in project.compositions.values() for layer in comp.layers)
