# Issue #21 开发报告：批处理知识分片 03/12

- 日期：2026-10-28（+08:00）
- Issue：[#21 HALCON 批处理知识研究 03/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/21)，父规格 #17、上游 #18
- 分支：`LonelyHerbivore/halcon-issue17-21`；工作树 `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-21`
- 基线：`integration/issue-16` 的 `6621402`（本票起点，已含 #18 的批处理最小纵向切片）
- 改动文件：`knowledge/batching/shards/shard-03.jsonl`（唯一功能改动）
- 验证证据：`docs/runtime-acceptance/ticket-21-*.txt`

## 1. 交付概要

完成冻结清单第 03 片（199 个算子）的官方文档逐项研究，把确有官方依据的批处理语义
写成 **40 条**结构化记录，写入本片独立 JSONL。未改动导入器、SQLite 结构、七个知识工具、
Runtime MCP 与任何其他分片。

## 2. 研究范围与产出数量

| 项 | 数值 | 说明 |
| --- | --- | --- |
| 本片输入算子数 | **199** | `halcon-24.11.manifest.json` 的 `shards[2]`，起止 `create_dl_layer_dense` … `dev_set_shape` |
| 实际查阅算子数 | **199** | 本机官方 `doc/html/reference/operators/*.html` 全部存在，无缺失页（`parsed=199 missing=[]`） |
| 生成记录数 | **40** | 见 §3 分布 |
| 未登记算子数 | 159 | 官方文档无可证批量语义，按规格**不写记录、不写状态字段** |
| 分片文件指纹 | `9f84413fc2fd66c381986a434ad46051ad1571f32057ca58c3d7b201bf1c89b6` | `shard-03.jsonl` 的 SHA-256 |
| 分片清单指纹 | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` | `halcon-24.11.manifest.json` 的 SHA-256（本票未改动该文件） |

记录分布：

- `mode`：`control_tuple` 17、`iconic_object_array` 14、`control_tuple_broadcast` 4、
  `mixed` 4、`intra_operator_parallel` 1。
- `parallel`：`tuple_level` 16、`not_parallelized` 16、`internal_data_level` 2、
  未给（`dev_*` 图形算子无 Execution Information 段）6。
- 官方案例：2 条（`decode_bar_code_rectangle2`、`dev_disp_text`），均逐字取自 24.11
  官方页面的 `Example (HDevelop)` 段；其余 38 条整条省略 `example` 与 `example_source`。

## 3. 来源核查方式

1. 用脚本直接读取本机官方帮助页
   `F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/*.html`，
   按 `<h2 id="sec_description|sec_parameters|sec_execution|sec_example_hdevelop">`
   切段，剥离标签后人工逐条比对（未依赖检索摘要或签名猜测）。
2. 登记判据（三条同时满足才写记录）：
   - 参数表里该输入参数**明确带 `(-array)`** 标注；
   - `Description` **明说**多对象 / 多位置 / 多值（如「one or more」「each of the input
     images」「supplying tuples for Row, Column, …」「must either contain one element … or
     must contain the same number of elements」）；
   - `Execution Information` 的并行级别按原文照抄（`Processed without parallelization` /
     `Automatically parallelized on tuple level` / `Automatically parallelized on internal
     data level`），未把批量输入写成必然更快。
3. 每条记录的 `source_url` 固定为
   `https://www.mvtec.com/doc/halcon/2411/en/<operator>.html`，`source_section` 写实际
   引用到的章节组合，可逐条回查。
4. **主动排除**了仅凭签名或语义联想看似可批量的算子，例如 `create_shape_model` 家族的
   `Optimization`/`Contrast`（是单模型建库参数，不是多对象批量）、`dev_open_tool` /
   `dequeue_message` 的 `GenParamName`（成对通用参数，无多对象语义）、
   `create_surface_model` / `create_stereo_model` 的 `GenParamName`（同上）、
   `dev_open_file_dialog`（`read_multi` 是对话框多选，非算子批量处理）、
   `dev_get_preferences` / `dev_set_preferences`（官方未给出输入输出下标对应规则）。
5. 官方示例里**单对象调用**的两条已在 `limits` 明写「官方示例只演示单个区域 / 单个变量」，
   没有把它们说成批量示例。

## 4. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 核对本片每个有效算子与 24.11 官方文档，不从 `(-array)` 或签名臆测广播 | **PASS** | 199/199 页全部解析成功；登记判据见 §3，未登记 159 个算子的理由逐类记录在案 |
| 仅写官方明确支持的结构化短记录，逐条附版本与章节；不伪造、不存状态字段 | **PASS** | 40 条全部通过 `parse_record` 契约校验（受控词表、MVTec 来源、字段长度）；文件中不含 `status`/`review_status`/`unknown` 任何状态字段 |
| 有官方案例才摘录真实调用与来源；无案例省略字段；单对象案例不误称批量 | **PASS** | 仅 2 条带 `example`，均逐字取自官方页面；`decode_bar_code_rectangle2` 与 `dev_close_inspect_ctrl` 的 `limits` 明写官方示例只演示单个对象 |
| 与 #18 相同数据契约、分片专属、与其他分片不重叠；交付汇总证据 | **PASS** | 40 条算子名全部属于 `shards[2].operators`（`out-of-shard: []`）；跨片/重复名由 `load_batching` 强制校验并通过；汇总证据见 §2 |
| 分片导入测试索引后抽查 compact/full，含案例、无 batching 与复杂广播 | **PASS** | 真实 e2e 13 项检查全 PASS（含 1 行汇总，共 14 个 PASS 行，§5） |
| 保持现有工具兼容 | **PASS** | 七工具数量不变、batch 顺序与重复项保留、签名/来源/版本未被顶掉 |

## 5. 实际命令与结果

```bash
# 1) 静态检查
.venv/Scripts/ruff.exe check src tests scripts packaging   # → All checks passed!
.venv/Scripts/mypy.exe                                     # → Success: no issues found in 45 source files

# 2) 分片清单自洽（本票未改清单，仅确认未被破坏）
python scripts/build_batching_manifest.py --check-only
# → 7 项全 PASS（12 片、无重复 2387、升序、198..199、文件齐全、计数一致）

# 3) 相关回归
python -m pytest -q tests/test_batching_knowledge.py tests/test_knowledge_index.py \
  tests/test_index_publish.py tests/test_mcp_tools.py tests/test_mcp_stdio_server.py tests/test_cli.py
# → 157 passed in 43.57s

# 4) 全量
python -m pytest -q
# → 10 failed, 1041 passed, 10 skipped in 151.03s（失败项见 §6）

# 5) 真实端到端（真实 HALCON 24.11 + 真实 stdio 子进程）
#    临时验证脚本按项目规则在验收后删除，回执原文见 ticket-21-e2e.txt
python <临时 e2e 脚本>
# → 13 项检查全 PASS，耗时 27.7s
```

真实 e2e 回执（节选，完整见 `ticket-21-e2e.txt`）：

```
[PASS] shard03-curated-loads — records=40
[PASS] index-update-imports-shard03 — batching=44 unmatched=0 operators=2387
[PASS] current-json-published — db_file=versions/knowledge-20261028T221602-6893de2a.db sha256=6893de2aa141
[PASS] index-update-idempotent — new_version=False
[PASS] stdio-seven-tools-preserved — tools=[...7 个...]
[PASS] stdio-compact-batching — {"mode": "mixed", "benefit": "Row/Column/Width/Height 可写成元组，…"}
[PASS] stdio-full-batching-evidence — {"parallel": "tuple_level", "source_url": "…/crop_part.html"}
[PASS] stdio-example-case-with-source — decode_bar_code_rectangle2 (Image, BHandle, 'EAN-13', R, C, Phi, L1, L2, Dec)
[PASS] stdio-second-example-case — dev_disp_text ('Display some text in a box', 'window', 12, 12, 'black', [], [])
[PASS] stdio-complex-broadcast — control_tuple_broadcast
[PASS] stdio-no-curated-entry-omits-batching — signature=create_shape_model(Template : : NumLevels, Angle…
[PASS] stdio-batch-order-and-duplicates — names=[crop_domain, decompose3, dev_display, create_shape_model, crop_domain]
        modes=[iconic_object_array, iconic_object_array, iconic_object_array, None, iconic_object_array]
[PASS] stdio-workflow-guide-intact
[PASS] shard-03-e2e (27.7s)
```

真实环境：HALCON 24.11.1.0，operators=2387 / examples=1002 / guides=1599；
本片导入后全库 `batching=44`（#18 的 4 条示范 + 本片 40 条），`unmatched=0`。

## 6. 未验证（UNVERIFIED）与已知边界

- **全量测试的 10 个失败为既有环境缺陷，非本票回归**：`test_check_gate.py`(5)、
  `test_lock_sync.py`(1)、`test_pytest_isolation.py`(4)。根因是该 worktree 无 `.venv`、
  `uv` 锁文件状态与共享环境不一致（`+ uvicorn==0.54.0`）、子进程缺 `ComSpec`；
  本票唯一功能改动是 `knowledge/batching/shards/shard-03.jsonl`，不触及这些模块。
  本票相关 157 项回归在同环境全绿。
- **`check.sh` 未运行**：依赖 `uv` 与完整 `.venv`，本 worktree 无此环境；以
  ruff + mypy + pytest 三条等价检查替代，`check.sh` 结论记 **UNVERIFIED**。
- **`test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones` 曾出现
  一次偶发失败**（同组复跑 157 passed、单测复跑 1 passed），判定为并发/时序抖动，
  与本票数据改动无关；未修改该测试。
- **未登记 159 个算子不代表不支持批处理**：只表示本片官方文档里找不到足以支撑结构化
  记录的批量语义原文。缺 `batching` 字段不等于「不支持批量」。
- **性能收益未做基准**：所有 `benefit` 只用「一次…，省掉逐图/逐对象 for 循环」这类
  调用次数层面的表述，没有任何加速宣称。
- **冻结发行包未构建**：#18 已接线 `knowledge/batching` 打包，本票只增加分片内容；
  冻结产物内读取本片内容属发行槽验证，本票不覆盖。
- 按指令**不涉及 Setup、不启动 #32 的隔离 Claude Code 验收**。

## 7. 兼容性影响

- 只新增 `knowledge/batching/shards/shard-03.jsonl` 的 40 行记录，不改任何源码、
  不改清单、不改 SQLite schema、不改七个工具签名与 Runtime MCP。
- `index update` 后全库策编记录由 4 条增至 44 条；内容指纹随 JSONL 变化，重复构建
  保持幂等（e2e 已验证 `new_version=False`）。
- 本片算子原先无 `batching` 字段的返回保持不变；新增记录仅让对应算子多出可选
  `batching` 键。
