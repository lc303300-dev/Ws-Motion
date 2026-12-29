import {readFileSync,existsSync,appendFileSync,writeFileSync,mkdirSync,readdirSync} from 'node:fs'
import {resolve,join,relative} from 'node:path'
import {fastAllowed} from '../upload/speed.mjs'
import {evidence} from '../upload/architecture.mjs'
import {schedule,fastRejected,parseSlots,batchSize,CANDIDATES_PER_TASK} from './queue.mjs'
import {connect,scrub} from './mcp.mjs'
import {referencePairs,checkInputs,checkComparison} from './input.mjs'
import {compile} from '../.agents/skills/mj-prompt-hylan/scripts/plan.mjs'
import {loadConfig} from '../vendor/@thenavidm/midjourney-mcp-cli/dist/config.js'

const flags=process.argv.slice(2)
const comparison=flags.includes('--compare-abc')
const [path,flag,concurrency,downloads='--downloads=2',...extra]=flags.filter(f=>!['--with-images','--compare-abc'].includes(f))
if(extra.length)throw Error('Unexpected batch arguments')
if(!/^--downloads=[12]$/.test(downloads))throw Error('Expected --downloads=1 or --downloads=2')
const slots=parseSlots(concurrency)
const plan=JSON.parse(readFileSync(path,'utf8'))
const {project,version,shots}=plan
if(resolve(path)!==resolve('prompts',project,version+'.json'))throw Error('Expected archived plan')
const submit=flag==='--submit='+shots.length
if(!submit && flag!=='--collect') throw Error('Use --collect or confirm the exact number of grids with --submit=N')
// Archived plans larger than today's limit remain readable and collectible.
if(submit)console.log(batchSize(shots.length))
// Verify the archive before applying today's permission per shot.
const check=await compile(plan,{...loadConfig(),defaultVersion:'9',defaultSpeed:'fast'},{relaxOnly:plan.relaxOnly===true})
const refs=submit?referencePairs(plan):null
if(submit&&comparison)checkComparison(plan,refs.pairs)
const jobs=shots.map((s,i)=>{
  const {args,output}=check.shots[i]
  if(JSON.stringify(args)!==JSON.stringify(s.args)||output!==s.output || args.repeat || args.speed==='turbo')throw Error('Plan changed')
  if(s.structure&&comparison)throw Error('Architecture cannot use --compare-abc')
  if(submit&&s.structure&&s.preview!==check.shots[i].preview)throw Error('Architecture command changed')
  if(submit&&!comparison)checkInputs(s,refs.pairs.get(s.id))
  const file=join('logs',[project,version,s.id].join('-')+'.jsonl')
  const history=existsSync(file)?readFileSync(file,'utf8').trim().split('\n').map(JSON.parse):[]
  const accepted=history.find(r=>r.status==='accepted')
  const id=accepted?.job_ids?.length===1?accepted.job_ids[0]:null
  function log(status,fields={}){
    const data=JSON.stringify({at:new Date().toISOString(),status,...fields})+'\n'
    if(status==='submitting')writeFileSync(file,data,{flag:'wx'})
    else appendFileSync(file,data)
    console.log(s.id,status,fields.job_ids?.join(',')??fields.saved??fields.image_count??'')
  }
  return {s,log,id,history,explicitSpeed:check.shots[i].explicitSpeed}
})
const ready=jobs.filter(j=>!j.history.length)
for(const j of ready)if(existsSync(j.s.output))throw Error('Output exists without receipt '+j.s.id)
const unknown=jobs.filter(j=>j.history.length&&!j.id)
if(unknown.length&&submit)throw Error('Check unresolved shots: '+unknown.map(j=>j.s.id))
const pending=jobs.filter(j=>j.id && filesOnDisk(j.s,j.id).size!==CANDIDATES_PER_TASK)
console.log('Existing',jobs.length-ready.length,'unresolved',unknown.length,'new submissions',submit?ready.length:0)
if(!pending.length && (!submit || !ready.length))process.exit(0)
if(submit&&ready.length)refs.verify()
const {call,close}=await connect()
const readers=[]
let relax=false
async function start(j){
  const args={...j.s.args}
  if(!fastAllowed()||relax&&!j.explicitSpeed)args.speed='relax'
  const tool=j.s.structure?'submit_architecture':'submit_imagine'
  const info={speed:args.speed,version:args.version,mode:j.s.structure?.mode,referenceCount:(args.edit_refs??args.image_prompts)?.length??0,styleCount:args.style_refs?.length??0,styleWeight:args.style_weight}
  j.log('submitting',info)
  try{
    let response
    try{response=await call(tool,{...args,confirm:true})}
    catch(e){
      if(j.explicitSpeed||args.speed!=='fast'||!fastRejected(e))throw e
      j.log('fast_rejected_no_job',{...info})
      relax=true
      info.speed='relax'
      j.log('submitting_relax',info)
      response=await call(tool,{...args,speed:'relax',confirm:true})
    }
    const {job_ids,prompt_sent}=response
    if(response.speed)info.speed=response.speed
    if(job_ids?.length)j.log('accepted',{job_ids,prompt_sent:prompt_sent?.replace(/https?:\/\/\S+/g,'[link]'),...info})
    if(job_ids?.length!==1)throw Error('Unexpected job count, check recent jobs')
    j.id=job_ids[0]
  }catch(e){j.log('needs_review',{reason:scrub(e.message)});throw e}
}
async function wait({s,id,log}){
  const before=performance.now()
  const job=await call('wait_for_job',{job_id:id,timeout_ms:540000})
  const {status,image_count,size}=job
  const effective=s.structure?job.prompt?.replace(/https?:\/\/\S+/g,'[asset]'):undefined
  const modeEvidence=s.structure?evidence(s,effective,job.job_type):undefined
  log(status,{job_id:id,image_count,size,effective,modeEvidence,jobType:job.job_type,waitMs:Math.round(performance.now()-before)})
  if(s.structure&&modeEvidence!=='reported')console.warn(s.id,'Mode not confirmed by returned prompt. Inspect this job, do not resubmit.')
  if(job.id!==id||status!=='completed'||!image_count)throw Error(s.id+' '+status)
  return {image_count,size}
}
function filesOnDisk(s,id){
  const root=resolve(s.output)
  const got=new Set()
  if(existsSync(root)) for(const f of readdirSync(root,{recursive:true})){
    const m=f.split(/[\\/]/).at(-1).match(/^([a-f0-9-]+)-(\d+)\.png$/i)
    if(m&&m[1]===id&&valid(join(root,f)))got.add(Number(m[2]))
  }
  return got
}
async function collect({s,id,log},{image_count,size},lane){
  const root=resolve(s.output)
  const got=filesOnDisk(s,id)
  const indexes=Array.from({length:image_count},(_,i)=>i).filter(i=>!got.has(i))
  if(!indexes.length){log('download',{job_id:id,saved:got.size,skipped:0,output:s.output});return}
  const out_dir=existsSync(root)?join(root,'resume-'+Date.now()):root
  mkdirSync(resolve(root,'..'),{recursive:true})
  mkdirSync(out_dir)
  readers[lane]??=await connect({downloadOnly:true})
  log('downloading',{job_id:id,lane,indexes})
  const before=performance.now()
  const {saved,skipped}=await readers[lane].call('download_job',{job_id:id,indexes,out_dir})
  const downloadMs=Math.round(performance.now()-before)
  const verified=saved.filter(f=>valid(f.path))
  log('download',{job_id:id,lane,downloadMs,bytes:verified.reduce((n,f)=>n+f.bytes,0),saved:verified.length+got.size,skipped:skipped.length,output:relative(process.cwd(),out_dir),size,files:verified.map(f=>relative(process.cwd(),f.path))})
  if(skipped.length || verified.length!==indexes.length)throw Error('Check missing downloads: '+scrub(skipped.join(' ')))
}
function valid(file){
  const b=readFileSync(file)
  return b.length>32 && b.subarray(0,8).toString('hex')==='89504e470d0a1a0a'&&b.subarray(-8).toString('hex')==='49454e44ae426082'
}
async function sample(active){
  const before=performance.now()
  const q=await call('get_queue')
  const record={at:new Date().toISOString(),sampleMs:Math.round(performance.now()-before),inFlight:active.length,accountRunning:q.running?.length,accountWaiting:q.waiting?.length}
  appendFileSync(join('logs',project+'-'+version+'-queue.jsonl'),JSON.stringify(record)+'\n')
  console.log(record)
}
try{
  await schedule({ready:submit?ready:[],pending,start,wait,download:collect,sample,slots,lanes:Number(downloads.at(-1))})
}catch(e){console.error(scrub(e.message));process.exitCode=1}
finally{for(const reader of readers)reader?.close();close()}
