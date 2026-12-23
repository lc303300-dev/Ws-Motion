import {board} from './board.mjs'
import {relative,join,sep} from 'node:path'
import {readFileSync,writeFileSync} from 'node:fs'
const plan=process.argv[2]
const b=board(plan)
const {project,version}=JSON.parse(readFileSync(plan))
const paths=Object.fromEntries([...b.assets].map(([k,v])=>[k,relative(b.dir,v).split(sep).map(encodeURIComponent).join('/')]))
const data=JSON.stringify({...b.view,paths,key:project+'/'+version,state:b.state()}).replaceAll('<','\\u003c')
const js=readFileSync(new URL('review.js',import.meta.url),'utf8')
const html=readFileSync(new URL('review.html',import.meta.url),'utf8')
  .replace('确认后回到对话说「洗图」。','离线版只在本浏览器记录。确认选片后，请把下方洗图指令复制到对话。<input readonly hidden id="list" style="width:100%" onclick="this.select()">')
  .replace('<script src="review.js"></script>',()=>'<script id="offline" type="application/json">'+data+'</script><script>'+js+'</script>')
writeFileSync(join(b.dir,'离线选片.html'),html)
