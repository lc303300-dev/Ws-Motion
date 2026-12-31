import { readFileSync, existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { inspectFiles } from '../upload/service.mjs'
import { compile,archive } from '../.agents/skills/mj-prompt-hylan/scripts/plan.mjs'
import { loadConfig } from '../vendor/@thenavidm/midjourney-mcp-cli/dist/config.js'
import { app } from '../upload/app.mjs'
import {referencePairs,checkInputs,referenceOptions} from './input.mjs'
import {batchSize} from './queue.mjs'

const [file,...flags]=process.argv.slice(2)
if(flags.some(f=>!['--archive','--upload','--with-images'].includes(f)))throw Error('Unknown option')
const brief=JSON.parse(readFileSync(file,'utf8').replace(/^\uFEFF/,''))
if(!Array.isArray(brief.shots))throw Error('Expected a shots array')
if(flags.includes('--upload'))batchSize(brief.shots.length)
if(!brief.shots.length||brief.shots.length>10)throw Error('本地计划限 1–10 组。')
const {pairs,files,uploads,verify}=referencePairs(brief)
for(const r of brief.references??[]){
  delete r.ref
  const file=r.mjCropFile||r.mjFrontFile||r.file
  if(files.has(file))r.ref=files.get(file)
}
for(const s of brief.shots){
  const pair=pairs.get(s.id)
  const options=referenceOptions(s,pair)
  for(const field of Object.keys(options)){
    if(s.options?.[field]!==undefined&&JSON.stringify(s.options[field])!==JSON.stringify(options[field]))
      throw Error('Conflicting '+field)
  }
  s.options={...s.options,...options}
}
// Validate the entire brief locally before even uploading a missing scene.
const plan=await compile(brief,{...loadConfig(),defaultVersion:'9',defaultSpeed:'fast'},{localPreview:true})
plan.mjInput=plan.shots.some(s=>s.structure)?'architecture':plan.shots.every(s=>s.scene&&s.character&&!s.styleRef)?'scene-character':'flexible'
for(const s of plan.shots){
  checkInputs(s,pairs.get(s.id))
  if(existsSync('logs/'+plan.project+'-'+plan.version+'-'+s.id+'.jsonl')||existsSync(resolve(s.output)))throw Error('Prior job '+s.id)
  console.log(s.id,s.args.version,s.args.speed,s.args.aspect??'default aspect',s.structure?.mode??'content '+(s.args.image_prompts?.length??0)+' style '+(s.args.style_refs?.length??0),s.preview.replace(/mjref:\w+/g,'[ref]').slice(-80))
}
const pending=[],unresolved=[]
for(const [ref,path] of uploads){
  const info=inspectFiles([path],process.cwd())[0]
  if(info.state==='local')pending.push(path)
  else if(info.ref!==ref){
    const msg='Reference '+path+' is '+info.state+'. No resend. Check the original receipt.'
    if(flags.includes('--upload')||flags.includes('--archive'))throw Error(msg)
    unresolved.push(path)
    console.warn(msg)
  }
}
if(flags.includes('--upload')&&pending.length){
  process.env.MIDJOURNEY_CHROME_LAUNCH='0'
  try {
    for(let i=0;i<pending.length;i+=4){
      const result=await app.invoke('upload_images',{files:pending.slice(i,i+4),clearExisting:i===0,confirm:true},{surface:'cli'})
      if(!result.complete)throw Error('Incomplete upload, check receipts before continuing: '+(result.results.at(-1)?.reason??'unverified'))
    }
  }finally{(await app.context()).client.close()}
}
if(flags.includes('--upload')||flags.includes('--archive'))verify()
if(flags.includes('--archive'))console.log(archive(plan))
else if(!flags.includes('--upload'))console.log('Offline preview. Missing reference uploads:',pending.length,'Unresolved:',unresolved.length)
else console.log('All references verified.')
