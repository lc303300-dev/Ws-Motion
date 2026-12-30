import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync, mkdirSync, statSync, realpathSync, lstatSync, renameSync, unlinkSync } from 'node:fs'
import { resolve, relative, isAbsolute, join, extname, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { setTimeout as delay } from 'node:timers/promises'
import { attachments } from './attachments.mjs'
import { isAsset, readImage, verifyImage } from './cdn.mjs'

const root = fileURLToPath(new URL('../', import.meta.url))
const types = new Map([['.jpg','image/jpeg'],['.jpeg','image/jpeg'],['.png','image/png'],['.webp','image/webp']])
export const handle = /^mjref:([a-f0-9]{64})$/

function prepare(path, base) {
  const dir = resolve(base, 'references')
  if (!path || /^(?:[\\/]{2}|[a-z]+:\/\/)/i.test(path)) throw Error('invalid_local_path')
  const file = resolve(base, path)
  const name = relative(dir, file)
  if (!name || isAbsolute(name) || name.split(sep).includes('..') || name.includes(':') ||
      lstatSync(dir).isSymbolicLink() || relative(realpathSync(dir), realpathSync(file)) !== name) {
    throw Error('outside_references')
  }
  const stat = statSync(file)
  if (!stat.isFile() || stat.nlink !== 1 || stat.size < 12 || stat.size > 12 * 1024 * 1024) throw Error('invalid_file_or_size')
  const ext = extname(file).toLowerCase()
  const data = readFileSync(file)
  const mime = data.subarray(0,8).toString('hex') === '89504e470d0a1a0a' ? 'image/png'
    : data.subarray(0,3).toString('hex') === 'ffd8ff' ? 'image/jpeg'
    : data.toString('ascii',0,4) === 'RIFF' && data.toString('ascii',8,12) === 'WEBP' ? 'image/webp' : null
  if (!mime || types.get(ext) !== mime || data.length !== stat.size) throw Error('invalid_image')
  const key = createHash('sha256').update(data).digest('hex')
  return { key, data, mime, ext }
}

function recordFile(key, base) {
  return join(base, '.local', 'mj-uploads', key + '.json')
}

function cached(key, base) {
  try { return JSON.parse(readFileSync(recordFile(key, base), 'utf8')) }
  catch (e) { if (e.code !== 'ENOENT') throw Error('invalid_receipt') }
}

export function resolveHandle(token, base = root) {
  const key = handle.exec(token)?.[1]
  const record = key && cached(key, base)
  if (record?.state !== 'ready' || !isAsset(record.url)) throw Error('reference_not_ready')
  return record.url
}

export function prepareBatch(files, base = root) {
  if (!Array.isArray(files) || files.length < 1 || files.length > 4) throw Error('expected_1_to_4_files')
  const batch = files.map(file => prepare(file, base))
  if (new Set(batch.map(f => f.key)).size !== batch.length) throw Error('duplicate_image')
  return batch
}

export function inspectFiles(files, base = root) {
  return prepareBatch(files, base).map(({key, mime, data}, index) => {
    const saved = cached(key, base)
    const ready = saved?.state === 'ready' && isAsset(saved?.url)
    return {index, mime, bytes:data.length, state:saved?.state || 'local',
      ...(ready ? {ref:'mjref:'+key, width:saved.width, height:saved.height} : {})}
  })
}

// Read existing receipts only. Never fall back to sending the local file.
export async function recheck(files, page, {base = root, signal} = {}) {
  const results = []
  for (const [index, {key}] of prepareBatch(files,base).entries()) {
    const prior = cached(key,base)
    if (!isAsset(prior?.url)) {
      results.push({index,state:prior?.state || 'not_uploaded',review_required:true})
      break
    }
    const info = await verifyImage(prior.url,page.read,{signal})
    const expected = prior.expected || {width:prior.width,height:prior.height}
    if (info.state === 'ready' && expected.width && (info.width !== expected.width || info.height !== expected.height))
      info.state = 'dimension_mismatch'
    const receipt = recordFile(key,base)
    const tmp = receipt + '.' + process.pid + '.verify'
    writeFileSync(tmp, JSON.stringify({...prior,...info,expected,checkedAt:new Date().toISOString()}), {mode:0o600,flag:'wx'})
    renameSync(tmp,receipt)
    results.push({index,...info,...(info.state === 'ready' ? {ref:'mjref:'+key} : {})})
    if (info.state !== 'ready') break
  }
  return {complete:results.length === files.length && results.every(r=>r.ref),results}
}

export function pageBridge(transport) {
  const call = (fn, ...values) =>
    transport.evaluateInPage('(' + fn.toString() + ')(...' + JSON.stringify(values) + ')')
  return {
    ui: (action, payload) => call(attachments, action, payload),
    read: (url, retry) => call(readImage, url, retry)
  }
}

async function waitFor(page, action, signal) {
  for (let i = 0; i < 75; ++i) {
    signal?.throwIfAborted()
    const result = await page.ui(action)
    if (result?.error === 'existing_attachments' && action === 'open' && i < 3) {
      await delay(250,undefined,{signal})
      continue
    }
    if (result?.error) throw Error(result.error)
    if (!result?.opening && !result?.waiting) return result
    await delay(400, undefined, {signal})
  }
  throw Error('attachment_timeout')
}

let busy = false
async function withPanelLock(base, run) {
  if (busy) throw Error('upload_already_running')
  const dir = join(base, '.local', 'mj-uploads')
  mkdirSync(dir, {recursive:true, mode:0o700})
  const lock = join(dir,'active.lock')
  try { writeFileSync(lock, String(process.pid), {flag:'wx', mode:0o600}) }
  catch { throw Error('upload_already_running_or_needs_review') }
  busy = true
  try { return await run() } finally { busy = false; unlinkSync(lock) }
}

export function clearAttachments(page,{base=root,signal}={}) {
  return withPanelLock(base,()=>waitFor(page,'clear',signal))
}

export async function upload(files, page, {base = root, signal, clearExisting=false} = {}) {
  const batch = prepareBatch(files, base)
  const results = []
  return withPanelLock(base,async()=>{
    for (const [index, image] of batch.entries()) {
      signal?.throwIfAborted()
      const {key, mime, ext, data} = image
      const prior = cached(key, base)
      const ref = 'mjref:' + key
      if (prior) {
        if (prior.state !== 'ready' || !isAsset(prior.url)) {
          results.push({ index, state: prior.state, review_required:true })
          break
        }
        results.push({ index, state:'ready', ref, reused:true, width:prior.width, height:prior.height })
        continue
      }
      const receipt = recordFile(key, base)
      let sent = false
      let record = {state:'pending'}
      const save = () => {
        const tmp = receipt + '.' + process.pid + '.tmp'
        writeFileSync(tmp, JSON.stringify({...record, checkedAt:new Date().toISOString()}), {mode:0o600,flag:'wx'})
        renameSync(tmp,receipt)
      }
      try {
        const ready = await waitFor(page, 'open', signal).catch(async error=>{
          if (!clearExisting || index!==0 || error.message!=='existing_attachments') throw error
          await waitFor(page,'clear',signal)
          return waitFor(page,'open',signal)
        })
        if (!ready?.ready) throw Error('attachments_unavailable')
        // Exclusive receipt before dispatch. A crash cannot cause an automatic second upload.
        writeFileSync(receipt, JSON.stringify(record), {flag:'wx',mode:0o600})
        sent = true
        const sentInfo = await page.ui('send', {name:'reference-'+(index+1)+ext,mime,data:data.toString('base64')})
        if (!sentInfo?.dispatched) throw Error(sentInfo?.error || 'dispatch_unknown')
        const asset = await waitFor(page, 'reference', signal)
        if (!isAsset(asset.url)) throw Error('unverified_asset')
        record = {state:'uploaded_unverified',url:asset.url,expected:{width:sentInfo.width,height:sentInfo.height}}
        save()
        const check = await verifyImage(asset.url, page.read, {signal})
        if (check.state === 'ready' && (check.width !== sentInfo.width || check.height !== sentInfo.height))
          check.state = 'dimension_mismatch'
        record = {...record, ...check}
        save()
        if (check.state !== 'ready') {
          results.push({index,...check,review_required:true})
          break
        }
        const item = {index, ...check, ref, reused:false}
        results.push(item)
        const cleanup = await page.ui('remove', {url:asset.url}).catch(() => null)
        if (!cleanup?.detached) { item.cleanup_required = true; break }
        await delay(250)
      } catch (e) {
        const reason = /^[a-z_]{3,48}$/.test(e.message) ? e.message : 'upload_interrupted'
        if (sent && record.state === 'pending') { record.state = 'needs_review'; save() }
        results.push({index,state:sent ? record.state : 'not_sent',reason,review_required:sent})
        break
      }
    }
    const complete = results.length === batch.length && results.every(item => item.ref)
    return {complete, results, ...(complete ? {image_prompts:results.map(item => item.ref)} : {})}
  })
}
