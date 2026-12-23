import {allowed, environment} from './config.mjs'
import {readFileSync} from 'node:fs'
Object.assign(process.env, environment)
const {app} = await import('./app.mjs')
const name = process.argv[2]
if (!allowed.includes(name)) throw Error('Unknown WsMJ tool')
const args = JSON.parse(readFileSync(0, 'utf8'))
try {
  const result = await app.invoke(name, args, {surface:'cli'})
  console.log(JSON.stringify(result))
} finally {
  const {client} = await app.context()
  client.close()
}
