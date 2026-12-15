const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname,'../milp_lab/web/studio.js'),'utf8');
const context = vm.createContext({});
vm.runInContext(source.replace(/\nstart\(\);\s*$/,'\n'),context);
const evaluate = expression => vm.runInContext(expression,context);
const value = expression => JSON.parse(evaluate(`JSON.stringify(${expression})`));

context.node={id:'tuning',role:'tuning',label:'SCIP 调优',skills:[],context:[],depends_on:[],position:{x:0,y:0}};
evaluate('state.team={nodes:[node]};state.contextKeys=[]');
assert.match(evaluate('tuningInspector(node)'),/value="parameters" selected/);
assert.doesNotMatch(evaluate('tuningInspector(node)'),/data-evolution/);
evaluate("updateNodeField(node,'tuning_mode','milp_evo')");
assert.deepEqual(value('node.evolution'),{generations:2,population_size:2,islands:2,repair_attempts:1});
assert.deepEqual(value('evolutionBudget(node)'),{proposals:4,calls:8,reflections:1});
let html=evaluate('settingsInspector(node,false,true)');
assert.match(html,/MILP-Evo 程序演化/);
assert.match(html,/非论文全量复现/);
assert.match(html,/data-evolution="islands"[^>]*max="2"/);
assert.match(html,/每次外层优化轮次/);
assert.match(html,/反思 ≤ <strong>1/);
assert.match(html,/arxiv.org\/html\/2607.18252v1/);
assert.equal(evaluate("updateEvolutionField(node,'generations','5')"),true);
assert.equal(evaluate("updateEvolutionField(node,'population_size','6')"),true);
assert.equal(evaluate("updateEvolutionField(node,'islands','6')"),true);
assert.deepEqual(value('evolutionBudget(node)'),{proposals:30,calls:60,reflections:4});
assert.equal(evaluate("updateEvolutionField(node,'population_size','2')"),true);
assert.equal(context.node.evolution.islands,2);
for(const [field,val] of [['islands','3'],['generations','0'],['generations','6'],['generations',''],['repair_attempts','2'],['islands','1.5'],['random','1']]){
  context.field=field;context.val=val;
  assert.equal(evaluate('updateEvolutionField(node,field,val)'),false);
}
assert.equal(evaluate("updateEvolutionField(node,'repair_attempts','0')"),true);
assert.deepEqual(value('evolutionBudget(node)'),{proposals:10,calls:10,reflections:4});
evaluate('setDirty=()=>{};renderGraph=()=>{};renderInspector=()=>{};closeModal=()=>{};toast=()=>{}');
evaluate("addAgent('tuning',node)");
assert.equal(evaluate('state.team.nodes[1].tuning_mode'),'milp_evo');
assert.deepEqual(value('state.team.nodes[1].evolution'),value('node.evolution'));
evaluate('state.team.nodes[1].evolution.generations=1');
assert.equal(context.node.evolution.generations,5);
evaluate("addAgent('tuning')");
assert.equal(evaluate('state.team.nodes[2].tuning_mode'),'ldst');
assert.equal(evaluate('state.team.nodes[2].evolution'),undefined);
evaluate("updateNodeField(node,'role','formulation')");
assert.equal(context.node.tuning_mode,'parameters');
assert.equal(context.node.evolution,undefined);
assert.equal(evaluate('tuningInspector(node)'),'');
evaluate("updateNodeField(node,'role','tuning')");
assert.equal(context.node.tuning_mode,'parameters');

context.job={status:'running',evolution:[{
  version:1,node_id:'tuning',name:'r1_tuning_evolution',round_id:1,
  config:{generations:2,population_size:2,islands:2,repair_attempts:1},
  split:'train',status:'running',state:'benchmarking',generation:2,current_phase:'crossover',current_candidate:'g2_child',
  counts:{agent_calls:5,benchmarks:3,repairs:1,duplicates:1,reflections:1},
  limits:{offspring:4,benchmarks:8,agent_calls:9},
  events:[
    {name:'g1_seed',phase:'seed',generation:1,island:0,parents:[],repair:false,status:'measured',fitness:1.25},
    {name:'g1_repair',phase:'repair',generation:1,island:1,parents:['g1_invalid'],repair:true,status:'failed',fitness:null,error:'invalid <script>'},
    {name:'g2_duplicate',phase:'crossover',generation:2,island:0,parents:['g1_seed','g1_other'],repair:false,status:'duplicate',fitness:1.25,duplicate_of:'g1_seed'},
    {name:'reflection',phase:'reflection',generation:1,parents:[],status:'reflected',summary:'Use measured feedback.'}
  ],
  population:[{name:'g1_seed',island:0,generation:1,fitness:1.25,cell:'short:locks'}],
  archive:{'short:locks':{name:'g1_seed',island:0,generation:1,fitness:1.25,cell:'short:locks'}},
  generations:[{generation:1,migrations:[{from:0,to:1,policy:'g1_seed'}]}],selected:null,selected_fitness:null
}]};
html=evaluate('evolutionHistoryHTML(job)');
assert.match(html,/平均进程墙钟时间/);
assert.match(html,/g1_seed \+ g1_other/);
assert.match(html,/修复尝试/);
assert.match(html,/无有效适应度/);
assert.match(html,/1.2500 s/);
assert.match(html,/invalid &lt;script&gt;/);
assert.doesNotMatch(html,/<script>/);
assert.match(html,/第 1 代迁移/);
assert.match(html,/尚未选出程序/);
assert.match(evaluate('evolutionProgressHTML(job)'),/SCIP 训练测量/);
assert.match(evaluate('evolutionProgressHTML(job)'),/g2_child/);
evaluate("state.runTab='evolution'");
assert.equal(evaluate('renderJobTab(job)'),html);
context.job.status='failed';
assert.match(evaluate('evolutionProgressHTML(job)'),/此次演化未完成/);
context.job.evolution[0].status='completed';context.job.evolution[0].selected='g1_seed';context.job.evolution[0].selected_fitness=1.25;
assert.equal(evaluate('evolutionProgressHTML(job)'),'');
assert.match(evaluate('evolutionHistoryHTML(job)'),/已选程序 g1_seed · 1.2500 s/);
for(const sample of [null,undefined,NaN,Infinity,-1,'1.0']){
  context.sample=sample;assert.equal(evaluate('fitnessLabel(sample)'),'无有效适应度');
}
assert.match(evaluate("evolutionHistoryHTML({status:'running'})"),/尚无程序演化记录/);
assert.match(evaluate("evolutionHistoryHTML({status:'completed'})"),/没有程序演化记录/);
assert.equal(evaluate("evolutionProgressHTML({status:'running'})"),'');
context.omitted={status:'running',evolution:[{name:'large',status:'running',state:'benchmarking',details_omitted:true,artifact_path:'/tmp/<script>/evolution.json',reason:'超过大小上限'}]};
html=evaluate('evolutionHistoryHTML(omitted)');
assert.match(html,/详细记录未在界面展开/);
assert.match(html,/超过大小上限/);
assert.match(html,/\/tmp\/&lt;script&gt;\/evolution.json/);
assert.doesNotMatch(html,/0 个体|<script>/);
assert.equal(evaluate('evolutionProgressHTML(omitted)'),'');
console.log('Studio MILP-Evo controls, bounded budgets, role changes, cloning and actual lineage rendering passed.');

evaluate("updateNodeField(node,'role','tuning');updateNodeField(node,'tuning_mode','ldst')");
assert.match(evaluate('tuningInspector(node)'), /value="ldst" selected/);
assert.match(evaluate('tuningInspector(node)'), /data-ldst="trials"/);
context.ldstJob={ldst:[{node_id:'<script>',state:'completed',best_loss:.5,selected:'trial1',counts:{agent_calls:1,benchmarks:2},limits:{agent_calls:1},events:[{name:'trial1',status:'measured',loss:.5,edits:{'presolving/maxrounds':0},summary:'<unsafe>'}]}]};
assert.match(evaluate('ldstHistoryHTML(ldstJob)'), /&lt;unsafe&gt;/);
assert.doesNotMatch(evaluate('ldstHistoryHTML(ldstJob)'), /<script>/);
console.log('LDST controls and escaped diagnostics rendering passed.');
