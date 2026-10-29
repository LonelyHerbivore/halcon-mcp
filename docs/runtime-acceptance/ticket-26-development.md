# Issue #26 开发报告：批处理知识分片 08/12

- 日期：2026-10-29（+08:00）
- Issue：[#26 HALCON 批处理知识研究 08/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/26)，父规格 #17，依赖 #18
- 分支：`LonelyHerbivore/halcon-issue17-26-developer`；独立 worktree `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-26-developer`
- base：`9634d78`（已接受的 #18 集成基线；本票未改动其数据契约、索引构建器与 MCP 契约）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、Issue #26 六条 AC

## 1. 交付概要

只写 `knowledge/batching/shards/shard-08.jsonl` 一个数据文件，外加本票专属的测试、
脚本与证据；未改产品代码、未改清单、未改通用导入器、未改 MCP 契约、未新增工具、
未动其他分片、未触碰 Setup 与 #32。

- **数据**：82 条策编记录，全部落在清单 `shards[7].operators` 的 199 个冻结算子名内。
- **证据**：每条都带 24.11 官方帮助页 URL 与章节指针；20 条附官方 **HDevelop** 案例，
  62 条无案例故整条省略 `example`。
- **测试**：`tests/test_batching_shard08.py`（12 项，聚焦本片外部行为）。
- **端到端**：`scripts/e2e_issue26_batching.py` 走真实 HALCON 24.11 → `index update` →
  已发布 SQLite → 真实 stdio 子进程，13 项全 PASS。

## 2. 研究口径

逐条读本机 HALCON 24.11.1.0 官方 Operator Reference HTML
（`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/*.html`，
199 个算子页面全部存在，`missing html: []`），只登记官方
**Description / Attention / Parameters / Execution Information** 能证明的批量语义。

**A 强证据（正文明确写出批量或数量/顺序关系）**

- `in one call` / `Several images can be processed in one call`（`min_image`、`mult_image`）；
- `If several (pairs of) images are processed in one call, every i-th image from Image1
  is compared to the i-th image from Image2`（`min_image`）、`processed in pairs`
  （`mult_image`）、`phase-correlated pairwise`（`phase_correlation_fft`）；
- `If more than one region is passed, the results are returned in tuples. The index of a tuple
  element corresponds to the index of the respective input region.`（`moments_region_2nd` 等
  7 个 moments_region_* / orientation_region）；
- `the results are stored in tuples in the same order as the respective contours or polygons
  in XLD`（`moments_xld`、`moments_points_xld`、`orientation_xld`、`orientation_points_xld`）；
- `Multiple poses can be passed in Pose, in which case a quaternion is returned for each of
  them`（`pose_to_quat`、`pose_to_dual_quat`）、`If both tuples contain the same number of
  poses, the corresponding elements of both tuples are composed`（`pose_compose`）；
- `If you want to move several rectangles at once, you may pass parameters in form of tuples`
  （`move_rectangle`）；
- 独立的 `Parameter Broadcasting` 段落 + `each parameter can be given as a tuple of length 1
  or N`（`projection_pl`）；
- `All input tuples must be of same length`（4 个 Plücker 线算子）；
- `These gray values can either be specified for each channel once … or for each region
  separately`（已按聚合口径排除，见 §6）。

**B 中等证据（参数类型标注证明可批量输入）**

输入参数类型标注为 `-array`（`(multichannel-)image(-array)`、`region(-array)`、
`xld(-array)`、`singlechannelimage(-array)`、`point3d.x(-array)` 等），即官方参数表本身
声明该参数可以接收数组。按官方并行层级再细分，两者分列、互不顶替：

- **B1 `tuple_level`**：官方 Execution Information 同时明确 `Automatically parallelized on
  tuple level`；
- **B2 `not_parallelized`**：官方声明 `Processed without parallelization`，但参数类型仍是
  `-array`，即可一次传入、由算子内部顺序处理；
- **B3 `internal_data_level`**：官方声明 `Automatically parallelized on internal data level`，
  参数类型仍是 `-array`（本片主要是 3D 投影/反投影点集与 `projection_pl`）。

`output_rule` 只在官方**明确写出**数量或顺序关系时才断言输入输出按下标一一对应；
官方未写的，统一改为如实表述「官方只声明该参数可传数组，未说明多项输入时输出与输入的
对应关系」，不作推断。实测分布（82 条）：45 条用该统一如实表述，34 条逐字引用官方
原文，其余 3 条照抄官方段落要点（`projection_pl`、`projective_trans_*` 的
`returns an array of output points` 句式）。

批量输入与算子内部并行分列 `mode` / `parallel` 两个字段，互不顶替，也不据此宣称加速
（`test_records_never_claim_speedup` 断言 benefit/limits 不含加速/提速/更快/性能提升/speedup）。

**案例口径**：只有页面 `Example (HDevelop)` 段里出现、且与记录原文逐字匹配的**真实调用**
才写 `example`。本片 55 个算子页面有 HDevelop 段，但其中多个是 C/C++ 混排或只演示单对象，
最终只收录 20 条真实 HDevelop 调用。`plateaus`、`plateaus_center`、`morph_hat` 页面只有
`Example (C++)` / `Example (C)` 段，因此没有 `example` 字段；`opening_seg` 的 HDevelop 段
只有注释形式的模拟说明（`* opening_seg(...)` 后接 `erosion1` / `connection` / `dilation1`），
没有真实调用，同样不收录并在 `limits` 里如实注明。
`test_examples_come_from_the_official_hdevelop_section` 会对全部 20 条案例回读真实帮助页
做逐字校验。

## 3. 分片统计与指纹

| 项目 | 值 |
| --- | --- |
| 清单冻结本片有效算子数 | 199（`shards[7].operators`） |
| 已实际查阅官方帮助页数 | 199（无缺页） |
| 策编记录数 | 82 |
| 有官方案例 / 无官方案例 | 20 / 62 |
| 无策编记录的算子 | 117（见 §6） |
| `mode` 分布 | `iconic_object_array` 64、`control_tuple` 17、`control_tuple_broadcast` 1 |
| `parallel` 分布 | `tuple_level` 62、`not_parallelized` 11、`internal_data_level` 9 |
| 带 `limits` 的记录 | 19 |
| `shard-08.jsonl` SHA-256 | `6edeadf02142dbd475f0317b86e31ec3494e3e116955620a347126a21db938a4` |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |

清单自洽校验（`scripts/build_batching_manifest.py --check-only` 与
`--halcon-root … --check`）全 PASS，`manifest-matches-install` 2387 == 2387。

## 4. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 查阅本分片全部有效算子的官方帮助，核对参数广播、对象/元组数量、输出对应、限制与是否内部并行；不把批量支持等同于加速 | **PASS** | 199/199 个算子逐个解析真实官方 HTML（无缺页）；每条 `input_rule`/`output_rule`/`parallel` 都抄官方原文；`benefit` 只写「不必逐对象循环调用」，`test_records_never_claim_speedup` 断言无加速断言 |
| 有官方依据才输出 batching，注明文档版本与章节；无依据不写 batching，不引入逐算子审核状态或占位记录 | **PASS** | 82 条全部带 `source_url` + `source_section` + `halcon_version=24.11`；117 个算子无记录（缺字段只表示无策编知识）；`test_shard_08_has_no_placeholder_status_fields` 断言不存在 status/review_status/verified/unsupported/unknown |
| 仅在找到官方 HDevelop Example 时附具体调用及出处；无案例不出现 example 字段；单对象代码如实说明，不冒充批量实例 | **PASS** | 20 条 `example` 经 `test_examples_come_from_the_official_hdevelop_section` 逐字回读官方 `Example (HDevelop)` 段校验；只有 C/C++ 示例的算子不写案例；`opening_seg` 的 HDevelop 段仅为注释式模拟说明，不收录；`mean_image`、`midrange_image`、`move_rectangle` 等单对象示例在 `limits` 里注明「官方 HDevelop 示例只处理一张图 / 不是批量示例」 |
| 分片专属的版本化数据与 #18 契约兼容、名称无重复；汇总本分片有效算子总数、已实际查阅数、知识记录数及分片清单指纹，不存逐算子状态字段 | **PASS** | 82 条全部通过 `parse_record` 字段契约；`test_every_record_belongs_to_shard_08_and_stays_in_scope` 校验归属、排序、去重、官方 URL 前缀；本报告 §3 给出 199 / 199 / 82 与两个 SHA-256 |
| 通过 #18 的 JSONL→SQLite→真实 MCP `get_operator` 端到端路径演示本分片代表性条目，并保留可审阅的来源核验、回执与测试证据 | **PASS** | `scripts/e2e_issue26_batching.py` 13 项全 PASS（`docs/runtime-acceptance/ticket-26-e2e.txt`）：`batching=518 records=518 unmatched=[] operators=2387`、`tools=7`、compact 带案例、full 带官方成对数量/顺序原句、full 带 1/N 广播证据、控制元组条目省略 example、`measure_pos` 无 batching 且签名照常、batch 顺序保留 |
| 在单个全新 Claude Code 工作窗口内完成；若存在未查阅算子，明确报告未完成/UNVERIFIED，不得冒充完整覆盖 | **PASS** | 本票全程在同一 Worker 会话内完成；199 个算子全部查阅，无「未查阅」项；本片知识覆盖的**判定口径**属人工研究结论，无第二人复核 → 记为 UNVERIFIED |

## 5. 未验证与边界（UNVERIFIED）

1. **判定口径的人工复核**：82 条收录与 117 条不收录的划分，由本 Worker 单人依据官方原文
   做出，尚无独立 Reviewer 逐条复核 → UNVERIFIED（待 #17 双角色门禁的 Reviewer 确认）。
2. **B 类证据的收录标准**：这类记录的依据是「输入参数类型标注为 `-array`」，而非正文里的
   批量文字。其中 11 条 `not_parallelized`（B2）只有类型标注、没有 tuple 级并行作为第二重
   佐证，证据强度弱于 B1。该边界属研究判断 → UNVERIFIED。
3. **未做 Runtime 实测**：按 #26 编排限制，逐算子知识研究不要求 HALCON Runtime 实测，
   本票未执行任何算子，也未做耗时基准 → 性能相关结论一律不宣称。
4. **HALCON 24.11 之外的版本**：未覆盖（规格 Out of Scope）。

## 6. 无策编记录的 117 个算子

全部属于以下四类之一，均**不表示**算子不支持批处理：

- **A 类（64）：参数表无任何 `-array` 输入**（`query_available_compute_devices` 归入 C 类，
  故此处 64）——如全部 `*_matrix` 句柄算子
  （`mean_matrix`、`min_matrix`、`mult_matrix`、`pow_*_matrix` 等）、`quat_*` 单四元数
  算子、`pose_to_hom_mat3d`、`points_*` 单点集特征算子、`measure_pos` / `measure_pairs` /
  `measure_projection` / `measure_thresh`（输入只有单张 `singlechannelimage` + measure 句柄）、
  全部 `query_*` 单窗口/单句柄查询、`open_window` / `open_textwindow`、`paint_gray` /
  `overpaint_gray`
- **B 类（20）：输出是聚合/集合/合并/拆分结果、无法按下标对应**——`partition_lines`、
  `partition_dynamic`、`partition_rectangle`、`merge_cont_line_scan_xld`、
  `merge_regions_line_scan`、`mod_parallels_xld`、`moments_any_xld`、`moments_any_points_xld`、
  `plateaus`、`plateaus_center`、`pose_average`、`noise_distribution_mean`、
  `object_model_3d_to_xyz`、`photometric_stereo`、`polar_trans_contour_xld(_inv)`、
  `prepare_deep_counting_model`、`optimize_dl_model_for_inference`、`par_join`、
  `modify_component_relations`
- **B2 类（28，去重后）：多个输入共同决定一个结果**——`point_line_to_hom_mat2d`、
  `point_pluecker_line_to_hom_mat3d`（点线拟合出一个单矩阵）、`proj_match_points_*` 四个
  RANSAC 算子（输出是被接受的匹配点索林子集）、`paint_region` / `paint_xld` /
  `overpaint_region`（多个区域画进同一张图）、`obj_diff`（集合差）、
  `moments_object_model_3d`（多模型汇总元组）、`open_file` / `open_framegrabber` /
  `open_io_channel` / `open_io_device` / `open_socket_accept` / `open_socket_connect`、
  `prepare_direct_variation_model` / `prepare_object_model_3d` / `prepare_sample_identifier` /
  `prepare_variation_model`、`query_aop_info` / `query_available_dl_devices` /
  `query_io_device` / `query_io_interface`（句柄与配置参数对）、`ocr_change_char` /
  `protect_ocr_trainf`（单字符 / 单文件改写）、`quat_interpolate`（两组姿态共同插值）
- **C 类（5）：多图共同算出单个结果，或数组输入只是单份配置**——`optical_flow_mg`
  （两张图出一张光流场）、`measure_profile_sheet_of_light`（`MovementPose` 是单份位姿）、
  `optimize_aop`（算子名/类型列表是单次调优的配置）、`project_object_model_3d`、
  `query_available_compute_devices`

完整名单可由清单与分片文件差集复现：

```sh
python - <<'PY'
import json
from pathlib import Path
m = json.loads(Path('knowledge/batching/halcon-24.11.manifest.json').read_text(encoding='utf-8'))
owned = [s for s in m['shards'] if s['id'] == 'shard-08'][0]['operators']
done = {json.loads(l)['operator'] for l in
        Path('knowledge/batching/shards/shard-08.jsonl').read_text(encoding='utf-8').splitlines()
        if l.strip().startswith('{')}
print(len([o for o in owned if o not in done]))   # 117
PY
```

## 7. 证据清单

| 文件 | 内容 |
| --- | --- |
| `knowledge/batching/shards/shard-08.jsonl` | 本片 82 条策编记录（唯一数据改动） |
| `docs/runtime-acceptance/ticket-26-review.md` | 独立 Reviewer 复核记录：发现的 4 类缺陷、修复内容与复核结论 |
| `tests/test_batching_shard08.py` | 12 项聚焦测试（归属、字段契约、无加速断言、compact/full、案例出处、batch 顺序） |
| `scripts/e2e_issue26_batching.py` | 真实 HALCON → SQLite → stdio 端到端核对脚本 |
| `docs/runtime-acceptance/ticket-26-e2e.txt` | 端到端 13 项 PASS 原始输出 |
| `docs/runtime-acceptance/ticket-26-pytest-focused.txt` | 本片 + #18 与其他分片知识测试 78 passed |
| `docs/runtime-acceptance/ticket-26-pytest.txt` | 全量 pytest 原始输出（1108 passed，10 failed 为基线既有失败） |
| `docs/runtime-acceptance/ticket-26-baseline-failures.txt` | `git archive HEAD` 纯源码副本上的同一批 10 项失败复现（证明非本票引入） |
| `docs/runtime-acceptance/ticket-26-manifest-check.txt` | 清单 `--check-only` 与 `--check` 全 PASS |
| `docs/runtime-acceptance/ticket-26-static.txt` | `ruff check src tests scripts packaging` 与 `mypy` 全通过 |

### 全量 pytest 的 10 项失败说明

`tests/test_check_gate.py`（5）、`tests/test_lock_sync.py`（1）、
`tests/test_pytest_isolation.py`（4）在**本票改动之外的同一提交源码副本**
（`git archive HEAD` 解到临时目录，未含本票任何改动）上以同样命令复现同一批失败
（`ticket-26-baseline-failures.txt`），原因是本机缺少可离线同步的 `uv` 依赖缓存与
`.venv` 状态（`subprocess.py:1538 FileNotFoundError`），与本票数据改动无关。

### 复现命令

```sh
# 聚焦测试（需 PYTHONPATH=src，避免用到别的 worktree 的 editable 安装）
PYTHONPATH=src python -m pytest -q tests/test_batching_shard08.py \
  tests/test_batching_knowledge.py tests/test_batching_shard02.py \
  tests/test_batching_shard05.py tests/test_batching_shard06.py tests/test_batching_shard07.py

# 真实端到端（本机 HALCON 24.11）
python scripts/e2e_issue26_batching.py

# 清单自洽与安装核对
python scripts/build_batching_manifest.py --check-only
python scripts/build_batching_manifest.py --halcon-root "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady" --check

# 静态检查
ruff check src tests scripts packaging && mypy
```

## 8. 结论

本票按 #18 冻结清单完成 shard-08 全部 199 个有效算子的官方文档查阅，产出 82 条可追溯
的策编批处理知识，未改动产品代码、导入器、MCP 契约与其他分片。除「研究判定口径需独立
Reviewer 复核」与「未做 Runtime 实测」两项记为 UNVERIFIED 外，六条 AC 均 PASS。
