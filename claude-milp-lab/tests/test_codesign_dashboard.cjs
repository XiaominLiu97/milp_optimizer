const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict')
const file=process.argv[2]||'codesign-dashboard.html'
const html=fs.readFileSync(file,'utf8')
const elems={},c={window:{},document:{getElementById:id=>elems[id]??={value:''}},setInterval(){}}
vm.createContext(c)
if(html.includes('<script src="runs/codesign/latest.js">'))vm.runInContext(fs.readFileSync('runs/codesign/latest.js','utf8'),c)
for(const m of html.matchAll(/<script>([\s\S]*?)<\/script>/g))vm.runInContext(m[1],c)
const s=c.window.snapshot
assert.ok(elems.status.textContent.includes(s.id))
const nrows=()=>elems.pairs.innerHTML.match(/<tr>/g).length-1
for(const [stage,metrics] of Object.entries(s.results)){
 elems.stage.value=stage
 elems.top.value=''
 elems.stage.onchange()
 assert.equal(nrows(),metrics.joint.n)
 let n=0
 for(const top of ['Mesh','DGX1']){
   elems.top.value=top
   elems.top.onchange()
   n+=nrows()
 }
 assert.equal(n,metrics.joint.n)
 assert.ok(elems.scores.innerHTML.includes(metrics.joint.reward.toFixed(3)))
}
for(const [key,n] of [['model',5],['solver',6]])assert.equal(elems[key].innerHTML.match(/<details>/g).length,n)
if(s.audit){
 assert.ok(elems.decision.innerHTML.includes(s.audit.backend_increment.toFixed(3)))
 assert.equal(s.audit.total,136)
 assert.equal(s.results.test.fixed.n,16)
}
console.log(s.status,'OK',Object.keys(s.results))
