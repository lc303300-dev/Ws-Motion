import {readFileSync} from 'node:fs'
import {join} from 'node:path'
import {CANDIDATES_PER_TASK} from './queue.mjs'
const {project,version,shots}=JSON.parse(readFileSync(process.argv[2],'utf8'))
const jobs=shots.map(({id})=>{
  const file=join('logs',[project,version,id].join('-')+'.jsonl')
  const events=readFileSync(file,'utf8').trim().split('\n').map(JSON.parse)
  const start=events.find(e=>e.status==='submitting')
  const ack=events.find(e=>e.status==='accepted')
  const done=events.find(e=>e.status==='completed')
  const saved=events.find(e=>e.status==='download'&&e.saved===CANDIDATES_PER_TASK)
  if(!start||!ack||!done||!saved)throw Error('Incomplete record: '+id)
  const transfer=events.find(e=>e.status==='downloading')
  return {id,start:Date.parse(start.at),ack:Date.parse(ack.at),done:Date.parse(done.at),
    transfer:transfer?Date.parse(transfer.at):null,end:Date.parse(saved.at)}
})
const first=Math.min(...jobs.map(j=>j.start))
const last=key=>Math.max(...jobs.map(j=>j[key]))
const seconds=ms=>+(ms/1000).toFixed(3)
const since=ms=>seconds(ms-first)
console.table(jobs.map(j=>({id:j.id,submit:since(j.start),accepted:since(j.ack),
  confirmed:since(j.done),downloadStart:j.transfer===null?null:since(j.transfer),saved:since(j.end)})))
const summary={project,version,grids:jobs.length,secondsToFirstGrid:since(Math.min(...jobs.map(j=>j.end))),
  allAccepted:since(last('ack')),allConfirmed:since(last('done')),total:since(last('end')),
  downloadTail:seconds(Math.max(0,last('end')-last('done')))}
if(jobs.every(j=>j.transfer!==null)){
  let covered=0,edge=first,overlap=0
  for(const j of jobs.sort((a,b)=>a.transfer-b.transfer)){
    const begin=Math.max(edge,j.transfer)
    covered+=Math.max(0,j.end-begin)
    overlap+=Math.max(0,Math.min(j.end,last('done'))-begin)
    edge=Math.max(edge,j.end)
  }
  summary.anyTransfer=seconds(covered)
  summary.transferBeforeFinalConfirmation=seconds(overlap)
}
console.log(summary)
