const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const els=new Map(), doc={
  querySelector(k){if(!els.has(k))els.set(k,{replaceChildren(...args){this.textContent=args.map(p=>p.textContent).join('\n');}});return els.get(k);},
  createElement(){return {};}
};
const context=vm.createContext({document:doc,fetch:async()=>({ok:true,json:async()=>({
  version:1,bundle:'releases/teccl-ndv2-v1/optimized',test:[1,2].map(i=>({instance:'ndv2-'+i,candidate_seconds:3,
    limit_seconds:30,reference_status:'timelimit',reference_optimal:false,same_quality_speedup:999}))})})});
vm.runInContext(fs.readFileSync(path.join(__dirname,'../milp_lab/web/studio.js'),'utf8').replace(/\nstart\(\);\s*$/,'\n'),context);
const run=s=>vm.runInContext(s,context);
(async()=>{
  run("state.project='D:/lab/examples/teccl_allgather_ndv2'");
  await run("loadNDv2Release()");
  assert.equal(els.get('#ndv2-release').hidden,false);
  assert.match(els.get('#ndv2-test-rows').textContent,/原版限时未证最优/);
  assert.doesNotMatch(els.get('#ndv2-test-rows').textContent,/×/);
  assert.equal(els.get('#ndv2-audit').hidden,true);
  run("state.project='D:/lab/examples/teccl_allgather'; renderTecclRelease()");
  assert.equal(els.get('#ndv2-release').hidden,true);
  assert.equal(run("hasNDv2Release('D:/other/teccl_allgather_ndv2')"),false);
  console.log('NDv2 card scopes and timeout reporting passed.');
})().catch(e=>{console.error(e);process.exitCode=1;});
