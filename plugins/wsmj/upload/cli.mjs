#!/usr/bin/env bun
import { fileURLToPath } from 'node:url'
import { app } from './app.mjs'

const root = fileURLToPath(new URL('../', import.meta.url))
process.chdir(root)
process.env.MIDJOURNEY_CHROME_LAUNCH = '0'
process.env.MIDJOURNEY_AUDIT_LOG ??= fileURLToPath(new URL('../logs/changes.jsonl',import.meta.url))
const [cmd, ...args] = process.argv.slice(2)
const commands = new Map([
  ['status','attachment_status'], ['screenshot','attachment_screenshot'],
  ['inspect','inspect_uploads'], ['upload','upload_images'], ['verify','verify_uploads']
])
if (!commands.has(cmd)) {
  console.error('bun upload/cli.mjs status | screenshot | inspect FILE... | upload --confirm FILE... | verify FILE...')
  process.exitCode = cmd === '--help' ? 0 : 2
} else {
  try {
    const confirm = cmd === 'upload' && args[0] === '--confirm'
    const values = ['status','screenshot'].includes(cmd) ? {} :
      {files:confirm ? args.slice(1) : args,...(confirm ? {confirm:true} : {})}
    const result = await app.invoke(commands.get(cmd),values,{surface:'cli'})
    console.log(JSON.stringify(result,null,2))
    if (result.complete === false || result.blocked) process.exitCode = 1
  } catch (error) {
    console.error(error.message.replace(/https?:\/\/\S+/g,'[link]'))
    process.exitCode = 1
  } finally {
    const ctx = await app.context()
    ctx.client.close()
  }
}
