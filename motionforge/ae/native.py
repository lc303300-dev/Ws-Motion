"""Editable After Effects properties for the direct AEP writer."""

import math
from contextlib import contextmanager
from threading import RLock

from py_aep import (
    KeyframeEase, KeyframeInterpolationType as Interpolation, MaskMode, ParagraphJustification,
    Shape, TrackMatteType,
)

from motionforge.ae.spec2ae import mapped
from motionforge.core.easing import ease_value


_font_lock = RLock()


@contextmanager
def font_index(faces):
    """Share the exact faces the compiler selected with py-aep's text engine."""
    from py_aep.svg import fonts

    # py-aep 0.21 otherwise scans every OS font again, including unregistered
    # files. Restrict this cache to the write and respect a preloaded index.
    with _font_lock:
        if getattr(fonts, "_ps_index", False) is not None:
            yield
            return
        index = {}
        for face in faces:
            if face and face.ae_name:
                index.setdefault(face.ae_name.lower(), (face.path, face.index, face.version))
        fonts._ps_index = index
        try:
            yield
        finally:
            if fonts._ps_index is index:
                fonts._ps_index = None


def _expand(track, fps, duration):
    """Sample only the temporal segments AE cannot express with a native Bezier."""
    keys = track["k"]
    loop = track.get("loop")
    if not loop and not any(len(row) > 2 and isinstance(row[2], dict) and row[2].get("fx") for row in keys):
        return keys
    from bisect import bisect_right
    from motionforge.core.easing import cubic_bezier

    def sample(frame):
        if loop and frame > keys[-1][0]:
            origin, length, _, pingpong, _ = loop[0]
            turns = (frame - origin) / length
            phase = turns % 1
            frame = origin + length * (1 - phase if pingpong and int(turns) % 2 else phase)
        if frame <= keys[0][0]:
            return keys[0][1]
        if frame >= keys[-1][0]:
            return keys[-1][1]
        i = bisect_right(keys, frame, key=lambda key: key[0])
        start, end = keys[i - 1], keys[i]
        amount = (frame - start[0]) / (end[0] - start[0])
        if len(start) > 2:
            curve = start[2]
            if isinstance(curve, list):
                amount = cubic_bezier(amount, *curve[0])
            elif curve.get("hold"):
                amount = 0
            elif fx := curve.get("fx"):
                amount = ease_value(f"{fx['n']}({fx['a']},{fx['p']})", amount)
        return [a + amount * (b - a) for a, b in zip(start[1], end[1], strict=True)]

    end = duration * fps if loop else keys[-1][0]
    frames = set(range(math.ceil(keys[0][0]), math.ceil(end)))
    frames.update(row[0] for row in keys)
    frames.add(end)
    return [[frame, sample(frame)] for frame in sorted(frames)]


def apply_track(prop, track, fps, factors=(1,), *, duration=None):
    initial = prop.value

    def convert(values):
        result = [value * factor for value, factor in zip(values, factors, strict=True)]
        if len(factors) == 1:
            return result[0]
        return result + list(initial)[len(result):]

    if "v" in track:
        prop.value = convert(track["v"])
        return
    keys = _expand(track, fps, duration or track.get("duration", 0))
    prop.set_values_at_times([row[0] / fps for row in keys], [convert(row[1]) for row in keys])
    for start, end in zip(keys, keys[1:]):
        if len(start) < 3:
            continue
        start_frame, first, curve = start
        end_frame, last = end[:2]
        left, right = prop.nearest_key(start_frame / fps), prop.nearest_key(end_frame / fps)
        if isinstance(curve, dict):
            if curve.get("hold"):
                left.out_interpolation_type = Interpolation.HOLD
            continue
        outgoing, incoming = [], []
        for i in range(len(left.out_temporal_ease)):
            x1, y1, x2, y2 = curve[min(i, len(curve) - 1)]
            x1, x2 = max(.001, x1), min(.999, x2)
            delta = (last[i] - first[i]) * factors[i] if i < len(factors) else 0
            slope = delta * fps / (end_frame - start_frame)
            outgoing.append(KeyframeEase(slope * y1 / x1, x1 * 100))
            incoming.append(KeyframeEase(slope * (1 - y2) / (1 - x2), (1 - x2) * 100))
        left.out_interpolation_type = right.in_interpolation_type = Interpolation.BEZIER
        left.out_temporal_ease, right.in_temporal_ease = outgoing, incoming


def _map(track, fn):
    if "v" in track:
        return {"v": fn(track["v"])}
    return {**track, "k": [[t, fn(v), *ease] for t, v, *ease in track["k"]]}


def _color(prop, value, fps):
    apply_track(prop, _map(value, lambda rgba: [*rgba[:3], 1]), fps, (1, 1, 1, 1))


def text_layer(comp, entry, fonts, fps):
    doc = entry["doc0"]
    font = fonts[doc["ff"] + "|" + str(doc["fw"]) + "|" + doc["fst"]]
    layer = comp.add_text((doc["txt"] or " ").replace("\r\n", "\n").replace("\n", "\r"))
    prop = layer.text.property("ADBE Text Document")
    value = prop.value
    value.font = font["ps"]
    value.font_size = doc["fs"]
    value.apply_fill = True
    value.fill_color = doc["col"]
    value.tracking = round(doc["ls"] * 1000)
    value.auto_leading = False
    value.leading = doc["leading"]
    value.justification = {
        "center": ParagraphJustification.CENTER_JUSTIFY,
        "right": ParagraphJustification.RIGHT_JUSTIFY,
    }.get(doc["justify"], ParagraphJustification.LEFT_JUSTIFY)
    prop.value = value
    if controls := entry.get("textControls"):
        expression = ["var s = text.sourceText.style;"]
        for key, curve in controls.items():
            kind = "ADBE Color Control" if key == "FillColor" else "ADBE Slider Control"
            fx = layer.effects.add_property(kind)
            fx.name = "MotionForge " + key
            parameter = fx.property(kind + "-0001")
            if key == "FillColor":
                _color(parameter, curve, fps)
            else:
                apply_track(parameter, curve, fps)
            expression.append(f's = s.set{key}(effect("{fx.name}")(1));')
        prop.expression = "\n".join([*expression, "s;"])
    if animation := entry.get("textAnimator"):
        animators = layer.text.property("ADBE Text Animators")
        for i, span in enumerate(animation["ranges"], 1):
            animator = animators.add_property("ADBE Text Animator")
            animator.name = f"逐字动画 {i}"
            props = animator.property("ADBE Text Animator Properties")
            if any(animation["offset"]):
                # AE 25.5 discards the static spatial value written by
                # py-aep even though it reads back correctly. One native key
                # holds the position while the range selector varies its mix.
                position = props.add_property("ADBE Text Position 3D")
                position.set_value_at_time(entry["inF"] / fps, [*animation["offset"], 0])
            props.add_property("ADBE Text Opacity").value = animation["opacity"]
            if tuple(animation["scale"]) != (100, 100):
                props.add_property("ADBE Text Scale 3D").value = [*animation["scale"], 100]
            if animation["rotation"]:
                props.add_property("ADBE Text Rotation").value = animation["rotation"]
            selector = animator.property("ADBE Text Selectors").add_property("ADBE Text Selector")
            advanced = selector.property("ADBE Text Range Advanced")
            advanced.property("ADBE Text Range Type2").value = 2
            advanced.property("ADBE Text Range Units").value = 2
            selector.property("ADBE Text Index End").value = span["last"]
            selector.property("ADBE Text Index Start").value = span["first"]
            apply_track(advanced.property("ADBE Text Selector Max Amount"), span["amount"], fps)
    return layer


def text_effect_source(folder, entry, fonts, duration, fps):
    """AE 25.5 reports 26::335 on direct-written text with pixel effects.

    Put just the editable characters and their animator in a native source comp.
    Keep masks, filters and motion on its single timeline instance.
    """
    doc = entry["doc0"]
    left, top, right, bottom = doc["bounds"]
    size = doc["fs"]
    controls = entry.get("textControls", {})
    maximum = max([size, *(v[0] for _, v, *_ in controls.get("FontSize", {}).get("k", []))])
    pad = max(64, 2 * maximum, *(abs(x) for x in entry.get("textAnimator", {}).get("offset", [])))
    ratio = maximum / size
    x = math.ceil(pad - min(0, left) * ratio)
    y = math.ceil(pad - min(0, top) * ratio)
    width = min(30000, math.ceil(x + max(0, right) * ratio + pad))
    height = min(30000, math.ceil(y + max(0, bottom) * ratio + pad))
    source = folder.add_comp("文字 · " + entry["label"], width, height, 1, duration, fps)
    text = text_layer(source, entry, fonts, fps)
    text.name = entry["label"]
    text.transform.anchor_point.value = [0, 0, 0]
    text.transform.position.value = [x, y, 0]
    if entry.get("shimmer"):
        shimmer(source, text, entry, fps)
    return source, (x, y)


def paths(structure, flat, scale=(1, 1), offset=(0, 0)):
    """Convert absolute SVG handles to AE handles relative to their vertices."""
    it = iter(flat)
    sx, sy = scale
    ox, oy = offset
    for count, closed in structure:
        vertices = [[(next(it) + ox) / sx, (next(it) + oy) / sy] for _ in range(count)]
        incoming, outgoing = (
            [[(next(it) + ox) / sx - x, (next(it) + oy) / sy - y] for x, y in vertices] for _ in range(2)
        )
        yield Shape(vertices=vertices, in_tangents=incoming, out_tangents=outgoing, closed=bool(closed))


def _paint(contents, name, color, fps):
    paint = contents.add_property("ADBE Vector Graphic - " + name)
    _color(paint.property(f"ADBE Vector {name} Color"), color, fps)
    apply_track(paint.property(f"ADBE Vector {name} Opacity"), _map(color, lambda v: [v[3]]), fps, (100,))
    return paint


def _path_keys(curve, fps, create):
    data = [(0, curve["v"])] if "v" in curve else curve["k"]
    shapes = [(t / fps, list(paths(struct, flat))) for t, (struct, flat) in data]
    for i in range(max(len(row) for _, row in shapes)):
        prop = create(i)
        if len(shapes) == 1:
            prop.value = shapes[0][1][i]
            continue
        values = [row[i] if i < len(row) else Shape(vertices=[[0, 0], [0, 0]]) for _, row in shapes]
        prop.set_values_at_times([time for time, _ in shapes], values)
        for key, first, last in zip(prop.keyframes, values, values[1:]):
            if len(first.vertices) != len(last.vertices):
                key.out_interpolation_type = Interpolation.HOLD


def shape_layer(comp, entry, fps):
    layer = comp.add_shape()
    root = layer.property("ADBE Root Vectors Group")
    for item in entry["items"]:
        group = root.add_property("ADBE Vector Group")
        group.name = item["name"]
        contents = group.property("ADBE Vectors Group")
        def add_path(_):
            path = contents.add_property("ADBE Vector Shape - Group")
            return path.property("ADBE Vector Shape")

        _path_keys(item.get("geometryKeys", {"v": (item["struct"], item["geom"]["v"])}), fps, add_path)
        if trim := item.get("trim"):
            effect = contents.add_property("ADBE Vector Filter - Trim")
            for key, name in (("s", "Start"), ("e", "End"), ("o", "Offset")):
                apply_track(effect.property("ADBE Vector Trim " + name), trim[key], fps)
        if "stroke" in item:
            stroke = _paint(contents, "Stroke", item["stroke"], fps)
            apply_track(stroke.property("ADBE Vector Stroke Width"), item["sw"], fps)
            stroke.property("ADBE Vector Stroke Line Cap").value = item["cap"]
            stroke.property("ADBE Vector Stroke Line Join").value = item["join"]
            if dash := item.get("dash"):
                group = stroke.property("ADBE Vector Stroke Dashes")
                values = dash["arr"]
                if len(values) % 2:
                    values *= 2
                for i, length in enumerate(values[:6]):
                    name = "Dash" if i % 2 == 0 else "Gap"
                    prop = group.property(f"ADBE Vector Stroke {name} {i // 2 + 1}")
                    if "lengths" in dash:
                        apply_track(prop, _map(dash["lengths"], lambda v: [v[i % len(v)]]), fps)
                    else:
                        prop.value = length
                apply_track(group.property("ADBE Vector Stroke Offset"), dash.get("offset", {"v": [dash["off"]]}), fps)
        if "fill" in item:
            fill = _paint(contents, "Fill", item["fill"], fps)
            fill.property("ADBE Vector Fill Rule").value = item["fr"]
    return layer


def masks(layer, entry, scale, offset, fps):
    def add(shape, mode, name):
        mask = layer.masks.add_property("ADBE Mask Atom")
        mask.name = name
        mask.mask_mode = mode
        mask.property("ADBE Mask Shape").value = shape
        return mask

    if entry.get("fit") == "cover" and max(offset) > .001:
        x, y = (v / s for v, s in zip(offset, scale))
        w, h = entry["w"] / scale[0], entry["h"] / scale[1]
        add(Shape(vertices=[[x, y], [x + w, y], [x + w, y + h], [x, y + h]]), MaskMode.ADD, "画幅裁切")
    def groups(specs):
        for i, mask in enumerate(specs):
            if mask.get("empty"):
                yield i, 0, {}, Shape(vertices=[[0, 0], [0, 0]])
                continue
            for j, shape in enumerate(paths(mask["structure"], mask["flat"], scale, offset)):
                yield i, j, mask, shape

    animated = entry.get("maskKeys", {}).get("k")
    if animated:
        rows = [(f / fps, list(groups(items))) for f, items in animated]
        for index in range(max(len(items) for _, items in rows)):
            sample = next(items[index] for _, items in rows if len(items) > index)
            i, j, spec, shape = sample
            mode = MaskMode.INTERSECT if layer.masks.num_properties else MaskMode.ADD
            if spec.get("inverted"):
                mode = MaskMode.SUBTRACT
            if j and spec.get("evenOdd"):
                mode = MaskMode.DIFFERENCE
            mask = add(shape, mode, f"蒙版 {i + 1}.{j + 1}")
            prop = mask.property("ADBE Mask Shape")
            prop.set_values_at_times([t for t, _ in rows], [
                row[index][-1] if len(row) > index else Shape(vertices=[[0, 0], [0, 0]]) for _, row in rows])
        return
    for i, mask in enumerate(entry.get("masks", ())):
        if mask.get("empty"):
            layer.enabled = False
            continue
        for j, shape in enumerate(paths(mask["structure"], mask["flat"], scale, offset)):
            mode = MaskMode.INTERSECT if layer.masks.num_properties else MaskMode.ADD
            if mask["inverted"]:
                mode = MaskMode.SUBTRACT
            if j and mask.get("evenOdd"):
                mode = MaskMode.DIFFERENCE
            add(shape, mode, f"蒙版 {i + 1}.{j + 1}")


def effects(layer, entry, fps, scale, offset):
    names = {"blur": "ADBE Gaussian Blur 2", "ramp": "ADBE Ramp",
             "tint": "ADBE Tint", "hue_saturation": "ADBE Color Balance (HLS)"}
    for spec in entry.get("motionEffects", ()):
        kind = spec["type"]
        name = names.get(kind, "ADBE Drop Shadow")
        fx = layer.effects.add_property(name)

        def param(number):
            return fx.property(f"{name}-{number:04d}")

        color = spec.get("colorTrack", {"v": spec["rgb"]})
        if kind == "blur":
            param(3).value = 0
            apply_track(param(1), spec["radius"], fps)
        elif kind == "ramp":
            for number, key in ((1, "start"), (3, "end")):
                points = spec.get(key + "Track", {"v": spec[key]})
                adjusted = _map(points, lambda point: [(p + o) / s for p, o, s in zip(point, offset, scale)])
                apply_track(param(number), adjusted, fps, (1, 1))
            _color(param(2), color, fps)
            _color(param(4), spec.get("colorTrack2", {"v": spec["rgb2"]}), fps)
            apply_track(param(7), mapped(spec["opacity"], lambda x: (1 - x) * 100), fps)
        elif kind == "tint":
            _color(param(1), color, fps)
            _color(param(2), color, fps)
            apply_track(param(3), spec["opacity"], fps, (100,))
        elif kind == "hue_saturation":
            apply_track(param(1), spec["hue"], fps)
            apply_track(param(3), spec["saturation"], fps)
        else:
            _color(param(1), color, fps)
            apply_track(param(2), spec["opacity"], fps, (255,))
            apply_track(param(3), spec["angle"], fps)
            apply_track(param(4), spec["distance"], fps)
            apply_track(param(5), spec["radius"], fps)


def shear(layer, entry, fps):
    control = 'effect("MotionForge Skew")(1)'
    left = entry["shearPart"] == "left"
    if left:
        slider = layer.effects.add_property("ADBE Slider Control")
        slider.name = "MotionForge Skew"
        apply_track(slider.property("ADBE Slider Control-0001"), entry["shear"], fps)
    else:
        control = "thisLayer.parent." + control
    formula = (f"var k=Math.tan(degreesToRadians({control}));\n"
               "var a=(k==0)?0:Math.atan2(2*k,k*k)/2;\n")
    layer.transform.rotation.expression = formula + (
        "radiansToDegrees(a);" if left else "radiansToDegrees(Math.atan2(-Math.cos(a)*k-Math.sin(a),Math.cos(a)));")
    if left:
        layer.transform.scale.expression = formula + (
            "var s=Math.sqrt(1+k*k/2+Math.abs(k)*Math.sqrt(1+k*k/4)); [s*100,100/s];")


def shimmer(comp, text, entry, fps):
    spec = entry["shimmer"]
    matte = text.duplicate()
    matte.name = "扫光蒙版 · " + entry["label"]
    matte.shy = True
    sweep = comp.add_shape()
    sweep.name = "扫光 · " + entry["label"]
    sweep.in_point, sweep.out_point = text.in_point, text.out_point
    sweep.enabled = text.enabled
    content = sweep.property("ADBE Root Vectors Group")
    rect = content.add_property("ADBE Vector Shape - Rect")
    controls = spec.get("controls", {"v": [spec["w"], spec["angle"], *spec["peak"]]})
    apply_track(rect.property("ADBE Vector Rect Size"),
                _map(controls, lambda v: [max(16, v[0] * .34), max(40, spec["h"] * 1.6)]), fps, (1, 1))
    _paint(content, "Fill", _map(controls, lambda v: v[2:6]), fps)
    blur = sweep.effects.add_property("ADBE Gaussian Blur 2")
    blur.property("ADBE Gaussian Blur 2-0003").value = 0
    blur.property("ADBE Gaussian Blur 2-0002").value = 2
    apply_track(blur.property("ADBE Gaussian Blur 2-0001"), _map(controls, lambda v: [max(20, v[0] * .36)]), fps)
    transform = sweep.transform
    transform.anchor_point.value = [0, 0, 0]
    apply_track(transform.rotation, _map(controls, lambda v: [v[1]]), fps)
    transform.position.dimensions_separated = True
    for index, name in enumerate(("cx", "cy")):
        position = _map(controls, lambda v: [v[6 + index]]) if "controls" in spec else spec[name]
        apply_track(transform.position.get_separation_follower(index), position, fps)
    sweep.set_parent_with_jump(text)
    sweep.set_track_matte(matte, TrackMatteType.ALPHA)
    matte.enabled = False
    matte.text.property("ADBE Text Document").expression = "thisComp.layer(index+1).text.sourceText;"
    return matte
