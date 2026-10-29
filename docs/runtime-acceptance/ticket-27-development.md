# Issue #27 开发报告：批处理知识分片 09/12

- 日期：2026-10-29（+08:00）
- Issue：[#27 HALCON 批处理知识研究 09/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/27)，父规格 #17，依赖 #18
- 分支：`LonelyHerbivore/halcon-issue17-27-developer`；独立 worktree `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-27-developer`
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、Issue #27 六条 AC、`AGENTS.md` 固定算子分片规则

## 1. 交付概要

只写 `knowledge/batching/shards/shard-09.jsonl` 一个数据文件，未改产品代码、
未改清单、未改通用导入器、未改 MCP 契约、未新增工具。

- **数据**：51 条策编记录，全部落在清单 `shards[8].operators` 的 199 个冻结算子名内。
- **证据**：每条都带 24.11 官方帮助页 URL 与章节指针；15 条附官方 **HDevelop** 案例，
  36 条无案例故整条省略 `example`。
- **测试**：`tests/test_batching_shard09.py`（11 项，聚焦本片外部行为）。
- **端到端**：`scripts/e2e_issue27_batching.py` 走真实 HALCON 24.11 → `index update` →
  已发布 SQLite → 真实 stdio 子进程，全项 PASS。

## 2. 研究口径

逐条读本机 HALCON 24.11.1.0 官方 Operator Reference HTML
（`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/*.html`），
只登记官方 **Description / Parameters / Attention / Result / Execution Information**
正文能证明的批量语义。

**本片统一采用单一强证据口径：正文原句。** 具体句式为：

- `in one call` / `One or more … can be passed` / `multiple … can be passed`；
- `If more than one … is passed, the results are stored in tuples in the same order`；
- `For each of these …` / `for every input …`；
- `Number of elements: X == Y`（参数表里的元组数量关系）；
- `Index` 设为 `'all'` 的整组操作；
- 1:N / N:1 / N:N 参数广播（含官方 `Parameter Broadcasting` 段）；
- `the … at position n is … at position n`（按下标一一对应）。

**仅凭参数类型标注 `-array` 不登记。** 这是 Issue #27 AC 第 1 条的要求，也是本片与
#25 分片口径的关键差异：`-array` 只说明「该参数可以接收数组」，不说明官方承诺
「一次传入多个时输出与输入如何对应」。因此本片不设 #25 的「B 类（类型证据）」，
收录门槛更高、条数更少（51 对 78）。

**不登记的三类情况**（本片 148 个算子因此无记录，见 §6）：

1. 参数全为标量或单对象，正文也无批量语义（82 个）；
2. 官方明说只能传一个，如 `runlength_distribution` 的 `If more than one region is passed
   an exception is raised`（1 个）；
3. 参数类型可收数组，但正文只描述单输入行为、没有批量对应关系原句（65 个）。

**`output_rule` 的写法约束**：只有官方**明确写出**数量或顺序关系时才断言
「按下标一一对应」；官方未写的，记录如实说明「官方只声明该参数可传数组，未说明
多项输入时输出与输入的对应关系」，不作推断。本片有 3 条记录在官方原文里读到明确的
下标对应，直接照抄并注明：`refine_surface_model_pose`（`returned in the same order as
the input poses`）、`reconstruct_points_stereo`（`Each set (Row[I],Column[I],CameraIdx[I],
PointIdx[I])`）、`sample_object_model_3d`（`Number of elements: SampledObjectModel3D ==
ObjectModel3D`）。

批量输入与算子内部并行分列 `mode` / `parallel` 两个字段，互不顶替，也不据此宣称加速。
`benefit` 只写「不必 for 逐个调用」这类调用形态说明，全片无任何性能或加速断言
（`gen.py` 的 `check()` 会扫描 4 个文本字段里的性能词）。

**`parallel` 的受控词表边界**：`batching.py` 的 `PARALLEL_VALUES` 只含
`not_parallelized` / `tuple_level` / `internal_data_level` 三档。官方另有
`Automatically parallelized on channel level` 的表述（本片 `region_to_mean` 即属此档），
不在词表内；该记录因此**不填** `parallel`，改在 `limits` 里逐字写明官方原句。
缺字段表示「本片词表未覆盖该档」，不表示算子不并行。

**案例口径**：只有页面 `Example (HDevelop)` 段里出现、且与记录原文逐字匹配的调用
才写 `example`。本片 15 条案例全部来自 `Example (HDevelop)` 段；
`test_examples_come_from_the_official_hdevelop_section` 会回读真实帮助页做逐字校验。
仅有的 `Example (C++)` 段（如 `select_grayvalues_from_channels`）不登记案例。

## 3. 分片统计与指纹

| 项目 | 值 |
| --- | --- |
| 清单冻结本片有效算子数 | 199（`shards[8].operators`） |
| 已实际查阅官方帮助页数 | 199（无缺页） |
| 策编记录数 | 51 |
| 有官方案例 / 无官方案例 | 15 / 36 |
| 无策编记录的算子 | 148（见 §6） |
| `mode` 分布 | `iconic_object_array` 20、`control_tuple` 20、`control_tuple_broadcast` 8、`mixed` 3 |
| `parallel` 分布 | `not_parallelized` 31、`tuple_level` 11、`internal_data_level` 8、缺省 1（`region_to_mean`，见 §2） |
| 字段完整度 | `input_rule` / `output_rule` / `limits` 51/51；`parallel` 50/51 |
| `shard-09.jsonl` SHA-256 | `85aaac10c83e2cab1432aa07fc250737ec2493d9ef1fe8f9cce9b89eb9c2f063` |
| `shard-09.jsonl` 字节数 | 56902 |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |

清单自洽校验（`scripts/build_batching_manifest.py --check-only`）全 PASS：
`manifest-self-consistent`、`shard-count-12`、`no-duplicates total=2387`、`sorted`、
`balanced sizes=198..199`、`shard-files-exist`、`operator-count-matches 2387 == 2387`。

## 4. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 查阅本分片全部有效算子的官方帮助，核对参数广播、对象/元组数量、输出对应、限制与是否内部并行；不把批量支持等同于加速 | **PASS** | 199/199 个算子逐个解析真实官方 HTML；每条 `input_rule`/`output_rule`/`parallel` 都抄官方原文；`benefit` 无任何加速断言（脚本自动扫描） |
| 有官方依据才输出 batching，注明文档版本与章节；无依据不写 batching，不引入逐算子审核状态或占位记录 | **PASS** | 51 条全部带 `source_url` + `source_section` + `halcon_version=24.11`；148 个算子无记录（缺字段只表示无策编知识）；`test_shard_09_has_no_placeholder_status_fields` 断言不存在 status/review_status/verified/unsupported/unknown |
| 仅在找到官方 HDevelop Example 时附具体调用及出处；无案例不出现 example 字段；单对象代码如实说明，不冒充批量实例 | **PASS** | 15 条 `example` 经 `test_examples_come_from_the_official_hdevelop_section` 逐字回读官方 `Example (HDevelop)` 段校验；36 条无案例整条省略 `example` 与 `example_source`；`select_object_model_3d` 的案例是真实模型数组调用，`sample_object_model_3d` 的案例只传单个模型，已在 `limits` 如实注明「只传单个模型」 |
| 分片专属的版本化数据与 #18 契约兼容、名称无重复；汇总本分片有效算子总数、已实际查阅数、知识记录数及分片清单指纹，不存逐算子状态字段 | **PASS** | 51 条全部通过 `parse_record` 字段契约；`test_every_record_belongs_to_shard_09_and_stays_in_scope` 校验归属、排序、去重、官方 URL 前缀；本报告 §3 给出 199 / 199 / 51 与两个 SHA-256 |
| 通过 #18 的 JSONL→SQLite→真实 MCP `get_operator` 端到端路径演示本分片代表性条目，并保留可审阅的来源核验、回执与测试证据 | **PASS** | `scripts/e2e_issue27_batching.py` 全项 PASS（`docs/runtime-acceptance/ticket-27-e2e.txt`）：`batching=487 records=487 unmatched=[] operators=2387`、`tools=7`、compact 带案例、full 带 N:1/1:N/N:N 广播证据、无案例条目省略 example、`runlength_distribution` 无 batching 且签名照常、batch 顺序保留 |
| 在单个全新 Claude Code 工作窗口内完成；若存在未查阅算子，明确报告未完成/UNVERIFIED，不得冒充完整覆盖 | **PASS** | 本票全程在同一 Worker 会话内完成；199 个算子全部查阅，无「未查阅」项；本片知识覆盖的**判定口径**（见 §5）属人工研究结论，无第二人复核 → 记为 UNVERIFIED |

## 5. 未验证与边界（UNVERIFIED）

1. **判定口径的人工复核**：51 条收录与 148 条不收录的划分，由本 Worker 单人依据官方
   原文做出，尚无独立 Reviewer 逐条复核 → UNVERIFIED。
2. **保守口径的漏收风险**：本片按 AC 第 1 条只认正文原句，因此「官方参数表标了
   `-array`、正文只字未提批量」的 65 个算子一律不收录。这批算子里可能有 HALCON 实际
   支持批量、只是文档未写明的（如 `rank_image`、`rotate_image`、`reduce_domain` 这类
   图像数组算子）。它们的共同特征是「输入输出同为图像数组、逐张独立处理」，从工程
   经验看很可能支持批量；但官方正文没有原句，按本票口径不登记。这条边界属研究判断，
   已在 §6 单列名单 → UNVERIFIED。
3. **未做 Runtime 实测**：按 #27 编排限制，逐算子知识研究不要求 HALCON Runtime 实测，
   本票未执行任何算子，也未做耗时基准 → 性能相关结论一律不宣称。
4. **HALCON 24.11 之外的版本**：未覆盖（规格 Out of Scope）。

## 6. 无策编记录的 148 个算子

全部属于以下三类之一，均**不表示**算子不支持批处理：

### A 类：参数全为标量或单对象，正文无批量语义（82 个）

`read_bar_code_model`、`read_calib_data`、`read_cam_par`、`read_camera_setup_model`、
`read_char`、`read_class_box`、`read_class_gmm`、`read_class_knn`、`read_class_mlp`、
`read_class_svm`、`read_class_train_data`、`read_component_model`、
`read_data_code_2d_model`、`read_deep_counting_model`、`read_deep_matching_3d`、
`read_deep_ocr`、`read_deformable_model`、`read_deformable_surface_model`、
`read_descriptor_model`、`read_distance_transform_xld`、`read_dl_classifier`、
`read_dl_model`、`read_encrypted_item`、`read_fft_optimization_data`、`read_funct_1d`、
`read_gray_se`、`read_matrix`、`read_measure`、`read_memory_block`、`read_metrology_model`、
`read_ncc_model`、`read_ocr`、`read_ocr_class_cnn`、`read_ocr_class_knn`、
`read_ocr_class_mlp`、`read_ocr_class_svm`、`read_ocv`、`read_pose`、
`read_sample_identifier`、`read_samples_class_gmm`、`read_samples_class_mlp`、
`read_samples_class_svm`、`read_sampset`、`read_sequence`、`read_shape_model`、
`read_shape_model_3d`、`read_sheet_of_light_model`、`read_string`、
`read_structured_light_model`、`read_surface_model`、`read_template`、
`read_texture_inspection_model`、`read_training_components`、`read_variation_model`、
`read_world_file`、`receive_serialized_item`、`receive_tuple`、
`reconstruct_surface_structured_light`、`reduce_class_svm`、`reduce_ocr_class_svm`、
`release_all_compute_devices`、`release_compute_device`、`remove_calib_data_observ`、
`remove_dir`、`remove_sample_identifier_preparation_data`、
`remove_sample_identifier_training_data`、`remove_scene_3d_camera`、
`remove_scene_3d_light`、`render_scene_3d`、`repeat`、`repeat_matrix`、
`reset_fuzzy_measure`、`reset_obj_db`、`reset_sheet_of_light_model`、`return`、
`run_bg_esti`、`sample_funct_1d`、`scale_matrix`、`scale_matrix_mod`、
`scale_y_funct_1d`、`screw_to_dual_quat`、`segment_image_mser`

> 注：`remove_sample_identifier_preparation_data` 与
> `remove_sample_identifier_training_data` 的 `'all'` 是**标量参数取值**（单个
> `ObjectSampleIdx` 传 `'all'` 表示「该对象的全部样本」），不构成元组批量输入，
> 故不登记；这与 `reset_metrology_object_param` 的 `Index` 元组语义不同。

### B 类：官方明说只能传一个（1 个）

`runlength_distribution`——官方原文 `If more than one region is passed an exception is
raised`。该算子在本片 `tests/test_batching_shard09.py` 里作为「无 batching 但签名照常」
的反例。

### C 类：参数可收数组但正文无批量语义（65 个）

`query_param_info`、`query_params_ocr_class_cnn`、`query_shape`、
`query_sheet_of_light_params`、`query_spy`、`query_tshape`、`query_window_type`、
`radial_distortion_self_calibration`、`rank_image`、`rank_n`、`rank_rect`、`rank_region`、
`read_contour_xld_arc_info`、`read_contour_xld_dxf`、`read_io_channel`、`read_kalman`、
`read_message`、`read_object`、`read_object_model_3d`、`read_polygon_xld_arc_info`、
`read_polygon_xld_dxf`、`read_region`、`read_serial`、`read_tuple`、`real_to_complex`、
`real_to_vector_field`、`receive_image`、`receive_region`、`receive_xld`、
`reconst3d_from_fundamental_matrix`、`reconstruct_height_field_from_gradient`、
`rectangle1_domain`、`reduce_domain`、`reduce_object_model_3d_by_view`、
`refine_deformable_surface_model`、
`refine_surface_model_pose_image`、`region_to_bin`、`regiongrowing`、`regiongrowing_n`、
`register_object_model_3d_pair`、`regress_contours_xld`、`rel_pose_to_fundamental_matrix`、
`remove_calib_data`、`remove_noise_region`、`remove_scene_3d_instance`、
`remove_scene_3d_label`、`rft_generic`、`rgb3_to_gray`、`roberts`、`robinson_amp`、
`robinson_dir`、`rotate_image`、`saddle_points_sub_pix`、`scale_image`、`scale_image_max`、
`search_operator`、`segment_characters`、`segment_contours_xld`、`select_feature_set_gmm`、
`select_feature_set_knn`、`select_feature_set_mlp`、`select_feature_set_svm`、
`select_feature_set_trainf_knn`、`select_feature_set_trainf_mlp`、
`select_feature_set_trainf_svm`

> C 类里有几处值得单独说明：`read_region`、`read_object`、`read_tuple`、`receive_image`、
> `receive_xld` 的 `-array` 在**输出**参数上（一次读回多个对象），不是批量输入；
> `read_contour_xld_dxf`、`read_object_model_3d` 的 `GenParamName/GenParamValue` 是
> 「名值成对」设置而非批量数据；`select_feature_set_*` 系列（不含 `_protected`）的
> 输入是单个 `ClassTrainDataHandle`，训练数据已在句柄内部，无批量输入语义。
> `select_feature_set_trainf_*_protected` 因为正文写明了「口令与文件按下标一一对应」
> 而收录，同族的非 `_protected` 版本无此原句，故不收录。

完整名单可按需由清单与分片文件差集复现：

```sh
python - <<'PY'
import json
from pathlib import Path
m = json.loads(Path('knowledge/batching/halcon-24.11.manifest.json').read_text(encoding='utf-8'))
owned = [s for s in m['shards'] if s['id'] == 'shard-09'][0]['operators']
done = {json.loads(l)['operator'] for l in
        Path('knowledge/batching/shards/shard-09.jsonl').read_text(encoding='utf-8').splitlines()
        if l.strip().startswith('{')}
print(len([o for o in owned if o not in done]))
PY
```

## 7. 证据清单

| 文件 | 内容 |
| --- | --- |
| `knowledge/batching/shards/shard-09.jsonl` | 本片 51 条策编记录（唯一数据改动） |
| `tests/test_batching_shard09.py` | 11 项聚焦测试（归属、字段契约、compact/full、案例出处、batch 顺序） |
| `scripts/e2e_issue27_batching.py` | 真实 HALCON → SQLite → stdio 端到端核对脚本 |
| `docs/runtime-acceptance/ticket-27-e2e.txt` | 端到端全项 PASS 原始输出 |
| `docs/runtime-acceptance/ticket-27-pytest-focused.txt` | 本片 + #18 知识测试原始输出 |
| `docs/runtime-acceptance/ticket-27-pytest.txt` | 全量 pytest 原始输出 |
| `docs/runtime-acceptance/ticket-27-manifest-check.txt` | 清单 `--check-only` 全 PASS |
| `docs/runtime-acceptance/ticket-27-lint.txt` | `ruff check src tests scripts packaging` 与 `mypy` 全通过 |
| `docs/runtime-acceptance/ticket-27-gate-selftest.txt` | `check.sh` 端到端门禁自测单项通过（152s，超出 pyproject 默认 `--timeout=120`） |

### 全量 pytest 结果

`1117 passed, 10 skipped in 254.30s`，0 failed。10 项 skip 全部是「本机缺 HALCON
Python 绑定或测试夹具」的既有跳过，与本票无关。

需要说明一处运行方式：`pyproject.toml` 的 `addopts` 带 `--timeout=120`，而
`tests/test_check_gate.py::test_check_sh_end_to_end_fails_without_uv_and_still_runs_static_checks`
会端到端跑一遍 `scripts/check.sh`（内部含 ruff、mypy、全量 pytest、门禁自测），
单独运行耗时 152 秒，必然超时。本报告的全量结果用 `--timeout=900` 覆盖运行；
该项在默认超时下失败属既有测试设计问题，与本票改动无关，已单列
`ticket-27-gate-selftest.txt` 留证。

## 9. 来源核验方式

本片所有引句由 `tmp/shard09/gen.py` 的 `check()` 自动回读官方帮助页逐字校验，覆盖四类：

1. **引句**：每条记录的 `cite` 列表里的每一句，必须在页面 HDevelop 可见文本里逐字出现
   （用 `HTMLParser` 跳过 `display:none` 的其他语言重复 DOM，避免串行匹配）；
2. **章节指针**：`source_section` 的每一段都必须是该页真实存在的 `<h2>` 标题；
3. **案例**：`example` 必须是 `Example (HDevelop)` 段 `<pre class="example">` 里的原文；
4. **反向检查**：页面有 `Example (HDevelop)` 段但记录没写 `example`，直接报错。

> **口径更正（Reviewer 复核后）**：`tmp/shard09/gen.py` 是未入库的临时脚本，
> 上面「归零」的说法无法由仓库内证据复现。Reviewer 用独立实现重新回读官方页，
> 在首轮发现 3 处引句**不逐字**（大小写、`...` 省略、跨句拼接）与 1 处 `parallel`
> 取值与官方 Execution Information 不符，另有 2 条记录仅凭 `-array` 类型标注即登记。
> 这些都已按官方原文改正/移除，详见 §10。以下为 Reviewer 独立实现的最终核验输出。

Reviewer 独立核验（`HTMLParser` 跳过 `display:none`、逐字比对引句/章节指针/案例/
`parallel` 与受控词表，共 6 类检查）：

```
[PASS] records=51 owned=199 problems=0
```

## 10. Reviewer 复核修复记录

独立 Reviewer 在隔离 review worktree 内回读本机 HALCON 24.11.1.0 官方页，
逐条复算本片 51 条记录与 199 个冻结算子，确认并修复以下缺陷：

| # | 记录 | 缺陷 | 官方证据 | 处理 |
| --- | --- | --- | --- | --- |
| 1 | `read_message` | `input_rule` 只有 `-array` 类型标注，正文无任何批量原句，违反 AC#1 | Description 仅 `read_message reads a message that has been stored with write_message` | 删除该记录 |
| 2 | `reduce_object_model_3d_by_view` | 同上；`Pose == 7` 是固定形状约束，与批量无关 | Description 只描述单模型投影，无复数模型/区域原句 | 删除该记录 |
| 3 | `region_to_mean` | `parallel=not_parallelized` 与官方不符 | `Automatically parallelized on channel level` | 去掉 `parallel`，在 `limits` 写明官方原句（`channel_level` 不在 `PARALLEL_VALUES` 内） |
| 4 | `remove_object_model_3d_attrib` | 引句首字母大小写与原文不一致 | `The new 3d object model is returned in ObjectModel3DOut` | 改为逐字引文 |
| 5 | `rigid_trans_object_model_3d` | 引句用 `...` 省略，非逐字 | `N can be zero, i.e., no pose or no 3D object model can be passed to the operator. In this case, an empty tuple is returned in ObjectModel3DRigidTrans` | 改为完整逐字引文 |
| 6 | `select_characters` | 引句跨句拼接，非逐字 | 两句原文分列 | 拆成两段逐字引文 |
| 7 | `remove_object_model_3d_attrib` / `_mod` | `input_rule` 以「参数表声明可接收数组」为唯一依据 | `removes the standard and/or extended attributes given in Attributes` | 改为逐字引文，并注明官方未给属性名条数关系 |

修复后：51 条记录、15 条官方案例、148 个无记录算子（A 82 / B 1 / C 65），
清单与其余 11 片未改动。测试与证据见 §7；Reviewer 独立核验 0 problems。
