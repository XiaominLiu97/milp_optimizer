# 专用 SCIP 求解包

安装：`python -m pip install -r requirements.txt`。

运行：`python solve.py --params params.json --output result.json --time-limit 30`。

Python：`from solve import solve; result = solve(params, time_limit=30)`。

默认 solve 始终调用 SCIP。使用 solve_specialized(params) 或 CLI --specialized 可以启用导出时匹配到的专用算法。支持的参数范围由算法证书限定，其他输入自动交回 SCIP。

对于常驻服务，可以使用下列方式开启已校验的求解包快照。

```python
from solve import open_session
with open_session(use_specialization=True, max_entries=0) as session:
    result = session.solve(params, time_limit=30)
```

max_entries=0 关闭解复用，适合测量新输入。改为正整数可以复用相同输入及时间限制的最优解。默认最多 64 项及 16 MiB 的序列化输入与输出。只对仅依赖输入和固定运行环境的模型启用复用。命中时返回首次求解的诊断信息和独立副本，实际调用耗时应在外层测量。session.cache_info() 可查看命中、未命中、占用项数与字节数。部署新包后重新创建 session。

本包运行不需要 Claude Code、gateway 或 API key。输入使用原模型的 domain.json 校验，可行解映射回原模型后由 SCIP 检查。SCIP 时间限制之外另有进程超时。

policy.json 保留离线配置的 gap_limit，并使用 seeds 列表的第一个种子作为生产默认值；未提供配置时为 gap=0、seed=0。solve(params, time_limit=30) 仅覆盖时间限制。

requirements.txt 固定导出环境中已安装的 PySCIPOpt/jsonschema 版本；manifest.json 记录 Python、包和原生 SCIP 版本。若依赖未安装，unpinned_packages 会标记未固定项，必须在完整环境重新验证和导出。

manifest.json 记录导出元数据和文件 SHA-256，用于检测意外文件修改；它不是签名。实验通过不等于对整个参数域的数学等价证明。只运行可信模型和插件代码；子进程不是操作系统安全沙箱。生产前请在目标平台复测，固定依赖版本。
