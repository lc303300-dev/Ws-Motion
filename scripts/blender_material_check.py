"""Check native material sockets inside Blender without touching scene objects."""
import sys
from pathlib import Path

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from motionforge.blender.native import weathered_material

material = weathered_material("Temporary socket check")
try:
    tree = material.node_tree
    if len(tree.links) != 8 or any(not link.is_valid for link in tree.links):
        raise RuntimeError("Material graph has invalid links")
    if any(not link.from_socket.enabled or not link.to_socket.enabled for link in tree.links):
        raise RuntimeError("Material graph contains disabled sockets")
    print("Material check passed", bpy.app.version_string)
finally:
    bpy.data.materials.remove(material)

from motionforge.blender import optics

for kind in ("glass", "metal", "paint"):
    mat = optics.surface("Socket test", kind=kind, color=(.5,.5,.5), roughness=.2)
    try:
        shader = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        assert shader.inputs["Transmission Weight"].default_value == float(kind == "glass")
        assert shader.inputs["Metallic"].default_value == float(kind == "metal")
    finally:
        bpy.data.materials.remove(mat)
print("Optical materials passed")

from types import SimpleNamespace
from mathutils import Matrix, Vector

# Unlinked data only. Do not change the current scene, create objects or render.
cam = bpy.data.cameras.new("Temporary optics check")
sun = bpy.data.lights.new("Temporary angle check", "SUN")
try:
    proxy = SimpleNamespace(data=cam, constraints=[])
    optics.set_camera(proxy, dict(sensorWidthMm=36, lensMm=45, matrixWorld=Matrix.Identity(4)),
                      focus=6., aperture=4.)
    assert cam.lens == 45 and cam.dof.focus_distance == 6 and cam.dof.aperture_fstop == 4
    lamp = SimpleNamespace(data=sun, constraints=[], parent=None)
    optics.set_sun(lamp, azimuth=90, elevation=0, energy=2.)
    assert (lamp.rotation_quaternion @ Vector((0,0,-1)) - Vector((-1,0,0))).length < 1e-5
    print("Camera and sunlight checks passed")
finally:
    bpy.data.cameras.remove(cam)
    bpy.data.lights.remove(sun)
