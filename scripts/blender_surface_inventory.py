"""Read reachable surface inputs in a loaded Blender file, optionally against a prior inventory.

Run with Blender -b file.blend -P ... -- --output inventory.json. No scene edits or rendering.
This is a connection audit, not a light transport simulation. Groups, shared mesh slots and
collection instances are included. Geometry Nodes assignments and animated values need review.
"""
import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import bpy
import numpy as np

SCHEMA = "blender-surface-inventory/1"
CHANNELS = {
    "Base Color", "Color", "Roughness", "Normal", "Metallic", "IOR", "Specular IOR Level",
    "Anisotropic", "Anisotropic Rotation", "Tangent", "Transmission Weight", "Coat Weight",
    "Coat Normal", "Coat Roughness", "Sheen Weight", "Subsurface Weight", "Alpha",
}
OPTICAL = {
    "BSDF_GLASS", "BSDF_GLOSSY", "BSDF_ANISOTROPIC", "BSDF_REFRACTION", "BSDF_METALLIC",
    "BSDF_HAIR", "BSDF_HAIR_PRINCIPLED", "EEVEE_SPECULAR",
}
DIFFUSE = {"BSDF_DIFFUSE", "BSDF_TRANSLUCENT", "SUBSURFACE_SCATTERING"}


def matching(sockets, output):
    return next((s for s in sockets if s.identifier == output.identifier), None)


def inspect_material(mat, target):
    tree = mat.node_tree
    output = tree and tree.get_output_node(target)
    features, shaders, images, notes, seen = set(), set(), set(), set(), set()
    levels, color_spaces, attributes = defaultdict(set), {}, set()

    def trace(port, stack=()):
        if not port or not port.is_linked:
            return
        ident = (port.as_pointer(), tuple(node.as_pointer() for node in stack))
        if ident in seen:
            return
        seen.add(ident)
        for link in port.links:
            if not link.is_valid or link.is_muted:
                if not link.is_valid:
                    notes.add("invalidLink")
                continue
            node = link.from_node
            kind = node.type
            if node.mute:
                for internal in node.internal_links:
                    if internal.to_socket == link.from_socket:
                        trace(internal.from_socket, stack)
                continue
            if kind == "GROUP":
                sub = node.node_tree
                active = sub and next((n for n in sub.nodes if n.type == "GROUP_OUTPUT"
                                       and n.is_active_output), None)
                if active:
                    trace(matching(active.inputs, link.from_socket), stack + (node,))
                else:
                    notes.add("missingGroupOutput")
                continue
            if kind == "GROUP_INPUT":
                if stack:
                    trace(matching(stack[-1].inputs, link.from_socket), stack[:-1])
                continue
            if kind == "TEX_IMAGE":
                image = node.image
                if image is None:
                    notes.add("emptyImageNode")
                else:
                    images.add(image.name_full)
                    color_spaces[image.name_full] = image.colorspace_settings.name
                    if image.source == "FILE" and not image.packed_file:
                        path = bpy.path.abspath(image.filepath, library=image.library)
                        if not path or not Path(path).is_file():
                            notes.add("missingImage/" + image.name_full)
            if kind == "ATTRIBUTE" and node.attribute_name:
                attributes.add(node.attribute_name)
            if kind == "VERTEX_COLOR" and node.layer_name:
                attributes.add(node.layer_name)
            if kind in {"BUMP", "NORMAL_MAP", "DISPLACEMENT", "VECTOR_DISPLACEMENT"}:
                features.add(kind)
            if kind.startswith("BSDF_") or kind in OPTICAL | DIFFUSE | {"EMISSION", "HOLDOUT"}:
                shaders.add(kind)
                for s in node.inputs:
                    if not s.enabled or s.name not in CHANNELS:
                        continue
                    if s.is_linked:
                        features.add("linked/" + s.name)
                    elif isinstance(getattr(s, "default_value", None), (int, float)):
                        levels[s.name].add(round(float(s.default_value), 6))
                if kind == "BSDF_PRINCIPLED":
                    for name in ("Metallic", "Transmission Weight", "Coat Weight", "Sheen Weight",
                                 "Subsurface Weight", "Specular IOR Level"):
                        field = node.inputs.get(name)
                        if field and (field.is_linked or field.default_value > 0):
                            features.add("active/" + name)
            if kind == "MIX_SHADER" and not node.inputs[0].is_linked:
                factor = node.inputs[0].default_value
                if factor <= 0 or factor >= 1:
                    trace(node.inputs[1 if factor <= 0 else 2], stack)
                    continue
            for s in node.inputs:
                if s.enabled and s.is_linked:
                    trace(s, stack)

    if output:
        trace(output.inputs.get("Surface"))
        displacement = output.inputs.get("Displacement")
        if displacement and displacement.is_linked:
            features.add("linked/Displacement")
            trace(displacement)
    if not output:
        category = "noNodeOutput"
    elif "BSDF_PRINCIPLED" in shaders:
        category = "principled"
        if not (shaders & OPTICAL or any(k.startswith("active/") for k in features)):
            notes.add("checkSpecular")
    elif shaders & OPTICAL:
        category = "optical"
    elif shaders & DIFFUSE:
        category = "diffuseBranchOnly"
        notes.add("checkIntent")
    elif shaders:
        category = "special"
    elif output.inputs["Volume"].is_linked:
        category = "volume"
    else:
        category = "unclassified"
    return dict(category=category, paths=sorted(shaders), features=sorted(features),
                scalars={k: sorted(v) for k, v in sorted(levels.items())},
                images=sorted(images), colorSpaces=color_spaces, attributes=sorted(attributes),
                notes=sorted(notes))


def assigned(scene):
    """Follow material slots referenced by polygons. Keep object-level overrides."""
    seen, slots, usage = set(), {}, defaultdict(set)

    def visit(obj):
        if obj in seen or obj.hide_render:
            return
        seen.add(obj)
        if obj.instance_type == "COLLECTION" and obj.instance_collection:
            for child in obj.instance_collection.all_objects:
                visit(child)
        if not obj.material_slots:
            return
        selected = range(len(obj.material_slots))
        if obj.type == "MESH" and obj.data.polygons and len(obj.material_slots) > 1:
            if obj.data not in slots:
                indices = np.empty(len(obj.data.polygons), dtype=np.int32)
                obj.data.polygons.foreach_get("material_index", indices)
                slots[obj.data] = sorted(map(int, np.unique(indices)))
            selected = slots[obj.data]
        for i in selected:
            if 0 <= i < len(obj.material_slots):
                material = obj.material_slots[i].material
                if material:
                    usage[material].add(obj.name_full)

    for obj in scene.objects:
        visit(obj)
    return usage


def collect():
    scenes, cache = {}, {}
    for scene in bpy.data.scenes:
        target = {"CYCLES": "CYCLES", "BLENDER_EEVEE": "EEVEE",
                  "BLENDER_EEVEE_NEXT": "EEVEE"}.get(scene.render.engine, "ALL")
        records = {}
        for mat, objects in assigned(scene).items():
            key = (mat, target)
            if key not in cache:
                cache[key] = inspect_material(mat, target)
            records[mat.name_full] = dict(cache[key], uses=len(objects), examples=sorted(objects)[:5])
        counts = Counter(row["category"] for row in records.values())
        scenes[scene.name_full] = dict(engine=target, frame=scene.frame_current,
                                       categories=dict(counts), materials=records)
    return dict(schema=SCHEMA, source=Path(bpy.data.filepath).name, scenes=scenes)


def compare(before, after):
    """Only compare exact names. Report lost bindings separately from lost shader channels."""
    if before.get("schema") != SCHEMA or after.get("schema") != SCHEMA:
        raise ValueError("Incompatible surface inventory")
    changes, unmatched, parameters = [], [], []
    for name, scene in before["scenes"].items():
        now = after["scenes"].get(name, {}).get("materials", {})
        for mat, old in scene["materials"].items():
            if mat not in now:
                unmatched.append([name, mat])
                continue
            current = now[mat]
            delta = {key: sorted(set(old[key]) - set(current[key]))
                     for key in ("features", "images", "paths", "attributes")}
            if any(delta.values()):
                changes.append(dict(scene=name, material=mat, lost=delta))
            for field in ("scalars", "colorSpaces"):
                for key in sorted(old[field].keys() & current[field].keys()):
                    if old[field][key] != current[field][key]:
                        parameters.append(dict(scene=name, material=mat, field=field, name=key,
                                               before=old[field][key], after=current[field][key]))
    return dict(changed=changes, unmatched=unmatched, parameters=parameters)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    dest = args.output.resolve()
    if dest.suffix.lower() != ".json" or not dest.is_relative_to(Path.cwd().resolve()):
        parser.error("Write the JSON report inside --work")
    if args.previous and args.previous.resolve() == dest:
        parser.error("Keep the prior inventory separate")
    if dest.exists() and json.loads(dest.read_text(encoding="utf-8")).get("schema") != SCHEMA:
        parser.error("Output is not a surface inventory")
    report = collect()
    if bpy.data.filepath:
        with Path(bpy.data.filepath).open("rb") as src:
            report["sha256"] = hashlib.file_digest(src, "sha256").hexdigest()
    if args.previous:
        previous = json.loads(args.previous.read_text(encoding="utf-8"))
        report["comparison"] = compare(previous, report)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=dest.parent, delete=False) as fp:
            temp = Path(fp.name)
            json.dump(report, fp, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(temp, dest)
    finally:
        if temp:
            temp.unlink(missing_ok=True)
    for name, item in report["scenes"].items():
        print(name, item["categories"], flush=True)
    if args.previous:
        print("Changed paths", len(report["comparison"]["changed"]),
              "Changed parameters", len(report["comparison"]["parameters"]),
              "Unmatched bindings", len(report["comparison"]["unmatched"]), flush=True)


if __name__ == "__main__":
    main()
