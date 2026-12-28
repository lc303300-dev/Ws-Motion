"""Fixed-time offscreen cinema pipeline. The scene owns geometry and camera projection."""
import contextlib
import math
import os
import runpy
import subprocess
import sys
import time
import uuid
from pathlib import Path

import av
import moderngl as gl
import numpy as np

from motionforge.io import replace_file
from motionforge.core.encoding import mp4_options, sdr_yuv
from motionforge.export import dlss5

SCREEN = """#version 430
out vec2 uv;
void main(){
    vec2 p=vec2((gl_VertexID<<1)&2, gl_VertexID&2);
    uv=p;
    gl_Position=vec4(p*2.-1.,0,1);
}"""
FINISH = """#version 430
uniform sampler2D rgb, zbuf;
uniform vec3 flare;
uniform float focus, aperture, bloom, exposure, weight, nearZ, farZ, dispersion;
in vec2 uv;
out vec4 color;
vec3 blur(vec2 p,float l) {
    vec2 s=exp2(l)*0.63/textureSize(rgb,0);
    return (textureLod(rgb,p+s,l).rgb+textureLod(rgb,p-s,l).rgb+
            textureLod(rgb,p+vec2(-s.x,s.y),l).rgb+textureLod(rgb,p+vec2(s.x,-s.y),l).rgb)*.25;
}
void main(){
    vec2 a=uv-.5;
    float r=dot(a,a);
    float z=texture(zbuf,uv).r;
    float inv=mix(1./nearZ,1./farZ,z);
    float h=float(textureSize(rgb,0).y);
    float rad=min(.022,aperture*abs(inv-1./focus))*h;
    float l=clamp(log2(max(1.,rad*.65)),0.,6.);
    vec2 shift=a*r*dispersion;
    vec3 c=textureLod(rgb,uv,l).rgb;
    c.r=textureLod(rgb,uv+shift,l).r;
    c.b=textureLod(rgb,uv-shift,l).b;
    if (rad>1.6) c=mix(c,blur(uv,l),smoothstep(1.6,4.,rad));
    if (bloom>0.) {
        float b=log2(h/540.);
        vec3 mist=.28*blur(uv,2.+b)+.31*blur(uv,3.7+b)+.25*blur(uv,5.2+b)+.16*blur(uv,6.7+b);
        c+=max(mist-.042,0.)*bloom;
    }
    c=max(vec3(0),c*exposure*(1.-r*.82)+flare);
    c=c*(2.51*c+.03)/(c*(2.43*c+.59)+.14);
    color=vec4(clamp(c,0.,1.)*weight,weight);
}"""
PACK = """#version 430
uniform sampler2D rgb;
uniform float grain, seed;
in vec2 uv;
out vec4 color;
void main(){
    vec3 c=texture(rgb,vec2(uv.x,1.-uv.y)).rgb;
    float noise=fract(52.982*fract(dot(gl_FragCoord.xy+seed,vec2(.06711056,.00583715))))-.5;
    color=vec4(pow(c,vec3(1./2.2))+noise*grain,1.);
}"""


def set_values(program, values):
    for name, value in values.items():
        if name in program:
            program[name].value = value


class Surface:
    def __init__(self, ctx, size):
        self.color = ctx.texture(size, 4, dtype='f2')
        self.depth = ctx.depth_texture(size)
        self.depth.compare_func = ''
        for tex in (self.color, self.depth):
            tex.repeat_x = tex.repeat_y = False
        self.frame = ctx.framebuffer([self.color], self.depth)

    def begin(self):
        self.frame.use()
        self.frame.depth_mask = True
        self.frame.clear()


def grid(cols, rows):
    """Indexed UV mesh for curved skins, ribbons, wave surfaces and instanced objects."""
    if min(cols, rows) < 2:
        raise ValueError("a surface needs at least two samples per axis")
    uv = np.stack(np.meshgrid(np.linspace(0, 1, cols), np.linspace(0, 1, rows)), -1)
    v = np.arange(cols*rows).reshape(rows, cols)[:-1, :-1].reshape(-1, 1)
    return uv.astype('f4'), (v + [0, 1, cols, cols, 1, cols+1]).astype('u4')


class Stage:
    def __init__(self, width, height):
        self.ctx = ctx = gl.create_standalone_context(require=430)
        self.size = width, height
        self.aspect = width / height
        self.main = Surface(ctx, self.size)
        self.layers = {}
        self.acc = ctx.framebuffer([ctx.texture(self.size, 4, dtype='f2')])
        self.output = ctx.simple_framebuffer(self.size, components=4)
        self.finish = self.screen(FINISH)
        self.pack = self.screen(PACK)
        self.fx = dict(nearZ=.05, farZ=500., focus=6., aperture=.025, bloom=.28,
                       exposure=1., dispersion=.004, grain=.009, flare=(0.,0.,0.))
        ctx.enable(gl.PROGRAM_POINT_SIZE)
        ctx.blend_func = gl.ONE, gl.ONE

    def close(self):
        self.ctx.release()

    def screen(self, fragment):
        return self.ctx.vertex_array(self.ctx.program(vertex_shader=SCREEN, fragment_shader=fragment), [])

    def mesh(self, vertex, fragment, cols, rows):
        uv, idx = grid(cols, rows)
        ctx = self.ctx
        prog = ctx.program(vertex_shader=vertex, fragment_shader=fragment)
        return ctx.vertex_array(prog, [(ctx.buffer(uv), '2f', 'st')], ctx.buffer(idx))

    def particles(self, vertex, fragment, count=150000, seed=1):
        data = np.random.default_rng(seed).random((count, 4), dtype='f4')
        prog = self.ctx.program(vertex_shader=vertex, fragment_shader=fragment)
        return self.ctx.vertex_array(prog, [(self.ctx.buffer(data), '4f', 'rand4')])

    @contextlib.contextmanager
    def nested(self, name):
        """Isolated HDR + depth target. Bind its color texture in the outer pass."""
        if name not in self.layers:
            self.layers[name] = Surface(self.ctx, self.size)
        target = self.layers[name]
        previous = self.ctx.fbo
        if target.frame is previous:
            raise ValueError("cannot sample an active target")
        target.begin()
        try:
            yield target
        finally:
            previous.use()
            target.color.build_mipmaps()

    def frame(self, draw, t, fps, samples, shutter=.46):
        ctx = self.ctx
        self.acc.clear()
        stride = next(k for k in range(max(1, round(.618*samples)), samples+1) if math.gcd(k, samples)==1)
        for i in range(samples):
            phase = (i+.5)/samples-.5
            offset = ((i*stride) % samples+.5)/samples-.5
            self.jitter = (2*phase/self.size[0], 2*offset/self.size[1])
            self.main.begin()
            ctx.disable(gl.DEPTH_TEST | gl.BLEND)
            draw(t+phase*shutter/fps)
            ctx.disable(gl.DEPTH_TEST)
            ctx.blend_func = gl.ONE, gl.ONE
            ctx.enable(gl.BLEND)
            self.main.color.build_mipmaps()
            self.main.color.use(0)
            self.main.depth.use(1)
            self.acc.use()
            set_values(self.finish.program, dict(self.fx, rgb=0, zbuf=1, weight=1/samples))
            self.finish.render(vertices=3)
        ctx.disable(gl.BLEND)
        self.output.use()
        self.acc.color_attachments[0].use(0)
        set_values(self.pack.program, dict(rgb=0, grain=self.fx['grain'], seed=float(int(t*fps)%137)))
        self.pack.render(vertices=3)
        return self.output.read(components=3, alignment=1)


def render(a):
    if (not 0 < a.fps <= 240 or not 0 < a.samples <= 64 or not 0 <= a.shutter <= 1
            or not 0 < a.duration <= 86400 or not 0 <= a.start < 86400
            or any(n <= 0 or n % 2 or n > 16384 for n in (a.width, a.height))):
        raise ValueError("Invalid cinema sampling, time range or even resolution")
    output = a.output.resolve()
    if output.suffix.lower() != '.mp4' or output == a.source.resolve():
        raise ValueError("Expected a separate .mp4 destination")
    if output.exists() and not a.replace:
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(f".{output.stem}.{uuid.uuid4().hex}.mp4")
    with contextlib.closing(Stage(a.width, a.height)) as stage:
        _encode(a, stage, tmp, output)


def load_scene(stage, source: Path):
    """Data-only presets never go through the trusted Python loader."""
    if source.suffix.lower() == ".json":
        from .brand import load_preset
        return load_preset(stage, source)
    return runpy.run_path(str(source.resolve()))["setup"](stage)


def _encode(a, stage, tmp: Path, output: Path):
    count = math.ceil(a.duration*a.fps - 1e-9)
    if not count:
        raise ValueError("Duration too short")
    print(stage.ctx.info['GL_RENDERER'], stage.size, count, flush=True)
    draw = load_scene(stage, a.source)
    options = (['-preset', 'p6', '-rc', 'vbr', '-cq', '15', '-b:v', '0', '-spatial-aq', '1']
               if a.codec == 'h264_nvenc' else ['-preset', 'fast', '-crf', '15'])
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
           '-s', f'{a.width}x{a.height}', '-r', str(a.fps), '-i', 'pipe:0', '-an',
           '-vf', sdr_yuv("yuv420p"),
           '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
           '-c:v', a.codec, *options, *mp4_options(a.fps), str(tmp)]
    start = time.monotonic()
    enabled = getattr(a, "dlss5", None)
    plan = dict(width=a.width, height=a.height, frames=count,
                **dlss5.settings(a.width, a.height, enabled, strict=enabled is True, announce=True))
    try:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as p, dlss5.session(plan) as nr:
            for i in range(count):
                pixels = stage.frame(draw, a.start+(i+.5)/a.fps, a.fps, a.samples, a.shutter)
                p.stdin.write(nr.apply(pixels, channels=3) if nr else pixels)
                if i % a.fps == 0:
                    from motionforge.agent_output import progress
                    if progress(i, count, a.fps):
                        print(i, '/', count, round(time.monotonic()-start, 2), flush=True, file=sys.stderr)
                    if (err := stage.ctx.error) != 'GL_NO_ERROR':
                        raise RuntimeError(err)
            p.stdin.close()
            if p.wait():
                raise RuntimeError("FFmpeg encoding failed")
        with av.open(str(tmp)) as video:
            stream = video.streams.video[0]
            if ((stream.width, stream.height) != stage.size or stream.frames != count
                    or stream.average_rate != a.fps or next(video.decode(video=0), None) is None):
                raise RuntimeError("Invalid encoded plate")
        if a.replace:
            replace_file(tmp, output)
        else:
            os.link(tmp, output)
    finally:
        tmp.unlink(missing_ok=True)
