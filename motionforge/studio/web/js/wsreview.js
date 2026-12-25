'use strict'
const $ = selector => document.querySelector(selector)
const state = $('#state'), confirmButton = $('#confirm'), dialog = $('dialog')
const modes = {'image-selection':'图片选片','image-compare':'图片对比',storyboard:'分镜审阅','video-selection':'视频选片',proposal:'方案审阅'}
let data, picks, filtered = false, pending = false, saving = false, failed = false
let current, scale, x, y, drag, looping = true
function el(tag, parent, text, cls) {
  const node = document.createElement(tag)
  if (text !== undefined) node.textContent = text
  if (cls) node.className = cls
  parent.append(node)
  return node
}
function tally() {
  const missing = Object.keys(data.issues).length
  $('#counts').textContent = '可用 ' + (data.items.length - missing) + '   ·   已选 ' + picks.size +
    '   ·   意见 ' + Object.keys(data.notes).length + (missing ? '   ·   异常 ' + missing : '')
}
function saved() {
  state.textContent = data.confirmed ? '已确认 · 版本 ' + data.revision : '草稿已保存'
  confirmButton.disabled = data.confirmed
}
async function persist(confirm = false) {
  data.confirmed = confirm
  pending = true
  tally()
  if (saving) return
  saving = true
  confirmButton.disabled = true
  state.textContent = '正在保存…'
  try {
    while (pending) {
      pending = false
      const res = await fetch('feedback', {method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({revision:data.revision, selected:[...picks], notes:data.notes, confirmed:data.confirmed})})
      const result = await res.json()
      if (!res.ok) throw Error(result.detail || '未能保存')
      data.revision = result.revision
    }
    failed = false
    saved()
  } catch (e) {
    failed = true
    state.textContent = '未保存 · ' + e.message
    confirmButton.disabled = false
  } finally { saving = false }
}
window.onbeforeunload = e => {
  if (saving || failed) { e.preventDefault(); e.returnValue = true }
}
$('#refresh').onclick = () => location.reload()
confirmButton.onclick = () => persist(true)
$('#filter').onclick = function() {
  filtered = !filtered
  this.classList.toggle('active', filtered)
  this.textContent = filtered ? '查看全部' : '只看已选'
  paint()
}
function paint() {
  for (const item of data.items) {
    const chosen = picks.has(item.id)
    item.card.hidden = filtered && !chosen
    if (item.card.hidden) item.card.querySelector('video')?.pause()
    item.card.classList.toggle('picked', chosen)
    item.button.textContent = chosen ? '✓ 已选' : '选择'
    item.button.disabled = !chosen && !!data.issues[item.id]
  }
  for (const section of document.querySelectorAll('section'))
    section.hidden = !section.querySelector('article:not([hidden])')
  if (current) {
    $('#choose').textContent = current.button.textContent
    $('#choose').classList.toggle('active', picks.has(current.id))
  }
  tally()
}
function toggle(item) {
  if (!picks.delete(item.id)) {
    if (data.selection === 'single') picks.clear()
    picks.add(item.id)
  }
  paint()
  persist()
}
function card(item, grid) {
  const article = item.card = el('article', grid)
  const preview = el('div', article, undefined, 'preview')
  const issue = data.issues[item.id]
  if (issue) el('span', preview, issue)
  else if (item.video) {
    const video = el('video', preview)
    Object.assign(video, {poster:'thumb/'+item.id, preload:'none', controls:true, loop:true, src:'media/'+item.id})
    video.onerror = () => {
      video.hidden = true
      el('a', preview, '浏览器无法播放 · 打开原片').href = video.src
    }
  } else {
    const image = el('img', preview)
    Object.assign(image, {loading:'lazy', alt:item.title, src:'thumb/'+item.id, tabIndex:0})
    image.onclick = () => openImage(item)
    image.onkeydown = e => { if (e.key === 'Enter') openImage(item) }
  }
  const line = el('div', article, undefined, 'info')
  el('span', line, item.number)
  el('strong', line, item.title)
  item.button = el('button', line, '选择', 'pick')
  item.button.onclick = () => toggle(item)
  if (item.description) el('p', article, item.description)
  const notes = el('textarea', article)
  Object.assign(notes, {rows:data.template === 'storyboard' ? 4 : 1, placeholder:'添加意见…', value:data.notes[item.id] || ''})
  notes.oninput = () => {
    if (notes.value.trim()) data.notes[item.id] = notes.value
    else delete data.notes[item.id]
    persist()
  }
}
function videos() { return [...document.querySelectorAll('article:not([hidden]) video:not([hidden])')] }
$('#sync').onclick = async function() {
  const list = videos()
  if (list.some(v => !v.paused)) {
    list.forEach(v => v.pause())
    this.textContent = '同步播放'
    return
  }
  this.textContent = '同步暂停'
  list.forEach((v,i) => { v.currentTime = 0; v.muted = i > 0 })
  try { await Promise.all(list.map(v => v.play())) }
  catch { list.forEach(v => v.pause()); this.textContent = '重试同步播放' }
}
$('#loop').onclick = function() {
  looping = !looping
  document.querySelectorAll('video').forEach(v => v.loop = looping)
  this.textContent = looping ? '循环开' : '循环关'
}
const stage = $('#stage'), range = $('input'), select = $('select')
function transform() {
  $('#layers').style.transform = 'translate('+x+'px,'+y+'px) scale('+scale+')'
  const edge = Math.max(0,Math.min(100,50 + (range.value-50-100*x/stage.clientWidth)/scale))
  $('#top').style.clipPath = 'inset(0 '+(100-edge)+'% 0 0)'
}
function reset() { scale = 1; x = y = 0; transform() }
function zoom(factor) { scale = Math.max(1, Math.min(12,scale*factor)); if (scale === 1) reset(); else transform() }
stage.onwheel = e => { e.preventDefault(); zoom(e.deltaY < 0 ? 1.25 : .8) }
stage.onpointerdown = e => { stage.setPointerCapture(e.pointerId); drag = [e.clientX-x,e.clientY-y] }
stage.onpointermove = e => { if (drag) { x = e.clientX-drag[0]; y = e.clientY-drag[1]; transform() } }
stage.onlostpointercapture = () => { drag = null }
$('#plus').onclick = () => zoom(1.25)
$('#minus').onclick = () => zoom(.8)
$('#reset').onclick = reset
range.oninput = transform
select.onchange = () => {
  range.hidden = $('#top').hidden = !select.value
  if (select.value) $('#top').src = 'media/'+select.value
  transform()
}
function images() { return data.items.filter(i => !i.video && !data.issues[i.id]) }
function openImage(item) {
  current = item
  $('dialog strong').textContent = item.number + '  ' + item.title
  $('dialog a').href = $('#base').src = 'media/'+item.id
  select.replaceChildren(new Option('单图查看',''))
  const others = images().filter(i => i !== item)
  for (const i of others) select.add(new Option('左侧 · '+i.number+' '+i.title, i.id))
  select.hidden = !others.length
  if (data.compare && others.length) select.value = (others.find(i => i.group === item.group) || others[0]).id
  if (!dialog.open) dialog.showModal()
  range.value = 50
  reset()
  select.onchange()
  paint()
}
function step(delta) {
  const list = images().filter(i => !i.card.hidden || i === current)
  openImage(list[(list.indexOf(current)+delta+list.length)%list.length])
}
$('#choose').onclick = () => toggle(current)
$('#prev').onclick = () => step(-1)
$('#next').onclick = () => step(1)
$('#close').onclick = () => dialog.close()
dialog.onkeydown = e => {
  if (e.target === range || e.target === select) return
  if (e.key === 'ArrowRight') step(1)
  if (e.key === 'ArrowLeft') step(-1)
}
async function init() {
  data = await (await fetch('data')).json()
  picks = new Set(data.selected)
  document.title = $('h1').textContent = data.title
  $('#mode').textContent = modes[data.template] + (data.selection === 'single' ? ' · 单选' : ' · 多选')
  $('#sync').hidden = $('#loop').hidden = !data.items.some(i => i.video)
  const groups = new Map()
  data.items.forEach((item,n) => {
    item.number = String(n+1).padStart(2,'0')
    if (!groups.has(item.group)) {
      const section = el('section',$('#groups'))
      el('h2',section,item.group)
      groups.set(item.group,el('div',section,undefined,'grid '+data.template))
    }
    card(item,groups.get(item.group))
  })
  paint()
  saved()
  setInterval(async () => {
    try {
      const result = await (await fetch('status')).json()
      if (!failed && !saving && result.revision !== data.revision) {
        state.textContent = '有新内容，请刷新'
        confirmButton.disabled = true
      }
    } catch {}
  },10000)
}
init().catch(() => { state.textContent = '加载失败，请刷新' })
