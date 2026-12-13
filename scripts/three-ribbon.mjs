// A travelling wave of brushed metal leaves. No Studio scene or external assets.
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";

export default function build({THREE:T,renderer,width,height,frames,alpha}) {
  const scene=new T.Scene();
  const camera=new T.PerspectiveCamera(33,width/height,.1,80);
  const pmrem=new T.PMREMGenerator(renderer);
  const room=new RoomEnvironment();
  scene.environment=pmrem.fromScene(room,.025).texture;
  scene.environmentIntensity=.82;
  room.dispose();
  pmrem.dispose();
  renderer.toneMapping=T.ACESFilmicToneMapping;
  renderer.toneMappingExposure=1.1;

  if (!alpha) {
    const backdrop=new T.Mesh(new T.PlaneGeometry(2,2),new T.ShaderMaterial({
      depthTest:false,depthWrite:false,
      vertexShader:"varying vec2 v;void main(){v=uv;gl_Position=vec4(position.xy,.999,1.);}",
      fragmentShader:`
        varying vec2 v;
        void main(){
          vec2 q=(v-.5)*vec2(1.6,1.);
          float cloud=exp(-5.*dot(q+vec2(.18,-.14),q+vec2(.18,-.14)));
          float amber=exp(-12.*dot(q-vec2(.28,-.2),q-vec2(.28,-.2)));
          float grain=fract(sin(dot(gl_FragCoord.xy,vec2(12.9898,78.233)))*43758.5453);
          gl_FragColor=vec4(vec3(.014,.026,.065)+vec3(.036,.14,.185)*cloud+vec3(.14,.052,.018)*amber+grain*.009,1.);
        }`
    }));
    backdrop.frustumCulled=false;
    backdrop.renderOrder=-20;
    scene.add(backdrop);
    const stars=[];
    for (let i=0;i<1300;i++) {
      const a=i*2.3999632297, r=.9+7*(i*17%1301)/1301;
      stars.push(Math.cos(a)*r, Math.sin(a)*r*.62, -1-3*(i*37%137)/137);
    }
    const dust=new T.Points(new T.BufferGeometry().setAttribute("position",new T.Float32BufferAttribute(stars,3)),
      new T.PointsMaterial({size:.009,color:0xffdbaf,opacity:.48,transparent:true,depthWrite:false}));
    scene.add(dust);
  }

  function light(x,y,z,c,power) {
    const l=new T.DirectionalLight(c,power);
    l.position.set(x,y,z);scene.add(l);
  }
  light(-4,6,4,0xffefd4,3.5);
  light(2,1,-3,0x83daff,5);
  light(5,-2,2,0xffaf5d,2.1);

  const rig=new T.Group();
  scene.add(rig);
  const total=176, tau=2*Math.PI;
  const leaf=new RoundedBoxGeometry(.94,.072,.038,3,.018);
  const metal=new T.MeshStandardMaterial({metalness:.88,roughness:.24});
  const petals=new T.InstancedMesh(leaf,metal,total);
  petals.frustumCulled=false;
  rig.add(petals);
  const temp=new T.Object3D(), color=new T.Color();
  const gold=new T.Color(0xffbd68), ocean=new T.Color(0x158d9c);
  const pearl=new T.Mesh(new T.SphereGeometry(.245,64,48),
    new T.MeshPhysicalMaterial({color:0xffcb84,metalness:.93,roughness:.16,clearcoat:.85}));
  rig.add(pearl);
  for (let i=0;i<total;i++) {
    const a=i*tau/total;
    color.copy(ocean).lerp(gold,T.MathUtils.smoothstep(Math.cos(2*a+.6),-.58,.52));
    if (i%11===0) color.set(0xffdea6);
    petals.setColorAt(i,color);
  }

  return ({frame})=>{
    const t=frame/frames*tau;
    for (let i=0;i<total;i++) {
      const a=i*tau/total, wave=3*a-t;
      const r=1.06+.135*Math.cos(wave);
      temp.position.set(r*Math.cos(a),r*Math.sin(a),.32*Math.sin(wave));
      temp.rotation.set(0,0,a);
      temp.rotateY(.75*Math.sin(wave+.9)+.48*Math.cos(2*a+t));
      temp.rotateX(.32+.65*Math.cos(wave));
      temp.scale.set(1+.27*Math.cos(wave+.6),.62,1);
      temp.updateMatrix();
      petals.setMatrixAt(i,temp.matrix);
    }
    petals.instanceMatrix.needsUpdate=true;
    rig.rotation.set(.53+.28*Math.sin(t),.28*Math.cos(t),.3*Math.sin(t));
    pearl.position.z=.08*Math.sin(t);
    camera.position.set(.8*Math.sin(t),.45*Math.cos(t),6.9+.34*Math.cos(t));
    camera.lookAt(0,0,0);
    renderer.render(scene,camera);
  };
}
