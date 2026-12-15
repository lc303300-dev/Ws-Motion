"""Offline import of local OSM XML and classified LAS/LAZ, no scene generation."""
import math
from pathlib import Path
import tempfile

import numpy as np

from motionforge.io import atomic_json


def footprints(path):
    from defusedxml import ElementTree as xml
    from defusedxml.common import DefusedXmlException

    nodes, ways = {}, []
    skipped = dict(relations=0, openWays=0, missingNodes=0)
    try:
        events = xml.iterparse(path, events=("start", "end"))
        _, root = next(events)
        if root.tag != "osm":
            raise ValueError("需要 OSM XML 文件")
        for event, item in events:
            if event != "end":
                continue
            if item.tag == "node":
                nodes[item.attrib["id"]] = [float(item.attrib["lon"]), float(item.attrib["lat"])]
            elif item.tag in {"way", "relation"}:
                tags = {t.attrib["k"]: t.attrib["v"] for t in item.findall("tag")}
                if tags.get("building", "no") != "no":
                    if item.tag == "relation":
                        skipped["relations"] += 1
                    else:
                        ways.append((item.attrib["id"], [n.attrib["ref"] for n in item.findall("nd")], tags))
            else:
                continue
            root.clear()
    except (KeyError, xml.ParseError, DefusedXmlException, StopIteration) as error:
        raise ValueError("OSM XML 无效") from error
    features = []
    for key, refs, tags in ways:
        if len(refs) < 4 or refs[0] != refs[-1]:
            skipped["openWays"] += 1
            continue
        if any(ref not in nodes for ref in refs):
            skipped["missingNodes"] += 1
            continue
        ring = [nodes[ref] for ref in refs]
        features.append(dict(type="Feature", id="way/"+key, properties=tags,
                             geometry=dict(type="Polygon", coordinates=[ring])))
    if not features:
        raise ValueError(f"没有完整的建筑闭合 way，跳过统计 {skipped}")
    return dict(type="FeatureCollection", features=features), skipped


def grids(path, directory, cell, fill):
    import laspy
    import rasterio
    from rasterio.fill import fillnodata
    from rasterio.transform import from_origin

    if not 0 < cell < math.inf or not 0 <= fill <= 100:
        raise ValueError("网格间距必须为正，地面插值半径为 0–100 像素")
    with laspy.open(path) as source:
        crs = source.header.parse_crs()
        if (not crs or not crs.is_projected or len(crs.axis_info) < 2
                or any(a.unit_conversion_factor != 1 for a in crs.axis_info)):
            raise ValueError("LAS/LAZ 需自带米制投影坐标系")
        x0, y0 = source.header.mins[:2]
        x1, y1 = source.header.maxs[:2]
        w, h = math.floor((x1-x0)/cell)+1, math.floor((y1-y0)/cell)+1
        if min(w, h) < 1 or w*h > 16_000_000:
            raise ValueError("网格异常或过大，请分区或增大网格间距")
        ground = np.full((h, w), np.inf, np.float32)
        surface = np.full((h, w), -np.inf, np.float32)
        for points in source.chunk_iterator(500_000):
            keep = ~np.isin(points.classification, [7, 18]) & (np.asarray(points.withheld) == 0)
            x = np.floor((np.asarray(points.x)[keep]-x0)/cell).astype(np.int64)
            y = np.floor((y1-np.asarray(points.y)[keep])/cell).astype(np.int64)
            if np.any((x < 0) | (y < 0) | (x >= w) | (y >= h)):
                raise ValueError("点超出 LAS 文件头范围")
            z = np.asarray(points.z)[keep]
            is_ground = np.asarray(points.classification)[keep] == 2
            np.minimum.at(ground, (y[is_ground], x[is_ground]), z[is_ground])
            np.maximum.at(surface, (y, x), z)
    measured = np.isfinite(ground)
    if not measured.any():
        raise ValueError("没有分类为 2 的有效地面点")
    ground[~measured] = np.nan
    surface[~np.isfinite(surface)] = np.nan
    if fill:
        ground = fillnodata(ground, mask=measured.astype(np.uint8), max_search_distance=fill)
    filled = ~measured & np.isfinite(ground)
    for name, data in (("dtm", ground), ("dsm", surface), ("interpolated", filled.astype(np.float32))):
        with rasterio.open(directory/(name+".tif"), "w", driver="GTiff", crs=crs, count=1,
                           transform=from_origin(x0, y1, cell, cell), width=w, height=h,
                           dtype="float32", nodata=np.nan, compress="deflate") as dst:
            dst.write(data, 1)
    return dict(measuredGround=int(measured.sum()), interpolated=int(filled.sum()),
                grid=[w, h], cell=cell, fillRadius=fill)


def prepare(args):
    from types import SimpleNamespace
    from .geo import analyze
    dest = args.output.resolve()
    if dest.exists() or args.output.is_symlink():
        raise ValueError("请指定新目录")
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)
        try:
            doc, skipped = footprints(args.source)
            stats = grids(args.points, stage, args.cell, args.fill)
        except ImportError as error:
            raise ValueError("需要可选 geo 和 lidar 依赖") from error
        geo = stage/"footprints.geojson"
        atomic_json(geo, doc)
        inputs = SimpleNamespace(source=geo, dtm=stage/"dtm.tif", dsm=stage/"dsm.tif", output=stage/"report.json")
        summary = analyze(inputs, published=dest)
        stats.update(skipped=skipped, inputs=[str(p.resolve()) for p in (args.source, args.points)],
                     attribution="© OpenStreetMap contributors (ODbL)", verticalDatumVerified=False)
        atomic_json(stage/"import.json", stats)
        stage.rename(dest)
    return dict(**summary, **stats)
