import { defineTool, slipway, z } from '@thenavidm/slipway'
import { app as upstream } from '../vendor/@thenavidm/midjourney-mcp-cli/dist/app.js'
import { inspectFiles, pageBridge, resolveHandle, upload, recheck, clearAttachments } from './service.mjs'
import { architectureTool } from './architecture.mjs'
import { diagnose } from './diagnose.mjs'
import { trayContext } from '../tray/session.mjs'
import { allowed } from './config.mjs'
import {withSpeed} from './speed.mjs'
import {checkPause,pace,singlePrompt,SUBMIT_MS} from './pacing.mjs'
import {setTimeout as sleep} from 'node:timers/promises'
import {lstatSync} from 'node:fs'

// The MCP server can outlive a settings change. A new grant must not revive
// an old batch. Installation may still perform the offline tools/list handshake.
const switchFile = new URL('../enabled', import.meta.url)
function permission() {
  try {
    const file = lstatSync(switchFile, {bigint:true})
    return file.isFile() ? [file.ino, file.birthtimeNs, file.mtimeNs].join('/') : null
  } catch { return null }
}
const initialPermission = permission()

function checkAccess(){
  checkPause()
  if (!initialPermission || initialPermission !== permission())
    throw Error('WsMJ 授权未开启或已变更，请核对本机应用设置。')
}

async function beforeFallback(signal){
  await sleep(SUBMIT_MS,undefined,{signal})
  checkAccess()
}

function withPermission(tool) {
  return Object.freeze({...tool, async handler(args,ctx) {
    checkAccess()
    const invoke=()=>{checkAccess();return tool.handler(args,ctx)}
    if(tool.spends){
      singlePrompt(args)
      return pace('operation',0,()=>pace('submit',SUBMIT_MS,invoke,ctx.signal),ctx.signal)
    }
    if(tool.name==='download_job')return pace('operation',0,invoke,ctx.signal)
    return invoke()
  }})
}

const files = z.array(z.string().min(1)).min(1).max(4)
  .describe('Paths under this project’s references/ folder. PNG, JPEG or WebP, up to 12 MiB each. Order is preserved.')
const input = z.object({files})

function connection(ctx) {
  if (ctx.config.origin !== 'https://www.midjourney.com' ||
      ctx.config.cdpUrl !== 'http://127.0.0.1:9222' || ctx.config.autoLaunch)
    throw Error('Use the existing WsMJ browser. Set MIDJOURNEY_CHROME_LAUNCH=0.')
  return ctx.client.transport
}

const additions = [
  architectureTool,
  defineTool({
    name:'inspect_uploads', title:'Inspect local image references',
    description:'Check local images and saved reference receipts. Offline. No uploads or generation.',
    risk:'read', openWorld:false, input,
    handler:({files})=>({results:inspectFiles(files)})
  }),
  defineTool({
    name:'upload_images', title:'Upload local references to Midjourney',
    description:'Upload explicitly authorized reference images using the Midjourney Attachments UI. Returns local mjref: handles for image_prompts only when all originals were verified. Never submits a job. Do not automatically resubmit incomplete uploads.',
    risk:'write', requireConfirm:true, consequence:'sends local images to the signed-in Midjourney account',
    summary:args=>'upload '+args.files.length+' authorized reference image(s) to Midjourney',
    preview:({files})=>inspectFiles(files), input:input.extend({clearExisting:z.boolean().optional().describe('Detach previous images from an empty prompt before uploading')}), timeoutMs:550000,
    handler:({files,clearExisting},ctx)=>upload(files,pageBridge(connection(ctx)),{signal:ctx.signal,clearExisting})
  }),
  defineTool({
    name:'clear_attachments', title:'Detach stale Midjourney image references',
    description:'Detach loaded images from the dedicated composer only when its text is empty. Never delete library assets or submit jobs.',
    risk:'write', requireConfirm:true, consequence:'detaches current image references from an empty prompt',
    summary:()=>'Detach images from the empty Midjourney composer',
    input:z.object({}),handler:(_,ctx)=>clearAttachments(pageBridge(connection(ctx)),{signal:ctx.signal})
  }),
  defineTool({
    name:'verify_uploads', title:'Recheck previously uploaded originals',
    description:'Recheck the original images in saved receipts in the existing MJ tab, without resending any file. Stops on access denial.',
    risk:'write', idempotent:true, summary:args=>'check '+args.files.length+' original(s) and update local receipts',
    input,timeoutMs:550000,
    handler:({files},ctx)=>recheck(files,pageBridge(connection(ctx)),{signal:ctx.signal})
  }),
  defineTool({
    name:'attachment_status', title:'Inspect the Midjourney attachment panel',
    description:'Check visible attachment state, dimensions and mode, without returning account details or sending a file.',
    risk:'read', input:z.object({}), handler:(_,ctx)=>diagnose(connection(ctx))
  }),
  defineTool({
    name:'attachment_screenshot', title:'Save a local screenshot of the attachment panel',
    description:'Capture only the open MJ Attachments panel to .local/mj-diagnostics for troubleshooting. May contain thumbnails. No upload.',
    risk:'write', input:z.object({}), handler:(_,ctx)=>diagnose(connection(ctx),true)
  })
]

// Preserve the installed tool's schema, confirmation, pricing and submission path.
// Only materialize local handles at the boundary, never in a brief or an audit log.
export function withReferences(tool, resolve = resolveHandle) {
  if (!['imagine','submit_imagine'].includes(tool.name)) return tool
  return Object.freeze({...tool,
    description:tool.description+' WsMJ also accepts verified mjref: handles from upload_images in image_prompts, style_refs or omni_refs.',
    async handler(args,ctx) {
      const links = new Map()
      const mapped = {...args}
      for (const field of ['image_prompts','style_refs','omni_refs']) {
        if (!args[field]) continue
        mapped[field] = args[field].map(value => {
          if (!value.startsWith('mjref:')) return value
          const url = resolve(value)
          links.set(url,value)
          return url
        })
      }
      if (!links.size) return tool.handler(args,ctx)
      const redact = text => {
        for (const [url,ref] of links) text = text.replaceAll(url,ref)
        return text
      }
      try {
        const result = await tool.handler(mapped,ctx)
        return JSON.parse(redact(JSON.stringify(result)))
      } catch (e) {
        e.message = redact(e.message)
        throw e
      }
    }
  })
}

const tools=[...upstream.definition.tools.map(t=>withReferences(t)), ...additions].filter(t=>allowed.includes(t.name))
  .map(t=>withSpeed(t,process.env.WSMJ_BATCH_SPEED==='1',undefined,beforeFallback))
  .map(withPermission)
for(const tool of tools){
  const generation=['imagine','submit_imagine','submit_architecture'].includes(tool.name)
  if(tool.risk==='destructive'||Boolean(tool.spends)!==generation||(generation&&!tool.requireConfirm))
    throw Error('Unexpected WsMJ tool policy: '+tool.name)
}

export const app = slipway({...upstream.definition,
  context:trayContext,
  tools,
  instructions:upstream.instructions+' Upload only explicitly authorized non-client images from references/. Never submit on partial upload, verification failure or user cancellation.'
})
