// Exercise the project MCP entry over stdio. No upload or generation calls.
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { allowed } from './config.mjs'
import { strict as assert } from 'node:assert'
import { resolve } from 'node:path'

const entry=resolve('upload/server.mjs')
const server = spawn(process.execPath,[entry],{
  windowsHide:true, stdio:['pipe','pipe','inherit'],env:{
    ...process.env,
    MIDJOURNEY_CHROME_LAUNCH:'0', MIDJOURNEY_CONFIRM:'model',
    MIDJOURNEY_READ_ONLY:'0', MIDJOURNEY_ALLOW_DESTRUCTIVE:'0',
    MIDJOURNEY_CHROME_PROFILE:resolve('.local/chrome-profile')
  }
})
const lines = createInterface({input:server.stdout})[Symbol.asyncIterator]()
let id=0
function send(method,params,id){
  server.stdin.write(JSON.stringify({jsonrpc:'2.0',id,method,params})+'\n')
}
async function request(method,params) {
  send(method,params,++id)
  while(true) {
    const {done,value}=await lines.next()
    assert.ok(!done,'MCP process stopped')
    const response=JSON.parse(value)
    if(response.id!==id)continue
    assert.ok(!response.error,'MCP failure: '+method)
    return response.result
  }
}
const timer=setTimeout(()=>server.kill(),120000)
try {
  await request('initialize',{protocolVersion:'2025-06-18',capabilities:{},clientInfo:{name:'wsmj-attachment-check',version:'1.0.0'}})
  send('notifications/initialized',{})
  const {tools} = await request('tools/list',{})
  for(const name of allowed) {
    assert.ok(allowed.includes(name) && tools.some(t=>t.name===name),name)
  }
  assert.ok(tools.find(t=>t.name==='upload_images').inputSchema.properties.confirm)
  console.log('MCP handshake, upload guard and project allowlist OK')
  const files=process.argv.slice(2)
  if (files.length) {
    const response=await request('tools/call',{name:'verify_uploads',arguments:{files}})
    assert.ok(!response.isError, 'verify_uploads failed')
    const result=response.structuredContent ?? JSON.parse(response.content[0].text)
    console.log(result.results.map(({index,state,width,height,attempts})=>({index,state,width,height,attempts})))
    assert.equal(result.complete,true)
  }
} finally {
  clearTimeout(timer)
  server.stdin.end()
  setTimeout(()=>server.kill(),3000).unref()
}
