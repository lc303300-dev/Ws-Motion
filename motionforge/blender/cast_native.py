"""Blender-only assembly and read-only scene inspection. No rendering on entry."""
from collections import Counter
from pathlib import Path
import json
import math
import sys


def audit(scene):
    import bpy
    rigs = [o for o in scene.objects if o.type=="ARMATURE"]
    meshes = [o for o in scene.objects if o.type=="MESH"]
    return dict(summary=dict(objects=len(scene.objects), rigs=len(rigs), meshes=len(meshes),
                             uniqueMeshes=len({o.data for o in meshes}),
                             actions=len(bpy.data.actions), images=len(bpy.data.images),
                             packed=sum(bool(im.packed_file) for im in bpy.data.images),
                             bones=dict(Counter(len(o.data.bones) for o in rigs)),
                             frameRange=[scene.frame_start,scene.frame_end]),
                actors=[dict(name=o.name,bones=o.data.bones.keys(),
                             action=o.animation_data.action.name if o.animation_data and o.animation_data.action else None,
                             geometry={m.name:len(m.data.vertices) for m in o.children if m.type=="MESH"})
                        for o in rigs],
                collections={c.name:len(c.objects) for c in bpy.data.collections})


def retarget(rig, shoes, data, entry):
    """Transfer rest-relative global rotations. Fit arms and legs to their target directions."""
    import bpy
    from mathutils import Matrix, Vector
    scene = bpy.context.scene
    first = entry.get("start",1)
    pos = Vector(entry.get("position",(0,0,0)))
    rig.rotation_euler.z = math.radians(entry.get("yaw",0))
    rig.location = pos
    names = data["joints"]
    body = {"root":"Hips","spine05":"Spine1","spine03":"Spine2","spine01":"Chest",
            "neck01":"Neck1","neck03":"Neck2","head":"Head"}
    pairs = {}
    for side,prefix in ((".L","Left"),(".R","Right")):
        for joint,bone,end,child in (("Arm","upperarm01","ForeArm","lowerarm01"),
                                    ("ForeArm","lowerarm01","Hand","wrist"),
                                    ("Leg","upperleg01","Shin","lowerleg01"),
                                    ("Shin","lowerleg01","Foot","foot")):
            body[bone+side] = prefix+joint
            pairs[bone+side] = (prefix+end,child+side)
        for bone,joint in (("foot","Foot"),("wrist","Hand"),("clavicle","Shoulder")):
            body[bone+side] = prefix+joint
    bones = sorted((rig.pose.bones[k] for k in body),key=lambda b:len(b.parent_recursive))
    prev, planted, history = {}, {}, []
    scale = (rig.data.bones["upperleg01.L"].head_local.z-min(v.co.z for v in shoes.data.vertices))/.915
    for n,(coords,rotations,contacts) in enumerate(zip(data["xyz"],data["rotations"],data["contacts"],strict=True)):
        frame = first+n
        xyz = dict(zip(names,map(Vector,coords),strict=True))
        desired = {}
        for b in bones:
            target = body[b.name]
            q = Matrix(rotations[names.index(target)]).to_quaternion()
            if b.name in pairs:
                end,child = pairs[b.name]
                line = rig.data.bones[child].head_local - b.bone.head_local
                q = (q @ line).rotation_difference(xyz[end]-xyz[target]) @ q
            desired[b.name] = q
            parent = next((p for p in b.parent_recursive if p.name in desired),None)
            rest = b.bone.matrix_local.to_quaternion()
            local = rest.inverted() @ (desired[parent.name].inverted() @ q if parent else q) @ rest
            if b.name in prev and local.dot(prev[b.name])<0:
                local.negate()
            prev[b.name] = local.copy()
            b.rotation_mode = "QUATERNION"
            b.rotation_quaternion = local
            b.keyframe_insert("rotation_quaternion",frame=frame)
        delta = xyz["Hips"] - Vector(data["xyz"][0][0])
        rig.location = pos + rig.rotation_euler.to_matrix() @ (delta*scale)
        bpy.context.view_layer.update()
        evaluated = shoes.evaluated_get(bpy.context.evaluated_depsgraph_get())
        bottom = min((evaluated.matrix_world @ v.co).z for v in evaluated.data.vertices)
        # Correct stance drift using the strongest contacting heel or toe. Keep free flight.
        shifts = []
        for k,side in enumerate((".L",".R")):
            bone = rig.pose.bones["foot"+side]
            for index,point in enumerate((bone.head,bone.tail)):
                weight = contacts[2*k+index]
                label = (side,index)
                current = rig.matrix_world @ point
                if weight<.55:
                    planted.pop(label,None)
                    continue
                anchor = planted.setdefault(label,current.copy())
                shifts.append((weight,anchor-current))
        if shifts:
            shift = sum((w*d for w,d in shifts),Vector())/sum(w for w,d in shifts)
            shift.z = pos.z-bottom
            rig.location += shift
        elif bottom<pos.z:
            rig.location.z += pos.z-bottom
        rig.keyframe_insert("location",frame=frame)
        history.append(list(rig.location))
    scene.frame_end = max(scene.frame_end,frame)
    return history


def place_assets(scene,plan,rigs):
    import bpy
    from . import fab_native
    for asset in plan.get("assets",[]):
        path = Path(asset["file"])
        if path.suffix.lower() in (".hdr",".exr"):
            scene.world.use_nodes = True
            graph = scene.world.node_tree
            tex = graph.nodes.new("ShaderNodeTexEnvironment")
            tex.image = bpy.data.images.load(str(path))
            graph.links.new(tex.outputs[0],graph.nodes.get("Background").inputs[0])
            graph.nodes.get("Background").inputs[1].default_value = asset.get("strength",1)
            continue
        if path.suffix.lower()==".glb":
            before = set(bpy.data.objects)
            bpy.ops.import_scene.gltf(filepath=str(path))
            imported = list(set(bpy.data.objects)-before)
        else:
            imported = fab_native.import_model(path,replace_material=asset.get("pbr",False))
        collection = bpy.data.collections.new("Library · "+path.parent.name)
        for o in imported:
            for c in list(o.users_collection):
                c.objects.unlink(o)
            collection.objects.link(o)
        for placement in asset.get("instances",[{}]):
            obj = bpy.data.objects.new(collection.name,None)
            scene.collection.objects.link(obj)
            obj.instance_type = "COLLECTION"
            obj.instance_collection = collection
            if "actor" in placement:
                rig = rigs[placement["actor"]]
                bone = placement.get("bone","wrist.R")
                if bone not in rig.data.bones:
                    raise ValueError("挂点不存在 "+bone)
                obj.parent, obj.parent_type, obj.parent_bone = rig, "BONE", bone
            obj.location = placement.get("position",(0,0,0))
            obj.rotation_euler = tuple(map(math.radians,placement.get("rotation",(0,0,0))))
            obj.scale = (placement.get("scale",1.),)*3


def studio(scene):
    import bpy
    from mathutils import Vector
    def point(obj,at):
        obj.rotation_euler = (Vector(at)-obj.location).to_track_quat("-Z","Y").to_euler()
    bpy.ops.object.camera_add(location=(1.15,-5.6,1.28))
    scene.camera = bpy.context.object
    point(scene.camera,(0,-.3,.88))
    scene.camera.data.lens = 47
    scene.render.resolution_x,scene.render.resolution_y = 2560,1440
    scene.render.resolution_percentage = 100
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 24
    scene.cycles.use_denoising = True
    scene.render.fps = 30
    scene.frame_end = 1
    scene.world = bpy.data.worlds.new("Cast")
    scene.world.color = (.23,.26,.31)
    for loc,color,power in [((-2,-3,4),(1,.84,.68),410),((2,1,3),(1,.88,.68),620)]:
        bpy.ops.object.light_add(type="AREA",location=loc)
        lamp = bpy.context.object
        lamp.data.energy,lamp.data.size,lamp.data.color = power,3,color
        point(lamp,(0,0,.96))
    bpy.ops.mesh.primitive_plane_add(size=120)
    ground = bpy.context.object
    mat = bpy.data.materials.new("中灰")
    mat.diffuse_color=(.12,.148,.17,1)
    ground.data.materials.append(mat)


def build(library,work):
    import bpy
    from .wardrobe import actor
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    studio(scene)
    plan = json.loads((work/"plan.json").read_text(encoding="utf-8"))
    motion = json.loads((work/"motion.json").read_text(encoding="utf-8"))
    tracks,rigs = [],[]
    for i,entry in enumerate(plan.get("actors",[{}])):
        rig,sole = actor(library,work/"wardrobe",entry,f"Cast {i+1:03}")
        tracks.append(retarget(rig,sole,motion,entry))
        rigs.append(rig)
    place_assets(scene,plan,rigs)
    scene.frame_set(1)
    scene.render.filepath = "//frames/"
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(work/"actors.blend"),relative_remap=True,compress=True)
    result = audit(scene)
    result["motion"] = plan["motionReport"]
    result["tracks"] = tracks
    return result


if __name__=="__main__":
    import bpy
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
    from motionforge.blender import cast_native
    action,root,out = sys.argv[sys.argv.index("--")+1:]
    report = audit(bpy.context.scene) if action=="audit" else cast_native.build(Path(root),Path(out))
    (Path(out)/"cast-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")

