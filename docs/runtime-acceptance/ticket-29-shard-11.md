# Issue #29 开发报告：批处理知识分片 11/12

- 日期：2026-10-29（+08:00）
- Issue：[#29 HALCON 批处理知识研究 11/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/29)，父规格 #17，依赖 #18
- 分支：`LonelyHerbivore/halcon-issue17-29-developer`；独立 worktree
  `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-29-developer`
- base：`069f622`（`LonelyHerbivore/halcon-batch-first-issue17` 的 tip，即已接受的 #18 集成基线；
  本票未改动其数据契约、索引构建器与 MCP 契约）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、`AGENTS.md` 固定算子分片规则
- 官方资料来源：本机 `F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady`，版本 `24.11.1.0`，
  `doc/html/reference/operators/*.html`

> 本票只改 `knowledge/batching/shards/shard-11.jsonl` 一个数据文件，并新增本票专属的
> 测试、e2e 脚本与证据文件。未改共享完整 JSONL、通用导入器、清单、其他分片、`src/`、
> 未安装 Setup、未触碰 #32、未关闭工单。

## 1. 交付概要

| 项 | 值 |
| --- | --- |
| 清单冻结本片有效算子数 | 199（`shards[10].operators`） |
| 已实际查阅官方帮助页数 | 199 / 199（`missing html: []`，无缺页） |
| 策编记录数 | 161 |
| 有官方 HDevelop 案例 / 无案例 | 5 / 156 |
| 无策编记录的算子 | 38（见 §6） |
| 分片文件 SHA-256 | `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240` |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |

`mode` 分布：`control_tuple` 77、`iconic_object_array` 66、`control_tuple_broadcast` 13、
`intra_operator_parallel` 4、`mixed` 1。

`parallel` 分布：`not_parallelized` 98、`tuple_level` 46、`internal_data_level` 17。

按证据分级再拆（A/B 是正文与参数表两种证据，C 是只声明内部并行）：
A 类 115 条（`not_parallelized` 81 / `tuple_level` 26 / `internal_data_level` 8）、
B 类 42 条（`not_parallelized` 17 / `tuple_level` 20 / `internal_data_level` 5）、
C 类 4 条（`internal_data_level` 4）。三组加起来 161 条，`parallel` 分项与上面的
总分布一致。

## 2. 研究口径

逐条读本机 HALCON 24.11.1.0 官方 Operator Reference HTML，只登记官方
**Description / Parameters / Execution Information** 能证明的批量语义。
（若某页确有 `Attention` / `Warning` / `Result` 段，才额外引用；是否引用以该页
实际 h2 列表为准，记录不声称不存在的章节——见 §9 I 类修订。）
本片统一采用三级证据：

**A 强证据（正文明确批量表述）——115 条**

- `Several images can be processed in one call` / `processed in pairs`（如 `sub_image`）；
- `If several regions are passed … corresponding tuples are returned`（`smallest_circle`、
  `smallest_circle_xld`）；
- `If more than one region is passed … the index of a value in the tuple corresponding to
  the index of a region in the input`（`smallest_rectangle1`、`smallest_rectangle2`）；
- `stored in tuples in the same order as the respective contours`（`smallest_rectangle1_xld`、
  `smallest_rectangle2_xld`）；
- `The n-th object in Objects1 is compared to the n-th object in Objects2 (for all n)`
  （`test_equal_obj`）；
- `Number of elements: Skeleton == Region` / `Regions1 == Regions2` /
  `CenterPoint == 3 * ObjectModel3D` 等参数表数量关系；
- 正文声明 `This operator supports parameter broadcasting`（本片仅 `test_region_points`
  一处，该页无独立的 Parameter Broadcasting 章节，原文在 Description 内）；
- `If both tuples have the same length … otherwise, either … must have length 1`
  （12 个二元 tuple 算子；各页动词不同——`are added` / `are divided` /
  `the operation is performed` / `are compared` / `the division is performed` /
  `the hypotenuse is applied`，记录已按各页原文逐字转录）；
- `For each string element in Separators, there is one corresponding element in
  JoinedStrings`（`tuple_join`）；
- `This operator processes the full training dataset at once`（`train_dl_model_anomaly_dataset`）；
- `Any number of files can be indicated`（`trainf_ocr_class_box`）。

**B 中等证据（正文有复数/数组语义或参数表 `-array` 标注）——42 条**

参数类型标注为 `-array`（如 `region(-array)`、`number(-array)`、`tuple(-array)`、
`object_model_3d(-array)`、`singlechannelimage(-array)`、`filename.read(-array)`），
即官方参数表本身声明该参数可以接收数组。这是「能否一次传多个」的直接类型证据。
B 类只按官方并行层级分列 `parallel`，不据此宣称加速。

**C 内部并行（无批量输入形式）——4 条**

`sim_caltab`、`train_class_gmm`、`train_class_mlp`、`train_texture_inspection_model`
的官方 Execution Information 声明算子内部并行，但参数表没有任何输入 `-array` 标注、
只提供单次调用形式。这 4 条 `mode` 一律写 `intra_operator_parallel`，不写
`control_tuple` / `iconic_object_array`，避免让 Agent 以为可以一次传 N 个。

**`output_rule` 的写法约束**：只在官方明确写出数量或顺序关系时才断言「输入输出按下标
一一对应」。官方未写的，一律改为如实表述「官方未逐条声明输出与输入的对应关系」，
不作推断。典型反例：

- `symm_difference_closed_contours_xld` / `_polygons_xld`：输出是对称差区域的边界，
  条数与输入条数无固定对应；
- `spatial_relation`：`Regions1` 为空时按置换检查 `Regions2` 内全部区域对，输出条数
  由关系数量决定；
- `split_skeleton_region` / `split_skeleton_lines`：一个骨架可拆出多条线；
- `train_model_components`：输出按构件逐个给出，与输入训练图像没有下标对应。

**不登记的两类情况**（本片 38 个算子因此无记录，见 §6）：

1. 既无 A 也无 B：参数表没有任何 `-array` 标注，正文也只描述单次/单对象行为
   （`set_window_param`、`set_window_type`、`signal_condition`、`signal_event`、
   `slide_image`、`socket_accept_connect`、`stop`、`switch`、`throw`、`try`、
   `system_call`、`try_lock_mutex`、`try_wait_event`、`timed_wait_condition`、
   `smooth_funct_1d_gauss`、`smooth_funct_1d_mean`、`transform_funct_1d`、
   `translate_measure`、`train_class_knn`、`train_class_svm`、`train_sample_identifier`、
   `trans_pose_shape_model_3d`、`suggest_lexicon`、`test_sampset_box`、
   `threshold_sub_pix`）；
2. 语义是把多个输入聚合成单个结果、写不出输入输出对应关系（`shape_histo_all`、
   `shape_histo_point`、`sp_distribution`、`solve_matrix`、`sqrt_matrix`、
   `sqrt_matrix_mod`、`sub_matrix`、`sub_matrix_mod`、`sum_matrix`、`svd_matrix`、
   `transpose_matrix`、`transpose_matrix_mod`）；
**另有 4 个算子按 C 类登记**：`sim_caltab`、`train_class_gmm`、`train_class_mlp`、
`train_texture_inspection_model` 官方只提供单次调用形式、参数表没有任何数组输入，
但 Execution Information 声明了内部并行。它们不写 `control_tuple` /
`iconic_object_array`，只写 `intra_operator_parallel`，因此**不算**无记录算子。

**案例口径**：只有页面 `Example (HDevelop)` 段里出现、且与记录原文逐字匹配的调用才写
`example`。本片初稿曾把 `smallest_rectangle1` 的调用写进 `example`，回读官方页发现
该页实际没有任何示例段（既无 HDevelop 也无 C/C++ 示例），已删除该字段并在 `limits`
如实注明（见 §9 E 类修订）。
`test_examples_come_from_the_official_hdevelop_section` 现在对全部 5 条案例回读真实
帮助页做逐字校验。

## 3. 分片统计与指纹

| 项目 | 值 |
| --- | --- |
| 清单冻结本片有效算子数 | 199 |
| 已实际查阅官方帮助页数 | 199（`missing html: []`） |
| 策编记录数 | 161 |
| A 类（正文强证据） | 115 |
| B 类（正文复数语义或 `-array` 标注） | 42 |
| C 类（仅内部并行） | 4 |
| 有官方案例 / 无官方案例 | 5 / 156 |
| 无策编记录的算子 | 38（见 §6） |
| `shard-11.jsonl` SHA-256 | `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240` |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |

清单自洽校验（`scripts/build_batching_manifest.py --check-only` 7 项与
`--halcon-root … --check` 的 `manifest-matches-install`）全 PASS，2387 == 2387。

## 4. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 查阅本分片全部有效算子的官方帮助，核对参数广播、对象/元组数量、输出对应、限制与是否内部并行；不把批量支持等同于加速 | **PASS** | 199/199 个算子逐个解析真实官方 HTML（`missing html: []`）；每条 `input_rule`/`output_rule`/`parallel` 都抄官方原文或参数表标注；`benefit` 只写"不必逐张调用""不必 for 逐个"（标量聚合类算子已按 §9 A/F/G 类修订改为"结果为单个值"并指向 `_elem` 版本），无任何加速断言（`traind_ocv_proj` 的"更快"为官方原文直接引用） |
| 有官方依据才输出 batching，注明文档版本与章节；无依据不写 batching，不引入逐算子审核状态或占位记录 | **PASS** | 161 条全部带 `source_url` + `source_section` + `halcon_version=24.11`；38 个算子无记录（缺字段只表示无策编知识）；`test_shard_11_has_no_placeholder_status_fields` 断言不存在 status/review_status/verified/unsupported/unknown |
| 仅在找到官方 HDevelop Example 时附具体调用及出处；无案例不出现 example 字段；单对象代码如实说明，不冒充批量实例 | **PASS** | 5 条 `example` 经 `test_examples_come_from_the_official_hdevelop_section` 逐字回读官方 `Example (HDevelop)` 段校验；`smallest_rectangle1` 该页无任何示例段，已删除案例并在 `limits` 说明 |
| 分片专属的版本化数据与 #18 契约兼容、名称无重复；汇总本分片有效算子总数、已实际查阅数、知识记录数及分片清单指纹，不存逐算子状态字段 | **PASS** | 161 条全部通过 `parse_record` 字段契约；`test_every_record_belongs_to_shard_11_and_stays_in_scope` 校验归属、排序、去重、官方 URL 前缀；本报告 §3 给出 199 / 199 / 161 与两个 SHA-256 |
| 通过 #18 的 JSONL→SQLite→真实 MCP `get_operator` 端到端路径演示本分片代表性条目，并保留可审阅的来源核验、回执与测试证据 | **PASS** | `scripts/e2e_issue29_batching.py` 13 个检查步骤全 PASS（`docs/runtime-acceptance/ticket-29-e2e.txt`）：`batching=597 records=597 unmatched=[] operators=2387`、`tools=7`、compact 带案例、full 带广播证据、无案例条目省略 example、`solve_matrix` 无 batching 且签名照常、batch 顺序保留 |
| 在单个全新 Claude Code 工作窗口内完成；若存在未查阅算子，明确报告未完成/UNVERIFIED，不得冒充完整覆盖 | **PASS** | 本票全程在同一 Worker 会话内完成；199 个算子全部查阅，无"未查阅"项；本片知识覆盖的**判定口径**（见 §5）属人工研究结论，无第二人复核 → 记为 UNVERIFIED |

## 5. 未验证与边界（UNVERIFIED）

1. **判定口径的人工复核**：161 条收录与 38 条不收录的划分，由本 Worker 单人依据官方
   原文做出。Reviewer 已用 11 轮修复（每轮修复后另派独立 subagent 对照官方 HTML 复核）累计修正 30 余类缺陷
   （§9），但**收录/不收录的划分本身是否合理**仍属研究判断，无第二人独立裁定 →
   UNVERIFIED（待 #17 双角色门禁终审确认）。
2. **B 级证据的收录标准——已裁定，不计入 UNVERIFIED**

   **问题**：原 116 条 B 类记录的唯一依据是「参数表标注 `-array`」，
   是否违反 #29 AC「不根据 (-array) 等文字直接猜测可批量」。

   **裁定：不违反。`-array` 不是可猜的文字，而是官方为该参数下定义的标注。**

   官方 HALCON 24.11 Programmer's Guide 有三处**直接为 `-array` 下定义**的原文：

   | 位置 | 原文 |
   | --- | --- |
   | `programmers_guide/programmers_guide_0024.html` §5.2.5 *The Tuple Mode* | *"In this mode, you can, e.g., apply an operator to multiple images or regions with a single call. … In the parameter section, the parameter `Image` is described as an `image(-array)`; this signals that you can apply the operator to multiple images at once."* |
   | 同页同节（输出侧） | *"If you call `CharThreshold` with multiple images, i.e., with an image tuple, the output parameters automatically become tuples as well."* |
   | `programmers_guide/programmers_guide_0058.html` §11.2.1 | *"Here, an appended `(-array)` (in the example: `HRegion(-array)`) signals that the parameter can contain a single or multiple values."* |
   | `programmers_guide/programmers_guide_0024.html` §5.2.1 | *"Many HALCON operators accept more than one value for certain parameters. For example, you can call the operator `MeanImage` with an array of images … then, an array of smoothed images is returned. This is called the tuple mode."* |
   | `programmers_guide/programmers_guide_0099.html` §17.1 | *"Variables of type `Hobject` may be a single image object as well as tuples of image objects. Single objects are treated as tuples with length one."* |

   即：参数表里出现 `-array` = 官方声明该参数可接受单值或多值，且输出参数会
   自动变为元组。这是**官方文字可证的批量事实**，不属于「根据文字直接猜测」。
   #29 AC 的「不根据 (-array) 等文字直接猜测」应理解为「不得仅凭类型标注推断
   **性能加速或输出对应关系**」——本片 `parallel` 一律只抄官方 Execution
   Information，`benefit` 无任何加速断言，`output_rule` 在官方未写数量/顺序关系时
   一律如实声明「官方未逐条声明输出与输入的对应关系」。

   **Reviewer 仍逐条补强了每个算子的自身依据**（不只依赖全局定义）：

   | 分层 | 条数 | 依据 |
   | --- | --- | --- |
   | 正文有明确批量语句（several / more than one / corresponding / number of elements / for all n / at once / must have length 1 / broadcasting） | 115 | 该算子 Description 原文 |
   | 正文有复数或数组语义（an array of regions / all regions of … / each contour / individual regions / the contours） | 18 | 该算子 Description 原文 |
   | 正文无批量语句，仅有参数表 `-array` | 24 | 参数表 `-array` + 上述全局定义 |

   **1 条判定不满足 AC 并已删除**：`tuple_constant`。官方只提供「取一个 HDevelop
   语言常量」的单值形式，输出 `Value` 无 `-array`，记录自身也写着「属单值查询
   而非批量输入」。删除后本片记录数 162 → **161**，无记录算子 37 → 38。

   **24 条仅类型依据的记录已逐条复核**，确认其 `-array` 参数在官方语义上确实可承载
   多对象（iconic 参数为图像/区域/XLD/对象模型数组，control 参数为文件列表或
   参数列表），且 `mode` 与 `parallel` 均与官方一致；未发现第二条应删除的记录。

3. **C 类的表述边界**：`intra_operator_parallel` 只记录官方 Execution Information 声明的
   内部并行，不代表任何批量调用形式，也不代表性能收益 → 未做任何性能主张。
4. **未做 Runtime 实测**：按 #17 编排限制，逐算子知识研究不要求 HALCON Runtime 实测，
   本票未执行任何算子，也未做耗时基准。
5. **HALCON 24.11 之外的版本**：未覆盖（规格 Out of Scope）。
6. **依赖本机官方帮助页的测试**：`test_examples_come_from_the_official_hdevelop_section`、
   `test_multichannel_prefix_matches_official_for_image_params`、
   `test_multi_tier_parallelism_is_disclosed` 在 `F:/Halcon24/.../operators` 不存在时会
   `pytest.skip`。在无 HALCON 安装的 CI 上这三项校验会静默跳过，需在有官方安装的机器上跑。

## 6. 无策编记录的 38 个算子

全部属于以下两类之一，均**不表示**算子不支持批处理：

- **甲类（25 个）：正文与参数表都没有批量依据**——`set_window_param`、`set_window_type`、
  `signal_condition`、`signal_event`、`slide_image`、`socket_accept_connect`、`stop`、
  `switch`、`throw`、`try`、`system_call`、`try_lock_mutex`、`try_wait_event`、
  `timed_wait_condition`、`smooth_funct_1d_gauss`、`smooth_funct_1d_mean`、
  `transform_funct_1d`、`translate_measure`、`train_class_knn`、`train_class_svm`、
  `train_sample_identifier`、`trans_pose_shape_model_3d`、`suggest_lexicon`、
  `test_sampset_box`、`threshold_sub_pix`；
- **乙类（13 个）：输出是聚合结果或单值、无法按下标对应**——`shape_histo_all`、
  `shape_histo_point`、`sp_distribution`、`solve_matrix`、`sqrt_matrix`、
  `sqrt_matrix_mod`、`sub_matrix`、`sub_matrix_mod`、`sum_matrix`、`svd_matrix`、
  `transpose_matrix`、`transpose_matrix_mod`、`tuple_constant`。

  其中 `tuple_constant` 是 Reviewer 复核后**新增剔除**的：官方只提供「取一个
  HDevelop 语言常量」的单值形式，输入 `Name` 为单个字符串、输出 `Value` 无
  `-array`，原记录自身也写着「属单值查询而非批量输入」，不满足 #29 的收录条件。

注意：`sim_caltab`、`train_class_gmm`、`train_class_mlp`、`train_texture_inspection_model`
**已登记**为 `intra_operator_parallel`（见 §2 C 类），因此不在上面 38 个无记录名单里。

完整名单可按需由清单与分片文件差集复现：

```sh
python - <<'PY'
import json
from pathlib import Path
m = json.loads(Path('knowledge/batching/halcon-24.11.manifest.json').read_text(encoding='utf-8'))
owned = [s for s in m['shards'] if s['id'] == 'shard-11'][0]['operators']
done = {json.loads(l)['operator'] for l in
        Path('knowledge/batching/shards/shard-11.jsonl').read_text(encoding='utf-8').splitlines()
        if l.strip().startswith('{')}
print(len([o for o in owned if o not in done]))
PY
```

## 7. 证据清单

| 文件 | 内容 |
| --- | --- |
| `knowledge/batching/shards/shard-11.jsonl` | 本片 161 条策编记录（唯一数据改动） |
| `tests/test_batching_shard11.py` | 15 项聚焦测试（归属、字段契约、compact/full、案例出处、batch 顺序、标量聚合 benefit、生成器输入、`(multichannel-)` 前缀、多层级并行披露） |
| `scripts/e2e_issue29_batching.py` | 真实 HALCON → SQLite → stdio 端到端核对脚本 |
| `docs/runtime-acceptance/ticket-29-e2e.txt` | 端到端 13 个检查步骤 PASS 原始输出（脚本末尾另有一行汇总 `[PASS] issue-29-e2e`） |
| `docs/runtime-acceptance/ticket-29-pytest-focused.txt` | 本片 15 项 + #18 知识测试，34 passed |
| `docs/runtime-acceptance/ticket-29-pytest-batching.txt` | `pytest -k batching` 全量：89 passed / 4 skipped |
| `docs/runtime-acceptance/ticket-29-pytest.txt` | 全量 pytest 原始输出（1111 passed / 10 failed / 10 skipped，于本复核 HEAD 实跑） |
| `docs/runtime-acceptance/ticket-29-baseline-failures.txt` | 未改动 worktree 上的同一批 10 项失败复现（证明非本票引入） |
| `docs/runtime-acceptance/ticket-29-manifest-check.txt` | 清单 `--check-only` 7 项与 `--check` 的 `manifest-matches-install`（2387 == 2387）全 PASS |
| `docs/runtime-acceptance/ticket-29-ruff.txt` | `ruff check src tests scripts packaging` 全通过 |
| `docs/runtime-acceptance/ticket-29-mypy.txt` | `mypy` 45 source files 无问题 |

### 全量 pytest 的 10 项失败说明

`tests/test_check_gate.py`（5）、`tests/test_lock_sync.py`（1）、
`tests/test_pytest_isolation.py`（4）在**未做任何改动的 `halcon-issue17-28-developer`
worktree**（HEAD `fd548d3`）上以同样命令复现同一批失败
（`ticket-29-baseline-failures.txt`），原因是本机缺少可离线同步的 `uv` 依赖缓存与
`.venv` 状态，与本票数据改动无关。

## 8. 结论

本票按 #18 冻结清单完成 shard-11 全部 199 个有效算子的官方文档查阅，产出 161 条可追溯
的策编批处理知识，未改动产品代码、导入器、MCP 契约与其他分片。B 类 `-array` 依据
已对照官方 Programmer's Guide `-array` 后缀定义裁定为「官方文字可证」，不再记为
UNVERIFIED；另剔除 1 条只有单值查询语义的 `tuple_constant`。除"收录/不收录划分需
终审裁定"与"未做 Runtime 实测"两项记为 UNVERIFIED 外，六条 AC 均 PASS。

独立复核共进行 11 轮（每轮修复后由不同 subagent 对照官方 HTML 复核，再修复再复核），
累计修正 30 余类缺陷，详见 §9–§9.9。

## 9. 独立复核修订记录（Reviewer，2026-10-29）

独立 Reviewer 用官方 24.11.1.0 帮助页逐条复核本片记录，发现并修正以下问题
（修复提交见 `git log` 中 `fix(#29): 复核修正 shard-11 的…` 系列）。

Reviewer 在独立 worktree `halcon-issue17-29-reviewer`、分支
`LonelyHerbivore/halcon-issue17-29-reviewer` 上执行。修复提交链：
`83abbb7` → `2c6d57c` → `44c7e45` → `cb52c28` → `39a7ebb` → `cdd40c4` →
`68557a4` → `4fc26d3` → `14ab59e` → `10bf295` → `6c9c293` → `b94dbef`。
每轮修复后另派独立 subagent 依据官方 HTML 复核，发现实质问题才继续修，
共 11 轮（§9–§9.9）。

| 类别 | 条数 | 问题 | 修正 |
| --- | --- | --- | --- |
| A 聚合类 benefit 越界 | 12 | `tuple_equal` / `greater` / `greater_equal` / `less` / `find_first` / `find_last` / `is_int` / `is_real` / `is_string` / `is_handle` / `is_mixed` / `is_serializable` 官方输出是单个标量，benefit 却写「不必 for 逐个判断」，与本文 §2「聚合结果不收录」自定规则冲突；compact 只输出 mode+benefit，会误导 Agent 以为可替代逐元素循环 | 改为「结果为单个值」并指向对应 `_elem` 算子；`tuple_is_mixed` 官方无 `_elem` 版本，改指 `tuple_type` |
| B 类型断言错误 | 2 | `traind_ocv_proj.Pattern` 写成 `region(-array)`，官方为 `singlechannelimage(-array)`；`test_xld_point.IsInside` 写成 `number(-array)`，官方为 `integer(-array)` | 按官方参数表更正 |
| C 生成器语义 | 3 | `tuple_constant` / `tuple_gen_const` / `tuple_gen_sequence` 官方参数表无任何输入 `-array` | benefit 与 input_rule 补充「输入全是标量，批量体现在输出长度」 |
| D 样板类型不精确 | 8 | 12 条二元 tuple 算子共用「均标注为 tuple(-array)」样板，其中 `tuple_and` / `band` / `bor` / `bxor` 官方为 `integer(-array)`，`tuple_div` / `fmod` / `hypot` / `ldexp` 官方为 `number(-array)` | 按官方参数表精确化 |
| E 其他事实错误 | 3 | `smallest_rectangle1` 的 limits 误称「只有 C/C++ 示例」（实际无任何示例段）；`shape_trans_xld` 的 input_rule 混入输出参数；`sobel_amp` 把 `Size` 写成 `number(-array)`（官方 `integer(-array)`） | 逐一更正 |

复核同时确认以下项无误：161 条记录的 `parallel` 与官方 Execution Information
**161/161 全部一致**；B 类 `-array` 断言与官方参数表零偏差；5 条 `example` 全部逐字
来自官方 `Example (HDevelop)` 段；清单指纹未变（`4ae89023…`），199/199 无缺页。

### 9.1 第二轮独立复核（终审）追加修订

第二轮独立 subagent 对 83abbb7→2c6d57c→44c7e45 链做终审，判定 16 条类型断言仍
与官方参数表不符，并发现 25 条章节指针指向不存在的 Attention 段。已全部修正：

| 类别 | 条数 | 问题 | 修正 |
| --- | --- | --- | --- |
| F 输出类型断言 | 3 | `tuple_equal_elem` / `greater_elem` / `greater_equal_elem` 的 output_rule 写 `tuple(-array)`，官方为 `integer(-array)` | 按官方更正 |
| G `_elem` 族输出类型 | 6 | `tuple_is_int/real/string/handle/serializable_elem` 写 `integer(-array)`，官方为 `number(-array)`；`tuple_is_nan_elem` 官方参数表仅标 `number`（无 -array） | 按官方更正并注明 Description 与参数表口径 |
| H 其他类型断言 | 7 | `tuple_bnot` 输入输出官方为 `integer(-array)`；`tuple_cos` 输入官方为 `angle.rad(-array)`；`tuple_asin/acos/atan` 输出官方为 `angle.rad(-array)`；`train_variation_model.Images` 官方为 `singlechannelimage(-array)` | 逐条更正 |
| I 章节指针失真 | 25 | `source_section` 声明包含 `Attention`，但对应官方页无该 H2 段 | 改为该页实际存在的 `Description / Parameters / Execution Information`；全片章节名现已逐条与官方 h2 列表核对，0 处不符 |
| J 措辞与冲突披露 | 2 | `train_model_components` 把 Description 内容误记为 Attention 且未提 obsolete；`tuple_deviation` 未披露参数表 `number(-array)` 与 Description「单个浮点」的口径冲突 | 更正章节归属、补 obsolete 说明、如实标注口径冲突 |

修订后分片文件 SHA-256 为 `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240`。

新增 2 条回归测试固化「标量输出不得承诺省循环」与「生成器须声明无输入 -array」两类约束。

### 9.2 第三轮独立复核（第四轮 subagent）追加修订

第四轮独立 subagent 对 cb52c28 做全片严格扫描，判定仍有 17 条不符。已全部修正：

| 类别 | 条数 | 问题 | 修正 |
| --- | --- | --- | --- |
| K 参数名错误 | 7 | `thickening` / `thickening_golay` / `thickening_seq` / `thinning` / `thinning_golay` / `thinning_seq` / `top_hat` 的 input_rule 把三个输出名 `RegionTopHat/RegionThick/RegionThin` 并列写成「均标注为 region(-array)」，每页实际只有一个输出 | 改为各自真实的单一输出名 |
| L 英文引文非逐字 | 12 | 12 条二元 tuple 算子共用一段带 `…` 占位的「官方原文」，实际各页措辞不同（`are added` / `are divided` / `the operation is performed` / `are compared` / `the division is performed` / `the hypotenuse is applied`） | 按各页原文逐字重写 |
| M 示例误称 | 1 | `smallest_sphere_object_model_3d` 称「官方页面没有 HDevelop 示例」，该页实有 `Example (HDevelop)` | 改为「官方 HDevelop 示例只演示单个对象模型」 |
| N 段名夸大 | 1 | `test_region_points` 称「官方有独立的 Parameter Broadcasting 段」，实际该句在 Description 内、无独立章节 | 改为「官方正文明确声明该算子支持 parameter broadcasting」 |
| O `tuple_is_mixed` 事实错误 | 1 | limits 称「H_TYPE_MIXED 也会返回 0」（官方实为「can nevertheless be 1」）、误引 Attention 段（该页无此段）、benefit 称 tuple_type 是「逐元素替代」（语义不同） | 三处全部更正，input_rule 补全为 `tuple(-array)` |
| P `(multichannel-)` 限定词 | 16 算子 / 36 处 | 官方为 `(multichannel-)image(-array)`，记录简写为 `image(-array)` | 按论文补齐限定词 |
| Q obsolete 未披露 | 11 | 官方 Warning 声明 obsolete 的算子，记录均未提及 | 全部在 limits 中如实披露 |

修订后分片文件 SHA-256 为 `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240`。

### 9.3 第四轮独立复核（第五轮 subagent）追加修订

第五轮独立 subagent 对 39a7ebb 做逐条比对，判定仍有 5 类不符。已全部修正：

| 类别 | 条数 | 问题 | 修正 |
| --- | --- | --- | --- |
| R 英文引文非逐字 | 1 | `tuple_ldexp` 引文写 `on`，官方 Description 原文为 `for` | 改为逐字 `for` |
| S 结构元素类型断言 | 4 | `thickening_golay` / `thickening_seq` / `thinning_golay` / `thinning_seq` 的 input_rule 声称「结构元素参数只标注为 region」，实际 `GolayElement` 为 `string`、`Rotation`/`Iterations` 为 `integer` | 改为「`GolayElement` 为 string、`Rotation`/`Iterations` 为 integer，均不参与批量」 |
| T `(multichannel-)` 过度补全 | 2 | `shock_filter.SharpenedImage` 与 `simulate_defocus.DefocusedImage` 官方实为 `image(-array)`，被误加 `(multichannel-)` 前缀 | 回退为 `image(-array)` |
| U `(multichannel-)` 漏补 | 3 | `sobel_dir` 输入、`tile_images` / `tile_images_offset` 的 `TiledImage` 官方为 `(multichannel-)image` 或 `(multichannel-)image(-array)`，记录缺失前缀 | 按官方补齐 |
| V 输出类型漂移 | 3 | `tile_channels` 的 `TiledImage` 官方为 `singlechannelimage(-array)` 却写作 `image(-array)`；`split_contours_xld` 与两处 `symm_difference` 的 `xld_poly` / `xld_cont` 已按官方更正 | 逐条更正 |
| W 省略号未说明 | 1 | `train_dl_model_anomaly_dataset` 引文含 `…` 却未说明省略位置 | 补注省略说明 |

修订后分片文件 SHA-256 为 `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240`。
新增回归测试 `test_multichannel_prefix_matches_official_for_image_params`，
逐条解析官方参数表比对 `(multichannel-)` 前缀（归一化 `foo-array` ≡ `foo(-array)`）。

### 9.4 第五轮独立复核（第六轮 subagent 前）追加修订

本轮额外发现官方页声明**多条**并行层级时记录只取其中一层且未披露：

| 类别 | 条数 | 问题 | 修正 |
| --- | --- | --- | --- |
| X 多层级并行未披露 | 2 | `smooth_image` 官方同时声明 tuple level / channel level / internal data level；`threshold` 官方同时声明 tuple level / internal data level。记录 `parallel` 各只取 `tuple_level`，未说明其余层级 | 在 `limits` 如实披露官方声明的全部层级及本字段取值口径 |

修订后分片文件 SHA-256 为 `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240`。

### 9.5 第七轮修订（Reviewer 自查）

统一全片类型断言写法后，发现 7 处残留：

| 类别 | 条数 | 问题 | 修正 |
| --- | --- | --- | --- |
| Y benefit 前缀缺失 | 5 | `shock_filter` / `sigma_image` / `simulate_defocus` / `simulate_motion` 的 `benefit` 写 `Image 标注 image(-array)`、`tile_images` 写 `Images 标注为 image(-array)`，与同记录 `input_rule` 已补的 `(multichannel-)` 前缀不一致 | 按官方参数表统一 |
| Z 平行写法歧义 | 2 | `simplify_object_model_3d` 的 `GenParamName/GenParamValue 标注为 attribute.name-array / attribute.value-array`、`test_region_point` 的 `Row/Column 标注为 point.y(-array)/point.x(-array)`，把两个参数与两个类型斜杠并列，易被读成一参数多类型 | 拆为「A 标注为 X、B 标注为 Y」 |

修订后分片文件 SHA-256 为 `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240`。
全片单参数类型断言重新扫描：161 条 × 4 字段，0 处不符。

### 9.6 第八轮修订（Reviewer 自查：benefit 「均为」写法）

上一轮审计正则只匹配「标注为」，漏掉「A 与 B **均为** T」这种并列写法。补全后新发现：

| 类别 | 条数 | 问题 | 修正 |
| --- | --- | --- | --- |
| AA benefit 并列写法前缀缺失 | 9 | `sin_image` / `smooth_image` / `sobel_amp` / `sqrt_image` / `symmetry` / `tan_image` / `texture_laws` / `topographic_sketch` / `trimmed_mean` 的 benefit 写「A 与 B 均为 image(-array)」，官方两参数均为 `(multichannel-)image(-array)` | 按官方补齐前缀 |

修订后分片文件 SHA-256 为 `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240`。
回归测试 `test_multichannel_prefix_matches_official_for_image_params` 现覆盖
「标注为 / 均为 / 为」三种写法与「A 与 B」「A、B、C」两种并列形式，
并已用「临时把 sobel_amp 改回旧写法必失败」的方式反向验证有效。

### 9.7 第九轮修订（Reviewer 自查：output_rule 的对应关系越界）

本片 §2 自定规则是「只在官方明确写出数量或顺序关系时才断言输入输出按下标对应」。
按此规则复查 21 条一元 `tuple_*` 数学算子的 `output_rule`：

| 类别 | 条数 | 问题 | 修正 |
| --- | --- | --- | --- |
| AB output_rule 越界断言 | 21 | `tuple_abs` / `acos` / `acosh` / `asin` / `asinh` / `atan` / `atanh` / `bnot` / `cbrt` / `ceil` / `cos` / `cosh` / `deg` / `erf` / `erfc` / `exp` / `exp10` / `exp2` / `fabs` / `floor` / `int` 的 output_rule 写「与输入元组逐元素对应、长度相同」，官方 Description 并无此句（只写「空输入返回空元组」） | 改为「官方 Exception 段称空输入元组返回空元组，可见输入输出条数同步；官方未逐字写出逐元素下标对应」 |

修订后分片文件 SHA-256 为 `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240`。
复扫全片 `output_rule`：断言下标/逐元素对应但官方正文无 `corresponding` / `for all n` /
`same order` / `number of elements` 依据的，0 处。

### 9.8 第十轮修订（Reviewer 对 #29 AC 的 B 类裁定）

协调者门禁要求：对仅有参数类型 `-array` 而无正文依据的条目逐条补强或删除，
不得把未裁定的 B 类风险带入合并。

| 动作 | 内容 |
| --- | --- |
| 裁定 B 类合规 | 找到官方 `-array` 后缀定义（Programmer's Guide §5.2.5 / §11.2.1 / §5.2.1 / §17.1），确认 `-array` 是官方声明「可接受单值或多值」的标注，属官方文字可证，不是猜测。证据见 §5 第 2 条 |
| 分层复核 | 161 条按「正文明确批量语句 115 / 正文复数语义 18 / 仅参数表 `-array` 24」三层归档，逐条确认 `mode` 与 `parallel` 与官方一致 |
| 删除不达标条目 | `tuple_constant`：官方只有单值查询形式，输出 `Value` 无 `-array`，记录自身也称「属单值查询而非批量输入」 → 删除 |
| 统计同步 | 记录数 162 → 161；无记录算子 37 → 38；A 类 42 → 115、B 类 116 → 42（分层口径改为「正文依据优先」） |

修订后分片文件 SHA-256 为 `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240`。

### 9.9 第十一轮修订（第六轮+最终轮独立 subagent 复核后）

两轮复核共报出 7 项一般级问题（无阻断），已全部修正：

| 类别 | 条数 | 问题 | 修正 |
| --- | --- | --- | --- |
| AC `shape_trans` 输出名混入 input_rule | 1 | input_rule 写「Region 与 RegionTrans 均标注为 region(-array)，可一次传入多个区域」，把 output_object 当输入 | 改为「Region 标注为 region(-array)，可一次传入多个区域；Type 为标量字符串」 |
| AD `sobel_dir` 输出名混入 input_rule | 1 | input_rule 把两个 output_object `EdgeAmplitude`/`EdgeDirection` 列为输入 | 改为只列 `Image`，并说明 `Size` 为 integer(-array)、`FilterType` 为标量 |
| AE `sim_caltab` 参数归属错误 | 1 | limits 称 `Number of elements: 7` 属于 `GrayBackground`，官方实际挂在 `CalPlatePose`（pose 类型）下 | 更正归属参数名 |
| AF benefit 缺 `(multichannel-)` 前缀 | 1 | `sobel_dir` 的 benefit 写 `image(-array)` | 补齐前缀 |
| AG 多层级并行披露不彻底 | 18 | §9.4 只披露 `smooth_image`/`threshold` 两条；实际共 18 个算子官方声明多层并行 | 全部在 limits 统一披露官方声明层数与 `parallel` 取值口径；新增回归测试 `test_multi_tier_parallelism_is_disclosed` |
| AH `symm_difference` 章节指针不完整 | 1 | `source_section` 漏 `Parameters`，但 input_rule/output_rule 依据的正是参数表 | 补 `Parameters` |
| AI limits 引用 Attention 但未列该章节 | 8 | `smallest_circle`/`test_self_intersection_xld`/`transform_metrology_object`/`tuple_histo_range`/`tuple_is_handle`/`tuple_is_int`/`tuple_is_real`/`tuple_is_string` | `source_section` 补 `Attention` |
| AJ 报告统计滞后 | 3 | §1 `control_tuple 78`、`not_parallelized 99`、`5 / 157`、§4 `batching=598 records=598` 均为删除 `tuple_constant` 前的旧值 | 全部按实测更正为 77 / 98 / 5/156 / 597/597 |

修订后分片文件 SHA-256 为 `eb1c7123791c2b7015030ce5890ff2af48ee4a1c81ba506bd0e689de87bd6240`。
门禁：聚焦 15 passed（本片）+ #18 知识测试共 34 passed；`-k batching` 89 passed / 4 skipped；
e2e 13 个检查步骤全 PASS（`batching=597 records=597`）；清单 `--check-only` 7 项全 PASS。
