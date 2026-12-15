"""Read-only scene inspection and preview. Runs inside a disposable Blender process."""
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector


def prop_info(prop):
    data = {"type": prop.type, "description": prop.description, "readonly": prop.is_readonly}
    if prop.type == "ENUM":
        data["items"] = prop.enum_items.keys()
    if getattr(prop, "is_array", False):
        data["length"] = prop.array_length
        data["default"] = list(prop.default_array)
    elif getattr(prop, "is_enum_flag", False):
        data["default"] = sorted(prop.default_flag)
    elif hasattr(prop, "default"):
        data["default"] = prop.default
    if prop.type in {"FLOAT", "INT"}:
        data["range"] = [prop.hard_min, prop.hard_max]
    return data


def lookup(query):
    """Inspect RNA, never evaluate a Python expression from a query."""
    name = query.removeprefix("bpy.").removeprefix("types.")
    if not re.fullmatch(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*){0,2}", name):
        raise ValueError("Expected Type, Type.property or bpy.ops.category.operation")
    parts = name.split(".")
    if len(parts) == 3 and parts[0] == "ops":
        rna = getattr(getattr(bpy.ops, parts[1]), parts[2]).get_rna_type()
        return dict(description=rna.description, parameters={p.identifier: prop_info(p)
                    for p in rna.properties if p.identifier != "rna_type"})
    cls = getattr(bpy.types, parts[0])
    rna = cls.bl_rna
    if len(parts) == 2:
        if parts[1] in rna.functions:
            fn = rna.functions[parts[1]]
            return dict(description=fn.description, parameters={p.identifier: prop_info(p) for p in fn.parameters})
        return prop_info(rna.properties[parts[1]])
    if len(parts) != 1:
        raise ValueError("Invalid RNA path")
    info = dict(description=rna.description, properties=rna.properties.keys(), functions=rna.functions.keys())
    if issubclass(cls, bpy.types.Node) and name not in {"Node", "ShaderNode", "GeometryNode", "CompositorNode"}:
        tree_type = ("CompositorNodeTree" if name.startswith("Compositor") else
                     "GeometryNodeTree" if name.startswith("Geometry") else "ShaderNodeTree")
        tree = bpy.data.node_groups.new("API probe", tree_type)
        try:
            node = tree.nodes.new(name)
            for direction in ("inputs", "outputs"):
                info[direction] = [dict(id=s.identifier, name=s.name, type=s.bl_idname, enabled=s.enabled)
                                   for s in getattr(node, direction)]
        finally:
            bpy.data.node_groups.remove(tree)
    return info


def inventory(scene):
    r = scene.render
    missing = []
    for block in (*bpy.data.libraries, *bpy.data.images, *bpy.data.movieclips, *bpy.data.sounds, *bpy.data.fonts):
        if not block.filepath or block.filepath.startswith("<") or getattr(block, "packed_file", None):
            continue
        if getattr(block, "source", None) in {"GENERATED", "VIEWER", "TILED"}:
            continue
        path = Path(bpy.path.abspath(block.filepath, library=block.library))
        if not path.is_file():
            missing.append(dict(name=block.name, path=str(path)))
    instances = Counter((i.parent.name if i.parent else None, i.object.name)
                        for i in bpy.context.evaluated_depsgraph_get().object_instances if i.is_instance)
    objects = []
    for obj in scene.objects:
        props = dict(name=obj.name, type=obj.type, parent=obj.parent.name if obj.parent else None,
                     render=not obj.hide_render, location=list(obj.matrix_world.translation),
                     dimensions=list(obj.dimensions), materials=[s.name for s in obj.material_slots],
                     modifiers=[m.type for m in obj.modifiers], constraints=[c.type for c in obj.constraints])
        if obj.animation_data and obj.animation_data.action:
            props["action"] = obj.animation_data.action.name
        if obj.type == "CAMERA":
            props.update(projection=obj.data.type, lens=obj.data.lens, clip=[obj.data.clip_start, obj.data.clip_end],
                         dof=obj.data.dof.use_dof)
        if obj.type == "LIGHT":
            props.update(light=obj.data.type, energy=obj.data.energy, color=list(obj.data.color))
        if obj.type == "MESH":
            props.update(vertices=len(obj.data.vertices), faces=len(obj.data.polygons), uv=obj.data.uv_layers.keys())
        objects.append(props)
    return dict(scene=scene.name, scenes=bpy.data.scenes.keys(), camera=scene.camera.name if scene.camera else None,
                frames=[scene.frame_start, scene.frame_end], fps=r.fps/r.fps_base, step=scene.frame_step,
                current=scene.frame_current, engine=r.engine, size=[r.resolution_x, r.resolution_y],
                percentage=r.resolution_percentage, pixelAspect=[r.pixel_aspect_x, r.pixel_aspect_y],
                transparent=r.film_transparent, view=scene.view_settings.view_transform,
                output=r.filepath, compositor=r.use_compositing, sequencer=bool(scene.sequence_editor and r.use_sequencer),
                markers=[dict(frame=m.frame, name=m.name, camera=m.camera.name if m.camera else None)
                         for m in scene.timeline_markers], missing=missing, objects=objects,
                counts=dict(Counter(obj.type for obj in scene.objects)),
                instanceCount=sum(instances.values()),
                instances=[dict(parent=parent, object=name, count=n) for (parent, name), n in instances.items()],
                nodes={tree.name: dict(Counter(n.bl_idname for n in tree.nodes)) for tree in bpy.data.node_groups},
                materials={m.name: [n.bl_idname for n in m.node_tree.nodes] if m.node_tree else []
                           for m in bpy.data.materials},
                actions={a.name: list(a.frame_range) for a in bpy.data.actions})


def frame_bounds(subject):
    low, high = [math.inf]*3, [-math.inf]*3
    for instance in bpy.context.evaluated_depsgraph_get().object_instances:
        obj = instance.object
        if obj.type not in {"MESH", "CURVE", "SURFACE", "FONT", "META", "VOLUME", "POINTCLOUD", "CURVES"}:
            continue
        if obj.hide_render or not instance.show_self:
            continue
        if subject:
            owner = (instance.parent or obj).original
            while owner and owner != subject:
                owner = owner.parent
            if not owner and obj.original != subject:
                continue
        if all(tuple(p) == (-1, -1, -1) for p in obj.bound_box):
            continue
        for p in obj.bound_box:
            point = instance.matrix_world @ Vector(p)
            for i in range(3):
                low[i] = min(low[i], point[i])
                high[i] = max(high[i], point[i])
    if not math.isfinite(low[0]):
        return None
    return Vector(low), Vector(high)


def camera_state(scene, bounds):
    cam = scene.camera.evaluated_get(bpy.context.evaluated_depsgraph_get())
    state = dict(name=cam.name, location=list(cam.matrix_world.translation),
                 quaternion=list(cam.matrix_world.to_quaternion()), lens=cam.data.lens,
                 orthoScale=cam.data.ortho_scale, projection=cam.data.type)
    if bounds:
        state["bounds"] = [list(v) for v in bounds]
    if bounds and cam.data.type in {"ORTHO", "PERSP"}:
        center = (bounds[0]+bounds[1])*.5
        x, y, z = world_to_camera_view(scene, cam, center)
        state.update(center=[x, 1-y], depth=z,
                     centerInFrame=0 <= x <= 1 and 0 <= y <= 1 and cam.data.clip_start <= z <= cam.data.clip_end)
    return state


def previews(scene, args, job):
    r = scene.render
    subject = scene.objects.get(args["subject"]) if args["subject"] else None
    if args["subject"] and not subject:
        raise ValueError("找不到主体 "+args["subject"])
    first, last = scene.frame_start, scene.frame_end
    frames = sorted(set(args["frames"])) if args["frames"] else sorted({first+round((last-first)*i/5) for i in range(6)})
    if not all(first <= f <= last for f in frames):
        raise ValueError(f"取样帧超出范围 {first}–{last}")
    # Do not write through the original compositor file outputs, even in nested groups.
    trees = list(bpy.data.node_groups)
    for sc in bpy.data.scenes:
        if hasattr(sc, "node_tree") and sc.node_tree:
            trees.append(sc.node_tree)
    for tree in trees:
        for node in tree.nodes:
            if node.bl_idname == "CompositorNodeOutputFile":
                node.mute = True
                if hasattr(node, "directory"):
                    node.directory, node.file_name = str(job), "aux"
                else:
                    node.base_path = str(job)
    ratio = min(1, args["size"]/max(r.resolution_x, r.resolution_y))
    r.resolution_x, r.resolution_y = max(4, round(r.resolution_x*ratio)), max(4, round(r.resolution_y*ratio))
    r.resolution_percentage = 100
    r.use_multiview = False
    r.use_sequencer = False
    r.filepath = str(job/"preview.png")
    if hasattr(r.image_settings, "media_type"):
        r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA"
    r.image_settings.color_depth = "8"
    if r.engine == "CYCLES":
        scene.cycles.samples = min(scene.cycles.samples, args["samples"])
        scene.cycles.use_denoising = False
        r.use_persistent_data = True
    samples = []

    def render(view, frame, state=None):
        name = f"{view}-{frame}.png"
        if "FINISHED" not in bpy.ops.render.render():
            raise RuntimeError("预览渲染未完成")
        bpy.data.images["Render Result"].save_render(str(job/name), scene=scene)
        samples.append(dict(view=view, frame=frame, image=name, camera=state))

    for frame in frames:
        scene.frame_set(frame)
        if not scene.camera:
            if args["views"]:
                continue
            raise ValueError("场景没有摄影机，请用 --views front side top iso 查看几何体")
        bounds = frame_bounds(subject) if subject else None
        if subject and bounds is None:
            raise ValueError("主体没有可测量的可见几何体")
        render("camera", frame, camera_state(scene, bounds))
    if args["views"]:
        mid = frames[len(frames)//2]
        scene.frame_set(mid)
        bounds = frame_bounds(subject)
        if not bounds:
            raise ValueError("未找到用于正交观察的几何体")
        center = (bounds[0]+bounds[1])*.5
        span = max((bounds[1]-bounds[0]).length, .01)
        r.use_compositing = r.use_border = False
        r.resolution_x = r.resolution_y = args["size"]
        r.pixel_aspect_x = r.pixel_aspect_y = 1
        cam = bpy.data.objects.new("Review", bpy.data.cameras.new("Review"))
        scene.collection.objects.link(cam)
        for marker in scene.timeline_markers:
            if marker.camera:
                marker.camera = None
        cam.data.type = "ORTHO"
        cam.data.ortho_scale = span*1.1
        cam.data.clip_start, cam.data.clip_end = span*.001, span*10
        directions = {"front": (0,-1,0), "side": (1,0,0), "top": (0,0,1), "iso": (1,-1,1)}
        for view in dict.fromkeys(args["views"]):
            v = Vector(directions[view]).normalized()
            cam.location = center + v*span*2
            cam.rotation_euler = (-v).to_track_quat("-Z", "Y").to_euler()
            scene.camera = cam
            bpy.context.view_layer.update()
            render(view, mid)
    return samples


def main():
    args = json.loads(sys.argv[sys.argv.index("--")+1])
    job = Path(os.environ["MOTIONFORGE_RUN"])
    result = dict(version=bpy.app.version_string)
    if args["action"] == "api":
        result["api"] = {}
        for query in args["queries"]:
            try:
                result["api"][query] = lookup(query)
            except (KeyError, TypeError, ValueError, AttributeError, RuntimeError) as error:
                result["api"][query] = {"error": str(error)}
    else:
        if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=args["source"], load_ui=False, use_scripts=False):
            raise ValueError("无法打开 Blender 工程")
        if args["scene"]:
            bpy.context.window.scene = bpy.data.scenes[args["scene"]]
        scene = bpy.context.scene
        result.update(inventory(scene))
        if args["action"] == "review":
            result["samples"] = previews(scene, args, job)
    (job/"probe.json").write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
