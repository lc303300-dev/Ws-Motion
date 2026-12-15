"""Animation helpers for native Blender. No rig or object creation."""
import math
import random


def directions(marks, pairs):
    """World XYZ landmarks, or XY pixel coordinates projected onto a frontal XZ plane."""
    result = {}
    for bone, (head, tail) in pairs.items():
        a, b = marks[head], marks[tail]
        delta = tuple(y-x for x,y in zip(a,b,strict=True))
        if len(delta) == 2:
            delta = delta[0], 0., -delta[1]
        norm = math.hypot(*delta)
        if len(delta) != 3 or not 1e-7 < norm < math.inf:
            raise ValueError(f"骨段无效 {bone}")
        result[bone] = tuple(v/norm for v in delta)
    return result


def key_pose(rig, samples, pairs):
    """Map segment directions to a simple unconstrained rig, parent first. Keep rest twist."""
    import bpy
    from mathutils import Vector
    bones = sorted((rig.pose.bones[k] for k in pairs), key=lambda b: len(b.parent_recursive))
    if any(b.constraints or not b.bone.use_inherit_rotation for b in bones):
        raise ValueError("请使用无约束、继承旋转的骨骼")
    scene = bpy.context.scene
    initial, last, prior = scene.frame_current, -math.inf, {}
    try:
        for frame, marks in samples:
            if type(frame) is not int or frame <= last:
                raise ValueError("动作帧号需要严格递增")
            last = frame
            targets = directions(marks, pairs)
            scene.frame_set(frame)
            for bone in bones:
                rest = bone.bone.matrix_local
                if bone.parent:
                    rest = bone.parent.matrix @ bone.parent.bone.matrix_local.inverted() @ rest
                local = (rig.matrix_world @ rest).to_3x3().inverted() @ Vector(targets[bone.name])
                prev = prior.get(bone.name)
                axis = Vector((0.,1.,0.))
                if prev is None:
                    rot = axis.rotation_difference(local.normalized())
                else:
                    rot = (prev @ axis).rotation_difference(local.normalized()) @ prev
                    if rot.dot(prev) < 0:
                        rot.negate()
                prior[bone.name] = rot.copy()
                bone.rotation_mode = "QUATERNION"
                bone.rotation_quaternion = rot
                if not bone.keyframe_insert(data_path="rotation_quaternion", frame=frame):
                    raise RuntimeError(f"无法插入关键帧 {bone.name}")
                bpy.context.view_layer.update()
    finally:
        scene.frame_set(initial)


def walk(points, goals, *, speed, dt, radius, steps, seed=0):
    """Plan disc motion on a plane. Stop conflicting moves, never teleport through a neighbour."""
    pos = [tuple(p) for p in points]
    goals = list(goals)
    if (len(pos) != len(goals) or any(len(p) != 2 or not all(map(math.isfinite,p)) for p in pos+goals)
            or not all(0 < n < math.inf for n in (speed,dt,radius)) or steps < 1):
        raise ValueError("请检查起点、目标、速度、时间步长和半径")
    rng = random.Random(seed)
    stride = [dt*speed*rng.uniform(.88,1.12) for p in pos]
    for _ in range(steps):
        moves = []
        for p, goal, length in zip(pos, goals, stride):
            dist = math.dist(p,goal)
            moves.append(tuple((b-a)*length/max(length,dist) for a,b in zip(p,goal)))
        # Grid buckets include the longest possible distance between two colliding starts.
        cell = 2*(radius+max(stride, default=0))
        buckets = {}
        pairs = []
        for i,(x,y) in enumerate(pos):
            u,v = math.floor(x/cell), math.floor(y/cell)
            for dx in (-1,0,1):
                for dy in (-1,0,1):
                    for j in buckets.get((u+dx,v+dy),()):
                        if math.dist(pos[i],pos[j]) < 2*radius:
                            raise ValueError("人群初始间距不足")
                        pairs.append((i,j))
            buckets.setdefault((u,v),[]).append(i)
        stopped = set()
        while True:
            hits = set()
            for i,j in pairs:
                x,y = pos[i][0]-pos[j][0], pos[i][1]-pos[j][1]
                vx,vy = moves[i][0]-moves[j][0], moves[i][1]-moves[j][1]
                t = min(1.,max(0.,-(x*vx+y*vy)/(vx*vx+vy*vy or 1.)))
                if math.hypot(x+t*vx,y+t*vy) < 2*radius:
                    hits.update((i,j))
            if not hits-stopped:
                break
            for i in hits-stopped:
                moves[i] = (0.,0.)
            stopped.update(hits)
        pos = [(x+dx,y+dy) for (x,y),(dx,dy) in zip(pos,moves)]
        yield dict(positions=pos.copy(), stopped=sorted(stopped))


def wind(x, y, seconds, *, wavelength, speed, heading=0., amplitude=1.):
    """Spatially coherent displacement for shader drivers or sampled deformation."""
    if not 0 < wavelength < math.inf:
        raise ValueError("波长必须为正")
    phase = math.tau*(x*math.cos(heading)+y*math.sin(heading)-speed*seconds)/wavelength
    return amplitude*(.78*math.sin(phase)+.22*math.sin(2.3*phase+.7))
