import { setTimeout as delay } from 'node:timers/promises'

function denied(message) {
  return Object.assign(Error(message), {blocked:true})
}

async function readStream(session, stream, limit = Infinity) {
  const chunks = []
  let bytes = 0
  for (;;) {
    const part = await session.send('IO.read', {handle:stream, size:Math.min(512*1024, limit-bytes)})
    const chunk = Buffer.from(part.data, part.base64Encoded ? 'base64' : 'utf8')
    chunks.push(chunk)
    bytes += chunk.length
    if (part.eof || bytes >= limit) return Buffer.concat(chunks)
    if (!chunk.length) throw Error('CDN stream stalled')
  }
}

// Browser-managed GET in the existing frame. No new target, activation,
// window creation, navigation, external HTTP client, or URL rewriting.
export async function readAsset(session, url, origin, pause = delay) {
  const {frameTree:{frame}} = await session.send('Page.getFrameTree')
  if (new URL(frame.url).origin !== origin) throw denied('MJ 页面已变化，已停止下载。')
  for (const ms of [0, 2000, 5000, 10000]) {
    if (ms) await pause(ms)
    const {resource:r} = await session.send('Network.loadNetworkResource', {
      frameId:frame.id, url, options:{disableCache:true, includeCredentials:true}
    })
    try {
      const headers = Object.fromEntries(Object.entries(r.headers ?? {}).map(([k,v])=>[k.toLowerCase(), v]))
      const mimeType = (headers['content-type'] ?? '').split(';')[0].trim().toLowerCase()
      if (headers['cf-mitigated'] === 'challenge' || r.httpStatusCode === 401)
        throw denied('CDN 验证或访问受限，已停止。')
      if (r.httpStatusCode === 403) {
        // If Chrome does not expose a refusal body we cannot rule out a block.
        if (!r.stream) throw denied('CDN 403，无法确认拒绝原因，已停止。')
        const body = (await readStream(session, r.stream, 32768)).toString('utf8')
        if (/captcha|cf-chl|challenge-platform|verify (?:you|that)|just a moment|access[ _-]?denied|permission[ _-]?denied|not authorized|request blocked|signaturedoesnotmatch|expiredtoken|request has expired|invalid signature|sign in to continue|安全验证|权限不足|访问被拒/i.test(body))
          throw denied('CDN 403，访问受限，已停止。')
        continue
      }
      if (!r.success || r.httpStatusCode !== 200 || !r.stream)
        throw Error('后台下载未完成，未打开新标签页。HTTP ' + (r.httpStatusCode ?? 'unknown'))
      if (!/^(image|video)\//.test(mimeType)) throw denied('CDN 未返回媒体文件，已停止。')
      const bytes = await readStream(session, r.stream)
      if (!bytes.length) throw Error('CDN 返回空文件。')
      return {base64:bytes.toString('base64'), mimeType}
    } finally {
      if (r.stream) await session.send('IO.close', {handle:r.stream}).catch(()=>{})
    }
  }
  throw denied('CDN 403，已达到原图重读上限。')
}
