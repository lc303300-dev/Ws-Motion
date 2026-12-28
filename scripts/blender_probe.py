"""Native Blender 5.3 integration probe. Run via the command in docs/studio/BLENDER.md."""
import math
import os
from pathlib import Path

import bpy
from mathutils import Vector


def field(scene):
    # Editable geometry nodes, evaluated at render time. No mesh cache or Studio data.
    count = 128
    mesh = bpy.data.meshes.new("Ring points")
    points = []
    for i in range(count):
        t = math.tau*i/count
        r = 2.1+.22*math.cos(3*t)
        points.append((r*math.cos(t), r*math.sin(t), .48*math.sin(3*t)))
    mesh.from_pydata(points, [], [])
    ring = bpy.data.objects.new("Helix", mesh)
    scene.collection.objects.link(ring)
    bpy.ops.mesh.primitive_cube_add(size=1)
    fin = bpy.context.object
    fin.name = "Fin"
    fin.dimensions = (1.34, .055, .49)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bevel = fin.modifiers.new("Soft edge", "BEVEL")
    bevel.width, bevel.segments = .022, 4
    fin.modifiers.new("Normals", "WEIGHTED_NORMAL")
    mat = bpy.data.materials.new("Copper")
    bsdf = mat.node_tree.nodes.get("Principled BSDF").inputs
    bsdf["Base Color"].default_value = (.76, .32, .095, 1)
    bsdf["Metallic"].default_value = .84
    bsdf["Roughness"].default_value = .24
    fin.data.materials.append(mat)
    fin.hide_render = True
    fin.hide_set(True)
    tree = bpy.data.node_groups.new("Twisting fins", "GeometryNodeTree")
    for direction in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(name="Geometry", in_out=direction, socket_type="NodeSocketGeometry")

    def node(kind, x, y):
        n = tree.nodes.new(kind)
        n.location = (x, y)
        return n

    link = tree.links.new
    source = node("NodeGroupInput", 200, 360)
    result = node("NodeGroupOutput", 720, 360)
    obj = node("GeometryNodeObjectInfo", 200, 220)
    obj.inputs["Object"].default_value = fin
    instance = node("GeometryNodeInstanceOnPoints", 470, 360)
    link(source.outputs[0], instance.inputs["Points"])
    link(obj.outputs["Geometry"], instance.inputs["Instance"])
    link(instance.outputs["Instances"], result.inputs[0])
    index = node("GeometryNodeInputIndex", -780, -80)
    angle = node("ShaderNodeMath", -580, -80)
    angle.operation = "MULTIPLY"
    angle.inputs[1].default_value = math.tau/count
    link(index.outputs[0], angle.inputs[0])
    twist = node("ShaderNodeMath", -330, -180)
    twist.operation = "MULTIPLY_ADD"
    twist.inputs[1].default_value = 1.5
    twist.inputs[2].default_value = 0
    twist.inputs[2].keyframe_insert("default_value", frame=1)
    twist.inputs[2].default_value = math.pi*.9
    twist.inputs[2].keyframe_insert("default_value", frame=8)
    link(angle.outputs[0], twist.inputs[0])
    rotation = node("ShaderNodeCombineXYZ", -40, -100)
    link(twist.outputs[0], rotation.inputs["Y"])
    link(angle.outputs[0], rotation.inputs["Z"])
    link(rotation.outputs[0], instance.inputs["Rotation"])
    ring.modifiers.new("Twist", "NODES").node_group = tree


def main():
    work = Path(os.environ["MOTIONFORGE_WORK"])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    r = scene.render
    r.engine = "CYCLES"
    scene.cycles.samples = 6
    r.use_persistent_data = True
    scene.cycles.use_denoising = True
    prefs = bpy.context.preferences.addons["cycles"].preferences
    if "OPTIX" in {b[0] for b in prefs.get_device_types(bpy.context)}:
        devices = prefs.get_devices_for_type("OPTIX")
        if any(d.type == "OPTIX" for d in devices):
            prefs.compute_device_type = "OPTIX"
            for device in devices:
                device.use = device.type == "OPTIX"
            scene.cycles.device = "GPU"
            scene.cycles.denoiser = "OPTIX"
    field(scene)
    scene.world = bpy.data.worlds.new("Indigo")
    scene.world.color = (.16, .22, .32)
    for xyz, color, energy, size in [
        ((-2, -3, 6), (1, .81, .65), 850, 4),
        ((0, 4, 1), (.27, .67, 1), 1150, 3),
        ((4, -1, 2), (1, .73, .48), 500, 2),
    ]:
        bpy.ops.object.light_add(type="AREA", location=xyz)
        lamp = bpy.context.object
        lamp.rotation_euler = (-Vector(xyz)).to_track_quat("-Z", "Y").to_euler()
        lamp.data.color, lamp.data.energy, lamp.data.size = color, energy, size
    bpy.ops.object.camera_add(location=(4, -8, 6))
    scene.camera = camera = bpy.context.object
    camera.rotation_euler = (-camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type, camera.data.ortho_scale = "ORTHO", 8.9
    tree = bpy.data.node_groups.new("Finish", "CompositorNodeTree")
    scene.compositor_effects.new("Exposure").node_group = tree
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    layers = tree.nodes.new("CompositorNodeRLayers")
    adjust = tree.nodes.new("CompositorNodeExposure")
    adjust.inputs["Exposure"].default_value = -.35
    output = tree.nodes.new("NodeGroupOutput")
    adjust.location.x, output.location.x = 250, 500
    tree.links.new(layers.outputs["Image"], adjust.inputs["Image"])
    tree.links.new(adjust.outputs["Image"], output.inputs[0])
    scene.frame_start, scene.frame_end, r.fps = 1, 8, 8
    scene.frame_set(1)
    r.resolution_x, r.resolution_y, r.resolution_percentage = 2560, 1440, 100
    r.film_transparent = True
    r.image_settings.media_type = "VIDEO"
    r.image_settings.file_format = "FFMPEG"
    r.ffmpeg.format, r.ffmpeg.codec = "QUICKTIME", "PRORES"
    r.ffmpeg.ffmpeg_prores_profile = "4444"
    r.image_settings.color_mode = "RGBA"
    r.ffmpeg.audio_codec = "NONE"
    r.use_file_extension = False
    r.filepath = str(work/"helix.mov")
    bpy.ops.wm.save_as_mainfile(filepath=str(work/"helix.blend"))
    bpy.ops.render.render(animation=True)


if __name__ == "__main__":
    main()
