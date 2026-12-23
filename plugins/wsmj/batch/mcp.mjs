import {spawn} from 'node:child_process'
import {createInterface} from 'node:readline'
import {allowed,environment} from '../upload/config.mjs'
import {resolve} from 'node:path'

export const scrub = value => String(value).replace(/https?:\/\/[^\s"']+/gi,'[link]').slice(0,700)
export async function connect({downloadOnly=false}={}){
  const entry=resolve('upload/server.mjs')
  const env={...process.env,...environment,WSMJ_BATCH_SPEED:'1'}
  const child=spawn(process.execPath,[entry],{windowsHide:true,stdio:['pipe','pipe','ignore'],env})
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]()
  let id=0
  const send=(method,params,id)=>child.stdin.write(JSON.stringify({jsonrpc:'2.0',method,params,id})+'\n')
  const close=()=>{child.stdin.end();setTimeout(()=>child.kill(),2500).unref()}
  // One stdio request at a time. Concurrency is in the MJ queue.
  async function rpc(method,params){
    const timeout=setTimeout(()=>child.kill(),720000)
    try{
      send(method,params,++id)
      while(true){
        const {value,done}=await lines.next()
        if(done)throw Error('MCP disconnected, check state before continuing')
        const msg=JSON.parse(value)
        if(msg.id!==id)continue
        if(msg.error)throw Error(scrub(msg.error.message))
        return msg.result
      }
    }finally{clearTimeout(timeout)}
  }
  async function call(name,args={}){
    if(downloadOnly&&!['whoami','download_job'].includes(name))throw Error('Download connection cannot call '+name)
    if(!allowed.includes(name))throw Error('Tool not enabled: '+name)
    const r=await rpc('tools/call',{name,arguments:args})
    if(r.isError)throw Error(scrub(r.content[0].text))
    return r.structuredContent??JSON.parse(r.content[0].text)
  }
  try{
    await rpc('initialize',{protocolVersion:'2025-06-18',capabilities:{},clientInfo:{name:'WsMJ-batch',version:'1.0.0'}})
    send('notifications/initialized',{})
    const who=await call('whoami')
    if(!who.signed_in)throw Error('MJ signed out')
    return {call,close}
  }catch(err){close();throw err}
}
