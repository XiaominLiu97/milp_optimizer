"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, character => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[character]);
const clone = value => JSON.parse(JSON.stringify(value));
const paths = {
  workflow:'<rect x="3" y="3" width="6" height="6" rx="1.5"/><rect x="15" y="15" width="6" height="6" rx="1.5"/><path d="M6 9v9h9M9 6h9v9"/>',
  activity:'<path d="M3 12h4l3-7 4 14 3-7h4"/>',
  folder:'<path d="M3 7V5a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  'chevron-right':'<path d="m9 5 7 7-7 7"/>',
  layers:'<path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/>',
  save:'<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h12l4 4v12a2 2 0 0 1-2 2z"/><path d="M7 3v6h10V3M7 21v-8h10v8"/>',
  play:'<path d="m8 4 12 8-12 8z"/>',
  settings:'<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="8" cy="6" r="2" fill="currentColor" stroke="none"/><circle cx="16" cy="12" r="2" fill="currentColor" stroke="none"/><circle cx="10" cy="18" r="2" fill="currentColor" stroke="none"/>',
  upload:'<path d="M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5"/>',
  download:'<path d="M12 3v13m-5-5 5 5 5-5M4 16v5h16v-5"/>',
  plus:'<path d="M12 5v14M5 12h14"/>',
  move:'<path d="M12 3v18M3 12h18M9 6l3-3 3 3M9 18l3 3 3-3M6 9l-3 3 3 3M18 9l3 3-3 3"/>',
  maximize:'<path d="M8 3H3v5M16 3h5v5M3 16v5h5M21 16v5h-5"/>',
  shield:'<path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6z"/><path d="m8 12 3 3 5-6"/>',
  'arrow-right':'<path d="M4 12h16m-6-6 6 6-6 6"/>',
  cursor:'<path d="m5 3 14 9-7 2-3 7z"/>',
  refresh:'<path d="M20 11a8 8 0 0 0-14-5L3 9M3 3v6h6M4 13a8 8 0 0 0 14 5l3-3m0 6v-6h-6"/>',
  search:'<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
  formula:'<path d="M18 4H6l6 8-6 8h12"/>',
  spark:'<path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5z"/>',
  report:'<path d="M14 3H5v18h14V8zM14 3v5h5M8 12h8M8 16h6"/>',
  eye:'<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  copy:'<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V3H3v13h5"/>',
  trash:'<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7"/>',
  close:'<path d="m6 6 12 12M6 18 18 6"/>',
  stop:'<rect x="5" y="5" width="14" height="14" rx="1"/>',
  lock:'<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V6a4 4 0 0 1 8 0v4"/>',
  code:'<path d="m8 6-6 6 6 6m8-12 6 6-6 6M14 3l-4 18"/>',
  check:'<path d="m5 12 4 4L19 6"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v6l4 2"/>'
};
const icon = name => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${paths[name] || paths.code}</svg>`;
function hydrateIcons(root = document) { $$('[data-icon]', root).forEach(element => { element.innerHTML = icon(element.dataset.icon); }); }
const roleInfo = {
  diagnostic:{label:'结构诊断',en:'DIAGNOSTIC',icon:'search',description:'分析模型结构与基线求解瓶颈'},
  formulation:{label:'模型改写',en:'FORMULATION',icon:'formula',description:'优化变量、约束和线性松弛'},
  tuning:{label:'SCIP 调优',en:'SOLVER TUNING',icon:'settings',description:'探索针对模型族的求解参数'},
  heuristic:{label:'专用算法',en:'HEURISTICS',icon:'spark',description:'构建初始解、邻域及求解组件'},
  verifier:{label:'独立审查',en:'VERIFICATION',icon:'shield',description:'审查模型改写和原模型一致性'},
  reporter:{label:'结果报告',en:'REPORTER',icon:'report',description:'总结实测证据与最终交付结果'}
};
const contextInfo = {
  sources:['当前模型代码','候选所基于版本的可见文件'], original_sources:['原始模型代码','不可变参考模型的可见文件'],
  candidate_sources:['候选模型代码','用于审查的候选文件'], instances:['训练实例','参与搜索的参数样本'],
  measurements:['当前测量','当前模型的实际 SCIP 结果'], reference_measurements:['参考测量','原始模型的基线测量'],
  diagnostic:['诊断结果','诊断 agent 的结构分析'], history:['实验历史','此前已完成候选的实测表现'],
  upstream:['上游结果','可包含完整提案代码，不受源码勾选过滤'], proposal:['待审查提案','完整候选提案代码与说明，不受源码勾选过滤'],
  objective:['评测目标','gap、预算及验收条件'], solver_versions:['求解环境','求解器与运行时版本'],
  release:['发布结果','最终验收结果与版本信息'], reference_material:['参考材料','该 agent 的可编辑方法与论文摘编'], loop_state:['循环状态','当前轮次、剩余预算与连续未改进轮数']
};
const proposers = ['formulation','tuning','heuristic'];
const sourceNames = ['model.py','mapping.py','solver.py','settings.json','domain.json'];
const state = {team:null, config:{}, project:'', projects:[], models:['milp-agent'], readiness:{claude_available:false,credential_configured:false}, runs:[], roles:{}, contextKeys:[], token:'', meshRelease:null, selected:null,
  inspectorTab:'settings', view:'design', zoom:1, dirty:false, busy:false, selectedRun:null, runTab:'logs', job:null, polling:false};

function toast(message, error = false) {
  const item = document.createElement('div'); item.className = `toast${error ? ' error' : ''}`; item.textContent = message;
  $('#toast-region').append(item); setTimeout(() => item.remove(), error ? 8500 : 4000);
}
async function api(path, body, method) {
  const options = {method:method || (body === undefined ? 'GET' : 'POST'), headers:{}, cache:'no-store'};
  if (body !== undefined) { options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body); }
  for (let attempt = 0; attempt < 2; attempt++) {
    if (body !== undefined) options.headers['X-Studio-Token'] = state.token;
    const response = await fetch(path, options);
    const data = await response.json().catch(() => ({error:`服务器返回了非 JSON 响应 (${response.status})`}));
    if (!response.ok) {
      // The server rejects this exact error before dispatching any operation.
      // Never replay ambiguous network failures or other authorization errors.
      if (attempt === 0 && options.method === 'POST' && response.status === 403
          && data.error === 'Missing or invalid Studio token; refresh this page') {
        const session = await api('/api/state');
        if (typeof session?.token !== 'string' || !session.token.trim()) throw new Error('无法更新 Studio 会话，请刷新页面后重试');
        state.token = session.token; // Keep local edits, selection and run state intact.
        continue;
      }
      throw new Error(data.error || `请求失败 (${response.status})`);
    }
    return data;
  }
}
function setDirty(dirty = true) {
  state.dirty = dirty;
  $('#save-status').classList.toggle('dirty', dirty);
  $('#save-status').innerHTML = `<span class="tiny-dot"></span>${dirty ? '未保存的修改' : '已保存'}`;
}
function selectedNode() { return state.team?.nodes.find(node => node.id === state.selected); }
function effectiveModel(node) { return node?.model || state.config.claude?.model || 'milp-agent'; }
function modelOptions(current = '', inherit = true) {
  const values = Array.from(new Set([...state.models, ...(current ? [current] : [])]));
  return (inherit ? `<option value="" ${current?'':'selected'}>继承默认 · ${escapeHTML(effectiveModel(null))}</option>` : '')
    + values.map(value=>`<option value="${escapeHTML(value)}" ${current===value?'selected':''}>${escapeHTML(value)}${state.models.includes(value)?'':'（已配置）'}</option>`).join('');
}
function role(node) { return roleInfo[node.role] || {label:node.role,en:node.role,icon:'code'}; }
function nodePosition(node, index) { return {x:Number(node.position?.x ?? (40 + (index % 3) * 290)),y:Number(node.position?.y ?? (40 + Math.floor(index / 3) * 170))}; }
function ensurePositions() { state.team.nodes.forEach((node,index) => { node.position = nodePosition(node,index); }); }
function projectLabel(path) {
  const slug = (path || '').split(/[\\/]/).filter(Boolean).pop();
  if (slug === 'teccl_allgather_ndv2') return 'NDv2 · TECCL AllGather';
  return state.projects.find(p => p.path === path)?.label || slug || '未知项目';
}
function hasMeshRelease(path) {
  return /(?:^|[\\/])examples[\\/]teccl_allgather[\\/]?$/.test(path || '');
}
function updateHeading() {
  $('#team-heading').textContent = state.team?.name || '优化团队';
  $('#node-count').textContent = `${state.team?.nodes.filter(node => node.enabled !== false).length || 0} agents`;
  $('#project-name').textContent = state.project ? projectLabel(state.project) : '选择项目';
  renderTecclRelease();
  $('#project-path').textContent = state.project;
  $('#project-button').title = state.project || '选择模型项目';
  renderConfigSummary();
}
function renderConfigSummary() {
  const c = state.config;
  $('#config-summary').innerHTML = `<span>轮次<strong>${escapeHTML(c.rounds ?? 3)}</strong></span><span>提前停止<strong>${c.no_improvement_patience?escapeHTML(c.no_improvement_patience)+' 轮未改进':'关闭'}</strong></span><span>并发 agent<strong>${escapeHTML(c.parallel_agents ?? 3)}</strong></span><span>单次求解<strong>${escapeHTML(c.time_limit ?? 30)}s</strong></span><span>目标 gap<strong>${Number(c.gap_limit || 0) * 100}%</strong></span><span>验收加速比<strong>≥ ${escapeHTML(c.min_speedup ?? 1.05)}×</strong></span>`;
}
function graphBounds() {
  return {width:Math.max(920,...state.team.nodes.map(node => node.position.x + 280)),height:Math.max(390,...state.team.nodes.map(node => node.position.y + 175))};
}
function renderGraph() {
  if (!state.team) return;
  ensurePositions();
  const bounds = graphBounds();
  $('#canvas-scene').style.width = `${bounds.width}px`; $('#canvas-scene').style.height = `${bounds.height}px`;
  $('#canvas-scene').style.transform = `scale(${state.zoom})`;
  $('#canvas-space').style.width = `${bounds.width * state.zoom}px`; $('#canvas-space').style.height = `${bounds.height * state.zoom}px`;
  $('#nodes').innerHTML = state.team.nodes.map(node => {
    const info = role(node);
    return `<div class="node-card ${node.id === state.selected ? 'selected' : ''} ${node.enabled === false ? 'disabled' : ''}" data-node-id="${escapeHTML(node.id)}" style="left:${node.position.x}px;top:${node.position.y}px" tabindex="0" role="button" aria-label="编辑 ${escapeHTML(node.label)}"><div class="node-top"><span class="role-icon ${escapeHTML(node.role)}">${icon(info.icon)}</span><span class="node-title"><strong>${escapeHTML(node.label)}</strong><small>${escapeHTML(info.en)}</small></span><span class="node-status-dot" title="${node.enabled === false ? '已停用' : '已启用'}"></span></div><div class="node-footer"><span>${icon('eye')}${(node.context || []).length} 类上下文</span><span class="node-id">${escapeHTML(node.id)}</span></div></div>`;
  }).join('');
  $$('.node-card').forEach(card=>{
    const node=state.team.nodes.find(item=>item.id===card.dataset.nodeId), caption=$('.node-id',card);
    caption.textContent=effectiveModel(node);caption.title=`模型：${effectiveModel(node)}${node.model?'':'（继承默认）'} · agent: ${node.id}`;
    caption.setAttribute('aria-label',caption.title);
  });
  drawConnections();
  $('#zoom-level').textContent = `${Math.round(state.zoom * 100)}%`;
  $('#canvas-loading').classList.add('hidden');
  updateHeading();
}
function drawConnections() {
  const nodes = new Map(state.team.nodes.map(node => [node.id,node]));
  let output = '<defs><marker id="flow-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="m1 1 6 3-6 3" fill="none" stroke="#a8c0b3" stroke-width="1.1"/></marker></defs>';
  state.team.nodes.forEach(node => (node.depends_on || []).forEach(id => {
    const from = nodes.get(id); if (!from) return;
    const x1 = from.position.x + 229, y1 = from.position.y + 61, x2 = node.position.x - 5, y2 = node.position.y + 61;
    const distance = Math.max(45, Math.abs(x2-x1) * .45);
    const active = from.enabled !== false && node.enabled !== false;
    output += `<path class="connection-path ${active ? '' : 'inactive'} ${node.id === state.selected || id === state.selected ? 'selected' : ''}" d="M ${x1} ${y1} C ${x1+distance} ${y1}, ${x2-distance} ${y2}, ${x2} ${y2}" marker-end="url(#flow-arrow)"/>`;
  }));
  $('#connections').innerHTML = output;
}
function fitGraph(readable = false) {
  if (!state.team) return;
  const bounds = graphBounds(), viewport = $('#canvas-viewport');
  const fitted = Math.min(1.1,(viewport.clientWidth-22)/bounds.width,(viewport.clientHeight-16)/bounds.height);
  state.zoom = Math.max(readable === true ? .8 : .35, fitted);
  renderGraph();
  const node = readable === true ? selectedNode() : null;
  viewport.scrollTo(node ? Math.max(0,(node.position.x+113)*state.zoom-viewport.clientWidth/2) : 0,
                    node ? Math.max(0,(node.position.y+61)*state.zoom-viewport.clientHeight/2) : 0);
}
function selectNode(id) {
  state.selected = id;
  $$('.node-card').forEach(element => element.classList.toggle('selected',element.dataset.nodeId === id));
  drawConnections(); renderInspector();
}
function renderInspector() {
  const node = selectedNode(); if (!node) return;
  const info = role(node), isProposer = proposers.includes(node.role), locked = ['diagnostic','verifier'].includes(node.role);
  const tab = state.inspectorTab;
  $('#inspector').innerHTML = `<div class="inspector-head"><div>${icon('settings')}Agent 配置</div><div class="inspector-actions"><button class="icon-button" data-action="duplicate" title="复制为新提案 agent" aria-label="复制 agent" ${isProposer?'':'disabled'}>${icon('copy')}</button><button class="icon-button" data-action="delete" title="删除提案 agent" aria-label="删除 agent" ${isProposer?'':'disabled'}>${icon('trash')}</button></div></div><div class="inspector-agent"><span class="role-icon ${escapeHTML(node.role)}">${icon(info.icon)}</span><div><strong>${escapeHTML(node.label)}</strong><small>${escapeHTML(info.en)} AGENT</small></div></div><div class="inspector-tabs"><button class="inspector-tab ${tab==='settings'?'active':''}" data-inspector-tab="settings">职责与流程</button><button class="inspector-tab ${tab==='context'?'active':''}" data-inspector-tab="context">上下文与权限</button></div><div class="inspector-content">${tab==='settings'?settingsInspector(node,locked,isProposer):contextInspector(node)}<button class="button button-secondary preview-button" data-action="preview">${icon('eye')}预览实际上下文</button></div>`;
  const runtimeButton=document.createElement('button');
  runtimeButton.className='button button-secondary preview-button';runtimeButton.textContent='查看此 Agent 的运行轨迹';
  $('.inspector-agent').after(runtimeButton);
  runtimeButton.onclick=async()=>{
    try{
      const data=await api('/api/runs');state.runs=data.runs||[];
      const run=state.runs.find(r=>['running','queued'].includes(r.status))||state.runs.find(r=>r.id===state.selectedRun)||state.runs[0];
      if(!run){toast('暂无实验，请先运行实验');return;}
      state.selectedRun=run.id;state.runTab='agents';setView('runs');await refreshJob();
      const matches=(state.job?.agents||[]).map((agent,index)=>({agent,index})).filter(({agent})=>agent.invocation?.node_id===node.id||agent.context?.agent?.id===node.id);
      matches.sort((a,b)=>String(b.agent.call_status?.started_at||b.agent.id).localeCompare(String(a.agent.call_status?.started_at||a.agent.id)));
      if(matches.length)showInvocation(matches[0].index);else toast('此 Agent 在该实验中尚无调用记录');
    }catch(error){toast(error.message,true);}
  };
  if(tab==='settings'){
    const field=document.createElement('div');field.className='field';
    field.innerHTML=`<label for="node-model">执行模型</label><select id="node-model" data-field="model">${modelOptions(node.model||'')}</select><p class="field-help">当前实际模型：<span class="mono">${escapeHTML(effectiveModel(node))}</span>。模型选择随流程保存。</p>`;
    $('#node-label').closest('.field').after(field);
    if(node.role==='tuning'&&['milp_evo','ldst'].includes(node.tuning_mode))$('#node-tuning-mode').closest('.field').insertAdjacentHTML('afterend',upstreamFailureInspector(node));
  }
}
function upstreamFailureInspector(node) {
  if(!['tuning','heuristic'].includes(node.role))return '';
  const fallback=node.upstream_failure_policy==='champion';
  return `<div class="field"><label for="node-upstream-failure">上游失败时</label><select id="node-upstream-failure" data-field="upstream_failure_policy"><option value="skip" ${fallback?'':'selected'}>跳过此节点</option><option value="champion" ${fallback?'selected':''}>从当前最佳模型继续演化</option></select><p class="field-help">选择继续时，模型重构失败、拒绝或候选无效均回退到本轮已验证的最佳模型。失败候选不被继承，回退原因记录在阶段记录中；诊断与基线失败仍会阻止实验。</p></div>`;
}
function settingsInspector(node,locked,isProposer) {
  const info = role(node);
  return `<div class="toggle-row"><span>启用 agent ${locked?'· 必需阶段':''}</span><label class="toggle"><input type="checkbox" data-field="enabled" ${node.enabled!==false?'checked':''} ${locked?'disabled':''} aria-label="启用 agent"><span></span></label></div><div class="field"><label for="node-label">名称</label><input id="node-label" data-field="label" value="${escapeHTML(node.label)}" maxlength="80"></div><div class="field-row"><div class="field"><label for="node-role">能力角色</label><select id="node-role" data-field="role" ${isProposer?'':'disabled'}>${(isProposer?proposers:[node.role]).map(key=>`<option value="${key}" ${key===node.role?'selected':''}>${escapeHTML(roleInfo[key].label)}</option>`).join('')}</select></div><div class="field"><label>标识</label><input readonly value="${escapeHTML(node.id)}" class="mono"></div></div><div class="field"><label for="node-prompt">自定义 Prompt <small>追加到角色约束</small></label><textarea id="node-prompt" data-field="prompt" placeholder="描述此 agent 应关注的问题、推理步骤和提案策略…" spellcheck="false">${escapeHTML(node.prompt || '')}</textarea><p class="field-help">${escapeHTML(info.description)}。输出契约与角色文件边界始终保留。</p></div>${skillInspector(node)}${tuningInspector(node)}<div class="field"><label for="node-reference">方法参考 <small>随流程保存</small></label><textarea id="node-reference" data-field="reference" maxlength="20000" spellcheck="false" placeholder="放入论文方法、适用条件和本团队的建模约束…">${escapeHTML(node.reference||'')}</textarea><p class="field-help">${(node.context||[]).includes('reference_material')?'已向此 agent 提供参考材料。':'当前未发送；可在「上下文与权限」中勾选参考材料。'} 可编辑或清空，在「预览实际上下文」中核对。</p></div><div class="field"><label for="node-workspace">工作区别名</label><input id="node-workspace" data-field="workspace" value="${escapeHTML(node.workspace || node.id)}" spellcheck="false" class="mono"><p class="field-help">运行时位于 run/workspaces 下；此处不是磁盘绝对路径。</p></div><div class="field"><label>上游依赖 <small>决定执行顺序</small></label>${dependencyOptions(node)}</div>${isProposer?`<div class="field"><label for="node-base">从哪个版本继续优化</label><select id="node-base" data-field="base_from"><option value="champion" ${node.base_from==='champion'||!node.base_from?'selected':''}>当前最佳版本 · champion</option>${state.team.nodes.filter(other=>other.id!==node.id && proposers.includes(other.role)).map(other=>`<option value="${escapeHTML(other.id)}" ${node.base_from===other.id?'selected':''}>上游候选 · ${escapeHTML(other.label)}</option>`).join('')}</select><p class="field-help">继承上游候选时，也需把该 agent 设为依赖。拖动画布只改变布局。</p></div>`:''}`;
}
function skillInspector(node) {
  if(node.role!=='formulation')return '';
  return `<div class="field"><label class="check-label" for="node-formulation-skill"><input id="node-formulation-skill" type="checkbox" data-skill="llm4mip-formulation" ${(node.skills||[]).includes('llm4mip-formulation')?'checked':''}>LLM4MIP 模型重构 Skill</label><p class="field-help">原生 Skill · SCIP 适配；每次调用自动加载，方法参考仍可单独编辑。勾选表示选择完整原生 Skill 包；实际加载以运行记录为准。</p></div>`;
}
const evolutionDefaults = {generations:2,population_size:2,islands:2,repair_attempts:1};
function evolutionConfig(node) { return {...evolutionDefaults,...node.evolution}; }
function evolutionBudget(node) {
  const c=evolutionConfig(node), proposals=c.generations*c.population_size;
  return {proposals,calls:proposals*(1+c.repair_attempts),reflections:Math.max(0,c.generations-1)};
}
function evolutionBudgetHTML(node) {
  const c=evolutionConfig(node),b=evolutionBudget(node);
  return `每次外层优化轮次，此节点最多提出 <strong>${b.proposals}</strong> 个子代；候选及修复调用上限 <strong>${b.calls}</strong> 次（${c.generations} × ${c.population_size} × ${1+c.repair_attempts}），另加反思 ≤ <strong>${b.reflections}</strong> 次。每次提案或修复都可能调用模型；不含诊断、独立审查和其他节点。`;
}
function tuningInspector(node) {
  if(node.role!=='tuning')return '';
  const enabled=node.tuning_mode==='milp_evo', c=evolutionConfig(node);
  if(node.tuning_mode==='ldst')return `<div class="field"><label>SCIP 调优内核</label><select id="node-tuning-mode" data-field="tuning_mode"><option value="ldst" selected>LDST · 日志驱动语义调优</option><option value="parameters">传统参数提案</option><option value="milp_evo">MILP-Evo（旧内核）</option></select><p class="field-help">读取 SCIP 日志 → 诊断瓶颈 → 围绕最佳配置稀疏修改 → 校验并实测。保留父模型及 solver.py。</p></div><div class="field-row">${[['trials','每轮提案上限',50,10],['max_edits','单次参数修改上限',10,5]].map(([key,label,max,def])=>`<div class="field"><label>${label}</label><input data-ldst="${key}" type="number" min="1" max="${max}" step="1" value="${escapeHTML(node.ldst?.[key]??def)}" required></div>`).join('')}</div><p class="field-help">每外层轮次最多 ${escapeHTML(node.ldst?.trials??10)} 次模型调用，另有 1 次父版本训练评测；每次评测覆盖全部训练实例与种子。归一化训练损失越小越好，完成时间估计不等于实测加速。最终仍需验证集及留出集验收。</p>`;
  return `<div class="field"><label for="node-tuning-mode">SCIP 调优方式</label><select id="node-tuning-mode" data-field="tuning_mode"><option value="ldst">LDST · 日志驱动语义调优</option><option value="parameters" ${enabled?'':'selected'}>参数调优</option><option value="milp_evo" ${enabled?'selected':''}>MILP-Evo 程序演化</option></select><p class="field-help">${enabled?'借鉴 MILP-Evo，联合演化 cut/branch 评分代码；受控接口，非论文全量复现。':'探索 SCIP 参数组合，修改 settings.json。'}</p></div>${enabled?`<div class="field-row">${[['generations','内部代数',1,5],['population_size','每代子代数',2,6],['islands','岛数',1,c.population_size],['repair_attempts','每个子代的修复上限',0,1]].map(([key,label,min,max])=>`<div class="field"><label for="evolution-${key}">${label}</label><input id="evolution-${key}" data-evolution="${key}" type="number" min="${min}" max="${max}" step="1" required value="${escapeHTML(c[key])}"></div>`).join('')}</div><p id="evolution-budget" class="modal-note">${evolutionBudgetHTML(node)}</p><p class="field-help">适应度来自真实 SCIP 训练测量，最终版本仍需验证集与留出集验收。<a href="https://arxiv.org/html/2607.18252v1" target="_blank" rel="noopener noreferrer">阅读论文原文</a></p>`:''}`;
}
function updateEvolutionField(node,field,value) {
  if(node.role!=='tuning'||!(field in evolutionDefaults))return false;
  const number=Number(value), c=evolutionConfig(node),bounds={generations:[1,5],population_size:[2,6],islands:[1,c.population_size],repair_attempts:[0,1]};
  if(String(value).trim()===''||!Number.isInteger(number)||number<bounds[field][0]||number>bounds[field][1])return false;
  node.evolution={...c,[field]:number};
  node.evolution.islands=Math.min(node.evolution.islands,node.evolution.population_size);
  return true;
}
function updateNodeField(node,field,value) {
  node[field]=value;
  if(field==='role'&&value!=='formulation')node.skills=[];
  if(field==='role'&&value!=='tuning'){node.tuning_mode='parameters';delete node.evolution;}
  if(field==='role'&&!['tuning','heuristic'].includes(value))node.upstream_failure_policy='skip';
  if(field==='tuning_mode'&&value==='milp_evo')node.evolution=evolutionConfig(node);
}
function setNodeSkill(node,skill,checked) {
  if(node.role!=='formulation'||skill!=='llm4mip-formulation')return false;
  node.skills=checked?['llm4mip-formulation']:[];
  return true;
}
function dependencyOptions(node) {
  let allowed = [];
  if (proposers.includes(node.role)) allowed = state.team.nodes.filter(other => other.id !== node.id && (other.role==='diagnostic'||proposers.includes(other.role)));
  else if (node.role==='verifier') allowed = state.team.nodes.filter(other=>proposers.includes(other.role));
  else if (node.role==='reporter') allowed = state.team.nodes.filter(other=>other.role==='verifier');
  if (!allowed.length) return '<p class="field-help">流程入口，无上游依赖。</p>';
  return allowed.map(other=>`<label class="check-label"><input type="checkbox" data-dependency="${escapeHTML(other.id)}" ${(node.depends_on||[]).includes(other.id)?'checked':''}>${escapeHTML(other.label)}${other.enabled===false?'（已停用）':''}</label>`).join('');
}
function contextInspector(node) {
  return `<div class="field"><label>可见上下文 <small>仅发送已勾选内容</small></label><div class="context-list">${state.contextKeys.map(key=>{const info=contextInfo[key]||[key,''];const checked=(node.context||[]).includes(key);return `<label class="context-option ${checked?'selected':''}"><input type="checkbox" data-context="${escapeHTML(key)}" ${checked?'checked':''}><span>${escapeHTML(info[0])}<small>${escapeHTML(key)}${info[1]?' · '+escapeHTML(info[1]):''}</small></span></label>`;}).join('')}</div><div class="inspector-section-title">源码文件可见性</div><div class="source-list">${sourceNames.map(name=>`<label class="check-label"><input type="checkbox" data-source="${name}" ${(node.source_files||[]).includes(name)?'checked':''}>${name}</label>`).join('')}</div><p class="field-help">只有开启源码类上下文后，相应勾选的文件内容才会发送。</p><div class="read-only-note">${icon('lock')}<span>${(node.skills||[]).includes('llm4mip-formulation')?'配置仅允许调用所选原生 Skill，并读取已安装的 Skill 资源。项目与候选文件仍只通过显式上下文提供；加载情况以运行记录为准。':'Claude 的文件系统工具已关闭。只接收显式上下文，由执行器应用允许的修改。'} 元数据与不可变输出契约始终提供。</span></div></div>`;
}
function changeList(object,key,value,checked) { const list=new Set(object[key]||[]); checked?list.add(value):list.delete(value); object[key]=Array.from(list); }

function setView(view) {
  state.view = view;
  $$('.view').forEach(element=>element.classList.toggle('active',element.id===`${view}-view`));
  $$('.nav-item').forEach(element=>element.classList.toggle('active',element.dataset.view===view));
  $('#view-breadcrumb').textContent = view==='design'?'流程设计':'实验记录';
  $('#save-button').classList.toggle('hidden',view!=='design'); $('#save-status').classList.toggle('hidden',view!=='design');
  if (view==='runs') { refreshRuns(); } else if(state.team) requestAnimationFrame(renderGraph);
  history.replaceState(null,'',`#${view}`);
}
function openModal(title,subtitle,body,footer='',wide=false) {
  const modal=$('#modal'); modal.classList.toggle('wide',wide);
  $('#modal-content').innerHTML=`<div class="modal-heading"><div><h2>${escapeHTML(title)}</h2><p>${escapeHTML(subtitle)}</p></div><button class="icon-button" data-modal-close aria-label="关闭">${icon('close')}</button></div><div class="modal-body">${body}</div>${footer?`<div class="modal-footer">${footer}</div>`:''}`;
  if (!modal.open) modal.showModal();
}
function closeModal(){ $('#modal').close(); }
function modalError(error){ let target=$('.modal-error'); if(!target){target=document.createElement('div');target.className='modal-error';$('.modal-body').append(target);} target.textContent=error.message || String(error); }
async function saveTeam() {
  if(!state.team||state.busy) return;
  if($$('[data-evolution], [data-ldst]').some(input=>!input.reportValidity()))return;
  $('#save-button').disabled=true;
  try{ const data=await api('/api/team',{team:state.team});state.team=data.team;setDirty(false);renderGraph();renderInspector();toast('流程已保存'); }
  catch(error){toast(error.message,true);} finally{$('#save-button').disabled=false;}
}
function showAddAgent(){
  openModal('添加提案 agent','多个 agent 可以并行探索，也可以通过依赖顺序协作。',`<div class="role-picker">${proposers.map(key=>`<button class="role-option" data-add-role="${key}"><span class="role-icon ${key}">${icon(roleInfo[key].icon)}</span><span><strong>${roleInfo[key].label}</strong><small>${roleInfo[key].description}</small></span>${icon('plus')}</button>`).join('')}</div>`);
}
function addAgent(roleName,duplicate){
  const id=`${roleName}_${Date.now().toString(36)}`;
  const template=duplicate || state.team.nodes.find(node=>node.role===roleName);
  const node=template?clone(template):{role:roleName,enabled:true,skills:roleName==='formulation'?['llm4mip-formulation']:[],prompt:typeof state.roles[roleName]==='string'?state.roles[roleName]:roleInfo[roleName].description,context:state.contextKeys.filter(key=>['sources','original_sources','instances','measurements','diagnostic','history','objective','solver_versions','loop_state','reference_material'].includes(key)),source_files:sourceNames.slice(),depends_on:state.team.nodes.filter(node=>node.role==='diagnostic').map(node=>node.id),base_from:'champion',position:{x:360,y:60}};
  node.skills=Array.isArray(node.skills)?node.skills.slice():[];
  if(roleName==='tuning'&&!duplicate){node.ldst={trials:10,max_edits:5};node.tuning_mode='ldst';node.upstream_failure_policy='skip';delete node.evolution;}
  node.id=id;node.label=duplicate?`${duplicate.label} 副本`:`${roleInfo[roleName].label} ${state.team.nodes.filter(item=>item.role===roleName).length+1}`;node.workspace=id;
  node.position={x:(template?.position?.x || 360)+25,y:(template?.position?.y || 60)+155};
  state.team.nodes.push(node);
  state.team.nodes.filter(item=>item.role==='verifier').forEach(item=>changeList(item,'depends_on',id,true));
  state.selected=id;setDirty();renderGraph();renderInspector();closeModal();toast('已添加 agent，可在右侧编辑职责与依赖');
}
function removeSelected(){
  const node=selectedNode();if(!node||!proposers.includes(node.role))return;
  openModal('删除这个 agent？',`将删除「${node.label}」及其连接。已有实验记录不受影响。`,'<p class="field-help">依赖此 agent 的节点会移除该依赖；继承它的候选版本会重置为 champion。</p>',`<button class="button button-secondary" data-modal-close>取消</button><button class="button button-danger" id="confirm-delete">删除 agent</button>`);
  $('#confirm-delete').onclick=()=>{state.team.nodes=state.team.nodes.filter(item=>item.id!==node.id);state.team.nodes.forEach(item=>{item.depends_on=(item.depends_on||[]).filter(id=>id!==node.id);if(item.base_from===node.id)item.base_from='champion';});state.selected=state.team.nodes[0]?.id;setDirty();renderGraph();renderInspector();closeModal();};
}
function showSettings(){
  const c=state.config,cl=c.claude||{};
  openModal('团队与运行设置','运行设置保存后用于后续实验；正在执行的实验继续使用启动时的快照。',`<div class="field"><label for="team-name-input">团队名称</label><input id="team-name-input" value="${escapeHTML(state.team?.name||'')}" maxlength="100"></div><div class="field"><label for="project-input">模型项目路径</label><input id="project-input" list="project-options" value="${escapeHTML(state.project)}" spellcheck="false"><datalist id="project-options">${state.projects.map(p=>`<option value="${escapeHTML(p.path)}">${escapeHTML(projectLabel(p.path))}</option>`).join('')}</datalist><p class="field-help">项目需包含 model.py、domain.json 和独立的 train / validation / test 实例。</p></div><div class="modal-section">实验预算与验收</div><div class="field-row">${numberField('rounds','最大优化轮次',c.rounds??3,1,20,1)}${numberField('no_improvement_patience','连续未改进多少轮后停止（0 = 不提前停止）',c.no_improvement_patience??0,0,20,1)}${numberField('parallel_agents','并发 agent',c.parallel_agents??3,1,8,1)}${numberField('time_limit','单次 SCIP 时间上限（秒）',c.time_limit??30,.1,86400,.1)}${numberField('gap_limit','目标相对 gap',c.gap_limit??0,0,.999999,.001)}${numberField('min_speedup','最低加速比',c.min_speedup??1.05,1,100,.01)}${numberField('max_slowdown','单实例最大减速比',c.max_slowdown??2,1,100,.1)}</div><p class="field-help">每轮重新诊断当前最佳版本，并将提案、失败原因和实测反馈传给下一轮。0 表示执行全部设定轮次；最终留出集只在循环结束、版本冻结后评测一次。</p><div class="field"><label for="config-seeds">评测随机种子（逗号分隔）</label><input id="config-seeds" value="${escapeHTML((c.seeds||[0,1]).join(', '))}"></div><div class="modal-section">Claude Code 执行</div><div class="field-row"><div class="field"><label for="claude-executable">CLI 路径</label><input id="claude-executable" value="${escapeHTML(cl.executable||'claude')}"></div><div class="field"><label for="claude-model">模型名称（可选）</label><input id="claude-model" value="${escapeHTML(cl.model||'')}" placeholder="沿用 ANTHROPIC_MODEL"></div>${numberField('claude-timeout','单 agent 超时（秒）',cl.timeout_seconds??180,10,7200,1)}${numberField('claude-turns','单 agent 最大轮数',cl.max_turns??8,1,100,1)}</div><div class="modal-note">单 agent 超时控制整体调用；单次网关请求还受启动配置中的请求时限约束。SCIP 测量按顺序执行，避免并发竞争影响比较。API key 和 gateway 在本地服务进程的环境变量中配置，不在此界面保存。</div>`,`<button class="button button-secondary" data-modal-close>取消</button><button id="apply-settings" class="button button-primary">应用设置</button>`);
  $('#apply-settings').onclick=async()=>{
    const applyButton=$('#apply-settings');applyButton.disabled=true;
    try{
      const next=clone(state.config);['rounds','no_improvement_patience','parallel_agents','time_limit','gap_limit','min_speedup','max_slowdown'].forEach(key=>{const input=$(`#config-${key}`);if(!input.reportValidity())throw new Error('请检查运行设置范围');next[key]=Number(input.value);});
      next.seeds=$('#config-seeds').value.split(',').map(item=>Number(item.trim()));
      if(!$('#config-seeds').value.trim()||next.seeds.some(seed=>!Number.isInteger(seed)||seed<0)||new Set(next.seeds).size!==next.seeds.length)throw new Error('随机种子必须是互不重复的非负整数');
      next.claude={...next.claude,executable:$('#claude-executable').value.trim()||'claude',timeout_seconds:Number($('#config-claude-timeout').value),max_turns:Number($('#config-claude-turns').value)};
      if($('#claude-model').value.trim())next.claude.model=$('#claude-model').value.trim();else delete next.claude.model;
      const name=$('#team-name-input').value.trim();if(!name)throw new Error('请填写团队名称');
      const project=$('#project-input').value.trim();if(!project)throw new Error('请选择模型项目');
      const savedConfig=await api('/api/config',{config:next});
      const saved=await api('/api/project',{project});
      if(name!==state.team.name){state.team.name=name;setDirty();}state.config=savedConfig.config;if(state.project!==saved.project){state.selectedRun=null;state.job=null;}state.project=saved.project;updateHeading();if(state.view==='runs')refreshRuns();renderGraph();renderInspector();closeModal();toast('项目选择与运行设置已保存');
    }catch(error){modalError(error);}finally{applyButton.disabled=false;}
  };
}
function showPerAgentModels(){
  if(!state.team)return;
  openModal('分别选模型','为每个 agent 指定执行模型，也可继承团队默认。选择后请保存流程。',`<div class="model-selection-list">${state.team.nodes.map((node,index)=>`<div class="model-selection-row"><span class="role-icon ${escapeHTML(node.role)}">${icon(role(node).icon)}</span><label for="agent-model-${index}"><strong>${escapeHTML(node.label)}</strong><small>${escapeHTML(node.id)}${node.enabled===false?' · 已停用':''}</small></label><select id="agent-model-${index}" data-agent-model="${escapeHTML(node.id)}">${modelOptions(node.model||'')}</select></div>`).join('')}</div><div class="modal-note">模型选项来自本地 gateway 已发现的模型 ID。默认模型为 <span class="mono">${escapeHTML(effectiveModel(null))}</span>；不显示或保存 API key。</div>`,`<button class="button button-secondary" data-modal-close>取消</button><button class="button button-primary" id="apply-agent-models">应用模型选择</button>`,true);
  $('#apply-agent-models').onclick=()=>{$$('[data-agent-model]').forEach(select=>{const node=state.team.nodes.find(item=>item.id===select.dataset.agentModel);if(node)node.model=select.value;});setDirty();renderGraph();renderInspector();closeModal();toast('已分别设置 agent 模型，请保存流程');};
}
function showUniformModel(){
  if(!state.team)return;
  const uniform=state.team.nodes.length&&state.team.nodes.every(node=>(node.model||'')===(state.team.nodes[0].model||''))?(state.team.nodes[0].model||''):'';
  openModal('统一选模型','一次应用到所有 agent，包括当前停用的节点。',`<div class="field"><label for="uniform-model-select">所有 agent 使用的模型</label><select id="uniform-model-select">${modelOptions(uniform)}</select></div><div class="modal-note">选择具体模型会覆盖每个 agent 的单独设置；选择“继承默认”会统一恢复默认模型 <span class="mono">${escapeHTML(effectiveModel(null))}</span>。已有实验的模型快照不受影响。</div>`,`<button class="button button-secondary" data-modal-close>取消</button><button class="button button-primary" id="apply-uniform-model">统一应用</button>`);
  $('#apply-uniform-model').onclick=()=>{const model=$('#uniform-model-select').value;state.team.nodes.forEach(node=>{node.model=model;});setDirty();renderGraph();renderInspector();closeModal();toast('已统一设置所有 agent 的模型，请保存流程');};
}
function numberField(key,label,value,min,max,step){return `<div class="field"><label for="config-${key}">${label}</label><input id="config-${key}" type="number" value="${escapeHTML(value)}" min="${min}" max="${max}" step="${step}" required></div>`;}
async function showPreview(){
  const node=selectedNode();if(!node)return;
  openModal('上下文预览',`${node.label} · 查看实际发送给此 agent 的内容`, '<div class="empty-inline"><span class="loading-ring" style="display:inline-block"></span><p>正在组装上下文…</p></div>','',true);
  try{
    const data=await api('/api/preview',{team:state.team,node_id:node.id,project:state.project,config:state.config});
    const tabs={context:data.context,prompt:data.system_prompt,summary:data.summary};
    openModal('上下文预览',`${node.label} · 预览基于当前未保存的设计`, `<div class="preview-meta"><span>工作区 <code>${escapeHTML(data.workspace||node.workspace)}</code></span><span>源码可见性 <code>${escapeHTML((node.source_files||[]).join(', ')||'无')}</code></span></div><div class="preview-tabs"><button class="active" data-preview-tab="context">实际上下文</button><button data-preview-tab="prompt">完整项目 Prompt</button><button data-preview-tab="summary">调用摘要</button></div><pre id="preview-code" class="preview-code"></pre><div class="field-help">显示本项目组装的完整 prompt，不包含 Claude Code 的内部原生提示。测量、上游输出和历史在对应阶段产生后填充。</div>`,`<button class="button button-secondary" id="copy-preview">${icon('copy')}复制内容</button><button class="button button-primary" data-modal-close>完成</button>`,true);
    $('.preview-meta').insertAdjacentHTML('afterbegin',`<span>执行模型 <code>${escapeHTML(data.model||effectiveModel(node))}</code></span>`);
    const show=key=>{$('#preview-code').textContent=typeof tabs[key]==='string'?tabs[key]:JSON.stringify(tabs[key]??{},null,2);$$('[data-preview-tab]').forEach(button=>button.classList.toggle('active',button.dataset.previewTab===key));};
    show('context');$$('[data-preview-tab]').forEach(button=>button.onclick=()=>show(button.dataset.previewTab));$('#copy-preview').onclick=()=>copyText($('#preview-code').textContent);
  }catch(error){$('.modal-body').innerHTML='';modalError(error);}
}
function showRunDialog(){
  if(!state.team)return;
  if($$('[data-evolution], [data-ldst]').some(input=>!input.reportValidity()))return;
  openModal('启动离线优化实验','实验使用当前流程快照。运行开始后继续编辑不会改变正在执行的实验。',`<div class="run-mode-options"><label class="run-mode"><input type="radio" name="run-mode" value="demo" checked><span><strong>Demo · 验证通路</strong><small>使用固定提案，固定运行 1 轮，不调用 LLM。模型求解、正确性检查和评测均由真实 SCIP 执行。</small></span></label><label class="run-mode"><input type="radio" name="run-mode" value="live"><span><strong>Live · Claude Code</strong><small>各 agent 通过 Claude Code 生成提案。需要本地 gateway 和凭据已配置。</small></span></label></div><div class="modal-note"><strong>${escapeHTML(state.team.name)}</strong><br>${state.team.nodes.filter(n=>n.enabled!==false).length} 个已启用 agent · ${state.config.rounds??3} 轮 · 每次求解 ${state.config.time_limit??30} 秒<br>项目：<span class="mono">${escapeHTML(state.project)}</span></div><p class="field-help" style="margin-top:15px">每次实验会独立保存流程、agent 上下文、响应与评测结果。实测未达门槛时保留原模型；不会将提案自动视为加速成果。</p>`,`<button class="button button-secondary" data-modal-close>取消</button><button class="button button-primary" id="confirm-run">${icon('play')}开始实验</button>`);
  const liveReady=Boolean(state.readiness.claude_available&&state.readiness.credential_configured);
  const demoAvailable=state.projects.find(project=>project.path===state.project)?.demo_available!==false;
  $('input[name="run-mode"][value="live"]').checked=liveReady;
  const demoRadio=$('input[name="run-mode"][value="demo"]');demoRadio.checked=!liveReady;demoRadio.disabled=!demoAvailable;
  $('#confirm-run').disabled=!liveReady&&!demoAvailable;
  $('.run-mode-options').insertAdjacentHTML('afterend',`<div class="modal-note">${liveReady?'Claude Code 与 gateway 凭据已配置，默认使用 Live 执行真实 agent。':'Live 尚未就绪：请在本地服务进程配置 Claude Code 与 gateway 凭据后刷新。'}${demoAvailable?'':'<br>当前项目没有固定 Demo 提案；请使用 Live。'}</div>`);
  const evolutionNodes=state.team.nodes.filter(node=>node.enabled!==false&&node.role==='tuning'&&node.tuning_mode==='milp_evo');
  if(evolutionNodes.length){
    const perRound=evolutionNodes.reduce((sum,node)=>{const b=evolutionBudget(node);return sum+b.calls+b.reflections;},0);
    $('.modal-body').insertAdjacentHTML('beforeend',`<div class="modal-note"><strong>Live 程序演化调用预算</strong><br>${evolutionNodes.map(node=>`${escapeHTML(node.label)}：${evolutionBudget(node).calls} 次候选/修复 + ≤ ${evolutionBudget(node).reflections} 次反思 / 外层轮次`).join('<br>')}<br>按 ${escapeHTML(state.config.rounds??3)} 个外层轮次，上述节点合计调用上限 ${perRound*Number(state.config.rounds??3)} 次。失败、提前停止或去重可能减少实际调用；其他 agent 另计。Demo 不执行 LLM 演化。</div>`);
  }
  const ldstNodes=state.team.nodes.filter(n=>n.enabled!==false&&n.role==='tuning'&&n.tuning_mode==='ldst');
  if(ldstNodes.length){
    const calls=ldstNodes.reduce((sum,n)=>sum+(n.ldst?.trials??10),0)*Number(state.config.rounds??3);
    $('.modal-body').insertAdjacentHTML('beforeend',`<div class="modal-note"><strong>LDST 调优预算</strong><br>按全部外层轮次，LDST 节点最多 ${escapeHTML(calls)} 次提案调用；每节点每外层轮次另含一次父版本训练评测。诊断、审查与其他 agent 另计。</div>`);
  }
  $('#confirm-run').onclick=async()=>{
    const button=$('#confirm-run');button.disabled=true;
    try{const job=await api('/api/runs',{team:state.team,config:state.config,project:state.project,mode:$('input[name="run-mode"]:checked').value});state.selectedRun=job.id;state.job=job;state.runTab='logs';closeModal();setView('runs');renderJob(job);toast('实验已启动，日志将在下方更新');}
    catch(error){modalError(error);button.disabled=false;}
  };
}
async function copyText(value){try{await navigator.clipboard.writeText(value);toast('已复制');}catch{toast('浏览器未开放剪贴板，请选择文本复制',true);}}
function exportTeam(){const blob=new Blob([JSON.stringify(state.team,null,2)+'\n'],{type:'application/json'});const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download='agent-team.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}

const statusNames={queued:'等待执行',running:'运行中',completed:'已完成',failed:'执行失败',stopped:'已停止'};
function formatDate(value){if(!value)return'—';const date=new Date(value);return Number.isNaN(date.getTime())?String(value):date.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});}
function statusBadge(status){return `<span class="status-badge ${escapeHTML(status)}"><span class="status-dot ${escapeHTML(status)}"></span>${escapeHTML(statusNames[status]||status||'未知')}</span>`;}
const eventNames={baseline:'开始 SCIP 基线测量',agent_started:'Agent 开始调用',agent_completed:'Agent 调用完成',agent_failed:'Agent 调用失败',round:'开始优化轮次',round_started:'开始优化轮次',round_completed:'本轮完成',round_failed:'本轮失败',early_stopped:'连续未改进，提前结束循环',proposal_rejected:'提案被拒绝',loop_stopped:'循环已结束',dependency_skipped:'依赖条件未满足，跳过节点',no_change:'未提出修改',candidate_failed:'候选失败',candidate:'候选评测已记录',champion:'更新当前最佳版本',holdout:'开始留出集评测',complete:'实验完成'};
eventNames.upstream_fallback='上游失败，回退到当前最佳模型';
function runFailureHTML(job){
  const failure=job.failure;
  if(!failure)return job.error?`<div class="release-note error">${escapeHTML(job.error)}</div>`:'';
  const titles={agent_timeout:'Agent 调用超时',agent_interrupted_or_timeout:'Agent 调用被中断或达到时限',agent_error:'Agent 调用失败'};
  const detail=failure.kind==='agent_interrupted_or_timeout'?'旧执行记录未区分中断与超时；这条信息描述 Claude Code 调用整体，无法单独判断 gateway 或上游请求的原因。':failure.kind==='agent_timeout'?'已达到本次 Claude Code agent 的整体调用时限。当前记录不能单独确定耗时来自 gateway、上游请求或内部重试。':'以下为执行器保存的实际错误；不根据退出码推断上游故障。';
  return `<section class="run-failure" aria-label="实验失败原因"><strong>${escapeHTML(titles[failure.kind]||titles.agent_error)}</strong><div class="failure-meta"><span>Agent <code>${escapeHTML(failure.agent||failure.node_id||'未知')}</code></span><span>模型 <code>${escapeHTML(failure.model||'记录中未提供')}</code></span>${Number.isFinite(failure.elapsed_seconds)?`<span>实际耗时 ${failure.elapsed_seconds.toFixed(1)} s</span>`:''}${Number.isFinite(failure.timeout_seconds)?`<span>调用时限 ${failure.timeout_seconds} s</span>`:''}</div><pre>${escapeHTML(failure.message||failure.error_type||job.error)}</pre><p>${detail}</p></section>`;
}
function baselineHTML(job){
  const baseline=job.baseline;if(!baseline)return '';
  const count=Object.values(baseline.splits||{}).reduce((sum,split)=>sum+split.count,0);
  const text={completed:'SCIP 基线已完成',partial:'已保存部分 SCIP 基线测量',failed:'SCIP 基线测量记录含错误'}[baseline.state]||'SCIP 基线测量记录';
  return `<p class="run-evidence">${escapeHTML(text)} · ${count} 条训练 / 验证测量记录${job.status==='failed'&&!job.history?.length?' · 本次未产生候选评测结果':''}</p>`;
}
const traceNames={waiting:'等待模型响应',reasoning:'推理中 · Reasoning',responding:'生成响应中',tool_pending:'生成工具参数中',tool:'调用工具中',tool_result:'工具返回',tool_error:'工具返回错误',succeeded:'调用完成',failed:'调用失败'};
function traceHTML(agent,job){
  const trace=agent.trace;
  return `<div class="agent-live-status" role="status">${escapeHTML(invocationState(agent,job))}</div><p class="field-help">每 2 秒刷新 · 仅显示实际收到的状态事件，推理状态不包含内部思维文本。</p>${trace?.truncated?'<p class="field-help">仅显示最近 200 条事件。</p>':''}<ol class="agent-timeline">${(trace?.events||[]).map(e=>`<li><time>${escapeHTML(formatDate(e.at))}</time><strong>${escapeHTML(traceNames[e.phase]||e.phase)}${e.tool?' · '+escapeHTML(e.tool):''}</strong>${e.detail?`<details><summary>查看输入 / 返回信息</summary><pre>${escapeHTML(e.detail)}</pre></details>`:''}</li>`).join('')}</ol>${trace?.events?.length?'':'<div class="empty-inline">此调用暂无实时轨迹。历史调用仅保留原有上下文、响应和状态；新启动的调用会记录轨迹。</div>'}`;
}
function invocationState(agent,job){
  if(agent.call_status?.state==='succeeded')return '调用完成';
  if(agent.response)return '已记录上下文与响应';
  if(agent.call_status?.state==='failed')return agent.call_status.timed_out?'调用已超时，未保存响应':'调用已失败，未保存响应';
  if(job.status==='failed')return '实验已失败；该调用未保存响应';
  if(job.status==='stopped')return '实验已停止；该调用未保存响应';
  if(job.status==='completed')return '实验已结束；未找到该调用的响应记录';
  if(agent.trace?.phase)return (traceNames[agent.trace.phase]||agent.trace.phase)+(agent.trace.tool?' · '+agent.trace.tool:'');
  return '上下文已准备，正在等待响应记录';
}
function renderRunList(){
  $('#run-count').textContent=state.runs.length;$('#run-list-total').textContent=state.runs.length;
  $('#run-list').innerHTML=state.runs.length?state.runs.map(job=>`<button class="run-list-item ${job.id===state.selectedRun?'active':''}" data-run-id="${escapeHTML(job.id)}"><strong><span class="status-dot ${escapeHTML(job.status)}"></span>${job.mode==='live'?'Claude Code 实验':'Demo 通路验证'}</strong><small>${escapeHTML(formatDate(job.created_at))} · ${escapeHTML(statusNames[job.status]||job.status)}</small><small>${escapeHTML(projectLabel(job.project))}</small><small class="id-caption">${escapeHTML(job.id)}</small></button>`).join(''):'<div class="empty-inline">暂无实验记录</div>';
}
function renderTecclRelease(){
  renderNDv2Release();
  const summary=hasMeshRelease(state.project) ? state.meshRelease : null;
  const panel=$('#teccl-release');
  if(!panel)return;
  panel.hidden=!summary;
  if(!summary)return;
  for(const [id,key] of [['min','minimum'],['mean','geomean'],['cold','cold_cli'],['fallback','fallback']]){
    $('#teccl-'+id).textContent=Number(summary[key]).toFixed(2)+'×';
  }
  $('#teccl-bundle').textContent=summary.bundle;
}
function hasNDv2Release(path) {
  return /(?:^|[\\/])examples[\\/]teccl_allgather_ndv2[\\/]?$/.test(path || '');
}
function ndv2RowText(row) {
  const baseline = row.reference_optimal ? '原版也已证最优'
    : row.reference_status === 'timelimit' ? '原版限时未证最优' : '原版未证最优';
  const speed = row.reference_optimal && Number.isFinite(row.same_quality_speedup)
    ? '，同质量实测 ' + row.same_quality_speedup.toFixed(2) + '×' : '';
  return row.instance + ' · 新版 ' + row.candidate_seconds.toFixed(2) + ' 秒，'
    + baseline + '（SCIP 时限 ' + row.limit_seconds + ' 秒）' + speed;
}
function renderNDv2Release() {
  const panel=$('#ndv2-release');
  if(!panel)return;
  const s=hasNDv2Release(state.project) && state.ndv2Release;
  panel.hidden=!s;
  if(!s)return;
  const rows=$('#ndv2-test-rows');
  rows.replaceChildren(...s.test.map(r=>{const p=document.createElement('p');p.textContent=ndv2RowText(r);return p;}));
  $('#ndv2-bundle').textContent=s.bundle;
  const audit=$('#ndv2-audit'); audit.hidden=!s.extended_train_audit;
  audit.textContent=s.extended_train_audit?'扩展复测（训练实例） · '+ndv2RowText(s.extended_train_audit):'';
}
async function loadNDv2Release(){
  if(!hasNDv2Release(state.project) || state.ndv2Loading)return;
  state.ndv2Loading=true;
  try {
    const res=await fetch('/ndv2-release.json',{cache:'no-store'});
    const s=res.ok?await res.json():null;
    const valid=r=>r && typeof r.instance==='string' && Number.isFinite(r.candidate_seconds) && r.candidate_seconds>0
      && Number.isFinite(r.limit_seconds) && r.limit_seconds>0 && typeof r.reference_optimal==='boolean';
    state.ndv2Release=(s && s.version===1 && s.bundle==='releases/teccl-ndv2-v1/optimized' && Array.isArray(s.test) && s.test.length===2
      && s.test.every(valid) && (!s.extended_train_audit || valid(s.extended_train_audit))) ? s : null;
  } catch {state.ndv2Release=null;}
  finally {state.ndv2Loading=false;renderNDv2Release();}
}
async function refreshRuns(){
  void loadNDv2Release();
try{const data=await api('/api/runs');state.runs=data.runs||[];renderRunList();if(!state.selectedRun)state.selectedRun=state.runs.find(job=>job.project===state.project)?.id || null;if(state.selectedRun)await refreshJob();else if(state.project){$('#run-detail').innerHTML='<div class="empty-state"><h2>当前项目暂无实验记录</h2><p>可运行新的实验，或从左侧查看其他项目的历史记录。</p><button class="button button-primary" id="no-project-run">运行实验</button></div>';$('#no-project-run').onclick=showRunDialog;}}
  catch(error){toast(error.message,true);}
}
async function refreshJob(){
  const id=state.selectedRun;if(!id)return;
  try{const job=await api(`/api/runs/${encodeURIComponent(id)}`);if(state.selectedRun!==id)return;state.job=job;renderJob(job);renderRunList();}
  catch(error){toast(error.message,true);}
}
function proofTimingNote(gate){
  if (!gate || !Number.isInteger(gate.censored_pairs) || !gate.metric?.includes('proven optima')) return '包含构建、求解与验证';
  return '双方均证最优 '+gate.timed_pairs+'/'+gate.total_pairs+' 对，基线超时 '+gate.censored_pairs+' 对';
}
function renderJob(job){
  const existing=$('.log-panel');const scrollAtBottom=!existing||existing.scrollHeight-existing.scrollTop-existing.clientHeight<60;const oldScroll=existing?.scrollTop||0;
  const release=job.release, history=job.history||[],active=['running','queued'].includes(job.status);
  const speedup=release?.holdout?.speedup;
  $('#run-detail').innerHTML=`<div class="run-detail-heading"><div><h2>${job.mode==='live'?'Claude Code 优化实验':'Demo · 真实 SCIP 通路验证'}</h2><p>${escapeHTML(projectLabel(job.project))} · ${escapeHTML(job.id)} · ${escapeHTML(formatDate(job.created_at))}</p></div><div class="run-heading-actions">${statusBadge(job.status)}${active?`<button class="button button-small button-danger" id="stop-run">${icon('stop')}停止</button>`:''}</div></div>${runFailureHTML(job)}${baselineHTML(job)}${loopProgressHTML(job)}${evolutionProgressHTML(job)}<div class="metrics-grid"><div class="metric"><div class="metric-label">已评测候选</div><div class="metric-value">${history.filter(item=>item.train||item.validation).length}</div><div class="metric-note">来自本次实际实验记录</div></div><div class="metric"><div class="metric-label">留出集实测加速比</div><div class="metric-value">${typeof speedup==='number'&&Number.isFinite(speedup)?speedup.toFixed(3)+'×':'—'}</div><div class="metric-note">${release?escapeHTML(proofTimingNote(release.holdout)):active?'完成最终评测后显示':'本次未生成留出集结果'}</div></div><div class="metric"><div class="metric-label">最终采用版本</div><div class="metric-value small" title="${escapeHTML(release?.selected||'')}">${release?escapeHTML(release.selected==='baseline'?'保留基线':release.selected):active?'尚未产生':'未产生'}</div><div class="metric-note">${release?(release.improved?'通过实测验收门槛':'未确认稳定加速'):active?'验收决定采用结果':'实验已结束，未完成验收'}</div></div></div><div class="run-tabs"><button data-run-tab="agents" class="run-tab ${state.runTab==='agents'?'active':''}">Agent 运行轨迹</button><button data-run-tab="ldst" class="run-tab ${state.runTab==='ldst'?'active':''}">LDST 调优</button><button data-run-tab="evolution" class="run-tab ${state.runTab==='evolution'?'active':''}">程序演化</button><button data-run-tab="rounds" class="run-tab ${state.runTab==='rounds'?'active':''}">轮次反馈</button><button data-run-tab="logs" class="run-tab ${state.runTab==='logs'?'active':''}">执行日志</button><button data-run-tab="candidates" class="run-tab ${state.runTab==='candidates'?'active':''}">候选评测</button><button data-run-tab="events" class="run-tab ${state.runTab==='events'?'active':''}">阶段记录</button><button data-run-tab="artifacts" class="run-tab ${state.runTab==='artifacts'?'active':''}">交付文件</button></div><div class="run-tab-content">${renderJobTab(job)}</div>`;
  $('.run-tabs').insertAdjacentHTML('beforeend',`<button data-run-tab="agents" class="run-tab ${state.runTab==='agents'?'active':''}">Agent 调用</button>`);
  if(state.runTab==='logs'){$('.log-panel').textContent=job.logs||(active?'日志尚未产生。执行器开始工作后将自动更新。':'本次执行未保存日志。');const log=$('.log-panel');log.scrollTop=scrollAtBottom?log.scrollHeight:oldScroll;}
  if($('#stop-run'))$('#stop-run').onclick=async()=>{try{$('#stop-run').disabled=true;await api(`/api/runs/${encodeURIComponent(job.id)}/stop`,{});await refreshRuns();toast('已发送停止请求');}catch(error){toast(error.message,true);}};
}
function renderJobTab(job){
  if(state.runTab==='ldst')return ldstHistoryHTML(job);
  if(state.runTab==='evolution')return evolutionHistoryHTML(job);
  if(state.runTab==='rounds')return roundHistoryHTML(job);
  if(state.runTab==='logs')return `<div class="log-toolbar"><span>${['running','queued'].includes(job.status)?'每 2 秒更新实际输出':'执行输出'} · ${job.mode==='live'?'Claude Code + SCIP':'固定提案 + SCIP'}</span><button class="text-button" data-copy-logs>${icon('copy')}复制日志</button></div><pre class="log-panel ${job.logs?'':'empty'}"></pre>`;
  if(state.runTab==='agents')return (job.agents_meta?.truncated?'<p class="field-help">调用记录超过列表上限；全部文件保存在本次实验目录。</p>':'')+(job.agents?.length?job.agents.map((agent,index)=>`<div class="artifact">${icon('code')}<div class="artifact-text"><strong>${escapeHTML(agent.name||agent.id)}</strong><code>${escapeHTML(invocationState(agent,job))} · ${escapeHTML(agent.invocation?.model||agent.call_status?.model||agent.context?.agent?.model||'模型未记录')}</code></div><button class="button button-small button-secondary" data-inspect-invocation="${index}">${icon('eye')}查看运行轨迹</button></div>`).join(''):`<div class="empty-inline">${['running','queued'].includes(job.status)?'Agent 开始执行后，这里会显示实际保存的上下文、项目 prompt 和响应。':'本次实验没有保存 Agent 调用记录。'}</div>`);
  if(state.runTab==='candidates'){
    if(!job.history?.length)return `<div class="empty-inline">${['running','queued'].includes(job.status)?'尚无候选评测结果。基线测量与 agent 提案完成后会显示真实指标。':'本次实验已结束，未产生候选评测结果；没有可报告的加速比。'}</div>`;
    return candidateHistoryHTML(job.history);
  }
  if(state.runTab==='events'){
    if(!job.events?.length)return '<div class="empty-inline">尚无阶段记录。</div>';
    const started=new Set(job.events.filter(event=>event.kind==='round_started').map(event=>event.round_id));
    return job.events.filter(event=>event.kind!=='round'||!started.has(event.round_id)).map(event=>`<div class="event-item ${event.kind==='agent_failed'||event.kind==='candidate_failed'?'event-failed':''}"><time>${escapeHTML(formatDate(event.time||event.timestamp||event.at))}</time><div><strong>${escapeHTML(eventNames[event.kind]||event.kind||event.stage||event.event||event.type||'事件')} ${escapeHTML(event.name||'')}${event.round_id?' · 第 '+escapeHTML(event.round_id)+' 轮':''}</strong><p>${escapeHTML(event.message||event.agent_id||'')}${event.model?' · 模型 '+escapeHTML(event.model):''}${event.validation_speedup!==undefined?' · validation '+formatSpeed(event.validation_speedup):''}</p></div></div>`).join('');
  }
  const release=job.release;
  return `${release?`<div class="release-note">${release.improved?'候选通过留出集实测门槛。':'本次未确认满足门槛的改进，保留原模型作为生产版本。'} 有限实例验证不构成整个参数域的等价性证明。${release.agent_report?'<br>'+escapeHTML(release.agent_report):''}</div>`:''}${job.artifacts?.length?job.artifacts.map(file=>`<div class="artifact">${icon('report')}<div class="artifact-text"><strong>${escapeHTML(file.name)}</strong><code>${escapeHTML(file.path)}</code></div><button class="icon-button" data-copy-path="${escapeHTML(file.path)}" aria-label="复制文件路径" title="复制文件路径">${icon('copy')}</button></div>`).join(''):'<div class="empty-inline">交付文件将在执行后产生；这里显示实际文件路径。</div>'}`;
}
function loopRecord(job){
  if(job.rounds?.rounds_requested && !Array.isArray(job.rounds))return job.rounds;
  if(job.release?.rounds)return job.release;
  return {rounds_requested:job.config?.rounds,rounds_completed:0,rounds:[]};
}
const evolutionPhaseNames={seed:'初始生成',mutation:'变异',crossover:'交叉',repair:'修复',reflection:'反思'};
const evolutionStateNames={asking:'等待模型提案',benchmarking:'SCIP 训练测量',between_generations:'代际筛选',completed:'已结束'};
const evolutionResultNames={measured:'已测量',failed:'失败',duplicate:'重复程序，复用记录',no_change:'无修改',rejected:'提案被拒绝',reflected:'反思已完成'};
function evolutionSnapshots(job){return Array.isArray(job.evolution)?job.evolution.filter(row=>row&&typeof row==='object'):[];}
function fitnessLabel(value){return typeof value==='number'&&Number.isFinite(value)&&value>=0?value.toFixed(4)+' s':'无有效适应度';}
function evolutionCurrentLabel(row,job){
  if(row.status==='completed')return '程序演化已完成';
  if(!['running','queued'].includes(job.status))return '实验已结束，此次演化未完成';
  return evolutionStateNames[row.state]||'演化进行中（等待阶段记录）';
}
function evolutionProgressHTML(job){
  const rows=evolutionSnapshots(job).filter(row=>row.status!=='completed'&&!row.details_omitted);
  if(!rows.length)return '';
  return rows.map(row=>`<section class="loop-progress" aria-label="程序演化当前阶段"><div><strong>${escapeHTML(evolutionCurrentLabel(row,job))}</strong><span>${escapeHTML(row.node_id||row.name||'调优节点')}${row.generation?' · 第 '+escapeHTML(row.generation)+' 代':''}</span></div><p>${escapeHTML(evolutionPhaseNames[row.current_phase]||row.current_phase||'')}${row.current_candidate?' · '+escapeHTML(row.current_candidate):''} · 累计模型调用 ${escapeHTML(row.counts?.agent_calls??'未记录')} · SCIP 评测 ${escapeHTML(row.counts?.benchmarks??'未记录')} · 修复 ${escapeHTML(row.counts?.repairs??'未记录')}</p></section>`).join('');
}
function evolutionHistoryHTML(job){
  const rows=evolutionSnapshots(job);
  if(!rows.length)return `<div class="empty-inline">${['running','queued'].includes(job.status)?'尚无程序演化记录。选择 MILP-Evo 模式的 SCIP 调优节点开始执行后，会显示真实代际、父代和测量结果。':'本次实验没有程序演化记录。参数调优和旧实验不会生成此类记录。'}</div>`;
  return `<p class="field-help">适应度为训练集全部实例最优且通过校验后的平均进程墙钟时间，越小越好。无效或未达条件的程序不取得有限适应度；这不是验证集或留出集加速比。</p>`+rows.map(row=>{
    if(row.details_omitted)return `<section class="round-card"><div class="round-card-heading"><strong>${escapeHTML(row.name||row.node_id||'程序演化记录')}</strong><span>详细记录未在界面展开</span></div><p class="field-help">${escapeHTML(row.reason||'记录超过界面显示上限，请查看完整产物。')} 实际测量仍以该产物为准，此处不推断代数或候选数量。</p>${row.artifact_path?`<div class="artifact"><div class="artifact-text"><strong>完整演化记录</strong><code>${escapeHTML(row.artifact_path)}</code></div><button class="icon-button" data-copy-path="${escapeHTML(row.artifact_path)}" aria-label="复制完整演化记录路径">${icon('copy')}</button></div>`:''}</section>`;
    const events=Array.isArray(row.events)?row.events:[], population=Array.isArray(row.population)?row.population:[], archive=row.archive&&typeof row.archive==='object'?Object.values(row.archive):[], counts=row.counts||{};
    const islands=new Map();
    population.forEach(member=>{const id=member.island??'未记录';if(!islands.has(id))islands.set(id,[]);islands.get(id).push(member);});
    const heading=`${row.round_id?'第 '+escapeHTML(row.round_id)+' 轮 · ':''}${escapeHTML(row.node_id||row.name||'调优节点')}`;
    const descriptor=cell=>typeof cell==='string'?cell:JSON.stringify(cell??'—');
    const table=events.length?`<div class="table-wrap"><table><thead><tr><th>代 / 岛 / 提案</th><th>操作与父代</th><th>状态 / 修复</th><th>适应度</th></tr></thead><tbody>${events.map(event=>`<tr><td><code>${escapeHTML(event.name||'—')}</code><small class="table-subline">第 ${escapeHTML(event.generation??'—')} 代 · 岛 ${escapeHTML(event.island??'—')}</small></td><td>${escapeHTML(evolutionPhaseNames[event.phase]||event.phase||'—')}<small class="table-subline">父代：${escapeHTML(Array.isArray(event.parents)&&event.parents.length?event.parents.join(' + '):'无')}</small></td><td><span class="${event.status==='failed'?'reject':'muted'}">${escapeHTML(evolutionResultNames[event.status]||event.status||'未记录')}</span><small class="table-subline">${event.repair||event.phase==='repair'?'修复尝试':'非修复调用'}${event.duplicate_of?' · 复用 '+escapeHTML(event.duplicate_of):''}</small>${event.error||event.summary?'<small class="table-subline">'+escapeHTML(event.error||event.summary)+'</small>':''}</td><td>${event.phase==='reflection'?'不参与适应度评测':fitnessLabel(event.fitness)}</td></tr>`).join('')}</tbody></table></div>`:'<div class="empty-inline">尚未完成提案或评测；上方显示当前实际阶段。</div>';
    return `<section class="round-card"><div class="round-card-heading"><strong>${heading}</strong><span>${escapeHTML(evolutionCurrentLabel(row,job))}</span></div><p><code>${escapeHTML(row.name||'')}</code> · 第 ${escapeHTML(row.generation??'—')} / ${escapeHTML(row.config?.generations??'—')} 代${row.current_candidate?' · 当前 '+escapeHTML(row.current_candidate):''}</p><div class="round-stats">模型调用 ${escapeHTML(counts.agent_calls??'—')} / ${escapeHTML(row.limits?.agent_calls??'—')} · SCIP 评测 ${escapeHTML(counts.benchmarks??'—')} / ${escapeHTML(row.limits?.benchmarks??'—')} · 修复 ${escapeHTML(counts.repairs??'—')} · 去重 ${escapeHTML(counts.duplicates??'—')} · 反思 ${escapeHTML(counts.reflections??'—')}</div><p class="field-help">当前阶段：${escapeHTML(evolutionStateNames[row.state]||row.state||'未记录')} / ${escapeHTML(evolutionPhaseNames[row.current_phase]||row.current_phase||'未记录')}。${row.selected?'已选程序 '+escapeHTML(row.selected)+' · '+fitnessLabel(row.selected_fitness):'尚未选出程序。'}</p>${table}<details><summary>种群与档案 · ${population.length} 个体 / ${archive.length} 个格子</summary><p class="field-help">${islands.size?Array.from(islands,([id,members])=>`岛 ${escapeHTML(id)}：${members.length} 个体`).join(' · '):'尚无种群成员。'}</p>${population.length?`<div class="table-wrap"><table><thead><tr><th>种群成员</th><th>岛 / 代</th><th>档案格子</th><th>适应度</th></tr></thead><tbody>${population.map(member=>`<tr><td><code>${escapeHTML(member.name)}</code></td><td>${escapeHTML(member.island??'—')} / ${escapeHTML(member.generation??'—')}</td><td>${escapeHTML(descriptor(member.cell))}</td><td>${fitnessLabel(member.fitness)}</td></tr>`).join('')}</tbody></table></div>`:''}<p class="field-help">档案：${archive.length?archive.map(member=>`${escapeHTML(member.name)}（${escapeHTML(descriptor(member.cell))} · ${fitnessLabel(member.fitness)}）`).join('；'):'尚无有效精英。'}</p>${(Array.isArray(row.generations)?row.generations:[]).map(generation=>(generation.migrations||[]).length?`<p class="field-help">第 ${escapeHTML(generation.generation)} 代迁移：${generation.migrations.map(migration=>`${escapeHTML(migration.policy)} · 岛 ${escapeHTML(migration.from)} → ${escapeHTML(migration.to)}`).join('；')}</p>`:'').join('')}</details></section>`;
  }).join('');
}
function loopProgressHTML(job){
  const record=loopRecord(job), rounds=record.rounds||[], total=record.rounds_requested;
  if(!Number.isSafeInteger(total)||total<1)return '';
  const completed=Number.isSafeInteger(record.rounds_completed)&&record.rounds_completed>=0?Math.min(record.rounds_completed,total):0, last=rounds[rounds.length-1], active=['running','queued'].includes(job.status);
  const stopped={completed_rounds:'已完成设定轮次',no_improvement:'连续未改进，按设置提前停止',diagnostic_failed:'诊断调用失败',baseline_failed:'基线评测失败'};
  const label=last?.state==='running'&&active?'正在运行第 '+last.round_id+' 轮':stopped[record.stop_reason]||(job.status==='stopped'?'实验已停止':!active?'实验已结束':'正在准备基线');
  return '<section class="loop-progress" aria-label="优化循环进度"><div><strong>'+escapeHTML(label)+'</strong><span>已完成 '+completed+' / '+total+' 轮</span></div><progress value="'+completed+'" max="'+total+'" aria-label="已完成轮次"></progress><p>当前最佳版本与历史反馈进入下一轮 · 结束后冻结版本并做最终验收</p></section>';
}
function roundHistoryHTML(job){
  const rounds=loopRecord(job).rounds||[];
  if(!rounds.length)return '<div class="empty-inline">尚无逐轮记录。新版实验会在这里显示每轮提案、未改进原因和最佳版本变化。</div>';
  return rounds.map(row=>'<section class="round-card"><div class="round-card-heading"><strong>第 '+escapeHTML(row.round_id)+' 轮</strong><span class="'+(row.improved?'pass':'muted')+'">'+(row.state==='failed'?'本轮失败':row.state==='running'?(['running','queued'].includes(job.status)?'执行中':'本轮未完成'):row.improved?'更新最佳版本':'保留当前最佳版本')+'</span></div><p><code>'+escapeHTML(row.champion_before)+'</code> → <code>'+escapeHTML(row.champion_after)+'</code></p><div class="round-stats">已评测 '+escapeHTML(row.evaluated||0)+' · 无修改 '+escapeHTML(row.no_change||0)+' · 拒绝 '+escapeHTML(row.rejected||0)+' · 失败 '+escapeHTML(row.failed||0)+' · 依赖跳过 '+escapeHTML(row.skipped||0)+'</div><p class="field-help">验证集相对基线：'+formatSpeed(row.validation_speedup_before)+' → '+formatSpeed(row.validation_speedup_after)+' · 连续未改进 '+escapeHTML(row.no_improvement_rounds||0)+' 轮</p>'+(row.error?'<p class="reject">'+escapeHTML(row.error)+'</p>':'')+'</section>').join('');
}
function candidateHistoryHTML(history){
  const labels={no_change:'无修改，保留父版本',rejected:'提案被拒绝',proposal_rejected:'提案被拒绝',dependency_skipped:'依赖条件未满足',failed:'执行失败',candidate_failed:'候选失败',agent_failed:'Agent 调用失败',diagnostic_failed:'诊断调用失败'};
  return '<div class="table-wrap"><table><thead><tr><th>轮次 / 提案</th><th>训练集</th><th>验证集</th><th>结果与原因</th></tr></thead><tbody>'+history.map(item=>{
    const verdict=labels[item.status]||(item.error?'执行失败':item.validation?.eligible?'通过验证集':item.train?.eligible?'训练集通过':item.train?'未通过门槛':'未产生可评测修改');
    const reasons=[...(item.train?.reasons||[]),...(item.validation?.reasons||[])].join('；');
    return '<tr><td><code>'+escapeHTML(item.name||item.id||'—')+'</code><small class="table-subline">'+(item.round_id?'第 '+escapeHTML(item.round_id)+' 轮':'')+'</small></td><td>'+formatSpeed(item.train?.speedup)+'</td><td>'+formatSpeed(item.validation?.speedup)+'</td><td><span class="'+(item.validation?.eligible?'pass':'muted')+'">'+escapeHTML(verdict)+'</span><small class="table-subline">'+escapeHTML(item.error||reasons||item.proposal_summary||item.summary||item.reason||item.review||'查看 Agent 调用和实际测量文件')+'</small></td></tr>';
  }).join('')+'</tbody></table></div>';
}
function formatSpeed(value){return typeof value==='number'&&Number.isFinite(value)?value.toFixed(3)+'×':'—';}
function invocationContext(agent){
  if(agent.transmitted_context!==undefined)return agent.transmitted_context;
  if((agent.details_omitted||[]).includes('transmitted_context'))return '实际发送的上下文超过界面显示上限；请读取本次调用目录中的 transmitted_context.json。原始 context.json 保留展开后的内容。';
  return agent.context;
}
async function showInvocation(index){
  let agent=state.job?.agents?.[index];if(!agent)return;
  const jobId=state.job.id, agentId=agent.id;
  openModal('Agent 运行详情',agent.name||agent.id,`<div class="preview-tabs"><button data-invocation-tab="trace">运行轨迹</button><button data-invocation-tab="context">发送的上下文</button><button data-invocation-tab="prompt">完整项目 Prompt</button><button data-invocation-tab="response">Agent 响应</button><button data-invocation-tab="status">调用状态</button></div><div id="invocation-trace"></div><pre id="invocation-code" class="preview-code" hidden></pre><p id="invocation-refresh" class="field-help"></p>`,`<button class="button button-secondary" id="copy-invocation">${icon('copy')}复制内容</button><button class="button button-primary" data-modal-close>完成</button>`,true);
  const panel=$('#invocation-trace');let selected='trace', timer;
  const valid=()=>$('#modal').open&&$('#invocation-trace')===panel&&state.job?.id===jobId;
  const content=()=>({trace:agent.trace,context:invocationContext(agent),prompt:agent.system_prompt,response:agent.response,status:{invocation:agent.invocation,call_status:agent.call_status,record_status:invocationState(agent,state.job)}});
  const show=key=>{
    selected=key;panel.hidden=key!=='trace';$('#invocation-code').hidden=key==='trace';
    if(key==='trace'){
      const opened=Array.from(panel.querySelectorAll('details')).map(d=>d.open);
      panel.innerHTML=traceHTML(agent,state.job);
      panel.querySelectorAll('details').forEach((d,i)=>{d.open=opened[i]||false;});
    }else{const value=content()[key];$('#invocation-code').textContent=value===undefined?(key==='response'?invocationState(agent,state.job):'暂无记录，或文件超过界面显示上限。'):typeof value==='string'?value:JSON.stringify(value,null,2);}
    $$('[data-invocation-tab]').forEach(button=>button.classList.toggle('active',button.dataset.invocationTab===key));
  };
  show('trace');
  $$('[data-invocation-tab]').forEach(button=>button.onclick=()=>show(button.dataset.invocationTab));
  $('#copy-invocation').onclick=()=>copyText(selected==='trace'?JSON.stringify(content().trace||{},null,2):$('#invocation-code').textContent);
  const refresh=async()=>{
    if(!valid())return;
    try{
      const next=await api('/api/runs/'+encodeURIComponent(jobId)+'/agents/'+encodeURIComponent(agentId));
      if(!valid())return;
      agent=next;show(selected);$('#invocation-refresh').textContent='更新于 '+new Date().toLocaleTimeString('zh-CN');
    }catch(error){if(valid())$('#invocation-refresh').textContent='更新失败，稍后重试：'+error.message;}
    if(valid())timer=setTimeout(refresh,2000);
  };
  $('#modal').addEventListener('close',()=>clearTimeout(timer),{once:true});
  refresh();
}

function bindEvents(){
  const modelControls=document.createElement('div');modelControls.className='model-select-actions';
  modelControls.innerHTML=`<button id="per-agent-models-button" class="button button-secondary">${icon('layers')}分别选模型</button><button id="uniform-model-button" class="button button-secondary">${icon('code')}统一选模型</button>`;
  $('.top-actions').prepend(modelControls);$('#per-agent-models-button').onclick=showPerAgentModels;$('#uniform-model-button').onclick=showUniformModel;
  $$('[data-view]').forEach(button=>button.onclick=()=>setView(button.dataset.view));
  $('#save-button').onclick=saveTeam;$('#run-button').onclick=showRunDialog;$('#empty-run-button').onclick=showRunDialog;
  $('#team-settings-button').onclick=showSettings;$('#execution-settings-button').onclick=showSettings;$('#project-button').onclick=showSettings;
  $('#add-node-button').onclick=showAddAgent;$('#export-button').onclick=exportTeam;$('#import-button').onclick=()=>$('#import-input').click();
  $('#import-input').onchange=async event=>{try{const file=event.target.files[0];if(!file)return;const data=JSON.parse(await file.text());const team=data.team||data;if(team.version!==1||!Array.isArray(team.nodes)||typeof team.name!=='string')throw new Error('流程 JSON 需要 version: 1、name 和 nodes 数组');if(team.nodes.some(node=>typeof node.id!=='string'||!roleInfo[node.role]))throw new Error('Agent 标识或角色不合法');state.team=team;state.selected=team.nodes[0]?.id;ensurePositions();setDirty();renderGraph();renderInspector();fitGraph();toast('已导入到编辑器，请保存以完成服务端校验');}catch(error){toast(error.message,true);}finally{event.target.value='';}};
  $('#zoom-fit').onclick=()=>fitGraph();$('#zoom-in').onclick=()=>{state.zoom=Math.min(1.5,state.zoom+.1);renderGraph();};$('#zoom-out').onclick=()=>{state.zoom=Math.max(.3,state.zoom-.1);renderGraph();};
  $('#inspector').addEventListener('click',event=>{const tab=event.target.closest('[data-inspector-tab]');if(tab){state.inspectorTab=tab.dataset.inspectorTab;renderInspector();return;}const action=event.target.closest('[data-action]')?.dataset.action;if(action==='preview')showPreview();if(action==='duplicate')addAgent(selectedNode().role,selectedNode());if(action==='delete')removeSelected();});
  $('#inspector').addEventListener('input',event=>{const node=selectedNode();if(!node)return;const target=event.target;
    if(target.dataset.ldst){
      const key=target.dataset.ldst, n=Number(target.value), max=key==='trials'?50:10;
      const valid=target.value.trim()!==''&&Number.isInteger(n)&&n>=1&&n<=max;
      target.setCustomValidity(valid?'':'请输入范围内的整数');
      if(valid){node.ldst={trials:10,max_edits:5,...node.ldst,[key]:n};setDirty();}
      return;
    }
    if(target.dataset.evolution){
      const valid=updateEvolutionField(node,target.dataset.evolution,target.value);
      target.setCustomValidity(valid?'':'请填写范围内的整数');
      if(valid){setDirty();const islands=$('#evolution-islands');if(islands){islands.max=node.evolution.population_size;islands.value=node.evolution.islands;islands.setCustomValidity('');}if($('#evolution-budget'))$('#evolution-budget').innerHTML=evolutionBudgetHTML(node);}
      return;
    }
    const field=event.target.dataset.field;if(!field)return;updateNodeField(node,field,field==='enabled'?event.target.checked:event.target.value);setDirty();renderGraph();if(field==='role'||field==='model'||field==='tuning_mode')renderInspector();});
  $('#inspector').addEventListener('change',event=>{const node=selectedNode();if(!node)return;const target=event.target;if(target.dataset.skill&&setNodeSkill(node,target.dataset.skill,target.checked)){setDirty();renderGraph();}if(target.dataset.dependency){changeList(node,'depends_on',target.dataset.dependency,target.checked);setDirty();drawConnections();}if(target.dataset.context){changeList(node,'context',target.dataset.context,target.checked);target.closest('.context-option').classList.toggle('selected',target.checked);setDirty();renderGraph();}if(target.dataset.source){changeList(node,'source_files',target.dataset.source,target.checked);setDirty();}});
  $('#nodes').addEventListener('keydown',event=>{if(['Enter',' '].includes(event.key)){const card=event.target.closest('[data-node-id]');if(card){event.preventDefault();selectNode(card.dataset.nodeId);}}});
  $('#nodes').addEventListener('pointerdown',event=>{
    if(event.button!==0)return;const card=event.target.closest('[data-node-id]');if(!card)return;
    const id=card.dataset.nodeId;selectNode(id);const node=selectedNode();const start={x:event.clientX,y:event.clientY,left:node.position.x,top:node.position.y};let moved=false;
    card.setPointerCapture(event.pointerId);card.classList.add('dragging');
    const move=next=>{const dx=(next.clientX-start.x)/state.zoom,dy=(next.clientY-start.y)/state.zoom;if(Math.abs(dx)+Math.abs(dy)>3)moved=true;if(!moved)return;node.position={x:Math.max(15,Math.round(start.left+dx)),y:Math.max(15,Math.round(start.top+dy))};card.style.left=node.position.x+'px';card.style.top=node.position.y+'px';drawConnections();};
    const end=()=>{card.removeEventListener('pointermove',move);card.removeEventListener('pointerup',end);card.removeEventListener('pointercancel',end);card.classList.remove('dragging');if(moved){setDirty();renderGraph();}};
    card.addEventListener('pointermove',move);card.addEventListener('pointerup',end);card.addEventListener('pointercancel',end);
  });
  $('#canvas-viewport').addEventListener('pointerdown',event=>{
    if(event.button!==0||event.target.closest('.node-card'))return;
    const viewport=$('#canvas-viewport');
    const start={x:event.clientX,y:event.clientY,left:viewport.scrollLeft,top:viewport.scrollTop};
    viewport.setPointerCapture(event.pointerId);viewport.classList.add('panning');
    const move=next=>{viewport.scrollLeft=start.left-(next.clientX-start.x);viewport.scrollTop=start.top-(next.clientY-start.y);};
    const end=()=>{viewport.classList.remove('panning');viewport.removeEventListener('pointermove',move);viewport.removeEventListener('pointerup',end);viewport.removeEventListener('pointercancel',end);};
    viewport.addEventListener('pointermove',move);viewport.addEventListener('pointerup',end);viewport.addEventListener('pointercancel',end);
  });
  $('#modal').addEventListener('click',event=>{if(event.target.closest('[data-modal-close]'))closeModal();const add=event.target.closest('[data-add-role]');if(add)addAgent(add.dataset.addRole);});
  $('#modal').addEventListener('click',event=>{if(event.target===$('#modal')){const r=event.target.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)closeModal();}});
  $('#refresh-runs').onclick=refreshRuns;
  $('#run-list').addEventListener('click',event=>{const row=event.target.closest('[data-run-id]');if(row){state.selectedRun=row.dataset.runId;state.runTab='logs';refreshJob();}});
  $('#run-detail').addEventListener('click',event=>{const tab=event.target.closest('[data-run-tab]');if(tab){state.runTab=tab.dataset.runTab;renderJob(state.job);}const copy=event.target.closest('[data-copy-path]');if(copy)copyText(copy.dataset.copyPath);if(event.target.closest('[data-copy-logs]'))copyText(state.job?.logs||'');const invocation=event.target.closest('[data-inspect-invocation]');if(invocation)showInvocation(Number(invocation.dataset.inspectInvocation));});
  window.addEventListener('beforeunload',event=>{if(state.dirty){event.preventDefault();event.returnValue='';}});
}
async function start(){
  hydrateIcons();bindEvents();
  try{
    const data=await api('/api/state');state.team=data.team;state.config=data.config||{};state.project=data.project||'';state.projects=data.projects||[];state.models=Array.isArray(data.models)&&data.models.length?data.models:['milp-agent'];state.readiness=data.readiness||{claude_available:false,credential_configured:false};state.runs=data.runs||[];state.roles=data.roles||{};state.contextKeys=data.context_keys||Object.keys(contextInfo);state.token=data.token;state.selected=state.team.nodes.find(node=>node.role==='formulation')?.id||state.team.nodes[0]?.id;
    state.meshRelease=data.teccl_release || null;ensurePositions();renderGraph();renderInspector();renderRunList();$('#connection-dot').className='connection-dot connected';$('#connection-text').textContent='本地服务已连接';requestAnimationFrame(()=>fitGraph(true));
    renderTecclRelease();if(location.hash==='#runs')setView('runs');
  }catch(error){$('#connection-dot').className='connection-dot error';$('#connection-text').textContent='连接失败';$('#canvas-loading').innerHTML=`${icon('activity')}<p>无法载入本地工作区</p><small>${escapeHTML(error.message)}</small><button class="button button-secondary" id="retry-connect">重新连接</button>`;$('#retry-connect').onclick=()=>location.reload();toast(error.message,true);}
  setInterval(async()=>{if(state.view!=='runs'||state.polling||!state.team)return;state.polling=true;try{const data=await api('/api/runs');state.runs=data.runs||[];renderRunList();if(state.selectedRun)await refreshJob();}catch{}finally{state.polling=false;}},2000);
}

function ldstHistoryHTML(job){
  const rows=Array.isArray(job.ldst)?job.ldst:[];
  if(!rows.length)return '<div class="empty-inline">尚无 LDST 记录；LDST 节点开始训练评测后显示。</div>';
  return '<p class="field-help">损失按父版本训练结果确定目标并归一化，越小越好。估计完成时间仅用于搜索；实际收益由最终留出集验收。</p>'+rows.map(row=>`<section class="round-card"><strong>${escapeHTML(row.node_id)} · ${escapeHTML(row.state)}</strong><p>模型调用 ${escapeHTML(row.counts?.agent_calls)} / ${escapeHTML(row.limits?.agent_calls)} · 训练评测 ${escapeHTML(row.counts?.benchmarks)} · 最佳损失 ${escapeHTML(row.best_loss)} · 选中 ${escapeHTML(row.selected)}</p><div class="table-wrap"><table><thead><tr><th>提案</th><th>状态</th><th>损失</th><th>修改与反馈</th></tr></thead><tbody>${(row.events||[]).map(e=>`<tr><td>${escapeHTML(e.name)}</td><td>${escapeHTML(e.status)}</td><td>${escapeHTML(e.loss??'—')}</td><td>${escapeHTML(JSON.stringify(e.edits||{}))}<br>${escapeHTML(e.error||e.summary||'')}</td></tr>`).join('')}</tbody></table></div></section>`).join('');
}

start();
