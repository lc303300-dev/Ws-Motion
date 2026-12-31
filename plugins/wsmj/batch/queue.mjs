export const CANDIDATES_PER_TASK=4

export function batchSize(tasks){
  if(tasks!==1)throw Error('一次仅可提交 1 组 MJ 任务，请选定一条提示词。')
  return {tasks,expectedCandidates:CANDIDATES_PER_TASK}
}

export function parseSlots(flag='--slots=1'){
  if(flag!=='--slots=1')throw Error('仅允许 --slots=1')
  return 1
}

// Multi-shot archives remain readable. Finish each transfer before the next lookup.
export async function schedule({ready,pending,start,wait,download,slots=1,lanes=1}){
  if(slots!==1||lanes!==1)throw Error('仅允许单任务、单路下载。')
  if(ready.length){
    batchSize(ready.length+pending.length)
    const item=ready[0]
    await start(item)
    await download(item,await wait(item),0)
    return
  }
  for(const item of pending)await download(item,await wait(item),0)
}

// An explicit failure with positive evidence of non-creation is required.
// A generic billing status, timeout or missing ID must never trigger a write.
export function fastRejected(e){
  const msg=String(e.message)
  return !/timeout|429|403|captcha|challenge|permission|denied|unauthori[sz]ed|rate limit/i.test(msg)
    && /(?:out of|no (?:remaining )?|insufficient |not enough )\s*fast (?:gpu )?(?:hours|time|minutes)|fast (?:gpu )?(?:hours|time|minutes) (?:are |is )?(?:exhausted|depleted|used up|limit reached)|fast\s*(?:时长|时间|额度)已(?:耗尽|用尽|用完)/i.test(msg)
    && /no job (?:was )?created|job (?:was )?not (?:created|submitted)|rejected before submission/i.test(msg)
}
