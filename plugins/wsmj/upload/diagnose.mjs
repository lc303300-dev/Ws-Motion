import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

function panelInfo() {
  if (location.origin !== 'https://www.midjourney.com' ||
      /just a moment|access denied|verify you are human/i.test(document.title) ||
      document.querySelector('iframe[src*="challenges.cloudflare.com"]')) return {blocked:true}
  const dialog = document.querySelector('[role=dialog][aria-label=Attachments]')
  const prompt = document.querySelector('textarea[aria-label="Prompt"]')
  const notices = [...document.querySelectorAll('[role=alert],[role=status],[aria-live=assertive],[data-sonner-toast]')]
    .map(el=>el.innerText||'').filter(t=>/error|failed|invalid|not supported|incompatible|cannot|unable|relax mode/i.test(t))
    .map(t=>t.replace(/https?:[^\s]+|\S+@\S+/gi,'[…]').slice(0,180)).slice(0,3)
  const state = {hasText:!!prompt?.value, notices}
  if (!dialog) return {open:false,...state}
  const rect = dialog.getBoundingClientRect()
  const x = Math.max(0, Math.ceil(rect.left)), y = Math.max(0, Math.ceil(rect.top))
  const width = Math.floor(Math.min(innerWidth,rect.right)) - x
  const height = Math.floor(Math.min(innerHeight,rect.bottom)) - y
  const items = [...dialog.querySelectorAll('[role=group][aria-label^="Image "]')].map(group => {
    const img = group.querySelector('img')
    return {
      inspiration: !!group.querySelector('[aria-label^="Use Image"][aria-pressed=true]'),
      edit: !!group.querySelector('[aria-label^="Edit Image"][aria-pressed=true]'),
      loaded: !!img?.naturalWidth && img.src.startsWith('https://cdn.midjourney.com/u/'),
      size:[img?.naturalWidth, img?.naturalHeight]
    }
  })
  return {open:true, ...state, items, clip:{x:x+scrollX, y:y+scrollY, width, height, scale:1}}
}

export async function diagnose(transport, screenshot=false) {
  const inspect = () => transport.evaluateInPage('('+panelInfo+')()')
  const {clip,...info} = await inspect()
  if (!screenshot || !clip || clip.width <= 0 || clip.height <= 0) return info
  const session = await transport.originSession()
  const snap = await session.send('Page.captureScreenshot',{format:'png',clip,fromSurface:true})
  if (JSON.stringify((await inspect()).clip) !== JSON.stringify(clip)) throw Error('panel_changed')
  const dir = fileURLToPath(new URL('../.local/mj-diagnostics/',import.meta.url))
  mkdirSync(dir, {recursive:true})
  info.file = join(dir,'attachments-'+Date.now()+'.png')
  writeFileSync(info.file,Buffer.from(snap.data,'base64'),{flag:'wx',mode:0o600})
  return info
}
