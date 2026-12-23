import test from 'node:test'
import assert from 'node:assert/strict'
import { TrayBrowser } from './session.mjs'
import { app } from '../upload/app.mjs'
import { readAsset } from './asset.mjs'

const config = {origin:'https://www.midjourney.com', cdpUrl:'http://127.0.0.1:9222'}

test('MCP context uses the tray and does not auto-refresh or open Chrome', async () => {
  const {client, config} = await app.context()
  assert.ok(client.transport instanceof TrayBrowser)
  assert.equal(config.autoLaunch, false)
  assert.equal(config.refreshView, false)
  assert.equal(client.transport.didLaunch, false)
  client.close()
})

test('refuses unrelated browser endpoints', () => {
  assert.throws(() => new TrayBrowser({...config, cdpUrl:'http://localhost:9223'}))
  assert.throws(() => new TrayBrowser({...config, origin:'https://example.org'}))
})

test('parallel launches share one check and wait for the first tab without opening another', async () => {
  let checks = 0, probes = 0
  const browser = new TrayBrowser(config, async () => checks++)
  browser.isRunning = async () => true
  browser.findOriginTab = async () => ++probes > 1 && {id:'same'}
  browser.openTab = () => assert.fail('duplicate tab')
  await Promise.all([browser.launch(), browser.launch(), browser.launch()])
  assert.equal(checks, 1)
  assert.equal(probes, 2)
  browser.close()
  await browser.launch()
  assert.equal(checks, 2)
})

test('failed ownership check stops before any CDP read and is not retried', async () => {
  let checks = 0
  const browser = new TrayBrowser(config, async () => { checks++; throw Error('foreign process') })
  browser.isRunning = () => assert.fail('unverified port')
  await assert.rejects(browser.launch(), /foreign process/)
  assert.equal(checks, 1)
})

const url = 'https://cdn.midjourney.com/example/0_0.png'
function mockFrame(status, body = '') {
  const calls = []
  return {calls, async send(method, args) {
    calls.push(method)
    switch(method) {
      case 'Page.getFrameTree': return {frameTree:{frame:{id:'existing', url:config.origin}}}
      case 'Network.loadNetworkResource':
        assert.equal(args.frameId, 'existing')
        assert.equal(args.url, url)
        return {resource:{success:status === 200,httpStatusCode:status,stream:'file',headers:{'Content-Type':'image/png'}}}
      case 'IO.read': return {data:body,eof:true}
      case 'IO.close': return {}
      default: assert.fail('unexpected browser action '+method)
    }
  }}
}

test('no navigation, tab creation or focus on download success or failure', async()=>{
  const browser = new TrayBrowser(config)
  const frame=mockFrame(200,'asset')
  browser.originSession=async()=>frame
  assert.equal((await browser.fetchBinary(url)).base64,Buffer.from('asset').toString('base64'))
  assert.deepEqual(frame.calls,['Page.getFrameTree','Network.loadNetworkResource','IO.read','IO.close'])
  await assert.rejects(browser.openTab(url),/禁止/)
  await assert.rejects(browser.fetchBinaryByNavigation(url),/禁止/)
  browser.originSession=async()=>mockFrame(500)
  await assert.rejects(browser.fetchBinary(url),/HTTP 500/)
  await assert.rejects(browser.fetchBinary('https://example.org/asset'),/CDN/)
})

test('denial stops a download batch, ordinary 403 only retries the original GET',async()=>{
  const browser=new TrayBrowser(config)
  const blocked=mockFrame(403,'AccessDenied')
  browser.originSession=async()=>blocked
  await assert.rejects(browser.fetchBinary(url),/403/)
  await assert.rejects(browser.fetchBinary(url),/403/)
  assert.equal(blocked.calls.filter(m=>m==='Network.loadNetworkResource').length,1)
  const normal=mockFrame(403,'Forbidden'), waits=[]
  await assert.rejects(readAsset(normal,url,config.origin,ms=>waits.push(ms)),/上限/)
  assert.deepEqual(waits,[2000,5000,10000])
  assert.equal(normal.calls.filter(m=>m==='IO.close').length,4)
})
