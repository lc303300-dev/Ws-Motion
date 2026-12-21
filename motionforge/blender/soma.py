"""MotionBricks SOMA FP32. Host-only inference, no Blender or TensorRT required."""
import json
import math
import numpy as np


def skeleton(root):
    from pxr import Usd, UsdGeom, UsdSkel
    names = json.loads((root/"soma_n1.json").read_text(encoding="utf-8"))["joint_names"]
    stage = Usd.Stage.Open(str(root/"rest.usd"))
    sk = UsdSkel.Skeleton(next(n for n in stage.Traverse() if n.IsA(UsdSkel.Skeleton)))
    paths = [str(j) for j in sk.GetJointsAttr().Get()]
    matrices = dict(zip((p.split("/")[-1] for p in paths), sk.GetBindTransformsAttr().Get(), strict=True))
    rest = np.array([np.asarray(matrices[j]).T for j in names])
    rest[:, :3, 3] *= UsdGeom.GetStageMetersPerUnit(stage)
    parents = {}
    for path in paths:
        *chain, name = path.split("/")
        if name in names:
            parents[name] = next((n for n in reversed(chain) if n in names), None)
    return names, parents, rest


def controls(names, rest, distance, tokens, pose=None):
    """Pose pairs are 4+4 world-space conditioning samples in Y-up SOMA coordinates."""
    if not math.isfinite(distance) or abs(distance) > 5 or type(tokens) is not int or not 6 <= tokens <= 16:
        raise ValueError("SOMA 单段位移不超过 5 米，tokens 取整数 6–16")
    m = np.broadcast_to(rest, (8,30,4,4)).copy()
    # Lower arms from bind pose to a relaxed stance before requesting a transition.
    for side, sign in (("Left", -1), ("Right", 1)):
        start = names.index(side+"Arm")
        pivot = m[:,start,:3,3].copy()
        angle = sign * .53
        c, s = math.cos(angle), math.sin(angle)
        turn = np.array([[c,-s,0],[s,c,0],[0,0,1]])
        limb = m[:,start:start+5,:3]
        limb[:] = turn @ limb
        limb[:,:,:,3] += (pivot - pivot @ turn.T)[:,None,:]
    m[:,:,[0,2],3] -= m[:,0:1,[0,2],3].copy()
    m[4:,:,2,3] += distance
    if pose is not None:
        m = np.asarray(pose, dtype=float)
        if m.shape != (8,30,4,4) or not np.isfinite(m).all():
            raise ValueError("需要 8×30 个 SOMA 全局 4×4 矩阵")
    pos = m[:,:,:3,3]
    hipline = pos[:,names.index("LeftLeg")] - pos[:,names.index("RightLeg")]
    yaw = np.arctan2(-hipline[:,2], hipline[:,0])
    roots = np.column_stack((pos[:,0], np.cos(yaw), np.sin(yaw)))
    v = np.zeros((8,4))
    for a in (0,4):
        v[a:a+4,:3] = np.gradient(np.c_[np.unwrap(yaw[a:a+4]),roots[a:a+4,0],roots[a:a+4,2]],axis=0)*30
    v[:,3] = roots[:,1]
    relative = pos[:,1:].copy()
    relative[:,:,[0,2]] -= roots[:,None,[0,2]]
    values = np.column_stack((relative.reshape(8,-1), m[:,:,:3,:2].swapaxes(-2,-1).reshape(8,-1)))
    result = {}
    for key, x in (("local_poses",values), ("global_root_values",roots), ("local_root_values",v)):
        result[key] = x[None].astype(np.float32)
        result["has_"+key] = np.ones((1,8), np.int32)
    result["allowed_pred_num_tokens"] = np.eye(11,dtype=np.int32)[[tokens-6]]
    return result


def decode(raw, tokens, names, parents, rest):
    """Reconstruct positions via FK with fixed bone lengths and remove boundary samples."""
    if raw.shape != (64,366) or not 6 <= tokens <= 16 or not np.isfinite(raw).all():
        raise ValueError("模型输出异常")
    data = raw[3:tokens*4-3]
    xy = data[:,92:272].reshape(len(data),30,2,3)
    def unit(v):
        size = np.linalg.norm(v, axis=-1, keepdims=True)
        if (size < 1e-6).any():
            raise ValueError("模型返回退化旋转")
        return v/size
    x = unit(xy[:,:,0])
    z = unit(np.cross(x,xy[:,:,1]))
    rot = np.stack((x,np.cross(z,x),z),axis=-1)
    points = np.empty((len(data),30,3))
    points[:,0] = data[:,:3]
    for i,name in enumerate(names[1:],1):
        parent = names.index(parents[name])
        offset = rest[parent,:3,:3].T @ (rest[i,:3,3]-rest[parent,:3,3])
        points[:,i] = points[:,parent] + rot[:,parent] @ offset
    # Y-up / +Z forward to Blender Z-up / -Y forward.
    basis = np.array([[1,0,0],[0,0,-1],[0,1,0]])
    return {"fps":30, "joints":names, "xyz":(points @ basis.T).round(6).tolist(),
            "contacts":data[:,-4:].clip(0,1).astype(float).round(5).tolist(),
            "rotations":(basis @ rot @ rest[None,:,:3,:3].swapaxes(-2,-1) @ basis.T).round(6).tolist()}


def generate(library, plan):
    import onnxruntime as ort
    names, parents, rest = skeleton(library)
    feeds = controls(names,rest,plan.get("distance",.65),plan.get("tokens",16),plan.get("poses"))
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    session = ort.InferenceSession(str(library/"mmm_v6_soma_fp32.onnx"), options,
                                   providers=["CPUExecutionProvider"])
    raw, count = session.run(["pred_global_motions","pred_num_tokens"],feeds)
    return decode(raw[0],int(count[0]),names,parents,rest)

