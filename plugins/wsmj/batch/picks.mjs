import {readFileSync,writeFileSync,copyFileSync,mkdirSync,existsSync,constants} from 'node:fs'
import {join,resolve} from 'node:path'
import {board} from './board.mjs'
import {createHash} from 'node:crypto'
const [plan,key,source,promptFile]=process.argv.slice(2)
const b=board(plan)
const state=b.state()
if(!state.confirmed||!/^selection-v\d+\.json$/.test(state.confirmed))throw Error('Waiting for a confirmed selection')
const selected=JSON.parse(readFileSync(join(b.dir,state.confirmed),'utf8')).items
const tasks=selected.map(item=>{
  const original=b.items.get(item.key)
  if(!original||JSON.stringify(original)!==JSON.stringify(item))throw Error('Selection changed. Check original files.')
  return b.edit(original)
})
if(!key)console.log(JSON.stringify(tasks,null,2))
else {
  const task=tasks.find(t=>t.key===key)
  if(!task||!source)throw Error('Provide confirmed shot key and generated PNG')
  if(promptFile)task.prompt=readFileSync(promptFile,'utf8').trim()
  const image=readFileSync(source)
  if(image.subarray(0,8).toString('hex')!=='89504e470d0a1a0a'||image.subarray(-8).toString('hex')!=='49454e44ae426082')throw Error('Expected PNG')
  const dir=join(b.root,'optimized',key)
  mkdirSync(dir,{recursive:true})
  let i=1
  while(existsSync(join(dir,'v'+String(i).padStart(2,'0')+'.png')))i++
  const stem=join(dir,'v'+String(i).padStart(2,'0'))
  const meta={...task,selection:state.confirmed,sha256:createHash('sha256').update(image).digest('hex')}
  copyFileSync(resolve(source),stem+'.png',constants.COPYFILE_EXCL)
  writeFileSync(stem+'.json',JSON.stringify(meta,null,2),{flag:'wx'})
  console.log(stem+'.png')
}
