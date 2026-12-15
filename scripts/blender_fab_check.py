"""Verify staged Megascans texture nodes in memory. No geometry, saves, or rendering."""
from pathlib import Path
import sys
import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from motionforge.blender import fab_native

args = sys.argv[sys.argv.index("--")+1:]
if not args:
    raise ValueError("Provide at least one staged manifest")
for path in args:
    data, files = fab_native.read(path)
    if "color" not in data["maps"]:
        print("Dependencies checked", data["key"], len(files))
        continue
    mat = fab_native.material(path,flip_y=True,height_scale=.002 if "height" in data["maps"] else 0.)
    tree = mat.node_tree
    images = [n for n in tree.nodes if n.type == "TEX_IMAGE"]
    for node in images:
        assert node.image.size[0] > 0 and node.image.size[1] > 0
        assert node.image.colorspace_settings.name == ("sRGB" if node.label == "color" else "Non-Color")
    assert all(link.is_valid for link in tree.links)
    shader = next(n for n in tree.nodes if n.type=="BSDF_PRINCIPLED")
    for role, socket in (("color","Base Color"),("roughness","Roughness"),("normal","Normal"),("alpha","Alpha")):
        if role in data["maps"]:
            assert shader.inputs[socket].is_linked
    print("PBR passed", data["name"], [n.label for n in images])
    bpy.data.materials.remove(mat)
