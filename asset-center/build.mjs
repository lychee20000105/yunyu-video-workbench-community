import fs from 'node:fs'
import path from 'node:path'
import { createHash } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
process.chdir(path.dirname(fileURLToPath(import.meta.url)))
const {readFileSync:read,writeFileSync:write}=fs
const txt=f=>read(f,'utf8')
const sum=data=>createHash('sha256').update(data).digest('hex')
const lock=JSON.parse(txt('package-lock.json')).packages
const notices=Object.entries(lock).filter(([dir,meta])=>dir&&!meta.dev).map(([dir,{version,license}])=>{
  const name=dir.slice(13)
  const file=fs.readdirSync(dir).find(k=>/^license(\.(txt|md))?$/i.test(k))
  if(!file&&name!=='react-compiler-runtime')throw Error('Missing license: '+name)
  const current=JSON.parse(txt(dir+'/package.json'))
  if(current.version!==version)throw Error('Install the locked '+name+' '+version)
  return [name+' '+version+' · '+license,'https://www.npmjs.com/package/'+name+'/v/'+version+'\n',txt(file?path.join(dir,file):'react-compiler-runtime-LICENSE').trim()].join('\n')
}).join('\n\n--------------------------------------------------------------\n\n')+'\n'
write('THIRD-PARTY-NOTICES.txt',notices)
const result=await build({
  absWorkingDir:process.cwd(),entryPoints:['./offline.tsx'],bundle:true,write:false,preserveSymlinks:true,jsx:'automatic',target:'chrome116',charset:'utf8',
  minify:true,metafile:true,legalComments:'inline',define:{'process.env.NODE_ENV':'"production"'},outfile:'demo.js'
})
const js=result.outputFiles.find(f=>f.path.endsWith('.js')).text
const css=result.outputFiles.find(f=>f.path.endsWith('.css')).text
const assets=[['rain','rain.png'],['sea','storyboard.png'],['atelier','atelier.png']].map(([kind,src])=>'.yy-sheet.yy-'+kind+'{background-image:url("data:image/png;base64,'+read(src).toString('base64')+'")}').join('\n')
const script=js.replace(/<\/script/gi,'<\\/script')
const hash=createHash('sha256').update(script).digest('base64')
const rules="default-src 'none'; img-src data: blob:; media-src blob:; style-src 'unsafe-inline'; script-src 'sha256-"+hash+"'; connect-src 'none'; form-action 'none'; object-src 'none'; base-uri 'none'"
const head='<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="Content-Security-Policy" content="'+rules+'"><title>云屿 · 资产中心与灵感画布</title>'
const gallery=[['tea','glaze-tea.png'],['blue','glaze-blue.png']].map(([k,f])=>'<script type="application/octet-stream" id="art-'+k+'">'+read(f).toString('base64')+'</script>').join('')
const html=head+'<style>'+css+'\n'+assets+'</style></head><body><div id="root"></div>'+gallery+'<script type="text/plain" id="notices">'+notices.replace(/<\/script/gi,'< /script')+'</script><script>'+script+'</script></body></html>'
write('studio.html',html)
write('meta.json',JSON.stringify(result.metafile))
const files=['build.mjs','atelier.png','glaze-tea.png','glaze-blue.png',...fs.readdirSync('.').filter(f=>f.startsWith('hub')&&/\.(tsx?|css)$/.test(f)).sort(),'offline.tsx','offline.css','local.ts','host-view/board.ts','host-view/types.ts','host-view/CanvasView.tsx','host-view/Panels.tsx','host-view/Stage.tsx','host-view/creative.css','rain.png','storyboard.png','package-lock.json','THIRD-PARTY-NOTICES.txt','studio.html']
const data={inputs:Object.keys(result.metafile.inputs).length,js:Buffer.byteLength(js),css:Buffer.byteLength(css),total:Buffer.byteLength(html),sha256:Object.fromEntries(files.map(f=>[f,sum(read(f))]))}
write('build-stats.json',JSON.stringify(data,null,2))
console.log(data.js,data.css,data.total,data.sha256['studio.html'])
