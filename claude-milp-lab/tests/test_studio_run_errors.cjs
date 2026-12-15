// Test rendering with saved-run fixtures; do not start the UI or any network calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../milp_lab/web/studio.js'), 'utf8');
const context = vm.createContext({});
vm.runInContext(source.replace(/\nstart\(\);\s*$/, '\n'), context);
const evaluate = expression => vm.runInContext(expression, context);

const terminal = {status:'failed', mode:'live', history:[], events:[
  {kind:'baseline', name:'train + validation'},
  {kind:'agent_started', name:'diagnostic', model:'deepseek-v4-flash'},
  {kind:'agent_failed', name:'diagnostic', message:'was interrupted or exceeded 180s'}
], failure:{kind:'agent_interrupted_or_timeout', agent:'diagnostic', model:'deepseek-v4-flash', message:'was interrupted or exceeded 180s'}};
context.job = terminal;
const events = evaluate("state.runTab='events';renderJobTab(job)");
assert.match(events, /开始 SCIP 基线测量/);
assert.match(events, /Agent 调用失败/);
assert.match(events, /deepseek-v4-flash/);
assert.doesNotMatch(events, /<strong>事件 /);
assert.match(evaluate('runFailureHTML(job)'), /旧执行记录未区分中断与超时/);
assert.match(evaluate('runFailureHTML(job)'), /180s/);
assert.match(evaluate("state.runTab='candidates';renderJobTab(job)"), /已结束，未产生候选评测结果/);
assert.match(evaluate('invocationState({},job)'), /已失败/);
assert.doesNotMatch(evaluate('invocationState({},job)'), /等待/);
assert.equal(evaluate('baselineHTML(job)'), '');
context.job = {...terminal, failure:{...terminal.failure, model:'<img onerror=alert(1)>'}};
assert.match(evaluate('runFailureHTML(job)'), /&lt;img/);
assert.doesNotMatch(evaluate('runFailureHTML(job)'), /<img/);
console.log('Studio run error rendering: 12 assertions passed.');
