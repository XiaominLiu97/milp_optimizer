const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm')
const path=process.argv[2]||'backend-dashboard.html'
const html=fs.readFileSync(path,'utf8'),tasks=[],elements={app:{},status:{}}
const document={getElementById:id=>elements[id],createElement:()=>({remove(){}}),head:{appendChild:x=>tasks.push(x)}}
const ctx=vm.createContext({document,window:{},setInterval(){}})
const run=s=>vm.runInContext(s,ctx)
run(html.split('<script>')[1].split('</script>')[0])
const body=()=>elements.app.innerHTML
if(path==='backend-dashboard.html'){
 assert.equal(tasks.length,1)
 run('render({events:[{stage:"<script>",detail:"<img>"}]})')
 assert.doesNotMatch(body(),/<script>|<img>/)
 run(fs.readFileSync('runs/hard-backend/latest.js','utf8')); tasks[0].onload()
}else assert.equal(tasks.length,0)
for(const k of ['prop','sepa','branch']){
 run('selectOp("'+k+'")')
 if(run('cur.rounds?.first!=null'))assert.match(body(),/def propose/)
}
for(const k of run('Object.keys(cur.results)')){
 run('selectStage("'+k+'")')
 assert.match(body(),/固定 MILP/)
 assert.doesNotMatch(body(),/NaN|undefined|Infinity/)
}
for (const k of ['train','validation','test']){
 run('selectData("'+k+'")')
 if(run('!!cur.design.splits'))assert.match(body(),/Mesh-/)
 run('selectTopo("DGX1")')
}
if(run("cur.status==='complete'")){
 run('selectStage("test");selectData("test")')
 assert.match(body(),/单实例消融/)
 assert.match(body(),/分支专项诊断/)
 assert.match(body(),/超时与可行解/)
 assert.match(body(),/奖励区间/)
 assert.doesNotMatch(body(),/NaN|undefined|Infinity/)
 assert.equal(run('cur.effects.length'),run('cur.design.splits.test.length'))
 assert.equal(run('cur.probe.cases.length'),run('Object.values(cur.design.splits).flat().filter(x=>x.tree).length'))
 assert.equal(run('Object.keys(cur.results.test).length'),8)
 assert.equal(run('cur.audit.ok'),true)
 assert.equal(run('cur.results.combined.fixed.n'),run('2*cur.design.splits.test.length'))
 assert.equal(run('Object.keys(cur.cases).length'),run('Object.values(cur.design.splits).flat().length'))
}
console.log('dashboard OK',run('cur.id'),run('cur.status'))
