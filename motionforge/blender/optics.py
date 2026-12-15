"""Optional helpers for an existing Blender camera, sunlight and materials."""
import math


def set_camera(camera, match, *, focus, aperture=5.6):
    from mathutils import Matrix
    if not (0 < focus < math.inf and .1 <= aperture <= 128):
        raise ValueError("请检查对焦距离和光圈")
    data = camera.data
    if data.dof.focus_object is not None or camera.constraints:
        raise ValueError("请先处理相机约束与对焦对象")
    data.type = "PERSP"
    data.sensor_fit = "HORIZONTAL"
    data.sensor_width = match["sensorWidthMm"]
    data.lens = match["lensMm"]
    data.shift_x = data.shift_y = 0
    camera.matrix_world = Matrix(match["matrixWorld"])
    data.dof.use_dof = True
    data.dof.focus_distance = focus
    data.dof.aperture_fstop = aperture


def set_sun(light, *, azimuth, elevation, energy, diameter=.53):
    """World north +Y, east +X. Angles in degrees."""
    from mathutils import Vector
    if (light.data.type != "SUN" or light.parent or light.constraints or
            not (math.isfinite(azimuth) and -90 <= elevation <= 90 and
                 0 <= energy < math.inf and 0 < diameter <= 180)):
        raise ValueError("需要独立太阳光和有效角度、强度")
    az, el = map(math.radians, (azimuth, elevation))
    direction = Vector((math.sin(az)*math.cos(el), math.cos(az)*math.cos(el), math.sin(el)))
    light.rotation_mode = "QUATERNION"
    light.rotation_quaternion = (-direction).to_track_quat("-Z", "Y")
    light.data.energy = energy
    light.data.angle = math.radians(diameter)


def surface(name, *, kind, color, roughness, ior=1.5):
    """Linear RGB. Use glass on closed volumes with outward normals."""
    import bpy
    if (kind not in {"glass","metal","paint"} or not 0 <= roughness <= 1 or
            not 1 <= ior <= 10 or len(color) != 3 or not all(0 <= c <= 1 for c in color)):
        raise ValueError("材质参数无效")
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    try:
        bsdf = next(node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        for key, value in {"Base Color": (*color,1.), "Roughness": roughness, "IOR": ior,
                           "Transmission Weight": float(kind == "glass"),
                           "Metallic": float(kind == "metal")}.items():
            bsdf.inputs[key].default_value = value
        return mat
    except Exception:
        bpy.data.materials.remove(mat)
        raise


def exposure_offset(linear_luminance, target=.18):
    """EV adjustment for a measured neutral patch before display transforms."""
    if not (0 < linear_luminance < math.inf and 0 < target < math.inf):
        raise ValueError("测光值必须是正的线性亮度")
    return math.log2(target/linear_luminance)
