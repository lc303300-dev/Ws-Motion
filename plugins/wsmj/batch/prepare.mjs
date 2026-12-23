import { readFileSync, existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { inspectFiles } from '../upload/service.mjs'
import { compile,archive } from '../.agents/skills/mj-prompt-hylan/scripts/plan.mjs'
import { loadConfig } from '../vendor/@thenavidm/midjourney-mcp-cli/dist/config.js'
import { app } from '../upload/app.mjs'
import {referencePairs,checkInputs,mjFile} from './input.mjs'

const [file,...flags]=process.argv.slice(2)
if(flags.some(f=>!['--archive','--upload','--with-images'].includes(f)))throw Error('Unknown option')
const brief=JSON.parse(readFileSync(file,'utf8').replace(/^\uFEFF/,''))
const {pairs,files,uploads,verify}=referencePairs(brief)
for(const r of brief.references){
  delete r.ref
  if(r.role!=='style'&&files.has(mjFile(r)))r.ref=files.get(mjFile(r))
}
for(const s of brief.shots){
  const pair=pairs.get(s.id)
  if(s.options?.image_prompts||s.options?.edit_refs)checkInputs({...s,args:{...s.options,prompt:s.prompt}},pair)
  const field=s.structure?.mode==='edit'?'edit_refs':'image_prompts'
  s.options={...s.options,[field]:pair}
}
// Validate the entire brief locally before even uploading a missing scene.
const plan=await compile(brief,{...loadConfig(),defaultVersion:'9',defaultSpeed:'fast'},{localPreview:true})
plan.mjInput=plan.shots.some(s=>s.structure)?'architecture':'scene-character'
for(const s of plan.shots){
  checkInputs(s,pairs.get(s.id))
  if(existsSync('logs/'+plan.project+'-'+plan.version+'-'+s.id+'.jsonl')||existsSync(resolve(s.output)))throw Error('Prior job '+s.id)
  console.log(s.id,s.args.version,s.args.speed,s.args.aspect,s.structure?.mode??'scene + character, style: text',s.preview.replace(/mjref:\w+/g,'[ref]').slice(-80))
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
      const result=await app.invoke('upload_images',{files:pending.slice(i,i+4),confirm:true},{surface:'cli'})
      if(!result.complete)throw Error('Incomplete upload, check receipts before continuing')
    }
  }finally{(await app.context()).client.close()}
}
if(flags.includes('--upload')||flags.includes('--archive'))verify()
if(flags.includes('--archive'))console.log(archive(plan))
else if(!flags.includes('--upload'))console.log('Offline preview. Missing scene/character uploads:',pending.length,'Unresolved:',unresolved.length)
else console.log('All scene and character references verified.')
