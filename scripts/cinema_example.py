"""Minimal HDR ribbon with a procedural surface and per-sample camera jitter."""
from motionforge.cinema.render import set_values

VERTEX = """#version 430
in vec2 st;
out vec2 q;
uniform float time, aspect;
uniform vec2 jitter;
void main(){
    q = st;
    float a = st.x * 6.2831853;
    float r = .61 + (st.y-.5)*.21*cos(a*3.+time*3.14159);
    vec2 p = vec2(cos(a),sin(a))*r;
    p.x /= aspect;
    gl_Position = vec4(p+jitter,0.,1.);
}
"""
FRAGMENT = """#version 430
in vec2 q;
out vec4 color;
void main(){
    float edge = pow(abs(q.y*2.-1.),16.);
    color = vec4(vec3(.03,.21,.26)+edge*vec3(1.7,.65,.25),1.);
}
"""


def setup(stage):
    ribbon = stage.mesh(VERTEX, FRAGMENT, 360, 12)
    stage.fx.update(aperture=0., bloom=.52)

    def draw(t):
        set_values(ribbon.program, dict(time=t, aspect=stage.aspect, jitter=stage.jitter))
        ribbon.render()

    return draw
