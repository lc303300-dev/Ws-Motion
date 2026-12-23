import {fastRejected} from '../batch/queue.mjs'

// Evaluated inside the dedicated tab. Only the boolean leaves the page.
export function visibleZero(text=document.body?.innerText??''){
  if (/captcha|verify you are human|access denied/i.test(text)) return false
  return /(?:^|\n)\s*Fast (?:GPU )?(?:time|hours|minutes|credits)(?: remaining| left)?\s*[:：]?\s*0(?:\.0+)?(?:\s*(?:hours?|hrs?|h|minutes?|mins?|m|credits))?(?:\s*\/\s*\d+(?:\.\d+)?(?:\s*(?:hours?|hrs?|h|minutes?|mins?|m|credits))?)?(?: remaining| left)?[ \t]*(?:\n|$)/i.test(text)
}

// Inspect the submit response before the upstream UUID extractor can mistake
// a failed request's correlation ID for a job. Never replay a wait or download.
export function quotaFailure(value) {
  if (!value) return false
  const status=value.status ?? value.statusCode
  if (typeof status==='number' && ![200,400,402,422].includes(status)) return false
  let text
  try {
    text=[value.message,JSON.stringify(value,(key,v)=>['prompt','body','request'].includes(key)?undefined:v)].join(' ')
  } catch { return false }
  if (/timed?\s*out|verification|moderation|blocked|forbidden|risk|\b401\b|[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}|"job_?ids?"\s*:\s*(?!\[\]|null)\S|"(?:success_jobs|jobs)"\s*:\s*\[(?!\])/i.test(text)) return false
  const failed=value.failure_jobs ?? value.failed_jobs
  const none=Array.isArray(value.success_jobs)&&!value.success_jobs.length&&Array.isArray(failed)&&failed.length===1
  return fastRejected(Error(text.replaceAll('_',' ').replace(/fast (gpu )?(hours|time|minutes) (?:limit reached|used up)/ig,'fast hours exhausted')+(none?' No job was created.':'')))
}

export function withSpeed(tool, batch=false) {
  if (!['submit_imagine','imagine','submit_architecture'].includes(tool.name)) return tool
  return Object.freeze({...tool,async handler(args,ctx) {
    if (args.edit_refs || (args.speed??'fast')!=='fast') return tool.handler(args,ctx)
    let switched=false
    const client=new Proxy(ctx.client,{get(target,key){
      if(key!=='request'){
        const v=target[key]
        return typeof v==='function'?v.bind(target):v
      }
      return async (url,opts)=>{
        if(url!=='/api/submit-jobs'||opts?.body?.f?.mode!=='fast'||switched) return target.request(url,opts)
        const page=target.transport
        const zero=page?.evaluateInPage && await page.evaluateInPage('('+visibleZero.toString()+')()')===true
        if(!zero) try {
          const raw=await target.request(url,opts)
          if(!quotaFailure(raw)) return raw
        } catch(e) {
          if(!quotaFailure(e)) throw e
        }
        // Batch scheduler owns explicit speed preferences and remaining shots.
        if(batch) throw Error('Out of Fast hours. No job was created.')
        switched=true
        const body={...opts.body,f:{...opts.body.f,mode:'relax'}}
        return target.request(url,{...opts,body,noRetry:true})
      }
    }})
    // Slipway exposes config and other context fields through inherited getters.
    const scoped=Object.create(ctx,{client:{value:client,enumerable:true}})
    const result=await tool.handler(args,scoped)
    return switched?{...result,speed:'relax',fallback:'fast_exhausted'}:result
  }})
}
