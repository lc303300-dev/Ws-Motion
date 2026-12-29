import { readFileSync, mkdirSync, writeFileSync, existsSync } from 'node:fs'
import { resolve, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { app } from '../../../../vendor/@thenavidm/midjourney-mcp-cli/dist/app.js'
import { fastAllowed } from '../../../../upload/speed.mjs'
import { withReferences } from '../../../../upload/app.mjs'
import { loadConfig } from '../../../../vendor/@thenavidm/midjourney-mcp-cli/dist/config.js'

import {architecturePrompt} from '../../../../upload/architecture.mjs'

const tool = app.find('submit_imagine')
const flags = {
  ar:'aspect', aspect:'aspect', v:'version', version:'version', niji:'niji',
  s:'stylize', stylize:'stylize', chaos:'chaos', c:'chaos', w:'weird', weird:'weird',
  seed:'seed', q:'quality', quality:'quality', sw:'style_weight', iw:'image_weight',
  ow:'omni_weight', no:'negative', sref:'style_refs', oref:'omni_refs', stop:'stop',
  thinking:'thinking', raw:'raw', tile:'tile', draft:'draft', style:'style', exp:'exp', p:'profile', profile:'profile'
}
const numeric = new Set('stylize chaos weird seed quality style_weight image_weight omni_weight stop exp'.split(' '))
const toggle = new Set(['raw','tile','draft','thinking'])
function check(ok, msg) { if (!ok) throw Error(msg) }
function parse(line,problems) {
  check(typeof line === 'string' && line.trim(), '需要一条英文提示词')
  const [body,...parts] = line.trim().split(/(?:^|\s+)--(?=[a-z])/i)
  const words = body.trim().split(/\s+/)
  const images = []
  while (/^https?:\/\//i.test(words[0])) images.push(words.shift())
  const args = {prompt:words.join(' ')}
  if (images.length) args.image_prompts = images
  check(args.prompt && !/(?:https?:\/\/|(?:^|\s)--|\/imagine\b|\x60\x60\x60|[A-Za-z]:[\\/])/.test(args.prompt),'正文、链接和参数需分开，不能粘入本地路径或代码块')
  for(const part of parts) {
    const [name,...tail] = part.trim().split(/\s+/)
    const value = tail.join(' ')
    const mode = ['fast','relax','turbo'].includes(name)
    const key = mode ? 'speed' : Object.hasOwn(flags,name) ? flags[name] : null
    if (!key) { problems.push('MCP 未映射 --'+name); continue }
    check(!Object.hasOwn(args,key),'重复参数 --'+name)
    check((mode || toggle.has(key)) ? !value : !!value,'参数取值错误 --'+name)
    if (numeric.has(key)) check(/^(?:\d+\.?\d*|\.\d+)$/.test(value),'需要数字 --'+name)
    args[key] = mode ? name : toggle.has(key) ? true : numeric.has(key) ? Number(value) :
      key.endsWith('_refs') ? tail : value
  }
  return args
}
const nameOK = s => typeof s==='string' && /^[\p{L}\p{N}_-]{1,64}$/u.test(s) &&
  !/^(?:con|prn|aux|nul|com\d|lpt\d)$/i.test(s)
export async function compile(input, defaults=loadConfig(), {localPreview=false,relaxOnly=!fastAllowed()}={}) {
  // For a pre-upload dry run only. The mocked client below never contacts MJ.
  // The batch checks real receipts before archive and again before submission.
  const serializer=withReferences(tool,localPreview?ref=>'https://preview.invalid/'+ref.slice(6)+'.png':undefined)
  const {project,version,shots,shared={},references=[]}=input
  check(nameOK(project) && /^v\d{2,}$/.test(version),'项目名限文字、数字、下划线和短横线，归档版本示例 v01')
  check(Array.isArray(shots) && shots.length,'没有镜头')
  const seen=new Set(), plans=[]
  for(const shot of shots) {
    check(nameOK(shot.id) && !seen.has(shot.id.toLowerCase()),'镜头编号无效或重复')
    seen.add(shot.id.toLowerCase())
    const problems=[]
    const verify=(ok,message)=>{ if(!ok) problems.push(message) }
    const args=parse(shot.prompt,problems)
    for(const [k,v] of Object.entries(shot.options??{})){
      check(['private','moodboard','edit_refs','image_prompts','style_refs','omni_refs'].includes(k),'镜头选项未映射 '+k)
      if (['edit_refs','image_prompts','style_refs','omni_refs'].includes(k)) {
        check(!args[k] && Array.isArray(v) && v.length && v.every(x=>typeof x==='string' && /^mjref:[a-f0-9]{64}$/.test(x)), '本地参考需已核验的 mjref，不能与正文同类参数重复')
      }
      args[k]=v
    }
    const explicitSpeed=!!args.speed
    args.speed??=defaults.defaultSpeed
    if(relaxOnly)args.speed='relax'
    if(!args.niji) args.version??=defaults.defaultVersion
    const v=args.version
    verify(!v || /^\d+(?:\.\d+)?$/.test(v),'版本号格式错误')
    verify(!args.niji || /^\d+$/.test(args.niji),'Niji 版本号格式错误')
    verify(!v || !args.niji,'不能混用 --niji 和 --v')
    verify(!args.style || !args.raw,'避免重复 Raw')
    verify(!args.style || /^\S+$/.test(args.style),'style 只接受一个值')
    verify(!args.profile || /^[a-zA-Z0-9_-]+(?: [a-zA-Z0-9_-]+)*$/.test(args.profile),'profile 格式需核对')
    verify(!args.moodboard || args.style_weight===undefined,'请分开处理 Moodboard 和风格权重')
    verify(args.style_weight===undefined || args.style_refs,'--sw 缺 --sref')
    verify(args.image_weight===undefined || args.image_prompts,'--iw 缺图')
    verify(args.omni_weight===undefined || (args.omni_refs && args.omni_weight>=1),'--ow 需 --oref 且权重至少为 1')
    verify(!args.omni_refs || (v==='7' && args.omni_refs.length===1 && /^(?:https?:\/\/|mjref:)/.test(args.omni_refs[0]) && args.quality!==4),'Omni 需 V7 单图且不能使用 --q 4')
    verify(!(Number(v)>=8 && (args.quality!==undefined || args.speed==='turbo')),'V8/V9 不支持 --q 或 --turbo')
    verify(!(Number(v)>=8 && Number(v)<9 && args.draft),'V8 不支持 Draft')
    verify(!(v==='7' && args.quality!==undefined && ![1,2,4].includes(args.quality)),'V7 的 --q 只能是 1、2 或 4')
    verify(!(Number(v)>=7 && args.prompt.includes('::')),'当前版本不支持正文多重提示词')
    verify(!/\{[^}]*,[^}]*\}/.test(args.prompt),'将排列组合显式拆成镜头，避免隐式增加任务')
    verify(args.seed===undefined || Number.isInteger(args.seed),'seed 必须为整数')
    verify(!args.niji || args.image_weight===undefined || args.image_weight<=2,'请检查 Niji 图像权重')
    verify(v!=='9' || Array.from(args.prompt).length<=4096,'V9 正文超过 4096 字符，请精简')
    verify(!args.style_refs?.some(r=>r.includes('::')),'加权风格参考需核验网页语法，插件会逐个重组')
    verify(!args.moodboard || typeof args.moodboard==='string','Moodboard 名称必须是文本')
    verify(!args.thinking||!!shot.structure,'--thinking requires structure.mode=thinking')
    if(problems.length) throw Error(shot.id+' · '+problems.join('；'))
    if(shot.structure){
      const {mode,anchors}=shot.structure
      check(['edit','thinking','inspiration'].includes(mode),'Unknown structure mode')
      check(typeof shot.promptZh==='string'&&shot.promptZh.trim()&&Array.isArray(anchors)&&anchors.length&&anchors.every(a=>typeof a==='string'&&a.trim()),'建筑镜头需要中文译文与结构核对项')
      const rendered=architecturePrompt(args,localPreview?h=>'https://preview.invalid/'+h.slice(6)+'.png':undefined)
      check(rendered.mode===mode,'Structure mode does not match flags or reference type')
      plans.push({...shot,args,explicitSpeed,preview:rendered.preview,output:join('outputs',project,version,shot.id)})
      continue
    }
    check(!args.thinking&&!args.edit_refs,'--thinking and edit_refs require a structure plan')
    const result=await tool.input['~standard'].validate(args)
    check(!result.issues, JSON.stringify(result.issues))
    // Exercise the installed plugin's own serializer against an in-memory transport only.
    const {moodboard,...previewArgs}=args
    const client={config:{...defaults,refreshView:false},userId:async()=>'local',
      request:async()=>({job_id:'00000000-0000-0000-0000-000000000000'})}
    const preview=await serializer.handler(previewArgs,{config:defaults,client})
    plans.push({...shot,args,explicitSpeed,preview:preview.prompt_sent+(args.speed==='relax'?' --relax':''),
      ...(moodboard?{pendingMoodboard:moodboard}:{}),output:join('outputs',project,version,shot.id)})
  }
  return {project,version,shared,references,relaxOnly,shots:plans}
}
export function archive(plan,root=process.cwd()){
  const dir=join(root,'prompts',plan.project)
  const path=join(dir,plan.version+'.json')
  check(!existsSync(join(root,'outputs',plan.project,plan.version)),'已有原图目录，请使用新版本号')
  mkdirSync(dir,{recursive:true})
  writeFileSync(path,JSON.stringify(plan,null,2)+'\n',{flag:'wx'})
  return path
}
if(process.argv[1] && pathToFileURL(resolve(process.argv[1])).href===import.meta.url){
  try {
    const path=process.argv.slice(2).find(x=>x!=='--archive')
    const raw=readFileSync(path || 0,'utf8').replace(/^\uFEFF/,'')
    const config=loadConfig()
    config.defaultSpeed='fast'
    config.defaultVersion='9'
    const plan=await compile(JSON.parse(raw),config)
    if(process.argv.includes('--archive')) console.error(archive(plan))
    console.log(JSON.stringify(plan,null,2))
  }catch(e){console.error(e.message);process.exitCode=1}
}
