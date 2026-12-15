# TECCL AllGather 的生产求解入口

成品位于 `releases/teccl-mesh-v1/bundle`，可独立复制到安装了包内依赖的环境。旧实验和生产包保留原样。以下示例以项目根目录为工作目录，模型无需 API key。

```python
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path("releases/teccl-mesh-v1/bundle").resolve()))
from solve import open_session

params = json.loads(Path("examples/teccl_allgather/params.json").read_text())
with open_session(use_specialization=True, max_entries=0) as session:
    result = session.solve(params, time_limit=30)
    print(result["status"], result["objective"], result.get("solver_backend", "SCIP"))
    # 服务启动时创建一次 session，后续请求继续用这个 session.solve(next_params)。
```

常驻进程可一次完成清单和输入模式检查。每次请求仍会校验实际参数。上例关闭了相同输入的结果缓存。每个 session 串行执行，部署新包时应重新创建 session。若显式选用缓存，请仅对仅依赖输入参数和固定运行环境的模型使用。

单次命令行调用也可使用专用算法。

```bash
.venv-linux/bin/python releases/teccl-mesh-v1/bundle/solve.py --specialized --params examples/teccl_allgather/params.json --output result.json
```

## 适用范围与正确性

- 固定版本 TECCL AllGather、单机箱 2×2 Mesh、PAPER 目标。零链路延迟，每条有向链路每轮传 1 个 chunk。每节点有 1 至 8 个 chunk。若有 C 个 chunk，轮数须至少为 C + ceil(C/2)，同时在原模型参数域内。不支持的字段组合或数值保守地回退到 SCIP。
- 调度先让各节点将本地 chunk 发给所有邻居，然后由两个中继传递节点 0 和 3 之间缺少的数据。独立检查器模拟每轮传输，检查链路容量、发送时是否持有数据、无重复到达，以及最终需求是否满足。
- 每个目的节点 d 在前 t 轮最多收到 min(3C, t × 入度(d)) 份不同的非本地数据。调度在每个节点、每一轮都达到这个上界，由此得到该 PAPER 目标的最优值。返回原模型完整变量和证书。适用范围内线上使用证书校验，无需每次重建原 MILP；测试和基准测量还独立使用了原 SCIP 模型检查完整解。
- 仅在原模型、候选、映射和配置的指纹与已验证版本匹配时启用专用算法。域外由随包 SCIP 求解并在原模型中检查。调用 `solve(params)` 或省略 CLI 的 `--specialized` 始终使用 SCIP。

## 本机实测

基线为 2026-12-07 晚的生产包。6 组不同于旧训练、验证和测试集的新参数各交替重复 3 次，比较从 Python 接收字典到返回完整解字典的耗时。新会话关闭了缓存。另有 1 组域外回退。全部 21 对均达到同一最优目标，新版每组的完整解还单独通过了原 SCIP 校验。该复核时间未计入线上专用路径。吞吐、网络传输和客户端反序列化未测。

| 场景 | 旧版 | 新版 | 端到端加速 |
|---|---:|---:|---:|
| 常驻、6 组域内输入，每组中位数 | 601–1364 ms | 0.43–0.85 ms | 1369–1726×，几何平均 1520× |
| 新起 Python 命令行，2 chunks、8 轮，含读取与写出结果 | 1012 ms | 405 ms | 2.49× |
| 常驻、域外回退，epoch_multiplier=2 | 581 ms | 402 ms | 1.45×（单一输入） |

一次性初始化常驻会话用了 143 ms。样本数有限，实测值受平台、负载和输出大小影响。新拓扑需独立验证，不能沿用上表的倍数。

另有纯 SCIP 的紧凑 MILP 包 `releases/teccl-mesh-v1/compact-scip-bundle`。Mesh 的流量最大值改为按边的不等式，中间需求变量用下一轮的 buffer 代替，求解后恢复全部原始变量。4 个新输入各重复 3 次，原模型校验均通过，端到端加速为 1.17–1.57×，SCIP 内部求解加速为 1.18–8.40×。这个实验包不自动替换主包的回退策略。

完整记录见 `releases/teccl-mesh-v1/benchmark.json` 和 `releases/teccl-mesh-v1/scip-benchmark.json`。用 `tools/build_teccl_solver.py` 可导出到新的目录，`tools/benchmark_teccl_speed.py --help` 和 `tools/benchmark_teccl_scip.py --help` 给出复测入口。

## Studio 本机入口

实验页现在单独展示本次基准。若原 Windows 8765 转发无响应，请运行项目中的 start-studio-local.ps1。它会复用可用服务，或启用只监听回环的 8766 入口。当前已验证的网址为 http://127.0.0.1:8766/#runs 。原 Studio 的同源和令牌校验继续生效，历史任务分数保持原样。
