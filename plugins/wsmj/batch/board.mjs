import { readFileSync, writeFileSync, existsSync, readdirSync, renameSync, mkdirSync, realpathSync } from 'node:fs'
import { resolve, join, relative, isAbsolute } from 'node:path'
import { createHash, randomUUID } from 'node:crypto'
import { CANDIDATES_PER_TASK } from './queue.mjs'

const read=file=>JSON.parse(readFileSync(file,'utf8'))
const safe=s=>typeof s==='string' && /^[\p{L}\p{N}_-]{1,64}$/u.test(s)
function inside(root,file) {
  const rel=relative(realpathSync(root),realpathSync(file))
  if(isAbsolute(rel)||rel.startsWith('..')||!/\.(png|jpg|jpeg|webp)$/i.test(rel))throw Error('Unexpected image path')
  return resolve(file)
}
export function board(path, includeVersions=true) {
  const {project,version,shots,references,shared,reviewOnly}=read(path)
  if(!safe(project)||!/^v\d+$/.test(version)||!shots.every(s=>safe(s.id)))throw Error('Invalid plan')
  const root=resolve('outputs',project,version)
  const dir=join(root,'review')
  mkdirSync(dir,{recursive:true})
  const framing=join(dir,'face-framing.json')
  const crops=existsSync(framing)?read(framing):{}
  const notesPath=join(dir,'review-notes.json')
  const reviewNotes=existsSync(notesPath)?read(notesPath):{}
  const info=join(dir,'compare.json')
  const previous=existsSync(info)?read(info).previous:null
  if(previous && !/^v\d+$/.test(previous))throw Error('Invalid comparison version')
  const assets=new Map(), items=new Map()
  function register(key,file){
    assets.set(key,file)
    return key
  }
  const compareFile=join(dir,'versions.json')
  const versions=includeVersions && existsSync(compareFile)?read(compareFile):undefined
  const sourceVersions=new Map()
  if(versions?.modeSources){
    const baselines=new Map()
    for(const v of versions.modeSources){
      if(!/^v\d+$/.test(v)||v===version)throw Error('Invalid baseline')
      const plan=read(join('prompts',project,v+'.json'))
      if(plan.project!==project||plan.version!==v)throw Error('Invalid baseline project')
      for(const s of plan.shots){
        if(!safe(s.id)||baselines.has(s.id))throw Error('Invalid baseline shot')
        baselines.set(s.id,{...s,title:s.title.split(' · ')[0]+' · 普通 V9 · '+(s.args.profile?'顶奢风格-角色':'关闭个性化')})
        sourceVersions.set(s.id,v)
      }
    }
    const pairs=shots.flatMap(t=>{
      const s=baselines.get(t.id.replace(/-T$/,''))
      const {thinking,...rest}=t.args
      if(!s||!thinking||s.scene!==t.scene||s.character!==t.character||JSON.stringify(rest)!==JSON.stringify(s.args))
        throw Error('Unmatched Thinking pair')
      return [s,t]
    })
    if(new Set(pairs.map(s=>s.id)).size!==pairs.length)throw Error('Duplicate shot')
    shots.splice(0,shots.length,...pairs)
  }
  if(versions?.pairedVersion){
    const paired=versions.pairedVersion
    if(!/^v\d+$/.test(paired)||paired===version)throw Error('Invalid paired version')
    const other=read(join('prompts',project,paired+'.json'))
    if(other.project!==project||other.version!==paired||other.shots.length!==shots.length)throw Error('Invalid pair')
    const pairs=shots.flatMap((s,i)=>{
      const p=other.shots[i]
      const {profile,...rest}=p.args
      if(!profile||!safe(p.id)||p.id===s.id||p.scene!==s.scene||p.character!==s.character||
        JSON.stringify(rest)!==JSON.stringify(s.args))throw Error('Unmatched personalization pair')
      sourceVersions.set(p.id,paired)
      return [p,s]
    })
    if(new Set(pairs.map(s=>s.id)).size!==pairs.length)throw Error('Duplicate shot')
    shots.splice(0,shots.length,...pairs)
  }
  const taskGroups=shots.map(s=>{
    const pair=['scene','character'].map(role=>{
      if(s[role]===undefined)return null
      const ref=references.find(r=>r.id===s[role] && r.role===role)
      if(!safe(ref?.id))throw Error('Missing reference')
      return register('ref-'+ref.id,inside('references',ref.file))
    })
    const sourceVersion=sourceVersions.get(s.id)??version
    const log=join('logs',[project,sourceVersion,s.id].join('-')+'.jsonl')
    const events=existsSync(log)?readFileSync(log,'utf8').trim().split('\n').map(JSON.parse):[]
    const job=events.find(e=>e.status==='accepted')?.job_ids[0]
    const source=resolve('outputs',project,sourceVersion,s.id)
    const files=existsSync(source)?readdirSync(source,{recursive:true}).sort():[]
    // A curated review can include only the approved originals of a carried shot.
    // Keep original MJ indices for the image route, receipts and downstream picks.
    const indices=reviewOnly && s.reviewIndices!==undefined ? s.reviewIndices :
      Array.from({length:CANDIDATES_PER_TASK},(_,i)=>i)
    if(!Array.isArray(indices)||!indices.length||new Set(indices).size!==indices.length||
       indices.some(i=>!Number.isInteger(i)||i<0||i>=CANDIDATES_PER_TASK))throw Error('Invalid review indices')
    const candidates=indices.map(i=>{
      const key=s.id+'-'+String(i+1).padStart(2,'0')
      const file=job && files.find(f=>f.split(/[\\/]/).at(-1)===job+'-'+i+'.png')
      if(!file)return null
      const original=inside(resolve('outputs',project,sourceVersion),join(source,file))
      const inputs=[original,...pair.filter(Boolean).map(k=>assets.get(k))]
      const item={key,...(!pair[0]?{hasScene:false}:{}),shot:s.id,index:i,job,inputs,aspect:s.args.aspect,architecture:s.change,character:shared.person}
      items.set(key,item)
      register(key,original)
      const results=join(root,'optimized',key)
      const [latest,prior]=existsSync(results)?readdirSync(results).filter(n=>/^v\d+\.png$/.test(n)).sort((a,b)=>parseInt(b.slice(1))-parseInt(a.slice(1))):[]
      const optimized=latest?register('opt-'+key,inside(root,join(results,latest))):null
      const priorEdit=prior?register('prior-'+key,inside(root,join(results,prior))):null
      const faces={}
      if(optimized){
        for(const [id,name] of [[pair[1],pair[1]],[key,key],[priorEdit,key+'/'+prior],[optimized,key+'/'+latest]]){
          const box=crops[name]
          if(id&&Array.isArray(box)&&box.length===3&&box.every(n=>Number.isFinite(n)&&n>=0&&n<=1)&&box[2]>0)faces[id]=box
        }
      }
      return {key,optimized,priorEdit,faces,note:reviewNotes.candidates?.[key]}
    })
    const group={id:s.id,title:s.title||s.id,pair,candidates,composition:s.composition}
    if(reviewNotes.groups?.[s.id])group.note=reviewNotes.groups[s.id]
    if(s.structure||s.promptZh){
      const received=events.findLast(e=>e.status==='completed'&&e.effective)
      group.evidence=received?.modeEvidence
      group.promptZh=s.promptZh
      group.promptEn=(received?.effective??s.preview??s.prompt??'').replace(/mjref:[a-f0-9]{64}/g,'[reference]').replace(/https?:\/\/\S+/g,'[image]')
      group.structure=s.structure
    }
    if(s.styleCard||s.styleRef){
      const style=references.find(r=>r.id===(s.styleRef||s.styleCard)&&r.role==='style')
      if(!style||!safe(style.id))throw Error('Missing style card')
      group.style=register('ref-'+style.id,inside('references',style.file))
    }
    if(previous){
      const folder=resolve('outputs',project,previous,s.id)
      if(existsSync(folder)){
        const files=readdirSync(folder).filter(n=>/^[a-f0-9-]{36}-[0-3]\.png$/i.test(n)).sort()
        group.previous=previous
        group.comparison=files.map((n,i)=>register('prev-'+s.id+'-'+i,inside(folder,join(folder,n))))
      }
    }
    return group
  })
  // A review-only catalogue may present several text-only grids as one shot.
  // Selection keys and job receipts still identify each original task.
  const grouped=new Map()
  for(const [i,group] of taskGroups.entries()){
    const id=reviewOnly ? (shots[i].reviewGroup??group.id) : group.id
    if(!safe(id))throw Error('Invalid review group')
    if(id!==group.id&&(group.pair.some(Boolean)||group.style||group.comparison||group.structure||group.promptZh))
      throw Error('Only plain text grids can share a review group')
    const first=grouped.get(id)
    if(!first)grouped.set(id,{...group,id})
    else{
      if(id===group.id||shots.some(s=>s.id===id)||first.title!==group.title||first.composition!==group.composition)
        throw Error('Conflicting review groups')
      first.candidates.push(...group.candidates)
    }
  }
  const groups=[...grouped.values()]
  if(versions?.previous){
    if(!/^v\d+$/.test(versions.previous)||versions.previous===version)throw Error('Invalid previous version')
    const old=board(join('prompts',project,versions.previous+'.json'),false)
    for(const [key,item] of old.items)register('history-'+key,item.inputs[0])
  }
  const draft=join(dir,'draft.json')
  const state=()=>existsSync(draft)?read(draft):{rev:0,keys:[],confirmed:null}
  function save({rev,keys,confirm=false}){
    const prev=state()
    if(rev!==prev.rev)throw Error('conflict')
    if(!Array.isArray(keys)||new Set(keys).size!==keys.length||keys.some(k=>!items.has(k))||(confirm&&!keys.length))throw Error('invalid selection')
    const next={rev:rev+1,keys,confirmed:null}
    if(confirm){
      next.confirmed='selection-v'+String(next.rev).padStart(3,'0')+'.json'
      const data={project,version,at:new Date().toISOString(),items:keys.map(k=>items.get(k))}
      writeFileSync(join(dir,next.confirmed),JSON.stringify(data,null,2),{flag:'wx'})
    }
    const tmp=join(dir,randomUUID()+'.tmp')
    writeFileSync(tmp,JSON.stringify(next))
    renameSync(tmp,draft)
    return next
  }
  // Keep local likeness notes out of MJ prompts, public board data and immutable selections.
  const notes=new Map()
  function edit(item){
    if(item.hasScene===false)return {key:item.key,inputs:item.inputs,job:item.job,index:item.index,engine:'built-in image_gen',
      washMethod:'preserve',prompt:'Preserve IMAGE 1 framing, lighting and pose. Apply only the requested corrections.'+
        (item.inputs.length===2?' Use IMAGE 2 only for visible character details.':'')}
    const card=item.inputs[2]
    if(!card)return {key:item.key,inputs:item.inputs,job:item.job,index:item.index,engine:'built-in image_gen',washMethod:'architecture',
      prompt:'Use IMAGE 1 as the full photograph. Correct only visible architectural details against IMAGE 2. Keep the existing perspective, framing, lighting and materials. '+(item.architecture||'')}
    if(!notes.has(card))notes.set(card,identityNotes(project,card))
    const file=resolve('prompts',project,version+'-'+item.key+'-pose.json')
    return editSpec(item,notes.get(card),existsSync(file)?read(file):null)
  }
  return {dir,root,assets,items,state,save,edit,view:{title:shared.title||project,version,groups,versions,initialFilter:shared.initialFilter}}
}

function identityNotes(project,card){
  const dir=resolve('prompts',project)
  if(!existsSync(dir))return ''
  const hash=createHash('sha256').update(readFileSync(card)).digest('hex')
  const prefix='identity-'+hash+'-v'
  const latest=readdirSync(dir).filter(n=>n.startsWith(prefix)&&/^\d+\.txt$/.test(n.slice(prefix.length)))
    .sort((a,b)=>parseInt(b.slice(prefix.length))-parseInt(a.slice(prefix.length)))[0]
  return latest?readFileSync(join(dir,latest),'utf8').trim():''
}

// Pixel positions refer to the uncropped MJ original, never to the review thumbnails.
function poseNotes(item,p){
  if(!p)return 'Keep the crown, chin, nose tip, visible ear and hair outline at the same positions relative to the shoulder line. Keep the same fraction of frame height from crown to chin.'
  const png=readFileSync(item.inputs[0])
  const fail=()=>{throw Error('Check original frame and pose coordinates for '+item.key)}
  if(p.source!==item.job+'-'+item.index+'.png'||png.length<24||png.subarray(0,8).toString('hex')!=='89504e470d0a1a0a'||
    png.readUInt32BE(16)!==p.width||png.readUInt32BE(20)!==p.height||!p.width||!p.height||typeof p.angle!=='string'||!p.angle.trim())fail()
  const {width,height,crownY,chinY}=p
  const valid=(v,size)=>Number.isFinite(v)&&v>=0&&v<size
  const lines=[p.angle,'In the original '+width+' by '+height+' frame:']
  if(crownY!=null||chinY!=null){
    if(!valid(crownY,height)||!valid(chinY,height)||crownY>=chinY)fail()
    lines.push('Keep the crown at y='+crownY+' and chin at y='+chinY+', preserving '+((chinY-crownY)*100/height).toFixed(1)+' percent of frame height from crown to chin.')
  }else lines.push('Preserve the partial view and occlusion without inventing hidden landmarks.')
  for(const [field,label] of Object.entries({nose:'nose tip',ear:'ear center',bun:'bun center',shoulder:'shoulder'})){
    const pt=p[field]
    if(pt==null)continue
    if(!Array.isArray(pt)||pt.length!==2||!valid(pt[0],width)||!valid(pt[1],height))fail()
    lines.push('Keep the '+label+' at ('+pt.join(',')+').')
  }
  return lines.join(' ')
}

// The wash method is independent of the output revision and MJ model version.
export function editSpec(item,identity='',pose=null){
  return {key:item.key,inputs:item.inputs,job:item.job,index:item.index,engine:'built-in image_gen',
    washMethod:'V03',pose:pose||null,needsPoseReview:!pose,prompt:[
    'A minimal, precise photographic edit of IMAGE 1 in place. Keep the original '+item.aspect+' full frame at the same camera distance. Maintain the exact size, silhouette and position of the head, hair, ears, neck, shoulders and body. Preserve the original head angle, yaw, pitch, roll, gaze, expression, foreshortening and chin-to-shoulder spacing. No head enlargement or face lengthening. '+poseNotes(item,pose),
    'Within that existing facial footprint, faithfully portray the specific person from the clearest portrait in IMAGE 3. '+
      (identity||'Match the visible eye spacing, eyelids, brows, cheekbones, nose profile, lips, jawline and chin in that portrait.')+
      ' Fit these features to the exact viewing angle and light of IMAGE 1. Do not transfer the pose, scale, proportions or studio lighting of IMAGE 3. Keep small faces small and hidden features hidden. Preserve natural skin. No beauty retouching, smoothing, makeup change or sharpening. Use the following only for visible styling, clothing and accessories. '+(item.character||''),
    'Use IMAGE 2 only for the following limited location correction in the existing perspective. Preserve occlusions and cropping. Ignore conflicting camera, pose and lighting directions in the location notes. '+(pose?.scene||item.architecture||''),
    'Keep all other details in IMAGE 1, especially shoulder width, gesture, lens, depth of field, shadows, exposure, contrast, film grain, palette and optical softness. Return a single photograph without any markings or text.'
  ].join('\n\n')}
}
