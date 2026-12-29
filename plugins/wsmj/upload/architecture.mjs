import {z} from '@thenavidm/slipway'
import {defineTool} from '../vendor/@thenavidm/midjourney-mcp-cli/dist/tools/kit.js'
import {buildPrompt} from '../vendor/@thenavidm/midjourney-mcp-cli/dist/content/prompt.js'
import {submitImagine} from '../vendor/@thenavidm/midjourney-mcp-cli/dist/api/jobs.js'
import {submitEdit} from './edit-ui.mjs'
import {resolveHandle} from './service.mjs'

const refs=z.array(z.string().regex(/^mjref:[0-9a-f]{64}$/)).min(1).max(4)
const plain=z.string().trim().min(1).max(4096).refine(s=>!/(?:--|::|[{}]|https?:|mjref:|[\\/]|[\r\n])/i.test(s),'Use plain text only')
export const schema={
  version:z.literal('9'), aspect:z.string().regex(/^\d{1,3}:\d{1,3}$/),
  prompt:plain, negative:plain.optional(), profile:z.string().regex(/^[a-zA-Z0-9_][a-zA-Z0-9_-]{0,63}$/).optional(),
  image_prompts:refs.max(2).optional().describe('Verified scene, optional character. Inspiration only.'),
  edit_refs:refs.optional().describe('Edit with prompt. First is the source. Do not mix with image_prompts.'),
  image_weight:z.number().min(0).max(3).optional(),
  thinking:z.boolean().optional().describe('V9 Thinking, higher GPU cost. Inspiration only.'),
  raw:z.boolean().optional(), chaos:z.number().int().min(0).max(100).optional(),
  stylize:z.number().int().min(0).max(1000).optional(), seed:z.number().int().min(0).max(4294967295).optional(),
  private:z.boolean().optional(), speed:z.enum(['fast','relax'])
}
const input=z.object(schema).strict()
export function architecturePrompt(args,resolve=resolveHandle){
  const {confirm,...fields}=args
  const a=input.parse(fields)
  const editing=!!a.edit_refs
  if(editing===!!a.image_prompts)throw Error('Choose exactly one of image_prompts or edit_refs')
  if(editing&&(a.image_weight!==undefined||a.thinking))throw Error('Edit does not take --iw or --thinking')
  if(editing&&a.private!==undefined)throw Error('Edit inherits website visibility. Cannot override private mode.')
  const handles=a.edit_refs??a.image_prompts
  if(new Set(handles).size!==handles.length)throw Error('Duplicate reference')
  const urls=handles.map(h=>resolve(h))
  const core=buildPrompt({text:a.prompt,aspect:a.aspect,version:a.version,profile:a.profile,
    imagePrompts:editing?undefined:urls,imageWeight:a.image_weight,negative:a.negative,
    stylize:a.stylize,chaos:a.chaos,seed:a.seed},{version:'9'})
  const command=core+(a.raw?' --raw':'')+(a.thinking?' --thinking':'')+(editing?' --'+a.speed:'')
  const preview=editing?'[Edit with prompt: '+handles.join(' ')+'] '+command:urls.reduce((s,u,i)=>s.replaceAll(u,handles[i]),command)
  return {command,preview,mode:editing?'edit':a.thinking?'thinking':'inspiration'}
}
export async function sendArchitecture(args,ctx,resolve=resolveHandle){
  const {command,preview,mode}=architecturePrompt(args,resolve)
  try{
    const r=mode==='edit'
      ?await submitEdit(ctx.client,args.edit_refs.map(h=>resolve(h)),command,args.prompt,ctx.signal,{hashes:args.edit_refs.map(h=>h.slice(6))})
      :await submitImagine(ctx.client,command,{speed:args.speed,private:args.private,imagePromptCount:args.image_prompts?.length??0})
    if(mode==='edit')return {job_ids:r.jobIds,prompt_sent:preview.replace(/ --(fast|relax)$/,' --'+r.speed),mode,speed:r.speed}
    return {job_ids:r.jobIds,prompt_sent:preview,mode}
  }catch(e){
    // Never forward error metadata containing private asset URLs.
    throw Error(String(e.message).replace(/https?:\/\/[^\s"']+/gi,'[asset]').slice(0,600))
  }
}

export const architectureTool=defineTool({
  name:'submit_architecture',title:'Submit one architectural image job',
  description:'Costs GPU time. Requires confirm. Use only verified non-client mjref handles. V9 Inspiration or Thinking, or native website Edit with prompt (uses website visibility). Return whole MJ images for later selection. Never retry an unknown submission.',
  risk:'spend',idempotent:false,schema,
  summary:a=>'Submit one '+(a.edit_refs?'Edit':a.thinking?'Thinking':'Inspiration')+' job',
  handler:(args,ctx)=>sendArchitecture(args,ctx)
})

export function evidence(shot,text,jobType){
  if(!text)return 'unknown'
  const flags=text.split(/\s+/)
  const count=(text.match(/\[asset\]/g)||[]).length
  const edit=shot.structure.mode==='edit'
  const required=(shot.args.edit_refs??shot.args.image_prompts).length
  if(count<required||edit!==flags.includes('--edit'))return 'unconfirmed'
  if(edit)return !jobType||/edit/i.test(jobType)?'reported':'unconfirmed'
  return flags.includes('--thinking')===(shot.structure.mode==='thinking')&&
    !/--thinking\s+0\b/.test(text)&&/--v 9(?:\.0)?(?:\s|$)/.test(text)?'reported':'unconfirmed'
}
