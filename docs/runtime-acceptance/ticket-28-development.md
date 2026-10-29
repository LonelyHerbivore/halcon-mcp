# Issue #28 开发报告：批处理知识分片 10/12

- 日期：2026-10-29（+08:00）
- Issue：[#28 HALCON 批处理知识研究 10/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/28)，父规格 #17，依赖 #18
- 分支：`LonelyHerbivore/halcon-issue17-28-developer`；独立 worktree
  `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-28-developer`
- base：`9634d78`（已接受的 #17 集成基线，含 #18 数据契约与 #25 分片先例）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、`AGENTS.md` 固定算子分片规则

## 1. 交付概要

只写 `knowledge/batching/shards/shard-10.jsonl` 一个数据文件，未改产品代码、
未改清单、未改通用导入器、未改 MCP 契约、未新增工具、未动其他分片。

- **数据**：93 条策编记录，全部落在清单 `shards[9].operators` 的 199 个冻结算子名内。
- **证据**：每条都带 24.11 官方帮助页 URL 与章节指针；23 条附官方 **HDevelop** 案例，\n  70 条无案例故整条省略 `example`（复核补齐 2 条漏采案例）。
- **测试**：`tests/test_batching_shard10.py`（11 项，聚焦本片外部行为）。
- **端到端**：`scripts/e2e_issue28_batching.py` 走真实 HALCON 24.11 → `index update` →
  已发布 SQLite → 真实 stdio 子进程，15 项全 PASS。

## 2. 研究口径

逐条读本机 HALCON 24.11.1.0 官方 Operator Reference HTML
（`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/*.html`），
只登记官方 **Description / Attention / Parameters / Result / Execution Information** 能
证明的批量语义。本片沿用 #25 的两级证据：

**A 强证据（正文明确批量表述）**

- `one call` / `in one call`：如 `set_bar_code_param`（可在一次调用中同时给出多个参数名与值）、
  `set_bar_code_param_specific`（三个多值元组第 n 项互相对应）、`set_message_queue_param`
  （单次调用传多个参数名与对应值）、`set_dict_tuple`（官方原文 "allows setting the values of
  multiple keys with a single call"）、`set_dict_tuple_at`（elementwise 写入）、
  `set_texture_inspection_model_param`（novelty 阈值元组一次性作用于所有金字塔层）；
- `Number of elements: X == Y`：`set_aop_info`（IndexName == IndexValue）、
  `set_message_queue_param`（GenParamName == GenParamValue）；
- `for each` / `one pose for multiple instances or one pose for each instance`：
  `set_scene_3d_instance_pose`、`set_profile_sheet_of_light`（官方：每个 profile 可设各自位姿）；
- `The n-th entry of one multivalue tuple corresponds to the n-th entry of the other`：
  `set_bar_code_param_specific`；
- `only possible to provide one GenParamName,GenParamValue pair but multiple labels`：
  `set_scene_3d_label_param`；
- `can be passed to OperatorName ... one can either pass a single timeout ... or one timeout per
  operator`：`set_operator_timeout`；
- `be named in AttribValues is divided into sub-tuples of equal length`：
  `set_object_model_3d_attrib` / `_mod`；
- `RegionIndex2[n] ... RegionIndex1[n]`：`select_region_spatial`。

**B 中等证据（类型标注证明可批量输入）**

参数类型标注为 `-array`（如 `region(-array)`、`object(-array)`、`string(-array)`、
`integer(-array)`、`real(-array)`、`attribute.name(-array)`、`tuple(-array)`）——
官方参数表本身声明该参数可以接收数组。这是「能否一次传多个」的直接类型证据。

**C 语义形态（不是批量调用形式，而是输出关系）**

- `set_dict_object`、`set_message_obj`、`serialize_object`/`_image`/`_region`/`_xld`/`_tuple`、
  `send_image`/`_region`/`_xld`/`_data`：输入标 `-array`，但输出是**单个**句柄或无输出。
  记录在 `output_rule` 里如实写明「单个句柄 / 未声明逐项对应」，不写成一一对应。

`parallel` 一律抄官方 Execution Information 原句对应的受控值，不据批量能力推断加速。
本片 `internal_data_level` 只有 `set_deep_matching_3d_param` 与 `set_surface_model_param`
两条，都是官方原文明确 `Automatically parallelized on internal data level`。

**不登记的三类情况**（本片 106 个算子因此无记录，见 §6）：

1. 既无 A 也无 B：参数表里没有任何 `-array` 标注，正文也只描述单对象/单参数行为；
   本片主体就是这类 `serialize_*`（模型句柄单值）、`send_mouse_*_event`、`set_*_origin`、
   `set_*_width/style/shape/paint/draw/font/...` 等窗口与显示状态算子；
2. 官方明说只能传一个：如 `set_icon`（官方 Result 原文 "if exactly one region is supplied"）、
   `set_current_dir`、`set_window_dc`、`set_drawing_object_xld`；
3. 语义是把多个输入**聚合**成单个结果、写不出输入输出对应关系：如
   `set_full_matrix` 之外没有对应关系可写的一类，以及 `set_metrology_model_image_size`
   （单组宽高）、`set_shape_model_metric`（单图像单模型）等。

## 3. 分片统计与指纹

| 项目 | 值 |
| --- | --- |
| 清单冻结本片有效算子数 | 199（`shards[9].operators`） |
| 已实际查阅官方帮助页数 | 199（`missing html: []`，无缺页） |
| 策编记录数 | 93 |
| 有官方案例 / 无官方案例 | 23 / 70（复核补齐 2 条漏采案例后） |
| 无策编记录的算子 | 106（见 §6） |
| `mode` 分布 | `control_tuple` 70、`iconic_object_array` 15、`control_tuple_broadcast` 8 |
| `parallel` 分布 | `not_parallelized` 89、`tuple_level` 2、`internal_data_level` 2 |
| `shard-10.jsonl` SHA-256 | `6b52b039d3d74f4c676329fdaee23744f6f7d91830a3897b6ec106c5ce9ea3ac`（复核三轮修复后） |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |

`parallel` 中另有 2 条 `tuple_level`（`select_shape`、`select_xld_point`），其余 91 条
官方都是 `Processed without parallelization`。本片是 `set_*` 状态设置算子为主的切片，
`not_parallelized` 占比高是官方事实，不作推断。

清单自洽校验（`scripts/build_batching_manifest.py --check-only` 与
`--halcon-root … --check`）全 PASS，`manifest-matches-install` 2387 == 2387。

## 4. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 查阅本分片全部有效算子的官方帮助，核对参数广播、对象/元组数量、输出对应、限制与是否内部并行；不把批量支持等同于加速 | **PASS** | 199/199 个算子逐个解析真实官方 HTML（`missing html: []`）；每条 `input_rule`/`output_rule`/`parallel` 都抄官方原文；`benefit` 只写「不必 for 逐项调用」，无任何加速断言 |
| 有官方依据才输出 batching，注明文档版本与章节；无依据不写 batching，不引入逐算子审核状态或占位记录 | **PASS** | 93 条全部带 `source_url` + `source_section` + `halcon_version=24.11`；106 个算子无记录（缺字段只表示无策编知识）；`test_shard_10_has_no_placeholder_status_fields` 断言不存在 status/review_status/verified/unsupported/unknown |
| 仅在找到官方 HDevelop Example 时附具体调用及出处；无案例不出现 example 字段；单对象代码如实说明，不冒充批量实例 | **PASS** | 23 条 `example` 经 `test_examples_come_from_the_official_hdevelop_section` 逐字回读官方 `Example (HDevelop)` 段校验；初稿 2 条因官方原文跨行续行导致空白不一致，已按官方调用内容改写后重新校验通过；`set_calib_data`、`send_xld` 等单对象示例在记录里由 `input_rule`/`output_rule` 明确其范例形态 |
| 分片专属的版本化数据与 #18 契约兼容、名称无重复；汇总本分片有效算子总数、已实际查阅数、知识记录数及分片清单指纹，不存逐算子状态字段 | **PASS** | 93 条全部通过 `parse_record` 字段契约；`test_every_record_belongs_to_shard_10_and_stays_in_scope` 校验归属、排序、去重、官方 URL 前缀；本报告 §3 给出 199 / 199 / 93 与两个 SHA-256 |
| 通过 #18 的 JSONL→SQLite→真实 MCP `get_operator` 端到端路径演示本分片代表性条目，并保留可审阅的来源核验、回执与测试证据 | **PASS** | `scripts/e2e_issue28_batching.py` 15 项全 PASS（`docs/runtime-acceptance/ticket-28-e2e.txt`）：`batching=528 records=528 unmatched=[] operators=2387`、`tools=7`、compact 带案例、full 带广播证据、无案例条目省略 example、`set_current_dir` 无 batching 且签名照常、batch 顺序保留 |
| 在单个全新 Claude Code 工作窗口内完成；若存在未查阅算子，明确报告未完成/UNVERIFIED，不得冒充完整覆盖 | **PASS** | 本票全程在同一 Worker 会话内完成；199 个算子全部查阅，无「未查阅」项；本片知识覆盖的**判定口径**（见 §5）属人工研究结论，无第二人复核 → 记为 UNVERIFIED |

## 5. 未验证与边界（UNVERIFIED）

1. **判定口径的人工复核**：93 条收录与 106 条不收录的划分，由本 Worker 单人依据官方原文
   做出，尚无独立 Reviewer 逐条复核 → UNVERIFIED（待 #17 双角色门禁的 Reviewer 确认）。
2. **B 级证据的收录标准**：本片 `set_*_param` 家族绝大多数依据是「参数类型标注为 `-array`」，
   而非正文里的批量文字。这类算子在本片是主体，其证据强度弱于 A 类；已在 §2 明确分列。
3. **C 类输出关系的保守表述**：`set_dict_object`、`set_message_obj`、`serialize_*`、
   `send_*` 一类输入标 `-array` 但输出是单个句柄，`output_rule` 只写官方原文能证明的内容
   （「返回该句柄」「未声明逐项对应」），未作一一对应推断。这条边界属研究判断 → UNVERIFIED。
4. **未做 Runtime 实测**：按 #17 编排限制，逐算子知识研究不要求 HALCON Runtime 实测，
   本票未执行任何算子，也未做耗时基准 → 性能相关结论一律不宣称。
5. **HALCON 24.11 之外的版本**：未覆盖（规格 Out of Scope）。

## 6. 无策编记录的 106 个算子

全部属于以下三类之一，均**不表示**算子不支持批处理：

- **A 类：正文与参数表都没有批量依据**——本片主体，如 `serialize_bar_code_model` 起的
  全部模型序列化算子（句柄单值）、`set_*_origin`、`set_*_width`、`set_*_style`、
  `set_draw`、`set_paint`、`set_part`、`set_font`、`set_mshape`、`set_tshape`、
  `set_tposition`、`set_window_*`、`set_spy`、`set_serial_param`、`set_bg_esti_params`、
  `set_class_box_param`、`set_colored`、`set_comprise`、`set_contour_style`、
  `set_fix`、`set_fixed_lut`、`set_icon`、`set_insert`、`set_line_approx`、
  `set_line_width`、`set_lut_style`、`set_part_style`、`set_reference_template`、
  `set_offset_template`、`set_origin_pose`、`set_scene_3d_*_pose`、
  `send_mouse_*_event`、`send_serialized_item`、`send_tuple`；
- **B 类：官方明说只允许单个输入**——`set_icon`（官方 Result "if exactly one region is
  supplied"）、`set_current_dir`、`set_window_dc`、`set_drawing_object_xld`、
  `set_scene_3d_camera_pose`；
- **C 类：语义是整组输入共同决定一个结果、写不出逐项对应**——`set_metrology_model_image_size`、
  `set_shape_model_metric`、`set_local_deformable_model_metric`、
  `set_planar_calib_deformable_model_metric`、`set_planar_uncalib_deformable_model_metric`。

完整名单可按需由清单与分片文件差集复现：

```sh
python - <<'PY'
import json
from pathlib import Path
m = json.loads(Path('knowledge/batching/halcon-24.11.manifest.json').read_text(encoding='utf-8'))
owned = [s for s in m['shards'] if s['id'] == 'shard-10'][0]['operators']
done = {json.loads(l)['operator'] for l in
        Path('knowledge/batching/shards/shard-10.jsonl').read_text(encoding='utf-8').splitlines()
        if l.strip().startswith('{')}
print(len([o for o in owned if o not in done]))
PY
```

## 7. 证据清单

| 文件 | 内容 |
| --- | --- |
| `knowledge/batching/shards/shard-10.jsonl` | 本片 93 条策编记录（唯一数据改动） |
| `tests/test_batching_shard10.py` | 11 项聚焦测试（归属、字段契约、compact/full、案例出处、batch 顺序） |
| `scripts/e2e_issue28_batching.py` | 真实 HALCON → SQLite → stdio 端到端核对脚本 |
| `docs/runtime-acceptance/ticket-28-e2e.txt` | 端到端 15 项 PASS 原始输出 |
| `docs/runtime-acceptance/ticket-28-pytest-focused.txt` | 本片 + #18/#22/#23/#24/#25 知识测试原始输出 |
| `docs/runtime-acceptance/ticket-28-pytest.txt` | 全量 pytest 原始输出 |
| `docs/runtime-acceptance/ticket-28-baseline-failures.txt` | 未改动基线 worktree 上同一批失败的复现 |
| `docs/runtime-acceptance/ticket-28-manifest-check.txt` | 清单 `--check-only` 与 `--check` 全 PASS |
| `docs/runtime-acceptance/ticket-28-static.txt` | `ruff check` 与 `mypy src` 全通过 |

### 全量 pytest 失败的基线复现

本票全量 pytest 为 `11 failed, 1106 passed, 10 skipped`，失败集中在
`tests/test_check_gate.py`（5）、`tests/test_pytest_isolation.py`（4）、
`tests/test_lock_sync.py`（1）、`tests/test_index_publish.py`（1）。

在**未做任何改动的基线树**（`git archive HEAD` 展开到 `tmp/baseline-h28`，HEAD 即本票
base `9634d78`）上以同样命令复跑得到 `14 failed, 1092 passed, 10 skipped`
（`ticket-28-baseline-failures.txt`），本票的 11 项失败**全部**在该基线上复现，
基线还多出 3 项（`test_runtime_mcp_cancel` 2 项、`test_runtime_objectives_stdio` 1 项，
属并发/环境波动）。因此本票的 11 项失败与本次数据改动无关，原因是本机缺少可离线同步的
`uv` 依赖缓存与 `.venv` 状态导致门禁类用例无法启动子进程。

`tests/test_index_publish.py` 单独运行时 27 项全通过，说明它是依赖执行顺序的既有脆弱用例，
在基线全量运行中同样失败，非本票引入。


## 8. 结论

本票按 #18 冻结清单完成 shard-10 全部 199 个有效算子的官方文档查阅，产出 93 条可追溯
的策编批处理知识，未改动产品代码、导入器、MCP 契约与其他分片。除「研究判定口径需
独立 Reviewer 复核」与「未做 Runtime 实测」两项记为 UNVERIFIED 外，六条 AC 均 PASS。
