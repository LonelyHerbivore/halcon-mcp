# Issue #21 开发报告：批处理知识分片 03/12

- 日期：2026-10-28（+08:00）
- Issue：[#21 HALCON 批处理知识研究 03/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/21)，父规格 #17、上游 #18
- 分支：`LonelyHerbivore/halcon-issue17-21`；工作树 `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-21`
- 基线：`integration/issue-16` 的 `6621402`（本票起点，已含 #18 的批处理最小纵向切片）
- 改动文件：`knowledge/batching/shards/shard-03.jsonl`（唯一功能改动）
- 验证证据：`docs/runtime-acceptance/ticket-21-*.txt`
- **2026-10-29 复审修复**：按独立 Reviewer 的 `review_failed`（三项必改 + 四项建议）修订，
  记录数 40 → **42**，详见 §8。以下 §1–§7 的数值均已按修复后的状态更新。

## 1. 交付概要

完成冻结清单第 03 片（199 个算子）的官方文档逐项研究，把确有官方依据的批处理语义
写成 **42 条**结构化记录，写入本片独立 JSONL。未改动导入器、SQLite 结构、七个知识工具、
Runtime MCP 与任何其他分片。

## 2. 研究范围与产出数量

| 项 | 数值 | 说明 |
| --- | --- | --- |
| 本片输入算子数 | **199** | `halcon-24.11.manifest.json` 的 `shards[2]`，起止 `create_dl_layer_dense` … `dev_set_shape` |
| 实际查阅算子数 | **199** | 本机官方 `doc/html/reference/operators/*.html` 全部存在，无缺失页（`parsed=199 missing=[]`） |
| 生成记录数 | **42** | 见 §3 分布 |
| 收录判据不纳入的算子数 | 157 | 按 §3.2 判据不写记录、不写状态字段；**缺记录只表示本片判据未收录，不表示该算子不支持批处理** |
| 分片文件指纹 | `13541311cfbea9b163b77747c283b023fa635fe38d0d6987bdd2acd9ba96b9a0` | `shard-03.jsonl` 的 SHA-256（复审修复后） |
| 分片清单指纹 | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` | `halcon-24.11.manifest.json` 的 SHA-256（本票未改动该文件） |

记录分布：

- `mode`：`control_tuple` 21、`iconic_object_array` 14、`mixed` 4、
  `control_tuple_broadcast` 2、`intra_operator_parallel` 1。
- `parallel`：`not_parallelized` 18、`tuple_level` 16、`internal_data_level` 2、
  未给（`dev_*` 图形算子无 Execution Information 段）6。
- 官方案例：2 条（`decode_bar_code_rectangle2`、`dev_disp_text`），均逐字取自 24.11
  官方页面的 `Example (HDevelop)` 段；其余 40 条整条省略 `example` 与 `example_source`。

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
   `Optimization`/`Contrast`（是单模型参数，不是多对象批量）、`dev_open_tool` /
   `dequeue_message` 的 `GenParamName`（成对通用参数，无多对象语义）、
   `create_surface_model` / `create_stereo_model` 的 `GenParamName`（同上）、
   `dev_open_file_dialog`（`read_multi` 是对话框多选，非算子批量处理）、
   `dev_get_preferences` / `dev_set_preferences`（官方未给出输入输出下标对应规则）。
5. 官方示例里**单对象调用**的两条已在 `limits` 明写「官方示例只演示单个区域 / 单个变量」，
   没有把它们说成批量示例。
6. **复审后补充的口径说明**（2026-10-29）：`control_tuple` 收录的是「一个算子调用内
   通过控制元组一次指定多个参数/多个值」的语义，例如 `determine_*_model_params` 的
   `Parameters` 一次点选多个待确定参数。张量维度上的 broadcasting（如
   `create_dl_layer_matmul`）不构成批量调用形式，`create_dl_layer_matmul` 已因此移出本片；
   纯成对通用参数（`GenParamName`/`GenParamValue`）仍按第 4 条排除。

## 4. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 核对本片每个有效算子与 24.11 官方文档，不从 `(-array)` 或签名臆测广播 | **PASS** | 199/199 页全部解析成功；判据见 §3，复审后补入 3 个 `determine_*` 并移出 `create_dl_layer_matmul`（§8） |
| 仅写官方明确支持的结构化短记录，逐条附版本与章节；不伪造、不存状态字段 | **PASS** | 42 条全部通过 `parse_record` 契约校验（受控词表、MVTec 来源、字段长度）；文件中不含 `status`/`review_status`/`unknown` 任何状态字段 |
| 有官方案例才摘录真实调用与来源；无案例省略字段；单对象案例不误称批量 | **PASS** | 仅 2 条带 `example`，均逐字取自官方页面；`decode_bar_code_rectangle2` 与 `dev_close_inspect_ctrl` 的 `limits` 明写官方示例只演示单个对象 |
| 与 #18 相同数据契约、分片专属、与其他分片不重叠；交付汇总证据 | **PASS** | 42 条算子名全部属于 `shards[2].operators`（`out-of-shard: []`）；跨片/重复名由 `load_batching` 强制校验并通过；汇总证据见 §2 |
| 分片导入测试索引后抽查 compact/full，含案例、无 batching 与复杂广播 | **PASS** | 真实 e2e 13 项检查全 PASS（含 1 行汇总，共 14 个 PASS 行，§5） |
| 保持现有工具兼容 | **PASS** | 七工具数量不变、batch 顺序与重复项保留、签名/来源/版本未被顶掉 |

## 5. 实际命令与结果

> 本节是 **2026-10-28 首轮提交（`9cd1590`，40 条记录）** 的原始回执，按证据保留原状不修改。
> 复审修复后的复跑结果见 §8.3。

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
（修复后为 46 = 4 + 42，见 §8.3。）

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
- **157 个未收录算子不代表不支持批处理**：只表示按 §3.2 判据（含 §3.6 补充口径）不足以
  支撑结构化记录。缺 `batching` 字段不等于「不支持批量」。
- **性能收益未做基准**：所有 `benefit` 只用「一次…，省掉逐图/逐对象 for 循环」这类
  调用次数层面的表述，没有任何加速宣称。
- **冻结发行包未构建**：#18 已接线 `knowledge/batching` 打包，本票只增加分片内容；
  冻结产物内读取本片内容属发行槽验证，本票不覆盖。
- 按指令**不涉及 Setup、不启动 #32 的隔离 Claude Code 验收**。

## 7. 兼容性影响

- 只新增/修订 `knowledge/batching/shards/shard-03.jsonl` 的记录，不改任何源码、
  不改清单、不改 SQLite schema、不改七个工具签名与 Runtime MCP。
- `index update` 后全库策编记录由 4 条增至 46 条；内容指纹随 JSONL 变化，重复构建
  保持幂等（e2e 已验证 `new_version=False`）。
- 本片算子原先无 `batching` 字段的返回保持不变；新增记录仅让对应算子多出可选
  `batching` 键。

## 8. 复审修复记录（2026-10-29）

独立 Reviewer 对 `9cd1590` 给出 `review_failed`，三项必改 + 四项建议。本次修订如下，
所有改动都只落在 `knowledge/batching/shards/shard-03.jsonl` 与本报告。

### 8.1 必改项

| 编号 | 位置 | 原问题 | 修法 |
| --- | --- | --- | --- |
| F1 | `create_trained_component_model` | `input_rule` 把 `OptimizationComp` 断言为 `(-array)`，而官方参数表该参数为标量 `string` | 该参数移出 `(-array)` 名单，改述为「参数表为标量 `string`（无 `-array`），但名字带 `Comp` 后缀，仍受官方分量数量规则约束」，并在 `limits` 补一句类型提醒 |
| F2 | `create_ocr_class_svm` | 引文写成「can contain a tuple of **several** feature names」，SVM 页无 `several`（该措辞属 mlp/knn 页） | 改为本页原句「can contain a tuple of feature names」，并注明 mlp/knn 页才写 several |
| F3 | `determine_shape_model_params` / `determine_ncc_model_params` / `determine_deformable_model_params` | 三个算子的 `Parameters` 均为 `string(-array)` 且官方明写多值语义，却漏登记，使「未登记算子无可证批量语义」的说法不成立 | 补登记 3 条 `control_tuple` 记录（含官方引文、输出成对规则与各自边界），并修订 §2/§3/§6 的措辞为「按判据不纳入」 |

### 8.2 建议项

| 编号 | 位置 | 处理 |
| --- | --- | --- |
| F4 | `create_matrix` | `limits` 补全官方明写的三段规则（单值 / 主对角线长度 / `Rows*Columns` 按 row-major 填满），删去「按官方示例解释」的说法 |
| F5 | `dev_display` | `limits` 改为如实表述「官方页面正文未给出配色规则；官方示例演示了先 `dev_set_colored(12)`」，不再把联想写成规则 |
| F6 | `create_dl_layer_matmul` / `create_dl_layer_elementwise` | `matmul` 两个输入均为单个句柄、只有张量维度 broadcasting，无批量调用形式，**整条移出本片**；`elementwise` 的 `mode` 由 `control_tuple_broadcast` 改为 `control_tuple`，并在 `input_rule`/`limits` 澄清其隐式广播属张量维度 |
| F7 | `dev_display` / `dev_inspect_ctrl` | `source_section` 去掉未实际引用的 `Example (HDevelop)`；`dev_close_inspect_ctrl` 因 `limits` 确实引用了示例内容而保留 |

### 8.3 复审验证

```bash
# 静态契约
python -c "load_batching(...)"           # → 42 条，全部通过 parse_record
# 相关回归
python -m pytest -q tests/test_batching_knowledge.py tests/test_knowledge_index.py \
  tests/test_index_publish.py tests/test_mcp_tools.py tests/test_mcp_stdio_server.py tests/test_cli.py
# → 157 passed in 33.74s（回执 ticket-21-review-fix-pytest.txt）

# 真实 HALCON 24.11.1.0 + 真实 stdio（临时脚本，验收后删除）
python scripts/tmp_e2e_issue21_review.py
# → 11 项全 PASS（回执 ticket-21-review-fix-e2e.txt）
```

真实 e2e 回执：

```
[PASS] curated-source-loads — records=46
[PASS] index-update-imports-all — batching=46 unmatched=0 operators=2387
[PASS] stdio-seven-tools-preserved — tools=[...7 个...]
[PASS] new-determine-shape-compact — {"mode": "control_tuple", "benefit": "Parameters 是 string(-array)，…"}
[PASS] new-determine-ncc-full-evidence — parallel=not_parallelized section=Description / Parameters / Execution Information
[PASS] new-determine-deformable-full — limits=未被点名的 NumLevels/Optimization/Contrast/MinContrast 必须给有效值…
[PASS] svm-quote-corrected — Features 声明为 string(-array)，官方原文为「can contain a tuple of feature names」…
[PASS] component-model-optimizationcomp-type — …OptimizationComp 在参数表中是标量 string…
[PASS] matmul-no-longer-curated — batching=None
[PASS] batch-order-and-duplicates — names=[determine_shape_model_params, determine_ncc_model_params, determine_deformable_model_params, crop_domain, crop_domain]
[PASS] issue21-review-e2e
```

全库策编记录 4 → 46（#18 的 4 条示范 + 本片 42 条），`unmatched=0`。

### 8.4 复审后的残留边界

- 42 条记录的官方引文（「」内）已用脚本对本机 24.11.1.0 页面逐条归一化比对，0 处不符
  （共 20 处「」引文，0 处不符）。
- `source_section` 与 `example` 字段已一致：唯一仍列 `Example (HDevelop)` 而无 `example`
  的 `dev_close_inspect_ctrl`，其 `limits` 确实引用了示例内容，属可辩护情形。
- **`test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones` 有已复现的
  时间敏感抖动**：2026-10-29 复审期间 5 次单跑出现 1 次失败，整套连跑 3 次出现 1 次失败，
  其余全绿。该用例只操作 `workdir` 内的假 DB 文件并调用 `cleanup_stale_temp_files`，
  以 `min_age_seconds=0` 作为静置阈值，与 `knowledge/batching` 数据无任何耦合
  （文件未 import batching）。判为既有时间窗口抖动，非本票回归，未修改该测试。
- 逐算子知识仍为单人研究结论，收录/不收录边界待独立 Reviewer 复核；本报告不声称
  157 个未收录算子不支持批处理。
