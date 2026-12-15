const assert=require('node:assert/strict')
const fs=require('node:fs'),vm=require('node:vm')
const source=fs.readFileSync('joint-dashboard.html','utf8').split('<script>')[1].split('</script>')[0]
const elements={}
const element=id=>elements[id]??={value:'',querySelectorAll:()=>[]}
const document={getElementById:element,querySelector:element,querySelectorAll:()=>[],createElement:()=>({}),body:{append:()=>{}}}
const context=vm.createContext({document,window:{},setInterval(){}})
const run=js=>vm.runInContext(js,context)
run(source)
assert.equal(run('ratio(null)'),'—')
assert.match(run('ratio(2)'),/2.00×/)
assert.equal(run('esc("<script>")'),'&lt;script&gt;')
if(fs.existsSync('runs/joint/latest.js')){
  run(fs.readFileSync('runs/joint/latest.js','utf8'))
  run('render(window.snapshot)')
  assert.match(element('running').innerHTML,/次测量/)
  assert.match(element('agents').innerHTML,/独立审查/)
  run('for(const k in labels) changeSplit(k)')
  for(const item of context.window.snapshot.design.topology_test)
    assert.ok(element('cases').innerHTML.includes(item.id))
  element('status').value='timelimit'
  run('raw()')
  assert.doesNotMatch(element('raw').innerHTML,/optimal/)
}
if(fs.existsSync('runs/joint')) for(const id of fs.readdirSync('runs/joint')){
  const path='runs/joint/'+id+'/dashboard.html'
  if(!fs.existsSync(path))continue
  const snapshot=fs.readFileSync(path,'utf8').split('<script>')[1].split('</script>')[0]
  const c=vm.createContext({document,window:{},setInterval(){}})
  vm.runInContext(snapshot,c)
  assert.match(element('running').innerHTML,/已完成/)
  assert.ok(element('id').innerHTML.includes(id))
  vm.runInContext("changeSplit('configuration_test')",c)
  assert.match(element('chart').innerHTML,/联合/)
  assert.match(element('cases').innerHTML,/optimal/)
}
console.log('Joint dashboard checks passed')
