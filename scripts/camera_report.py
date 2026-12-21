"""Compare AE toComp samples and real root TIFF centroids against Three.js."""
import json
import math
import sys
from statistics import mean

import numpy as np
from PIL import Image, ImageDraw

from motionforge.io import atomic_json
from scripts.camera_probe import CACHE, CASES, RETIME
from motionforge.core.animation import source_time
from motionforge.schema.project import Project


def report(cache=CACHE):
    rows = json.loads((cache/"measure.json").read_text(encoding="utf-8-sig"))
    observed = {(case,i,key):(x,y) for case,key,i,x,y in rows}
    results = {}
    sheet = Image.new("RGB",(1200,780),"#141922")
    draw = ImageDraw.Draw(sheet)
    cases = CASES+list(RETIME)+(["double-fps"] if cache.name=="direct" else [])
    for row,case in enumerate(cases):
        d = cache/case
        doc = json.loads((d/"project/spec.json").read_text(encoding="utf-8"))
        layer = Project.model_validate(doc).compositions["main"].layers[0]
        path = d/"project"/doc["assets"]["plate"]["cameraSync"]
        samples = json.loads(path.read_text(encoding="utf-8"))["samples"]
        errors, pixels, offsets = [], [], []
        render = d/"ae"/(cache/"render.txt").read_text(encoding="utf-8")
        fps = doc["meta"]["fps"]
        for t in range(fps//4,fps//4+fps):
            i = math.floor(source_time(layer,t/fps,1,12)*12+1e-7)
            sample = samples[i]
            frame, = render.glob(f"sample-{t}-*.tif")
            with Image.open(frame) as im:
                image = im.convert("RGB")
            luma = np.asarray(image.convert("L"),dtype=float)
            clock = sum(1<<b for b in range(4) if luma[-12,12+b*12]>127)
            offsets.append(clock-1-i)
            marks = ImageDraw.Draw(image)
            for p in sample["data"]["points"]:
                if not p["visible"]:
                    continue
                key = p["id"]
                xy = observed[case,i,key]
                errors.append((math.dist(xy,p["screen"]),i,key))
                x,y = map(round,xy)
                crop = luma[y-10:y+11,x-10:x+11]
                if crop.sum() == 0:
                    raise ValueError(f"Missing marker {case} {i} {key}")
                yy,xx = np.indices(crop.shape)
                center = [np.average(axis,weights=crop)+v-9.5 for axis,v in ((xx,x),(yy,y))]
                pixels.append((math.dist(xy,center),i,key))
                marks.ellipse((x-9,y-9,x+9,y+9),outline="#23dfec",width=2)
            if case in CASES and i in (0,4,9):
                col = (0,4,9).index(i)
                image.thumbnail((390,224))
                sheet.paste(image,(400*col+(400-image.width)//2,260*row+30+(224-image.height)//2))
                draw.text((400*col+12,260*row+7),f"{case}    AE {i+3:02d} / Three {i:02d}",fill="white")
        def stats(values):
            worst,index,key = max(values)
            return dict(count=len(values),maxPx=worst,meanPx=mean(v[0] for v in values),
                        worstSourceFrame=index,anchor=key)
        results[case] = dict(projection=stats(errors),raster=stats(pixels),maxFrameOffset=max(map(abs,offsets)))
    sheet.save(cache/"overlay.png")
    atomic_json(cache/"report.json",results)
    print(json.dumps(results,indent=2))
    if any(r["maxFrameOffset"] or r[k]["maxPx"]>.5 for r in results.values() for k in ("projection","raster")):
        raise ValueError("Projection tolerance exceeded")


if __name__ == "__main__":
    report(CACHE/"direct" if "--direct" in sys.argv else CACHE)
