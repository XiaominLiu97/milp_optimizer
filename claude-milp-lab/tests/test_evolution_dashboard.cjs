const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm')
const file=process.argv[2]||'evolution-dashboard.html'
const live=file==='evolution-dashboard.html',html=fs.readFileSync(file,'utf8')
const source=html.split('<script>')[1].split('</script>')[0]
const elements={status:{},app:{}},scripts=[]
const document={getElementById:id=>elements[id],createElement:()=>({remove(){}}),head:{appendChild:s=>scripts.push(s)}}
const ctx=vm.createContext({document,window:{},setInterval(){}})
const run=js=>vm.runInContext(js,ctx)
const body=()=>elements.app.innerHTML
run(source)
if(live){
 assert.equal(scripts.length,1)
 run('render({id:"a",status:"running",agents:{},events:[{stage:"<script>"}]})')
 assert.doesNotMatch(body(),/<script>/)
 run(fs.readFileSync('runs/evolution/latest.js','utf8'))
 scripts[0].onload()
 if(scripts[1])scripts[1].onerror()
}else assert.equal(scripts.length,0)
for(const k of ['prop','sepa','branch']){
 run('selectOp("'+k+'")')
 if(run('!!cur.rounds?.seed'))assert.match(body(),/def propose/)
}
for(const stage of run('Object.keys(cur.results)')){
 run('selectStage("'+stage+'")')
 for(const k of run('Object.keys(cur.results[stage])')){
   run('selectArm("'+k+'")')
   for(const id of run('cur.results[stage][arm].cases.map(x=>x.id)'))assert.ok(body().includes(id))
 }
}
if(!live){
 assert.match(body(),/DGX2-h8/)
 assert.match(body(),/审计通过/)
 assert.match(body(),/逐例明细/)
}
console.log('Verified',file,run('cur.status'))
