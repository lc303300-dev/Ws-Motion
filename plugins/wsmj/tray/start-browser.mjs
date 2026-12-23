// Tray owns Chrome. Minimize at launch, then hide the existing HWND in Tray.cs.
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { findChrome } from '../vendor/@thenavidm/midjourney-mcp-cli/dist/transport/cdp.js'

const profile = fileURLToPath(new URL('../.local/chrome-profile', import.meta.url))
const chrome = spawn(findChrome(), [
  '--remote-debugging-port=9222', '--user-data-dir=' + profile,
  '--no-first-run', '--no-default-browser-check', '--disable-features=Translate',
  '--start-minimized', 'https://www.midjourney.com'
], { detached:true, windowsHide:true, stdio:'ignore' })
chrome.unref()
