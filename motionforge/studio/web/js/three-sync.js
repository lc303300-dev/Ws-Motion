import {Vector3} from "three";

// One binary JSON header before the RGBA chunks for each negotiated frame.
export function sample(camera, anchors, plan) {
  if (!camera.isPerspectiveCamera) throw Error("Camera sync requires perspective");
  camera.updateWorldMatrix(true,false);
  const entries=anchors instanceof Map ? [...anchors] : Object.entries(anchors);
  const points=entries.map(([id,node])=>{
    const v=node.getWorldPosition(new Vector3());
    const world=v.toArray();
    v.project(camera);
    return {id,world,screen:[(v.x+1)*plan.width/2,(1-v.y)*plan.height/2],
      visible:Math.max(Math.abs(v.x),Math.abs(v.y),Math.abs(v.z))<=1};
  });
  return {matrixWorld:camera.matrixWorld.elements,projectionMatrix:camera.projectionMatrix.elements,points};
}

export function header(frame,data) {
  return new TextEncoder().encode(JSON.stringify({version:1,frame,data}));
}
