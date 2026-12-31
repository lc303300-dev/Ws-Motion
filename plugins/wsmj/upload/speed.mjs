import {lstatSync} from 'node:fs'
import {fastRejected} from '../batch/queue.mjs'

export function fastAllowed(){
  try { return lstatSync(new URL('../../apps/wsmj-fast',import.meta.url)).isFile() }
  catch { return false }
}

// Evaluated inside the dedicated tab. Only the boolean leaves the page.
export function visibleZero(text=document.body?.innerText??''){
  if (/captcha|verify you are human|access denied|permission denied/i.test(text)) return false
  if (/^[ \t]*(?:(?:you(?:'ve|’ve| have)? (?:run out of|are out of)|out of|no remaining) fast (?:gpu )?(?:time|hours|minutes)|fast (?:gpu )?(?:time|hours|minutes) (?:is |are )?(?:exhausted|depleted)|Fast\s*(?:时长|时间|额度)(?:已用尽|已耗尽|已用完))[.!。！]?[ \t]*$/im.test(text)) return true
  return /(?:^|\n)\s*Fast (?:GPU )?(?:time|hours|minutes|credits)(?: remaining| left)?\s*[:：]?\s*0(?:\.0+)?(?:\s*(?:hours?|hrs?|h|minutes?|mins?|m|credits))?(?:\s*\/\s*\d+(?:\.\d+)?(?:\s*(?:hours?|hrs?|h|minutes?|mins?|m|credits))?)?(?: remaining| left)?[ \t]*(?:\n|$)/i.test(text)
}

// A failure can carry a request UUID. Only ignore correlation fields when
// the response explicitly reports zero successes and exactly one failure.
function rejectedOnly(value){
  const failed=value?.failure_jobs ?? value?.failed_jobs
  return Array.isArray(value?.success_jobs)&&value.success_jobs.length===0
    && Array.isArray(failed)&&failed.length===1
}

// Inspect the submit response before the upstream UUID extractor can mistake
// a failed request's correlation ID for a job. Never replay a wait or download.
export function quotaFailure(value,visibleExhaustion=false) {
  if (!value) return false
  const status=value.status ?? value.statusCode
  if (typeof status==='number' && ![200,400,402,422].includes(status)) return false
  let text
  try {
    const failure=(value.failure_jobs??value.failed_jobs)?.[0]
    text=[value.message,JSON.stringify(value,function(key,v){
      if(['prompt','body','request','full_command'].includes(key))return
      if(rejectedOnly(value) && (this===failure||this===value) &&
          (['request_id','requestId','trace_id','correlation_id'].includes(key)||this===failure&&key==='id'))return
      return v
    })].join(' ')
  } catch { return false }
  if (/timed?\s*out|verification|moderation|blocked|forbidden|risk|\b401\b|[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}|"job_?ids?"\s*:\s*(?!\[\]|null)\S|"(?:success_jobs|jobs)"\s*:\s*\[(?!\])/i.test(text)) return false
  if(Array.isArray(value.success_jobs)&&value.success_jobs.length)return false
  const evidence=visibleExhaustion&&rejectedOnly(value)?' Fast hours exhausted.':''
  return fastRejected(Error(text.replaceAll('_',' ')+evidence+(rejectedOnly(value)?' No job was created.':'')))
}

function checked(raw,mode){
  if(Array.isArray(raw?.success_jobs)&&!raw.success_jobs.length)
    throw Error(mode+' submission returned zero successful jobs. Check the MJ account before any further submission.')
  return raw
}

async function zeroVisible(client){
  const page=client.transport
  return !!page?.evaluateInPage && await page.evaluateInPage('('+visibleZero.toString()+')()')===true
}

export function withSpeed(tool, batch=false, allowed=fastAllowed, beforeFallback) {
  if(tool.name==='whoami')return Object.freeze({...tool,async handler(args,ctx){
    const result=await tool.handler(args,ctx)
    if(!result.signed_in)return result
    return {...result,fast_quota:await zeroVisible(ctx.client)?'exhausted':'unknown'}
  }})
  if (!['submit_imagine','imagine','submit_architecture'].includes(tool.name)) return tool
  return Object.freeze({...tool,async handler(args,ctx) {
    if (!allowed()) args={...args,speed:'relax'}
    if (args.edit_refs) return tool.handler(args,ctx)
    let switched=false, sent
    const client=new Proxy(ctx.client,{get(target,key){
      if(key!=='request'){
        const v=target[key]
        return typeof v==='function'?v.bind(target):v
      }
      return async (url,opts)=>{
        if(url!=='/api/submit-jobs'||switched) return target.request(url,opts)
        const relax=async()=>{
          // The web service rejects f.mode='relax' (HTTP 400). Use the
          // per-prompt speed override with the normal account default.
          const prompt=opts.body.prompt.trim()
          if(/(?:^|\s)--(?:fast|turbo)\b/i.test(prompt))throw Error('Conflicting speed flags')
          sent=/(?:^|\s)--relax\b/i.test(prompt)?prompt:prompt+' --relax'
          const body={...opts.body,prompt:sent,f:{...opts.body.f,mode:'fast'}}
          return checked(await target.request(url,{...opts,body,noRetry:true}),'Relax')
        }
        if(args.speed==='relax'||opts?.body?.f?.mode==='relax'||!allowed())return relax()
        if(opts?.body?.f?.mode!=='fast')return target.request(url,opts)
        const zero=await zeroVisible(target)
        if(!allowed())return relax()
        if(!zero) try {
          const raw=await target.request(url,opts)
          if(!quotaFailure(raw)){
            // Some quota banners only appear after a refused submission.
            // A banner alone never authorizes replay of an ambiguous result.
            if(!rejectedOnly(raw)||!await zeroVisible(target)||!quotaFailure(raw,true))
              return checked(raw,'Fast')
          }
        } catch(e) {
          if(!quotaFailure(e)) throw e
        }
        // Batch scheduler owns explicit speed preferences and remaining shots.
        if(batch) throw Error('Out of Fast hours. No job was created.')
        if(!zero)await beforeFallback?.(ctx.signal)
        switched=true
        return relax()
      }
    }})
    // Slipway exposes config and other context fields through inherited getters.
    const scoped=Object.create(ctx,{client:{value:client,enumerable:true}})
    const result=await tool.handler(args,scoped)
    if(!sent)return result
    // Preserve upstream redaction of attachment handles in the receipt.
    const receipt={...result,speed:'relax'}
    if(receipt.prompt_sent&&!/(?:^|\s)--relax\b/i.test(receipt.prompt_sent))receipt.prompt_sent+=' --relax'
    if(switched)receipt.fallback='fast_exhausted'
    return receipt
  }})
}
