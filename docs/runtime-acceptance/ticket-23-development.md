# Issue #23 开发报告：批处理知识研究分片 05/12

- 日期：2026-10-29（+08:00）
- Issue：[#23 HALCON 批处理知识研究 05/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/23)，父规格 #17，依赖 #18
- 分支：`LonelyHerbivore/halcon-issue17-23`；工作树
  `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-23`
- base：`6621402`（`integration/issue-16` 当前 tip，即已接受的 #17 基线）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、
  `knowledge/batching/halcon-24.11.manifest.json` 的 `shards[4]`、Issue #23 六条 AC

## 1. 交付概要

本票只做一件事：把冻结清单里 **shard-05 的 199 个算子**逐个对回本机 HALCON
24.11 官方 Operator Reference，把**有官方文字依据**的批处理语义写进
`knowledge/batching/shards/shard-05.jsonl`，其余不写。

- **研究范围**：`manifest.shards[4].operators`，199 个算子，与相邻分片非重叠。
- **登记结果**：**88 条**记录（覆盖率 44.2%）。其余 111 个算子官方页面既无
  `Parameter Broadcasting`、也没有 `(-array)` 形式的图标输入，按规格不登记。
- **未改动**：解析/校验器（`knowledge/batching.py`）、索引构建（`build.py`）、
  查询层（`query.py`）、七个工具、Runtime MCP、manifest 清单，全部原样。
- **跨票必要修正**：#18 的 e2e 脚本把 `gen_rectangle2` 当作「无策编条目」的负例
  样本，而它属于 shard-05 且官方明确支持参数广播；经协调者裁决（方案 A）改为
  `gen_random_region`，并给两份 #18 证据文档追加修订说明。

## 2. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 查阅本分片全部有效算子的官方帮助，核对参数广播、对象/元组数量、输出对应、限制与是否内部并行；不把批量支持等同于加速 | **PASS** | 199/199 逐个解析官方页面；`scripts/verify_issue23_shard05.py` 的 `parallel-matches-official-execution-info`（checked=88，逐条与 Execution Information 原文比对）与 `no-missed-broadcast-operator`（未登记但官方写明广播的算子 = 空）；全部 `benefit` 无加速承诺（`test_shard05_benefit_never_claims_a_speedup`） |
| 有官方依据才输出 batching，注明版本与章节；无依据不写，不引入逐算子审核状态或占位记录 | **PASS** | 88 条记录全部 `halcon_version=24.11` 且带 `source_url`/`source_section`；`no-per-operator-status-field`；`test_shard05_has_no_per_operator_status_fields`；111 个无依据算子零记录 |
| 仅在找到官方 HDevelop Example 时附调用及出处；无案例不出现 example；单对象代码如实说明 | **PASS** | 20 条 `example` 全部真实出现在官方页面（`examples-exist-on-official-pages`），且所在示例章节为 HDevelop（`examples-come-from-hdevelop-sections`）；`fill_up_shape` 只有 C 语言示例，已明确不登记 example；`gen_circle` 等单对象示例在 `limits` 里注明「不是批量示例」 |
| 分片数据与 #18 契约兼容、名称无重复；汇总有效算子总数、已查阅数、记录数及清单指纹，不存逐算子状态字段 | **PASS** | `records-pass-shared-contract`（走同一个 `parse_record`）；`no-duplicate-operator`；`no-out-of-shard-registration`；见 §4 的统计与指纹 |
| 通过 #18 的 JSONL→SQLite→真实 MCP get_operator 端到端路径演示代表性条目，保留来源核验、回执与测试证据 | **PASS** | `scripts/e2e_issue18_batching.py` 13 项全 PASS（含真实 stdio 七工具、compact/full、batch 顺序）；原始日志 `ticket-23-e2e-log.txt` |
| 单个全新 Claude Code 工作窗口内完成；存在未查阅算子时明确报告 UNVERIFIED | **PASS** | 本票在单一 Worker 窗口内完成；199 个算子全部查阅，无未查阅项；仍属 UNVERIFIED 的项见 §6 |

## 3. 关键判断（数据是怎么定下来的）

1. **`parallel` 不手填**：由官方 `Execution Information` 原文推导，
   `internal data level` → `internal_data_level`、`tuple level` → `tuple_level`、
   `Processed without parallelization` → `not_parallelized`。核验脚本会重新读页面
   比对，写错即 FAIL。
2. **通道级并行不硬塞档位**：`gen_gauss_pyramid` 官方只声明 channel level，受控
   词表里没有对应取值，因此该条**省略 `parallel` 字段**，改在 `limits` 里如实写明
   「并行档位是通道级」。
3. **`example` 只收 HDevelop 章节**：`fill_up_shape` 的示例章节是 `Example (C)`，
   即便片段内容能对上，也不登记 —— 规格要求「官方 HDevelop Example」。
4. **`fuzzy_entropy` / `fuzzy_perimeter` 的官方示例有瑕疵**：片段把同一个 `Trans`
   同时当作 `Regions` 与 `Image` 传入，且 `read_image` 结果写进了 `Image`，
   `Trans` 从未定义。仍登记该片段（它确实在官方页面上），但在 `limits` 里写明
   「只说明调用形状，不是可运行的批量演示」，不冒充批量实例。
5. **三种批量语义严格分开**：
   - `control_tuple_broadcast`（13 条）：官方明写 *Parameter Broadcasting*，长度 1 或 N；
   - `control_tuple`（18 条）：控制元组整体表达批量（多模型搜索、参数名元组、点/线段坐标元组）；
   - `iconic_object_array`（40 条）：签名本身就是 `region(-array)` / `image(-array)` / `xld_cont(-array)`；
   - `intra_operator_parallel`（20 条）：输入不批量，仅算子内部自动并行。
6. **单模型多实例也算批量**：`find_shape_model` 等单模型算子用 `NumMatches` 一次
   返回多个实例，官方描述明确，归为 `intra_operator_parallel` 并在 `limits` 里提示
   「需要多个不同模型时改用 `*_models`」。

## 4. 实际命令与结果

```bash
# 1) 静态检查
.venv/Scripts/ruff.exe check src tests scripts packaging     # → All checks passed!
.venv/Scripts/mypy.exe                                        # → Success: no issues found in 45 source files

# 2) 来源核验（本机真实 HALCON 24.11.1.0）
python scripts/verify_issue23_shard05.py \
  --json docs/runtime-acceptance/ticket-23-shard05-verification.json
# → [PASS] issue-23-shard05-verification（9 项全 PASS）

# 3) 聚焦 + 回归测试
python -m pytest -q tests/test_batching_shard05.py tests/test_batching_knowledge.py \
  tests/test_knowledge_index.py tests/test_index_publish.py \
  tests/test_mcp_tools.py tests/test_mcp_stdio_server.py
# → 146 passed in 22.31s

# 4) 真实端到端（JSONL → index update → SQLite → 真实 stdio）
python scripts/e2e_issue18_batching.py --home tmp/issue23-e2e-home
# → 13 项全 PASS，exit=0
```

来源核验回执（`ticket-23-shard05-verification.txt`）：

```text
[INFO] HALCON 版本 = 24.11.1.0
[PASS] records-pass-shared-contract — records=88
[PASS] no-duplicate-operator — unique=88
[PASS] no-out-of-shard-registration
[PASS] no-per-operator-status-field
[PASS] controlled-vocabularies — bad=[]
[PASS] parallel-matches-official-execution-info — checked=88
[PASS] examples-exist-on-official-pages — examples=20
[PASS] examples-come-from-hdevelop-sections
[PASS] no-missed-broadcast-operator — uncovered=111

[INFO] 本片有效算子 199 个；已逐个查阅 199 个；登记知识记录 88 条；覆盖率 44.2%
[INFO] 全仓策编记录 91 条；mode 分布 = {'iconic_object_array': 40, 'intra_operator_parallel': 20, 'control_tuple': 18, 'control_tuple_broadcast': 13}
[INFO] shard-05.jsonl sha256 = aa1ae4f014f28688fda9fd21b143c74f539df407358d563deef27eca1d88839d
[INFO] manifest sha256       = 4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60
```

端到端回执（`ticket-23-e2e-log.txt`，节选）：

```text
[PASS] curated-source-loads — records=91
[PASS] index-update-imports-batching — batching=91 unmatched=0 operators=2387
[PASS] current-json-published — db_file=versions/knowledge-20261028T234236-557d8b82.db
[PASS] index-update-idempotent — new_version=False
[PASS] batching-change-publishes-new-version — new_version=True
[PASS] index-restored-to-repo-source
[PASS] stdio-seven-tools-preserved — tools=7
[PASS] stdio-compact-batching — {"mode": "control_tuple_broadcast", ...}
[PASS] stdio-full-batching-evidence — {"parallel": "not_parallelized", ...}
[PASS] stdio-batch-carries-batching-in-request-order — modes=[...4 项...]
[PASS] stdio-no-curated-entry-omits-batching — name=gen_random_region
[PASS] stdio-workflow-guide-batch-first-sentence
[PASS] issue-18-e2e (46.8s)  home=<worktree>/tmp/issue23-e2e-home
```

真实环境：HALCON 24.11.1.0，operators=2387 / examples=1002 / guides=1599，
`unmatched=0`（88 条全部命中本机官方索引）。

## 5. 跨票修正：e2e 负例样本（协调者裁决方案 A）

**问题**：`scripts/e2e_issue18_batching.py` 的
`stdio-no-curated-entry-omits-batching` 用 `gen_rectangle2` 当「没有策编条目 → 不得
出现 batching」的负例。`gen_rectangle2` 按冻结清单属于 shard-05，官方 24.11 页面
明确写了 *Parameter Broadcasting*，本票据实登记后该断言必然失败。

**处理**（协调者裁决 A）：负例改为 `gen_random_region` —— 同属 shard-05，官方页面
既无 `Parameter Broadcasting`，也没有任何 `(-array)` 参数，是真正无批量依据的算子。

改动范围：

- `scripts/e2e_issue18_batching.py`：只替换该负例的算子名，并加注释说明原因；
  其余 12 项断言与代表性算子列表（`gen_circle` / `area_center` / `select_shape` /
  `connection`）未动。
- `docs/runtime-acceptance/ticket-18-development.md` §5.1、`ticket-18-integration.md`
  §4.5：**追加**修订说明，原始运行日志原样保留（项目约定：原始证据不改写）。

## 6. 未验证（UNVERIFIED）与已知边界

- **本票不要求 Runtime 实测**（Issue #23 明确「逐算子知识研究不要求 Runtime 实测」），
  因此没有逐算子执行证据；这属于规格内，不记为缺口。
- **111 个未登记算子只做了「无批量依据」的判定**：判定依据是官方页面既无
  `Parameter Broadcasting`、也无 `(-array)` 图标输入。规格允许这种省略，但**缺失
  不等于官方声明不支持批处理**；若后续发现遗漏，应由该分片的复审补充。
- **`scripts/check.sh` 未运行**：该 worktree 无 `.venv` 与 `uv` 锁同步环境，改以
  ruff + mypy + pytest 三条等价检查代替，`check.sh` 结论为 **UNVERIFIED**。
- **全量 `pytest -q` 有 11 个失败**：10 个属基线已知环境缺陷
  （`test_check_gate` 5 / `test_lock_sync` 1 / `test_pytest_isolation` 4，
  #18 集成报告已逐条归因）；第 11 个 `test_runtime_controller.py::test_cancel_is_distinguished_from_timeout`
  单独复跑 **通过**（1 passed in 1.46s），判定为全量并发下的时序抖动，与本票改动
  无因果关系（本票未触碰 runtime 代码）。
- **冻结发行包未构建**：`knowledge/batching` 打进 `_internal` 后的读取路径未实测，
  **UNVERIFIED**，与 #18 记录一致。
- **#32 最终验收、全新 Claude Code 隔离硬币实测**：按指令不执行，**UNVERIFIED**。

## 7. 与 #18 契约的一致性

| 契约点 | 本票是否触碰 | 说明 |
| --- | --- | --- |
| 七工具数量 | 否 | 端到端实测 `tools=7` |
| compact 字段集（mode/benefit/可选 example） | 否 | 沿用 #18 投影 |
| full 字段集（+input_rule/output_rule/parallel/limits/来源） | 否 | 沿用 #18 投影 |
| 无案例省略 `example` | 是（数据层） | 88 条中 20 条有案例，其余整条省略 |
| 无逐算子状态字段 | 是（数据层） | 核验脚本与单测双向把关 |
| 内容指纹涵盖 JSONL | 是（自然生效） | 端到端实测：内容变化触发新版本、重复构建幂等 |
| 版本匹配 24.11 | 是（数据层） | 88 条全部 `24.11` |
| Runtime 分离 / stdio 纯净 | 否 | 未触碰 runtime 与 server |
