"""Rolling lossless reference for explicitly requested contact-sheet comparisons."""
import os
import tempfile

from PIL import Image, ImageChops, ImageDraw, PngImagePlugin

from motionforge.io import replace_file
from .agent_context import folder
from .review import fingerprint


def compare(path, sheet, times, fps, cols, tile, pad, label, region):
    width, height = tile
    base = folder(path)
    base.mkdir(parents=True, exist_ok=True)
    reference = base / "reference.png"
    if reference.is_symlink():
        raise ValueError("验帧缓存不能为链接")
    plan = fingerprint([times, fps, cols, tile, pad, label, region])
    previous = None
    if reference.is_file():
        try:
            with Image.open(reference) as saved:
                if saved.info.get("plan") == plan and saved.size == sheet.size:
                    previous = saved.convert("RGB")
        except OSError:
            pass
    info = PngImagePlugin.PngInfo()
    info.add_text("plan", plan)
    with tempfile.NamedTemporaryFile(dir=base, suffix=".png", delete=False) as tmp:
        temp = tmp.name
    try:
        sheet.save(temp, pnginfo=info)
        replace_file(temp, reference)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    if previous is None:
        return sheet, times, tile, "baseline", None

    changed = []
    left, top, right, bottom = width, height, 0, 0
    for i, t in enumerate(times):
        x = pad + i % cols * (width + pad)
        y = pad + i // cols * (height + pad + label)
        box = (x, y, x + width, y + height)
        current = sheet.crop(box)
        diff = ImageChops.difference(current, previous.crop(box)).getbbox()
        if diff:
            changed.append((t, current))
            a, b, c, d = diff
            left, top = min(left, a), min(top, b)
            right, bottom = max(right, c), max(bottom, d)
    if not changed:
        return None, [], tile, "identicalSamples", None
    # Keep a small margin and room for frame labels.
    x0, y0 = max(0, left-8), max(0, top-8)
    x1, y1 = min(width, right+8), min(height, bottom+8)
    x0 = max(0, min(x0, x1-128))
    x1 = min(width, max(x1, x0+128))
    bounds = (x0, y0, x1, y1)
    w, h = x1-x0, y1-y0
    cols = min(cols, len(changed))
    rows = (len(changed)+cols-1)//cols
    output = Image.new("RGB", (pad+cols*(w+pad), pad+rows*(h+pad+label)), "#181A1F")
    draw = ImageDraw.Draw(output)
    for i, (t, image) in enumerate(changed):
        x, y = pad+i%cols*(w+pad), pad+i//cols*(h+pad+label)
        output.paste(image.crop(bounds), (x, y))
        draw.text((x+4, y+h+4), f"{t:.2f}s  f{round(t*fps)}", fill="#E6E8EE")
    return output, [t for t, _ in changed], (w, h), "pixelDiff", bounds
