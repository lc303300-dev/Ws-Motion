"""Read MakeHuman core geometry and garment bindings. No MakeHuman executable."""
from collections import defaultdict
from pathlib import Path
import json
import zipfile


def geometry(text, body=False, hidden=()):
    vertices, uv, faces, loops = [], [], [], []
    group = None
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        kind, *args = words
        if kind == "g":
            group = args[0]
        elif kind == "v":
            x,y,z = map(float,args[:3])
            vertices.append((x*.1,-z*.1,y*.1))
        elif kind == "vt":
            uv.append(tuple(map(float,args[:2])))
        elif kind == "f" and (not body or group=="body"):
            indices = [a.split("/") for a in args]
            face = [int(a[0])-1 for a in indices]
            if all(i in hidden for i in face):
                continue
            faces.append(face)
            loops.extend(uv[int(a[1])-1] for a in indices)
    if not faces:
        raise ValueError("模型无可用面")
    return vertices, faces, loops


def binding(text, weights, base):
    """Transfer all three reference vertices' normalized influences, including helper topology."""
    section = ""
    hidden, result, fitted = set(), [], []
    scale = [1.,1.,1.]
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] in ("x_scale","y_scale","z_scale"):
            axis = "xzy".index(words[0][0])
            a,b,d = words[1:4]
            scale[axis] = abs(base[int(a)][axis]-base[int(b)][axis])*10/float(d)
        elif words[0] in ("verts","delete_verts"):
            section = words[0]
        elif section=="delete_verts" and words[0].isdigit():
            for i,x in enumerate(words):
                if x=="-":
                    hidden.update(range(int(words[i-1]),int(words[i+1])+1))
                else:
                    hidden.add(int(x))
        elif section=="verts" and words[0].isdigit():
            w = defaultdict(float)
            mix = [1.] if len(words)==1 else list(map(float,words[3:6]))
            dx,dy,dz = map(float,words[6:9]) if len(words)>1 else (0.,0.,0.)
            fitted.append(tuple(sum(base[int(i)][axis]*factor for i,factor in zip(words,mix))
                                + offset*scale[axis]*.1 for axis,offset in enumerate((dx,-dz,dy))))
            for index, factor in zip(words,mix):
                for bone,value in weights[int(index)].items():
                    w[bone] += value * factor
            result.append(w)
    return hidden, result, fitted


def add_material(obj, archive, image, folder, alpha=False, normal=None):
    import bpy
    mat = bpy.data.materials.get(image)
    if mat is None:
        mat = bpy.data.materials.new(image)
        mat.use_nodes = True
        graph = mat.node_tree
        bsdf = graph.nodes.get("Principled BSDF")
        def texture(name,y):
            path = folder/name
            path.parent.mkdir(exist_ok=True,parents=True)
            path.write_bytes(archive.read(name))
            tex = graph.nodes.new("ShaderNodeTexImage")
            tex.location = (-900,y)
            tex.image = bpy.data.images.load(str(path),check_existing=True)
            tex.image.pack()
            return tex
        color = texture(image,400)
        graph.links.new(color.outputs["Color"],bsdf.inputs["Base Color"])
        if alpha:
            graph.links.new(color.outputs["Alpha"],bsdf.inputs["Alpha"])
        if normal and normal in archive.namelist():
            detail = texture(normal,-100)
            detail.image.colorspace_settings.name = "Non-Color"
            convert = graph.nodes.new("ShaderNodeNormalMap")
            convert.location = (-485,-100)
            graph.links.new(detail.outputs[0],convert.inputs["Color"])
            graph.links.new(convert.outputs[0],bsdf.inputs["Normal"])
    obj.data.materials.append(mat)


def mesh(name, geometry_data, weights, rig, lod):
    import bpy
    vertices,faces,loops = geometry_data
    used = sorted({i for f in faces for i in f})
    index = {n:i for i,n in enumerate(used)}
    data = bpy.data.meshes.new(name)
    data.from_pydata([vertices[i] for i in used],[],[[index[i] for i in f] for f in faces])
    data.update()
    data.uv_layers.new().data.foreach_set("uv",[v for pair in loops for v in pair])
    data.polygons.foreach_set("use_smooth",[True]*len(faces))
    obj = bpy.data.objects.new(name,data)
    rig.users_collection[0].objects.link(obj)
    obj.parent = rig
    groups = {}
    for i,old in enumerate(used):
        valid = {k:v for k,v in weights[old].items() if v>.0001 and k in rig.data.bones}
        total = sum(valid.values())
        if not total:
            raise ValueError(f"{name} 顶点 {old} 无权重")
        for bone,value in valid.items():
            if bone not in groups:
                groups[bone] = obj.vertex_groups.new(name=bone)
            groups[bone].add([i],value/total,"REPLACE")
    if lod and len(used)>600:
        dec = obj.modifiers.new("LOD "+str(lod),"DECIMATE")
        dec.ratio = (1,.72,.42,.21)[lod]
    deform = obj.modifiers.new("蒙皮","ARMATURE")
    deform.object = rig
    deform.use_deform_preserve_volume = True
    return obj


def actor(library, folder, entry, name):
    import bpy
    from mathutils import Vector
    base = (library/"base.obj").read_text(encoding="utf-8")
    base_vertices = geometry(base,True)[0]
    spec = json.loads((library/"default.mhskel").read_text(encoding="utf-8"))
    influences = json.loads((library/"default_weights.mhw").read_text(encoding="utf-8"))["weights"]
    weights = defaultdict(dict)
    for key, pairs in influences.items():
        for i,w in pairs:
            weights[i][key] = w
    look = entry.get("look","female")
    target = library/f"asian-{look}-young.target"
    for line in target.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        index,dx,dy,dz = line.split()
        i = int(index)
        x,y,z = base_vertices[i]
        base_vertices[i] = x+.1*float(dx), y-.1*float(dz), z+.1*float(dy)
    lod = entry.get("lod",0)
    hair = entry.get("hair","ponytail01" if look=="female" else "short02")
    suit = entry.get("outfit",look+"_casualsuit01" if look=="female" else "male_casualsuit02")
    shoes = entry.get("shoes","shoes01")
    if not suit.startswith(("male_","female_")) or not shoes.startswith("shoes"):
        raise ValueError("请选择完整的系统套装和鞋")
    pieces = [("clothes",suit),("clothes",shoes),("hair",hair),
              ("eyes","low-poly"),("eyebrows","eyebrow001")]
    hidden, layers = set(), []
    with zipfile.ZipFile(library/"system.zip") as archive:
        for kind,part in pieces:
            stem = f"{kind}/{part}/{part}"
            remove, mapped, fitted = binding(archive.read(stem+".mhclo").decode("utf-8"),weights,base_vertices)
            hidden.update(remove)
            geo = geometry(archive.read(stem+".obj").decode("utf-8"))
            if len(mapped) != len(geo[0]):
                raise ValueError("服饰拓扑不匹配 "+part)
            tex = "eyes/materials/brown_eye.png" if kind=="eyes" else stem+"_diffuse.png"
            if tex not in archive.namelist():
                tex = stem+".png"
            layers.append((part,(fitted,*geo[1:]),mapped,tex,kind in ("hair","eyebrows"),stem+"_normal.png"))
        body = (base_vertices,*geometry(base,True,hidden)[1:])
        skin = entry.get("skin","young_asian_"+look)
        image = next(k for k in archive.namelist() if k.startswith("skins/"+skin+"/") and k.endswith(".png") and "diffuse" in k)
        layers.append(("Body",body,weights,image,False,None))
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
        arm = bpy.data.armatures.new(name)
        rig = bpy.data.objects.new(name,arm)
        coll.objects.link(rig)
        bpy.context.view_layer.objects.active = rig
        rig.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        def joint(k):
            ids = spec["joints"][k]
            return sum((Vector(body[0][n]) for n in ids),Vector())/len(ids)
        for bone,info in spec["bones"].items():
            b = arm.edit_bones.new(bone)
            b.head,b.tail = joint(info["head"]),joint(info["tail"])
        for bone,info in spec["bones"].items():
            if info["parent"]:
                arm.edit_bones[bone].parent = arm.edit_bones[info["parent"]]
        bpy.ops.object.mode_set(mode="OBJECT")
        rig.select_set(False)
        for part,geo,wt,tex,alpha,normal in layers:
            obj = mesh(name+" / "+part,geo,wt,rig,lod)
            add_material(obj,archive,tex,folder,alpha,normal)
            if part==shoes:
                sole = obj
    return rig,sole

