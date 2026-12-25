import {test} from 'node:test'
import assert from 'node:assert/strict'
import {mkdtempSync,writeFileSync,readFileSync,mkdirSync,rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join,resolve} from 'node:path'
import {schedule,fastRejected} from './queue.mjs'
import {board,editSpec} from './board.mjs'
import {checkInputs,checkPair,referencePairs,checkComparison} from './input.mjs'
import {createHash} from 'node:crypto'
import {spawnSync} from 'node:child_process'
import {fileURLToPath} from 'node:url'

test('B workflow uses scene and character in order, keeps style local and restores the correct inputs at edit time',()=>{
  const old=process.cwd(),tmp=mkdtempSync(join(tmpdir(),'wsmj-workflow-'))
  const cli=name=>fileURLToPath(new URL(name,import.meta.url))
  const run=(name,...args)=>{
    const res=spawnSync(process.execPath,[cli(name),...args],{cwd:tmp,encoding:'utf8',windowsHide:true})
    assert.equal(res.status,0,res.stderr)
    return res.stdout
  }
  try{
    process.chdir(tmp)
    const brief=cli('legacy-b.example.json')
    const {references}=JSON.parse(readFileSync(brief,'utf8'))
    mkdirSync('references/NewCampaign/v01',{recursive:true})
    mkdirSync('.local/mj-uploads',{recursive:true})
    for(const card of references){
      const bytes=Buffer.concat([Buffer.from('89504e470d0a1a0a','hex'),Buffer.from('test-'+card.role)])
      writeFileSync(card.file,bytes)
      const key=createHash('sha256').update(bytes).digest('hex')
      writeFileSync('.local/mj-uploads/'+key+'.json',JSON.stringify({state:'ready',url:'https://cdn.midjourney.com/u/test/'+card.role+'.png'}))
    }
    const refs=referencePairs(JSON.parse(readFileSync(brief)))
    assert.deepEqual([...refs.uploads.values()],[references[1].file,references[0].file])
    refs.verify()
    run('prepare.mjs',brief,'--archive')
    const plan='prompts/NewCampaign/v01.json'
    const archived=JSON.parse(readFileSync(plan,'utf8'))
    assert.equal(archived.mjInput,'scene-character')
    const shot=archived.shots[0]
    checkPair(shot.args,refs.pairs.get('S01'))
    assert.equal(shot.args.image_weight,0.85)
    assert.equal(archived.references.find(r=>r.role==='style').ref,undefined)
    assert.equal(shot.preview.match(/mjref:/g).length,2)
    assert.doesNotMatch(shot.preview,/https?:|--(?:sref|oref|sw|ow)\b|references\//)
    assert.equal(shot.args.version,'9')
    assert.equal(shot.args.speed,'fast')
    mkdirSync('logs')
    mkdirSync(shot.output,{recursive:true})
    writeFileSync('logs/NewCampaign-v01-S01.jsonl',JSON.stringify({status:'accepted',job_ids:['abc']}))
    const photo=resolve(shot.output,'abc-1.png')
    writeFileSync(photo,'original')
    const b=board(plan)
    assert.equal(b.view.groups[0].style,'ref-light')
    b.save({rev:0,keys:['S01-02'],confirm:true})
    const [task]=JSON.parse(run('picks.mjs',plan))
    assert.deepEqual(task.inputs,[photo,resolve(references[1].file),resolve(references[0].file)])
    assert.equal(task.washMethod,'V03')
    assert.equal(task.needsPoseReview,true)
    assert.match(task.prompt,/^A minimal, precise photographic edit of IMAGE 1/)
    assert.match(task.prompt,/No head enlargement/)
    assert.ok(task.prompt.indexOf('chin-to-shoulder')<task.prompt.indexOf('IMAGE 3'))
    assert.match(task.prompt,/original head angle/)
    assert.match(task.prompt,/No beauty retouching/)
    assert.match(task.prompt,/Keep small faces small/)
    assert.match(task.prompt,/Do not transfer the pose, scale, proportions or studio lighting of IMAGE 3/)
    assert.match(task.prompt,/Use IMAGE 2 only for the following limited location correction/)
    assert.doesNotMatch(task.prompt,/RIGHT of IMAGE 3|neutral rose lips/)
    const digest=createHash('sha256').update(readFileSync(task.inputs[2])).digest('hex')
    const profile='prompts/NewCampaign/identity-'+digest
    writeFileSync(profile+'-v02.txt','Old profile')
    writeFileSync(profile+'-v10.txt','Current card details')
    const [revised]=JSON.parse(run('picks.mjs',plan))
    assert.match(revised.prompt,/Current card details/)
    assert.doesNotMatch(revised.prompt,/Old profile/)
    assert.deepEqual(revised.inputs,task.inputs)
    const result=join(b.root,'optimized',task.key)
    mkdirSync(result,{recursive:true})
    for(const name of ['v01.png','v02.png','v10.png'])writeFileSync(join(result,name),name)
    writeFileSync(join(b.dir,'face-framing.json'),JSON.stringify({
      'S01-02':[0.5,0.3,0.2],'S01-02/v10.png':[0.4,0.3,0.2],'ref-cast':[0.7,0.4,0.4],'S01-02/v02.png':[0,0,0]
    }))
    const review=board(plan),c=review.view.groups[0].candidates[1]
    assert.equal(review.assets.get(c.optimized),join(result,'v10.png'))
    assert.equal(review.assets.get(c.priorEdit),join(result,'v02.png'))
    assert.deepEqual(c.faces[c.optimized],[0.4,0.3,0.2])
    assert.deepEqual(c.faces['ref-cast'],[0.7,0.4,0.4])
    assert.equal(c.faces[c.priorEdit],undefined)
    assert.deepEqual(JSON.parse(run('picks.mjs',plan))[0],revised)
    run('offline.mjs',plan)
    const page=readFileSync(join(b.dir,'离线选片.html'),'utf8')
    assert.match(page,/角色复核/)
    assert.ok(page.includes('id="list"'))
    assert.ok(page.includes("value='洗图 '+backup.key"))
    assert.match(page,/prior-S01-02/)
    assert.doesNotMatch(page,/Current card details/)
    writeFileSync(task.inputs[2],'different character card')
    assert.equal(JSON.parse(run('picks.mjs',plan))[0].prompt,task.prompt)
  }finally{process.chdir(old);rmSync(tmp,{recursive:true,force:true})}
})

test('V03 uses original pixel coordinates per candidate, including partial views',()=>{
  const tmp=mkdtempSync(join(tmpdir(),'wsmj-pose-'))
  try{
    const file=join(tmp,'abc-1.png')
    const png=Buffer.alloc(24)
    png.write('89504e470d0a1a0a',0,'hex')
    png.writeUInt32BE(928,16)
    png.writeUInt32BE(1232,20)
    writeFileSync(file,png)
    const item={job:'abc',index:1,inputs:[file,'scene','cast'],aspect:'3:4',architecture:'unused location'}
    const pose={source:'abc-1.png',width:928,height:1232,crownY:324,chinY:482,nose:[444,438],ear:[535,380],bun:[588,396],angle:'Keep left profile.',scene:'Keep the railing.'}
    const task=editSpec(item,'Card portrait.',pose)
    assert.equal(task.needsPoseReview,false)
    assert.match(task.prompt,/left profile.*y=324.*y=482.*12\.8 percent.*\(444,438\).*\(535,380\).*\(588,396\)/)
    assert.match(task.prompt,/Keep the railing/)
    assert.doesNotMatch(task.prompt,/unused location/)
    assert.deepEqual(task.inputs,item.inputs)
    for(const bad of [{source:'abc-2.png'},{height:1445},{nose:[928,99]},{ear:[0,-1]},{chinY:320},{crownY:null}]){
      assert.throws(()=>editSpec(item,'',{...pose,...bad}),/coordinates/)
    }
    const hidden=editSpec(item,'',{source:'abc-1.png',width:928,height:1232,angle:'Only the back of the head is visible.'})
    assert.doesNotMatch(hidden.prompt,/\d+ percent|nose tip at|ear center at/)
  }finally{rmSync(tmp,{recursive:true,force:true})}
})

test('B blocks a missing pair, wrong order, third image, old style receipts and embedded media',()=>{
  const pair=['scene','cast']
  const base={prompt:'low side light',image_prompts:pair,image_weight:0.85}
  assert.doesNotThrow(()=>checkPair(base,pair))
  for(const bad of [undefined,[],['cast','scene'],['style','cast'],[...pair,'style']]){
    assert.throws(()=>checkPair({...base,image_prompts:bad},pair),/scene then character/)
  }
  for(const key of ['style_refs','style_weight','omni_refs','omni_weight','moodboard']){
    assert.throws(()=>checkPair({...base,[key]:1},pair),/words only/)
  }
  for(const prompt of ['mjref:old','https://example.com/reference.png','photo --sref 123']){
    assert.throws(()=>checkPair({...base,prompt},pair),/words only/)
  }
  assert.throws(()=>checkComparison({mjInput:'scene-character',shots:[]},new Map()),/comparison plan/)
})

test('ten grids fill five slots and overlap early downloads without resubmitting',async()=>{
  const ready=Array.from({length:10},(_,i)=>i)
  const sent=[],got=[],samples=[]
  await schedule({ready,pending:[],pause:async()=>{},start:i=>sent.push(i),wait:i=>({id:i}),
    sample:jobs=>samples.push(jobs.length),download:(i,r)=>{
      if(!got.length)assert.ok(sent.length<10)
      assert.equal(i,r.id)
      got.push(i)
    }})
  assert.deepEqual(samples,[5,5,5,5,5,5])
  assert.equal(new Set(sent).size,10)
  assert.deepEqual(got,sent)
})
test('bounded lanes drain on completion and never share a busy stream',async()=>{
  const busy=new Set(),got=[],expected=Array.from({length:10},(_,i)=>i)
  let peak=0
  await schedule({ready:[],pending:[...expected],wait:i=>i,download:async(i,r,lane)=>{
    assert.equal(r,i)
    assert(!busy.has(lane))
    busy.add(lane)
    peak=Math.max(peak,busy.size)
    await new Promise(resolve=>setImmediate(resolve))
    busy.delete(lane)
    got.push(i)
  }})
  assert.equal(peak,2)
  assert.equal(busy.size,0)
  assert.deepEqual(got.sort((a,b)=>a-b),expected)
})
test('stop on download failure and settle active downloads before closing',async()=>{
  const seen=[]
  let closed=false
  await assert.rejects(schedule({ready:[],pending:[1,2,3,4],wait:i=>i,download:async i=>{
    seen.push(i)
    await new Promise(resolve=>setImmediate(resolve))
    if(i===1)throw Error('access denied')
    closed=true
  }}),/access denied/)
  assert.equal(closed,true)
  assert.deepEqual(seen,[1,2])
})
test('a failed transfer prevents starting more submissions on the next cycle',async()=>{
  const sent=[]
  await assert.rejects(schedule({ready:[1,2,3,4],pending:[],slots:1,wait:i=>i,
    start:i=>sent.push(i),sample:()=>new Promise(resolve=>setImmediate(resolve)),
    download:async()=>{throw Error('transfer stopped')}
  }),/transfer stopped/)
  assert(!sent.includes(3))
})
test('resume never calls start for accepted items and stops on unknown submission',async()=>{
  const started=[]
  await assert.rejects(schedule({pending:['a'],ready:['b','c'],start:i=>{started.push(i);throw Error('timeout')}}),/timeout/)
  assert.deepEqual(started,['b'])
  const got=[]
  await schedule({pending:['a'],ready:[],wait:()=>({}),download:x=>got.push(x)})
  assert.deepEqual(got,['a'])
})
test('quota fallback needs explicit exhaustion and rejection',()=>{
  for(const m of ['402','429','out of fast hours','job not created','timeout: out of fast hours, no job created','403: no fast hours left, no job created']){
    assert.equal(fastRejected(Error(m)),false)
  }
  assert.equal(fastRejected(Error('Out of Fast hours. No job was created.')),true)
})
test('draft, confirmation, two picks, reference order, conflict and next revision',()=>{
  const old=process.cwd(),tmp=mkdtempSync(join(tmpdir(),'wsmj-'))
  try{
    process.chdir(tmp)
    mkdirSync('references')
    mkdirSync('logs')
    const out='outputs/Test/v01/S02'
    mkdirSync(out,{recursive:true})
    const references=['scene','character'].map(id=>({id,role:id,file:'references/'+id+'.png'}))
    for(const r of references)writeFileSync(r.file,'sample')
    const shot={id:'S02',scene:'scene',character:'character',args:{aspect:'3:4'},change:'entrance'}
    writeFileSync('plan.json',JSON.stringify({project:'Test',version:'v01',shared:{},shots:[shot],references}))
    writeFileSync('logs/Test-v01-S02.jsonl',JSON.stringify({status:'accepted',job_ids:['abc']}))
    for(const i of [0,2])writeFileSync(join(out,'abc-'+i+'.png'),'sample')
    const b=board('plan.json')
    assert.equal(b.view.groups[0].candidates[1],null)
    const keys=['S02-01','S02-03']
    b.save({rev:0,keys})
    assert.throws(()=>b.save({rev:0,keys}),/conflict/)
    assert.throws(()=>b.save({rev:1,keys:['S02-02']}),/invalid/)
    const state=board('plan.json').save({rev:1,keys,confirm:true})
    const {items}=JSON.parse(readFileSync(join(b.dir,state.confirmed)))
    assert.deepEqual(editSpec(items[1]).inputs,[resolve(out,'abc-2.png'),...references.map(r=>resolve(r.file))])
    assert.equal(b.save({rev:2,keys:[]}).confirmed,null)
    assert.equal(items.length,2)
  }finally{process.chdir(old);rmSync(tmp,{recursive:true,force:true})}
})

test('MJ uses only the front crop and rejects the original multi-view sheet',()=>{
  const base=mkdtempSync(join(tmpdir(),'wsmj-front-'))
  try{
    mkdirSync(join(base,'references'))
    const hero={id:'hero',role:'character',file:'references/sheet.png',upload:true,multiView:true}
    const scene={id:'scene',role:'scene',file:'references/scene.png',upload:true}
    const front='references/front.png'
    for(const file of [hero.file,scene.file,front]){
      writeFileSync(join(base,file),Buffer.concat([Buffer.from('89504e470d0a1a0a','hex'),Buffer.from(file)]))
    }
    const get=()=>referencePairs({references:[scene,hero],shots:[{id:'S01',scene:'scene',character:'hero'}]},base)
    assert.throws(get,/Missing front/)
    hero.mjFrontFile=front
    assert.deepEqual([...get().uploads.values()],[scene.file,front])
    hero.mjCropFile=front
    delete hero.mjFrontFile
    assert.deepEqual([...get().uploads.values()],[scene.file,front])
    assert.equal(hero.file,'references/sheet.png')
    writeFileSync(join(base,front),readFileSync(join(base,hero.file)))
    assert.throws(get,/Full character sheet/)
  }finally{rmSync(base,{recursive:true,force:true})}
})

test('mixed V9 batch keeps authorized style separate through archive, review and edits',()=>{
  const old=process.cwd(),tmp=mkdtempSync(join(tmpdir(),'mj-mixed-'))
  try{
    process.chdir(tmp)
    for(const dir of ['references','.local/mj-uploads','logs'])mkdirSync(dir,{recursive:true})
    const references=['scene','character','style'].map(role=>{
      const file='references/'+role+'.png'
      const bytes=Buffer.concat([Buffer.from('89504e470d0a1a0a','hex'),Buffer.from(role)])
      writeFileSync(file,bytes)
      const key=createHash('sha256').update(bytes).digest('hex')
      writeFileSync('.local/mj-uploads/'+key+'.json',JSON.stringify({state:'ready',url:'https://cdn.midjourney.com/u/test/'+role+'.png'}))
      return {id:role,role,file,upload:true}
    })
    const shots=[{},{scene:'scene'},{character:'character'},{styleRef:'style'},
      {scene:'scene',character:'character',styleRef:'style'}].map((fields,i)=>({
        id:'S'+i,prompt:'A boat at dusk --v 9'+(fields.styleRef?' --sw 75':''),...fields}))
    assert.throws(()=>referencePairs({references,shots:[{id:'local',styleCard:'style'},shots[3]]}),/duplicates/)
    assert.throws(()=>referencePairs({references,shots:[{...shots[3],styleCard:'style'}]}),/Invalid style/)
    const brief={project:'Mixed',version:'v01',references,shots}
    for(const value of [false,undefined]){
      references[2].upload=value
      assert.throws(()=>referencePairs(brief),/excluded style/)
    }
    references[2].upload=true
    writeFileSync('mixed.json',JSON.stringify(brief))
    const result=spawnSync(process.execPath,[fileURLToPath(new URL('prepare.mjs',import.meta.url)),'mixed.json','--archive'],{encoding:'utf8',windowsHide:true})
    assert.equal(result.status,0,result.stderr)
    const path='prompts/Mixed/v01.json',plan=JSON.parse(readFileSync(path))
    const {pairs}=referencePairs(plan)
    for(const s of plan.shots){
      checkInputs(s,pairs.get(s.id))
      assert.throws(()=>checkInputs({...s,args:{...s.args,style_refs:['unapproved']}},pairs.get(s.id)))
      assert.equal(s.args.image_prompts?.length??0,Number(!!s.scene)+Number(!!s.character))
      assert.equal(s.args.style_refs?.length??0,Number(!!s.styleRef))
      if(s.styleRef)assert.match(s.preview,/--sref mjref:/)
      mkdirSync(s.output,{recursive:true})
      writeFileSync(join(s.output,'job-0.png'),'original')
      writeFileSync('logs/Mixed-v01-'+s.id+'.jsonl',JSON.stringify({status:'accepted',job_ids:['job']}))
    }
    const b=board(path)
    assert.deepEqual(b.view.groups[2].pair,[null,'ref-character'])
    assert.equal(b.view.groups[3].style,'ref-style')
    for(const [i,n] of [1,2,2,1,3].entries()){
      const task=b.edit(b.items.get('S'+i+'-01'))
      assert.equal(task.inputs.length,n)
      assert.ok(!task.inputs.includes(resolve(references[2].file)))
    }
  }finally{process.chdir(old);rmSync(tmp,{recursive:true,force:true})}
})
