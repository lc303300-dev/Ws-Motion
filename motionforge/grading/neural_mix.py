"""SDR plate finishing. Preview and final use the same 10-bit compute shader."""

import numpy as np

from motionforge.schema.finish_mix import Mix as Mix
from .gpu import Processor


SHADER = """
#version 430
layout(local_size_x=16,local_size_y=8) in;
layout(binding=0) uniform usampler2D y0;
layout(binding=1) uniform usampler2D u0;
layout(binding=2) uniform usampler2D v0;
layout(binding=3) uniform usampler2D y1;
layout(binding=4) uniform usampler2D u1;
layout(binding=5) uniform usampler2D v1;
layout(binding=6) uniform sampler2D matte;
layout(std430,binding=0) writeonly buffer Result { uint pixels[]; };
uniform ivec2 size;
uniform float detail,light,color,skin,skinTone,highlights,shadows;

float delta(ivec2 p){
    p=clamp(p,ivec2(0),size-1);
    return float(texelFetch(y1,p,0).r)-float(texelFetch(y0,p,0).r);
}
float low(ivec2 p){
    float l=0.;
    for(int j=-2;j<=2;++j)
        for(int i=-2;i<=2;++i)
            l+=delta(p+ivec2(i,j))*float((3-abs(i))*(3-abs(j)));
    return l/81.;
}
vec2 finishY(ivec2 p){
    float y=float(texelFetch(y0,p,0).r);
    float mask=texture(matte,(vec2(p)+.5)/vec2(size)).r;
    float s=skin*mask;
    float d=delta(p), base=low(p);
    // Separate skin microcontrast from broad lighting. Never dim a highlight
    // just because its original value is high: attenuate only positive uplift.
    float m=base*light*(1.-skinTone*mask)+(d-base)*detail*(1.-s);
    float k=(y-64.)/876.;
    float guard=m>0. ? highlights*smoothstep(.62,.96,k) :
                        shadows*(1.-smoothstep(.025,.24,k));
    return vec2(clamp(y+m*(1.-guard),64.,940.),s);
}
uint pack10(vec2 v){
    uvec2 c=uvec2(round(v))<<6u;
    return c.x | (c.y<<16u);
}
void main(){
    ivec2 q=ivec2(gl_GlobalInvocationID.xy), p=q*2;
    if(any(greaterThanEqual(p,size)))return;
    vec2 a=finishY(p),b=finishY(p+ivec2(1,0)),c=finishY(p+ivec2(0,1)),d=finishY(p+1);
    int j=q.y*size.x+q.x;
    pixels[j]=pack10(vec2(a.x,b.x));
    pixels[j+size.x/2]=pack10(vec2(c.x,d.x));
    vec2 uv=vec2(texelFetch(u0,q,0).r,texelFetch(v0,q,0).r)-512.;
    vec2 nr=vec2(texelFetch(u1,q,0).r,texelFetch(v1,q,0).r)-512.;
    float s=(a.y+b.y+c.y+d.y)*.25;
    vec2 shift=nr-uv;
    // Suppress skin hue rotation, keeping a portion of the saturation change.
    vec2 radial=uv*dot(uv,shift)/max(dot(uv,uv),64.);
    vec2 chroma=uv+color*mix(shift,.5*radial,s);
    pixels[size.x*size.y/2+q.y*size.x/2+q.x]=pack10(clamp(512.+chroma,64.,960.));
}
"""


class Mixer(Processor):
    def __init__(self, ctx, pair, mix):
        import moderngl as gl

        self.w, self.h = w, h = pair[0].width, pair[0].height
        self.code = ctx.compute_shader(SHADER)
        self.source = [
            ctx.texture((p.line_size // 2, p.height), 1, dtype="u2")
            for frame in pair
            for p in frame.planes
        ]
        self.mask = ctx.texture((256, 144), 3, dtype="f1")
        self.mask.filter = (gl.LINEAR, gl.LINEAR)
        self.mask.repeat_x = self.mask.repeat_y = False
        self.buffer = ctx.buffer(reserve=w * h * 3)
        self.buffer.bind_to_storage_buffer(0)
        self.code["size"].value = (w, h)
        for name, value in mix.model_dump().items():
            self.code[name].value = value / 100
        for i, tex in enumerate([*self.source, self.mask]):
            tex.use(i)

    def render(self, pair, matte, index):
        for f in pair:
            if (f.width, f.height, f.format.name) != (self.w, self.h, "yuv420p10le"):
                raise ValueError("Expected paired 10-bit 4:2:0 frames")
        for tex, plane in zip(
            self.source, (p for f in pair for p in f.planes), strict=True
        ):
            tex.write(plane)
        self.mask.write(np.ascontiguousarray(matte, dtype=np.uint8))
        return self.dispatch(index)

    def close(self):
        for obj in [*self.source, self.mask, self.buffer, self.code]:
            obj.release()
