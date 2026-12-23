import {test} from 'node:test'
import assert from 'node:assert/strict'
import {mkdirSync,readFileSync,writeFileSync,mkdtempSync,rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join,resolve} from 'node:path'
import {spawnSync} from 'node:child_process'
import {createHash} from 'node:crypto'
import {app} from '../upload/app.mjs'
import {architecturePrompt,sendArchitecture} from '../upload/architecture.mjs'
import {referencePairs,checkInputs} from '../batch/input.mjs'
import {compile} from '../.agents/skills/mj-prompt-hylan/scripts/plan.mjs'
const ref='mjref:'+'b'.repeat(64),second='mjref:'+'c'.repeat(64)
const core={version:'9',aspect:'3:4',speed:'fast',prompt:'One circular roof',raw:true}
const fake=h=>'https://preview.invalid/'+h[6]+'.png'
const file=JSON.parse(readFileSync(new URL('brief.example.json',import.meta.url),'utf8'))
test('registered tools, separate spend gate and read-only policy',async()=>{
  const t=app.find('submit_architecture')
  assert.ok(t.requireConfirm&&t.spends&&!t.idempotent)
  assert.equal(app.tools({}).some(t=>t.name==='compose_architecture'),false)
  assert.ok(!app.tools({MIDJOURNEY_READ_ONLY:'1'}).some(t=>t.name==='submit_architecture'))
  await assert.rejects(app.invoke('submit_architecture',{...core,edit_refs:[ref]},{surface:'cli',env:{}}),/confirm/)
})
test('modes serialize as separate verified slots, no private URLs in preview',()=>{
  for(const thinking of [true,false]){
    const p=architecturePrompt({...core,image_prompts:[ref,second],image_weight:2,thinking},fake)
    assert.ok(p.command.startsWith(fake(ref)+' '+fake(second)+' One'))
    assert.equal(p.command.includes('--thinking'),thinking)
    assert.match(p.preview,/--iw 2 --v 9 --raw/)
    assert.doesNotMatch(p.preview,/http|--edit/)
  }
  const edit=architecturePrompt({...core,edit_refs:[ref,second]},fake)
  assert.ok(edit.preview.startsWith('[Edit with prompt: '+ref+' '+second+']'))
  assert.doesNotMatch(edit.command,/--edit|mjref:|http/)
  assert.ok(edit.command.endsWith('--fast'))
})
test('no paid execution for unsupported combinations, ambiguous options or prompt injection',()=>{
  for(const bad of [{thinking:true},{image_weight:1},{image_prompts:[ref]},{edit_refs:[]},
    {edit_refs:[ref,ref]},{edit_refs:[ref,second,ref,second,ref]},{edit_refs:['https://preview.invalid/a.jpg']},
    {version:'8.2'},{speed:'turbo'},{prompt:'a --repeat 5'},{prompt:'{a,b}'},{negative:'logo --ar 1:2'},
    {profile:'x --repeat 2'},{aspect:'0:2'},{style_refs:[ref]},{repeat:2},{seed:1.3}]){
    assert.throws(()=>architecturePrompt({...core,edit_refs:[ref],...bad},fake))
  }
  assert.throws(()=>architecturePrompt(core,fake))
  assert.throws(()=>architecturePrompt({...core,edit_refs:[ref]},()=>{throw Error('blocked')}),/blocked/)
})
test('preflight requires anchors, correct roles, translated prompts and supported mode',async()=>{
  const brief=structuredClone(file)
  for(const s of brief.shots)s.options={[s.structure.mode==='edit'?'edit_refs':'image_prompts']:[ref]}
  const preview=()=>compile(brief,{defaultSpeed:'fast',defaultVersion:'9'},{localPreview:true})
  assert.throws(()=>referencePairs(file),/excluded/)
  const p=await preview()
  for(const s of p.shots){
    checkInputs(s,[ref])
    assert.throws(()=>checkInputs(s,[second]))
    assert.doesNotMatch(s.preview,/https:/)
  }
  const first=brief.shots[0]
  first.promptZh=''
  await assert.rejects(preview(),/译文/)
  first.promptZh='测试'
  first.structure.mode='edit'
  await assert.rejects(preview(),/mode/)
  first.structure.anchors=[]
  await assert.rejects(preview(),/结构/)
})
test('prepare and review full MJ candidates with bilingual notes without network',()=>{
  const root=mkdtempSync(join(tmpdir(),'WsMJ-archived-'))
  const run=(script,...args)=>spawnSync(process.execPath,[resolve('batch',script),...args],{cwd:root,encoding:'utf8',windowsHide:true})
  try{
    const brief=structuredClone(file)
    brief.version='v02'
    brief.references[0].upload=true
    const bytes=Buffer.concat([Buffer.from('89504e470d0a1a0a','hex'),Buffer.from('mock image')])
    const key=createHash('sha256').update(bytes).digest('hex')
    mkdirSync(join(root,'references/CourtStudy/v01'),{recursive:true})
    writeFileSync(join(root,brief.references[0].file),bytes)
    writeFileSync(join(root,'request.json'),JSON.stringify(brief))
    mkdirSync(join(root,'.local/mj-uploads'),{recursive:true})
    const receipt=join(root,'.local/mj-uploads',key+'.json')
    writeFileSync(receipt,JSON.stringify({state:'blocked'}))
    assert.notEqual(run('prepare.mjs','request.json','--archive').status,0)
    writeFileSync(receipt,JSON.stringify({state:'ready',url:'https://cdn.midjourney.com/u/test/scene.png'}))
    const prep=run('prepare.mjs','request.json','--archive')
    assert.equal(prep.status,0,prep.stderr)
    const plan='prompts/CourtStudy/v02.json'
    const saved=JSON.parse(readFileSync(join(root,plan)))
    assert.equal(saved.shots[2].args.edit_refs.length,1)
    assert.equal(saved.shots[1].args.thinking,true)
    mkdirSync(join(root,'logs'))
    mkdirSync(join(root,'outputs/CourtStudy/v02/C'),{recursive:true})
    writeFileSync(join(root,'logs/CourtStudy-v02-C.jsonl'),JSON.stringify({status:'accepted',job_ids:['test']}))
    writeFileSync(join(root,'outputs/CourtStudy/v02/C/test-0.png'),bytes)
    const result=run('offline.mjs',plan)
    assert.equal(result.status,0,result.stderr)
    const dir=join(root,'outputs/CourtStudy/v02/review')
    assert.ok(readFileSync(join(dir,'离线选片.html'),'utf8').includes(brief.shots[0].promptZh))
    assert.match(readFileSync(join(dir,'离线选片.html'),'utf8'),/test-0.png/)
  }finally{rmSync(root,{recursive:true,force:true})}
})

test('real transport builder issues one no-retry POST per job, redacts outputs and leaves unknown submissions unresolved',async()=>{
  const writes=[]
  const client={config:{refreshView:false},userId:async()=>'test',
    request:async(_,request)=>{writes.push(request);return {job_id:'00000000-0000-0000-0000-000000000000'}}}
  const args={...core,image_prompts:[ref,second],private:true}
  const r=await sendArchitecture(args,{client},fake)
  assert.equal(r.job_ids.length,1)
  assert.ok(!JSON.stringify(r).includes('https:'))
  assert.equal(writes.length,1)
  assert.ok(writes[0].noRetry)
  assert.equal(writes[0].method,'POST')
  assert.equal(writes[0].body.f.private,true)
  assert.ok(writes[0].body.prompt.startsWith(fake(ref)+' '+fake(second)+' One'))
  client.request=async(_,request)=>{writes.push(request);throw Error('timeout '+fake(ref))}
  await assert.rejects(sendArchitecture({...core,image_prompts:[ref],thinking:true},{client},fake),/timeout \[asset\]/)
  assert.equal(writes.length,2)
  assert.ok(writes[1].body.prompt.endsWith('--thinking'))
})

import {submitEdit} from '../upload/edit-ui.mjs'
test('Edit uses UI attachments once and correlates only new jobs even for repeated prompts',async()=>{
  let clicks=0,reads=0
  const client={config:{origin:'https://www.midjourney.com',autoLaunch:false,cdpUrl:'http://127.0.0.1:9222'},
    transport:{evaluateInPage:async script=>{assert.ok(script.includes('Edit Image'));clicks++;return {clicked:true}}}}
  const history=async()=>({jobs:[{id:'old',prompt:'same'},...++reads<3?[]:[{id:'new',prompt:'same --edit'}]]})
  const options={history,wait:async()=>{}}
  const send=()=>submitEdit(client,[fake(ref)],'same --fast','same',undefined,options)
  assert.deepEqual((await send()).jobIds,['new'])
  assert.equal(clicks,1)
  await assert.rejects(send(),/No matching job/)
  assert.equal(clicks,2)
  client.transport.evaluateInPage=async()=>{throw Error('unrelated_attachments')}
  await assert.rejects(send(),/unrelated_attachments/)
})


import {evidence} from '../upload/architecture.mjs'
test('job evidence distinguishes text-only fallback from native Edit and V9 Thinking',()=>{
  const edit={args:{edit_refs:[ref]},structure:{mode:'edit'}}
  const think={args:{image_prompts:[ref]},structure:{mode:'thinking'}}
  assert.equal(evidence(edit,'test --v 9.0','v9_diffusion'),'unconfirmed')
  assert.equal(evidence(edit,'test --edit [asset] --v 8.2','v8-2_edit_diffusion'),'reported')
  assert.equal(evidence(think,'[asset] test --v 9.0 --thinking 1'),'reported')
  assert.equal(evidence(think,'[asset] test --v 9.0 --thinking 0'),'unconfirmed')
  assert.equal(evidence(think,'test --v 9.0 --thinking 1'),'unconfirmed')
})
