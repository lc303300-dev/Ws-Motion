"""GLSL sources bundled with Cinema. Coordinates are in frame heights, positive y down."""

COMMON = """#version 430
uniform float u, beat, aspect, strength;
uniform vec2 jitter;
uniform vec3 accent;
const float tau = 6.2831853;
mat2 rot(float a) {return mat2(cos(a),sin(a),-sin(a),cos(a));}
float ease(float a,float b) {return smoothstep(a,b,u);}
float sq(float x) {return x*x;}
float kick() {return exp(-fract(beat)*6.)*strength*(1.-ease(.78,1.));}
"""

HEADER = COMMON + """
in vec2 uv;
out vec4 color;
vec3 scene(vec2 p);
float hash(vec2 p) {
    vec3 a=fract(vec3(p.xyx)*.1031);
    a+=dot(a,a.yzx+33.33);
    return fract((a.x+a.y)*a.z);
}
vec3 atmosphere(vec2 p) {
    float r=length(p);
    float angle=atan(p.y,p.x)/tau+.5;
    float dust=0.;
    for(int i=0;i<4;i++){
        float n=74.+83.*i;
        float id=hash(vec2(floor(angle*n),n));
        float z=fract(id*26.+u*(.8+id*1.4));
        vec2 d=vec2((fract(angle*n)-.5)*tau*r,r-.084-z*z);
        d/=vec2(.0012,.003+kick()*.028);
        dust+=exp(-dot(d,d))*step(.61,id)*smoothstep(.0,.14,z)*(1.-smoothstep(.74,1.,z));
    }
    return vec3(.002,.003,.006)+accent*(.068*exp(-r*5.)+.14*dust);
}
void main(){
    vec2 p=(uv-.5-.5*jitter)*vec2(aspect,-1.);
    color=vec4(scene(p),1.);
}
"""

METAL = """
uniform sampler2D field;
float distanceToMark(vec3 p){
    vec2 q=p.xy/1.2;
    float d=textureLod(field,q+.5,0.).r+length(max(abs(q)-.5,0.))*1.2;
    vec2 b=vec2(d,abs(p.z)-.061)+.008;
    return min(max(b.x,b.y),0.)+length(max(b,0.))-.008;
}
vec3 scene(vec2 p){
    float spin=1.-ease(.04,.91);
    float angle=strength*(.87*(1.-ease(0.,.27))+tau*(1.-ease(.18,.78)));
    float zoom=min(aspect,1.)*(.72+1.4*strength*(1.-ease(0.,.27))+.07*kick());
    vec2 q=rot(.17*strength*spin*cos(beat))*p/zoom;
    vec3 eye=vec3(0.,0.,-2.4), ray=normalize(vec3(q,2.4));
    eye.xz=rot(angle)*eye.xz; ray.xz=rot(angle)*ray.xz;
    float depth=1.61;
    for(int i=0;i<76;i++){
        float d=distanceToMark(eye+ray*depth);
        if(d<.00025||depth>3.22)break;
        depth+=d*.89;
    }
    vec3 pt=eye+ray*depth;
    float a=atan(q.y,q.x);
    float arc=length(q)-.63-.05*kick()-.032*cos(a*5.+beat*1.6);
    float light=.18+.82*pow(.5+.5*sin(a*3.+beat*1.9),3.);
    vec3 bg=atmosphere(q)+accent*light*(exp(-abs(arc)*390.)+.21*exp(-abs(arc)*23.));
    if(depth>3.22||distanceToMark(pt)>.001)return bg;
    vec2 e=vec2(.005,0.);
    vec3 n=normalize(vec3(distanceToMark(pt+e.xyy)-distanceToMark(pt-e.xyy),
                          distanceToMark(pt+e.yxy)-distanceToMark(pt-e.yxy),
                          distanceToMark(pt+e.yyx)-distanceToMark(pt-e.yyx)));
    float f=pow(1.-clamp(-dot(n,ray),0.,1.),3.);
    vec3 reflection=reflect(ray,n);
    reflection.xz=rot(-angle)*reflection.xz;
    float k=dot(reflection,vec3(-.43,-.68,-.38))+.39*dot(q,vec2(.92,1.))+.22*sin(beat);
    float strip=1.8*exp(-sq((k-.47)*32.))+.8*exp(-sq((k+.28)*52.));
    return accent*(.52+.33*cos(k*6.)+.34*kick())+vec3(.008+.78*f+strip);
}
"""

ROLL = """
uniform sampler2DArray cards;
uniform int cardCount,travel,land;
uniform float cardAspect;
// Integral of a linear acceleration with a short braking interval.
float scroll(float x){
    float a=min(.84,x);
    float b=max(x-.84,0.);
    return (a*a/.84 + 2.*b - b*b/.16);
}
vec3 scene(vec2 p){
    float t=clamp((u-.035)/.83,0.,1.);
    float motion=sin(3.14159265*t);
    float finish=ease(.72,.94);
    float pitch=min(.44,.52*aspect/cardAspect);
    float height=mix(pitch,min(.84,.83*aspect/cardAspect),finish);
    vec2 q=rot(strength*motion*(.21-.36*ease(.25,.8)))*p;
    q/=height*(1.+.045*kick());
    q.y+=strength*motion*.135*sin(q.x*1.63+beat);
    q.x/=1.+min(.36,.062*abs(q.x))*strength*motion;
    float row=floor(q.y/1.086+.5);
    float speed=(row==0.?1.:-.785);
    float x=q.x/(cardAspect*1.055)+(1.-scroll(t))*travel*speed+row*1.7;
    float cell=floor(x+.5);
    float layer=mod(cell+float(land)+row*3.,float(cardCount));
    vec2 tc=vec2((x-cell)*1.055,q.y-row*1.086);
    tc.x*=1.+.039*abs(q.x)*motion;
    vec2 edge=.5-abs(tc);
    float d=min(edge.x,edge.y);
    vec3 bg=atmosphere(p)*.51;
    vec3 art=pow(texture(cards,vec3(tc+.5,layer)).rgb,vec3(2.2));
    art+=accent*(.23*exp(-max(0.,d)*126.)+.08*exp(-sq((tc.x+tc.y*.17-.6*cos(beat))*9.)));
    float front=(row==0.?1.:.5*(1.-finish));
    return mix(bg,art,front*smoothstep(-.002,.002,d))*exp(-.112*abs(q.x));
}
"""

PULSE = """
uniform sampler2D levels,backdrop;
vec3 scene(vec2 p){
    float hit=kick();
    float phase=beat*3.14159265;
    float level=texture(levels,vec2(u,.5)).r;
    float gain=hit*(.32+.68*level);
    vec2 pan=vec2(.105*sin(phase*.5),.039*cos(phase))*gain*min(aspect,1.);
    vec2 q=rot(.225*cos(phase)*gain)*(p-pan)/(1.+.29*gain);
    vec2 tex=q/vec2(aspect,1.)/(1.12+.45*gain)+.5;
    vec3 col=pow(texture(backdrop,tex).rgb,vec3(2.2))*.65+atmosphere(q);
    q/=min(aspect,1.);
    float angle=atan(q.y,q.x);
    float a=fract(angle/tau+.5);
    float bucket=floor(a*192.);
    float amp=texture(levels,vec2(u+.051*sin(tau*(bucket+.5)/192.),.5)).r;
    float radius=.29+.046*gain;
    float ring=abs(length(q)-radius);
    float bars=step(.29,fract(a*192.))*(1.-smoothstep(.001,.005,ring-.092*amp));
    float sum=0.;
    for(int i=0;i<4;i++){
        vec2 r=rot(float(i)*.54+beat*.44)*q;
        r.y*=1.+.24*sin(beat*1.37+i*.82);
        float d=length(r)-radius-.021*level*cos(6.*angle+float(i)*.42+phase);
        sum+=.62*exp(-abs(d)*640.)+.075*exp(-abs(d)*68.);
    }
    col+=accent*(sum+bars*.79+level*.05*exp(-ring*12.));
    col+=mix(accent,vec3(1),.53)*level*exp(-abs(q.y)*231.-abs(q.x)*3.);
    return col;
}
"""

CLOUD_VERTEX = COMMON + """
uniform vec2 logoSize,grid;
uniform float cardAspect;
in vec2 dest;
in vec4 seed;
out vec2 cardUV;
flat out float indexSeed,light;
void main(){
    cardUV=vec2(gl_VertexID%2,gl_VertexID/2);
    indexSeed=seed.w;
    float spin=ease(.14,.59);
    float eject=1.-pow(1.-ease(.105+.035*seed.y,.42),2.);
    float joinAt=.065*seed.x+.055*dest.x;
    float join=smoothstep(.43+joinAt,.795+joinAt,u);
    float free=1.-join;
    float radius=mix(.28*min(aspect,1.), .10+1.09*seed.y, eject)*(1.+.18*kick());
    float angle=seed.x*tau+u*2.+spin*(3.+seed.z*2.)*strength;
    vec3 pos=vec3(radius*cos(angle),radius*sin(angle)*.63,(seed.z-.5)*1.58*eject);
    pos.xz=rot((.34-.88*spin)*eject*strength)*pos.xz;
    pos.xy=rot(spin-.41)*pos.xy;
    pos.z+=1.13-.64*eject+1.2*ease(.31,.65);
    vec3 center=mix(pos,vec3(dest*logoSize,1.),join);
    center.xy=rot(1.3*join*free*strength)*center.xy;
    float scale=(.032+.102*pow(seed.y,2.))*(.65+.35*eject)/max(1.,cardAspect);
    vec2 size=mix(vec2(cardAspect,1.)*scale,logoSize/grid,join);
    vec3 local=vec3((cardUV-.5)*size,0.);
    local.yz=rot(free*(seed.y*tau+spin*4.))*local.yz;
    local.xz=rot(free*(seed.z*tau+spin*6.))*local.xz;
    local.xy=rot(free*angle)*local.xy;
    vec3 point=center+local;
    gl_Position=vec4(point.xy*vec2(2./aspect,-2.),point.z*.999-.084,point.z);
    gl_Position.xy+=jitter*point.z;
    light=mix(.86*smoothstep(.055,.22,point.z)/(1.+.56*point.z),1.,join);
}
"""

CLOUD_FRAGMENT = """#version 430
uniform sampler2DArray cards;
uniform int cardCount;
in vec2 cardUV;
flat in float indexSeed,light;
out vec4 frag;
void main(){
    vec3 tex=vec3(cardUV,floor(indexSeed*float(cardCount)));
    vec3 card=pow(texture(cards,tex).rgb,vec3(2.2));
    float rim=smoothstep(.477,.5,max(abs(cardUV.x-.5),abs(cardUV.y-.5)));
    frag=vec4((card+.22*rim)*light,1.);
}
"""

ASSEMBLE = """
uniform sampler2D logo,cloud;
uniform vec2 logoSize;
vec3 scene(vec2 p){
    vec3 bg=atmosphere(p);
    vec4 art=textureLod(cloud,uv,0.);
    vec2 st=p/logoSize+.5;
    float mask=texture(logo,st).r;
    if(any(lessThan(st,vec2(0)))||any(greaterThan(st,vec2(1))))mask=0.;
    float lock=smoothstep(.791,.947,u-.046*(st.x-.5));
    vec3 finalMark=mix(bg,accent,mask);
    vec3 c=mix(mix(bg,art.rgb,art.a),finalMark,lock);
    return c+accent*.68*exp(-sq((u-.91)*54.)-abs(p.y)*152.);
}
"""

EFFECTS = {"metal": METAL, "roll": ROLL, "pulse": PULSE, "assemble": ASSEMBLE}
