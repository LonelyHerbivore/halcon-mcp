# Issue #25 开发报告：批处理知识分片 07/12

- 日期：2026-10-29（+08:00）
- Issue：[#25 HALCON 批处理知识研究 07/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/25)，父规格 #17，依赖 #18
- 分支：`LonelyHerbivore/halcon-issue17-25`；独立 worktree `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-25`
- base：`6621402`（`integration/issue-16` 上已接受的 #18 基线；本票未改动其数据契约、索引构建器与 MCP 契约）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、Issue #25 六条 AC、`AGENTS.md` 固定算子分片规则

## 1. 交付概要

只写 `knowledge/batching/shards/shard-07.jsonl` 一个数据文件，未改产品代码、
未改清单、未改通用导入器、未改 MCP 契约、未新增工具。

- **数据**：78 条策编记录，全部落在清单 `shards[6].operators` 的 199 个冻结算子名内。
- **证据**：每条都带 24.11 官方帮助页 URL 与章节指针；21 条附官方 **HDevelop** 案例，
  57 条无案例故整条省略 `example`。
- **测试**：`tests/test_batching_shard07.py`（11 项，聚焦本片外部行为）。
- **端到端**：`scripts/e2e_issue25_batching.py` 走真实 HALCON 24.11 → `index update` →
  已发布 SQLite → 真实 stdio 子进程，13 项全 PASS。

## 2. 研究口径

逐条读本机 HALCON 24.11.1.0 官方 Operator Reference HTML
（`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/*.html`），
只登记官方 **Description / Parameters / Attention / Result / Execution Information**
能证明的批量语义。本片统一采用两级证据：

**A 强证据（正文明确批量表述）**

- `in one call` / `Several images can be processed in one call`（如 `invert_image`、`max_image`）；
- `If more than one region is passed ... results are stored in tuples in the same order`（如
  `height_width_ratio`、`inner_rectangle1`、`length_xld`）；
- `For each of these regions ...`（`gray_features`）；
- `the same number of elements as ...` / `Number of elements: X == Y`（`junctions_skeleton`、
  `local_max`、`max_diameter_object_model_3d`、`hough_circles`）；
- 独立的 `Parameter Broadcasting` 段落（`intersect_plane_object_model_3d`）。

**B 中等证据（类型标注证明可批量输入）**

参数类型标注为 `-array`（如 `region(-array)`、`number(-array)`、
`point.y(-array)`、`(multichannel-)image(-array)`），即官方参数表本身声明该参数
可以接收数组。这是「能否一次传多个」的直接类型证据。

B 类记录按官方并行层级再细分，两者分列，互不顶替：

- **B1 `tuple_level`**：官方 Execution Information 同时明确
  `Automatically parallelized on tuple level`——HALCON 自己按元组元素逐个处理，
  B 类中 48 条；
- **B2 `not_parallelized`**：官方声明 `Processed without parallelization`，
  但参数类型仍是 `-array`，即可以一次传入、由算子内部顺序处理。
  B 类中 12 条，主要是控制元组（坐标、线参数、3D 点）与少数 XLD/对象元组算子；
- **B3 `internal_data_level`**：官方声明 `Automatically parallelized on internal data
  level`，参数类型仍是 `-array`，B 类中 1 条（`map_image`）。

按本片 A/B 定义复算：A 类 17 条（其中 `tuple_level` 11、`not_parallelized` 5、
`internal_data_level` 1），B 类 61 条（B1 48 + B2 12 + B3 1），合计 78 条。
§3 的 `parallel` 分布（`tuple_level` 59、`not_parallelized` 17、
`internal_data_level` 2）是**全体**记录按并行层级的分布，含 A 类，两者口径不同。

B 类的 `output_rule` 只在官方**明确写出**数量或顺序关系时才断言「按下标一一对应」
（如 `Number of elements: X == Y`、`in the same order as`）；官方未写对应关系的，
记录改为如实说明「官方只声明该参数可传数组，未说明多项输入时输出与输入的对应关系」，
不作推断。第三轮逐条回读官方页后的实测分布（合计 78 条）：

| `output_rule` 写法 | 条数 | 说明 |
| --- | --- | --- |
| 统一如实表述（BLANKET 句） | 47 | 官方页无任何数量或顺序原句 |
| 直接断言「按下标对应」 | 8 | 官方有数量或顺序原句，逐条可查 |
| 只照抄 `Number of elements: X == Y` | 5 | `hough_circle_trans`、`hough_circles`、`intersection`、`local_max`、`local_min` |
| 其余（照抄官方原句 / 说明语义 / 明确声明无固定关系） | 18 | 含 `line_position`、`lowlands`、`label_to_region`、`map_image` 等 |

8 条直接断言「按下标对应」的记录为 `hamming_distance`、`hamming_distance_norm`、
`inner_circle`、`invert_image`、`json_to_dict`、`junctions_skeleton`、`line_orientation`、
`max_diameter_object_model_3d`。`line_position` 的官方页只有「the output parameters, of
course, are also tuples」，未逐字声明顺序，记录照抄该句并注明「官方只说明输出为元组、
未逐字声明对应顺序」。
本片 61 条 `iconic_object_array` 记录中绝大多数属于 B 类（灰值形态学、滤波、
`invert_image`、`kirsch_*`、`laplace_of_gauss` 等）。

**不登记的三类情况**（本片 121 个算子因此无记录，见 §6）：

1. 既无 A 也无 B：参数表里没有任何 `-array` 标注，正文也只描述单对象行为；
2. 官方明说只能传一个：如 `get_window_pointer3`（仅 `pixmap` 窗口）、`get_window_param`（单窗口单参数）；
3. 语义是把多个输入**聚合**成单个结果、写不出输入输出对应关系：如 `gray_histo`、
   `gray_histo_abs`、`gray_histo_range`、`histo_2dim`、`info_parallels_xld`、
   `learn_ndim_box`/`learn_ndim_norm`、`match_*_ransac` 的点集、
   `intersection_closed_contours_xld`/`_polygons_xld`、`interjacent` 这类"整组输入共同
   决定一个结果、写不出逐项对应"的算子（这三种在复审时从数据中移除，原记录虽能
   传入元组，但输出无法与输入逐项对应，与本节口径矛盾）。

批量输入与算子内部并行分列 `mode` / `parallel` 两个字段，互不顶替，也不据此宣称加速。

**案例口径（本片已实际返修一处）**：只有页面 `Example (HDevelop)` 段里出现、且与记录
原文逐字匹配的调用才写 `example`。`highpass_image`、`laplace`、`laplace_of_gauss` 三个
算子页面只有 C/C++ 示例，初稿误录后已删除并在 `limits` 里如实注明"官方页面只有
C/C++ 示例"。这三个算子的 `source_section` 同时去掉了其中并不存在的
`Example (HDevelop)` 章节指针。`test_examples_come_from_the_official_hdevelop_section`
现在会对全部 21 条案例回读真实帮助页做逐字校验。

## 3. 分片统计与指纹

| 项目 | 值 |
| --- | --- |
| 清单冻结本片有效算子数 | 199（`shards[6].operators`） |
| 已实际查阅官方帮助页数 | 199（`missing html: []`，无缺页） |
| 策编记录数 | 78 |
| 有官方案例 / 无官方案例 | 21 / 57 |
| 无策编记录的算子 | 121（见 §6） |
| `mode` 分布 | `iconic_object_array` 61、`control_tuple` 14、`mixed` 2、`control_tuple_broadcast` 1 |
| `parallel` 分布 | `tuple_level` 59、`not_parallelized` 17、`internal_data_level` 2 |
| `shard-07.jsonl` SHA-256 | `e7e648aa6c8819bcf1162e8ec7c1bb85b1a30d92612d3b030ad74066f46cac39` |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |

清单自洽校验（`scripts/build_batching_manifest.py --check-only` 与
`--halcon-root … --check`）全 PASS，`manifest-matches-install` 2387 == 2387。

## 4. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 查阅本分片全部有效算子的官方帮助，核对参数广播、对象/元组数量、输出对应、限制与是否内部并行；不把批量支持等同于加速 | **PASS** | 199/199 个算子逐个解析真实官方 HTML（`missing html: []`）；每条 `input_rule`/`output_rule`/`parallel` 都抄官方原文；`benefit` 只写"不必逐张调用""可能减少重复调用"，无任何加速断言 |
| 有官方依据才输出 batching，注明文档版本与章节；无依据不写 batching，不引入逐算子审核状态或占位记录 | **PASS** | 78 条全部带 `source_url` + `source_section` + `halcon_version=24.11`；121 个算子无记录（缺字段只表示无策编知识）；`test_shard_07_has_no_placeholder_status_fields` 断言不存在 status/review_status/verified/unsupported/unknown |
| 仅在找到官方 HDevelop Example 时附具体调用及出处；无案例不出现 example 字段；单对象代码如实说明，不冒充批量实例 | **PASS** | 21 条 `example` 经 `test_examples_come_from_the_official_hdevelop_section` 逐字回读官方 `Example (HDevelop)` 段校验；3 个只有 C 示例的算子已删除案例并在 `limits` 说明；`guided_filter`、`lut_trans` 的 for 循环在 `limits` 里注明是算法迭代/构造循环 |
| 分片专属的版本化数据与 #18 契约兼容、名称无重复；汇总本分片有效算子总数、已实际查阅数、知识记录数及分片清单指纹，不存逐算子状态字段 | **PASS** | 78 条全部通过 `parse_record` 字段契约；`test_every_record_belongs_to_shard_07_and_stays_in_scope` 校验归属、排序、去重、官方 URL 前缀；本报告 §3 给出 199 / 199 / 78 与两个 SHA-256 |
| 通过 #18 的 JSONL→SQLite→真实 MCP `get_operator` 端到端路径演示本分片代表性条目，并保留可审阅的来源核验、回执与测试证据 | **PASS** | `scripts/e2e_issue25_batching.py` 13 项全 PASS（首轮 `docs/runtime-acceptance/ticket-25-e2e.txt`，审查修复后复跑 `ticket-25-review-e2e.txt`）：`batching=82 records=82 unmatched=[] operators=2387`、`tools=7`、compact 带案例、full 带广播证据、无案例条目省略 example、`histo_2dim` 无 batching 且签名照常、batch 顺序保留 |
| 在单个全新 Claude Code 工作窗口内完成；若存在未查阅算子，明确报告未完成/UNVERIFIED，不得冒充完整覆盖 | **PASS** | 本票全程在同一 Worker 会话内完成；199 个算子全部查阅，无"未查阅"项；本片知识覆盖的**判定口径**（见 §5）属人工研究结论，无第二人复核 → 记为 UNVERIFIED |

## 5. 未验证与边界（UNVERIFIED）

1. **判定口径的人工复核**：78 条收录与 121 条不收录的划分，由本 Worker 单人依据官方
   原文做出，尚无独立 Reviewer 逐条复核 → UNVERIFIED（待 #17 双角色门禁的 Reviewer 确认）。
2. **B 级证据的收录标准**：这类记录的依据是「参数类型标注为 `-array`」，而非正文里的
   批量文字。它与 #24 分片采用的保守口径（仅正文有批量语义才收）不同；本片因为该类
   别是本片主体（灰值形态学、滤波族、坐标控制元组）而采纳。其中 B 类 12 条
   `not_parallelized`（B2）记录只有类型标注、没有 tuple 级并行作为第二重佐证，
   证据强度弱于 B1。这条边界属研究判断 → UNVERIFIED。
3. **未做 Runtime 实测**：按 #25 编排限制，逐算子知识研究不要求 HALCON Runtime 实测，
   本票未执行任何算子，也未做耗时基准 → 性能相关结论一律不宣称。
4. **HALCON 24.11 之外的版本**：未覆盖（规格 Out of Scope）。

## 6. 无策编记录的 121 个算子

全部属于以下三类之一，均**不表示**算子不支持批处理：

- **A 类：正文与并行层级都没有批量依据**——如 `get_tposition`、`get_tshape`、
  `get_window_attr`、`get_window_type`、`golay_elements`、`if`、`ifelse`、`global`、
  `import`、`make_dir`、`lock_mutex`、`interrupt_operator`、`info_edges`、`info_smooth`、
  `list_files`、`lookup_lexicon`，以及全部 `hom_mat2d_*` / `hom_mat3d_*` 单矩阵变换
  （官方 Execution Information 都是 `Processed without parallelization`，且参数是单个矩阵）；
- **B 类：输出是聚合结果、无法按下标对应**——`gray_histo`、`gray_histo_abs`、
  `gray_histo_range`、`histo_2dim`、`info_parallels_xld`、`max_parallels_xld`、
  `learn_ndim_box`、`learn_ndim_norm`、`learn_sampset_box`、`learn_class_box`、
  `match_*_ransac` 系列、`get_training_components`（按模型内部构件枚举输出图标对象、
  与输入选择没有下标对应）、`intersection_closed_contours_xld`/`_polygons_xld`、
  `interjacent`、`intersection_region_contour_xld`、`intersection_circles`、
  `intersection_contours_xld`、`interpolate_scattered_data_image`、
  `inspect_shape_model`、`inspect_clustered_components`、`inspect_lexicon`、`insert`；
- **C 类：官方明说只允许单个输入或单窗口查询**——`get_window_pointer3`（仅 `pixmap`）、
  `get_window_param`、`get_window_background_image`、`get_window_extents`、
  `get_variation_model`、`get_thresh_images_variation_model`、`image_to_memory_block`、
  `interleave_channels`、`import_lexicon`、`info_ocr_class_box`、`info_framegrabber`。

完整名单可按需由清单与分片文件差集复现：

```sh
python - <<'PY'
import json
from pathlib import Path
m = json.loads(Path('knowledge/batching/halcon-24.11.manifest.json').read_text(encoding='utf-8'))
owned = [s for s in m['shards'] if s['id'] == 'shard-07'][0]['operators']
done = {json.loads(l)['operator'] for l in
        Path('knowledge/batching/shards/shard-07.jsonl').read_text(encoding='utf-8').splitlines()
        if l.strip().startswith('{')}
print(len([o for o in owned if o not in done]))
PY
```

## 7. 证据清单

| 文件 | 内容 |
| --- | --- |
| `knowledge/batching/shards/shard-07.jsonl` | 本片 78 条策编记录（唯一数据改动） |
| `tests/test_batching_shard07.py` | 11 项聚焦测试（归属、字段契约、compact/full、案例出处、batch 顺序） |
| `scripts/e2e_issue25_batching.py` | 真实 HALCON → SQLite → stdio 端到端核对脚本 |
| `docs/runtime-acceptance/ticket-25-e2e.txt` | 端到端 13 项 PASS 原始输出 |
| `docs/runtime-acceptance/ticket-25-pytest-focused.txt` | 本片 + #18 知识测试 30 passed |
| `docs/runtime-acceptance/ticket-25-pytest.txt` | 全量 pytest 原始输出（1052 passed，10 failed 为基线既有失败） |
| `docs/runtime-acceptance/ticket-25-baseline-failures.txt` | 未改动 worktree 上的同一批 10 项失败复现（证明非本票引入） |
| `docs/runtime-acceptance/ticket-25-manifest-check.txt` | 清单 `--check-only` 与 `--check` 全 PASS |
| `docs/runtime-acceptance/ticket-25-static.txt` | `ruff check src tests scripts packaging` 与 `mypy` 全通过 |
| `docs/runtime-acceptance/ticket-25-review.md` | 独立 Reviewer 审查报告（缺陷、修复与复审结论） |
| `docs/runtime-acceptance/ticket-25-review-e2e.txt` | 审查修复后的真实端到端复跑（13 项 PASS） |
| `docs/runtime-acceptance/ticket-25-review-pytest-focused.txt` | 审查修复后的聚焦测试复跑（30 passed） |
| `docs/runtime-acceptance/ticket-25-review-manifest.txt` | 审查修复后的清单校验复跑 |
| `docs/runtime-acceptance/ticket-25-review-static.txt` | 审查修复后的静态检查复跑 |

### 全量 pytest 的 10 项失败说明

`tests/test_check_gate.py`（5）、`tests/test_lock_sync.py`（1）、
`tests/test_pytest_isolation.py`（4）在**未做任何改动的 `halcon-issue17-24` worktree**
（HEAD `4598adc`）上以同样命令复现同一批失败（`ticket-25-baseline-failures.txt`），
原因是本机缺少可离线同步的 `uv` 依赖缓存与 `.venv` 状态，与本票数据改动无关。

## 8. 结论

本票按 #18 冻结清单完成 shard-07 全部 199 个有效算子的官方文档查阅，产出 78 条可追溯
的策编批处理知识，未改动产品代码、导入器、MCP 契约与其他分片。除"研究判定口径需
独立 Reviewer 复核"与"未做 Runtime 实测"两项记为 UNVERIFIED 外，六条 AC 均 PASS。

## 9. 独立审查修复记录（Reviewer，2026-10-29）

首轮交付的 83 条记录经独立 Reviewer 逐条对官方 24.11.1.0 帮助页复核，判定
`review_failed`。修复内容与复审结论见 `docs/runtime-acceptance/ticket-25-review.md`，
要点：

- 移除 3 条与"输出可逐项对应"口径矛盾的记录：`interjacent`、`intersection_closed_contours_xld`、
  `intersection_closed_polygons_xld`（官方输出均为整组输入共同决定的单一/不定条数结果）；
- 修正 `highpass_image`、`laplace`、`laplace_of_gauss` 的 `source_section`，去掉官方页面
  并不存在的 `Example (HDevelop)` 章节指针；
- 记录数 83 → 80，有案例 22 → 21，无记录算子 116 → 119；§3 指纹与 §6 名单同步更新。

**第二轮独立盲审**（以 review_failed 返回 6 项 D1–D6）后继续修复，最终 79 条：

- **D1（严重，已修）** `integer_to_obj` 的 `limits` 把官方原句写反：官方明写
  「if you pass the value 0 in SurrogateTuple, the program will crash because 0 is no
  valid pointer」，原记录误写成「代理值为 0 的元素不产生对象」，属崩溃级误导，已改为
  如实警示；
- **D2（部分采纳）** 移除 `intersection_region_contour_xld`：官方输出是被命中区域切出的
  轮廓段，与输入逐条无对应。`local_max_contours_xld` 保留：它与已接受的 `select_shape`
  同型（输出元素取自输入、不新增不合并），`output_rule` 已改为如实说明「官方未承诺
  输出顺序与输入一致」；
- **D3（不采纳，改为口径澄清）** 盲审认为 5 条 `control_tuple` 记录不满足 B 类。规格
  `implementation decisions` 明确要求知识覆盖「输入类型、参数广播、数量约束」，
  `mode` 词表本身含 `control_tuple`，user story 7 要求区分「对象数组」与「控制元组」；
  这 5 条的参数表均带 `-array` 标注，属 B 类，故保留。报告 §2 已把 B 类定义改写为
  「类型标注证明可批量输入」，并显式拆成 B1（tuple 级并行）与 B2（仅类型标注），
  不再让自述与数据脱节；B2 的证据强度在 §5 记为 UNVERIFIED；
- **D4（已修）** `map_image` 的 `output_rule` 原写「每个输入图像对应一个输出图像」，
  官方页无此句，属由类型推出的推断，已改为如实说明官方只定义了输出尺寸；
- **D5（已修）** 4 处查无实据的 `limits` 改为官方可查内容：
  `max_diameter_object_model_3d` 去掉「点数多时开销大」，改抄凸包原句；
  `get_value_matrix` 去掉「长度必须相同 / 越界报错」，改为官方 `Restriction: Row >= 0`；
  `interpolate_scattered_data` 去掉「Row 与 Column 长度必须一致」；
  `intersect_lines_of_sight` 去掉「四个坐标元组长度必须一致」，保留官方 Attention
  的超心镜头限制；
- **D6（已修）** 报告 §1 的「10 项」改为实测的 11 项。

记录数 80 → 79，无记录算子 119 → 120，`parallel` 中 `not_parallelized` 19 → 18，
`iconic_object_array` 63 → 62；§1/§2/§3/§4/§5/§6/§7 全部同步。

**第三轮独立盲审**（以 review_failed 返回 D1–D4）后继续修复，最终 78 条：

- **D1（严重，已修）** 一大批记录的 `output_rule` 断言了「输入与输出按下标一一对应」，
  但对应官方页面并无任何数量或顺序原句。已改为如实表述「官方只声明该参数可传数组，
  未说明多项输入时输出与输入的对应关系」。逐条回读后最终分布：47 条用统一如实表述、
  8 条直接断言「按下标对应」（`hamming_distance`、`hamming_distance_norm`、`inner_circle`、
  `invert_image`、`json_to_dict`、`junctions_skeleton`、`line_orientation`、
  `max_diameter_object_model_3d`）、5 条只照抄 `Number of elements: X == Y`、
  18 条照抄官方原句、说明语义或明确声明无固定关系；
- **D1 的连带修正（已修）** 统一话术覆盖过程中，`integer_to_obj`、`line_orientation`、
  `line_position` 三条被误改为「官方未说明对应关系」，而这三页官方确有关联表述，属反向
  失真。已按官方原文逐条恢复：`integer_to_obj` 抄「All surrogates of objects passed in
  SurrogateTuple are stored as objects」；`line_orientation` 抄「In this case Phi is, of
  course, also a tuple and contains the corresponding orientations」；`line_position` 抄
  「In this case the output parameters, of course, are also tuples」并注明官方未逐字声明
  顺序；
- **D2（已修）** `map_image` 的 `limits` 写「官方示例只处理一张图」，官方页面其实
  没有示例段，已改为「官方页面没有示例段」；
- **D3（已修）** `get_value_matrix` 的 `limits` 原写「越界报错」，官方只有
  `Restriction: Row >= 0 且 Column >= 0`，已改为官方限制原文；
- **D4（已修）** 2 处 `mode` 与记录语义不符：`get_training_components` 输出是按模型
  内部构件枚举结果、与输入选择无下标对应，按聚合口径**移除**；
  `integer_to_obj` 的输入是控制元组（pointer 代理值）而非图标对象数组，
  `mode` 由 `iconic_object_array` 改为 `control_tuple`。

记录数 79 → 78，无记录算子 120 → 121，`parallel` 中 `not_parallelized` 18 → 17，
`iconic_object_array` 62 → 61，有案例仍为 21（移除的条目无案例）；§1/§2/§3/§4/§5/§6/§7
与 `shard-07.jsonl` 文件头注释全部同步。
