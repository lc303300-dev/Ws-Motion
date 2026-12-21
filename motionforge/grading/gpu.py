"""OpenGL 4.3 floating-point colour transform with 10-bit YUV input and output."""

import av
import numpy as np

from .sony import cube

SHADER = """
#version 430
layout(local_size_x=16,local_size_y=8) in;
layout(binding=0) uniform usampler2D yp;
layout(binding=1) uniform usampler2D cb;
layout(binding=2) uniform usampler2D cr;
layout(binding=3) uniform sampler3D lut;
layout(binding=4) uniform sampler2D matte;
layout(std430,binding=0) writeonly buffer Result { uint pixels[]; };
uniform ivec2 size;
uniform vec4 skin,cloth,env;
uniform vec3 sat;
uniform float grain;
uniform uint frame;
float noise(ivec2 p){
    uint n = uint(p.x)+uint(p.y)*65537u+frame*19997u;
    n ^= n >> 16; n *= 0x7feb352du; n ^= n >> 15; n *= 0x846ca68bu; n ^= n >> 16;
    return float(n)/4294967296.0 - .5;
}
vec3 grade(ivec2 p){
    ivec2 q = ivec2(p.x/2,p.y);
    ivec2 q1 = ivec2(min(q.x+1,size.x/2-1),p.y);
    float phase=float(p.x%2)*.5;
    float yy = float(texelFetch(yp,p,0).r);
    float u = mix(float(texelFetch(cb,q,0).r),float(texelFetch(cb,q1,0).r),phase)-512.;
    float v = mix(float(texelFetch(cr,q,0).r),float(texelFetch(cr,q1,0).r),phase)-512.;
    vec3 code=vec3(yy+1.5748*v,yy-.187324*u-.468124*v,yy+1.8556*u);
    vec3 rgb=texture(lut,(clamp(code/1023.,0.,1.)*64.+.5)/65.).rgb;
    vec3 masks=texture(matte,(vec2(p)+.5)/vec2(size)).rgb;
    vec4 trim=skin*masks.r+cloth*masks.g+env*masks.b;
    const vec3 L=vec3(.2126,.7152,.0722);
    float l=dot(rgb,L);
    float low=smoothstep(.018,.128,l)*(1.-smoothstep(.16,.44,l));
    float high=smoothstep(.47,.77,l)*(1.-smoothstep(.90,1.,l));
    float mid=4.*l*(1.-l);
    float delta=dot(trim.xyz,vec3(low,mid,high));
    rgb+=delta+(rgb-l)*dot(masks,sat-1.)+vec3(1.,.04,-.77)*trim.w*mid;
    rgb=clamp(rgb,0.,1.);
    l=dot(rgb,L);
    return vec3(l+noise(p)*grain*mid/255., (rgb.b-l)/1.8556,(rgb.r-l)/1.5748);
}
uint pair(vec2 val){
    uvec2 code=uvec2(round(val))<<6u;
    return code.x | (code.y<<16u);
}
void main(){
    ivec2 p=ivec2(gl_GlobalInvocationID.xy)*2;
    if(any(greaterThanEqual(p,size))) return;
    vec3 a=grade(p), b=grade(p+ivec2(1,0)), c=grade(p+ivec2(0,1)), d=grade(p+ivec2(1,1));
    int j=(p.y*size.x+p.x)/2;
    pixels[j]=pair(clamp(64.+876.*vec2(a.x,b.x),64.,940.));
    pixels[j+size.x/2]=pair(clamp(64.+876.*vec2(c.x,d.x),64.,940.));
    pixels[size.x*size.y/2+(p.y/2*size.x+p.x)/2]=pair(512.+224.*(a.yz+b.yz+c.yz+d.yz));
}
"""


class Processor:
    def __init__(self, ctx, frame, look):
        import moderngl as gl

        self.w, self.h = w, h = frame.width, frame.height
        self.code = ctx.compute_shader(SHADER)
        self.source = [ctx.texture((p.line_size // 2, h), 1, dtype="u2") for p in frame.planes]
        self.lut = ctx.texture3d((65, 65, 65), 3, cube(look).tobytes(), dtype="f4")
        self.mask = ctx.texture((256, 144), 3, dtype="f1")
        for tex in (self.mask, self.lut):
            tex.filter = (gl.LINEAR, gl.LINEAR)
            tex.repeat_x = tex.repeat_y = False
        self.lut.repeat_z = False
        self.buffer = ctx.buffer(reserve=w * h * 3)
        self.buffer.bind_to_storage_buffer(0)
        self.code["size"].value = (w, h)
        zones = (look.skin, look.clothes, look.environment)
        for key, z in zip(("skin", "cloth", "env"), zones, strict=True):
            self.code[key].value = z.values()[:4]
        self.code["sat"].value = tuple(z.saturation for z in zones)
        self.code["grain"].value = look.grain
        for i, tex in enumerate([*self.source, self.lut, self.mask]):
            tex.use(i)

    def render(self, frame, matte, index):
        if (frame.width, frame.height, frame.format.name) != (self.w, self.h, "yuv422p10le"):
            raise ValueError("Unexpected camera frame layout")
        for tex, plane in zip(self.source, frame.planes, strict=True):
            tex.write(plane)
        self.mask.write(np.ascontiguousarray(matte, dtype=np.uint8))
        self.code["frame"].value = index
        return self.dispatch(index)

    def dispatch(self, index):
        self.code.run((self.w + 31) // 32, (self.h + 15) // 16)
        out = av.VideoFrame(self.w, self.h, "p010le")
        offset = 0
        for plane in out.planes:
            n = self.w * 2 * plane.height
            if plane.line_size == self.w * 2:
                self.buffer.read_into(plane, size=n, offset=offset)
            else:
                target = np.frombuffer(plane, np.uint8).reshape(plane.height, -1)
                target[:, : self.w * 2] = np.frombuffer(
                    self.buffer.read(size=n, offset=offset), np.uint8
                ).reshape(plane.height, -1)
            offset += n
        out.pts = index
        out.color_range = 1
        out.colorspace = 1
        return out

    def close(self):
        for obj in [*self.source, self.lut, self.mask, self.buffer, self.code]:
            obj.release()
