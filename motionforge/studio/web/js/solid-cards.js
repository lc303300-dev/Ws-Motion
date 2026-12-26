// Share the timeline's full-frame card classification with GPU preview.
// Keep in sync with cut_color.solid_cards for the full-resolution renderer.
export function solidCards(spec) {
  const main=spec.compositions.main;
  const still=!main.layers.some(l=>l.type==="video"||l.type==="precomp") &&
    !Object.values(spec.assets||{}).some(a=>a.sourceKey);
  const plates=main.layers.filter(l=>l.type==="video" ||
    (l.enabled!==false && l.type===(still?"image":"precomp")));
  const cards=new Set();
  for(const layer of main.layers) {
    if(layer.type!=="solid" || layer.enabled===false || layer.parent || layer.baseMatrix ||
       layer.masks?.length || layer.effects?.length || (layer.blend??"normal")!=="normal")continue;
    const {x=0,y=0,anchor=[0,0],scale=[100,100],rotation=0,skew=0,opacity=100}=layer.transform||{};
    if(rotation || skew || opacity!==100 || scale[0]!==100 || scale[1]!==100 ||
       x!==anchor[0] || y!==anchor[1] || (layer.width??main.width)!==main.width ||
       (layer.height??main.height)!==main.height)continue;
    if(!plates.some(l=>(l.in??0)<(layer.out??spec.meta.duration) && (layer.in??0)<(l.out??spec.meta.duration)))
      cards.add(layer.id);
  }
  return cards;
}
