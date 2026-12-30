// This function runs in the plugin's Midjourney tab. No private upload API,
// no credentials, and no interaction with the Imagine submit control.
export async function attachments(action, payload) {
  if (location.origin !== 'https://www.midjourney.com' ||
      /just a moment|access denied|security verification|verify you are human/i.test(document.title) ||
      document.querySelector('iframe[src*="challenges.cloudflare.com"],a[href*="sign-in"]')) {
    return { error: 'authentication_required' }
  }
  const toggle = document.querySelector('button[aria-label^="Attachments"]')
  const dialog = document.querySelector('[role="dialog"][aria-label="Attachments"]')
  if ((action === 'open' || action === 'clear') && !dialog && toggle?.getAttribute('aria-expanded') === 'false') {
    toggle.click()
    return { opening: true }
  }
  if (!dialog) return { error: 'attachments_unavailable' }
  const groups = [...dialog.querySelectorAll('[role="group"][aria-label^="Image "]')]
  const count = groups.length
  if (action === 'clear') {
    const prompt = document.querySelector('textarea[aria-label="Prompt"]')
    const row = () => [...dialog.querySelectorAll('[role="group"][aria-label^="Image "]')]
    const snapshot = groups.map(g => g.querySelector('img')?.src)
    const remove = (g,i) => g.querySelector('button[aria-label="Remove Image '+(i+1)+'"]')
    const safe = () => prompt?.isConnected && !prompt.disabled && !prompt.value &&
      dialog.isConnected && !document.querySelector('iframe[src*="challenges.cloudflare.com"],a[href*="sign-in"]')
    if (!safe()) return {error:'composer_not_empty_or_missing'}
    if (groups.some((g,i) => !snapshot[i]?.startsWith('https://cdn.midjourney.com/u/') ||
      !g.querySelector('img').naturalWidth || !remove(g,i) || remove(g,i).disabled))
      return {error:'attachment_unavailable'}
    for (let i=count-1; i>=0; i--) {
      const current = row()
      if (!safe() || current.length!==i+1 || current.some((g,j)=>g.querySelector('img')?.src!==snapshot[j]))
        return {error:'attachment_changed'}
      const button = remove(current[i],i)
      if (!button || button.disabled) return {error:'attachment_unavailable'}
      button.click()
      for (let n=0; n<20 && row().length===i+1; n++) await new Promise(r=>setTimeout(r,75))
    }
    if (!safe() || row().length || dialog.querySelector('button[aria-label^="Remove "]'))
      return {error:'attachment_clear_unconfirmed'}
    return {detached:count,remaining:0}
  }
  if (action === 'close') {
    if (count === 0 && toggle?.getAttribute('aria-expanded') === 'true') toggle.click()
    return { count }
  }
  if (action === 'reference' || action === 'remove') {
    if (!count) return { waiting: true }
    if (count !== 1) return { error: 'unexpected_attachments' }
    const group = groups[0]
    const inspiration = group.querySelector('button[aria-label="Use Image 1 as inspiration"]')
    if (!inspiration) return { error: 'inspiration_unavailable' }
    if (action === 'reference' && inspiration.getAttribute('aria-pressed') === 'false') {
      inspiration.click()
      return { waiting: true }
    }
    if (inspiration.getAttribute('aria-pressed') !== 'true') return { waiting: true }
    const edit = group.querySelector('button[aria-label="Edit Image 1 with prompt"]')
    if (action === 'reference' && edit?.getAttribute('aria-pressed') === 'true') {
      edit.click()
      return { waiting: true }
    }
    const image = group.querySelector('img')
    if (!image) return { waiting: true }
    // Use the reference the UI supplies when dragging, never build a link
    // from a thumbnail, a local path, or an account identifier.
    const dataTransfer = new DataTransfer()
    const drag = type => image.dispatchEvent(new DragEvent(type, { bubbles: true, dataTransfer }))
    drag('dragstart')
    const url = dataTransfer.getData('application/x-midjourney-prompt-reference')
    drag('dragend')
    // During upload the UI briefly exposes a local blob instead of the MJ asset.
    if (!url || /^(blob:|data:)/i.test(url)) return { waiting: true }
    if (!/^https:\/\/cdn\.midjourney\.com\/u\/[a-z0-9-]+\/[a-z0-9_-]+\.(png|jpe?g|webp|gif)$/i.test(url)) return { waiting: true }
    if (action === 'reference') return { url, previewWidth: image.naturalWidth, previewHeight: image.naturalHeight }
    const remove = group.querySelector('button[aria-label="Remove Image 1"]')
    if (!remove || url !== payload.url) return { error: 'attachment_changed' }
    remove.click() // detach this thumbnail from the prompt, never delete an upload
    return { detached: true }
  }
  if (count || dialog.querySelector('button[aria-label^="Remove "]') ||
      toggle?.getAttribute('aria-label') !== 'Attachments') return { error: 'existing_attachments' }
  const input = dialog.querySelector('input[type=file][accept*="image"]')
  const button = dialog.querySelector('button[aria-label="Upload new image"]')
  if (!input || input.disabled || !button || button.disabled) return { error: 'upload_unavailable' }
  if (action === 'send') {
    const bytes = Uint8Array.from(atob(payload.data), c => c.charCodeAt(0))
    const file = new File([bytes], payload.name, { type: payload.mime })
    const bitmap = await createImageBitmap(file)
    const dimensions = { width: bitmap.width, height: bitmap.height }
    bitmap.close()
    if (!input.isConnected || toggle.getAttribute('aria-label') !== 'Attachments') {
      return { error: 'attachment_changed' }
    }
    const transfer = new DataTransfer()
    transfer.items.add(file)
    input.files = transfer.files
    input.dispatchEvent(new Event('change', { bubbles: true }))
    return { dispatched: true, ...dimensions }
  }
  return { ready: true }
}
