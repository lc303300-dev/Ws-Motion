import { setTimeout as delay } from 'node:timers/promises'

export function isAsset(url) {
  return typeof url === 'string' &&
    /^https:\/\/cdn\.midjourney\.com\/u\/[a-z0-9-]+\/[a-z0-9_-]+\.(png|jpe?g|webp|gif)$/i.test(url)
}

// This function is serialized for the existing MJ tab. No mutation, redirects,
// URL rewriting or authentication changes during a retry.
export async function readImage(url, retry = false) {
  if (location.origin !== 'https://www.midjourney.com' ||
      new URL(url).origin !== 'https://cdn.midjourney.com' ||
      /just a moment|access denied|security verification|verify you are human/i.test(document.title) ||
      document.querySelector('iframe[src*="challenges.cloudflare.com"]')) return { blocked: true }
  // Prefer a normal image load from the MJ page. Some assets render correctly
  // in the browser but disallow a separate programmatic cross-origin fetch.
  if (!retry) {
    const original = new Image()
    original.src = url
    const decoded = await Promise.race([
      original.decode().then(() => true, () => false),
      new Promise(resolve => setTimeout(() => resolve(null), 12000))
    ])
    if (decoded) return { width:original.naturalWidth, height:original.naturalHeight, decoded:true }
    if (decoded === null) return { status:0 }
  }
  const response = await fetch(url, {
    method: 'GET', credentials: 'omit', redirect: 'error', cache: 'no-store',
    signal: AbortSignal.timeout(15000)
  })
  const status = response.status
  const type = response.headers.get('content-type') || ''
  if (!response.ok || !type.startsWith('image/')) {
    const body = (await response.text()).slice(0, 32768)
    const blocked = response.headers.get('cf-mitigated') === 'challenge' ||
      /captcha|cf-chl|challenge-platform|verify (?:you|that)|just a moment|access[ _-]?denied|permission[ _-]?denied|not authorized|request blocked|signaturedoesnotmatch|expiredtoken|request has expired|invalid signature|sign in to continue|安全验证|权限不足|访问被拒/i.test(body)
    return { status, blocked }
  }
  const blob = await response.blob()
  const image = await createImageBitmap(blob)
  const info = { status, width: image.width, height: image.height, bytes: blob.size }
  image.close()
  return info
}

export async function verifyImage(url, read, { signal, pause = delay, previous403 = false } = {}) {
  if (!isAsset(url)) throw Error('invalid_asset')
  const attempts = []
  for (const ms of previous403 ? [2000, 5000, 10000] : [0, 2000, 5000, 10000]) {
    if (ms) await pause(ms, undefined, { signal })
    signal?.throwIfAborted()
    let info
    try { info = await read(url, ms !== 0) } catch { return { state: 'read_error', attempts } }
    attempts.push(info?.decoded ? 'decoded' : info?.status ?? 0)
    if (info?.blocked || info?.status === 401) return { state: 'blocked', attempts }
    if (info?.status === 403) continue
    if ((info?.decoded || (info?.status === 200 && info.bytes > 0)) && info.width > 0 && info.height > 0) {
      return { state: 'ready', attempts, width: info.width, height: info.height }
    }
    return { state: 'unverified', attempts }
  }
  return { state: 'cdn_403', attempts }
}
