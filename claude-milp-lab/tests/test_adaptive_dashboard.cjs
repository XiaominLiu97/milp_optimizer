const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict')
const file=process.argv[2]||'adaptive-dashboard.html',html=fs.readFileSync(file,'utf8')
const elements={status:{},app:{}},scripts=[]
const document={getElementById:id=>elements[id],head:{appendChild:s=>scripts.push(s)},createElement:()=>({remove(){}})}
const ctx=vm.createContext({document,window:{},setInterval(){}})
const run=src=>vm.runInContext(src,ctx)
const body=()=>elements.app.innerHTML
run(html.split('<script>')[1].split('</script>')[0])
if(file==='adaptive-dashboard.html'){
 assert.equal(scripts.length,1)
 run('render({events:[{stage:"<script>",detail:"<img>"}]})')
 assert.doesNotMatch(body(),/<script>|<img>/)
 run(fs.readFileSync('runs/adaptive/latest.js','utf8'))
 scripts[0].onload()
}else assert.equal(scripts.length,0)
for (const k of ['trigger','branch','prop','sepa']){
 run('chooseOp("'+k+'")')
 if(run('!!cur.rounds?.first'))assert.match(body(),/def propose/)
}
for(const phase of run('Object.keys(cur.results)')){
 run('choosePhase("'+phase+'");chooseCase(0);choosePoint(1)')
 for (const name of run('Object.keys(cur.results["'+phase+'"])')){
  run('chooseArm("'+name+'")')
  const defect=body().split('<h2>两代算法与训练反馈')[0].match(/.{0,70}(NaN|undefined|Infinity).{0,70}/)
  assert.ok(!defect,phase+' / '+name+' '+defect?.[0])
 }
 run('chooseTopo("Mesh");chooseTopo("DGX1");chooseTopo("全部")')
}
if(run("cur.status==='complete'")){
 run('choosePhase("test")')
 assert.equal(run('cur.results.test.adaptive.n'),run('cur.design.splits.test.length*2'))
 assert.match(body(),/按网络与参数/)
 assert.match(body(),/实际耗时/)
 assert.match(body(),/工作预算/)
 assert.equal(run('cur.audit.ok'),true)
}
console.log('OK',file,run('cur.status'))
