#!/usr/bin/env bun
import {environment} from './config.mjs'
Object.assign(process.env, environment)
process.argv[1] = 'midjourney-mcp'
const {app} = await import('./app.mjs')
process.stdin.once('end', async () => {
  const {client} = await app.context()
  client.close()
})
await app.main()
