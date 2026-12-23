import {createServer} from 'node:http'
import {readFileSync,createReadStream,writeFileSync} from 'node:fs'
import {join,extname} from 'node:path'
import {board} from './board.mjs'

const [plan,port='41872']=process.argv.slice(2)
const html=readFileSync(new URL('review.html',import.meta.url))
const script=readFileSync(new URL('review.js',import.meta.url))
let current=board(plan)
const prefix='/'+encodeURIComponent(JSON.parse(readFileSync(plan,'utf8')).project)+'/'+current.view.version+'/'
const server=createServer(async(req,res)=>{
  res.setHeader('Content-Security-Policy',"default-src 'self'; frame-ancestors 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'")
  res.setHeader('X-Content-Type-Options','nosniff')
  res.setHeader('Cache-Control','no-store')
  const host='127.0.0.1:'+server.address().port
  const send=(body,type='application/json',code=200)=>{
    res.writeHead(code,{'Content-Type':type+'; charset=utf-8'})
    res.end(body)
  }
  if(req.headers.host!==host||!req.url.startsWith(prefix))return send('','text/plain',404)
  const key=req.url.slice(prefix.length)
  try{
    if(req.method==='GET'){
      if(!key)return send(html,'text/html')
      if(key==='review.js')return send(script,'text/javascript')
      if(key==='data'){
        current=board(plan)
        return send(JSON.stringify({...current.view,state:current.state()}))
      }
      if(key.startsWith('image/')){
        const file=current.assets.get(decodeURIComponent(key.slice(6)))
        if(file){
          const ext=extname(file).slice(1).toLowerCase()
          res.setHeader('Content-Type','image/'+(ext==='jpg'?'jpeg':ext))
          createReadStream(file).on('error',()=>res.destroy()).pipe(res)
          return
        }
      }
    }
    if(req.method==='POST' && key==='selection' && req.headers.origin==='http://'+host && req.headers['content-type']==='application/json'){
      let raw=''
      req.setEncoding('utf8')
      for await(const part of req){
        raw+=part
        if(raw.length>32768)return send('','text/plain',413)
      }
      return send(JSON.stringify(current.save(JSON.parse(raw))))
    }
    send('','text/plain',404)
  }catch(e){send('{}','application/json',e.message==='conflict'?409:400)}
})
server.listen(Number(port),'127.0.0.1',()=>{
  const url='http://127.0.0.1:'+server.address().port+prefix
  writeFileSync(join(current.dir,'打开审阅页.url'),'[InternetShortcut]\r\nURL='+url+'\r\n')
  console.log(url)
})
