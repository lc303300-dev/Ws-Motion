import {setTimeout as sleep} from 'node:timers/promises'

export const MAX_TASKS=10
export const CANDIDATES_PER_TASK=4

export function batchSize(tasks){
  if(!Number.isInteger(tasks)||tasks<1||tasks>MAX_TASKS)
    throw Error(`每批限 1–${MAX_TASKS} 个 MJ 任务，每个任务默认 ${CANDIDATES_PER_TASK} 张候选。请先分批。`)
  return {tasks,expectedCandidates:tasks*CANDIDATES_PER_TASK}
}

export function parseSlots(flag=`--slots=${MAX_TASKS}`){
  const match=/^--slots=([1-9]\d*)$/.exec(flag)
  if(!match||Number(match[1])>MAX_TASKS)throw Error(`Expected --slots=1 to --slots=${MAX_TASKS}`)
  return Number(match[1])
}

// One control stream, with independent serial download streams on the same tab.
export async function schedule({ready,pending,start,wait,download,sample,slots=MAX_TASKS,lanes=2,pause=sleep}){
  if(ready.length)batchSize(ready.length+pending.length)
  if(!Number.isInteger(slots)||slots<1||slots>MAX_TASKS)throw Error(`Use 1–${MAX_TASKS} slots`)
  if(![1,2].includes(lanes))throw Error('Use 1–2 download lanes')
  const backlog=[],active=new Map()
  let failure
  function dispatch(){
    for(let lane=0;lane<lanes && backlog.length && !failure;lane++){
      if(active.has(lane))continue
      const [item,job]=backlog.shift()
      const task=Promise.resolve().then(()=>download(item,job,lane))
        .catch(error=>{failure??=error})
        .finally(()=>{active.delete(lane);dispatch()})
      active.set(lane,task)
    }
  }
  try{
    while(!failure && (pending.length||ready.length)){
      let changed=false
      while(!failure && ready.length && pending.length<slots){
        const item=ready.shift()
        await start(item)
        pending.push(item)
        changed=true
        if(ready.length&&pending.length<slots)await pause(1100)
      }
      if(changed&&!failure)await sample(pending)
      if(failure)break
      const first=pending.shift()
      const job=await wait(first)
      backlog.push([first,job])
      dispatch()
    }
  }catch(error){failure??=error}
  // Never close MCP while a write or a verified download is still in flight.
  while(active.size)await Promise.all(active.values())
  if(failure)throw failure
}

// An explicit failure with positive evidence of non-creation is required.
// A generic billing status, timeout or missing ID must never trigger a write.
export function fastRejected(e){
  const msg=String(e.message)
  return !/timeout|429|403|captcha|challenge|permission|denied|unauthori[sz]ed|rate limit/i.test(msg)
    && /(?:out of|no (?:remaining )?|insufficient |not enough )\s*fast (?:gpu )?(?:hours|time|minutes)|fast (?:gpu )?(?:hours|time|minutes) (?:are |is )?(?:exhausted|depleted|used up|limit reached)|fast\s*(?:时长|时间|额度)已(?:耗尽|用尽|用完)/i.test(msg)
    && /no job (?:was )?created|job (?:was )?not (?:created|submitted)|rejected before submission/i.test(msg)
}
