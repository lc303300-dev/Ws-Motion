import {createHash} from 'node:crypto'
import {resolve} from 'node:path'
import {readFileSync} from 'node:fs'
import {inspectFiles,prepareBatch} from '../upload/service.mjs'

// Keep file as the original for the review board and V03. Only MJ uses the crop.
export function mjFile(r){
  if(r.role!=='character')return r.file
  if(r.multiView&&!r.mjCropFile&&!r.mjFrontFile)throw Error('Missing front or shot-specific crop: '+r.id)
  return r.mjCropFile||r.mjFrontFile||r.file
}

// Resolve input roles before any network operation. A style card stays on the
// local board even if another campaign has an existing receipt for it.
export function referencePairs({references=[],shots},base=process.cwd()){
  const cards=new Map(references.map(r=>[r.id,r]))
  if(references.some(r=>typeof r.id!=='string'||!/^[\p{L}\p{N}_-]{1,64}$/u.test(r.id)))throw Error('Invalid reference id')
  if(cards.size!==references.length)throw Error('Duplicate reference id')
  const styles=new Set()
  const files=new Map()
  const pairs=new Map()
  for(const s of shots){
    if(s.styleCard){
      const style=cards.get(s.styleCard)
      if(style?.role!=='style')throw Error('Missing style card '+s.id)
      styles.add(style)
    }
    if(s.styleRef!==undefined&&(s.structure||s.styleCard!==undefined||!s.styleRef))throw Error('Invalid style reference '+s.id)
    const roles=['scene','character'].filter(role=>s[role]!==undefined)
    if(s.structure&&!roles.includes('scene'))throw Error('Missing scene '+s.id)
    if(s.styleRef)roles.push('style')
    const refs=roles.map(role=>{
      const r=cards.get(role==='style'?s.styleRef:s[role])
      if(r?.role!==role||r.upload!==true)throw Error('Missing or excluded '+role+' for '+s.id)
      const file=mjFile(r)
      if(!files.has(file)){
        const [{key}]=prepareBatch([file],base)
        files.set(file,'mjref:'+key)
      }
      return files.get(file)
    })
    if(new Set(refs).size!==refs.length)throw Error('Duplicate image pair '+s.id)
    pairs.set(s.id,refs)
  }
  const uploads=new Map([...files].map(([file,ref])=>[ref,file]))
  for(const r of references.filter(r=>r.role==='character'&&(r.mjFrontFile||r.mjCropFile))){
    const hash=createHash('sha256').update(readFileSync(resolve(base,r.file))).digest('hex')
    if(uploads.has('mjref:'+hash))throw Error('Full character sheet in MJ inputs: '+r.id)
  }
  for(const r of styles){
    const hash=createHash('sha256').update(readFileSync(resolve(base,r.file))).digest('hex')
    if(uploads.has('mjref:'+hash))throw Error('Style card duplicates a submitted image')
  }
  return {pairs,files,uploads,verify(){
    for(const [ref,file] of uploads){
      if(inspectFiles([file],base)[0].ref!==ref)throw Error('Missing verified reference receipt: '+file)
    }
  }}
}

export function referenceOptions(s,pair){
  const count=Number(s.scene!==undefined)+Number(s.character!==undefined)
  if(!pair||pair.length!==count+Number(!!s.styleRef))throw Error('Reference count mismatch')
  const options={}
  if(count)options[s.structure?.mode==='edit'?'edit_refs':'image_prompts']=pair.slice(0,count)
  if(s.styleRef)options.style_refs=[pair[count]]
  return options
}

export function checkInputs(s,pair){
  if(!s.structure){
    const expected=referenceOptions(s,pair)
    for(const field of ['image_prompts','style_refs','edit_refs','omni_refs','moodboard']){
      if(JSON.stringify(s.args[field])!==JSON.stringify(expected[field]))throw Error('Unexpected '+field+' for '+s.id)
    }
    if(s.args.thinking||s.args.omni_weight!==undefined||/mjref:|https?:\/\//i.test(s.args.prompt))
      throw Error('Unexpected reference in '+s.id)
    return
  }
  const {args,structure}=s
  const field=structure.mode==='edit'?'edit_refs':'image_prompts'
  if(!pair||pair.length!==(s.character===undefined?1:2)||JSON.stringify(args[field])!==JSON.stringify(pair)
    || args[field==='edit_refs'?'image_prompts':'edit_refs']!==undefined
    || ['style_refs','style_weight','omni_refs','omni_weight','moodboard'].some(k=>k in args))throw Error('Expected authorized scene first, then optional character')
}

export function checkPair(args,pair){
  if(args.edit_refs||args.thinking||!pair||pair.length!==2||!Array.isArray(args.image_prompts)||args.image_prompts.length!==2||
     pair.some((ref,i)=>args.image_prompts[i]!==ref))throw Error('Expected scene then character')
  if(['style_refs','style_weight','omni_refs','omni_weight','moodboard'].some(k=>args[k]!==undefined)
     || /mjref:|https?:\/\/|--(?:sref|sw|oref|ow)\b/i.test(args.prompt)){
    throw Error('Style must be described in words only')
  }
}

// Only an explicitly requested comparison may use an existing style receipt.
// This validation path never uploads a file.
export function checkComparison(plan,pairs,base=process.cwd()){
  if(plan.mjInput!=='compare-abc'||!plan.shots.length||plan.shots.length%3)throw Error('Expected comparison plan')
  for(let i=0;i<plan.shots.length;i+=3){
    const [a,b,c]=plan.shots.slice(i,i+3)
    if(![a,b,c].every((s,j)=>s.id===a.scene+'-'+'ABC'[j]&&s.scene===a.scene&&s.character===a.character&&
      s.args.seed===a.args.seed&&s.args.aspect===a.args.aspect&&s.args.version===a.args.version))throw Error('Unmatched comparison')
    const style=plan.references.find(r=>r.id===a.styleCard&&r.role==='style')
    const ref=style&&inspectFiles([style.file],base)[0].ref
    const {style_refs,style_weight,...plainA}=a.args
    if(!ref||style_refs?.length!==1||style_refs[0]!==ref||!Number.isInteger(style_weight))throw Error('Missing verified A style')
    checkPair(plainA,pairs.get(a.id))
    checkPair(b.args,pairs.get(b.id))
    const {image_prompts,image_weight,...textB}=b.args
    if(a.args.image_weight!==image_weight||!b.args.prompt.startsWith(a.args.prompt)||
      JSON.stringify(textB)!==JSON.stringify(c.args))throw Error('B and C text must match without images')
  }
}
