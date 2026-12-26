"""Bounded arithmetic for authoring. No dynamic code, imports or runtime callbacks."""
import ast
import hashlib
import json
import math
import operator

from .easing import value_at
from motionforge.schema.project import Keys, MotionRecipe


def smooth(x):
    x = min(1., max(0., x))
    return x*x*(3-2*x)


def noise(x):
    """Deterministic, smooth 1-D value noise."""
    i = math.floor(x)
    def point(j):
        return (math.sin(j*12.9898 + 78.233)*43758.5453 % 1)*2-1
    return point(i) + smooth(x-i)*(point(i+1)-point(i))


FUNCTIONS = {
    "sin": math.sin, "cos": math.cos, "exp": math.exp, "sqrt": math.sqrt,
    "abs": abs, "min": min, "max": max, "smooth": smooth, "noise": noise,
    "mix": lambda a, b, u: a+(b-a)*u,
    "clamp": lambda x, lo, hi: min(hi, max(lo, x)),
    "spring": lambda u, decay, cycles: 1-math.exp(-decay*u)*math.cos(math.tau*cycles*u),
}
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv, ast.Mod: operator.mod}
VARIABLES = {"u", "t", "time", "base", "i", "n", "pi", "tau"}


def expression(text, params, reference=None):
    if not isinstance(text, str) or not 1 <= len(text) <= 512:
        raise ValueError("expression 长度须为 1–512")
    functions = dict(FUNCTIONS)
    if reference:
        functions["ref"] = lambda time: value_at(reference, time)
    if len(params) > 32 or any(not k.isidentifier() or k in VARIABLES or k in FUNCTIONS or k == "ref" for k in params):
        raise ValueError("参数名须为独立标识符，不能覆盖变量或函数，最多 32 个")
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except (SyntaxError, RecursionError, ValueError) as exc:
        raise ValueError("运动公式语法无效") from exc
    if sum(1 for _ in ast.walk(tree)) > 128:
        raise ValueError("运动公式过长")
    used = set()

    def build(node):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            v = float(node.value)
            if math.isfinite(v):
                return lambda env: v
        if isinstance(node, ast.Name) and node.id in VARIABLES | params.keys():
            used.add(node.id)
            return lambda env: env[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            arg = build(node.operand)
            return (lambda env: -arg(env)) if isinstance(node.op, ast.USub) else arg
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            op, left, right = OPS[type(node.op)], build(node.left), build(node.right)
            return lambda env: op(left(env), right(env))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in functions and not node.keywords):
            fn = functions[node.func.id]
            used.add(node.func.id)
            args = [build(arg) for arg in node.args]
            return lambda env: fn(*(arg(env) for arg in args))
        raise ValueError("公式仅支持已声明变量、数字、+ - * / % 和内置数学函数")

    fn = build(tree.body)
    if reference and "ref" not in used:
        raise ValueError("引用的轨道未使用，请用 ref(time) 或传 reference:null 清除引用")
    if params.keys()-used:
        raise ValueError(f"公式未使用参数 {sorted(params.keys()-used)}")
    return fn


def signature(curve):
    rows = [(float(k.t), float(k.v), k.ease) for k in curve.k]
    data = json.dumps([curve.loop, rows], separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def grid(start, end, fps):
    """Boundaries plus interior composition frames, even for subframe in/out."""
    first = math.floor(start*fps+1e-7)+1
    stop = math.ceil(end*fps-1e-7)
    if stop-first > 20000 or end-start < 1e-8:
        raise ValueError("时间窗须递增，单轨最多 20000 个内部采样帧")
    return [start, *(f/fps for f in range(first, stop)), end]


def follow(position, velocity, a, b, dt, dynamics):
    """Exact damped spring step with a linearly moving target from a to b."""
    w = math.tau*dynamics.frequency
    z = dynamics.damping
    slope = (b-a)/dt
    # Subtract the particular solution target - 2*z*slope/w.
    lag = 2*z*slope/w
    x, v = position-a+lag, velocity-slope
    decay = z*w
    if z > 1:
        r = w*math.sqrt(z*z-1)
        slow, fast = math.exp((-decay+r)*dt), math.exp((-decay-r)*dt)
        c, s = (slow+fast)/2, (slow-fast)/(2*r)
    else:
        r = w*math.sqrt(1-z*z)
        e = math.exp(-decay*dt)
        c = e*math.cos(r*dt)
        s = e*math.sin(r*dt)/r if r else e*dt
    return b-lag+c*x+s*(v+decay*x), slope+c*v-s*(w*w*x+decay*v)


def bake(recipe: MotionRecipe, fps):
    ref = recipe.reference
    fn = expression(recipe.expression, recipe.params, Keys[float](k=ref.samples, loop=ref.loop) if ref else None)
    source = recipe.source
    if isinstance(source, list):
        source = Keys[float](k=source, loop=recipe.sourceLoop)
    env = dict(recipe.params, i=recipe.index, n=recipe.count, pi=math.pi, tau=math.tau)
    keys = []
    dynamics = recipe.dynamics
    for time in grid(recipe.start, recipe.end, fps):
        t = time-recipe.start
        env.update(time=time, t=t, u=t/(recipe.end-recipe.start),
                   base=value_at(source, time-recipe.sourceOffset))
        try:
            v = float(fn(env))
            if dynamics:
                goal = v
                if not keys:
                    v = goal if dynamics.initial is None else dynamics.initial
                    velocity = dynamics.velocity
                else:
                    last = keys[-1]
                    v, velocity = follow(last["v"], velocity, previous_goal, goal,
                                         time-last["t"], dynamics)
                previous_goal = goal
            if not math.isfinite(v):
                raise ValueError("非有限结果")
        except (ValueError, ArithmeticError, TypeError) as exc:
            raise ValueError(f"公式在 {time:g}s 求值失败 {exc}") from exc
        keys.append(dict(t=time, v=v))
    curve = Keys[float](k=keys)
    recipe.signature = signature(curve)
    curve.recipe = recipe
    return curve.model_dump(mode="json", exclude_none=True, exclude_defaults=True)


def measure(value, start, end, fps, *, y=None):
    """Finite differences in local property units, not screen-space physics."""
    times = grid(start, end, fps)
    values = [value_at(value, t) if y is None else (value_at(value, t), value_at(y, t)) for t in times]
    result = dict(start=values[0], end=values[-1], samples=len(times))
    if isinstance(values[0], str):
        return result
    points = [v if isinstance(v, tuple) else (v,) for v in values]
    prev = None
    peak = accel = distance = 0.
    peak_at = accel_at = None
    reversals = []
    longest_hold = hold = 0.
    hold_start = None
    for j in range(1, len(times)):
        dt = times[j]-times[j-1]
        delta = [b-a for a, b in zip(points[j-1], points[j], strict=True)]
        distance += math.hypot(*delta)
        velocity = [d/dt for d in delta]
        speed = math.hypot(*velocity)
        if speed < 1e-7:
            hold += dt
            if hold > longest_hold:
                longest_hold = hold
                hold_start = times[j]-hold
        else:
            hold = 0.
        if speed > peak:
            peak, peak_at = speed, times[j]
        if prev is not None:
            if sum(p*v for p, v in zip(prev, velocity)) < -1e-10:
                reversals.append(times[j-1])
            a = math.dist(velocity, prev)*2/(times[j]-times[j-2])
            if a > accel:
                accel, accel_at = a, times[j-1]
        prev = velocity
    result.update(distance=distance, peakSpeed=peak, speedAt=peak_at,
                  peakAcceleration=accel, accelerationAt=accel_at,
                  reversals=len(reversals), reversalTimes=reversals[:8],
                  longestHold=longest_hold, holdAt=hold_start)
    if not all(math.isfinite(x) for x in (distance, peak, accel)):
        raise ValueError("运动数值过大，无法分析")
    if isinstance(values[0], (int, float)):
        result.update(min=min(values), max=max(values))
    return result
