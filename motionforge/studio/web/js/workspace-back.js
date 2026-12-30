// Carry only the current editor's location. Never replay commands or apply another project's selection.
export function editorContext(params=new URLSearchParams(location.search)){
  const target=new URLSearchParams(),keys=["project","mode","t","view","zoom"];
  if(params.get("panel")==="mcp")keys.push("panel");
  if(params.get("mode")==="story")keys.push("production","episode","stage","shot","source","page");
  for(const key of keys)if(params.has(key))target.set(key,params.get(key));
  return target;
}

// Only nested views have a parent. Project selection lives in the MotionForge menu.
export function workspaceBack(label,action){
  let button=document.getElementById("workspace-back");
  if(!label||!action){
    button?.remove();
    return;
  }
  if(!button){
    button=document.createElement("button");
    button.id="workspace-back";
    button.type="button";
    button.className="studio-return";
    button.dataset.icon="back";
    document.querySelector(".workspace-left").prepend(button);
  }
  const caption="返回"+label;
  if(button.textContent!==label)button.textContent=label;
  button.title=caption;
  button.setAttribute("aria-label",caption);
  button.onclick=action;
}
