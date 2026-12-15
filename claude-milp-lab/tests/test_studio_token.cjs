// Exercise requests without booting the UI, touching production, or calling an LLM.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../milp_lab/web/studio.js'), 'utf8').replace(/\nstart\(\);\s*$/, '\n');
const expired = 'Missing or invalid Studio token; refresh this page';
const response = (status, data) => ({ok: status >= 200 && status < 300, status, json: async () => data});

function fixture(replies) {
  const calls = [];
  const context = vm.createContext({fetch: async (url, options) => {
    calls.push({url, ...options, headers:{...options.headers}});
    assert.ok(replies.length, 'Unexpected request');
    const next = replies.shift();
    if (next instanceof Error) throw next;
    return next;
  }});
  vm.runInContext(source, context);
  const run = expression => vm.runInContext(expression, context);
  run("state.token='old-token'; state.team={name:'unsaved team'}; state.config={rounds:5}; state.dirty=true; state.selected='tuning'; state.project='local-project'; state.job={status:'running'};");
  return {calls, run};
}

(async () => {
  const f = fixture([
    response(403, {error:expired}),
    response(200, {token:'new-token', team:{name:'server team'}, config:{rounds:1}, project:'other'}),
    response(202, {id:'one-run'})
  ]);
  const before = f.run('JSON.stringify({...state,token:null})');
  const result = await f.run("api('/api/runs', {team:state.team})");
  assert.equal(result.id, 'one-run');
  assert.deepEqual(f.calls.map(c => [c.url,c.method]), [['/api/runs','POST'],['/api/state','GET'],['/api/runs','POST']]);
  assert.equal(f.calls[0].headers['X-Studio-Token'], 'old-token');
  assert.equal(f.calls[1].headers['X-Studio-Token'], undefined);
  assert.equal(f.calls[2].headers['X-Studio-Token'], 'new-token');
  assert.equal(f.calls[0].body, f.calls[2].body);
  assert.ok(f.calls.every(c => c.cache === 'no-store'));
  assert.equal(f.run('JSON.stringify({...state,token:null})'), before);

  const repeated = fixture([response(403,{error:expired}),response(200,{token:'rotated'}),response(403,{error:expired})]);
  await assert.rejects(repeated.run("api('/api/team', {team:state.team})"), /Missing or invalid/);
  assert.equal(repeated.calls.length, 3, 'Retry is bounded to one');

  for (const [status,message] of [[403,'Cross-origin requests are not allowed'],[403,'Only localhost requests are allowed'],[400,'Invalid team'],[500,expired]]) {
    const other = fixture([response(status,{error:message})]);
    await assert.rejects(other.run("api('/api/runs', {})"), error=>error.message === message);
    assert.equal(other.calls.length, 1);
  }
  const network = fixture([new Error('connection lost')]);
  await assert.rejects(network.run("api('/api/runs', {})"), /connection lost/);
  assert.equal(network.calls.length, 1);

  const unavailable = fixture([response(403,{error:expired}),new Error('service unavailable')]);
  await assert.rejects(unavailable.run("api('/api/team', {})"), /service unavailable/);
  assert.equal(unavailable.calls.length, 2);
  assert.equal(unavailable.run('state.token'), 'old-token');
  for (const refresh of [response(503,{error:'offline'}),response(200,null),
      {ok:true,status:200,json:async()=>{throw new Error('invalid json');}}]) {
    const invalid = fixture([response(403,{error:expired}),refresh]);
    await assert.rejects(invalid.run("api('/api/team', {})"));
    assert.equal(invalid.calls.length, 2);
    assert.equal(invalid.run('state.token'), 'old-token');
  }
  for (const token of [undefined, null, 42, '', ' ']) {
    const invalid = fixture([response(403,{error:expired}),response(200,{token})]);
    await assert.rejects(invalid.run("api('/api/team', {})"), /无法更新 Studio 会话/);
    assert.equal(invalid.calls.length, 2);
    assert.equal(invalid.run('state.token'), 'old-token');
  }
  const read = fixture([response(403,{error:expired})]);
  await assert.rejects(read.run("api('/api/state')"), /Missing or invalid/);
  assert.equal(read.calls.length, 1);
  const success = fixture([response(200,{saved:true})]);
  assert.equal((await success.run("api('/api/team', {})")).saved, true);
  assert.equal(success.calls.length, 1);
  console.log('Studio token recovery: stale-token recovery, edit preservation, bounded retry and failure handling passed.');
})().catch(error => {console.error(error); process.exitCode = 1;});
