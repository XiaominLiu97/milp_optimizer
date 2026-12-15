# 参数化模型接入契约

输入目录包含 `model.py`、`domain.json`、`instances.json`；可选 `mapping.py`、`solver.py`、`settings.json`。仅这些模型文件进入生产包，不会复制 API key、gateway 配置或实验聊天记录。

```python
from pyscipopt import Model

def build_model(params: dict) -> Model:
    model = Model()
    # 根据 params 构造变量、约束和目标。
    # 每个变量的 name 必须唯一，供解映射和验证使用。
    return model
```

`build_model` 只构造模型，不调用 `optimize()` 或 `presolve()`，也不读取测试集、实验结果或外部状态。生产输入必须完整地通过 `params` 提供。第一版模型文件应自包含，仅依赖 Python 标准库和 PySCIPOpt；不支持自动打包模型的本地辅助模块、外部数据文件或额外第三方依赖。

`domain.json` 使用 JSON Schema 描述允许的输入。比如数组长度、非负数值、字段名称。跨字段关系（成本矩阵的行列数必须匹配容量和需求）还需在 `build_model` 中显式检查；JSON Schema 无法直接表达所有业务关系。必须拒绝 NaN 和无穷值。原始 domain 是验证依据，agent 不得通过缩小 domain 排除困难实例。

## 三组独立实例

`instances.json` 的格式：

```json
{
  "train": [{"id": "train-1", "params": {"demand": [1]}}],
  "validation": [{"id": "validation-1", "params": {"demand": [2]}}],
  "test": [{"id": "test-1", "params": {"demand": [3]}}]
}
```

这里仅示意结构，实际 `params` 必须满足你的模型要求。训练集驱动搜索，验证集选择候选，测试集只用于最终评估。应覆盖生产规模、边界、零值、紧容量和允许的不可行情况；少量样例只能验证流程，不能证明生产性能。

## 替代变量与专用算法

改写变量后提供 `mapping.py`：

```python
def map_solution(params: dict, values: dict) -> dict:
    # values: 候选变量名 -> 求解值
    # 返回原模型全部变量名 -> 原变量值，包括被消去的变量。
    return dict(values)
```

没有此文件时使用恒等映射。返回值必须覆盖原模型变量，且都是有限数。第一版要求保持目标方向与原始目标数值，不支持需要额外证书的目标缩放/偏移。原始可行性和目标一致性检查不会证明没有删去更好的原始解；训练/验证实例最优值比较也不等于全参数域证明。

可选 `solver.py` 定义 `configure(model, params)`，用于注册 SCIP 插件、提供合法 warm start 或设置专用策略。它同样不能提前求解。可选 `settings.json` 是 SCIP 参数名到取值的 JSON 对象。时间、gap、随机种子、线程等评测条件由执行器统一设置，不能作为候选优化的捷径。插件代码需要审查：任意 Python 代码可以绕过普通应用层约束，子进程隔离不等于安全沙箱。

## 附带的 facility 示例

`examples/facility` 是有容量的设施选址模型：`demand` 为客户需求，`capacity` 为设施容量，`fixed_cost` 为开设成本，`shipping_cost[i][j]` 为单位运费。运输量连续，设施是否开设为二元变量。容量不足是合法输入，其模型应不可行。

原模型对设施总流量使用 `sum(demand) * open_i` 的 Big-M，并单独限制容量。`demo_candidate/model.py` 把上界收紧为 `min(capacity_i, sum(demand)) * open_i`，再加入 `ship_i_j <= demand_j * open_i`。非负运输量和需求等式说明这些不等式对两个二元取值都成立；因此它们加强分数松弛并保留整数可行解。每次根据当前输入计算界，不会把训练样例中的数值固化。

此示例包含零需求、零容量、紧容量、小数数据以及不同实例规模，用于运行真实 SCIP 并检验系统通路。它太小，不适合宣称任何稳定加速。

## 生产包

导出后目录包含 `candidate/`、`reference/`、`runtime_worker.py`、`solve.py`、`policy.json`、`requirements.txt` 和 `manifest.json`。运行不依赖离线 agent 或凭据。使用：

```sh
python -m pip install -r requirements.txt
python solve.py --params params.json --output result.json --time-limit 30
```

也可 `from solve import solve` 调用 `solve(params, time_limit=30)`。输入先通过原始 domain 校验；随后在子进程构建和求解模型，并将候选解映射回原模型验证。返回的 `status`、`feasible`、`verification_errors` 必须一起检查；`feasible=true` 不表示已经证明最优。输入校验失败时 Python 调用抛异常，CLI 返回退出码 2；求解执行错误返回退出码 1。

`policy.json` 固化 `metadata.config.gap_limit`，并选用 `metadata.config.seeds` 列表的第一个种子作为生产默认随机种子。未提供配置时使用 gap=0、seed=0。gap 必须有限且非负，seed 必须是 0 到 2147483647 之间的整数；空种子列表被拒绝。在线 `solve(params, time_limit=30)` 保持原 API，仅允许调用方调整时间限制。比如离线以 gap=0.01 验收的版本，上线也以 gap=0.01 为停止标准，不会悄悄改成证明最优。

`requirements.txt` 按导出环境已安装版本精确固定 PySCIPOpt 和 jsonschema。`manifest.json.runtime` 记录 Python、操作系统、包版本和可读取的原生 SCIP 版本；缺失的依赖在 `unpinned_packages` 中显式列出，应在完整求解环境中重新验证和导出。原生 SCIP 版本也可能受系统动态库影响，因此仍应在目标生产平台复测。SHA-256 清单用于发现意外改动，不是防篡改签名或等价性证书。不要运行来源不可信的模型、mapping 或插件代码。
