import {view} from "./cut-view.js";
const icons={
  show:"M2 12Q12 -2 22 12Q12 26 2 12Z M15 12a3 3 0 1 1-6 0a3 3 0 1 1 6 0",
  hide:"M3 3l18 18M4 9l-2 3q5 7 12 6M9 6q7-2 13 6l-3 4",
  listen:"M3 9h4l5-4v14l-5-4H3z M16 9q3 3 0 6 M19 6q6 6 0 12",
  mute:"M3 9h4l5-4v14l-5-4H3z M16 9l6 6m0-6-6 6"
};

// Solo is a monitor choice. Never write it into the mix or the undo stack.
export function audition(project){
  const rows=document.querySelectorAll("#timeline .cut-row.solo");
  if(!rows.length)return project;
  const ids=new Set();
  for(const row of rows)for(const b of row.querySelectorAll("[data-entry]"))ids.add(b.dataset.id);
  const tracks=project.spec.audio.tracks.filter(t=>ids.has(t.id));
  return {...project,spec:{...project.spec,audio:{...project.spec.audio,tracks}}};
}

export function trackControls({timeline,commit,playing,pause}){
  const solo=new Set(),disabled=new Map();
  let version;
  function button(name,label,pressed,action){
    const b=document.createElement("button");
    b.className="track-toggle";
    b.title=label;
    b.setAttribute("aria-label",label);
    b.setAttribute("aria-pressed",String(pressed));
    b.dataset.action=name;
    b.innerHTML=name==="solo"?"S":'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="'+icons[name]+'"/></svg>';
    b.onclick=async e=>{
      e.stopPropagation();
      const running=playing();
      if(running)pause();
      b.disabled=true;
      try{await action();}finally{
        b.disabled=false;
        if(running&&!playing())document.getElementById("play").click();
      }
    };
    return b;
  }
  function render(project,entries){
    if(!project)return;
    const first=version!==project.projectId;
    if(first){solo.clear();disabled.clear();version=project.projectId;}
    const rows=Array.from(timeline.querySelectorAll(".cut-row"));
    const audio=rows.filter(r=>r.matches(".sound,.music"));
    const names=audio.map(r=>r.querySelector(".timeline-label").textContent);
    if(first&&Array.isArray(view.solo))audio.forEach((row,i)=>{
      if(view.solo.some(kind=>["music","sound"].includes(kind)&&row.classList.contains(kind)))solo.add(names[i]);
    });
    for(const key of solo)if(!names.includes(key))solo.delete(key);
    function paint(){
      for(const [i,row] of audio.entries()){
        const selected=solo.has(names[i]);
        row.classList.toggle("solo",selected);
        row.classList.toggle("solo-muted",!!solo.size&&!selected);
        row.querySelector('[data-action="solo"]').setAttribute("aria-pressed",String(selected));
      }
    }
    for(const row of rows){
      const label=row.querySelector(".timeline-label"),title=label.textContent;
      const cells=[...row.querySelectorAll("[data-entry]")].map(b=>entries.get(b.dataset.entry)).filter(Boolean);
      if(!cells.length)continue;
      const {kind}=cells[0],sound=kind==="audio";
      const ids=new Set(cells.map(x=>x.item.id));
      const enabled=cells.some(x=>x.item.enabled!==false);
      const action=sound?(enabled?"静音":"取消静音"):(enabled?"隐藏":"显示");
      const controls=document.createElement("span");
      controls.className="track-buttons";
      controls.append(button(sound?(enabled?"listen":"mute"):(enabled?"show":"hide"),
        action+" · "+title,!enabled,()=>{
          const spec=project.spec;
          const [path,items]=sound?["/audio/tracks",spec.audio.tracks]:kind==="fx"?
            ["/adjustments",spec.adjustments]:["/compositions/main/layers",spec.compositions.main.layers];
          if(enabled)disabled.set(title,new Set(cells.filter(r=>r.item.enabled===false).map(r=>r.item.id)));
          const next=items.map(item=>ids.has(item.id)?{...item,enabled:!enabled&&!disabled.get(title)?.has(item.id)}:item);
          return commit([{op:"replace",path,value:next}],project.revision);
        }));
      if(sound)controls.append(button("solo","独奏 · "+title+"（仅试听）",false,()=>{
        if(solo.has(title))solo.delete(title);else solo.add(title);
        paint();
      }));
      label.append(controls);
    }
    paint();
  }
  return render;
}
