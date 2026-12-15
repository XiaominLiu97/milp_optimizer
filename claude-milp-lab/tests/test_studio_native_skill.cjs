const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../milp_lab/web/studio.js'), 'utf8');
const context = vm.createContext({});
vm.runInContext(source.replace(/\nstart\(\);\s*$/, '\n'), context);
const evaluate = expression => vm.runInContext(expression, context);
const value = expression => JSON.parse(evaluate(`JSON.stringify(${expression})`));

context.node = {id:'f',role:'formulation',label:'f',enabled:true,skills:['llm4mip-formulation'],
  context:['reference_material'],reference:'editable method <script>',depends_on:[],prompt:'test',workspace:'f',base_from:'champion'};
evaluate('state.team={nodes:[]};state.contextKeys=[]');
let inspector = evaluate('settingsInspector(node,false,true)');
assert.match(inspector, /LLM4MIP 模型重构 Skill/);
assert.match(inspector, /data-skill="llm4mip-formulation" checked/);
assert.match(inspector, /原生 Skill · SCIP 适配；每次调用自动加载，方法参考仍可单独编辑/);
assert.match(inspector, /实际加载以运行记录为准/);
assert.match(inspector, /editable method &lt;script&gt;/);
assert.match(evaluate('contextInspector(node)'), /读取已安装的 Skill 资源/);
assert.doesNotMatch(evaluate('contextInspector(node)'), /文件系统工具已关闭/);

assert.equal(evaluate("setNodeSkill(node,'llm4mip-formulation',false)"), true);
assert.deepEqual(value('node.skills'), []);
assert.equal(context.node.reference, 'editable method <script>');
assert.match(evaluate('contextInspector(node)'), /文件系统工具已关闭/);
assert.doesNotMatch(evaluate('skillInspector(node)'), /data-skill="llm4mip-formulation" checked/);
evaluate("setNodeSkill(node,'llm4mip-formulation',true);setNodeSkill(node,'llm4mip-formulation',true)");
assert.deepEqual(value('node.skills'), ['llm4mip-formulation']);
assert.equal(evaluate("setNodeSkill(node,'../../arbitrary',true)"), false);
assert.deepEqual(value('node.skills'), ['llm4mip-formulation']);

evaluate("updateNodeField(node,'role','tuning')");
assert.deepEqual(value('node.skills'), []);
assert.equal(evaluate('skillInspector(node)'), '');
assert.equal(evaluate("setNodeSkill(node,'llm4mip-formulation',true)"), false);
evaluate("updateNodeField(node,'role','formulation')");
assert.deepEqual(value('node.skills'), []); // Returning to the role does not silently re-enable tools.
delete context.node.skills;
assert.doesNotMatch(evaluate('skillInspector(node)'), /data-skill="llm4mip-formulation" checked/);

// Exercise the actual add/duplicate path while stubbing only browser rendering.
evaluate('setDirty=()=>{};renderGraph=()=>{};renderInspector=()=>{};closeModal=()=>{};toast=()=>{};');
evaluate("node.skills=['llm4mip-formulation'];state.team={nodes:[node]};addAgent('formulation',node)");
assert.deepEqual(value('state.team.nodes[1].skills'), ['llm4mip-formulation']);
evaluate('state.team.nodes[1].skills.length=0');
assert.deepEqual(value('node.skills'), ['llm4mip-formulation']);
evaluate("node.skills=[];addAgent('formulation',node)");
assert.deepEqual(value('state.team.nodes[2].skills'), []);
evaluate("delete node.skills;addAgent('formulation',node)");
assert.deepEqual(value('state.team.nodes[3].skills'), []);
evaluate("state.team={nodes:[]};addAgent('formulation')");
assert.deepEqual(value('state.team.nodes[0].skills'), ['llm4mip-formulation']);
evaluate("state.team={nodes:[]};addAgent('tuning')");
assert.deepEqual(value('state.team.nodes[0].skills'), []);

console.log('Studio native Skill rendering, selection, role changes and cloning passed.');
