import {setTimeout as delay} from 'node:timers/promises'
import {fastAllowed} from './speed.mjs'
import {listJobs} from '../vendor/@thenavidm/midjourney-mcp-cli/dist/api/jobs.js'

// Executed in the existing project tab. Match the UI's own drag references,
// never infer an original link from a thumbnail or touch unrelated attachments.
export async function editPanel(urls,text,commit,hashes){
  const stop=()=>location.origin!=='https://www.midjourney.com'||
    /just a moment|access denied|security verification|verify you are human/i.test(document.title)||
    document.querySelector('iframe[src*="challenges.cloudflare.com"],a[href*="sign-in"]')
  const fail=reason=>{throw Error(reason)}
  const tick=async()=>{await new Promise(r=>setTimeout(r,260));if(stop())fail('verification_required')}
  if(stop())fail('verification_required')
  const prompt=document.querySelector('textarea[aria-label="Prompt"]')
  const toggle=document.querySelector('button[aria-label^="Attachments"]')
  if(!prompt||!toggle||prompt.disabled||prompt.value)fail('composer_not_empty_or_missing')
  if(toggle.getAttribute('aria-expanded')==='false'){toggle.click();await tick()}
  const dialog=document.querySelector('[role=dialog][aria-label="Attachments"]')
  if(!dialog)fail('attachments_unavailable')
  const groups=()=>[...dialog.querySelectorAll('[role=group][aria-label^="Image "]')]
  const id=img=>{
    if(!img)return ''
    const transfer=new DataTransfer()
    const drag=type=>img.dispatchEvent(new DragEvent(type,{bubbles:true,dataTransfer:transfer}))
    drag('dragstart')
    const url=transfer.getData('application/x-midjourney-prompt-reference')
    const item=transfer.getData('application/json/internal')
    drag('dragend')
    if(url)return url
    // Upload cards expose a content hash. Use it only to locate the card.
    // After clicking, verify the exact original URL again on the selected image.
    if(item&&img.matches('[role=listitem] [draggable=true]')){
      try{return JSON.parse(item).id}catch{return ''}
    }
    return ''
  }
  const matches=()=>{
    const row=groups()
    return row.length===urls.length&&row.every((g,i)=>id(g.querySelector('img'))===urls[i])
  }
  if(groups().length&&!matches())fail('unrelated_attachments')
  if(!groups().length){
    if(dialog.querySelector('button[aria-label^="Remove "]'))fail('unrelated_attachments')
    const cards=[...dialog.querySelectorAll('[role=listitem] [draggable=true]')]
    const match=(card,i)=>{
      const key=id(card)
      return key===urls[i]||!!hashes?.[i]&&key===hashes[i]
    }
    const found=urls.map((url,i)=>cards.find(c=>match(c,i)))
    if(found.includes(undefined))fail('verified_upload_not_visible')
    for(const [i,card] of found.entries()){
      if(!card.isConnected||prompt.value||stop()||!match(card,i))fail('composer_changed')
      card.click()
      await tick()
      if(groups().length!==i+1)fail('select_upload_manually')
    }
  }
  if(!matches())fail('attachment_order_changed')
  const control=(i,kind)=>groups()[i]?.querySelector('button[aria-label="'+(kind==='edit'?'Edit Image '+(i+1)+' with prompt':'Use Image '+(i+1)+' as inspiration')+'"]')
  for(let i=0;i<urls.length;i++){
    const edit=control(i,'edit')
    if(!edit||edit.disabled)fail('edit_unavailable')
    if(edit.getAttribute('aria-pressed')==='false'){edit.click();await tick()}
    const insp=control(i,'inspiration')
    if(insp?.getAttribute('aria-pressed')==='true'){insp.click();await tick()}
  }
  const validated=()=>!stop()&&matches()&&urls.every((_,i)=>
    control(i,'edit')?.getAttribute('aria-pressed')==='true'&&control(i,'inspiration')?.getAttribute('aria-pressed')==='false')
  if(!validated()||prompt.value)fail('unverified_edit_mode')
  if(!commit)return {verified:urls.length}
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(prompt,text)
  prompt.dispatchEvent(new Event('input',{bubbles:true}))
  await tick()
  const send=[...prompt.parentNode.parentNode.parentNode.querySelectorAll('button')].filter(b=>b.textContent.trim()==='Submit')
  if(send.length!==1||send[0].disabled||send[0].getAttribute('aria-busy')==='true'||!prompt.isConnected||
    prompt.value!==text||!validated())fail('composer_changed_before_send')
  send[0].click()
  return {verified:urls.length,clicked:true}
}

export async function submitEdit(client,urls,text,body,signal,{history=listJobs,wait=delay,hashes=[]}={}){
  if(client.config.origin!=='https://www.midjourney.com'||client.config.autoLaunch||
    client.config.cdpUrl!=='http://127.0.0.1:9222')throw Error('Use existing WsMJ browser')
  const recent=async()=>(await history(client,{limit:25})).jobs
  const before=new Set((await recent()).map(j=>j.id))
  signal?.throwIfAborted()
  if(!fastAllowed())text=text.replace(/ --(?:fast|turbo)$/i,' --relax')
  const result=await client.transport.evaluateInPage('('+editPanel.toString()+')('+JSON.stringify(urls)+','+JSON.stringify(text)+',true,'+JSON.stringify(hashes)+')')
  if(!result?.clicked)throw Error('Edit submission unknown. Check original job, do not resubmit.')
  for(const ms of [1200,2200,4000,6000,9000,12000]){
    await wait(ms,undefined,{signal})
    const hits=(await recent()).filter(j=>!before.has(j.id)&&j.prompt?.includes(body))
    if(hits.length>1)throw Error('Ambiguous new jobs. Check library, do not resubmit.')
    if(hits.length===1)return {jobIds:[hits[0].id],speed:text.endsWith(' --relax')?'relax':'fast'}
  }
  throw Error('No matching job yet. Check library, do not resubmit.')
}
