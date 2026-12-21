"""Stage local Blender assets in a fresh, auto-execution-disabled Blender process.

Run from the repository root with -b --factory-startup --disable-autoexec.
Writes self-contained copies under tasks/ and never edits the source library.
"""
import argparse
import json
import sys
import uuid
from pathlib import Path

import bpy

TASKS = Path(__file__).resolve().parents[1] / "tasks"
DATA = bpy.data


def material_pack(root, out):
    library = root / "Blender Library - Tiny Texture Pack Collection"
    files = sorted(library.glob("Tiny Texture Pack ??/*/*.blend"))
    if not files:
        raise FileNotFoundError(library)
    catalogs = {}
    stats = {}
    corrected = []
    for path in files:
        pack = path.parent.parent.name[-2:]
        category = path.parent.name
        folder = f"Tiny/{pack}/{category}"
        catalog = uuid.uuid5(uuid.NAMESPACE_URL, "wsmotion:" + folder)
        catalogs[folder] = catalog
        with DATA.libraries.load(str(path), link=False) as (src, dst):
            dst.materials = [n for n in src.materials if n != "Dots Stroke"]
        count = 0
        for mat in dst.materials:
            images = [n.image for n in mat.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image]
            if len(images) != 1:
                raise ValueError(f"Unexpected texture count in {path}: {mat.name}")
            im = images[0]
            source = path.parent / Path(im.filepath).name
            # Pack 03 reuses 05 on 04 and 17 on 18, despite separate source maps.
            wrong = {"Grating_004": "04", "Grating_018": "18"}
            fix = pack == "03" and mat.name in wrong
            if fix:
                source = path.parent / f"Grating_{wrong[mat.name]}-512x512.png"
                im = DATA.images.load(str(source), check_existing=True)
                next(n for n in mat.node_tree.nodes if n.type == 'TEX_IMAGE').image = im
                corrected.append(mat.name)
            if not im.packed_file:
                if not source.is_file():
                    raise FileNotFoundError(source)
                im.filepath = str(source)
            if not mat.asset_data:
                mat.asset_mark()
            mat.asset_data.catalog_id = str(catalog)
            mat.asset_data.tags.new(category, skip_if_exists=True)
            mat.asset_data.tags.new(f"Tiny {pack}", skip_if_exists=True)
            mat['original_material'] = mat.name
            mat['source_blend'] = str(path)
            mat.name = f"T{pack} {mat.name}"
            if fix or not mat.preview or mat.preview.image_size[0] == 0:
                with bpy.context.temp_override(id=mat):
                    bpy.ops.ed.lib_id_load_custom_preview(filepath=str(source))
            if not mat.preview or not mat.preview.image_size[0]:
                raise ValueError(f"Preview missing: {mat.name}")
            count += 1
        stats[folder] = count
    catalog_file = out / "blender_assets.cats.txt"
    if catalog_file.exists():
        raise FileExistsError(catalog_file)
    catalog_file.write_text("VERSION 1\n" + "".join(
        f"{cid}:{folder}:{folder.replace('/', '-')}\n" for folder, cid in catalogs.items()
    ), encoding="utf-8")
    return dict(count=sum(stats.values()), categories=stats, corrected=corrected)


def mountain_surface(mat):
    """Route the baked surface where original procedural inputs were omitted."""
    graph = mat.node_tree
    missing = [n.name for n in graph.nodes if n.type == 'TEX_IMAGE' and not n.image
               and any(o.is_linked for o in n.outputs)]
    if not missing:
        return []
    # Keep original nodes intact for manual editing. The Displace modifier owns height.
    output = next(n for n in graph.nodes if n.type == 'OUTPUT_MATERIAL' and n.is_active_output)
    for sock in ('Displacement', 'Surface'):
        for link in list(output.inputs[sock].links):
            graph.links.remove(link)
    def make(kind, label, x, y):
        node = graph.nodes.new('ShaderNode' + kind)
        node.label = label
        node.location = output.location.x + x, output.location.y + y
        return node
    color = make('TexImage', 'Baked terrain color', -945, -770)
    color.image = DATA.images['Final Color Map.png']
    color.image.colorspace_settings.name = 'sRGB'
    normal = make('TexImage', 'Detail normals', -945, -1130)
    normal.image = DATA.images['DetailsNormals.png']
    normal.image.colorspace_settings.name = 'Non-Color'
    convert = make('NormalMap', 'Tangent space', -615, -1130)
    convert.inputs['Strength'].default_value = .65
    surface = make('BsdfPrincipled', 'Baked surface', -360, -770)
    surface.inputs['Roughness'].default_value = .84
    graph.links.new(color.outputs[0], surface.inputs['Base Color'])
    graph.links.new(normal.outputs[0], convert.inputs['Color'])
    graph.links.new(convert.outputs['Normal'], surface.inputs['Normal'])
    graph.links.new(surface.outputs[0], output.inputs['Surface'])
    return missing


def mountain(root, name):
    directory = root / "Classic Mountain Pack Full" / "Classic Mountain Pack Full"
    files = [p for p in directory.glob("*/*.blend") if p.stem == name]
    if len(files) != 1:
        raise ValueError(f"Expected one exact mountain name: {name!r}")
    path = files[0]
    with DATA.libraries.load(str(path), link=False) as (src, dst):
        dst.objects = ["Plane"]
    obj = dst.objects[0]
    if not obj:
        raise ValueError(f"Plane missing in {path}")
    bpy.context.scene.collection.objects.link(obj)
    obj.name = name
    obj['source_blend'] = str(path)
    obj.asset_mark()
    repaired = []
    for im in DATA.images:
        if im.source != "FILE" or im.packed_file:
            continue
        local = path.parent / Path(im.filepath).name
        if not local.is_file():
            raise FileNotFoundError(local)
        if Path(im.filepath) != local:
            repaired.append(local.name)
            im.filepath = str(local)
            im.reload()
    displace = next(m for m in obj.modifiers if m.type == "DISPLACE")
    if not displace.texture or not displace.texture.image:
        raise ValueError(f"No displacement texture on {name}")
    displace.texture.image.colorspace_settings.name = 'Non-Color'
    bpy.context.view_layer.update()
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    if ev.dimensions.z < .01:
        raise ValueError(f"Flat mountain after displacement: {name}")
    bypassed = mountain_surface(obj.active_material)
    return dict(source=str(path), repaired=repaired, size=list(ev.dimensions), bypassed=bypassed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("D:/C4D_Ku/Blender"))
    parser.add_argument("--out", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--tiny", action="store_true")
    group.add_argument("--mountain", help="Exact .blend stem, e.g. CM001 - 4K")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if not bpy.app.background or bpy.data.filepath or bpy.context.preferences.filepaths.use_scripts_auto_execute:
        raise RuntimeError("Use a fresh Blender -b --factory-startup --disable-autoexec process.")
    out = args.out.resolve()
    root = args.root.resolve(strict=True)
    if TASKS.resolve() not in out.parents or out.is_relative_to(root):
        raise ValueError("Choose a new directory under tasks/, outside the source library.")
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(out)
    out.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    report = material_pack(root, out) if args.tiny else mountain(root, args.mountain)
    filename = "Tiny.blend" if args.tiny else f"{args.mountain}.blend"
    DATA.orphans_purge(do_recursive=True)
    bpy.ops.file.pack_all()
    if any(block.library for block in DATA.user_map()):
        raise RuntimeError("Material or object still depends on an external library.")
    bpy.ops.wm.save_as_mainfile(filepath=str(out / filename), compress=True)
    bpy.ops.wm.open_mainfile(filepath=str(out / filename), load_ui=False, use_scripts=False)
    if args.tiny:
        assets = [m for m in DATA.materials if m.asset_data]
        if len(assets) != report["count"] or not all(m.preview and m.preview.image_size[0] for m in assets):
            raise RuntimeError("Lost material or preview after saving.")
    images = [im for im in DATA.images if im.source == 'FILE']
    if not images or any(not i.packed_file for i in images) or len(DATA.libraries):
        raise RuntimeError(f"Missing images: {[i.name for i in images if not i.packed_file]}, libraries: {[(l.name,l.users) for l in DATA.libraries][:6]}")
    report.update(packed=len(images), blender=bpy.app.version_string)
    (out / "stage.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(filename, report)


if __name__ == "__main__":
    main()
