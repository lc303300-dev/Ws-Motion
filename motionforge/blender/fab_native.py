"""Native Blender entry points. Reading a manifest needs only the Python standard library."""
import hashlib
import json
from pathlib import Path
from urllib.parse import unquote


def read(manifest):
    path = Path(manifest).resolve(strict=True)
    root = path.parent
    data = json.loads(path.read_text(encoding="utf-8"))
    files = {}
    for name, expected in data["sha256"].items():
        file = (root/name).resolve(strict=True)
        if not file.is_relative_to(root):
            raise ValueError("资产引用越界")
        with file.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest() != expected:
                raise ValueError("资产哈希不匹配 "+name)
        files[name] = file
    if data["model"]:
        model = files[data["model"]["file"]]
        if model.suffix.lower() == ".gltf":
            doc = json.loads(model.read_bytes())
            for entry in doc.get("buffers",[])+doc.get("images",[]):
                uri = unquote(entry.get("uri",""))
                if uri and not uri.startswith("data:") and (model.parent/uri).resolve() not in files.values():
                    raise ValueError("glTF 引用未核验的文件")
    return data, files


def material(manifest, *, flip_y=False, height_scale=0.):
    """Return an unassigned material. Height is optional bump in scene units."""
    return _build(*read(manifest), flip_y, height_scale)


def _build(data, files, flip_y, height_scale):
    import bpy
    if not 0 <= height_scale < float("inf") or "color" not in data["maps"]:
        raise ValueError("需要独立底色图及非负凹凸强度，glTF 请直接导入模型")
    mat = bpy.data.materials.new(data["name"])
    loaded = []
    try:
        mat.use_nodes = True
        mat["fab_key"] = data["key"]
        mat["fab_url"] = data["url"]
        mat["fab_scan_area"] = data.get("scanArea") or ""
        graph = mat.node_tree
        shader = next(n for n in graph.nodes if n.type == "BSDF_PRINCIPLED")
        link = graph.links.new

        def node(kind,x,y):
            n = graph.nodes.new("ShaderNode"+kind)
            n.location = x,y
            return n

        def texture(role,y):
            n = node("TexImage",-1160,y)
            n.label = role
            # Isolate color space changes from images already used by the scene.
            img = bpy.data.images.load(str(files[data["maps"][role]]),check_existing=False)
            loaded.append(img)
            img.colorspace_settings.name = "sRGB" if role == "color" else "Non-Color"
            n.image = img
            # Quixel scalar maps can be red-only RGB. Luminance would turn solid
            # foliage translucent and bias surface roughness and displacement.
            if role in {"roughness","metallic","alpha","height","bump"}:
                split = node("SeparateColor",-820,y)
                link(n.outputs["Color"],split.inputs[0])
                return split.outputs[0]
            return n.outputs["Color"]

        for row,(role,socket) in enumerate((("color","Base Color"),("roughness","Roughness"),
                                            ("metallic","Metallic"),("alpha","Alpha"))):
            if role in data["maps"]:
                link(texture(role,650-320*row),shader.inputs[socket])
        normal = None
        if "normal" in data["maps"]:
            rgb = texture("normal",-630)
            if flip_y:
                split = node("SeparateColor",-820,-620)
                invert = node("Math",-630,-740)
                invert.operation = "SUBTRACT"
                invert.inputs[0].default_value = 1
                join = node("CombineColor",-445,-620)
                link(rgb,split.inputs[0])
                link(split.outputs[1],invert.inputs[1])
                for i in range(3):
                    link(invert.outputs[0] if i == 1 else split.outputs[i],join.inputs[i])
                rgb = join.outputs[0]
            convert = node("NormalMap",-240,-610)
            link(rgb,convert.inputs["Color"])
            normal = convert.outputs["Normal"]
        if height_scale:
            role = "height" if "height" in data["maps"] else "bump"
            if role not in data["maps"]:
                raise ValueError("未找到高度或凹凸贴图")
            relief = node("Bump",-25,-870)
            relief.inputs["Distance"].default_value = height_scale
            link(texture(role,-970),relief.inputs["Height"])
            if normal is not None:
                link(normal,relief.inputs["Normal"])
            normal = relief.outputs["Normal"]
        if normal is not None:
            link(normal,shader.inputs["Normal"])
        return mat
    except Exception:
        bpy.data.materials.remove(mat)
        for img in loaded:
            if not img.users:
                bpy.data.images.remove(img)
        raise


def import_model(manifest, *, replace_material=False, flip_y=False, height_scale=0.):
    """Import only the selected file. Preserve imported material slots by default."""
    import bpy
    data, files = read(manifest)
    if not data["model"]:
        raise ValueError("纯纹理包请使用 material()")
    path = files[data["model"]["file"]]
    before = set(bpy.data.objects)
    if path.suffix.lower() == ".fbx":
        result = bpy.ops.wm.fbx_import(filepath=str(path), use_anim=False)
    elif path.suffix.lower() in {".gltf",".glb"} and not replace_material:
        result = bpy.ops.import_scene.gltf(filepath=str(path))
    else:
        raise ValueError("仅支持 FBX 或保留原生材质的 glTF")
    new = [obj for obj in bpy.data.objects if obj not in before]
    meshes = [obj for obj in new if obj.type == "MESH"]
    if "FINISHED" not in result or not meshes:
        raise RuntimeError("未导入网格")
    if replace_material:
        if any(len(obj.material_slots)>1 for obj in meshes):
            raise ValueError("已导入多材质模型，保留原材质，请逐槽核对")
        mat = _build(data,files,flip_y,height_scale)
        for obj in meshes:
            if obj.material_slots:
                obj.material_slots[0].material = mat
            else:
                obj.data.materials.append(mat)
    return new
