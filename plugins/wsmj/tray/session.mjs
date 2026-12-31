import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { setTimeout as delay } from 'node:timers/promises'
import { CdpBrowser } from '../vendor/@thenavidm/midjourney-mcp-cli/dist/transport/cdp.js'
import { MidjourneyClient } from '../vendor/@thenavidm/midjourney-mcp-cli/dist/api/client.js'
import { loadConfig } from '../vendor/@thenavidm/midjourney-mcp-cli/dist/config.js'
import { makeContext } from '../vendor/@thenavidm/midjourney-mcp-cli/dist/tools/kit.js'
import { readAsset } from './asset.mjs'
import { pace, IMAGE_MS } from '../upload/pacing.mjs'

const tray = fileURLToPath(new URL('../releases/WsMJ.Tray.exe', import.meta.url))
const profileDir = fileURLToPath(new URL('../.local/chrome-profile', import.meta.url))

function ensureTray() {
  return new Promise((resolve, reject) => {
    // A cold start may leave a long-lived tray process. Never pass MCP pipes to it.
    const child = spawn(tray, ['--ensure'], {
      detached:true, windowsHide:true, stdio:'ignore', timeout:40000
    })
    child.once('error', () => reject(Error('WsMJ 托盘不可用，请运行 tray/build.ps1。')))
    child.once('exit', code => {
      if (code === 0) resolve()
      else reject(Error(code === 4 ? '9222 端口已占用，未连接其他浏览器。' :
        '专用浏览器未就绪，请检查 WsMJ 托盘。'))
    })
  })
}

// Only the browser transport needs a tray. Planning, receipts and the MCP
// handshake are offline. The upstream close() only disconnects this client.
export class TrayBrowser extends CdpBrowser {
  #pending
  #blocked
  constructor(config, ensure = ensureTray, paceImage = pace) {
    if (config.origin !== 'https://www.midjourney.com' || config.cdpUrl !== 'http://127.0.0.1:9222')
      throw Error('WsMJ 仅使用本机专用浏览器。')
    super({ origin:config.origin, cdpUrl:config.cdpUrl, profileDir, timeoutMs:config.requestTimeoutMs, autoLaunch:false })
    this.ensure = ensure
    this.paceImage = paceImage
  }

  async launch() {
    this.#pending ??= this.attach().finally(() => { this.#pending = undefined })
    return this.#pending
  }

  async attach() {
    await this.ensure()
    // Wait for Chrome's initial tab instead of opening a duplicate on cold start.
    for (let i = 0; i < 40; i++) {
      if (await this.isRunning() && await this.findOriginTab().catch(() => null)) return
      await delay(250)
    }
    throw Error('请双击 WsMJ 托盘图标，检查专用窗口中的 Midjourney 页面和登录状态。')
  }

  // Never let the upstream transport use /json/new (even if the tab
  // disappeared between the initial check and originSession).
  async openTab() {
    throw Error('后台禁止新开标签页，请从托盘检查原页面。')
  }

  async fetchBinaryByNavigation() {
    throw Error('后台禁止导航下载。')
  }

  async fetchBinary(url) {
    if (this.#blocked) throw this.#blocked
    const asset = new URL(url)
    if (asset.origin !== 'https://cdn.midjourney.com' || asset.username || asset.password)
      throw Error('仅支持 MJ CDN 原图。')
    try {
      return await this.paceImage('image',IMAGE_MS,async()=>{
        const session=await this.originSession()
        return readAsset(session,url,this.options.origin)
      })
    } catch (error) {
      // The upstream downloader catches each item error and continues its loop.
      // Don't send another request after an access or verification failure.
      this.#blocked = error
      throw error
    }
  }
}

export function trayContext() {
  const config = { ...loadConfig(), jobPollIntervalMs:15_000, profileDir, autoLaunch:false, refreshView:false }
  return makeContext(new MidjourneyClient(config, new TrayBrowser(config)), config)
}
