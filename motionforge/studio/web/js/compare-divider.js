// Keep the native input as the single source of truth for keyboard and pointer edits.
export function compareDivider(handle,range,update) {
  const box=handle.parentElement;
  let pointer=null;
  function draw(){
    handle.style.left=range.value+"%";
    handle.dataset.edge=+range.value===0?"left":+range.value===100?"right":"";
    update();
  }
  function move(e) {
    if(e.pointerId!==pointer)return;
    const r=box.getBoundingClientRect();
    if(!r.width)return;
    range.value=100*(e.clientX-r.left)/r.width;
    draw();
  }
  function start(e) {
    if(pointer!==null||e.button!==0||!e.isPrimary)return;
    e.preventDefault();
    e.stopPropagation();
    pointer=e.pointerId;
    handle.setPointerCapture(pointer);
    window.addEventListener("pointermove",move,true);
    window.addEventListener("pointerup",release,true);
    window.addEventListener("pointercancel",release,true);
    window.addEventListener("blur",release);
  }
  function release(e) {
    if(e.type!=="blur" && e.pointerId!==pointer)return;
    if(handle.hasPointerCapture(pointer))handle.releasePointerCapture(pointer);
    pointer=null;
    window.removeEventListener("pointermove",move,true);
    window.removeEventListener("pointerup",release,true);
    window.removeEventListener("pointercancel",release,true);
    window.removeEventListener("blur",release);
  }
  handle.addEventListener("pointerdown",start);
  handle.addEventListener("dblclick",e=>{
    e.stopPropagation();
    range.value=50;
    draw();
  });
  range.oninput=draw;
  draw();
  return draw;
}

