import {mkdirSync,readFileSync,rmdirSync,writeFileSync,existsSync} from 'node:fs'
import {join} from 'node:path'
import {fileURLToPath} from 'node:url'
import {setTimeout as sleep} from 'node:timers/promises'

export const SUBMIT_MS=15_000, IMAGE_MS=3_000
const local=fileURLToPath(new URL('../.local/',import.meta.url))
export function checkPause(root=local){
  if(existsSync(join(root,'network-paused')))throw Error('WsMJ 联网已暂停，不自动恢复。')
}

// The CLI and MCP servers are separate processes. Never queue a second caller.
// A crash leaves the lock for manual inspection, not a timed automatic retry.
export function makePacer(root,now=Date.now,sleepFor=sleep){
  return async (name,interval,action,signal)=>{
    mkdirSync(root,{recursive:true})
    const lock=join(root,name+'.lock'),stamp=join(root,name+'.last')
    try{mkdirSync(lock)}catch(e){
      if(e.code==='EEXIST')throw Error('WsMJ 操作尚未结束，请先核实原任务。')
      throw e
    }
    try{
      if(interval && existsSync(stamp)){
        const last=Number(readFileSync(stamp,'utf8'))
        if(!Number.isSafeInteger(last)||last<=0||last>now())throw Error('请核对 WsMJ 时间记录和系统时钟。')
        const remaining=last+interval-now()
        if(remaining>0)await sleepFor(remaining,undefined,{signal})
      }
      signal?.throwIfAborted()
      checkPause(root)
      try{return await action()}
      finally{if(interval)writeFileSync(stamp,String(now()),'utf8')}
    }finally{rmdirSync(lock)}
  }
}

export const pace=makePacer(local)
export function singlePrompt(args){
  if((args.repeat!=null && args.repeat!==1)||/(?:^|\s)--(?:repeat|r)(?:\s|=|$)|\{[^{}]*,[^{}]*\}/i.test(args.prompt??''))
    throw Error('一次只允许一组 MJ 任务，禁止重复或排列组合。')
}
