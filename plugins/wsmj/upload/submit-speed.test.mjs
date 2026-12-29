import {test} from 'node:test'
import assert from 'node:assert/strict'
import {app} from '../vendor/@thenavidm/midjourney-mcp-cli/dist/app.js'
import {withSpeed} from './speed.mjs'

test('real submit handler builds V9 request through inherited context and switches once',async()=>{
  const modes=[]
  const config={defaultVersion:'9',defaultSpeed:'fast',refreshView:false}
  const id='11111111-1111-4111-8111-111111111111'
  const client={config,userId:async()=>id,request:async(url,{body})=>{
    assert.equal(url,'/api/submit-jobs')
    assert.match(body.prompt,/--v 9/)
    assert.equal(body.f.mode,'fast')
    modes.push(body.prompt.endsWith(' --relax')?'relax':'fast')
    return modes.length===1?{success_jobs:[],failure_jobs:[{code:'FAST_HOURS_EXHAUSTED'}]}:{success_jobs:[{job_id:id}]}
  }}
  const upstream=app.definition.tools.find(t=>t.name==='submit_imagine')
  const tool=withSpeed(upstream,false,()=>true)
  const res=await tool.handler({prompt:'concert stage',speed:'fast',confirm:true},Object.create({config,client}))
  assert.deepEqual(modes,['fast','relax'])
  assert.deepEqual(res.job_ids,[id])
  assert.equal(res.speed,'relax')
  assert.match(res.prompt_sent,/ --relax$/)
  const direct=await tool.handler({prompt:'concert stage',speed:'relax',confirm:true},Object.create({config,client}))
  assert.match(direct.prompt_sent,/ --relax$/)
  const locked=withSpeed(upstream,false,()=>false)
  for(const speed of ['fast','turbo',undefined]){
    const receipt=await locked.handler({prompt:'concert stage',speed,confirm:true},Object.create({config,client}))
    assert.equal(receipt.speed,'relax')
    assert.match(receipt.prompt_sent,/ --relax$/)
  }
  assert.deepEqual(modes,['fast','relax','relax','relax','relax','relax'])
})
