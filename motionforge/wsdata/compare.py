"""Compare two local timeline packages without assuming identical cut positions."""
from pathlib import Path
import zipfile
import numpy as np

from .archive import compact_read, verify, ROOT
from .contract import parse_snapshot
from .media import movie


def frames(snap, z, targets):
    name = "media/"+snap.samples[0].id+".mp4"
    samples = {}
    with z.open(name) as video, movie(video,proxy=True) as (container, stream):
        for index,frame in enumerate(container.decode(stream)):
            if index in targets:
                samples[index] = frame.reformat(96,54,format="rgb24").to_ndarray()
    if samples.keys()!=targets:
        raise ValueError("无法定位全部对比帧")
    return samples


def points(p):
    first,end = p.frames
    return [first+round((end-first-1)*k/10) for k in (1,5,9)]


def compare(before, after, *, root=ROOT):
    paths = [Path(p).absolute() for p in (before,after)]
    info = [verify(p,root=root) for p in paths]
    with zipfile.ZipFile(paths[0]) as left, zipfile.ZipFile(paths[1]) as right:
        a,b = [parse_snapshot(compact_read(z,"snapshot.json")) for z in (left,right)]
        if a.work!=b.work:
            raise ValueError("只能比较同一作品的两个归档")
        old,new = [{p.id:p for p in s.placements if p.enabled} for s in (a,b)]
        common = sorted(old.keys() & new.keys(),key=lambda k:old[k].frames)
        visual = all(i.get("videoSource")=="timeline" for i in info)
        if visual and common:
            x,y = [frames(s,z,{i for k in common for i in points(layers[k])})
                   for s,z,layers in ((a,left,old),(b,right,new))]
        rows = []
        for k in common:
            u,v = old[k],new[k]
            row = dict(placement=k, before=list(u.frames), after=list(v.frames),
                       sameAssetId=u.asset==v.asset, sourceMapChanged=(u.mapping,u.anchors)!=(v.mapping,v.anchors))
            if visual:
                pt = list(zip(points(u),points(v)))
                row.update(framePairs=pt,rgbMAE=[round(float(np.abs(x[i].astype(float)-y[j]).mean()),4)
                                                for i,j in pt])
            rows.append(row)
    return dict(ok=True, before=info[0]["packageId"], after=info[1]["packageId"],
                fps=[a.fps,b.fps],added=sorted(new.keys()-old.keys()),removed=sorted(old.keys()-new.keys()),
                sampling="relative_10_50_90" if visual else "no_aligned_timeline",
                compared=len(rows),placements=rows)
