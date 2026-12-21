export function drawMeter(canvas,view,result) {
  const ctx=canvas.getContext("2d");
  canvas.width=view?256:720;canvas.height=view?256:180;
  canvas.style.objectFit=view?"contain":"fill";
  const values=atob(result.instruments[view]);
  const img=ctx.createImageData(canvas.width,canvas.height);
  for(let i=0;i<values.length;i++){
    const k=i*4;
    img.data[k]=122; img.data[k+1]=231; img.data[k+2]=209; img.data[k+3]=values.charCodeAt(i);
  }
  ctx.putImageData(img,0,0);
  ctx.fillStyle="#83949c75";
  if(!view){
    for(let i=0;i<5;i++) ctx.fillRect(0,Math.round(i*44.75),720,1);
  }else{
    ctx.fillRect(128,0,1,256);ctx.fillRect(0,127,256,1);
    ctx.strokeStyle="#81959b";ctx.lineWidth=1.5;
    for(const r of [56,112]){
      ctx.beginPath();ctx.arc(128,127,r,0,Math.PI*2);ctx.stroke();
    }
    ctx.font="bold 18px sans-serif";ctx.textAlign="center";ctx.textBaseline="middle";
    for(const [name,u,v,color] of [["R",-.115,.5,"#ff8686"],["Y",-.5,.046,"#ffda75"],["G",-.385,-.454,"#94eb95"],["C",.115,-.5,"#6ee3ef"],["B",.5,-.046,"#849efa"],["M",.385,.454,"#e195de"]]){
      ctx.fillStyle=color;ctx.fillText(name,128+u*200,127-v*200);
    }
  }
}

