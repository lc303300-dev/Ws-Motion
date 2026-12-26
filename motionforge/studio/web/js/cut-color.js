// 33³ RGB texture shared with the Skia colour pipeline. The browser only interpolates.
const tables = new Map();
let gpu, cpu, draft;
export function draftGrade(id, grade) { draft = grade ? {id,grade} : null; }

function setup() {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2",{alpha:true,antialias:false,premultipliedAlpha:false});
  if (!gl) return null;
  const p = gl.createProgram();
  function shader(type,text) {
    const s = gl.createShader(type);
    gl.shaderSource(s,"#version 300 es\n"+text);
    gl.compileShader(s);
    gl.attachShader(p,s);
  }
  shader(gl.VERTEX_SHADER, `out vec2 uv;
    void main(){
      vec2 v=vec2((gl_VertexID<<1)&2,gl_VertexID&2);
      gl_Position=vec4(v*2.-1.,0.,1.);
      uv=vec2(v.x,1.-v.y);
    }`);
  shader(gl.FRAGMENT_SHADER, `precision highp float;
    in vec2 uv; uniform sampler2D src; uniform highp sampler3D cube; out vec4 result;
    void main(){
      vec4 c=texture(src,uv);
      result=vec4(texture(cube,(c.rgb*32.+.5)/33.).rgb,c.a);
    }`);
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p,gl.LINK_STATUS)) return null;
  gl.useProgram(p);
  gl.uniform1i(gl.getUniformLocation(p,"cube"),1);
  for (const [unit,target] of [[gl.TEXTURE0,gl.TEXTURE_2D],[gl.TEXTURE1,gl.TEXTURE_3D]]) {
    gl.activeTexture(unit);
    gl.bindTexture(target,gl.createTexture());
    gl.texParameteri(target,gl.TEXTURE_MIN_FILTER,gl.LINEAR);
    gl.texParameteri(target,gl.TEXTURE_MAG_FILTER,gl.LINEAR);
  }
  gl.pixelStorei(gl.UNPACK_ALIGNMENT,1);
  let last;
  return (source,w,h,data) => {
    if (canvas.width!==w || canvas.height!==h) { canvas.width=w; canvas.height=h; gl.viewport(0,0,w,h); }
    if (data!==last) {
      gl.activeTexture(gl.TEXTURE1);
      gl.texImage3D(gl.TEXTURE_3D,0,gl.RGB8,33,33,33,0,gl.RGB,gl.UNSIGNED_BYTE,data);
      last=data;
    }
    gl.activeTexture(gl.TEXTURE0);
    gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,source);
    gl.drawArrays(gl.TRIANGLES,0,3);
    return canvas;
  };
}

function fallback(source,w,h,data) {
  cpu ??= document.createElement("canvas").getContext("2d",{willReadFrequently:true});
  cpu.canvas.width=w; cpu.canvas.height=h;
  cpu.drawImage(source,0,0);
  const image=cpu.getImageData(0,0,w,h), px=image.data;
  for(let i=0;i<px.length;i+=4) {
    const r=px[i]*32/255,g=px[i+1]*32/255,b=px[i+2]*32/255;
    const x=Math.min(31,r|0),y=Math.min(31,g|0),z=Math.min(31,b|0);
    const a=r-x,d=g-y,f=b-z;
    for(let j=0;j<3;j++) {
      const k=(x+33*y+1089*z)*3+j;
      const plane=n => ((1-a)*data[n]+a*data[n+3])*(1-d)+((1-a)*data[n+99]+a*data[n+102])*d;
      px[i+j]=plane(k)*(1-f)+plane(k+3267)*f;
    }
  }
  cpu.putImageData(image,0,0);
  return cpu.canvas;
}

function colorTable(player,layer,t) {
  const project=player.project, asset=project.spec.assets[layer.assetId];
  const fx=project.spec.adjustments?.find(x=>x.kind==="lut" && x.enabled!==false && x.start<=t && t<x.end && x.amount!==0);
  const grade=layer.type==="solid"?null:draft?.id===layer.id ? draft.grade : layer.grade;
  if(!fx && (grade?.enabled===false || (!asset?.inputLut && !grade))) return null;
  const key=JSON.stringify([project.projectId,asset?.inputLut,fx?.lut,fx?.amount,grade]);
  if(!tables.has(key)) {
    const args=new URLSearchParams({project:project.projectId,revision:project.revision,layer:layer.id,t});
    tables.set(key,null);
    fetch("/api/cut/table?"+args,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(grade??null)})
      .then(async r=>{
        if(!r.ok) throw Error("调色表不可用");
        const data=new Uint8Array(await r.arrayBuffer());
        if(data.length!==33**3*3) throw Error("调色表大小异常");
        tables.set(key,data);
        if(tables.size>48) tables.delete(tables.keys().next().value);
        player._scheduleRedraw();
      }).catch(e=>{tables.delete(key); player.onStatus?.(e.message);});
  }
  return tables.get(key);
}

let swatch;
export function cardColor(player,layer,t,fill) {
  const table=colorTable(player,layer,t);
  if(!table)return fill;
  if(!swatch) {
    const canvas=document.createElement("canvas");
    canvas.width=canvas.height=1;
    swatch=canvas.getContext("2d");
  }
  swatch.clearRect(0,0,1,1);
  swatch.fillStyle=fill;
  swatch.fillRect(0,0,1,1);
  const [r,g,b,a]=fallback(swatch.canvas,1,1,table).getContext("2d").getImageData(0,0,1,1).data;
  return `rgba(${r},${g},${b},${a/255})`;
}

export function colorSource(player,layer,t,source,w,h) {
  const table=colorTable(player,layer,t);
  if(!table) return source;
  gpu ??= setup() || fallback;
  return gpu(source,w,h,table);
}
