import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, writeFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { verifyImage } from './cdn.mjs'
import { upload, prepareBatch, resolveHandle, recheck, clearAttachments } from './service.mjs'
import { attachments } from './attachments.mjs'
import { app, withReferences } from './app.mjs'
import { environment } from './config.mjs'

const url = 'https://cdn.midjourney.com/u/example/local.png'
const ok = {decoded:true,width:32,height:32}
const files = ['references/一.png','references/二.png']
function fixtures(t) {
  const base = mkdtempSync(join(tmpdir(),'wsmj-uploads-'))
  t.after(()=>rmSync(base,{recursive:true,force:true}))
  mkdirSync(join(base,'references'))
  for(const [i,name] of files.entries()) {
    const bytes = Buffer.from('89504e470d0a1a0a0000000000000000','hex')
    bytes[14] = i
    writeFileSync(join(base,name),bytes)
  }
  return base
}

test('only repeat the same CDN read, stop immediately on success or denial', async()=>{
  for(const [statuses,expected,waits] of [
    [[403,403,403,403],'cdn_403',[2000,5000,10000]],
    [[403,403,200],'ready',[2000,5000]], [[403,429],'unverified',[2000]],
    [[401],'blocked',[]], [['challenge'],'blocked',[]]
  ]) {
    const pauses=[], queue=[...statuses]
    const result=await verifyImage(url,async u=>{
      assert.equal(u,url)
      const s=queue.shift()
      return s==='challenge'?{status:403,blocked:true}:s===200?ok:{status:s}
    },{pause:async ms=>{pauses.push(ms)}})
    assert.equal(result.state,expected)
    assert.deepEqual(pauses,waits)
    assert.equal(queue.length,0)
  }
  await assert.rejects(verifyImage('https://example.org/a.png',()=>ok),/invalid_asset/)
})
test('restrict uploads to supported project files and validate the entire batch before sending',async t=>{
  const base=fixtures(t)
  for(const path of ['../secret.png','C:\\Windows\\file.png','references/image.txt','https://example.org/a.png']){
    assert.throws(()=>prepareBatch([path],base))
  }
  assert.throws(()=>prepareBatch([files[0],files[0]],base),/duplicate/)
  let calls=0
  await assert.rejects(upload([...files,'references/missing.png'],{ui:()=>calls++},{base}))
  assert.equal(calls,0)
})
test('two ordered uploads, reuse, exact reference mapping and no CDN URL in the preview',async t=>{
  const base=fixtures(t)
  let sends=0
  const page={read:()=>ok,async ui(op){
    if(op==='send'){sends++;return {dispatched:true,...ok}}
    if(op==='reference')return {url:url.replace('local','local'+sends)}
    return {ready:true,detached:true}
  }}
  const result=await upload(files,page,{base})
  assert.ok(result.complete)
  const reused=await upload(files,page,{base})
  assert.ok(reused.results.every(r=>r.reused))
  assert.equal(sends,2)
  const mock={name:'submit_imagine',handler:async args=>{
    assert.deepEqual(args.image_prompts,[url.replace('local','local1'),url.replace('local','local2')])
    return {prompt_sent:args.image_prompts.join(' ')}
  }}
  const actual=await withReferences(mock,h=>resolveHandle(h,base)).handler({image_prompts:result.image_prompts},{})
  assert.equal(actual.prompt_sent,result.image_prompts.join(' '))
  assert.throws(()=>resolveHandle('mjref:../bad',base))
})
test('stop after a blocked read and never auto-resend; explicit recheck reads only', async t=>{
  const base=fixtures(t)
  let sends=0
  const page={read:()=>({status:403,blocked:true}),async ui(op){
    if(op==='send')sends++
    return {ready:true,dispatched:true,url,...ok}
  }}
  const result=await upload(files,page,{base})
  assert.equal(result.complete,false)
  assert.equal(result.image_prompts,undefined)
  assert.equal(result.results[0].state,'blocked')
  assert.equal((await upload(files,page,{base})).results[0].review_required,true)
  assert.equal((await recheck([files[0]],{read:()=>ok},{base})).complete,true)
  assert.equal(sends,1)
})
test('a pre-existing draft is left alone and a lost upload response cannot cause a resubmission',async t=>{
  const base=fixtures(t)
  const actions=[]
  const blocked=await upload(files,{ui:async op=>{actions.push(op);return {error:'authentication_required'}}},{base})
  assert.equal(blocked.results[0].state,'not_sent')
  const page={ui:async op=>{actions.push(op);if(op==='send')throw Error('timeout');return {ready:true}}}
  await upload(files,page,{base})
  await upload(files,page,{base})
  assert.deepEqual(actions,['open','open','send'])
})
test('clear only loaded image controls in a blank composer, in reverse order',async()=>{
  const prompt={isConnected:true,value:'draft'}
  const clicks=[]
  const groups=[1,2].map(i=>({querySelector:s=>s==='img'?{src:url+i,naturalWidth:32}:
    s==='button[aria-label="Remove Image '+i+'"]'?{click(){clicks.push(i);groups.pop()}}:null}))
  const dialog={isConnected:true,querySelectorAll:()=>groups,querySelector:()=>null}
  const document={title:'',querySelector:s=>s.startsWith('textarea')?prompt:s.startsWith('[role=')?dialog:null}
  const run=Function('document','location','return ('+attachments.toString()+')')(document,{origin:'https://www.midjourney.com'})
  assert.equal((await run('clear')).error,'composer_not_empty_or_missing')
  assert.deepEqual(clicks,[])
  prompt.value=''
  assert.deepEqual(await run('clear'),{detached:2,remaining:0})
  assert.deepEqual(clicks,[2,1])
  assert.equal((await run('clear')).detached,0)
})
test('clear shares upload lock and batch verifies the panel again before sending',async t=>{
  const base=fixtures(t)
  let stale=true
  const actions=[]
  const page={read:()=>ok,async ui(op){
    actions.push(op)
    if(op==='open'&&stale)return {error:'existing_attachments'}
    if(op==='clear'){
      await assert.rejects(clearAttachments(page,{base}),/already_running/)
      stale=false
      return {detached:1,remaining:0}
    }
    return {ready:true,dispatched:true,detached:true,url,...ok}
  }}
  assert.ok((await upload([files[0]],page,{base,clearExisting:true})).complete)
  assert.deepEqual(actions.slice(-5),['clear','open','send','reference','remove'])
  assert.ok(app.find('clear_attachments').requireConfirm)
})
test('production policy admits only confirmed generation and excludes destructive tools', async()=>{
  const env={...environment,MIDJOURNEY_AUDIT_LOG:''}
  const paid=['imagine','submit_imagine','submit_architecture']
  for(const tool of app.definition.tools){
    assert.notEqual(tool.risk,'destructive',tool.name)
    assert.equal(Boolean(tool.spends),paid.includes(tool.name),tool.name)
  }
  for(const name of paid)assert.ok(app.find(name).requireConfirm,name)
  for(const surface of ['cli','mcp']){
    const args={prompt:'Snow over a lake'}
    const tool=app.find('submit_imagine')
    app.preflight(tool,{...args,confirm:true},{surface,env})
    await assert.rejects(app.invoke(tool.name,args,{surface,env}),/confirm/)
  }
})
test('MCP read-only and separate confirmations for upload and generation',async()=>{
  assert.ok(!app.tools({MIDJOURNEY_READ_ONLY:'1'}).some(t=>t.name==='upload_images'))
  for(const name of ['upload_images','imagine','submit_imagine'])assert.ok(app.find(name).requireConfirm)
  await assert.rejects(app.invoke('upload_images',{files},{surface:'cli',env:{}}),/confirm/)
})
