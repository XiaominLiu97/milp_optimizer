const assert=require('node:assert/strict')
const fs=require('node:fs'),vm=require('node:vm')
const root='runs/operators/20261214-105446-b9d279/'
for(const file of ['operators-dashboard.html',root+'dashboard.html']){
 const source=fs.readFileSync(file,'utf8').split('<script>')[1].split('</script>')[0]
 const elements={stamp:{},view:{}},scripts=[]
 const document={getElementById:id=>elements[id],createElement:()=>({remove(){}}),head:{appendChild:s=>scripts.push(s)}}
 const ctx=vm.createContext({document,window:{},setInterval(){}})
 const run=js=>vm.runInContext(js,ctx)
 run(source)
 if(file.startsWith('operators')){
   assert.equal(scripts.length,1)
   assert.match(scripts[0].src,/latest.js/)
   run('show({id:"a",team:{lead:{title:"<x>"}},agents:{},measurements:[],status:"running",events:[]})')
   assert.doesNotMatch(elements.view.innerHTML,/<x>/)
   run(fs.readFileSync('runs/operators/latest.js','utf8'))
   scripts[0].onload()
   if(scripts[1])scripts[1].onerror()
 }else assert.equal(scripts.length,0)
 if(run('current.status')==='completed'){
   const html=()=>elements.view.innerHTML
   assert.match(html(),/Propagator/)
   assert.match(html(),/Branching Rule/)
   assert.match(html(),/优先级/)
   for(const k of ['train','validation','configuration_test','topology_test']){
     run('selectStage("'+k+'")')
     assert.ok(html().includes(run('Object.values(current.results[stage])[0].cases[0].id')))
   }
   run('selectStage("configuration_test"); filter="Mesh"; show(current)')
   assert.doesNotMatch(html(),/NDv2-chassis2<\/td>/)
   if(file.startsWith('runs/')){
    assert.match(html(),/0.881×/)
    assert.match(html(),/2517 次/)
    assert.match(html(),/流变量投影/)
    assert.match(html(),/DGX1-topology_test-3/)
   }
 }
}
console.log('Live and offline views passed')
