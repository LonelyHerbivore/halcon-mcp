# Issue #31 开发报告：整合 12 个官方批处理知识分片并发布 SQLite / MCP 回归验收

- 日期：2026-10-30（+08:00）
- Issue：[#31 整合 12 个官方批处理知识分片并发布 SQLite / MCP 回归验收](https://github.com/LonelyHerbivore/halcon-mcp/issues/31)，父规格 #17
- 分支：`LonelyHerbivore/halcon-issue17-31-developer`
- 工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-31-developer`（本票独立 worktree）
- base：`31b5b34`（`LonelyHerbivore/halcon-batch-first-issue17`，含 #18 数据契约与 #19–#30 全部分片）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、Issue #31 七条 AC、`AGENTS.md`、`docs/agents/orchestration.md`

## 1. 交付概要

把 #19–#30 的 12 份研究分片合并成**唯一版本化批处理知识源**，并完成集合对账、真实发布回归与
真实 stdio MCP 验收。本票**不改写已接受的 12 个分片内容**，只做两处有官方证据支撑的最小修正
（见 §4），其余工作是把"合并后整体"的外部行为固化成可重复的检查与测试。

新增/修改：

| 类型 | 路径 | 说明 |
| --- | --- | --- |
| 新增 | `src/halcon_mcp/knowledge/batching.py`（`audit_coverage` / `CoverageReport` / `ShardCoverage`） | 12 分片 × 冻结清单的集合对账，复用 `load_batching` 的全部结构校验 |
| 新增 | `scripts/build_batching_manifest.py --coverage` | 逐片输出「已策编/清单总数/未记录」，作为覆盖证据 |
| 新增 | `scripts/e2e_issue31_integration.py` | 真实 HALCON 全量 index update + 真实 stdio 的 25 项端到端核对 |
| 新增 | `tests/test_batching_reconcile.py` | 22 项聚焦回归（对账、唯一数据源、发布语义、查询契约、提示边界） |
| 修正 | `knowledge/batching/shards/shard-05.jsonl`（4 条） | `Characteristics of the parameter semantics` 标注为 h3 |
| 修正 | `knowledge/batching/shards/shard-10.jsonl`（3 条） | `set_bar_code_param` 的 Attention 标注为 parcat；`set_profile_sheet_of_light` 与 `set_value_matrix` 广播语义纠错 |
| 修正 | `knowledge/batching/shards/shard-09.jsonl`（1 条） | `read_image` 广播语义纠错（独立复核 31e 发现）：官方只声明多文件名逐项对应，无长度 1 广播 |
| 修正 | `tests/test_check_gate.py`（2 处） | 端到端用例的 `_run` 显式传 timeout；pytest 标记与 subprocess 超时同源，避免内层 300s 先触发 |

产品代码只新增一个只读审计函数与一个 CLI 子能力，**未改动**导入器、SQLite schema、MCP 工具契约、
Server Instructions、Tool 描述与 Runtime 分离。

## 2. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 用 #18 冻结清单与 12 分片研究覆盖证据做集合对账；无缺片、重叠、重复算子名、未处理名称或无来源记录；无批处理事实的算子不生成无意义 batching/status | **PASS** | `audit_coverage`：2387 算子 / 12 片 / 918 记录 / 0 重叠 / 0 重复名 / 0 清单外登记；`--coverage` 逐片回执；`test_frozen_manifest_and_twelve_shards_reconcile_without_gaps_or_overlap`、`test_every_record_is_registered_exactly_once_and_only_in_its_own_shard`、`test_unrecorded_operators_are_not_reported_as_unsupported`、`test_curated_source_declares_no_per_operator_status_fields` |
| 合并为唯一正式数据源；冲突/版本不一致/参数广播/案例误标经官方文档复核；有案例才存实际官方代码与出处，不补造例句 | **PASS**（含 3 处纠错） | 918/918 `source_url` 指向自身 MVTec 24.11 页面；165/165 `example` 逐字来自官方 `Example (HDevelop)` 段；81 条 `control_tuple_broadcast` 逐条对照官方正文，78 条有依据、3 条语义纠错（`set_profile_sheet_of_light`、`set_value_matrix`、`read_image`）；`test_every_record_cites_its_own_official_page`、`test_control_tuple_broadcast_records_have_official_length_semantics`、`test_source_section_nodes_exist_and_declared_levels_are_accurate` |
| 管理员 index update 发布整个知识集；数据源指纹参与幂等；仅改知识触发新版本、未变化不发布、故障不覆盖旧索引 | **PASS** | 真实 e2e：`index-update-imports-all-curated-records`（batching=918 unmatched=[]）、`index-update-idempotent`（new_version=False）、`batching-change-publishes-new-version`（content_sha 变化）、`induced-failure-keeps-old-published-version`（pointer_unchanged=True）、`index-restored-to-repo-source`；`test_unchanged_source_is_idempotent_and_change_publishes_new_version`、`test_broken_record_keeps_old_published_version`、`test_manifest_participates_in_fingerprint` |
| 真实 stdio MCP 测 get_operator 单名、batch(≤10、顺序与重复项)、compact/full、Procedure/unknown、来源与上下文体积；七工具与 Runtime 分离不变 | **PASS** | 真实 e2e 25 项全 PASS：`stdio-seven-knowledge-tools`(7)、`stdio-compact-mode-benefit-only`、`stdio-full-carries-evidence-and-source`、`stdio-full-without-official-example-omits-the-key`、`stdio-batch-order-and-duplicates-preserved`、`stdio-procedure-branch-intact`、`stdio-unknown-branch-intact`、`stdio-compact-smaller-than-full`(577 vs 5046 字节)；`test_batch_keeps_request_order_and_duplicates`、`test_batch_rejects_more_than_ten_names`、`test_seven_knowledge_tools_are_unchanged_and_runtime_stays_separate` |
| 验证 halcon_usage_guide(workflow) 简短批量优先提醒；合法 for 允许；未扩散到 Server Instructions、Tool 描述、客户端模板 | **PASS** | `stdio-workflow-guide-batch-first-with-legit-for`；`test_batch_first_hint_is_confined_to_the_workflow_topic`、`test_no_prompt_injection_in_server_instructions_or_tool_descriptions` |
| 报告记录实际覆盖、官方来源审查、真实构建命令、发布前后版本/内容指纹与 PASS/FAIL/UNVERIFIED；不做逐算子 Runtime 测试、加速承诺或硬币识别 | **PASS** | 本报告 §3–§7；未做任何逐算子 Runtime 实测与加速承诺 |
| Codex 在同一集成基线串行合并并调度重负载槽；代码审查覆盖正式集成 diff | **UNVERIFIED**（本票之外） | 合并与最终审查由协调者与独立 Reviewer 执行；本 Worker 不声明 review_passed |

## 3. 集合对账（2387 × 12 分片）

清单指纹：`halcon-24.11.manifest.json` sha256 = `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60`，76948 字节，`operator_count=2387`（与真实安装解析结果 2387 == 2387）。

| 分片 | 清单算子 | 策编记录 | 未记录 | 文件 SHA-256（前 16） | 字节 |
| --- | --- | --- | --- | --- | --- |
| shard-01 | 199 | 44 | 155 | `24db8d4ec4d0ed2d` | 35611 |
| shard-02 | 199 | 30 | 169 | `c2aee572ee5809ed` | 27425 |
| shard-03 | 199 | 42 | 157 | `13541311cfbea9b1` | 35150 |
| shard-04 | 199 | 106 | 93 | `702393520ea5a51b` | 77422 |
| shard-05 | 199 | 99 | 100 | `a11789d1b71ad8ae` | 79402 |
| shard-06 | 199 | 36 | 163 | `17c55f5843fd249d` | 34622 |
| shard-07 | 199 | 78 | 121 | `e7e648aa6c8819bc` | 70518 |
| shard-08 | 199 | 82 | 117 | `6edeadf02142dbd4` | 65629 |
| shard-09 | 199 | 51 | 148 | `5f55a46a76c019d0` | 57307 |
| shard-10 | 199 | 93 | 106 | `072cb2bbecd9af83` | 96509 |
| shard-11 | 199 | 161 | 38 | `eb1c7123791c2b70` | 133244 |
| shard-12 | 198 | 96 | 102 | `c41df1277464fb66` | 85215 |
| **合计** | **2387** | **918** | **1469** | | |

**NOT-RECORDED 语义（重要）**：1469 个未记录算子**只表示策编源没有该算子的批处理事实**，
不等于"不支持批处理"，也不生成任何 status/verified/unsupported 字段。`get_operator` 对这些算子
照常返回官方签名与来源，只是不出现 `batching` 键（`test_unrecorded_operators_are_not_reported_as_unsupported`
与真实 e2e 的 `stdio-operator-without-record-has-no-batching` 共同固定这一语义）。

`mode` 分布：`iconic_object_array` 427、`control_tuple` 369、`control_tuple_broadcast` 78、
`intra_operator_parallel` 32、`mixed` 12。
`parallel` 分布：`not_parallelized` 494、`tuple_level` 304、`internal_data_level` 111、缺省 9。

## 4. 官方来源独立审查（本票核心）

### 4.1 来源与案例

- **918/918** `source_url` 精确等于 `https://www.mvtec.com/doc/halcon/2411/en/<operator>.html`，无一条张冠李戴。
- **918/918** 对应官方 HTML 页面在本机 HALCON 24.11.1.0 中真实存在（missing=0）。
- **165/165** `example` 在去掉续行反斜杠与空白后，逐字出现在该页 `Example (HDevelop)` 段内（不补造例句）。
- **165/165** `example_source` 与 `source_url` 同页，且 `example`/`example_source` 严格同进同退。
- **0** 处占位词（null / N/A / TBD / TODO / 占位 / 待补 / 未核实）。
- **0** 个逐算子状态字段（status / review_status / verified / unsupported / unknown / state）。

### 4.2 `parallel` 与官方 Execution Information 逐条比对

918 条中 909 条带 `parallel` 字段，逐条在对应页面 `Execution Information` 段检索官方原文：

- `not_parallelized` → "Processed without parallelization"
- `tuple_level` → "Automatically parallelized on tuple level"
- `internal_data_level` → "Automatically parallelized on internal data level"

**909/909 全部命中官方原文，0 处偏差**。其余 9 条（`assign_at`、`dev_clear_obj`、
`dev_close_inspect_ctrl`、`dev_disp_text`、`dev_display`、`dev_get_exception_data`、
`dev_inspect_ctrl`、`gen_gauss_pyramid`、`region_to_mean`）官方页面未给出可归入三档的表述，
按"无证据不写"原则留空，未猜测填充。

### 4.3 81 条 `control_tuple_broadcast` 逐条核验（预审重点；核验后为 78 条）

Reviewer 预审指出 41 条正文无逐字 "Parameter Broadcasting"。本票逐条读取官方 `Description`
与 `Parameters` 段核验"长度 1 或 N"语义：

- **32 条**页面存在独立的 `Parameter Broadcasting`（h3）章节；
- **46 条**无该章节标题，但官方正文有等价逐字依据，例如：
  - `tuple_*`（`tuple_add`/`tuple_and`/`tuple_div`/`tuple_max2`…）：
    "If both tuples have the same length … Otherwise, either S1 or S2 must have length 1."
  - `add_scene_3d_instance`："it is possible to set one pose for all instances or one pose for every instance."
  - `add_scene_3d_label`："one reference point for all labels or a specific reference point for each label."
  - `dev_disp_text`："only a single string or one string for each position is allowed in String."
  - `set_operator_timeout`："either pass a single timeout …, which is then set for all operators, or one timeout per operator."
  - `set_scene_3d_instance_pose`："It's possible to set one pose for multiple instances or one pose for each instance."
  - `read_ocr_trainf_names_protected` / `select_feature_set_trainf_{mlp,svm}_protected`：
    "If the number of passwords Password equals 1, then every input file … otherwise the number … equal to the number of input files."
  - `sample_object_model_3d`：参数表 "Number of elements: SamplingParam == 1 || SamplingParam == ObjectModel3D"。
  - `rigid_trans_object_model_3d` / `affine_trans_object_model_3d`：官方明写 N:1 / 1:N / N:N 三种组合。
- **2 条判定为语义错误并已纠错**：
  1. `set_profile_sheet_of_light`。官方原文为
     "Each of the profiles can have an individual Pose set in MovementPoses … If only one pose is set,
     this pose will become the default transformation."——单值语义是**设为默认变换**，并非广播到
     全部 profile。已把 `mode` 由 `control_tuple_broadcast` 改为 `control_tuple`，并在 `limits`
     写清三种位姿语义的区分（未给位姿→用默认变换；给一个→成为默认变换；逐 profile→按行相对前一行）。
  2. `set_value_matrix`（Reviewer 独立复核发现，本票补修）。官方原文只有
     "The number of values of Value must match the number of elements of Row and Column"，
     即**三参数必须等长**，官方未声明长度 1 的广播规则。已把 `mode` 由 `control_tuple_broadcast`
     改为 `control_tuple`，并在 `limits` 明写「三个元组必须等长——官方未声明长度 1 的广播规则，
     因此不属参数广播」。
  3. `read_image`（独立复核 31e 发现，本票补修）。官方原文只有
     "One or more file names can be passed in FileName. If more than one file name is passed,
     an image object tuple with the corresponding number of image objects is returned."——
     全文无 broadcast / length 1 / used for all 字样。它此前是靠测试正则里的宽模式
     `one or more` 蒙混通过的，与 `set_value_matrix` 属同一情形：多文件名逐项等长对应，
     属 `control_tuple`。已改判，并在 `limits` 写明官方未声明长度 1 的广播语义。

核验后 `control_tuple_broadcast` 由 81 条降为 **78 条**，`control_tuple` 由 366 条升为 **369 条**，
总数仍为 918。

**判定口径收紧（配套改动）**：`test_control_tuple_broadcast_records_have_official_length_semantics`
原先的正则集合含 `same length` / `number of elements` / `corresponding` 等**纯等长**措辞，
区分不出「参数广播（1 或 N）」与「逐项等长批处理」，`set_value_matrix` 正是靠这些模式蒙混通过。
现已移除这三类纯等长模式，并移除宽模式 `one or more`（它只表示「可传多个」，
不含长度 1 广播语义，`read_image` 正是靠它蒙混通过），只保留真正的 1/N 广播措辞；同时补入
`one value, which is then used for all` / `or one value per`（`sample_object_model_3d`）与
`exactly one number must be passed`（`select_points_object_model_3d`）两条真实广播原文，
确保这两条记录仍被正确覆盖而非误杀。


### 4.4 `source_section` 指针层级修正（预审 5 处）

逐条核对每个 `source_section` 节点是否真实存在于官方页面，并对非 h2 节点显式标注层级：

| 算子 | 原写法 | 修正后 | 官方实际层级 |
| --- | --- | --- | --- |
| `find_aniso_shape_models` | `Characteristics of the parameter semantics` | 加 `(h3)` | h3 |
| `find_ncc_models` | 同上 | 加 `(h3)` | h3 |
| `find_scaled_shape_models` | 同上 | 加 `(h3)` | h3 |
| `find_shape_models` | 同上 | 加 `(h3)` | h3 |
| `set_bar_code_param` | `Attention` | 加 `(parcat)` | 参数级 parcat（非 h2） |

其余 32 条含 `Parameter Broadcasting` 的记录未加标注：该标题在 HALCON 24.11 全库中**只作为 h3
出现（h2=0，h3=32）**，不存在被误读为同级 h2 的歧义，因此按最小改动原则不改写已接受内容。

**过程披露**：修正 `set_bar_code_param` 时首次替换误伤了同一 `source_section` 字符串的另外 14 条
记录（`set_aop_info`、`set_deep_ocr_param` 等，其 Attention 实际为 h2）。已 `git checkout`
恢复该文件并用精确匹配（按 `operator` 定位单行）重做，最终该文件仅 2 行改动。此失误与纠正均在
本报告留痕。

### 4.5 性能措辞审查

21 处出现"更快/加速/性能"字样的记录逐条核对，**全部**为官方原文的定性转述或明确的反向提示，
无一条构成加速承诺：

- `do_ocr_multi_class_*`：官方 "typically is faster than a loop that uses do_ocr_single_class_*"，记录同时写明"不构成通用加速承诺"。
- `fast_threshold`：官方 Attention 指出支持 SSE2 的多核机器上 `threshold` 很可能更快。
- `find_shape_model`：记录明确写"算子内部并行不代表单次调用必然更快"。
- `gray_bothat`/`gray_dilation`/`gray_erosion`/`gray_tophat`：平顶结构元素时更快（官方原文）。
- `median_separate`、`set_compute_device_param`、`set_full_matrix`、`traind_ocv_proj`、`uncalibrated_photometric_stereo`：均为官方原文的定性陈述并标注出处。

## 5. 真实构建与发布证据

隔离 `--home`：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-31-developer/tmp/issue31-e2e-home`（全程未触碰其他 worktree 索引，未写 C 盘）。

真实命令（`scripts/e2e_issue31_integration.py`）：

```
python scripts/e2e_issue31_integration.py \
  --halcon-root "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady" \
  --home ".../tmp/issue31-e2e-home"
```

| 项目 | 值 |
| --- | --- |
| 真实 HALCON 版本 | 24.11.1.0 |
| 索引规模 | operators=2387, examples=1002, guides=1599 |
| 首次发布版本文件 | `versions/knowledge-20261030T101324-63ad17bf.db` |
| 首次 `content_sha` | `d02a9e85eba8fee7…` |
| 发布库字节 | 23851008 |
| 幂等复跑 | `new_version=False`，`content_sha` 不变 |
| 改一条策编数据后 | `new_version=True`，`content_sha` → `f3c2182a70516f08…` |
| 诱导失败（受控词表外 mode） | 构建抛 `BuildError`，指针 `content_sha` 保持 `f3c2182a…`，旧版本文件仍可读 |
| 复原为仓库源 | 指针回到 `d02a9e85…` |

原始回执：`docs/runtime-acceptance/ticket-31-e2e.txt`（25 项全 PASS，`EXIT=0`）。

## 6. 门禁与静态检查

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| `build_batching_manifest.py --halcon-root … --check` | **PASS**（8 项，含 `manifest-matches-install 2387==2387`） | `ticket-31-manifest-check.txt` |
| `build_batching_manifest.py --coverage` | **PASS**（12 片逐片 + 2 项总账） | 同上 |
| `ruff check src tests scripts packaging` | **PASS**（All checks passed!） | `ticket-31-static.txt` |
| `mypy` | **PASS**（Success: no issues found in 45 source files） | 同上 |
| 聚焦回归 `-k "batching or reconcile or shard"` | **PASS**（159 passed, 4 skipped） | 见 §6.1 |
| 全量 `pytest -q` | 本 worktree 无 `.venv` 时 **10 failed / 1181 passed / 10 skipped**（见 §6.2）；补齐 venv 后 **1191 passed / 0 failed / 10 skipped**（见 §6.3） | `ticket-31-pytest.txt`、`ticket-31-pytest-reviewer.txt` |
| 真实 e2e | **PASS**（25 项） | `ticket-31-e2e.txt` |

### 6.1 聚焦回归

`python -m pytest -q -k "batching or reconcile or shard"` → **159 passed, 4 skipped**（skip 均为
`could not import 'halcon'` 的 Runtime 用例，与本票无关）。

新增 `tests/test_batching_reconcile.py` 22 项，覆盖：

1. 集合对账（清单自洽、12 片、无重叠、未记录语义、无状态字段、来源自查）；
2. 唯一数据源（JSONL → SQLite 逐条一致、无记录算子只给签名）；
3. 发布语义（幂等、变化发布、坏记录保留旧版本、清单参与指纹）；
4. 查询契约（compact/full 投影、batch 顺序与重复项、>10 拒绝、unknown 分支）；
5. 提示边界（workflow 独占、无注入式措辞、七工具、Runtime 分离）；
6. 官方一致性（`source_section` 节点存在与层级准确、`control_tuple_broadcast` 有官方长度语义）。

### 6.2 全量 pytest 的 10 项失败（**与本票无关，属本机环境**）

| 失败用例 | 根因 |
| --- | --- |
| `test_check_gate.py` 5 项 | worktree 内无 `.venv`，`check.sh` 门禁自测无法定位 `uv`/解释器 |
| `test_lock_sync.py::test_venv_is_synchronized_with_lockfile_and_dev_extra` | worktree 内无 `.venv` |
| `test_pytest_isolation.py` 4 项 | 同上，`PYTHON = PROJECT_ROOT/.venv/Scripts/python.exe` 不存在 → `WinError 2` |

全量结果：**10 failed, 1181 passed, 10 skipped**（130.56s）。

**基线验证**：将本票全部改动 stash 后，在干净 `31b5b34` 上重跑这三个模块，得到 **10 failed, 12 passed**，
失败用例集合与本票改动后完全一致，确认与本次开发无关。

**本票自引入并已修复的一项**：`test_pytest_isolation.py::test_no_fixed_shared_write_paths_in_tests`
最初被我的新测试触发（用了 `PROJECT_ROOT / "tmp" / "issue31-reconcile-home"` 固定路径）。
已改为 `tmp_path_factory.mktemp(...)` 与 `AppConfig(home=PROJECT_ROOT)`，该用例恢复 PASS。

### 6.3 Reviewer 独立复核补充：补齐 venv 后的全量与超时修正

上述 10 项失败的前提是「worktree 内没有 `.venv`」。Reviewer 在独立 worktree 内
`uv sync --locked --extra dev` 补齐 venv 后复跑，暴露出**一项 Developer 未识别的真实回归**：

- `tests/test_check_gate.py::test_check_sh_end_to_end_fails_without_uv_and_still_runs_static_checks`
  端到端跑一遍 `scripts/check.sh`，耗时等于内层整套 pytest 时长，随套件规模线性增长。
  干净基线 `31b5b34` 实测 **116.8s**（余量仅约 3s），本票新增 918 条策编数据的真实索引
  回归后实测 **143.2s**，撞上 `pyproject.toml` 的全局 `--timeout=120` 被 pytest-timeout
  杀掉，表现为全量 pytest 的假失败。
- 修复：仅给该条用例加 `@pytest.mark.timeout(600)`（`END_TO_END_TIMEOUT`），既保留死锁
  防护，又不再因套件变大而误杀。未改动任何产品代码或其他用例的超时。

补齐 venv 后的实测（Reviewer 独立 worktree，`tmp/full-pytest-fixed.txt`）：

| 场景 | 结果 |
| --- | --- |
| 基线 `31b5b34` 全量 pytest（完整 venv） | **1169 passed, 10 skipped**（238.55s） |
| 本票 `7e67c5f` 全量 pytest（完整 venv，未修超时） | 端到端用例被 120s 超时杀掉 → 假失败 |
| 修复后全量 pytest（完整 venv） | **1191 passed, 0 failed, 10 skipped**（296.36s） |
| `bash scripts/check.sh`（完整 venv） | **ALL CHECKS PASSED**（144s） |

差额 22 项即本票新增的 `tests/test_batching_reconcile.py` 用例。

## 7. 结论与未决事项

### PASS

- 2387 算子 × 12 分片集合对账：无缺片、无重叠、无重复名、无清单外登记、无无来源记录。
- 918 条策编记录合并为唯一版本化数据源，真实 `index update` 全部导入，`unmatched=[]`。
- 来源 918/918 指向自身官方页，案例 165/165 逐字可溯，0 占位、0 状态字段。
- `parallel` 909/909 与官方 Execution Information 一致。
- 81 条广播记录逐条核验，3 条语义纠错（`set_profile_sheet_of_light`、`set_value_matrix`、`read_image`），5 处章节指针层级修正。
- 发布语义：变化发布、不变幂等、故障保留旧版本，均由真实索引验证。
- 真实 stdio：七工具、compact/full、batch(≤10/顺序/重复)、Procedure/unknown、来源与体积全部通过。
- `halcon_usage_guide(workflow)` 批量优先提醒存在、允许合法 `for`、未扩散、无注入。
- ruff / mypy / manifest `--check` / `--coverage` 全 PASS。

### UNVERIFIED

1. **收录/不收录划分的最终裁定**：918 条收录与 1469 条不收录的划分依据是各分片 Worker 与
   Reviewer 的研究判断；本票只核验了"已收录的是否有官方依据"，未对"未收录的是否确实无批量事实"
   做全量二次研究。该判断属研究口径，留待 #17 双角色门禁终审。
2. **全量 pytest 的 10 项环境失败**：已证明与本票无关（基线同样失败），但在本 worktree 内无法
   转绿，需要在具备完整 `.venv` 的环境中复跑才能给出"全量绿"的结论。
3. **最终代码审查与合并**：由独立 Reviewer 与协调者执行；本 Worker 不声明 `review_passed`，
   不关闭 #31。

### 明确未做（按票面范围）

- 未做逐算子 HALCON Runtime 实测、未承诺任何加速比例。
- 未做 #32 硬币识别任务、未构建安装器、未修改其他票或 Setup。
- 未自动关闭任何 GitHub issue、未 push / merge。

## 8. 复现命令

```bash
cd "D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-31-developer"
export PYTHONPATH="$PWD/src" TEMP="$PWD/tmp" TMP="$PWD/tmp" TMPDIR="$PWD/tmp" PYTHONIOENCODING=utf-8
PY="D:/Halcon MCP/.venv/Scripts/python.exe"

# 1. 集合对账
"$PY" scripts/build_batching_manifest.py --coverage

# 2. 清单与真实安装比对
"$PY" scripts/build_batching_manifest.py \
  --halcon-root "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady" --check

# 3. 聚焦回归
"$PY" -m pytest -q tests/test_batching_reconcile.py
"$PY" -m pytest -q -k "batching or reconcile or shard"

# 4. 静态检查
"D:/Halcon MCP/.venv/Scripts/ruff.exe" check src tests scripts packaging
"D:/Halcon MCP/.venv/Scripts/mypy.exe"

# 5. 真实端到端（真实 HALCON 全量索引 + 真实 stdio）
"$PY" scripts/e2e_issue31_integration.py \
  --halcon-root "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady" \
  --home "$PWD/tmp/issue31-e2e-home"
```
