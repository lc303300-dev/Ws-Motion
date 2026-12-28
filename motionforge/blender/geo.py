"""Offline footprint and elevation quality report. No network or geometry generation."""
import json
import math

import numpy as np

from motionforge.io import atomic_json


def sample(footprint, dtm, dsm):
    from rasterio.features import geometry_mask, geometry_window

    window = geometry_window(dtm, [footprint], boundless=True)
    h, w = int(window.height), int(window.width)
    if w*h > 4_000_000:
        raise ValueError("单个采样窗口过大，请检查源坐标或分区处理")
    affine = dtm.window_transform(window)
    inside = geometry_mask([footprint], (h, w), affine, invert=True)
    total = int(inside.sum())
    if not total:
        return dict(status="no_pixel_centers", pixels=0)

    def read(dataset):
        data = dataset.read(1, window=window, masked=True, boundless=True).astype(np.float64)
        return data.filled(np.nan)*dataset.scales[0]+dataset.offsets[0]

    terrain, surface = read(dtm), read(dsm)
    valid = inside & np.isfinite(terrain) & np.isfinite(surface)
    count = int(valid.sum())
    if not count:
        return dict(status="no_data", pixels=0, coverage=0)
    ground = terrain[valid]
    delta = surface[valid]-ground
    status = "partial" if count < total else "ok"
    result = dict(status=status, pixels=count, coverage=count/total, groundMedian=float(np.median(ground)),
                  surfaceP95=float(np.percentile(surface[valid], 95)),
                  heightMedian=float(np.median(delta)), heightP95=float(np.percentile(delta, 95)),
                  negativePixels=int((delta < 0).sum()))
    # Least-squares slope on local XY avoids cancellation at large projected eastings.
    row, col = np.nonzero(valid)
    x = affine.a*(col+.5) + affine.b*(row+.5)
    y = affine.d*(col+.5) + affine.e*(row+.5)
    coeffs, _, rank, _ = np.linalg.lstsq(np.column_stack((x-x.mean(), y-y.mean())), ground-ground.mean(), rcond=None)
    result["slopeDegrees"] = math.degrees(math.atan(math.hypot(*coeffs))) if rank == 2 else None
    return result


def analyze(args, *, published=None):
    try:
        import rasterio
        from pyproj import CRS, Transformer
        from shapely.geometry import shape
        from shapely import transform
        from shapely.errors import ShapelyError
    except ImportError as error:
        raise ValueError("地理检查需要可选 geo 依赖，见 docs/studio/BLENDER.md") from error

    if args.output.exists() or args.output.is_symlink() or args.output.suffix.lower() != ".json":
        raise ValueError("指定新的 .json 报告文件")
    doc = json.loads(args.source.read_text(encoding="utf-8-sig"))
    if (not isinstance(doc, dict) or doc.get("type") != "FeatureCollection"
            or not isinstance(doc.get("features"), list) or not doc["features"]):
        raise ValueError("输入需要非空的 WGS84 GeoJSON FeatureCollection")
    if doc.get("crs"):
        raise ValueError("请先统一为 RFC 7946 经纬度 GeoJSON，不使用自定义 crs")
    records = []
    if args.dtm.samefile(args.dsm):
        raise ValueError("DTM 与 DSM 指向同一文件，请确认高程数据来源")
    with rasterio.open(args.dtm.resolve(strict=True), driver="GTiff") as dtm, \
            rasterio.open(args.dsm.resolve(strict=True), driver="GTiff") as dsm:
        if not dtm.crs or dtm.crs != dsm.crs or dtm.transform != dsm.transform or dtm.shape != dsm.shape:
            raise ValueError("DTM 与 DSM 必须同一坐标系、网格与范围，请先配准")
        crs = CRS.from_user_input(dtm.crs)
        if not crs.is_projected or any(axis.unit_conversion_factor != 1 for axis in crs.axis_info[:2]):
            raise ValueError("需使用米制投影栅格")
        for dataset in (dtm, dsm):
            if dataset.count != 1 or (dataset.units[0] or "m").lower() not in {"m", "meter", "metre", "meters", "metres"}:
                raise ValueError("需要单波段、米制高程的 DTM 和 DSM")
        project = Transformer.from_crs(4326, crs, always_xy=True, allow_ballpark=False)
        for index, feature in enumerate(doc["features"]):
            if not isinstance(feature, dict) or feature.get("type") != "Feature":
                raise ValueError(f"第 {index} 项不是 GeoJSON Feature")
            record = {"index": index, "id": feature.get("id", index)}
            records.append(record)
            geometry = feature.get("geometry")
            if not isinstance(geometry, dict) or geometry.get("type") not in {"Polygon", "MultiPolygon"}:
                record["status"] = "not_polygon"
                continue
            try:
                polygon = shape(geometry)
            except (KeyError, ValueError, TypeError, IndexError, ShapelyError):
                record["status"] = "invalid_geometry"
                continue
            if not polygon.is_valid or polygon.is_empty:
                record["status"] = "invalid_geometry"
                continue
            west, south, east, north = polygon.bounds
            if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
                raise ValueError(f"要素 {index} 超出经纬度范围")
            footprint = transform(polygon, project.transform, interleaved=False)
            if not footprint.is_valid or footprint.is_empty or not math.isfinite(footprint.area):
                record["status"] = "projection_failed"
                continue
            record.update(areaM2=footprint.area, **sample(footprint, dtm, dsm))
        def location(path):
            return str(published/path.name if published else path.resolve())
        summary = dict(features=len(records), complete=sum(r["status"] == "ok" for r in records),
                       crs=crs.to_string(), resolution=list(dtm.res), report=location(args.output))
        atomic_json(args.output, dict(**summary, records=records, verticalDatumVerified=False,
                                     sources=[location(p) for p in (args.source, args.dtm, args.dsm)]))
        return summary
