const $=id=>document.getElementById(id)
const tag=(name,cls,label)=>{
  const el=document.createElement(name)
  if(cls)el.className=cls
  if(label)el.textContent=label
  return el
}
const local=document.getElementById('offline')
const backup=local?JSON.parse(local.textContent):null
const url=k=>backup?backup.paths[k]:'image/'+encodeURIComponent(k)
const filters={all:'全部',pending:'只看未选',picked:'只看已选'}
let state,groups,frames=[],selected,filter='all',dirty=false,writing=false,failed=false,active=0,mode='photo'
const viewer=$('viewer')
let showOriginal=null
function render(){
  let count=0
  for(const {group,card,button,key} of frames){
    const yes=selected.has(key)
    card.classList.toggle('active',yes)
    card.hidden=filter==='picked'&&!yes
    button.textContent=yes?'✓ 已选':'＋ 选中'
    button.classList.toggle('on',yes)
    button.setAttribute('aria-pressed',yes)
  }
  for(const g of groups){
    const n=g.candidates.filter(c=>c&&selected.has(c.key)).length
    g.section.hidden=g.link.hidden=filter==='pending'?n>0:filter==='picked'&&!n
    g.link.classList.toggle('picked',n>0)
    if(n)count++
  }
  $('msg').textContent=failed?'保存失败，请刷新核对':writing||dirty?'保存中…':(state.confirmed?'已确认 · ':state.rev?'已保存 · ':'')+count+'/'+groups.length+' 组'
  const totals={all:groups.length,picked:count,pending:groups.length-count}
  for(const [key,label] of Object.entries(filters)){
    $(key).textContent=label+' '+totals[key]
    $(key).setAttribute('aria-pressed',filter===key)
  }
  $('noMatches').hidden=totals[filter]>0
  $('emptyMessage').textContent=filter==='pending'?'所有镜头都已选过，可以确认选片。':'还没有选中的图片。'
  $('cast').hidden=!frames.some(f=>visible(f)&&f.group.pair[1])
  if($('styleButton'))$('styleButton').hidden=!frames.some(f=>visible(f)&&f.group.style)
  $('confirm').textContent=(state.confirmed&&!dirty?'已确认':'确认选片')+' · '+selected.size
  $('confirm').disabled=failed||writing||dirty||!selected.size||!!state.confirmed
  if(viewer.open){
    if(!visible(frames[active]))move(1)
    else updateViewer()
  }
  $('duo')?.updatePicks?.()
}
async function save(confirm=false){
  if(failed||writing)return
  writing=true
  dirty=false
  render()
  try{
    if(backup){
      state={rev:state.rev+1,keys:[...selected].sort(),confirmed:confirm}
      try{localStorage.setItem(backup.key,JSON.stringify(state))}catch{}
      showList()
      return
    }
    const r=await fetch('selection',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({rev:state.rev,keys:[...selected].sort(),confirm})})
    if(!r.ok)throw Error()
    state=await r.json()
  }catch{failed=true}
  finally{
    writing=false
    render()
    if(dirty&&!failed)save()
  }
}
function showList(){
  $('list').hidden=!state.confirmed
  $('list').value='洗图 '+backup.key+' '+state.keys.join('、')
}
function toggle(key){
  if(failed)return
  if(!selected.delete(key))selected.add(key)
  dirty=true
  render()
  save()
}
function show(index,which='photo'){
  if(index<0)return
  active=index
  mode=which
  if(!viewer.open)viewer.showModal()
  updateViewer()
}
function updateViewer(){
  const f=frames[active],g=f.group
  const ref=mode!=='photo',k=mode==='style'?g.style:ref?g.pair[mode==='scene'?0:1]:f.key
  const together=!!g.pair[0]&&!ref&&!f.optimized&&(showOriginal??!!g.structure)
  $('scene').hidden=!g.pair[0]
  $('along').hidden=!g.pair[0]||ref||!!f.optimized
  $('along').textContent=together?'单看成片':'并排看原图'
  $('sourceScene').hidden=!together
  $('canvas').classList.toggle('along',together)
  if(together&&$('sourceScene').getAttribute('src')!==url(g.pair[0]))$('sourceScene').src=url(g.pair[0])
  $('person').hidden=!g.pair[1]
  if($('styleRef'))$('styleRef').hidden=!g.style
  $('caption').textContent=g.id+'  '+g.title+'  /  '+(ref?({scene:'场景卡',person:'角色卡',style:'风格参考'})[mode]:f.key+(f.optimized?' · 左侧洗图后 / 右侧原图':''))
  if(together)$('caption').textContent=f.key+'　左 · 场景原图　/　右 · MJ 成片'
  if($('photo').getAttribute('src')!==url(k))$('photo').src=url(k)
  $('full').href=url(k)
  $('choose').hidden=ref
  $('back').hidden=!ref
  $('choose').textContent=selected.has(f.key)?'✓ 已选 · 取消':'＋ 选中这张'
  $('edited').hidden=$('wipe').hidden=ref||!f.optimized
  if(!ref&&f.optimized)$('edited').src=url(f.optimized)
}
function visible(f){return !f.group.section.hidden&&!f.card.hidden}
function move(step){
  for(let i=1;i<=frames.length;i++){
    const n=(active+step*i+frames.length)%frames.length
    if(visible(frames[n]))return show(n)
  }
  if(viewer.open)viewer.close()
}
function preview(key,alt,callback){
  const btn=tag('button','zoom'),img=tag('img')
  img.alt=alt
  img.loading='lazy'
  img.src=url(key)
  btn.append(img)
  btn.onclick=callback
  return btn
}
function reviewIdentity(frame){
  const grid=$('portraits')
  grid.replaceChildren()
  $('identityTitle').textContent=frame.key+' · 角色复核'
  const views=[]
  for(const [key,label] of [[frame.group.pair[1],'角色卡'],[frame.key,'MJ 原片'],[frame.priorEdit,'上次洗图'],[frame.optimized,'最新洗图']]){
    if(!key)continue
    const figure=tag('figure'),caption=tag('figcaption'),link=tag('a','',label+' ↗')
    link.href=url(key)
    link.target='_blank'
    link.rel='noopener'
    caption.append(link)
    const btn=tag('button'),img=tag('img')
    img.alt=label
    let box=frame.faces?.[key],zoom=!!box
    function paint(detail){
      zoom=detail&&!!box
      if(!img.naturalWidth)return
      btn.classList.toggle('detail',zoom)
      if(!zoom){img.removeAttribute('style');return}
      const [x,y,width]=box,scale=100/width
      img.style.width=scale+'%'
      img.style.left=(50-x*scale)+'%'
      img.style.top=(50-y*scale*img.naturalHeight/img.naturalWidth)+'%'
    }
    img.onload=()=>paint(zoom)
    img.src=url(key)
    btn.onclick=e=>{
      if(!img.naturalWidth)return
      if(zoom)return paint(false)
      const rect=btn.getBoundingClientRect(),w=img.naturalWidth,h=img.naturalHeight
      const px=Math.min(rect.width/w,rect.height/h)
      const x=e.detail?(e.clientX-rect.left-rect.width/2)/px/w+.5:.5
      const y=e.detail?(e.clientY-rect.top-rect.height/2)/px/h+.5:.5
      if(x<0||x>1||y<0||y>1)return
      box=[x,y,Math.min(key===frame.group.pair[1] ? 0.45 : 0.28,h/w)]
      paint(true)
    }
    views.push({paint,zoomed:()=>zoom,hasBox:()=>!!box})
    btn.append(img)
    figure.append(caption,btn)
    grid.append(figure)
  }
  const update=()=>{
    $('extent').hidden=!views.some(v=>v.hasBox())
    $('extent').textContent=views.some(v=>v.zoomed())?'查看全图':'恢复局部'
  }
  grid.onclick=update
  $('extent').onclick=()=>{
    const detail=!views.some(v=>v.zoomed())
    for(const v of views)v.paint(detail)
    update()
  }
  update()
  $('dismiss').onclick=()=>$('identity').close()
  $('identity').showModal()
}
function setupVersions(v){
  const dialog=$('duo'),stage=$('stage'),split=$('split'),link=$('linked')
  const opener=tag('button','btn dark','版本对比')
  $('cast').before(opener)
  dialog.querySelector('strong').textContent=v.title
  const imgs=stage.querySelectorAll('img')
  let pair=[],scale=1,x=0,y=0,drag=null,overlay=false
  const numbered=s=>!v.sets[s][0].startsWith('ref-')
  const keyOf=([s,n])=>v.sets[s][0]+(numbered(s)?'-0'+(n+1):'')
  const controls=[0,1].map(i=>{
    const side=tag('div','side'),sel=tag('select'),strip=tag('div','bar'),pick=tag('button'),note=tag('div','tip')
    sel.setAttribute('aria-label',i?'右图版本':'左图版本')
    v.sets.forEach(([id,name],j)=>sel.add(new Option(name,j)))
    sel.onchange=()=>{pair[i][0]=+sel.value;link.checked=false;draw()}
    pick.onclick=()=>toggle(keyOf(pair[i]))
    side.append(tag('b','num',i?'右':'左'),sel,strip,pick)
    $('duoControls').append(side);$('duoNotes').append(note)
    return {sel,strip,pick,note}
  })
  function transform(){
    const pane=imgs[0].parentElement
    const limitX=pane.clientWidth*(scale-1)/2,limitY=pane.clientHeight*(scale-1)/2
    x=Math.max(-limitX,Math.min(limitX,x));y=Math.max(-limitY,Math.min(limitY,y))
    for(const img of imgs)img.style.transform='translate('+x+'px,'+y+'px) scale('+scale+')'
    $('resetPair').textContent=Math.round(scale*100)+'%'
  }
  function zoom(z){scale=Math.max(1,Math.min(6,z));transform()}
  function setMode(on){
    overlay=on;stage.classList.toggle('overlay',on);split.hidden=!on
    $('sideMode').classList.toggle('current',!on);$('wipeMode').classList.toggle('current',on)
    transform()
  }
  function setNumber(i,n){
    for(let j=0;j<2;j++)if((j===i||link.checked)&&numbered(pair[j][0]))pair[j][1]=n
    draw()
  }
  function picks(){
    if(!pair.length)return
    controls.forEach(({pick},i)=>{
      const yes=selected.has(keyOf(pair[i]))
      pick.textContent=yes?'✓ 已选':'＋ 选中';pick.classList.toggle('current',yes)
      pick.hidden=!frames.some(f=>f.key===keyOf(pair[i]));pick.disabled=failed
    })
    $('pairSave').textContent=$('msg').textContent+' · 返回选片页确认'
  }
  dialog.updatePicks=picks
  function draw(){
    const preset=v.presets.findIndex(p=>p[1]===pair[0][0]&&p[3]===pair[1][0])
    Array.from($('presets').querySelectorAll('button')).forEach((b,i)=>b.classList.toggle('current',v.axes?preset>=0&&i===preset%3:i===preset))
    if(v.axes&&preset>=0)axis.value=Math.floor(preset/3)
    $('pairHint').textContent=preset>=0?v.presets[preset][5]:'自由对比 · 两侧可独立选择版本与候选图'
    controls.forEach(({sel,strip,note},i)=>{
      const [s,n]=pair[i],key=keyOf(pair[i])
      sel.value=s;strip.replaceChildren()
      for(let t=0;numbered(s)&&t<4;t++){
        const btn=tag('button','thumb'+(n===t?' current':'')),pic=tag('img')
        pic.src=url(keyOf([s,t]));pic.alt=''
        btn.append(pic,tag('b','','0'+(t+1)));btn.onclick=()=>setNumber(i,t)
        strip.append(btn)
      }
      imgs[i].src=url(key)
      note.replaceChildren(tag('b','num',numbered(s)?key.replace('history-',''):v.sets[s][1]),document.createTextNode('　'+(frames.find(f=>f.key===key)?.note||'仅供对照')))
    })
    picks();transform()
  }
  function preset(i){
    const [,a,b,c,d]=v.presets[i];pair=[[a,b],[c,d]];link.checked=!!v.axes||i<3
    split.value=50;split.oninput();zoom(1);draw()
  }
  const axis=tag('select')
  if(v.axes){
    axis.setAttribute('aria-label','对照条件')
    v.axes.forEach((s,i)=>axis.add(new Option(s,i)))
    axis.onchange=()=>{const n=pair[0][1];preset(+axis.value*3+Math.max(0,Math.floor(pair[0][0]/4)%3));setNumber(0,n)}
    $('presets').append(axis)
  }
  v.presets.slice(0,v.axes?3:undefined).forEach(([name],i)=>{const btn=tag('button','',name);btn.onclick=()=>preset(i+(v.axes?+axis.value*3:0));$('presets').append(btn)})
  function step(delta){pair.forEach(p=>{if(numbered(p[0]))p[1]=(p[1]+delta+4)%4});draw()}
  $('prevPair').onclick=()=>step(-1);$('nextPair').onclick=()=>step(1)
  link.onchange=()=>{if(link.checked)setNumber(0,pair[0][1])}
  $('swapPair').onclick=()=>{pair.reverse();draw()}
  $('sideMode').onclick=()=>setMode(false);$('wipeMode').onclick=()=>setMode(true)
  split.oninput=()=>stage.style.setProperty('--split',split.value+'%')
  $('zoomIn').onclick=()=>zoom(scale*1.5);$('zoomOut').onclick=()=>zoom(scale/1.5)
  $('resetPair').onclick=()=>zoom(1)
  stage.onwheel=e=>{e.preventDefault();zoom(scale*(e.deltaY<0?1.15:1/1.15))}
  stage.ondblclick=()=>zoom(scale===1?2:1)
  stage.onpointerdown=e=>{
    stage.setPointerCapture(e.pointerId)
    drag={startX:e.clientX,startY:e.clientY,x,y,cut:overlay&&(scale===1||e.target.classList.contains('handle'))}
    stage.onpointermove(e)
  }
  stage.onpointermove=e=>{
    if(!drag)return
    if(drag.cut){split.value=100*(e.clientX-stage.getBoundingClientRect().left)/stage.clientWidth;split.oninput()}
    else{x=drag.x+e.clientX-drag.startX;y=drag.y+e.clientY-drag.startY;transform()}
  }
  stage.onlostpointercapture=()=>{drag=null}
  dialog.onkeydown=e=>{
    if(['INPUT','SELECT'].includes(e.target.tagName))return
    if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();step(e.key==='ArrowLeft'?-1:1)}
  }
  $('toGrid').onclick=()=>dialog.close()
  opener.onclick=()=>{dialog.showModal();transform()}
  for(const f of frames){
    const b=tag('button','btn','对比')
    b.onclick=()=>{opener.click();const j=v.sets.findIndex(s=>s[0]===f.group.id);preset(v.axes?Math.floor(j/4)+3*Math.floor(j%4/2):Math.floor(j/2));setNumber(0,+f.key.slice(-2)-1)}
    f.card.querySelector('footer').append(b)
  }
  const idx=v.sets.findIndex(([id])=>location.hash==='#shot-'+id)
  dialog.showModal();setMode(false);preset(v.axes&&idx>=0?Math.floor(idx/4)+3*Math.floor(idx%4/2):idx>=0&&idx<6?Math.floor(idx/2):(v.defaultPreset??0))
}
async function init(){
  const data=backup||await (await fetch('data')).json()
  state=data.state
  if(backup){
    try{state=JSON.parse(localStorage.getItem(backup.key))||state}catch{}
    showList()
  }
  groups=data.groups
  selected=new Set(state.keys)
  if(Object.hasOwn(filters,data.initialFilter))filter=data.initialFilter
  $('title').textContent=document.title=data.title+' · 选片 '+data.version
  for(const group of groups){
    const {id,title,pair,candidates}=group
    const section=group.section=tag('section'),link=group.link=tag('a','',id)
    section.id='shot-'+id
    link.href='#'+section.id
    $('links').append(link)
    section.append(tag('h2','',id+'　'+title))
    if(group.composition)section.append(tag('p','',group.composition))
    if(group.note)section.append(tag('p','assessment',group.note))
    const grid=tag('div','grid')
    if(!pair[0])grid.classList.add('noRef')
    const ref=tag('figure','ref')
    if(pair[0])ref.append(preview(pair[0],title+' 场景卡',()=>show(frames.findIndex(f=>f.group===group),'scene')),tag('footer','note','场景原图'))
    if(pair[0])grid.append(ref)
    for(const c of candidates){
      if(!c){grid.append(tag('div','empty','暂无原图'));continue}
      const i=frames.length,card=tag('figure'),footer=tag('footer'),button=tag('button','pick')
      button.onclick=()=>toggle(c.key)
      button.setAttribute('aria-label','选择 '+c.key)
      footer.append(tag('b','',c.key),button)
      if(c.optimized){
        const check=tag('button','btn','角色复核')
        check.onclick=()=>reviewIdentity(frames[i])
        footer.append(tag('span','note','洗图前后对照'),check)
      }
      card.append(preview(c.key,c.key,()=>show(i)),footer)
      if(c.note)card.append(tag('p','candidate-note',c.note))
      frames.push({...c,group,card,button})
      grid.append(card)
    }
    section.append(grid)
    if(group.structure){
      const mode={inspiration:'V9 灵感图',thinking:'V9 Thinking',edit:'MJ Edit'}[group.structure.mode]
      const badge=group.evidence==='reported'?'回传已核对':group.evidence==='unconfirmed'?'未回传预期模式 · 不计入对应对照':'等待核实'
      section.append(tag('p','note',mode+'　·　'+badge),tag('p','','结构核对　'+group.structure.anchors.join('　·　')))
    }
    if(group.promptZh){
      const notes=tag('details')
      notes.open=true
      notes.className='translations'
      const pair=tag('div')
      pair.append(tag('p','',group.promptZh),tag('p','',group.promptEn))
      notes.append(tag('summary','',group.evidence==='reported'?'中文译文 · MJ 实际回传':'中文译文 · 英文提示词'),pair)
      section.append(notes)
    }
    if(group.comparison?.length){
      const comparison=tag('details'),row=tag('div','grid')
      const label=tag('summary','note','展开对照 · '+group.previous+' 同场景原片')
      label.style.cursor='pointer'
      row.append(tag('p','note',group.previous+' · 仅供对照'))
      for(const key of group.comparison){
        const item=tag('figure')
        item.append(preview(key,group.previous+' '+id,()=>window.open(url(key),'_blank','noopener')))
        row.append(item)
      }
      comparison.append(label,row)
      section.append(comparison)
    }
    document.querySelector('main').append(section)
  }
  $('meta').textContent='WSMJ   /   '+data.version.toUpperCase()+'     ·     '+groups.length+' SCENES     /     '+frames.length+' FRAMES'
  for(const key of Object.keys(filters)){
    $(key).onclick=()=>{filter=key;render();scrollTo(0,0)}
  }
  $('resetFilter').onclick=$('all').onclick
  $('cast').onclick=()=>show(frames.findIndex(f=>visible(f)&&f.group.pair[1]),'person')
  if(frames.some(f=>f.group.style)){
    const style=tag('button','btn','风格参考')
    style.id='styleButton'
    style.onclick=()=>show(frames.findIndex(f=>visible(f)&&f.group.style),'style')
    $('cast').before(style)
    const ref=tag('button','','风格参考')
    ref.id='styleRef'
    ref.onclick=()=>show(active,'style')
    $('full').before(ref)
  }
  $('confirm').onclick=()=>save(true)
  $('along').onclick=()=>{showOriginal=$('sourceScene').hidden;updateViewer()}
  $('scene').onclick=()=>show(active,'scene')
  $('person').onclick=()=>show(active,'person')
  $('back').onclick=()=>show(active)
  $('close').onclick=()=>viewer.close()
  $('prev').onclick=()=>move(-1)
  $('next').onclick=()=>move(1)
  $('choose').onclick=()=>toggle(frames[active].key)
  $('wipe').oninput=e=>$('canvas').style.setProperty('--cut',100-e.target.value+'%')
  viewer.onkeydown=e=>{
    if(e.target===$('wipe'))return
    if(['ArrowLeft','ArrowRight',' '].includes(e.key))e.preventDefault()
    if(e.key==='ArrowLeft')move(-1)
    if(e.key==='ArrowRight')move(1)
    if(e.key===' '&&mode==='photo'&&!e.repeat)toggle(frames[active].key)
  }
  window.onbeforeunload=e=>{if(dirty||writing){e.preventDefault();e.returnValue=''}}
  render()
  if(data.versions)setupVersions(data.versions)
}
init().catch(()=>{$('msg').textContent='无法读取本地选片，请刷新'})
