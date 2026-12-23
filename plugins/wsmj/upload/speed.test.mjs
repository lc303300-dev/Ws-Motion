import {test} from 'node:test'
import assert from 'node:assert/strict'
import {withSpeed,quotaFailure,visibleZero} from './speed.mjs'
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
const message='Out of fast hours. No job was created.'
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
    await withSpeed(tool).handler({speed:'relax'},ctx)
    assert.deepEqual(modes,['relax'])
    ctx.client.request=async(_,opts)=>!opts.body.prompt.endsWith(' --relax')?rejected:{job_ids:['ok']}
    assert.equal((await withSpeed(tool).handler({speed:'fast'},ctx)).speed,'relax')
  })
}
