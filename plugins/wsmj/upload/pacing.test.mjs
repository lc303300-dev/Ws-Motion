import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdtempSync,rmSync,writeFileSync} from 'node:fs'
import {join} from 'node:path'
import {tmpdir} from 'node:os'
import {makePacer,SUBMIT_MS,IMAGE_MS,singlePrompt} from './pacing.mjs'

test('different callers share cooldowns, including after failure, and cannot overlap',async()=>{
  const root=mkdtempSync(join(tmpdir(),'wsmj-pace-'))
  try{
    let t=1000
    const clock=()=>t,sleep=async ms=>{t+=ms}
    const a=makePacer(root,clock,sleep),b=makePacer(root,clock,sleep)
    await a('submit',SUBMIT_MS,async()=>{
      await assert.rejects(b('submit',SUBMIT_MS,assert.fail),/尚未结束/)
      t+=500
    })
    t+=3000
    assert.equal(await b('submit',SUBMIT_MS,clock),16500)
    await assert.rejects(b('image',IMAGE_MS,()=>{throw Error('denied')}),/denied/)
    assert.equal(await a('image',IMAGE_MS,clock),19500)
    const late=makePacer(root,clock,async()=>writeFileSync(join(root,'network-paused'),''))
    await assert.rejects(late('submit',SUBMIT_MS,assert.fail),/已暂停/)
    await assert.rejects(b('image',IMAGE_MS,assert.fail),/已暂停/)
  }finally{rmSync(root,{recursive:true,force:true})}
})

test('one prompt cannot request multiple jobs',()=>{
  singlePrompt({prompt:'lighthouse --raw --ar 16:9'})
  for(const args of [{repeat:2},{prompt:'lake --r 2'},{prompt:'lake --repeat=3'},{prompt:'{red,blue} lake'}])
    assert.throws(()=>singlePrompt(args),/一次/)
})
