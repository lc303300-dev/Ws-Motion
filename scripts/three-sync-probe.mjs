// Asymmetric luminous disks. A child inherits the moving rig's rotation.
export default function({THREE:T,renderer,width:w,height:h,registerCamera}) {
  const scene=new T.Scene(), rig=new T.Group(), anchors={};
  const camera=new T.PerspectiveCamera(48,w/h,.05,100);
  scene.add(rig);
  const a=w/h;
  for (const [id,x,y,z] of [["center",0,0,0],["near",1.35*a,1.45,.65],
      ["far",-1.75*a,-1.7,-.7],["child",1.05*a,-1.25,.32],["left",-1.25*a,.83,0]]) {
    const dot=new T.Mesh(new T.CircleGeometry(.055*Math.min(1,a),64),
      new T.MeshBasicMaterial({color:0xffffff,side:T.DoubleSide}));
    dot.position.set(x,y,z);
    (id==="child"?rig:scene).add(dot);
    anchors[id]=dot;
  }
  registerCamera(camera,anchors);
  return ({progress,frame})=>{
    const t=Math.min(1,progress*1.3), u=t*t*(3-2*t);
    rig.rotation.y=.52*u;
    rig.position.y=.38*u;
    camera.position.set(.75*u,.55*u,6-.6*u);
    camera.lookAt(-.16*u,.14*u,0);
    camera.rotateZ(.12*u);
    camera.zoom=1+.1*u;
    camera.updateProjectionMatrix();
    renderer.render(scene,camera);
    // Four-bit source clock remains unambiguous even during the camera hold.
    renderer.setScissorTest(true);
    renderer.setClearColor(0xffffff,1);
    for (let b=0;b<4;b++) if ((frame+1)&(1<<b)) {
      renderer.setScissor(8+12*b,8,8,8);
      renderer.clear();
    }
    renderer.setScissorTest(false);
    renderer.setClearColor(0,0);
  };
}
