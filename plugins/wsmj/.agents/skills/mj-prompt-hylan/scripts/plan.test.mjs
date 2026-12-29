import {test} from 'node:test'
import assert from 'node:assert/strict'
import {mkdtempSync,readFileSync,mkdirSync,rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {compile,archive} from './plan.mjs'
const defaults={defaultSpeed:'fast',defaultVersion:'9'}
test('Relax-only archives stay Relax even with explicit Fast',async()=>{
  const plan=await compile({project:'Lake',version:'v01',shots:[{id:'1',prompt:'Lake --fast'}]},defaults,{relaxOnly:true})
  assert.equal(plan.shots[0].args.speed,'relax')
  assert.match(plan.shots[0].preview,/ --relax$/)
  assert.deepEqual((await compile(plan,defaults,{relaxOnly:plan.relaxOnly})).shots,plan.shots)
})
const batch=(...prompts)=>compile({project:'测试',version:'v01',shots:prompts.map((prompt,i)=>({id:String(i+1),prompt}))},defaults,{relaxOnly:false})
test('V9, V7 and Niji are independent, no double version',async()=>{
  const {shots:[a,b,c]}=await batch('Lake --ar 16:9','Lake --v 7 --q 2','Lake --niji 7')
  assert.deepEqual(a.args,{prompt:'Lake',aspect:'16:9',version:'9',speed:'fast'})
  assert.equal(a.preview,'Lake --ar 16:9 --v 9')
  assert.equal(b.preview,'Lake --v 7 --q 2')
  assert.equal(c.preview,'Lake --niji 7')
})
test('image and style inputs stay separate',async()=>{
  const {shots:[a]}=await batch('https://example.org/a.png House --sref https://example.org/b.png --iw 1.2 --sw 80 --no letters, logos --relax')
  assert.deepEqual(a.args.image_prompts,['https://example.org/a.png'])
  assert.deepEqual(a.args.style_refs,['https://example.org/b.png'])
  assert.equal(a.args.negative,'letters, logos')
  assert.equal(a.args.image_weight,1.2)
  assert.equal(a.args.style_weight,80)
  assert.ok(a.explicitSpeed && a.args.speed==='relax')
})
test('reports unsupported parameter and version mismatch together',async()=>{
 await assert.rejects(batch('Lake house --ar 16:9 --v 9 --q 2 --thinking'),e=>e.message.includes('--thinking')&&e.message.includes('--q'))
})
for(const line of ['--ar 0:1','--s 1001','--v 9 --v 7','--sw 90','--iw 1','--v 9 --oref https://example.org/a.png','--v 7 --oref https://example.org/a.png --q 4','--v 8.2 --draft','--turbo','--tile x','--edit x','--hd','--repeat 4','--seed 1.2','--v 9 --niji 8','--ar 16:9 --aspect 16:9','--sref D:\\local.png','--q 2','--fast --relax','{A,B}','::2']){
 test('reject '+line,()=>assert.rejects(batch('House '+line)))
}
test('archive refuses overwrites, unsafe names and existing originals',async()=>{
 const root=mkdtempSync(join(tmpdir(),'wsmj-test-'))
 try{
  const plan=await batch('Lake --v 9')
  const file=archive(plan,root)
  assert.throws(()=>archive(plan,root),/EEXIST/)
  assert.deepEqual(JSON.parse(readFileSync(file,'utf8')),plan)
  mkdirSync(join(root,'outputs',plan.project,'v02'),{recursive:true})
  assert.throws(()=>archive({...plan,version:'v02'},root),/已有/)
  for(const id of ['../A','CON','A/B','01.'])await assert.rejects(compile({...plan,shots:[{id,prompt:'Lake'}]},defaults,{relaxOnly:false}))
  await assert.rejects(compile({...plan,shots:[...plan.shots,...plan.shots]},defaults,{relaxOnly:false}))
 }finally{rmSync(root,{recursive:true,force:true})}
})
