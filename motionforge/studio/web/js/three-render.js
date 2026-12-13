import * as T from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";

const rad = T.MathUtils.degToRad;
export function poseAt(obj, time) {
  const keys = obj.keys;
  if (!keys?.length) return obj;
  const i = keys.findIndex(k => k.t > time);
  if (i === -1) return keys.at(-1);
  if (!i) return keys[0];
  const a = keys[i-1], b = keys[i];
  let f = (time - a.t) / (b.t - a.t);
  if (a.ease === "smooth") f = f*f*(3-2*f);
  if (a.ease === "hold") f = 0;
  const mix = (x,y) => x + (y-x)*f;
  const vec = k => a[k].map((v,j) => mix(v,b[k][j]));
  if (a.target) return {target:vec("target"),yaw:mix(a.yaw,b.yaw),pitch:mix(a.pitch,b.pitch),
    distance:mix(a.distance,b.distance),fov:mix(a.fov,b.fov)};
  return {position:vec("position"), rotation:vec("rotation"), scale:mix(a.scale,b.scale)};
}

function geometry(kind) {
  switch (kind) {
    case "box": return new RoundedBoxGeometry(1.65,1.65,1.65,5,.15);
    case "sphere": return new T.SphereGeometry(1,80,48);
    case "torus": return new T.TorusGeometry(1,.095,40,160);
    case "knot": return new T.TorusKnotGeometry(.76,.23,300,44);
    case "crystal": return new T.IcosahedronGeometry(1,0);
    case "cylinder": return new T.CylinderGeometry(.68,.68,1.85,96);
    case "particles": {
      const positions = [];
      for (let i=0; i<850; i++) {
        const y = 1-2*(i+.5)/850, r = Math.sqrt(1-y*y), angle = i*2.399963;
        positions.push(r*Math.cos(angle),y,r*Math.sin(angle));
      }
      return new T.BufferGeometry().setAttribute("position", new T.Float32BufferAttribute(positions,3));
    }
    default: throw Error("不支持的模型");
  }
}

function dispose(root) {
  const resources = new Set();
  root.traverse(o => {
    if (o.geometry) resources.add(o.geometry);
    if (o.skeleton) resources.add(o.skeleton);
    for (const m of [o.material].flat()) if (m) {
      resources.add(m);
      for (const v of Object.values(m)) if (v?.isTexture) resources.add(v);
    }
  });
  for (const r of resources) r.dispose();
}

export class Stage {
  constructor(canvas, query) {
    this.query = query;
    this.view = new T.WebGLRenderer({canvas, alpha:true, premultipliedAlpha:false});
    const r = this.view;
    if (!r.extensions.has("EXT_color_buffer_float")) throw Error("设备不支持 WebGL2 浮点渲染，请开启浏览器硬件加速");
    this.scene = new T.Scene();
    this.camera = new T.PerspectiveCamera(36,1,.01,2000);
    this.nodes = [];
    const env = new RoomEnvironment();
    const pmrem = new T.PMREMGenerator(r);
    this.environment = pmrem.fromScene(env,.04);
    this.scene.environment = this.environment.texture;
    pmrem.dispose();
    env.dispose();
    this.key = new T.DirectionalLight();
    this.rim = new T.DirectionalLight(0xaccaff,2.4);
    this.rim.position.set(-4,3,-4);
    this.scene.add(this.key,this.rim);
    this.linear = new T.WebGLRenderTarget(1,1,{type:T.HalfFloatType,samples:4});
    this.output = new T.WebGLRenderTarget(1,1,{depthBuffer:false});
    this.uniforms = {image:{value:this.linear.texture}, flip:{value:false}, gain:{value:1}};
    // Resolve coverage in linear light, then convert to straight sRGB for both sinks.
    this.quad = new T.Mesh(new T.PlaneGeometry(2,2), new T.ShaderMaterial({
      uniforms:this.uniforms, depthTest:false, depthWrite:false, blending:T.NoBlending,
      vertexShader:"varying vec2 v; void main(){v=uv;gl_Position=vec4(position.xy,0.,1.);}",
      fragmentShader:`
        varying vec2 v;
        uniform sampler2D image;
        uniform bool flip;
        uniform float gain;
        void main(){
          vec4 c=texture2D(image,vec2(v.x,flip?1.-v.y:v.y));
          vec3 x=max(vec3(0.),c.rgb/max(c.a,0.00001))*gain;
          x=clamp((x*(2.51*x+.03))/(x*(2.43*x+.59)+.14),0.,1.);
          gl_FragColor=vec4(mix(12.92*x,1.055*pow(x,vec3(1./2.4))-.055,step(.0031308,x)),c.a);
        }`
    }));
    this.quad.frustumCulled = false;
    this.screen = new T.Camera();
  }

  async create(obj) {
    const group = new T.Group();
    const paint = new T.MeshStandardMaterial();
    const node = {group,paint,originals:[],clips:[],obj};
    if (obj.kind === "glb") {
      const res = await fetch("/api/three/model/"+obj.model+this.query);
      if (!res.ok) throw Error("未找到模型，请重新导入 GLB");
      const manager = new T.LoadingManager();
      manager.setURLModifier(url => {
        if (!url.startsWith("blob:")) throw Error("模型不能引用外部资源");
        return url;
      });
      const glb = await new GLTFLoader(manager).parseAsync(await res.arrayBuffer(),"");
      const root = glb.scene;
      const box = new T.Box3().setFromObject(root);
      const size = box.getSize(new T.Vector3());
      const span = Math.max(...size.toArray());
      if (!(span > 0 && Number.isFinite(span))) throw Error("GLB 中没有可见几何体");
      const center = new T.Group();
      center.position.copy(box.getCenter(new T.Vector3())).negate();
      center.add(root);
      const normalized = new T.Group();
      normalized.add(center);
      normalized.scale.setScalar(2/span);
      group.add(normalized);
      root.traverse(o => { if(o.isMesh) node.originals.push([o,o.material]); });
      node.mixer = new T.AnimationMixer(root);
      node.clips = glb.animations;
    } else if (obj.kind === "particles") {
      group.add(new T.Points(geometry(obj.kind), new T.PointsMaterial({size:.024})));
    } else group.add(new T.Mesh(geometry(obj.kind),paint));
    return node;
  }

  async load(objects) {
    const next = [];
    try {
      for (const obj of objects) next.push(await this.create(obj));
    } catch (err) {
      next.forEach(n => this.release(n));
      throw err;
    }
    this.nodes.forEach(n => this.release(n));
    this.nodes = next;
    next.forEach(n => this.scene.add(n.group));
  }

  release(node) {
    this.scene.remove(node.group);
    node.originals.forEach(([mesh,m]) => mesh.material=m);
    dispose(node.group);
    node.paint.dispose();
  }

  update(scene, time) {
    const cam = poseAt(scene.camera,time), light = scene.lighting;
    const target = new T.Vector3(...cam.target);
    const phi = rad(90-cam.pitch), theta = rad(cam.yaw + scene.camera.orbit*time);
    this.camera.position.setFromSphericalCoords(cam.distance,phi,theta).add(target);
    this.camera.lookAt(target);
    // Use the short side as the field of view, including ultra-tall LED canvases.
    this.camera.fov = T.MathUtils.radToDeg(2*Math.atan(Math.tan(rad(cam.fov)/2)/Math.min(1,this.camera.aspect)));
    this.camera.updateProjectionMatrix();
    this.key.position.setFromSphericalCoords(6,Math.PI/3,rad(light.direction));
    this.key.color.set(light.color);
    this.key.intensity = light.strength;
    this.scene.environmentIntensity = light.environment;
    this.uniforms.gain.value = light.exposure;
    this.nodes.forEach(({group,paint,obj,originals,mixer,clips},i) => {
      const pose = poseAt(obj,time);
      group.visible = obj.visible;
      group.position.fromArray(pose.position);
      group.rotation.set(...pose.rotation.map((angle,j) => rad(angle+time*obj.spin[j])));
      group.scale.setScalar(pose.scale);
      paint.color.set(obj.color);
      paint.metalness = obj.metalness;
      paint.roughness = obj.roughness;
      if (obj.kind === "particles") group.children[0].material.color.set(obj.color);
      for (const [mesh,mat] of originals) mesh.material = obj.override ? paint : mat;
      if (mixer) {
        if (this.nodes[i].clip !== obj.clip) {
          mixer.stopAllAction();
          if (clips[obj.clip]) mixer.clipAction(clips[obj.clip]).play();
          this.nodes[i].clip = obj.clip;
        }
        mixer.setTime(time);
      }
    });
  }

  draw(scene, time, w, h, capture=false) {
    const r = this.view, gl = r.getContext();
    if (gl.isContextLost()) throw Error("WebGL 上下文已丢失，请刷新");
    if (Math.max(w,h) > Math.min(r.capabilities.maxTextureSize,gl.getParameter(gl.MAX_RENDERBUFFER_SIZE)))
      throw Error("渲染尺寸超出显卡限制");
    if (!capture && (r.domElement.width!==w || r.domElement.height!==h)) r.setSize(w,h,false);
    this.linear.setSize(w,h);
    if (capture) this.output.setSize(w,h);
    this.camera.aspect = w/h;
    this.update(scene,time);
    r.setRenderTarget(this.linear);
    r.render(this.scene,this.camera);
    this.uniforms.flip.value = capture;
    r.setRenderTarget(capture ? this.output : null);
    r.render(this.quad,this.screen);
    r.setRenderTarget(null);
    if (capture) {
      if (gl.getError() !== gl.NO_ERROR) throw Error("三维出帧失败，请检查显存或画布尺寸");
      return r.readRenderTargetPixelsAsync(this.output,0,0,w,h,new Uint8Array(w*h*4));
    }
  }

  reset() {
    this.output.setSize(1,1);
    this.linear.setSize(1,1);
  }
}
