"""Build self-contained sample JSON scenes and render stills through Cinema."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from motionforge.cinema.brand import PRESET
from motionforge.cinema.render import Stage, load_scene

CACHE = Path(__file__).resolve().parents[1] / "tasks/_cache/cinema-brand"


def fixtures(root):
    """Only procedural demo art and audio. No task assets, font files or network needed."""
    root.mkdir(parents=True, exist_ok=True)
    logo = Image.new("L", (900, 480))
    pen = ImageDraw.Draw(logo)
    for dx in [0, 242]:
        pen.polygon([(dx+18, 442), (dx+264, 34), (dx+431, 34), (dx+185, 442)], 255)
    pen.polygon([(552, 442), (683, 225), (815, 442)], 255)
    logo.save(root/"mark.png")
    cards = []
    for i, hue in enumerate(["#EF5030", "#4256EC", "#F8B40D", "#D3EF51", "#F1DAD1", "#89CAF8"]):
        art = Image.new("RGB", (360, 720), hue)
        pen = ImageDraw.Draw(art)
        pen.text((24, 23), "STUDY    /    0"+str(i+1), font=ImageFont.load_default(21), fill="#15131A")
        pen.line((24, 69, 336, 69), fill="#15131A", width=2)
        for j in range(12):
            x, y = 175 + (j-6)*(i-2)*5, 224+j*24
            w = 102+int(41*np.cos(j*.35+i))
            pen.ellipse((x-w, y-105, x+w, y+105), fill="#13111B", outline=hue, width=5)
        pen.text((20, 622), "ORBIT", font=ImageFont.load_default(71), fill="#15131A")
        cards.append(f"study{i}.png")
        art.save(root/cards[-1])
    time = np.arange(4*24000)/24000
    signal = np.sin(2*np.pi*130*time) * np.exp(-np.mod(time,.5)*8.)
    with wave.open(str(root/"click.wav"), "wb") as out:
        out.setparams((1, 2, 24000, 0, "NONE", ""))
        out.writeframes((signal*16500).astype("<i2").tobytes())
    scenes = [
        dict(effect="metal", logo="mark.png", accent="#F55F21"),
        dict(effect="roll", cards=cards, land=2, travel=16, accent="#F9B23B"),
        dict(effect="pulse", music="click.wav", accent="#08C3FF"),
        dict(effect="assemble", logo="mark.png", cards=cards, seed=40, accent="#62DCB7"),
    ]
    for scene in scenes:
        scene.update(beats=8, bpm=120)
        (root/(scene["effect"]+".json")).write_text(json.dumps(scene, indent=2), encoding="utf-8")


def preview(root, portrait, preset=None):
    size = (288, 512) if portrait else (480, 270)
    w, h = size
    timing = {"metal": [.45, 1.62, 2.5, 3.82], "roll": [.39, 1.46, 2.72, 3.85],
              "pulse": [.52, 1.36, 2.06, 2.77], "assemble": [.51, 1.39, 3.08, 3.98]}
    paths = [preset] if preset else [root/f"{name}.json" for name in timing]
    sheet = Image.new("RGB", ((w+4)*4, (h+29)*len(paths)), "#13151B")
    pen = ImageDraw.Draw(sheet)
    with closing(Stage(w, h)) as stage:
        for row, path in enumerate(paths):
            if path.suffix.lower() != ".json":
                raise ValueError("Expected a Cinema JSON preset")
            shot = PRESET.validate_json(path.read_text(encoding="utf-8"))
            name = shot.effect
            draw = load_scene(stage, path)
            for col, position in enumerate(timing[name]):
                t = position / 4 * shot.duration
                raw = stage.frame(draw, t, 30, 4, shutter=.32 if name == "roll" else .46)
                tile = Image.frombytes("RGB", size, raw)
                x, y = col*(w+4), row*(h+29)
                sheet.paste(tile, (x, y))
                pen.text((x+6, y+h+4), f"{name.upper()}    /    {t:.2f} s", "#F5F5F5", ImageFont.load_default(14))
            error = stage.ctx.error
            if error != "GL_NO_ERROR":
                raise RuntimeError(f"{name}: {error}")
    root.mkdir(parents=True, exist_ok=True)
    prefix = f"{preset.stem}-" if preset else ""
    output = root/(prefix + ("portrait.jpg" if portrait else "landscape.jpg"))
    sheet.save(output, quality=94)
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--portrait", action="store_true")
    parser.add_argument("--preset", type=Path, help="Preview one local JSON recipe without rebuilding fixtures")
    args = parser.parse_args()
    if not args.preset:
        fixtures(CACHE)
    preview(CACHE, args.portrait, args.preset)
