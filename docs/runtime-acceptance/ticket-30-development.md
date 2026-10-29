# Issue #30 开发报告：批处理知识分片 12/12

- 日期：2026-10-29（+08:00）
- Issue：[#30 HALCON 批处理知识研究 12/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/30)，父规格 #17，依赖 #18
- 分支：`LonelyHerbivore/halcon-issue17-30-developer`
- 独立 worktree：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-30-developer`
- 实施基线：`069f622`（`LonelyHerbivore/halcon-batch-first-issue17` 的 #18 集成基线）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、Issue #30 六条 AC、`AGENTS.md` 固定算子分片规则

## 1. 交付概要

只写 `knowledge/batching/shards/shard-12.jsonl` 一个数据文件，另加本票专属测试、端到端脚本与证据文档；未改产品代码、未改清单、未改通用导入器、未改 MCP 契约、未新增工具、未改动其他 11 份分片。

- **数据**：96 条策编记录，全部落在清单 `shards[11].operators` 的 198 个冻结算子名内。
- **证据**：每条都带 24.11 官方帮助页 URL 与章节指针；11 条附官方 **HDevelop** 案例，85 条无案例故整条省略 `example`。
- **测试**：`tests/test_batching_shard12.py`（14 项，聚焦本片外部行为与 #30 收录口径）。
- **端到端**：`scripts/e2e_issue30_batching.py` 走真实 HALCON 24.11 → `index update` → 已发布 SQLite → 真实 stdio 子进程，14 项全 PASS。

## 2. 研究口径（与 #25 分片的差异）

本片按 Issue #30 AC 第一条的明确要求执行：**不根据参数表的 `(-array)` 标注直接推断可批量**。因此收录判据收窄为「官方正文（Description / Attention / Result）里能读出批量或逐元素语义」，参数表标注仅作交叉印证。

记录来源分三类，逐条按官方原文书写：

1. **正文明写 1/N 广播**：如 `tuple_max2`、`tuple_mult`、`tuple_pow` 的
   「若两个元组长度相同则逐个元素成对运算；否则其中一个必须是长度 1」；
2. **正文有独立 `Parameter Broadcasting` 段**：`tuple_str_distance`；
3. **正文给出多输入的数量/顺序规则**：如 `tuple_split`/`tuple_str_first_n`/`tuple_substr` 的
   「三种长度组合各自输出多少元素」、`write_ocr_trainf` 的「每个字符区域对应 Class 中一个类名」、
   `watersheds_marker` 的「The resulting basins, one per input region in Markers」、
   `write_image` 的「Image object tuples with up to 65535 image objects」、`write_region` 的
   「Iconic object tuples with an arbitrary number of regions can be written」。

**聚合型输出单列口径**：`union1`、`union2`、`union*_contours_xld`、`union_object_model_3d` 等确实接受对象数组，但输出由整组输入共同决定，写不出输入输出的逐项对应。这类记录一律在 `output_rule` 里如实写「不按输入逐项对应」，不冒充逐项映射。

**刻意不收录的 102 个算子**（见 §6），其中与本片主体最相关的是：

- **`vector_to_*` 点对应族（11 个）**：`vector_to_hom_mat2d`、`vector_to_rigid`、`vector_to_similarity`、
  `vector_to_aniso`、`vector_to_proj_hom_mat2d`、`vector_to_hom_mat3d`、`vector_to_essential_matrix`、
  `vector_to_fundamental_matrix`、`vector_to_fundamental_matrix_distortion`、`vector_to_rel_pose`、
  `vector_to_proj_hom_mat2d_distortion` —— 输入确为点数组，但输出是全部点共同估计出的**单个变换矩阵/位姿**，
  无法写出逐项对应，属聚合口径，按本片判据不登记；
- **`zoom_image_factor` / `zoom_image_size` / `zoom_region` / `var_threshold` / `zero_crossing` /
  `vector_field_length` / `vector_field_to_real` / `unwarp_image_vector_field`**：正文只描述单对象处理，
  批量可传性只有参数表 `-array` 标注，不足以为据；
- **`write_string` / `write_serial` / `write_tuple` / `write_contour_xld_*` / `write_polygon_xld_*` /
  `write_aop_knowledge` / `write_message` / `write_dict` / `write_object_model_3d`**：
  正文未声明多对象或一次传多个参数名，`-array` 标注不足以支撑批量结论
  （`write_image_metadata` 不属此类：官方正文写明 TagName/TagValue「can be single values or
  tuples of values」，故已收录）；
- **`update_kalman`、`watersheds_threshold`、`volume_object_model_3d_relative_to_plane` 等**：同上。

批量输入与算子内部并行分列 `mode` / `parallel` 两个字段，互不顶替，也不据此宣称加速。`benefit` 字段统一只写「不必逐项调用」「省掉外层循环」，不出现任何具体加速承诺（有测试断言）。

**案例口径**：只有页面 `Example (HDevelop)` 段（`sec_example_hdevelop` 或 `sec_example_all` 且标题确为
`Example (HDevelop)`）里出现、并与记录原文逐字匹配的调用才写 `example`。本片 11 条案例由
`test_examples_come_from_the_official_hdevelop_section` 逐条回读真实帮助页校验。`watersheds`、`wiener_filter`
等页面虽有示例段，但内容为 C/C++ 或未直接演示批量调用，故未收录。

## 3. 分片统计与指纹

| 项目 | 值 |
| --- | --- |
| 清单冻结本片有效算子数 | 198（`shards[11].operators`） |
| 已实际查阅官方帮助页数 | 198（`missing html: []`，无缺页） |
| 策编记录数 | 96 |
| 有官方案例 / 无官方案例 | 11 / 85 |
| 无策编记录的算子 | 102（见 §6） |
| `mode` 分布 | `control_tuple` 63、`iconic_object_array` 19、`control_tuple_broadcast` 14 |
| `parallel` 分布 | `not_parallelized` 90、`internal_data_level` 5、`tuple_level` 1 |
| `shard-12.jsonl` SHA-256 | `c41df1277464fb66212804130c218f85f77b7d080aa605b85a154217644970ed` |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |

清单自洽校验（`scripts/build_batching_manifest.py --check-only` 与 `--halcon-root … --check`）全 PASS，
`manifest-matches-install` 2387 == 2387（`ticket-30-manifest-check.txt`）。

11 条官方案例清单：`tuple_regexp_match`、`tuple_regexp_replace`、`tuple_regexp_select`、`tuple_regexp_test`、
`tuple_repeat`、`tuple_repeat_elem`、`tuple_string`、`tuple_uniq`、`uncalibrated_photometric_stereo`、
`union1`、`write_region`。

## 4. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 分片清单所列每个算子都已逐项核对官方资料，判断输入/输出对象数、控制元组、广播、输出对齐、并行化及限制；不根据 (-array) 等文字直接猜测可批量 | **PASS** | 198/198 个算子逐个解析真实官方 HTML（`missing html: []`）；`test_batch_evidence_comes_from_prose_not_array_annotation` 对 96 条记录逐条回读官方 Description，断言正文必须有批量或逐元素措辞，否则 FAIL；据此剔除 102 个仅靠 `-array` 标注的算子 |
| 仅收录官方文字可证的批量事实与简短收益、版本和具体章节；无相关事实不写 batching，也不设置 status/review_status/unknown 等逐算子状态 | **PASS** | 96 条全部带 `source_url` + `source_section` + `halcon_version=24.11`；`test_shard_12_has_no_placeholder_status_fields` 断言不存在 status/review_status/verified/unsupported/unknown；`test_every_record_cites_official_section_and_version` 断言章节指针非空 |
| 官方 HDevelop Example 或独立 .hdev/.hdvp 存在才收录具体案例和来源；没有就不写；单对象示例不得错称批量示例，不能复制官方手册全文 | **PASS** | 11 条 `example` 经 `test_examples_come_from_the_official_hdevelop_section` 逐字回读官方 `Example (HDevelop)` 段校验（含标题判定）；85 条无案例的记录整条省略 `example`，`test_records_without_official_example_omit_the_field` 断言不出现 null/空串；单行限制由 `parse_record` 强制 |
| 提交本分片独立数据、研究输入清单指纹、分片总数/已查阅数/知识记录数等汇总证据；与其他 11 份不重叠。未查阅项必须报告 UNVERIFIED | **PASS（附 UNVERIFIED 边界）** | 96 条全部通过 `parse_record` 字段契约与清单归属校验（跨片登记会构建失败）；本报告 §3 给出 198 / 198 / 96 与两个 SHA-256；§6 列出 102 个无记录算子；判定口径的人工复核见 §5 记为 UNVERIFIED |
| 用索引发布及真实 get_operator 的 compact/full 查询，证明本分片至少若干代表算子条目可用，兼容旧签名、来源及不支持案例缺失省略语义 | **PASS** | `scripts/e2e_issue30_batching.py` 14 项全 PASS（`ticket-30-e2e.txt`）：`batching=532 records=532 unmatched=[] operators=2387`、`tools=7`、compact 带案例、full 带 `Parameter Broadcasting` 证据、无案例条目省略 example、`write_matrix` 无 batching 且签名照常、聚合型 `union1` 明确写不逐项对应、batch 顺序保留 |
| 工单规模限制为一个新 Claude Code 上下文；大规模资料只读必要官方章节 | **PASS** | 本票全程在同一 Worker 会话内完成；官方页面按 Description/Attention/Result/Example 段结构化抽取，未把整页 HTML 装入上下文；并发规则由协调者统一控制，本票未自行开启跨票工作 |

## 5. 未验证与边界（UNVERIFIED）

1. **收录/不收录判定的人工复核**：96 条收录与 102 条不收录的划分由本 Worker 单人依据官方原文做出，
   尚无独立 Reviewer 逐条复核 → UNVERIFIED（待 #17 双角色门禁的 Reviewer 确认）。
2. **正文级证据与类型标注的边界**：`tuple_*` 一元数学族（`tuple_log`、`tuple_sin`、`tuple_neg` 等）
   官方正文写的是「对输入元组 T 求值」，参数表输出标为 `-array`。这类记录我按「官方正文整体处理元组」
   收录，但**未逐字声明输出元素个数与输入元素个数的等式**，`output_rule` 已如实写为「官方只说明结果为元组」。
   这条边界属研究判断 → UNVERIFIED。
3. **未做 Runtime 实测**：按 #30 编排限制，逐算子知识研究不要求 HALCON Runtime 实测，本票未执行任何算子，
   也未做耗时基准 → 性能相关结论一律不宣称。
4. **HALCON 24.11 之外的版本**：未覆盖（规格 Out of Scope）。
5. **`-array` 标注在 input_rule 中的措辞冗余（表述可改进，非事实错误）**：22 条一元数学/转换类记录
   （`tuple_log`、`tuple_sgn`、`tuple_strlen`、`tuple_number` 等）的 `input_rule` 写成
   「官方正文把该参数整体称为输入元组……参数表标注为 -array」。这些算子的批量依据实际来自官方正文
   「computes … of the input tuple」「every string within the input tuple」「into a tuple of …」等整体处理措辞，
   参数表标注只是冗余佐证。该措辞容易被误读为「凭 `-array` 推断可批量」，与 #30 AC 第一条的口径表述不符；
   记录本身的事实结论不受影响，故按表述问题记录，不据此改数据。

## 6. 无策编记录的 102 个算子

全部**不表示**算子不支持批处理，只是本片未找到符合 §2 判据的官方正文依据。完整名单可用清单与分片差集复现：

```sh
python - <<'PY'
import json
from pathlib import Path
m = json.loads(Path('knowledge/batching/halcon-24.11.manifest.json').read_text(encoding='utf-8'))
owned = [s for s in m['shards'] if s['id'] == 'shard-12'][0]['operators']
done = {json.loads(l)['operator'] for l in
        Path('knowledge/batching/shards/shard-12.jsonl').read_text(encoding='utf-8').splitlines()
        if l.strip().startswith('{')}
print(len([o for o in owned if o not in done]))
PY
```

按成因分组：

- **A 类：输出是整组输入聚合结果，写不出逐项对应（11 个）**——
  `vector_to_aniso`、`vector_to_essential_matrix`、`vector_to_fundamental_matrix`、
  `vector_to_fundamental_matrix_distortion`、`vector_to_hom_mat2d`、`vector_to_hom_mat3d`、
  `vector_to_proj_hom_mat2d`、`vector_to_proj_hom_mat2d_distortion`、`vector_to_rel_pose`、
  `vector_to_rigid`、`vector_to_similarity`；
- **B 类：正文只描述单对象/单次行为，批量可传性仅有参数表 `-array` 标注（15 个）**——
  `zoom_image_factor`、`zoom_image_size`、`zoom_region`、`var_threshold`、`zero_crossing`、
  `vector_field_length`、`vector_field_to_real`、`unwarp_image_vector_field`、`watersheds_threshold`、
  `update_kalman`、`volume_object_model_3d_relative_to_plane`、`tuple_rand`、`write_string`、
  `write_serial`、`write_tuple`；
- **C 类：`write_*` 家族中正文未声明可写多个对象或一次传多个参数名（57 个）**——
  全部 `write_*_model`、`write_class_*`、`write_samples_*`、`write_ocr_class_*`、`write_calib_data`、
  `write_cam_par`、`write_camera_setup_model`、`write_pose`、`write_matrix`、`write_measure`、
  `write_region`（已收录）之外的 `write_contour_xld_arc_info`/`write_contour_xld_dxf`/
  `write_polygon_xld_arc_info`/`write_polygon_xld_dxf`、`write_aop_knowledge`、`write_message`、
  `write_dict`、`write_object_model_3d`、`write_lut`、`write_funct_1d` 等；
- **D 类：非批量语义算子（19 个）**——`unlock_mutex`、`wait_barrier`、`wait_condition`、`wait_event`、
  `wait_seconds`、`until`、`while`、`unproject_coordinates`、`update_bg_esti`、`update_window_pose`、
  `vector_angle_to_rigid`、`vector_field_to_hom_mat2d`、`xyz_to_object_model_3d`、`x_range_funct_1d`、
  `y_range_funct_1d`、`zero_crossings_funct_1d`、`zero_crossing_sub_pix`、`wiener_filter`、`wiener_filter_ni`。

## 7. 证据清单

| 文件 | 内容 |
| --- | --- |
| `knowledge/batching/shards/shard-12.jsonl` | 本片 96 条策编记录（唯一数据改动） |
| `tests/test_batching_shard12.py` | 14 项聚焦测试（归属、字段契约、收录口径、案例出处、compact/full、batch 顺序） |
| `scripts/e2e_issue30_batching.py` | 真实 HALCON → SQLite → stdio 端到端核对脚本 |
| `docs/runtime-acceptance/ticket-30-e2e.txt` | 端到端 14 项 PASS 原始输出 |
| `docs/runtime-acceptance/ticket-30-pytest-focused.txt` | 本片 + #18 知识测试 33 passed |
| `docs/runtime-acceptance/ticket-30-pytest.txt` | 全量 pytest 首跑原始输出（1109 passed，11 failed） |
| `docs/runtime-acceptance/ticket-30-pytest-rerun.txt` | 全量 pytest 复跑原始输出（1110 passed，10 failed，与基线完全一致） |
| `docs/runtime-acceptance/ticket-30-baseline-failures.txt` | 未改动基线 worktree（`069f622`）上的同一批 10 项失败复现 |
| `docs/runtime-acceptance/ticket-30-manifest-check.txt` | 清单 `--check-only` 与 `--check` 全 PASS |
| `docs/runtime-acceptance/ticket-30-static.txt` | `ruff check src tests scripts packaging` 与 `mypy` 全通过 |

### 全量 pytest 的失败说明

复跑结果 `10 failed, 1110 passed, 10 skipped`，失败的 10 项与**未做任何改动的基线 worktree
`069f622`**（`ticket-30-baseline-failures.txt`，`10 failed, 1096 passed`）逐项一致：
`tests/test_check_gate.py`（5）、`tests/test_lock_sync.py`（1）、`tests/test_pytest_isolation.py`（4），
原因是本机缺少可离线同步的 `uv` 依赖缓存与 `.venv` 状态，与本票数据改动无关。

首跑（`ticket-30-pytest.txt`）额外出现 1 项 `tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`
失败，单独执行该用例即通过，复跑也不再出现，属既有抖动，不计入本票引入的失败。

## 8. 结论

本票按 #18 冻结清单完成 shard-12 全部 198 个有效算子的官方文档查阅，产出 96 条可追溯的策编批处理知识，
未改动产品代码、导入器、MCP 契约与其他分片。除「收录判定口径需独立 Reviewer 复核」「正文级证据与类型标注的
边界」「未做 Runtime 实测」三项记为 UNVERIFIED 外，六条 AC 均 PASS。
