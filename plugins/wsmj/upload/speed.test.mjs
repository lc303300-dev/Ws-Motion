import {test} from 'node:test'
import assert from 'node:assert/strict'
import {withSpeed as wrapSpeed,quotaFailure,visibleZero} from './speed.mjs'
const withSpeed=(tool,batch)=>wrapSpeed(tool,batch,()=>true)
test('switch disabled during quota check forces Relax on the same request',async()=>{
  let enabled=true
  const client={transport:{evaluateInPage:async()=>{enabled=false;return false}},
    request:async(_,opts)=>{assert.equal(opts.body.prompt,'lake --relax');return {job_ids:['ok']}}}
  const tool=wrapSpeed({name:'imagine',handler:(args,c)=>c.client.request('/api/submit-jobs',
    {body:{f:{mode:args.speed},prompt:'lake'}})},true,()=>enabled)
  assert.equal((await tool.handler({speed:'fast'},{client})).speed,'relax')
})
test('visible zero goes directly to Relax without a Fast submission',async()=>{
  for(const label of ['Fast Hours: 0','Fast GPU Time\n0.00 / 15 hours','Fast time: 0 min left'])
    assert.ok(visibleZero(label))
  for(const label of ['Fast time: 0.05','Fast time: 0h 30m','Fast hours used: 0','Fast hours: 0\nCaptcha','Fast time: 10'])
    assert.equal(visibleZero(label),false)
  const modes=[]
  const client={transport:{evaluateInPage:async()=>true},request:async(_,o)=>{
    modes.push(o.body.prompt.endsWith(' --relax')?'relax':o.body.f.mode)
    return {job_ids:['ok']}
  }}
  const tool=withSpeed({name:'submit_imagine',handler:(_,c)=>c.client.request('/api/submit-jobs',{body:{f:{mode:'fast'},prompt:'stage'}})})
  assert.equal((await tool.handler({},{client})).speed,'relax')
  assert.deepEqual(modes,['relax'])
})
const rejected={success_jobs:[],failure_jobs:[{code:'FAST_HOURS_EXHAUSTED'}]}
test('read-only preflight never infers a positive balance from missing text',async()=>{
  const tool=withSpeed({name:'whoami',handler:async()=>({signed_in:true})})
  for(const [label,expected] of [['You’ve run out of Fast Hours!','exhausted'],['Fast 额度已用尽','exhausted'],['Fast time: 0.01','unknown'],['','unknown']]){
    const client={transport:{evaluateInPage:async()=>visibleZero(label)}}
    assert.equal((await tool.handler({},{client})).fast_quota,expected)
  }
})
test('failed request UUID is not a successful job or a reason to retry twice',async()=>{
  const id='00000000-0000-4000-8000-000000000000'
  const raw={success_jobs:[],failure_jobs:[{id,code:'NOT_ENOUGH_FAST_HOURS'}],request_id:id}
  assert.ok(quotaFailure(raw))
  for(const other of [{job_id:id},{jobs:[{id}]},{success_jobs:[{id}]},{id},{status:403},{failure_jobs:[{id,code:'UNKNOWN'}]}])
    assert.equal(quotaFailure({...raw,...other}),false)
  const calls=[]
  const client={request:async(_,o)=>{calls.push(o.body.prompt);return raw}}
  const tool=withSpeed({name:'submit_imagine',handler:(_,c)=>c.client.request('/api/submit-jobs',{body:{f:{mode:'fast'},prompt:'flight'}})})
  await assert.rejects(tool.handler({},{client}),/Relax submission returned zero/)
  assert.deepEqual(calls,['flight','flight --relax'])
})
const message='Out of fast hours. No job was created.'
test('quota banner appearing after rejection requires proof of non-creation',async()=>{
  for(const [reply,expected] of [[{success_jobs:[],failure_jobs:[{}]},2],
    [{success_jobs:[],failure_jobs:[{message:'moderation'}]},1],[{job_ids:['queued']},1]]){
    let calls=0
    const client={transport:{evaluateInPage:async()=>calls>0},request:async()=>++calls===1?reply:{job_ids:['ok']}}
    const tool=withSpeed({name:'submit_imagine',handler:(_,c)=>c.client.request('/api/submit-jobs',{body:{f:{mode:'fast'},prompt:'river'}})})
    const result=tool.handler({},{client})
    if(reply.failure_jobs&&expected===1)await assert.rejects(result,/zero successful/)
    else await result
    assert.equal(calls,expected)
  }
})
test('preserve inherited Slipway settings and original client',async()=>{
  const ctx=Object.create({config:{defaultVersion:'9'}})
  ctx.client={request:async()=>rejected}
  const original=ctx.client
  const tool=withSpeed({name:'submit_imagine',handler:(_,c)=>{
    assert.equal(c.config.defaultVersion,'9')
    assert.notEqual(c.client,original)
    return {}
  }})
  await tool.handler({},ctx)
  assert.equal(ctx.client,original)
})
test('only definite quota rejection',()=>{
  assert.ok(quotaFailure(rejected))
  assert.ok(quotaFailure(Error(message)))
  for(const value of [Error('out of fast hours'),{status:402}, {...rejected,status:403},
    {...rejected,success_jobs:[{id:'a'}]}, {...rejected,job_ids:['a']},
    {message:'timeout '+message},{message:'captcha '+message},{prompt:message},
    {...rejected,status:429},{message:'permission denied '+message}]) assert.equal(quotaFailure(value),false)
})
for(const name of ['imagine','submit_imagine','submit_architecture']){
  test(name+' switches once at submit only',async()=>{
    const modes=[]
    const ctx={client:{request:async(url,opts)=>{
      assert.equal(opts.body.f.mode,'fast'); modes.push(opts.body.prompt.endsWith(' --relax')?'relax':'fast')
      assert.match(opts.body.prompt,/^stage( --relax)?$/)
      if(modes.length===1)return rejected
      throw Error(message)
    }}}
    const tool={name,handler:(args,c)=>c.client.request('/api/submit-jobs',{body:{f:{mode:args.speed},prompt:'stage'}})}
    await assert.rejects(withSpeed(tool).handler({speed:'fast'},ctx))
    assert.deepEqual(modes,['fast','relax'])
    modes.length=0
    await assert.rejects(withSpeed(tool,true).handler({speed:'fast'},ctx))
    assert.deepEqual(modes,['fast'])
    modes.length=0
    await assert.rejects(withSpeed(tool).handler({speed:'relax'},ctx),/Relax submission returned zero/)
    assert.deepEqual(modes,['relax'])
    ctx.client.request=async(_,opts)=>!opts.body.prompt.endsWith(' --relax')?rejected:{job_ids:['ok']}
    assert.equal((await withSpeed(tool).handler({speed:'fast'},ctx)).speed,'relax')
  })
}
