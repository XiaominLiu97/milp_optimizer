"""Build a browsable comparison of released baselines and measured SCIP results."""
import json,ast,html
from pathlib import Path
root=Path(__file__).resolve().parent; out=root/'results/topology_bench'
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def fmt(x): return '—' if x is None else f'{x:.6g}' if isinstance(x,(float,int)) else str(x)
def table(headers,rows):
 e=lambda x:html.escape(fmt(x))
 return '<table><thead><tr>'+''.join('<th>'+e(v)+'</th>' for v in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+e(v)+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table>'
fig=root/'teccl/examples/generate_figures.py'; arrays={}
for a in ast.walk(ast.parse(fig.read_text())):
 if isinstance(a,ast.Assign) and isinstance(a.targets[0],ast.Name) and isinstance(a.value,ast.List):
  try:arrays[a.targets[0].id]=ast.literal_eval(a.value)
  except (ValueError,SyntaxError):pass
sizes='1GB 256MB 64MB 16MB 4MB 1MB 256KB 64KB 16KB 4KB 1KB'.split()
def ref_key(top,n,col,v):
 if v=='Fast_Early_Stop':
  if col!='AllGather':return None
  return {'DGX2':'TECCL_dgx2_solver_time_allgather_early_stop','NDv2':'TECCL_solver_time_ndv2_'+str(n)+'chassis_early_stop_'+('allgahter' if n==4 else 'allgather')}[top]
 if n==4:
  return ('TECCL_solver_time_ndv2_4chassis_'+('normal_allgather' if col=='AllGather' else 'alltoall')) if v=='Fast' else None
 return ('dgx2_' if top=='DGX2' else 'ndv2_')+('min' if v=='Fast' else 'max')+('_2chassis' if top=='NDv2' else '')+'_solver_time_'+col.lower()
archive=root/'teccl/examples/experiments/output_provided'
baseline=[]; refs={}
for p in sorted(archive.glob('*/*/*/*/*.json')):
 t,c,col,v,_=p.relative_to(archive).parts;t=t.split('_')[0];n=int(c.split('_')[0]); s=p.stem;d=load(p)
 key=ref_key(t,n,col,v); paper=arrays[key][sizes.index(s)] if key else None
 refs[str(p.relative_to(root)).replace('\\','/')]=paper
 baseline.append([t,n,col,v,s,d['3-Epochs_Required'],1000*d['4-Collective_Finish_Time'],d['Solver_Time'],paper,key])
comp=load(root/'results/ndv2_upstream_slow/comparison.json')
rows=[['NDv2×2','AG / 1 GB / Slow','原迭代配置',50,50,'一致，210 项',0.94,comp['github_solver_time'],comp['scip_scheduler_time'],comp['scip_scheduler_time']/0.94]]
names={'dgx1_ag':('DGX1','AG / 25 KB / K=2'),'dgx1_a2a':('DGX1','A2A / 25 KB / K=3'),'dgx2_h5':('DGX2×2','AG / 1 GB / Slow / 上限 5'),'dgx2_original':('DGX2×2','AG / 1 GB / Slow / 上限 400'),'ndv2_4':('NDv2×4','AG / 1 GB / Slow'),'ndv2_2_a2a':('NDv2×2','A2A / 1 GB / Slow')}
names['ndv2_2_a2a_h60']=('NDv2×2','A2A / 1 GB / Slow / 固定 60 时隙')
for name,(label,conf) in names.items():
 p=out/(name+'.json')
 if not p.exists(): continue
 d=load(p); paper={'dgx1_ag':.09,'dgx1_a2a':.11}.get(name,refs.get(d.get('reference','')))
 sec=d.get('scip_seconds');match=d.get('same_demands') and d.get('same_ms')
 status=('一致，%s 项'%d['demand_count'] if match else '可行，存档未配对' if name.startswith('dgx1') and sec else '不同' if sec else '未取得最终调度')
 rows.append([label,conf,d.get('error',('固定时隙窗口' if name.endswith(('h5','h60')) else '')),d.get('github_ms'),d.get('scip_ms'),status,paper,d.get('github_seconds'),sec,sec/paper if sec and paper and name not in ('dgx2_h5','ndv2_2_a2a_h60') else None])
report="""<!doctype html><html lang="zh"><meta charset="utf-8"><title>TE-CCL 多拓扑对照</title><style>body{font:15px/1.55 system-ui;margin:36px;color:#172a3a}td,th{padding:5px 12px;text-align:right;border-bottom:1px solid #dde3e7}th{background:#eaf1f4;position:sticky;top:0}table{border-collapse:collapse}h1,h2{color:#175572}p{max-width:94ch}</style><h1>TE-CCL 多拓扑对照</h1><p>通信时间是模型预测值。耗时为生成调度所需秒数。NDv2 双机箱沿用上游节点 0 作为交换机。NDv2 双机箱 AllGather 复用先前含诊断导出的有效运行，其余是顺序单次测试。新的运行每个子问题限制 120 秒，每个案例总计 180 秒，进程虚拟内存上限 7 GiB。没有得到最终调度的案例不计算耗时倍率。</p><p>DGX1 按论文表 7 重建，采用 25 KB、零传播延迟和 1 微秒时隙。论文没有随这两行提供可逐项核对的 GitHub 调度。DGX2 上限 5 的行用已知结果缩小搜索范围，只验证结果，不计算速度倍率。所有时间倍数都受硬件、线程、求解设置及代码版本影响。</p>"""
report+='<p>NDv2 四机箱和 DGX2 原配置的失败分别发生在约 128.90 秒和 31.04 秒。遇到总时限的场景按实际记录显示为未完成。NDv2 双机箱 AlltoAll 固定 60 时隙的补充实验也不计算耗时倍率。AMD 和内部拓扑没有可与此批次配对的公开调度。公开存档与论文发表版本可能有差异。</p>'
report+=table(['拓扑','场景','备注或错误','GitHub 通信 ms','SCIP 通信 ms','一致性','论文 Gurobi 秒','GitHub Gurobi 秒','SCIP 总秒','SCIP / 论文'],rows)
verified=[]
for vp in sorted(out.glob('verify_*.json')):
 if vp.name.endswith(('.schedule.json','.input.json')):continue
 v=load(vp);verified.append([vp.stem,v.get('status'),str(v.get('valid')),v.get('epochs'),v.get('demands'),str(v.get('matches'))])
report+='<h2>固定 GitHub 路线的单独验证</h2><p>逐跳固定发送变量后验证模型可行性。只有独立合成的耗时才列在前一张表。</p>'+table(['场景','状态','原始约束通过','时隙数','需求数','需求及到达时隙匹配'],verified)
report+='<h2>全部 GitHub 存档与论文绘图数据</h2><p>下表仅列公开的 '+str(len(baseline))+' 个 JSON，不表示已逐项运行 SCIP。论文耗时从作者绘图脚本中按原数据量顺序匹配。空白表示该分组没有对应逐点数据。正文表 8 将部分值四舍五入到两位小数。</p>'+table(['拓扑','机箱','通信','时隙方案','输出大小','GitHub 时隙数','GitHub 通信 ms','GitHub 求解秒','论文绘图数据秒','源数组'],baseline)
report+='<p><a href="https://github.com/microsoft/TE-CCL/tree/c128bf241e5b8bf6ce816b2fe5b8000baacb7c44/teccl/examples">公开实验</a> · <a href="https://www.sivak.dev/assets/pdf/sigcomm24_teccl.pdf">论文</a></p></html>'
(out/'comparison.html').write_text(report,encoding='utf-8')
print(rows)
