# Issue #19 开发报告：批处理知识分片 01/12

- 日期：2026-10-28（+08:00）
- Issue：[#19 HALCON 批处理知识研究 01/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/19)，父规格 #17
- 分支：`LonelyHerbivore/halcon-issue17-19`；工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-19`（独立 worktree）
- 基线：`6621402`（`LonelyHerbivore/halcon-issue17-integration` 的 tip，`git merge-base --is-ancestor` → 0）
- 依据：Issue #19 六条 AC、ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、
  `docs/runtime-acceptance/ticket-18-development.md`（#18 已落地的数据契约与导入链路）
- 官方资料来源：本机 `F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady`，
  版本 `24.11.1.0`，`doc/html/reference/operators/*.html`

> 本票只改策编数据（`knowledge/batching/shards/shard-01.jsonl`）与本报告。
> 通用导入器、其他分片、`src/`、`scripts/` 一律未改；不安装 Setup，不触碰 #32。

## 0. 结论速览

| 项 | 结论 |
| --- | --- |
| 分片 01 输入算子数（清单冻结） | 199 |
| 实际查阅数 | **199 / 199**（逐页解析，0 缺失页） |
| 生成策编记录数 | **44**（本票新增 43 + 保留 #18 的 `area_center`） |
| 分片覆盖率 | 44 / 199 = 22.1% |
| 有官方 HDevelop 案例的记录 | 14（均逐条比对官方页原文命中） |
| 无案例记录 | 30（`example` 字段整条省略，无 null/空串占位） |
| 分片文件指纹 | `sha256:c32ba2d4201779df113504e422db81947743b790a838729126c7a715fe71cb45` |
| 清单指纹 | `sha256:4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |
| 聚焦测试 | **PASS**（13 passed） |
| 相关回归（含聚焦共 7 文件） | **PASS**（149 passed） |
| 真实 stdio 抽查 | **PASS**（7 工具；compact/full/batch/无 batching 分支全符合） |
| ruff / mypy | **PASS**（All checks passed / 45 source files no issues） |

## 1. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 核对分片 01/12 每个有效算子名与 24.11 官方文档，按输入类型、对象/控制元组、cardinality、广播/输出对应、内部并行及限制判断可证批处理知识；不从 `(-array)` 或签名臆测广播 | **PASS** | 199 页全部解析；43 条新增记录逐条挂官方句；`test_array_signature_alone_does_not_produce_a_record` 显式断言 10 个「签名带 `(-array)` 但正文无依据」的算子不得登记 |
| 仅为官方明确支持的内容写结构化短记录，逐条附版本与路径/章节；无依据不伪造 batching，不保存逐算子 status/review_status/unknown | **PASS** | 每条含 `halcon_version=24.11`、`source_url`、`source_section`；数据契约无状态字段（`batching.py::_OPTIONAL_FIELDS` 白名单）；`test_every_record_points_at_an_official_page` |
| 有官方 HDevelop Example 或独立 .hdev 才摘录真实调用及来源；无案例省略字段；单对象案例不误称批量；不复制官方全文 | **PASS** | 14 条 `example` 全部用脚本逐条回查官方页原文命中（0 miss）；`test_examples_only_exist_when_the_page_has_a_hdevelop_example`；单对象案例在 `limits` 里显式写明「不是批量示例」 |
| 与 #18 相同数据契约、分片专属输出、与其他分片不重叠；交付输入数/查阅数/记录数/来源核查方式/清单指纹的**汇总**证据，不建逐算子状态表 | **PASS** | 本节 §0 与 §3 汇总表；`test_shard_records_stay_inside_the_frozen_shard`；`build_batching_manifest.py --check-only` 7 项全 PASS |
| 当前分片数据导入测试索引后抽查 get_operator compact/full（含有/无案例、无 batching、复杂广播），提供真实回执并保持工具兼容 | **PASS** | §4 真实索引与 stdio 回执；`test_compact_keeps_minimal_fields_for_broadcast_operator`、`test_full_carries_rules_and_source_without_invented_fields`、`test_operator_without_record_keeps_signature_and_no_batching`、`test_batch_query_preserves_order_and_repetition` |
| 适合一轮会话；预算不足则先提交可恢复部分并报告 UNVERIFIED，不把未查阅部分称为完成 | **PASS** | 199 页全查阅；剩余未登记算子属「官方正文无批处理依据」，见 §5 的边界说明 |

## 2. 研究判定规则（本票实际使用的口径）

为避免把签名当证据，逐页判断只用三类**正文**依据：

1. **对象数组输入 + 明确对应规则**：正文出现 `Several images can be processed in one call`、
   `If more than one region/contour is passed the results are stored in tuples ...`、
   `An output image is generated for every input image`、`with an element for every input region`、
   `computes the boundary of each input region ... and returns them in` 等句式。
2. **控制元组整体表达批量**：正文出现 `More than one training sample can be added at once`、
   `adds one or more reference points`、`one pose for all instances or one pose for every instance`
   等句式，或参数类型本身就是 `dict-array` / `number-array` 且正文说明了批量语义。
3. **Parameter Broadcasting 节**：正文有独立的 `Parameter Broadcasting` 小节，
   写明「每个参数可为长度 1 或 N 的元组，长度 1 会在内部重复」。本片只有
   `angle_ll` / `angle_lx` / `area_intersection_rectangle2` 三处。

**并行字段只抄官方 Execution Information 原文**，三种取值一一对应
`Processed without parallelization` / `Automatically parallelized on tuple level` /
`Automatically parallelized on internal data level`；官方页没有该节时（本片仅 `assign_at`）
整个 `parallel` 字段省略。`test_parallel_field_matches_official_execution_information`
对 44 条逐条比对，0 不符。

**主动排除的类型**（正文无批量依据，即便签名带 `(-array)` 也不登记）：
矩阵/句柄类（`abs_matrix*`、`add_class_train_data_*`）、仅按尺寸适配的
（`adapt_template`）、只返回单个结果的匹配类（`best_match*`）、
无批量语义的形态学/滤波类（`binomial_filter`、`bandpass_image`、`bottom_hat` 等）、
`clear_all_*` 系列（官方明确写 `must not be used in any application`）。

## 3. 分片 01 汇总证据

| 指标 | 数值 |
| --- | --- |
| 清单内算子数 | 199 |
| 实际打开并解析的官方页 | 199 |
| 页面缺失 | 0 |
| 登记记录数 | 44 |
| `iconic_object_array` | 33 |
| `control_tuple` | 5 |
| `control_tuple_broadcast` | 6 |
| `parallel=tuple_level` | 21 |
| `parallel=internal_data_level` | 12 |
| `parallel=not_parallelized` | 10 |
| `parallel` 省略（官方页无该节） | 1（`assign_at`） |
| 含官方案例 | 14 |
| 无案例 | 30 |

**来源核查方式**：每条记录的 `source_url` 恒等于
`https://www.mvtec.com/doc/halcon/2411/en/<operator>.html`，`source_section` 取该页真实
章节名（`Description` / `Description / Execution Information` /
`Description / Parameter Broadcasting / Execution Information`）；`example` 用脚本把
官方页 `sec_example_hdevelop` 段落按续行合并后与该算子调用行做去空白比对，14/14 命中。

**本片登记算子全名单**（44）：
`abs_diff_image`、`add_channels`、`add_deformable_surface_model_reference_point`、
`add_dl_pruning_batch`、`add_image`、`add_sample_class_train_data`、`add_scene_3d_instance`、
`add_scene_3d_label`、`add_texture_inspection_model_image`、`adjust_mosaic_images`、
`affine_trans_contour_xld`、`affine_trans_image`、`affine_trans_image_size`、
`affine_trans_object_model_3d`、`affine_trans_polygon_xld`、`affine_trans_region`、
`angle_ll`、`angle_lx`、`append_ocr_trainf`、`apply_deep_counting_model`、
`apply_deep_matching_3d`、`apply_deep_ocr`、`apply_dl_classifier`、`apply_dl_model`、
`apply_texture_inspection_model`、`area_center`、`area_center_points_xld`、`area_center_xld`、
`area_holes`、`area_intersection_rectangle2`、`assign_at`、`bit_and`、`bit_lshift`、`bit_mask`、
`bit_not`、`bit_or`、`bit_rshift`、`bit_slice`、`bit_xor`、`boundary`、`channels_to_image`、
`circularity`、`circularity_xld`、`class_2dim_sup`。

## 4. 真实命令与回执

```bash
# 1) 静态检查
D:/Halcon MCP/.venv/Scripts/python.exe -m ruff check src tests scripts packaging
# → All checks passed!

D:/Halcon MCP/.venv/Scripts/python.exe -m mypy
# → Success: no issues found in 45 source files

# 2) 分片清单自洽（不改清单，仅校验）
python scripts/build_batching_manifest.py --check-only
# → 7 项全 PASS：manifest-self-consistent / shard-count-12 / no-duplicates total=2387 /
#   sorted / balanced sizes=198..199 / shard-files-exist / operator-count-matches 2387

# 3) 真实索引构建（本机 HALCON 24.11.1.0）
# → operators=2387  batching=47  unmatched=[]  new_version=False

# 4) 聚焦测试
python -m pytest tests/test_shard01_batching.py -q
# → 13 passed in 37.93s（原始回执见 ticket-19-shard-01-pytest.txt）

# 5) 相关回归
python -m pytest tests/test_batching_knowledge.py tests/test_knowledge_index.py \
  tests/test_index_publish.py -q
# → 78 passed in 21.64s
python -m pytest tests/test_mcp_tools.py tests/test_mcp_stdio_server.py tests/test_mcp_sdk.py -q
# → 58 passed in 16.61s
# 合并复跑（含聚焦测试）
python -m pytest tests/test_batching_knowledge.py tests/test_knowledge_index.py \
  tests/test_index_publish.py tests/test_mcp_tools.py tests/test_mcp_stdio_server.py \
  tests/test_mcp_sdk.py tests/test_shard01_batching.py -q
# → 149 passed in 66.12s
```

### 真实 stdio 回执（`--home` 指向临时安装根，索引由本工作树源码构建）

```text
[halcon-mcp] HALCON 24.11.1.0 索引已加载 (operators=2387, examples=1002, guides=1599)
server: halcon-knowledge | tools: 7
['get_guide_links', 'get_operator', 'halcon_usage_guide', 'read_example',
 'read_guide_section', 'search_examples', 'search_knowledge']

compact(angle_ll) batching:
  {"mode": "control_tuple_broadcast",
   "benefit": "8 个坐标参数可写成长度 1 或 N 的元组，一次算 N 个线线夹角，省掉外层循环",
   "example": "angle_ll (RowA1, ColumnA1, RowA2, ColumnA2, RowB1, ColumnB1, RowB2, ColumnB2, Angle)"}

full(angle_ll) batching keys:
  ['benefit','example','example_source','halcon_version','input_rule','limits',
   'mode','output_rule','parallel','source_section','source_url']

compact(clear_all_class_gmm) → 无 batching 键，status=ok，签名照常返回
batch(["add_image","angle_ll","abs_diff_image"]) →
  returned=3, 顺序保持 ['add_image','angle_ll','abs_diff_image'],
  modes=['iconic_object_array','control_tuple_broadcast','iconic_object_array']
halcon_usage_guide(workflow) → 仍含「原生批量算子」提示，未回退
```

### 抽查的具体返回（四种语义各一例）

- **有案例 + 复杂广播**：`angle_ll` —— compact 给 mode/benefit/example 三键；
  full 追加 `input_rule`/`output_rule`/`parallel`/`limits`/`example_source`/`source_*`。
- **有案例 + 多图成对**：`add_image` —— full 的 `limits` 明确写出
  「官方 HDevelop 示例只演示一对图像相加，不是批量示例」。
- **无案例**：`abs_diff_image` —— full 只有 11 个字段，`example`/`example_source` 均不出现。
- **无 batching**：`clear_all_class_gmm` —— 结果里没有 `batching` 键，签名与来源照旧。

## 5. 未验证（UNVERIFIED）与已知边界

- **剩余 155 个算子未登记，不等于「不支持批处理」**：本片 199 个算子全部逐页查阅，
  其中 155 个在 24.11 官方正文里找不到批处理依据（矩阵/句柄操作、`clear_all_*`、
  仅返回单结果的匹配类、无批量语义的滤波形态学算子等），按 AC 要求不写记录。
  缺 `batching` 字段只表示没有策编知识。
- **未做 Runtime 实测**：本票按 Issue 说明「无额外 Runtime 实测要求」，
  所有结论只来自官方文档正文，没有跑 .hdev 验证批量调用行为。
- **未做性能基准**：`benefit` 文案统一写「省掉外层循环 / 可能减少重复调用」，
  没有任何加速比例宣称。
- **`scripts/check.sh` 未运行**：依赖 `uv` 与完整 `.venv`，本工作树无该环境；
  以 ruff + mypy + pytest 三条等价检查代替，`check.sh` 结论为 UNVERIFIED。
- **全量 pytest 未跑**：本票只改一个数据文件，按最小验证原则跑了相关 7 个测试文件
  （136 passed），未跑全量套件。
- **独立 Reviewer 与票面关闭**：按协调者 2026-10-28 的流程更新，本票走
  Worker → worker_done → 独立 Reviewer → review_passed → 协调者 ACK/关闭。
  本 Worker 只发 `worker_done`，未关闭票、未代替审查。

## 6. 交付物清单

| 文件 | 说明 |
| --- | --- |
| `knowledge/batching/shards/shard-01.jsonl` | 本票唯一产品数据改动：44 条策编记录（43 新增 + `area_center` 保留） |
| `docs/runtime-acceptance/ticket-19-shard-01.md` | 本报告 |
| `docs/runtime-acceptance/ticket-19-shard-01-pytest.txt` | 聚焦测试原始回执（13 passed） |
| `docs/runtime-acceptance/ticket-19-shard-01-static.txt` | ruff / mypy 原始回执 |
| `docs/runtime-acceptance/ticket-19-shard-01-manifest.txt` | 分片清单 `--check-only` 原始回执（7 项 PASS） |
| `docs/runtime-acceptance/ticket-19-shard-01-stdio.txt` | 真实 stdio MCP 抽查原始回执 |

按项目规矩，聚焦测试文件 `tests/test_shard01_batching.py` 在验收通过后已删除，
其回执保留在上表第二份证据文件里；`src/`、`scripts/`、其他分片与清单均未改动。

## 7. 兼容性影响

- 只新增策编记录，未改 `src/`、`scripts/`、其他分片与清单：七个知识工具签名不变，
  Runtime MCP 未触碰，stdio 纯净性由既有测试覆盖。
- `#18` 已落地的 `area_center` 记录原样保留，未被本片改写
  （`test_existing_area_center_record_is_unchanged`）。
- 索引内容指纹覆盖 JSONL，因此本片数据变化会正常触发新版本发布；
  本票未改导入逻辑，幂等语义保持。
