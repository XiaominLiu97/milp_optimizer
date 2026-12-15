'use strict';
const $=s=>document.querySelector(s);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let roles=[['diagnostic','问题诊断','DIAGNOSE','01'],['milp_projection','MILP 等价改写','FORMULATION','02'],['scip_parameters','SCIP 参数','PARAMETERS','03'],['scip_backend','SCIP Backend','WARM START','04'],['verifier','独立验证','VERIFY','05'],['reporter','结果报告','REPORT','06']];
const statusText={optimal:'已证最优',timelimit:'达到时限',infeasible:'已证不可行',error:'执行错误',succeeded:'调用完成',failed:'调用失败',running:'执行中',waiting:'等待中',responding:'生成响应',tool:'调用工具',tool_pending:'准备工具',tool_result:'工具返回',tool_error:'工具错误',no_change:'保留原方案',rejected:'已拒绝',skipped:'已跳过',completed:'流程已结束',incomplete:'记录未结束',queued:'排队中'};
const eventText={baseline:'建立基线',baseline_solve:'SCIP 基线测量',round:'进入优化轮次',round_started:'轮次开始',round_completed:'轮次结束',agent_started:'Agent 开始调用',agent_completed:'Agent 调用完成',candidate:'候选评测完成',candidate_failed:'候选失败',champion:'更新当前候选',holdout:'独立测试验收',complete:'实验结束',no_change:'保留已有方案',mapping_agent_repair:'映射修复校验',local_seed:'加载历史真实提案',ldst_started:'开始参数试验',ldst_trial:'参数试验',ldst_result:'参数试验结果',skipped:'跳过节点'};
Object.assign(eventText,{mapping_repair_attempt:'映射修复试验',upstream_fallback:'回退到已验证版本',dependency_skipped:'依赖失败 · 跳过'});
Object.assign(eventText,{recipes_compiled:'精确规则已编译',candidate_solve:'SCIP 候选测量'});
Object.assign(eventText,{transport_retry:'网关连接重试'});
const state={id:null,tab:'measurements',split:'all',run:null,runs:[],token:'',agent:null,candidate:null,diffCache:new Map(),busy:false,signature:'',config:{},launch:null};
const date=v=>v?new Date(v).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'—';
const clock=v=>v?new Date(v).toLocaleTimeString('zh-CN',{hour12:false}):'—';
const num=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(3):'—';
const label=v=>statusText[v]||v||'等待记录';
function duration(seconds){if(!Number.isFinite(seconds)||seconds<0)return '—';return seconds<60?Math.round(seconds)+'s':Math.floor(seconds/60)+'m '+Math.round(seconds%60)+'s';}
async function api(path,options){const controller=new AbortController();const timeout=setTimeout(()=>controller.abort(),15000);try{const r=await fetch(path,{cache:'no-store',signal:controller.signal,...options});const data=await r.json();if(!r.ok)throw Error(data.error||`HTTP ${r.status}`);return data;}finally{clearTimeout(timeout);}}
function error(message){$('#error').hidden=!message;$('#error').textContent=message||'';}
function pickRun(id){state.id=id;state.agent=null;state.roleFocus=null;state.candidate=null;state.logfile=null;state.signature='';location.hash=encodeURIComponent(id);renderList();void refresh();}
function runCaption(r){
  if(r.status==='completed'&&state.pipelines?.some(p=>p.agent_run?.endsWith('/'+r.id)))return '模型阶段完成 · 发布见完整流程';
  return r.status==='completed'?(r.improved?'已采用优化候选':'已完成 · 保留基线'):label(r.status);
}
function renderList(){
  $('#run-count').textContent=state.runs.length;
  $('#run-list').innerHTML=state.runs.map((r,i)=>`<button class="run-item ${r.id===state.id?'selected':''}" data-run="${esc(r.id)}"><strong>${date(r.started_at)}<span class="state-dot ${esc(r.status)}"></span></strong><small>${esc(r.id)}</small><p>${esc(runCaption(r))}${r.seeded?' · 接续修复':''}</p></button>`).join('');
}
function datasetDescription(d){return d&&Object.values(d.groups||{}).some(g=>g.length)?['train','validation','test'].map(k=>`${{train:'训练',validation:'验证',test:'测试'}[k]} ${(d.groups[k]||[]).join(' + ')}`).join(' / '):'未记录拓扑划分';}
function renderDatasetPlan(){
  const d=state.nextDataset;
  $('#dataset-plan').hidden=!d?.protocol;
  if(!d?.protocol)return;
  if(state.nextProject==='teccl_full_pipeline_v1'){
    $('#dataset-plan').innerHTML='<div class="dataset-title"><strong>完整流程 · 按拓扑家族隔离</strong><span>本轮重新采集训练数据</span></div><div class="dataset-groups"><div><label>TRAIN · 提案与选参</label><strong>Mesh + DGX1</strong><small>模型训练 6 场景；参数训练 16 场景</small></div><div><label>VALIDATION · 发布门槛</label><strong>NDv2</strong><small>4 场景 × 5 种子 × 2 对照</small></div><div><label>TEST · 冻结验收</label><strong>DGX2</strong><small>4 场景 × 5 种子 × 2 对照</small></div></div><p>另有 Mesh/DGX1 新配置校准 6 场景和配置测试 8 场景。家族不交叉；校准和验证只作接受/拒绝，测试后不继续调参。下方旧版本结果独立展示。</p>';
    return;
  }
  $('#dataset-plan').innerHTML=`<div class="dataset-title"><strong>下一次实验 · 按拓扑类型隔离</strong><span>${esc(state.nextProject)}</span></div><div class="dataset-groups">${['train','validation','test'].map(k=>`<div><label>${{train:'TRAIN · 生成提案',validation:'VALIDATION · 选择候选',test:'TEST · 最终验收'}[k]}</label><strong>${esc(d.groups[k].join(' + '))}</strong><small>${d.counts[k]} 个实例 · 时隙 ${esc(d.horizons[k].join(' / '))}</small></div>`).join('')}</div><p>三个集合不共享拓扑类型；不使用历史候选种子。拓扑构造源码可见，验证用于选择，最终测试后不继续优化。下方历史记录保留原划分。</p>`;
}
function roleState(id){
  const calls=state.run.agents.filter(a=>a.node_id===id);
  const latest=calls[calls.length-1];
  const history=state.run.history.filter(h=>h.node_id===id);
  const last=history[history.length-1];
  if(calls.some(a=>['started','running'].includes(a.call_status.state)))return ['running','调用中'];
  if(latest?.call_status.state==='failed'&&id==='diagnostic'&&state.run.team?.workflow==='exact_recipes_v1')return ['waiting','诊断失败 · 独立节点继续'];
  if(latest?.call_status.state==='failed')return ['failed','调用失败'];
  if(last?.status==='no_change')return ['done','保留原方案'];
  if(last?.status==='dependency_skipped')return ['waiting','上游未通过 · 跳过'];
  if(last?.status==='candidate_failed')return ['failed','候选失败'];
  if(last?.train?.eligible===false)return ['failed','候选未通过'];
  if(latest?.call_status.state==='succeeded')return ['done',id==='verifier'?(latest.approve===false?'审查拒绝':'审查完成'):'调用完成'];
  const events=state.run.events.filter(e=>e.node_id===id);
  if(events.some(e=>e.kind==='skipped'))return ['waiting','已跳过'];
  if(events.some(e=>e.kind==='local_seed'))return ['done','历史提案'];
  return ['waiting',state.run.status==='completed'?'无调用记录':'等待执行'];
}
function renderOverview(){
  const r=state.run, release=r.release, agents=r.agents;
  if(r.team?.nodes?.length)roles=r.team.nodes.filter(n=>n.enabled).map((n,i)=>[n.id,n.label,n.role.toUpperCase(),String(i+1).padStart(2,'0')]);
  $('.workflow-panel .small-pill').textContent=roles.length+' 个角色';
  $('.workflow-panel .workflow-footer span').textContent=r.team?.workflow==='exact_recipes_v1'?'定位 → 三路规则审查 → 程序编译 → SCIP 实验 → 复核与冻结 → 拓扑验收':'诊断 → 候选生成与训练校验 → 独立审查 → 继承或回退 → 最终验收';
  $('#run-title').textContent=r.id;
  $('#run-state').textContent=label(r.status);
  $('#run-state').className='badge '+(r.status==='completed'?'good':r.status==='running'?'live':'warn');
  $('#run-meta').textContent=`${date(r.started_at)} · ${r.team?.workflow==='exact_recipes_v1'?'真实模型决策 · 已知精确模板编译':r.seeded?'接续上一轮真实提案':'真实优化实验'} · ${r.config.claude?.model||'网关模型'} · seed ${(r.config.seeds||[]).join(', ')}`;
  $('#run-split').textContent=`当前记录的数据集：${r.dataset?.topology_disjoint?'按拓扑类型隔离':'跨集合存在相同拓扑'} · ${datasetDescription(r.dataset)}`;
  $('#release-result').textContent=release?(release.selected==='baseline'?'保留基线':release.selected):'待验收';
  const done=agents.filter(a=>a.call_status.state==='succeeded').length;
  const totalElapsed=(new Date(r.status==='running'?Date.now():r.updated_at)-new Date(r.started_at))/1000;
  const evaluated=release?.training_only?new Set(r.measurements.filter(m=>m.series.endsWith('-train')&&!m.series.startsWith('baseline-')).map(m=>m.series)).size:r.history.filter(h=>h.train||h.validation).length;
  const confirmed=release?.improved===true;
  const metrics=[['实际 Agent 调用',String(agents.length),`${done} 次成功 · ${agents.filter(a=>a.call_status.state==='failed').length} 次失败`,'01'],
    ['已评测候选',String(evaluated),'包含未通过或未采用的候选','02'],
    ['实验耗时',duration(totalElapsed),r.status==='running'?'从实验开始计时':'首条至末条运行事件','03'],
    ['发布验收',release?(confirmed?'已通过':'未通过'):'进行中',release?(confirmed?'优化候选被采用':'保留 baseline · 未证实整体提速'):'最终测试后决定采用版本','04']];
  $('#metrics').innerHTML=metrics.map(([title,value,note,n],i)=>`<div class="metric ${i===0?'accent':''}"><label>${title}<span>${n}</span></label><strong>${esc(value)}</strong><p>${esc(note)}</p></div>`).join('');
  const last=r.events[r.events.length-1];
  $('#current-phase').textContent=r.status==='completed'?'本轮流程结束。节点完成不代表候选通过最终验收。':last?(eventText[last.kind]||last.kind)+' · '+(last.message||last.name||''):'等待第一个运行事件';
  $('#workflow').innerHTML=roles.map(([id,name,en,n])=>{const [kind,caption]=roleState(id);return `<button class="agent-card ${kind} ${state.agent&&r.agents.find(a=>a.id===state.agent)?.node_id===id?'selected':''}" data-role="${id}"><div class="agent-top"><span class="agent-icon">${kind==='done'?'✓':kind==='failed'?'!':n}</span><span class="agent-number">${n}</span></div><h3>${name}</h3><div class="english">${en}</div><div class="agent-state ${kind}"><i>●</i>${caption}</div></button>`;}).join('');
  $('#decision').hidden=!release;
  if(release){
    const reasons=release.holdout?.reasons||[];
    const audit=r.audit?.passed?` 后续集成审查另修正了 NDv2 单机箱映射边界，${r.audit.structural_count} 组结构 / ${r.audit.numerical_count} 组数值检查通过；原始发布结论未改写。`:'';
    $('#decision').className='decision '+(confirmed?'success':'');
    $('#decision').innerHTML=`<span class="decision-icon">${confirmed?'✓':'↳'}</span><div><h3>${confirmed?'最终测试通过，采用优化候选':'候选未通过完整测试门槛，发布仍采用基线'}</h3><p>${esc(reasons.map(s=>s.replace('candidate did not prove optimality','候选未证明最优性')).join('；')||'验收未确认稳定加速。')}${esc(audit)}</p></div>`;
  }
  if(release?.training_only){
    $('#run-state').textContent='模型训练阶段完成';
    $('#release-result').textContent=release.formulation_accepted?'已冻结 formulation':'采用原模型';
    $('#decision').innerHTML='<div><h3>模型阶段完成，最终发布由上方完整流程决定</h3><p>本阶段只使用训练集；广泛参数搜索、校准、验证、测试和发布见上方阶段面板。</p></div>';
    const lastMetric=$('#metrics .metric:last-child');if(lastMetric)lastMetric.innerHTML='<label>发布验收<span>04</span></label><strong>完整流程接管</strong><p>本阶段不作发布决定</p>';
  }
  $('#record-count').textContent=`${r.events.length} EVENTS`;
  $('#updated-at').textContent='最近事件 '+date(r.updated_at);
  const comparison=r.expert_comparison;
  $('#expert-comparison').hidden=!comparison?.started;
  if(comparison?.started)$('#expert-comparison').innerHTML=renderExpertComparison(comparison);
}
function renderExpertComparison(comparison){
  const s=comparison.summary||{}, rows=comparison.measurements||[];
  const names={baseline:'原始 TECCL',expert:'此前人工优化',team:'本次弱模型团队'};
  const done=typeof s.reproduction_passed==='boolean';
  return `<div class="panel-heading"><div><h2>与此前人工优化对照 <span class="small-pill">${done?(s.reproduction_passed?'复现通过':'复现未通过'):'复测中'}</span></h2><p>NDv2 原始迭代流程 · 相同 backend · 冷启动 · 3 个 seed</p></div></div><table><thead><tr><th>版本</th><th>SCIP 中位数</th><th>流程中位数</th></tr></thead><tbody>${Object.entries(names).map(([id,name])=>`<tr><td>${name}</td><td>${num(s.iterative_scip_medians?.[id])} s</td><td>${num(s.iterative_wall_medians?.[id])} s</td></tr>`).join('')}</tbody></table><div class="change-body"><p>${done?`相对原版 ${num(s.baseline_over_team)}×；团队耗时 / 人工优化耗时 ${num(s.team_over_expert)}。原模型解验证：${s.quality_audit_passed?'通过':'未通过'}。`:`已完成 ${rows.length}/12 组对照，尚不报告汇总倍数。`}</p><p class="muted">采用此前专家规则库，模型选择与审查，程序生成代码；不代表模型独立发现这些变换。固定 11 时隙测试另行检查最优性，超时不计作完成时间倍数。</p></div>`;
}
function renderAdaptiveTuning(tuning){
  const p=tuning.progress||{},s=tuning.summary||{};
  const stages={calibration:'新配置校准',validation:'NDv2 拓扑验证',topology_test:'DGX2 拓扑测试',configuration_test:'新参数配置测试',completed:'评测完成'};
  return `<div class="panel-heading"><div><h2>按场景特征选择 SCIP 参数</h2><p>Mesh / DGX1 训练 · NDv2 验证 · DGX2 测试 · 不足以支持选参时回退默认</p></div><span class="badge">${esc(stages[p.stage]||'准备中')}</span></div><div class="change-body"><p>已测 ${esc(p.measurements||0)} 次 · 耗时 ${duration(p.offline_seconds)} · ${esc(p.current_instance||'')} ${esc(p.current_profile||'')}</p><p>复用 192 条训练记录，候选包含默认及 3 套参数。至少两个相近训练场景显示一致收益才选用；结构或语义未见、超出局部范围、SCIP 版本不匹配时回退默认。</p>${s.deployment?`<p>资格：${esc(s.deployment)}</p>`:''}</div>${s.comparisons?`<table><thead><tr><th>集合</th><th>非默认选择</th><th>完整场景</th><th>完整场景速度比</th><th>证明退化</th><th>选择耗时</th></tr></thead><tbody>${Object.entries(s.comparisons).map(([key,r])=>`<tr><td>${esc(key)}</td><td>${r.selected_calls}/${r.total_calls}</td><td>${r.cases.filter(c=>c.all_pairs_proven_equal).length}/${r.cases.length}</td><td>${num(r.geomean_completed_case_speedup)}×</td><td>${r.proof_regressions.length}</td><td>${num(r.median_selection_ms)} ms</td></tr>`).join('')}</tbody></table>`:''}<p class="muted">回退默认的速度波动不算参数加速；未完成证明不算完成求解加速。${esc(tuning.run)}</p>`;
}
function renderBackendTuning(tuning){
  if(tuning.kind==='adaptive'||tuning.summary?.kind==='adaptive')return renderAdaptiveTuning(tuning);
  const p=tuning.progress||{},s=tuning.summary||{};
  const stages={screen:'训练集 · 参数初筛',refine:'训练集 · 多种子复评',validation:'NDv2 · 独立验证',topology_test:'DGX2 · 冻结拓扑测试',configuration_test:'未见配置 · 冻结测试',completed:'测量完成'};
  return `<div class="panel-heading"><div><h2>SCIP backend 离线调优</h2><p>训练 Mesh / DGX1 · 验证 NDv2 · 测试 DGX2 · 固定 MILP · 关闭热启动</p></div><span class="badge">${esc(stages[p.stage]||'准备中')}</span></div><div class="change-body"><p>已测 ${esc(p.measurements||0)} 次 · 耗时 ${duration(p.offline_seconds)} · 当前 ${esc(p.current_instance||s.challenger||'—')} / ${esc(p.current_profile||'')}</p><p>16 个训练场景，24 个初始参数配置，再组合优胜参数；验证和测试使用 5 个新随机种子。gap=0，未完成求解不会作为加速成功。</p>${s.deployment?`<p>部署决定：${esc(s.deployment)}</p>`:''}</div>${s.comparisons?`<table><thead><tr><th>集合</th><th>完整场景</th><th>完成场景加速</th><th>场景胜率</th><th>未完成配对</th><th>稳定性门槛</th></tr></thead><tbody>${Object.entries(s.comparisons).map(([key,r])=>`<tr><td>${esc(key)}</td><td>${r.cases?.filter(c=>c.all_pairs_proven_equal).length??0}/${r.cases?.length??0}</td><td>${num(r.geomean_completed_case_speedup)}×</td><td>${Math.round(r.case_win_fraction*100)}%</td><td>${r.unresolved_pairs.length}</td><td>${r.accepted?'通过':'未通过'}</td></tr>`).join('')}</tbody></table>`:''}<p class="muted">加速比仅涵盖所有种子同质量完成的场景（含证明不可行），不能代表含超时的整个集合。${esc(tuning.run)} · 当前离线实验与下方已部署策略分开显示</p>`;
}
function renderTransferSummary(transfer){
  const titles={'mesh-more-bandwidth':'Mesh · 带宽变化','mesh-more-latency':'Mesh · 时延变化','mesh-different-size':'Mesh · 节点数量变化','dgx1-link-change':'DGX1 · 单链路变化','validation-ndv2':'NDv2 · 独立验证','dgx2-new-family-and-latency':'DGX2 · 时延过大 / 8 时隙','dgx2-feasible-new-config':'DGX2 · 新带宽与时延'};
  return `<div class="panel-heading"><div><h2>离线优化 → 新场景求解</h2><p>Mesh / DGX1 训练 · NDv2 验证 · DGX2 测试 · 新输入不调用 agent</p></div></div><table><thead><tr><th>新场景</th><th>原版总时间</th><th>冻结加速总时间</th><th>精确结果</th></tr></thead><tbody>${(transfer.cases||[]).map(c=>`<tr><td>${esc(titles[c.id]||c.id)}</td><td>${num(c.pipeline_medians.original)} s</td><td>${num(c.pipeline_medians.accelerated)} s</td><td>${c.all_optimal_same_objective?'相同最优目标':c.all_proven_infeasible?'均证明不可行':'需要检查'}</td></tr>`).join('')}</tbody></table><div class="change-body"><p>复用精确 formulation；兼容调度经新模型校验后才作为初始解。该迁移包保留默认 SCIP 参数，小实例自动跳过额外调度校验。</p><p class="muted">工作进程内总时间中位数，3 个 seed，不含解释器启动；配置测试与拓扑类型测试分开，历史开发已见过这些拓扑源码。</p><pre class="diff">./run-transfer-solver.ps1 -InputFile examples/transfer-scenarios/mesh-more-latency.json -OutputFile results/new-scenario.json</pre><p class="muted">冻结包：${esc(transfer.bundle)}</p></div>`;
}
function candidateName(){
  const selected=state.run.release?.selection_before_holdout;
  if(selected&&selected!=='baseline'&&selected!=='deferred_to_pipeline')return selected;
  return [...state.run.history].reverse().find(h=>h.train&&h.name!=='baseline')?.name||state.run.measurements.find(m=>!m.series.startsWith('baseline-'))?.series.replace(/-(train|validation|test)$/,'');
}
function pairedRows(){
  const name=candidateName();
  const rows=[];
  for(const split of ['train','validation','test']){
    if(state.split!=='all'&&state.split!==split)continue;
    const base=state.run.measurements.filter(m=>m.series==='baseline-'+split);
    const after=state.run.measurements.filter(m=>m.series===name+'-'+split);
    const keys=new Set([...base,...after].map(m=>JSON.stringify([m.instance_id,m.seed])));
    for(const key of keys){const [id,seed]=JSON.parse(key);rows.push({split,id,seed,b:base.find(m=>m.instance_id===id&&m.seed===seed),c:after.find(m=>m.instance_id===id&&m.seed===seed)});}
  }
  return rows;
}
function ratio(b,c){return b?.status==='optimal'&&c?.status==='optimal'&&b.feasible===true&&c.feasible===true&&c.solve_time>0&&Math.abs(b.objective-c.objective)<=1e-6?b.solve_time/c.solve_time:null;}
function renderMeasurements(){
  const rows=pairedRows();
  function cell(m,other,isCandidate){if(!m)return `<span class="muted">${state.run.status==='completed'?'未执行':'等待测量'}</span>`;const max=Math.max(m.solve_time||0,other?.solve_time||0,0.001);return `<div class="time-number ${isCandidate?'candidate':''}">${num(m.solve_time)} <span class="muted">s</span></div><div class="mini-bar ${isCandidate?'green':''}"><i style="width:${Math.min(100,Math.max(0,(m.solve_time||0)/max*100))}%"></i></div><span class="status-label ${m.status==='optimal'?'':'warn'}">${esc(label(m.status))}${m.status==='timelimit'&&typeof m.gap==='number'?' · gap '+(m.gap*100).toFixed(2)+'%':''}</span>`;}
  return `<div class="evidence-toolbar"><div class="segmented">${[['all','全部'],['train','训练'],['validation','验证'],['test','测试']].map(([v,t])=>`<button class="${state.split===v?'active':''}" data-split="${v}">${t}</button>`).join('')}</div><div class="legend"><span><i></i>原模型</span><span><i></i>候选 · 仅 SCIP 时间</span></div></div><div class="table-wrap"><table><thead><tr><th>实例 / 集合</th><th>基线求解</th><th>候选求解</th><th>同质量提速</th><th>原模型校验</th></tr></thead><tbody>${rows.map(({split,id,seed,b,c})=>{const speed=ratio(b,c);return `<tr><td><strong>${esc(id)}</strong><small>${{train:'TRAIN / 训练',validation:'VALIDATION / 验证',test:'TEST / 测试'}[split]} · seed ${esc(seed)}</small></td><td>${cell(b,c,false)}</td><td>${cell(c,b,true)}</td><td>${speed!==null?`<span class="ratio">${speed.toFixed(2)}×</span>`:'<span class="muted">不可比</span>'}</td><td>${c?.feasible===true?'<span class="verified">✓ 已通过</span>':c?.status==='infeasible'?'<span class="muted">已证不可行</span>':c?'<span class="failed-text">未通过 / 无解</span>':'—'}</td></tr>`;}).join('')}</tbody></table></div>${!rows.length?'<div class="empty">测量完成后自动展示对照结果</div>':''}<div class="table-note">候选：${esc(candidateName()||'尚未产生')}。仅双方已证最优、目标一致且原模型校验通过时计算 SCIP 提速；超时不折算倍数。<br>这里展示候选实验，最终采用版本以发布验收为准。</div>`;
}
function renderAgents(){
  const agents=state.run.agents;
  if(state.roleFocus&&!agents.some(a=>a.node_id===state.roleFocus)){
    const node=state.run.team.nodes?.find(n=>n.id===state.roleFocus);
    return `<div class="agent-detail"><h3>${esc(roles.find(r=>r[0]===state.roleFocus)?.[1]||state.roleFocus)}</h3><p class="muted">本次尚无该角色的调用记录；节点可能在等待依赖，或已被跳过。</p><h4>已配置的优化流程</h4><p class="prose">${esc(node?.prompt||'没有保存流程定义')}</p></div>`;
  }
  if(!agents.length)return '<div class="empty">Agent 尚未开始；可能正在建立 SCIP 基线。</div>';
  let a=agents.find(a=>a.id===state.agent)||agents[0];state.agent=a.id;
  const node=state.run.team.nodes?.find(n=>n.id===a.node_id);
  const title=roles.find(r=>r[0]===a.node_id)?.[1]||a.node_id||a.role;
  return `<div class="agent-detail-layout"><aside class="invocations">${agents.map(x=>`<button class="invocation ${x.id===a.id?'active':''}" data-invocation="${esc(x.id)}"><strong>${esc(roles.find(r=>r[0]===x.node_id)?.[1]||x.role)}</strong><small>${esc(x.id.split('/').pop())}</small><small>${esc(label(x.call_status.state))} · ${duration(x.call_status.elapsed_seconds)}</small></button>`).join('')}</aside><div class="agent-detail"><h3>${esc(title)} <span class="badge">${esc(label(a.call_status.state))}</span></h3><div class="detail-meta"><span>${esc(a.model||a.call_status.model)}</span><span>${date(a.call_status.started_at)}</span><span>${duration(a.call_status.elapsed_seconds)}</span></div><h4>实际输出 · Agent 陈述，仍需机械验收</h4><div class="prose">${esc(a.summary||'尚未写入完整响应；等待 agent 返回。')}</div><h4>提案文件</h4><div class="prose">${esc(a.files?.length?a.files.join(' · '):'无文件改写')}</div><details><summary>查看这个 agent 的优化流程</summary><p class="prose">${esc(node?.prompt||'本次未保存流程定义')}</p></details><details><summary>调用阶段记录 · ${a.trace.length} 条</summary><div class="prose">${a.trace.map(t=>esc(clock(t.at)+'  '+label(t.phase)+(t.tool?' · '+t.tool:''))).join('\n')}</div></details></div></div>`;
}
function renderEvents(){return `<div class="event-list">${[...state.run.events].reverse().map(e=>`<div class="event"><time>${clock(e.timestamp)}</time><span class="event-marker"></span><div><h4>${esc(eventText[e.kind]||e.kind)}${e.passed_training_checks!==undefined?' · '+(e.passed_training_checks?'校验通过':'校验未通过'):''}</h4><p>${esc(e.message||e.name||e.node_id||'')}${e.status?' · '+esc(label(e.status)):''}</p></div></div>`).join('')}</div>`;}
function changes(){
  const names=state.run.candidate_ids||[];
  if(!names.length)return '<div class="empty">尚未生成代码候选。无改动提案会保留已有版本。</div>';
  if(!names.includes(state.candidate))state.candidate=candidateName()&&names.includes(candidateName())?candidateName():names[0];
  const key=state.id+'/'+state.candidate,data=state.diffCache.get(key);
  if(!data)void loadDiff(state.id,state.candidate);
  return `<div class="change-body"><p class="muted">相对于本次冻结原模型的代码差异。失败候选也保留以便审查。</p><select id="candidate-select" aria-label="选择代码候选">${names.map(n=>`<option value="${esc(n)}" ${n===state.candidate?'selected':''}>${esc(n)}</option>`).join('')}</select><div>${!data?'<p class="muted">正在读取代码差异…</p>':data.error?`<p class="failed-text">${esc(data.error)}</p>`:data.files.map(f=>`<h3>${esc(f.name)}${f.truncated?' · 显示前 100 KB':''}</h3><pre class="diff">${f.diff.split('\n').map(line=>`<span class="${line.startsWith('+')?'added':line.startsWith('-')?'removed':line.startsWith('@@')?'hunk':''}">${esc(line)}</span>`).join('\n')}</pre>`).join('')||'<p class="muted">与原模型没有文件差异。</p>'}</div></div>`;
}
async function loadDiff(id,name){const key=id+'/'+name;state.diffCache.set(key,{files:[],loading:true});try{state.diffCache.set(key,await api(`/api/monitor/runs/${encodeURIComponent(id)}/diff/${encodeURIComponent(name)}`));}catch(e){state.diffCache.set(key,{error:e.message});}if(state.tab==='changes'&&state.id===id&&state.candidate===name)renderTab();}
function solverLogs(){
  const logs=state.run.logs||[];
  if(!logs.length)return '<div class="empty">SCIP 开始求解后，这里会显示实际日志。</div>';
  const name=logs.some(l=>l.name===state.logfile)?state.logfile:logs[0].name;
  void loadLog(state.id,name);
  return `<div class="change-body"><p class="muted">读取 SCIP 实际日志尾部；自动跟随文件写入，最多显示最后 64 KB。</p><select id="log-select" aria-label="选择 SCIP 日志"><option value="">自动跟随最新日志</option>${logs.map(l=>`<option value="${esc(l.name)}" ${state.logfile===l.name?'selected':''}>${esc(l.name)}</option>`).join('')}</select><pre class="diff" id="solver-log">正在读取日志…</pre></div>`;
}
async function loadLog(id,name){try{const data=await api(`/api/monitor/runs/${encodeURIComponent(id)}/log/${encodeURIComponent(name)}`);if(state.id===id&&state.tab==='solver'&&(!state.logfile||state.logfile===name)&&$('#solver-log'))$('#solver-log').textContent=(data.truncated?'… 日志尾部 …\n':'')+data.text;}catch(e){if($('#solver-log'))$('#solver-log').textContent=e.message;}}
function renderTab(){
  if(!state.run)return;
  document.querySelectorAll('[data-tab]').forEach(b=>{b.classList.toggle('active',b.dataset.tab===state.tab);b.setAttribute('aria-selected',String(b.dataset.tab===state.tab));});
  $('#tab-body').innerHTML=state.tab==='measurements'?renderMeasurements():state.tab==='agents'?renderAgents():state.tab==='events'?renderEvents():state.tab==='solver'?solverLogs():changes();
}
function renderPipeline(pipelines){
  const p=pipelines.find(p=>p.id===state.pipelineId)||pipelines[0];
  if(!p)return '<div class="panel-heading"><div><h2>完整优化流程</h2><p>一键运行：MILP 团队 → 广泛搜索 → 选择器训练 → 校准 → 拓扑验证与测试 → 审计 → 发布。</p></div></div>';
  const labels={pending:'等待',running:'运行中',completed:'完成',failed:'失败',skipped:'跳过'};
  return `<div class="panel-heading"><div><h2>完整优化流程 · ${esc(labels[p.status]||p.status)}</h2><p>Mesh / DGX1 训练 · NDv2 验证 · DGX2 测试 · Gap = 0</p></div><select id="pipeline-select" aria-label="完整流程历史">${pipelines.map(v=>`<option value="${esc(v.id)}" ${v.id===p.id?'selected':''}>${esc(v.id)}</option>`).join('')}</select></div>${p.heartbeat_stale?'<p class="error">心跳中断，进度可能已停止；请检查运行日志。</p>':''}${p.error?`<p class="error">${esc(p.error)}</p>`:''}<div class="pipeline-stages">${p.stages.map((s,i)=>{
    const r=s.result||{},v=s.status==='running'?(s.progress||{}):{};
    const details=[];
    if(v.measurements!=null)details.push(`累计已测 ${v.measurements} 次`);
    if(v.current_instance)details.push(v.current_instance);
    if(v.current_profile)details.push(v.current_profile);
    if(r.profiles!=null)details.push(`${r.profiles} 套参数 · ${r.measurements} 次测量`);
    if(r.challenger)details.push(`训练最优 ${r.challenger}`);
    if(r.recipes)details.push(`采用 ${r.recipes.join(', ')||'原模型'}`);
    if(r.selected_calls!=null)details.push(`非默认选参 ${r.selected_calls}/${r.total_calls} · 同质量完成 ${r.complete_cases}/${r.cases}`);
    if(r.speedup!=null)details.push(`完成场景几何均值 ${Number(r.speedup).toFixed(2)}×（含默认回退的计时波动）`);
    if(r.gate)details.push(r.gate.accepted?'通过发布门槛':'未通过发布门槛');
    if(r.proof_regressions!=null)details.push(`证明退化 ${r.proof_regressions}`);
    if(r.frozen_before_calibration)details.push('本次训练数据 · 校准前已冻结');
    if(r.passed)details.push('数据来源、冻结哈希与精确性审计通过');
    if(r.status)details.push(r.status==='published'?'已发布新版本':'保留上次已验证版本');
    if(r.reasons?.length)details.push(r.reasons.join(', '));
    if(r.agent_failed)details.push('报告 Agent 失败，已生成程序报告');
    if(r.summary)details.push('Agent 报告已生成');
    if(s.error)details.push(s.error);
    return `<article class="pipeline-stage ${esc(s.status)}"><strong>${i+1}. ${esc(s.label)}</strong><span>${s.kind==='agent'?'Agent':'程序执行'} · ${esc(labels[s.status]||s.status)}</span><p>${details.map(esc).join(' · ')||'—'}</p>${r.summary?`<details><summary>展开报告</summary><p>${esc(r.summary)}</p></details>`:''}</article>`;
  }).join('')}</div><div class="workflow-footer"><span>报告：runs/full-pipeline/${esc(p.id)}/report.md</span>${p.agent_run?`<button class="btn quiet" data-run="${esc(p.agent_run.split('/').pop())}">查看本轮 Agent 详情</button>`:''}</div>`;
}
async function refresh(){
  if(state.busy)return;state.busy=true;
  try{
    const data=await api('/api/monitor/runs');state.token=data.token;state.runs=data.runs;state.config=data.config;state.launch=data.launch;state.nextDataset=data.next_dataset;state.nextProject=data.next_project;renderDatasetPlan();
    state.pipelines=data.pipelines||[];$('#full-pipeline').innerHTML=renderPipeline(state.pipelines);
    $('#backend-tuning').hidden=!data.backend_tuning?.run;
    if(data.backend_tuning?.run)$('#backend-tuning').innerHTML=renderBackendTuning(data.backend_tuning);
    $('#transfer-summary').hidden=!data.transfer?.cases?.length;
    if(data.transfer?.cases?.length)$('#transfer-summary').innerHTML=renderTransferSummary(data.transfer);
    const hasRun=state.runs.some(r=>r.id===state.id);
    if(!hasRun){state.id=state.runs[0]?.id||null;state.signature='';}
    // Follow a newly started run when its first event arrives.
    if(data.launch.active){const active=state.runs.find(r=>r.status==='running');if(active&&state.followLaunch){state.id=active.id;state.followLaunch=false;state.signature='';}}
    renderList();$('#launch').textContent='＋ 一键运行完整流程';$('#launch').disabled=data.launch.active||state.pipelines.some(p=>p.status==='running'&&!p.heartbeat_stale)||!data.can_start;
    const launchText=data.launch.active?'实验正在后台运行。新事件与测量会自动更新；关闭页面不会停止实验。':data.launch.exit_code?'启动或运行失败：'+(data.launch.error||'请检查本地运行日志'):'';
    $('#launch-status').hidden=!launchText;$('#launch-status').textContent=launchText;
    if(state.id){
      const r=await api('/api/monitor/runs/'+encodeURIComponent(state.id));
      const signature=JSON.stringify(r);
      state.run=r;renderOverview();
      if(signature!==state.signature){state.signature=signature;renderTab();}
      $('#dashboard').hidden=false;$('#empty').hidden=true;
    }else{$('#empty').hidden=false;$('#dashboard').hidden=true;}
    $('#loading').hidden=true;$('#connection').textContent='本地服务已连接';$('#connection-dot').classList.remove('offline');error('');
  }catch(e){error('暂时无法同步：'+e.message+'。保留上次结果，将自动重试。');$('#connection').textContent='等待重新连接';$('#connection-dot').classList.add('offline');$('#loading').hidden=true;}
  finally{state.busy=false;}
}
function boot(){
  try{state.id=decodeURIComponent(location.hash.slice(1))||null;}catch{state.id=null;}
  document.addEventListener('click',event=>{
    const run=event.target.closest('[data-run]');if(run){state.followLaunch=false;pickRun(run.dataset.run);return;}
    const tab=event.target.closest('[data-tab]');if(tab){state.tab=tab.dataset.tab;renderTab();return;}
    const split=event.target.closest('[data-split]');if(split){state.split=split.dataset.split;renderTab();return;}
    const invocation=event.target.closest('[data-invocation]');if(invocation){state.roleFocus=null;state.agent=invocation.dataset.invocation;renderTab();renderOverview();return;}
    const role=event.target.closest('[data-role]');if(role){const a=[...state.run.agents].reverse().find(a=>a.node_id===role.dataset.role);state.roleFocus=role.dataset.role;state.tab='agents';state.agent=a?.id;renderTab();renderOverview();$('.evidence-panel').scrollIntoView({behavior:'smooth',block:'start'});}
  });
  document.addEventListener('change',e=>{if(e.target.id==='pipeline-select'){state.pipelineId=e.target.value;$('#full-pipeline').innerHTML=renderPipeline(state.pipelines);}if(e.target.id==='candidate-select'){state.candidate=e.target.value;renderTab();}if(e.target.id==='log-select'){state.logfile=e.target.value;renderTab();}});
  $('#refresh').onclick=()=>void refresh();
  $('#launch').onclick=()=>{const c=state.config;$('#launch-config').textContent=`${datasetDescription(state.nextDataset)}\n模型团队 ${c.rounds||1} 轮 · ${c.time_limit||30}s / MILP\n广泛搜索 24 套基础参数 + 至多 6 套组合；训练复评 3 个种子\n校准 3 个种子；验证与测试 5 个种子，20s / MILP\n训练后冻结 → 校准 → 拓扑验证与测试 → 审计 → 发布或保留旧版本\nGap = ${c.gap_limit??0} · ${c.claude?.model||'网关模型'}`;$('#launch-dialog').showModal();};
  $('#confirm-launch').onclick=async()=>{const b=$('#confirm-launch');b.disabled=true;try{await api('/api/monitor/start',{method:'POST',headers:{'X-Monitor-Token':state.token}});state.followLaunch=true;state.pipelineId=null;$('#launch-dialog').close();await refresh();}catch(e){$('#launch-dialog').close();error(e.message);}finally{b.disabled=false;}};
  void refresh();setInterval(()=>void refresh(),3000);
}
if(typeof document!=='undefined')boot();
