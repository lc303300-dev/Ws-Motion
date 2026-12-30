"""Read-only preflight for the existing native exporters, never an external save."""
from pathlib import Path

from motionforge.core import cut_color
from motionforge.core.media_video import video_details
from motionforge.io import read_spec
from motionforge.schema import Project
from motionforge.schema.project import resolve_asset
from .finishing import FORMATS


def preflight(spec, project_id, app, payload, live_spec):
    if payload.get("source", "native") != "native":
        raise ValueError("无法从外部宿主直接打包，请由已授权的 Agent 核对该工程与手调。")
    include = payload.get("includeMedia", True)
    if not include and app != "jianying":
        raise ValueError("不含原片选项仅适用于剪映 ZIP。")
    document = live_spec if live_spec is not None else read_spec(spec)
    try:
        project = Project.model_validate(document)
    except ValueError:
        raise ValueError("请先修复原生工程格式。") from None
    root = spec.parent
    assets, fonts, visited = set(), set(), set()
    luts = {fx.lut for fx in project.adjustments if fx.kind == "lut" and fx.enabled and fx.amount}
    missing, warnings = [], ["仅检查原生版本，外部手调不会自动合并。"]

    def visit(cid):
        if cid in visited:
            return
        visited.add(cid)
        for layer in project.compositions[cid].layers:
            if not layer.enabled:
                continue
            if layer.compId:
                visit(layer.compId)
            if layer.assetId:
                assets.add(layer.assetId)
            if layer.sourceInk:
                assets.add(layer.sourceInk.assetId)
            if layer.fontId:
                fonts.add(layer.fontId)
            if layer.grade and layer.grade.enabled and layer.grade.inputLut:
                luts.add(layer.grade.inputLut)

    visit("main")
    if (not any(l.enabled and l.type != "null" and l.start < project.meta.duration
                for l in project.compositions["main"].layers)
            and not any(t.enabled and t.start < project.meta.duration for t in project.audio.tracks)):
        missing.append("本片未启用画面或声音")
    assets.update(t.assetId for t in project.audio.tracks if t.enabled)
    originals = {}
    for key in sorted(assets):
        asset = project.assets[key]
        if asset.inputLut:
            luts.add(asset.inputLut)
        try:
            if asset.type == "video":
                path = cut_color.original(root, asset)
                if path not in originals:
                    _, duration, _, aligned = video_details(path)
                    originals[path] = key
                    if duration is None:
                        warnings.append(f"视频 {key} 时长未知，余量待确认。")
                    if aligned and not include:
                        missing.append(f"视频 {key} 需要对齐副本，轻量包无法直接重连。")
            else:
                resolve_asset(root, asset.src)
        except (OSError, ValueError, IndexError):
            missing.append(f"素材 {key} 缺失或无法读取")
        if app == "ae" and asset.cameraSync:
            try:
                resolve_asset(root, asset.cameraSync)
            except (OSError, ValueError):
                missing.append(f"素材 {key} 对应的摄影机记录缺失")
    for key in sorted(fonts):
        face = project.fonts[key]
        for file in (face.file, face.subsetFile):
            if file:
                try:
                    resolve_asset(root, file)
                except (OSError, ValueError):
                    missing.append(f"字体 {key} 的登记文件缺失")
    for lut in sorted(luts):
        try:
            cut_color.read_cube(*cut_color.cube_path(root, lut))
        except (OSError, ValueError):
            missing.append(f"LUT {Path(lut).name} 缺失或无效")
    neural = any(fx.kind == "neural" and fx.enabled for fx in project.adjustments)
    consent = neural and app != "ae" and not payload.get("originalsOnly", False)
    if neural:
        if consent:
            missing.append("DLSS 无法继承，需明确选择仅本次交接未增强原片")
        else:
            warnings.append("需单独核对神经增强效果，接收端不会自动套用。")
    if app == "pr":
        warnings.append("XML 引用本机源文件。字幕与调色另附资源，接收端需重连并核对。")
    elif app == "ae":
        warnings.append("接收端需核对可编辑层、合成依赖与字体。")
    else:
        warnings.append("含引用的完整视频，可能带出剪点外画面和原声。" if include else
                        "接收端须另备匹配的原片。仍含声音、图文、LUT 及烘焙画面。")
        if luts:
            warnings.append("接收端需检查 LUT 注册与调色。")
    if fonts:
        warnings.append("需核对字体或替代字形 " + "、".join(sorted({project.fonts[k].family for k in fonts})))
    return dict(source="native", version=project_id, app=app, format=FORMATS[app], includeMedia=include,
                summary="原生素材预检，未导出。仍需核对实际文件及接收端重开结果。",
                checks=[f"引用素材 {len(assets)} 项", f"已读原片 {len(originals)} 份",
                        f"字体 {len(fonts)} 项", f"LUT {len(luts)} 项"],
                warnings=warnings, missing=missing, ready=not missing, needsOriginalsConsent=consent)
