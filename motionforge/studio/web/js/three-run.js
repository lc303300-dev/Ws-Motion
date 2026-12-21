import {sample,header} from "./three-sync.js";
let binding;
function registerCamera(camera,anchors={}) { binding={camera,anchors}; }
// Isolated render host. The module owns the entire scene and render pipeline.
const ws = new WebSocket(new URL("frames", location.href).href.replace(/^http/, "ws"));
let render, renderer, gl, plan, pixels, row;
function fail(e) {
  if (ws.readyState===WebSocket.OPEN) ws.send(String(e.stack || e).slice(0,2000));
}
window.addEventListener("error", e=>fail(e.error || e.message));
window.addEventListener("unhandledrejection", e=>fail(e.reason));
ws.onmessage = async e => {
  try {
    const msg=JSON.parse(e.data);
    if (msg.type==="ready") {
      plan=msg;
      const THREE=await import("three");
      const source=await import("./source.js");
      renderer=new THREE.WebGLRenderer({alpha:plan.alpha,antialias:true,preserveDrawingBuffer:true});
      renderer.setSize(plan.width,plan.height,false);
      gl=renderer.getContext();
      if (gl.drawingBufferWidth!==plan.width || gl.drawingBufferHeight!==plan.height)
        throw Error("WebGL drawing buffer is smaller than requested");
      renderer.debug.onShaderError=(gl,p,v,f)=>{
        throw Error([gl.getProgramInfoLog(p),gl.getShaderInfoLog(v),gl.getShaderInfoLog(f)].join(" "));
      };
      render=await source.default({THREE,renderer,registerCamera,...plan,assets:new URL("./assets/",location.href)});
      if (typeof render!=="function") throw Error("Default export must return a frame function");
      pixels=new Uint8Array(plan.width*plan.height*4);
      row=new Uint8Array(plan.width*4);
    }
    const frame=msg.count || 0;
    if (frame>=plan.frames) return;
    const bytes=await render({frame,time:frame/plan.fps,progress:frame/Math.max(1,plan.frames-1)});
    if (bytes===undefined) {
      renderer.setRenderTarget(null);
      gl.readPixels(0,0,plan.width,plan.height,gl.RGBA,gl.UNSIGNED_BYTE,pixels);
      if (gl.isContextLost() || gl.getError()!==gl.NO_ERROR) throw Error("WebGL readback failed");
      for (let y=0;y<plan.height/2;y++) {
        const a=y*row.length,b=pixels.length-row.length-a;
        row.set(pixels.subarray(a,a+row.length));
        pixels.copyWithin(a,b,b+row.length);
        pixels.set(row,b);
      }
      if (plan.alpha) {
        for (let i=0;i<pixels.length;i+=4) {
          const a=pixels[i+3];
          if (a>0 && a<255) for (let j=i;j<i+3;j++) pixels[j]=Math.min(255,Math.round(pixels[j]*255/a));
        }
      }
    } else if (!(bytes instanceof Uint8Array) || bytes.length!==pixels.length) {
      throw Error("Frame return must be undefined or a top-down straight RGBA Uint8Array");
    }
    ws.send(header(frame,binding ? sample(binding.camera,binding.anchors,plan) : null));
    const data=bytes ?? pixels;
    for (let i=0;i<data.length;i+=plan.chunk) ws.send(data.subarray(i,i+plan.chunk));
  } catch(error) {fail(error);}
};
