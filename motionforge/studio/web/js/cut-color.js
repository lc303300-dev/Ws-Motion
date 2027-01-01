import { CUT_EPSILON } from "./media-time.js";
// 33³ RGB texture shared with the Skia colour pipeline. The browser only interpolates.
const tables = new Map();
let gpu, cpu, draft;
export function draftGrade(id, grade) { draft = grade ? {id,grade} : null; }

function setup() {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2",{alpha:true,antialias:false,premultipliedAlpha:false,
                                         failIfMajorPerformanceCaveat:true});
  if (!gl) return null;
  // Software WebGL uploads and reads back every pixel through an emulated
  // driver. It can take longer than a 24 fps frame even at proxy resolution.
  const info = gl.getExtension("WEBGL_debug_renderer_info");
  if (info && /SwiftShader|llvmpipe|Microsoft Basic Render Driver/i.test(gl.getParameter(info.UNMASKED_RENDERER_WEBGL))) {
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    return null;
  }
  canvas.addEventListener("webglcontextlost", () => { gpu = fallback; });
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

// The cube has 32 intervals. Locate each possible channel level once,
// including 255 which sits on the far side of the last interval.
const lower = Uint8Array.from({length:256}, (_, i) => Math.min(31, Math.floor(i*32/255)));
const weight = Float64Array.from(lower, (x, i) => i*32/255 - x);
const ramps = new WeakMap();
// One bounded cache for the current mixed cube. Repeated source colors are
// common near gradients and in consecutive video frames. Compare all 24 bits
// on every hit, so collisions only cost a recalculation.
let activeCube, inputs, outputs;

function independent(data) {
  if (ramps.has(data)) return ramps.get(data);
  // Only use separate RGB lookups if *every* cross-section is identical.
  for (let b=0,k=0; b<33; b++) for (let g=0; g<33; g++) for (let r=0; r<33; r++,k+=3) {
    if (data[k]!==data[r*3] || data[k+1]!==data[g*99+1] || data[k+2]!==data[b*3267+2]) {
      ramps.set(data, null);
      return null;
    }
  }
  const maps = [3,99,3267].map((step,c) => Uint8ClampedArray.from(lower,(v,i) => {
    const k=v*step+c;
    return data[k] + weight[i]*(data[k+step]-data[k]);
  }));
  ramps.set(data, maps);
  return maps;
}

function interpolate(px, data) {
  const maps=independent(data);
  if (maps) {
    const [red,green,blue]=maps;
    for (let i=0;i<px.length;i+=4) {
      px[i]=red[px[i]]; px[i+1]=green[px[i+1]]; px[i+2]=blue[px[i+2]];
    }
    return;
  }
  if (activeCube !== data) {
    inputs ??= new Int32Array(65536);
    outputs ??= new Uint32Array(65536);
    inputs.fill(-1);
    activeCube = data;
  }
  for(let i=0;i<px.length;i+=4) {
    const r=px[i],g=px[i+1],b=px[i+2];
    const rgb=(r<<16)|(g<<8)|b, slot=(r*373+g*23+b)&65535;
    if (inputs[slot]===rgb) {
      const hit=outputs[slot];
      px[i]=hit>>>16; px[i+1]=(hit>>>8)&255; px[i+2]=hit&255;
      continue;
    }
    const base=3*lower[r]+99*lower[g]+3267*lower[b];
    const x=weight[r],y=weight[g],z=weight[b];
    const p=(1-x)*(1-y),q=x*(1-y),s=(1-x)*y,u=x*y;
    for(let c=0;c<3;c++) {
      const k=base+c,n=k+3267;
      const lo=p*data[k]+q*data[k+3]+s*data[k+99]+u*data[k+102];
      const hi=p*data[n]+q*data[n+3]+s*data[n+99]+u*data[n+102];
      px[i+c]=lo+(hi-lo)*z;
    }
    inputs[slot]=rgb;
    outputs[slot]=(px[i]<<16)|(px[i+1]<<8)|px[i+2];
  }
}

function fallback(source,w,h,data) {
  cpu ??= document.createElement("canvas").getContext("2d",{willReadFrequently:true});
  if(cpu.canvas.width!==w || cpu.canvas.height!==h) {
    cpu.canvas.width=w; cpu.canvas.height=h;
  }
  cpu.globalCompositeOperation="copy";
  cpu.drawImage(source,0,0);
  const image=cpu.getImageData(0,0,w,h);
  interpolate(image.data,data);
  cpu.putImageData(image,0,0);
  return cpu.canvas;
}

export function colorTable(player,layer,t) {
  const project=player.project, asset=project.spec.assets?.[layer.assetId] ?? project.assets?.[layer.assetId];
  const fx=layer.type === "precomp" || (layer.type === "image" && !player.stillLane) ? null :
    project.spec.adjustments?.find(x=>x.kind==="lut" && x.enabled!==false && x.start<=t+CUT_EPSILON && t+CUT_EPSILON<x.end && x.amount!==0);
  const grade=layer.type==="solid"?null:draft?.id===layer.id ? draft.grade : layer.grade;
  if(!fx && (grade?.enabled===false || (!asset?.inputLut && !grade))) return null;
  const key=JSON.stringify([project.projectId,project.revision,project.mediaRevision,asset?.inputLut,fx?.lut,fx?.amount,grade]);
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
      }).catch(e=>{
        // A missing LUT should not trigger one failed POST per frame.
        setTimeout(()=>{ if (tables.get(key)===null) tables.delete(key); }, 2500);
        if (player.project===project) player.onStatus?.(e.message);
      });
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

export function colorSource(player,layer,t,source,w,h,table=colorTable(player,layer,t)) {
  if(!table) return source;
  gpu ??= setup() || fallback;
  return gpu(source,w,h,table);
}
