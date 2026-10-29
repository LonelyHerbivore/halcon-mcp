# Issue #23 独立复审报告：批处理知识研究分片 05/12

- 日期：2026-10-29（+08:00）
- 复审对象：`4e7b114`（`LonelyHerbivore/halcon-issue17-23`，task_a02f05212685）
- 复审工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-23-review2`
- 复审依据：Issue #23 六条 AC、`docs/specs/halcon-operator-batching-knowledge.md`、
  ADR-0007、`docs/agents/orchestration.md` 的固定算子分片专项流程
- 结论：**review_passed**（第三轮独立复核判定，无阻塞项；见 §15、§17）

## 0. 复审结论

**首轮 `4e7b114` 不具备放行条件。** 独立审计发现 4 类共 19 处数据缺陷，以及核验脚本
自身的 2 处缺陷（漏项检测过窄、Windows 编码崩溃）。

**第一轮独立 subagent 复核判定 `review_failed`**：修复者在修正过程中重犯了自己
诊断出的「声称无示例但页面有示例」缺陷，且核验脚本仍存在 `(multichannel-)image(-array)`
与 `(output_control)` 两条系统性盲区（见 §9）。

第二轮修复处置了全部复核发现，并补登记 6 个真实漏项（§10）；反向验证 20/20 全部检出
（§11）。第二轮复验全绿（§12）。

**第三轮独立 subagent 复核判定 `review_passed`，无阻塞项**（§15）。
最终结论见 §17。

## 1. 独立复跑基线（修正前）

复审不采信 Worker 报告，逐条重跑其记录的验证。以下结果与 Worker 回执一致，
说明构建链路本身没有环境造假：

| 项目 | Worker 回执 | Reviewer 独立复跑 | 结论 |
| --- | --- | --- | --- |
| `verify_issue23_shard05.py` | 9 项 PASS，records=88 | 9 项 PASS，records=88 | 一致 |
| 六组 pytest | 146 passed | 146 passed in 35.64s | 一致 |
| `ruff check` | All checks passed | All checks passed | 一致 |
| `mypy` | 45 files, no issues | 45 files, no issues | 一致 |
| `e2e_issue18_batching.py` | 13 项 PASS | 13 项 PASS（42.9s） | 一致 |

**复跑环境说明**：复审工作树无 `.venv`，使用主工作树 `D:/Halcon MCP/.venv` 的
Python 3.12.10 + `PYTHONPATH=<review>/src`。首次运行 `test_mcp_tools.py` 等出现
122 个 `FileNotFoundError`，根因是 `.cache/pytest-basetemp` 父目录不存在
（`tests/conftest.py` 只 `mkdir(parents=True)` 会话子目录），补建目录后全部通过。
该问题属于**环境准备缺失**，与 #23 改动无因果关系，标记 **UNVERIFIED** 而非缺陷。

## 2. 复审自建的全量审计（Worker 未覆盖的部分）

Worker 的核验脚本只把记录对回**已登记条目**的官方页面，没有反向检查
「官方有依据却没登记」。复审为此自建 199 算子 × 依据矩阵，逐算子解析参数表
（`(input_object)` / `(output_object)` / `(input_control)` / `(output_control)` 及其类型）、
`Number of elements` 数量关系、`Execution Information` 并行声明与示例章节。

矩阵结果（修正前）：

| 依据类型 | 官方声明的算子数 | 已登记 | 未登记（漏项） |
| --- | --- | --- | --- |
| `Parameter Broadcasting` | 13 | 13 | 0 |
| 控制参数 `1-or-N` 广播 | — | — | 0 |
| 内部并行 `internal data level` | 32 | 29 | **3** |
| `tuple level` 并行 | 18 | 18 | 0 |
| 对象数组输入 `xld(-array)` | 1 | 0 | **1** |
| 控制参数 `-array` → 输出 `region(-array)` | ≥4 | 部分 | **4** |

## 3. 发现的缺陷（修正前）

### D1 — 8 条记录误称「官方页面没有 HDevelop 示例」（AC-3 失败）

`find_aniso_shape_model`、`find_calib_descriptor_model`、`find_ncc_model`、
`find_scaled_shape_model`、`find_shape_model_3d`、`find_uncalib_descriptor_model`、
`get_calib_data`、`get_data_code_2d_results` 的 `limits` 写着「官方页面没有
HDevelop 示例」，但这 8 个页面都有 `sec_example_all` → `Example (HDevelop)` 的
`<pre class="example">` 块，其中直接包含该算子的调用行。

影响：Agent 会认为无官方案例可参考，损失真实可用的证据；这与 AC-3「仅在找到官方
HDevelop Example 时附调用及出处」直接冲突——不是没找到，是找到了没登记。

佐证：Worker 自己的核验脚本也**查不出来**，因为 `examples-exist-on-official-pages`
只校验已登记的 `example` 是否在页面上，从不校验「声称无示例」的断言是否属实。

### D2 — 3 个算子官方声明内部并行却未登记（AC-1 失败）

`gen_region_points`、`gen_region_polygon`、`gen_region_runs` 的
`Execution Information` 明确写着 *Automatically parallelized on internal data level*，
属于 `intra_operator_parallel` 的登记范围，却完全未登记。

### D3 — 3 条记录 `benefit` 与 `parallel` 自相矛盾

`find_calib_descriptor_model`、`find_component_model`、
`find_uncalib_descriptor_model` 的 `benefit` 写「算子内部已按数据并行」，
但同一记录的 `parallel` 为 `not_parallelized`（官方原文为
*Processed without parallelization*）。同一份记录给出两个相反结论。

### D4 — 5 个算子有明确对象数组依据却未登记（AC-1 失败）

| 算子 | 官方依据 | 应登记模式 |
| --- | --- | --- |
| `gen_region_line` | 四个控制参数均为 `(-array)`，输出 `region(-array)` | `iconic_object_array` |
| `gen_region_hline` | 官方写明 `Number of elements: Regions == Distance == Orientation` | `iconic_object_array` |
| `get_circle_pose` | 输入 `Contour` 为 `xld(-array)`；官方写明 `Radius == Contour \|\| Radius == 1`、`Pose1 == 7 * Contour \|\| 6 * Contour` | `iconic_object_array` |
| `gen_random_regions` | `NumRegions` 决定输出个数，输出 `region-array` | `iconic_object_array` |
| `gen_binocular_proj_rectification` | 一次调用产出 `Map1`、`Map2` 两个 `image(-array)` | `iconic_object_array` |

其中 `get_circle_pose` 的 `Radius == 1` 是标准的长度 1 广播语义，属于规格
「参数长度 1 或 N」的典型情形，漏登记影响最大。

### D5 — 核验脚本 `no-missed-broadcast-operator` 检测面过窄

该检查只看 `Parameter Broadcasting` 字样，对 D2/D4 涉及的「对象数组」「控制元组
→ 对象数组」「内部并行」三类依据完全无感，因此首轮 9 项全 PASS 是**假绿**。

### D6 — 核验脚本在 Windows 默认控制台直接崩溃

脚本 `print()` 中文，在 cp950 控制台下抛 `UnicodeEncodeError` 并终止，
检查器自身先失败。必须手工设 `PYTHONIOENCODING=utf-8` 才能跑，属于可复现的操作缺陷。

## 4. 修正内容

全部修正在复审工作树完成，未触碰 Worker 工作树。

| 文件 | 改动 |
| --- | --- |
| `knowledge/batching/shards/shard-05.jsonl` | 88 → 96 条：修正 8 条示例与 3 条并行矛盾，补登 3 个内部并行算子与 5 个对象数组算子 |
| `scripts/verify_issue23_shard05.py` | 漏项检查改为 `no-missed-batching-evidence-operator`（覆盖广播 / 对象数组输入 / 控制元组→对象数组 / 1-or-N / 内部并行）；加 `_force_utf8_stdio()` |
| `tests/test_batching_shard05.py` | 新增 3 项回归：`gen_region_points` 代表模式、示例声明与 `example` 自洽、`benefit` 与 `parallel` 不矛盾 |
| `docs/runtime-acceptance/ticket-23-development.md` | 更新统计口径，追加 §8 复审修订 |
| `docs/runtime-acceptance/ticket-23-shard05-verification.{txt,json}`、`ticket-23-pytest.txt`、`ticket-23-e2e-log.txt` | 按修正后数据重新生成 |

### 4.1 关于 `gen_region_points` / `gen_region_polygon` / `gen_region_runs` 的模式判定

这三个算子的控制参数是 `-array`，但**输出是单个 `region`**（不是
`region(-array)`）：元组描述的是**同一个区域**的像素/顶点/行程，给不出「一次建 N 个
区域」的语义。因此登记为 `intra_operator_parallel` 并在 `limits` 明确写出
「控制元组表达的是单个区域，不能借此一次生成 N 个区域」。

这与既有分片对 `connection` 的判定一致（单对象进、多对象出、内部并行 →
`intra_operator_parallel`），避免 Agent 误以为可以批量建区域。

## 5. 反向验证（证明检查机制真实有效）

只让新检查「变绿」不足以证明它有效。复审对每一条判定路径做了**移除后必须 FAIL** 的
反向验证：

| 移除的条目 | 预期触发的判定 | 实测结果 |
| --- | --- | --- |
| `get_circle_pose` | `object-array-input + one-or-n` | FAIL，如预期 |
| `gen_region_line`、`gen_region_hline` | `ctl-array-to-object-array` | FAIL，如预期 |
| `gen_region_runs`、`find_shape_model` | `parallel:internal_data_level` | FAIL，如预期 |
| `get_calib_data` 改回「无示例」+ 保留 example | 数据契约测试 | FAIL，如预期 |
| `find_component_model` 改回「已按数据并行」+ `not_parallelized` | 并行矛盾测试 | FAIL，如预期 |

验证后所有数据已从备份恢复，最终 `shard-05.jsonl` 的 sha256 为
`9379d13fdee15e1123b5e4b94df6a779307be4b9190bce83a012c2cde4e01a80`。

## 6. 修正后复验

```text
[INFO] HALCON 版本 = 24.11.1.0
[PASS] records-pass-shared-contract — records=96
[PASS] no-duplicate-operator — unique=96
[PASS] no-out-of-shard-registration
[PASS] no-per-operator-status-field
[PASS] controlled-vocabularies — bad=[]
[PASS] parallel-matches-official-execution-info — checked=96
[PASS] examples-exist-on-official-pages — examples=29
[PASS] examples-come-from-hdevelop-sections
[PASS] no-missed-batching-evidence-operator — uncovered=103

[INFO] 本片有效算子 199 个；已逐个查阅 199 个；登记知识记录 96 条；覆盖率 48.2%
[INFO] shard-05.jsonl sha256 = 9379d13fdee15e1123b5e4b94df6a779307be4b9190bce83a012c2cde4e01a80
[INFO] manifest sha256       = 4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60
[PASS] issue-23-shard05-verification
```

- 静态检查：`ruff` All checks passed；`mypy` 45 source files，no issues
- 测试：`149 passed`（原 146 + 新增 3 项回归）
- 端到端：`issue-18-e2e` 13 项全 PASS，`records=99`、`unmatched=0`、`tools=7`

## 7. 逐条 AC 复核

| AC | 修正前 | 修正后 | 依据 |
| --- | --- | --- | --- |
| 逐算子查阅官方帮助，核对广播、数量、输出对应、限制与内部并行 | 未通过（D2/D4） | 通过 | `no-missed-batching-evidence-operator` 未覆盖项为空，并经反向验证 |
| 有官方依据才输出，注明版本与章节，不设逐算子状态字段 | 通过 | 通过 | 96 条全部 `24.11` + `source_url`/`source_section`；无状态字段 |
| 仅在找到官方 HDevelop Example 时附调用及出处 | 未通过（D1） | 通过 | 29 条 example 均在官方 HDevelop 章节，连续片段严格比对通过 |
| 分片数据与 #18 契约兼容、无重复、统计与指纹 | 通过 | 通过 | 共享 `parse_record`；无越片/重复 |
| JSONL→SQLite→真实 MCP 端到端演示 | 通过 | 通过 | 13 项 e2e 全 PASS |
| 单一工作窗口完成，未查阅项报 UNVERIFIED | 通过 | 通过 | 199 个全部查阅 |

## 8. 边界与未验证事项（UNVERIFIED）

- **103 个未登记算子只做了「无依据」判定**：依据是官方页面无
  `Parameter Broadcasting`、无对象数组输入、无控制元组→对象数组关系、无内部并行
  声明。这不是「官方声明不支持批处理」。
- **`scripts/check.sh` 未运行**：复审工作树无 `.venv`/`uv` 锁同步环境，用
  ruff + mypy + pytest 三条等价检查代替，`check.sh` 结论 **UNVERIFIED**。
- **`.cache/pytest-basetemp` 父目录缺失**导致的首轮 122 个 error 属环境准备问题，
  补建后全绿；这不构成对 #23 的验证，**UNVERIFIED**。
- **复核链**：本报告的修正由 Reviewer 自查完成，按
  `docs/agents/orchestration.md` 要求还需独立 subagent 复核修正 diff 后才能判定
  `review_passed`；复核结论见 §9。

## 9. 独立 subagent 复核（第一轮：review_failed）

按 `docs/agents/orchestration.md` 要求，派生了**独立 subagent**（与修复者无共享
上下文）复核上述修正 diff。该 subagent 的结论是 **`review_failed`**，指出修复者
在修正过程中引入/遗留了 6 个问题，其中 2 个是高严重级：

**高 1｜修复者重犯了自己诊断出的 D1 缺陷。**
本报告 §4 新补登的 `gen_binocular_proj_rectification` 记录，`limits` 写「官方页面
没有 HDevelop 示例」，但该页面 `sec_example_all` → `Example (HDevelop)` 的 `<pre>`
块中确有真实调用。复核者给出的原文：

```
gen_binocular_proj_rectification (Map1, Map2, FMatrix, [], Width1, \
                                  Height1, Width2, Height2, 1, \
                                  'bilinear_map', CovFMatRect, H1, H2)
```

修复者新增的 `test_shard05_does_not_claim_hdevelop_example_when_page_has_none`
只校验数据自洽（声称无示例时不得有 `example` 字段），对「页面其实有示例」无检测力。
**复审者亲自核对该页面后确认属实。**

**高 2｜核验脚本仍有系统性盲区。**
复核者实测确认两条漏检路径，并给出「移除已登记记录后仍 PASS」的反向证据：

- `(multichannel-)image(-array)` 形态无法匹配（当时正则用 `[^)]` 在
  `(multichannel-)` 的右括号处截断）；
- `(output_control)` 不在匹配范围内，导致 `get_bar_code_param_specific`、
  `get_bead_inspection_param` 等本片漏项被判为无依据。

**中 3｜`mode` 与 `parallel` 残留冲突。** 修复者只改了 `benefit` 文本，三条记录的
`mode` 仍是 `intra_operator_parallel`，而 `batching.py:44` 对该 mode 的定义是
「输入不批量，仅算子内部自动并行」，与 `parallel=not_parallelized` 冲突。

**中 4｜`gen_binocular_proj_rectification` 的 mode 依据不足。** 只有 `Map1`/`Map2`
两个固定输出，给不出 N 对 N 语义。

**低 5–7｜** `gen_region_hline` 引文非逐字连续；`gen_region_points` 的
「坐标为整数像素坐标」措辞偏窄（官方类型为 `(integer / real)`）；`tmp/` 遗留
修复者一次性脚本未清理。

## 10. 第二轮修复（处置复核发现）

| 编号 | 复核发现 | 处置 |
| --- | --- | --- |
| 高 1 | 新补登记录重犯 D1 | 补登官方 `example` + `example_source`，`source_section` 改指 `Example (HDevelop)`，改写 `limits` |
| 高 2 | `(multichannel-)image-array` 漏检 | 规则改为按 `(kind)` 到 `→` 之间的短类型串判定，覆盖 `(multichannel-)` 前缀 |
| 高 2 | `(output_control)` 漏检 | 输出侧同时匹配 `output_object` 与 `output_control` |
| 中 3 | `mode`/`parallel` 残留冲突 | 三条记录 `mode` 改为 `control_tuple`（与 `find_data_code_2d` 用控制参数表达批量同构） |
| 中 4 | `gen_binocular_proj_rectification` 依据不足 | 保留 `iconic_object_array`，理由改为「一次调用产出左右两个校正映射图」，并在 `limits` 说明 |
| 低 5 | 引文非逐字 | 改为分述 `Regions == Distance`、`Orientation == Distance`，不再合并成不存在的连续原文 |
| 低 6 | 措辞偏窄 | `gen_region_points` 与 `gen_region_polygon` 的记录改述为整数像素坐标须取整，避免暗示只接受 integer 类型 |
| 低 7 | 临时脚本遗留 | 清理 `tmp/` 下全部一次性脚本 |

同时按复核者给出的线索补登记 6 个真实漏项：
`gen_dl_model_heatmap`、`gen_contour_nurbs_xld`、`gen_nurbs_interp`、`filter_kalman`、
`get_bar_code_param_specific`、`get_bead_inspection_param`。

### 10.1 判定标准的最终形态

复核过程中出现过两次「规则过宽」与「规则过窄」的反复，最终收敛为三条：

1. **对象数组输入**（`input_object` 为数组）→ 批量依据，与输出形态无关
   （`gen_cube_map_mosaic` 吃一批图像、输出固定张数 cube map 面）。
2. **控制参数数组 + 输出侧数组** → N 组参数 → N 个结果；输出侧须同时覆盖
   `output_object` 与 `output_control`。
3. **内部并行声明** → 按官方 `Execution Information` 原文归档。

不构成批量依据、并已在脚本中**逐条写明理由**的豁免项：

| 算子 | 豁免理由 |
| --- | --- |
| `gen_plane_object_model_3d` | 参数标 `(-array)`，输出是**单个** `object_model_3d`，描述段只说生成一个平面 |
| `gen_cylinder_object_model_3d` | 同上；对照 `gen_box_object_model_3d` 有 *Parameter Broadcasting* 章节 |
| `get_aop_info` | 数组仅是 3 级层级索引，官方无多结果语义；`tuple` 字样出现在 `split_tuple` 枚举值中 |
| `gen_region_polygon_filled` | `polygon.y/x-array` 描述**单个**多边形的顶点，输出是单个 region |

> 出题背景：`gen_region_points` / `gen_region_polygon` / `gen_region_runs` 原被首轮
> 归为 `iconic_object_array` 是复审者引入的错误，第二轮已纠正为
> `intra_operator_parallel`，并在 `limits` 明确「控制元组表达的是单个区域，不能借此
> 一次生成 N 个区域」。

## 11. 第二轮反向验证（当前规则）

复核者指出「全绿」不等于机制有效，因此对 20 个代表性已登记算子逐个**移除后**
重跑核验，要求必须 FAIL：

```text
未检出 = 0 / 20
```

覆盖类型：对象数组输入（`gen_bundle_adjusted_mosaic`、`gen_cube_map_mosaic`、
`gen_projective_mosaic`、`gen_spherical_mosaic`、`gen_principal_comp_trans`）、
控制元组→数组（`get_bar_code_param`、`get_calib_data`、`get_data_code_2d_results`、
`get_bead_inspection_param`、`gen_region_line`）、
1:N 数量关系（`gen_region_hline`、`get_circle_pose`）、
内部并行（`gen_region_points`、`gen_region_runs`、`find_shape_model`、
`gen_gauss_pyramid`）、
以及补登项（`gen_dl_model_heatmap`、`gen_nurbs_interp`、`filter_kalman`、
`find_component_model`）。

豁免名单的有效性另行隔离测试：把 `if name in NON_BATCHING_BY_DESIGN` 短路为
`False` 后，`gen_cylinder_object_model_3d`、`get_aop_info` 立刻被判 FAIL，
证明豁免是精确生效的、不是形式代码。

## 12. 第二轮复验结果（当前值）

```text
[PASS] records-pass-shared-contract — records=102
[PASS] no-duplicate-operator — unique=102
[PASS] no-out-of-shard-registration
[PASS] no-per-operator-status-field
[PASS] controlled-vocabularies — bad=[]
[PASS] parallel-matches-official-execution-info — checked=102
[PASS] examples-exist-on-official-pages — examples=31
[PASS] examples-come-from-hdevelop-sections
[PASS] no-missed-batching-evidence-operator — uncovered=97

[INFO] 本片有效算子 199 个；已逐个查阅 199 个；登记知识记录 102 条；覆盖率 51.3%
[INFO] shard-05.jsonl sha256 = a2ff6a45fede281affc945965d0f7c61476a1806a3ff7db411895011d83576aa
[INFO] manifest sha256       = 4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60
[PASS] issue-23-shard05-verification
```

- 静态检查：`ruff` All checks passed（修掉一处 `B023` 闭包捕获）；`mypy` 45 files，no issues
- 测试：`149 passed in 32.61s`
- 端到端：`issue-18-e2e` 13 项全 PASS（`records=105`、`unmatched=0`、`tools=7`）
- 分片 mode 分布：`iconic_object_array 43`、`control_tuple 27`、
  `intra_operator_parallel 19`、`control_tuple_broadcast 13`；31 条有官方案例

## 13. 第二轮独立 subagent 复核：再次 `review_failed`

第二轮修复后再次派生子 agent复核。结论仍是 **`review_failed`**，指出 3 个放行阻塞项：

**阻塞 1｜`gen_binocular_proj_rectification` 的 `mode` 与官方签名不符。**
官方签名为 `gen_binocular_proj_rectification( : Map1, Map2 : FMatrix, CovFMat, Width1,
Height1, Width2, Height2, SubSampling, Mapping : CovFMatRect, H1, H2)`：**输入全是
控制参数，没有对象数组输入**。按 `batching.py:43` 对 `iconic_object_array` 的定义
（「图标对象数组**输入**」），该归类不成立。修复者此前只改写了理由文本，没有改
`mode`——第一轮的问题 4 并未真正修复。**复审者核实：属实。**

**阻塞 2｜`gen_contour_nurbs_xld` 登记为 `control_tuple` 但无批量语义。**
官方原文 *generates **an** XLD Contour that approximates **a** NURBS curve*、
*a control polygon (via Rows and Cols)*。Rows/Cols/Weights 是**同一条曲线**的控制
多边形与权值，输出是**单个** `xld_cont`。复核者用「移除后核验仍 PASS」证明脚本
本身也不认为它是批量依据。**复审者核实：属实。**

**阻塞 3｜`gen_nurbs_interp`、`filter_kalman` 同类误标。**
官方原文分别为 *control data ... of **a** NURBS curve that interpolates the input
points* 与 *estimate of the current state ... of **a** linear system*。两者都是
「单个对象的分量向量」，被 `ctl-array-to-array-output` / `cardinality` 规则误判为
批量。复核者特别指出影响被放大：`batching.py:84-90` 的 compact 投影**只输出
mode/benefit/example，不含 limits**，Agent 看到 `mode=control_tuple` 却看不到这些
记录自己写的「不是 N 个独立任务」限定。**复审者核实：属实。**

复核者同时确认：第一轮的 3 个高严重问题（示例缺失、`(multichannel-)image(-array)`
漏检、`(output_control)` 漏检）**已真正修复**，核验脚本检测能力有实质提升。

复核者另指出两条**规则漏检**（并非数据缺陷，是检测盲区）：
`gen_random_regions`（官方 *NumRegions determines how many regions are created*）与
`get_component_relations`（官方 *returns the relations between the reference
component and all other components*）都真实批量，但输入全为标量，旧规则无感。

复核者还指出报告两处陈述不实：§10 声称已清理 `tmp/` 全部脚本（实际仍有遗留）、
§10 称 6 条都是「真实漏项」（其中 `gen_contour_nurbs_xld` 在脚本规则下 reasons=NONE）。

## 14. 第三轮修复

| 复核发现 | 处置 |
| --- | --- |
| 阻塞 1 | `gen_binocular_proj_rectification` 的 `mode` 改为 `control_tuple`，`input_rule`/`output_rule`/`limits` 改写为「固定两幅映射图，不是 N 对 N」 |
| 阻塞 2 | 删除 `gen_contour_nurbs_xld` 记录 |
| 阻塞 3 | 删除 `gen_nurbs_interp`、`filter_kalman` 记录 |
| 规则漏检 1 | 新增第四类判定 `count-from-description`：输出为数组且描述段出现「结果个数由参数决定 / 返回全部其余对象」措辞 |
| 规则漏检 2 | 上述两条随之被检出，登记状态保持不变（`gen_random_regions`、`get_component_relations` 原本已登记，现由新规则保护） |
| 陈述不实 | `tmp/` 下本轮全部一次性脚本已删除；报告改为如实描述各轮结论 |

被删除的 3 个算子不再出现在 `shard-05.jsonl`，同时写入
`NON_BATCHING_BY_DESIGN` 豁免名单并逐条写明「单对象向量」理由，防止后续规则
把它们再判为漏项。

### 14.1 第三轮反向验证

19 个代表算子逐个移除后重跑核验，**未检出 = 0 / 19**，覆盖：

- 新第四类：`gen_random_regions`、`get_component_relations`
- 对象数组输入：`gen_bundle_adjusted_mosaic`、`gen_cube_map_mosaic`
- 控制元组→数组：`get_bar_code_param`、`get_calib_data`、`get_bead_inspection_param`、
  `get_bar_code_param_specific`、`gen_region_line`
- 1:N：`gen_region_hline`、`get_circle_pose`
- 内部并行：`gen_region_points`、`gen_region_runs`、`find_shape_model`、`gen_gauss_pyramid`
- 补登项：`gen_dl_model_heatmap`、`find_component_model`、`find_calib_descriptor_model`
- 本轮改判：`gen_binocular_proj_rectification`

豁免名单隔离测试：短路 `if name in NON_BATCHING_BY_DESIGN` 后，
`filter_kalman`、`gen_nurbs_interp`、`gen_cylinder_object_model_3d`、`get_aop_info`
立刻判 FAIL，证明豁免精确生效。

### 14.2 第三轮复验结果（当前值）

```text
[PASS] records-pass-shared-contract — records=99
[PASS] no-duplicate-operator — unique=99
[PASS] no-out-of-shard-registration
[PASS] no-per-operator-status-field
[PASS] controlled-vocabularies — bad=[]
[PASS] parallel-matches-official-execution-info — checked=99
[PASS] examples-exist-on-official-pages — examples=30
[PASS] examples-come-from-hdevelop-sections
[PASS] no-missed-batching-evidence-operator — uncovered=100

[INFO] 本片有效算子 199 个；已逐个查阅 199 个；登记知识记录 99 条；覆盖率 49.7%
[INFO] 全仓策编记录 102 条；mode 分布 = {'iconic_object_array': 44, 'intra_operator_parallel': 20, 'control_tuple': 25, 'control_tuple_broadcast': 13}
[INFO] shard-05.jsonl sha256 = 4732781d357b4ca227f7eab7ca4ff477a2165f37f1fca744ddf3b9d68a62deee
[INFO] manifest sha256       = 4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60
[PASS] issue-23-shard05-verification
```

- 静态检查：`ruff` All checks passed；`mypy` 45 files，no issues
- 测试：`150 passed in 32.85s`（含新增 `test_shard05_does_not_register_single_object_vector_as_batch`）
- 端到端：`issue-18-e2e` 13 项全 PASS（`records=102`、`unmatched=0`、`tools=7`）
- 分片 mode 分布：`iconic_object_array 42`、`control_tuple 25`、
  `intra_operator_parallel 19`、`control_tuple_broadcast 13`；30 条有官方案例

## 15. 第三轮独立 subagent 复核：`review_passed`

第三轮复核的结论为 **`review_passed`，无阻塞项**。要点：

**第二轮 3 个阻塞项均已真正修复：**

1. `gen_binocular_proj_rectification` 现为 `mode=control_tuple`，`input_rule` 如实写
   「没有对象数组输入」，`output_rule` 写「Map1/Map2 固定左右各一幅」，`limits`
   写「不是 N 对 N 批量」，未夸大批量能力。
2. `gen_contour_nurbs_xld` / `gen_nurbs_interp` / `filter_kalman` 已删除，
   且全仓 102 条记录中均不含这三个算子。
3. 新 `count-from-description` 规则生效：移除 `gen_random_regions` 后脚本明确
   FAIL（`missed=['gen_random_regions(count-from-description)']`），
   `get_component_relations` 同理；测试后文件 sha256 精确回到
   `4732781d...`。

**7 项豁免逐条判定：全部合理。** 复核者特别确认：把已删除的三条留在豁免名单
是**必要**的——若移除，它们会被旧规则误判为漏项而让脚本假 FAIL；豁免名单每条
都带官方原文依据，不会让人误以为它们不该被检测。

**全量 `reasons=NONE` 扫描：0 条。** 即不存在「登记了但脚本不认为有依据」的记录。

**反向验证：UNDETECTED = 0 / 21**（18 个随机 + 4 个代表，含本轮改判项）。

**数据完整性与越界：干净。** 99 条唯一、字段齐全、无 null/空串、example 与
source 成对、URL 一致、benefit 无加速承诺、无跨片重复、全部在 `shards[4]` 内、
`source_section` token 真实存在于官方页面；`git diff --stat` 仅 8 个允许文件。

**独立复跑：** verify 脚本全 PASS（records=99、uncovered=100、49.7%）；pytest
36 passed；ruff All checks passed；mypy 45 files no issues。复核者另跑全量 pytest
为 1058 passed / 10 failed / 10 skipped，10 个失败全部是 `test_check_gate`（缺 uv）、
`test_lock_sync`（venv 未同步）、`test_pytest_isolation`（子进程找不到 python）
这类本机环境问题，与本票改动无关。

## 16. 遗留非阻塞建议（不影响放行）

复核者提出三条后续改进，本轮**未实施**（超出 Issue #23 数据层范围）：

1. `gen_cylinder_object_model_3d` 的豁免理由写「输出是单个 `object_model_3d`」，
   而官方参数表是 `object_model_3d(-array)`。真正依据是页面**没有**
   *Parameter Broadcasting* 章节（对照 `gen_box_object_model_3d` /
   `gen_sphere_object_model_3d` 都有）。建议改述理由。
2. `gen_region_line` / `gen_region_hline` / `gen_random_regions` 的
   `mode=iconic_object_array` 与词表注释「图标对象数组**输入**」字面有张力
   （它们的输入对象为空，由控制参数驱动输出数组）。三条记录的 `input_rule`
   都如实说明且已由测试锁定，Agent 不会误解；建议后续在
   `src/halcon_mcp/knowledge/batching.py` 的 `MODES` 注释补一句
   「含控制元组驱动多对象输出」。
3. `gen_gauss_pyramid` 省略 `parallel` 字段（官方仅 channel level，不在三档词表内）
   属诚实处理，不构成矛盾。

> 第 2 条涉及 `src/`，本票约束「不得改动解析/校验器」，因此仅作建议记录。

## 17. 最终结论

**`review_passed`**（第三轮独立复核判定，无阻塞项）。

放行依据：Issue #23 六条 AC 全部满足；数据 99 条全部有官方文字依据且可逐条追溯；
核验脚本对四类依据（对象数组输入、控制元组→数组、1:N 数量关系、描述段数量语义）
与内部并行声明均有检测力，并经 21 项移除式反向验证；150 项测试与 13 项端到端全通过。

**仍属 UNVERIFIED 的项**（见 §8）：`scripts/check.sh` 未运行（无 `.venv`/`uv` 锁
同步环境）；103 → 100 个未登记算子只做了「无依据」判定，不等于官方声明不支持
批处理；冻结发行包内 `knowledge/batching` 读取路径未实测。