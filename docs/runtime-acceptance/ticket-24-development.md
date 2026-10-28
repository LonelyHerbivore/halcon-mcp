# Issue #24 开发报告：批处理知识分片 06/12

- 日期：2026-10-28（+08:00）
- Issue：[#24 HALCON 批处理知识研究 06/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/24)，父规格 #17，依赖 #18
- 分支：`LonelyHerbivore/halcon-issue17-24`；工作树 `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-24`（独立 worktree）
- base：`6621402`（`integration/issue-16` 已接受的 #18 基线，本票未改动其数据契约与索引构建器）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、Issue #24 六条 AC、`AGENTS.md` 固定算子分片规则

## 1. 交付概要

只写 `knowledge/batching/shards/shard-06.jsonl` 一个数据文件，未改产品代码、
未改清单、未改索引构建器、未改 MCP 契约。

- **数据**：36 条策编记录，全部落在清单 `shards[5].operators` 的 199 个冻结算子名内。
- **证据**：每条都带 24.11 官方帮助页 URL 与章节指针；9 条附官方 HDevelop 案例，
  27 条无案例故整条省略 `example`。
- **测试**：`tests/test_batching_shard06.py`（9 项，聚焦本片外部行为）。
- **端到端**：`scripts/e2e_issue24_batching.py` 走真实 HALCON 24.11 → `index update` →
  已发布 SQLite → 真实 stdio 子进程，12 项全 PASS。

## 2. 研究口径

逐条读本机 HALCON 24.11.1.0 官方 Operator Reference HTML
（`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/*.html`），
只登记官方 **Description / Parameters / Result / Attention / Execution Information**
明确写出的批量语义。收录的四类可证事实：

1. **参数名元组批量**（`control_tuple`）：官方原文出现「multiple parameters with a
   single call」「tuple containing the names of all desired parameters」等表述；
2. **对象/索引元组或 `'all'`**（`control_tuple`）：官方写明 `Index`/`Instance`/
   `ObjectID` 可传元组或 `'all'`，一次取回整批；
3. **图标对象数组输入**（`iconic_object_array`）：官方原文出现「all input images」
   「for all XLD contours given in Contours」「region-array」等；
4. **1/N 广播 + 多值输出**（`mixed`）：官方原文给出「只给一个值时应用到每一条」
   与 `Pose == 7 * Contour` 这类显式数量关系。

**不登记**的两类情况（本片 163 个算子因此无记录，见 §6）：

- 签名带 `-array` 但官方正文没有任何批量语义文字（例如仅类型标注
  `(multichannel-)image(-array)` 而 Description 只描述单对象行为）；
- 官方明确只允许单个输入（如 `get_image_pointer3` 的 Attention「Only one image can
  be passed」、`get_image_pointer1` 的 Result「if exactly one image was passed」）。

第一类的判定要求正文出现可核对的批量文字，仅有 `-array` 类型标注不足。
`get_image_size`、`get_image_type`、`get_lines_xld` 三页的 Description 分别只写
「returns the image size … of the input image」「returns the image type」、
「returns the XLD polygon Polygon as a set of lines」，没有多对象调用的文字，
也无 HDevelop 案例演示元组调用，故按本条不登记。

`get_measure_param` 与 `get_surface_model_param` 同样不登记，理由是同一条判据的
另一面：两页正文只有「The names of the desired properties are passed in …
GenParamName, the corresponding values are returned in GenParamValue」这一句泛化
描述，既没有「several parameters with a single call」式的明确批量表述，也没有
`Index` 可取 `'all'` 的索引批量文字。作为对照，已收录的同类算子都另有更强的正文
依据：`get_metrology_object_param` / `get_metrology_object_fuzzy_param` 的同一句
后接「in the same order」，且正文写明 `Index` 设为 `'all'` 时访问全部对象；
`get_stereo_model_param` 明写「provide a list (i.e., tuple) of parameter names and
get a list (tuple) of values that has the same length」。这条例外的判定属研究
判断而非官方原文断言，已在 §5 记为 UNVERIFIED。

批量输入与算子内部并行分列两个字段：`mode` 记调用形式，`parallel` 只抄官方
Execution Information 的三种原文表述，不互相顶替，也不据此宣称加速。

## 3. 分片统计与指纹

| 项目 | 值 |
| --- | --- |
| 清单冻结本片有效算子数 | 199（`shards[5].operators`） |
| 已实际查阅官方帮助页数 | 199（无缺失 HTML，`missing html: []`） |
| 策编记录数 | 36 |
| 有官方案例 / 无官方案例 | 9 / 27 |
| 无策编记录的算子 | 163（见 §6 名单与理由分类） |
| `mode` 分布 | `control_tuple` 31、`iconic_object_array` 4、`mixed` 1 |
| `parallel` 分布 | `not_parallelized` 30、`internal_data_level` 5、`tuple_level` 1 |
| `shard-06.jsonl` SHA-256 | `17c55f5843fd249de6c839cf74700f6fd89238acfcbba500e9885b3dcd00f8fc` |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |

清单自洽校验（`scripts/build_batching_manifest.py --check-only` 与
`--halcon-root … --check`）全 PASS，`manifest-matches-install` 2387 == 2387，
说明本片归属边界与真实安装一致。

## 4. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 查阅本分片全部有效算子的官方帮助，核对参数广播、对象/元组数量、输出对应、限制与是否内部并行；不把批量支持等同于加速 | **PASS** | 199/199 个算子逐个解析真实官方 HTML（`missing html: []`，无缺页）；每条 `input_rule`/`output_rule`/`parallel` 都抄官方原文；`benefit` 只写「不必 for 逐个…」「可能减少重复调用」，无任何加速断言 |
| 有官方依据才输出 batching，注明文档版本与章节；无依据不写 batching，不引入逐算子审核状态或占位记录 | **PASS** | 36 条全部带 `source_url` + `source_section` + `halcon_version=24.11`；163 个算子无记录（缺字段只表示无策编知识）；`test_shard_06_has_no_placeholder_status_fields` 断言不存在 status/review_status/verified/unsupported/unknown |
| 仅在找到官方 HDevelop Example 时附具体调用及出处；无案例不出现 example 字段；单对象代码如实说明，不冒充批量实例 | **PASS** | 9 条 `example` 均取自官方 `Example (HDevelop)` 段并带 `example_source`；27 条整条省略；`get_points_ellipse`、`get_rectangle_pose` 等单对象/结果切分用法在 `limits` 里注明其性质；`test_records_without_official_example_omit_the_field` 双向校验 |
| 分片专属的版本化数据与 #18 契约兼容、名称无重复；汇总本分片有效算子总数、已实际查阅数、知识记录数及分片清单指纹，不存逐算子状态字段 | **PASS** | 36 条全部通过 `parse_record` 字段契约；`test_every_record_belongs_to_shard_06_and_stays_in_scope` 校验归属、排序、去重、官方 URL 前缀；本报告 §3 给出 199 / 199 / 36 与两个 SHA-256 |
| 通过 #18 的 JSONL→SQLite→真实 MCP `get_operator` 端到端路径演示本分片代表性条目，并保留可审阅的来源核验、回执与测试证据 | **PASS** | `scripts/e2e_issue24_batching.py` 12 项全 PASS（`docs/runtime-acceptance/ticket-24-e2e.txt`）：`batching=40 records=40 unmatched=[] operators=2387`、`tools=7`、compact 带案例、full 带证据且无 example、`get_image_pointer3` 无 batching 且签名照常、batch 顺序保留 |
| 在单个全新 Claude Code 工作窗口内完成；若存在未查阅算子，明确报告未完成/UNVERIFIED，不得冒充完整覆盖 | **PASS** | 本票全程在同一 Worker 会话内完成；199 个算子全部查阅，无「未查阅」项；本片知识覆盖的**判定口径**（见 §5）属人工研究结论，无第二人复核 → 记为 UNVERIFIED |

## 5. 未验证与边界（UNVERIFIED）

1. **判定口径的人工复核**：36 条收录与 163 条不收录的划分，由本 Worker 单人依据官方
   原文做出，尚无独立 Reviewer 逐条复核 → UNVERIFIED（待 #17 双角色门禁的 Reviewer 确认）。
2. **`-array` 型标注的收录标准**：本片对「只有类型标注 `-array`、正文无批量语义文字」
   的算子采取保守口径，不收录。正文必须给出可核对的批量文字才登记：
   `get_domain`（「all input images」）、`get_obj_class`（「each object」）、
   `get_region_index`（「all regions in Regions」）、`get_regress_params_xld`
   （「for all XLD contours given in Contours」）因此收录；`get_image_size`、
   `get_image_type`、`get_lines_xld` 正文只描述单个对象、无案例演示元组调用，
   因此不收录。
3. **`get_measure_param` / `get_surface_model_param` 的边界判断**：两页的
   「names of the desired properties … corresponding values」与已收录的
   `get_metrology_object_param` 等句式接近，区别在于后者另有「in the same order」
   与 `Index` 可取 `'all'` 的文字，前者两项都缺。按本片口径不登记，但这属研究
   判断而非官方原文断言 → UNVERIFIED；若 Reviewer 认为该泛化句已足够，这两条
   应补录（不影响已发布的其余记录）。
4. **未做 Runtime 实测**：按 #24 编排限制，逐算子知识研究不要求 HALCON Runtime 实测，
   本票未执行任何算子，也未做耗时基准 → 性能相关结论一律不宣称。
5. **HALCON 24.11 之外的版本**：未覆盖（规格 Out of Scope）。

## 6. 无策编记录的 163 个算子

全部属于以下两类之一，均**不表示**算子不支持批处理：

- **A 类：签名带 `-array`，但官方正文无批量语义文字**——例如 `get_deformable_model_origin`、
  `get_descriptor_model_params`、`get_image_pointer1`、`get_region_contour`、
  `get_region_points`、`get_support_vector_num_class_svm`、`get_framegrabber_lut`、
  `get_system_info`、`get_dl_model_layer_activations`、`get_image_size`、
  `get_image_type`、`get_lines_xld`、`get_measure_param`、`get_surface_model_param` 等；
- **B 类：官方明确只允许单个输入或单次查询**——例如 `get_image_pointer3`（Attention:
  Only one image can be passed）、`get_image_pointer1`（Result: if exactly one image was
  passed）、`get_sheet_of_light_param`（原文：It is not possible to query the values of
  several parameters with a single operator call）、`get_dict_object`/`get_message_obj`
  （`Number of elements: Key == 1`）、`get_handle_tuple`（同上）。

完整名单可按需由清单与分片文件差集复现：

```sh
python - <<'PY'
import json
from pathlib import Path
m = json.loads(Path('knowledge/batching/halcon-24.11.manifest.json').read_text(encoding='utf-8'))
owned = [s for s in m['shards'] if s['id'] == 'shard-06'][0]['operators']
done = {json.loads(l)['operator'] for l in
        Path('knowledge/batching/shards/shard-06.jsonl').read_text(encoding='utf-8').splitlines()
        if l.strip().startswith('{')}
print(len([o for o in owned if o not in done]))
PY
```

## 7. 证据清单

| 文件 | 内容 |
| --- | --- |
| `knowledge/batching/shards/shard-06.jsonl` | 本片 36 条策编记录（唯一数据改动） |
| `tests/test_batching_shard06.py` | 9 项聚焦测试（归属、字段契约、compact/full、batch 顺序） |
| `scripts/e2e_issue24_batching.py` | 真实 HALCON → SQLite → stdio 端到端核对脚本 |
| `docs/runtime-acceptance/ticket-24-e2e.txt` | 端到端 12 项 PASS 原始输出 |
| `docs/runtime-acceptance/ticket-24-pytest.txt` | 全量 pytest 原始输出（1049 passed，11 failed：10 项环境性既有失败 + 1 项时序偶发） |
| `docs/runtime-acceptance/ticket-24-pytest-focused.txt` | 本片 + #18 知识测试 28 passed |
| `docs/runtime-acceptance/ticket-24-baseline-failures.txt` | 失败模块的复跑记录（10 项环境性失败 + `test_index_publish` 27 passed 的反证） |
| `docs/runtime-acceptance/ticket-24-manifest-check.txt` | 清单 `--check-only` 与 `--check` 全 PASS |
| `docs/runtime-acceptance/ticket-24-ruff.txt` | `ruff check src tests` → All checks passed |
| `docs/runtime-acceptance/ticket-24-mypy.txt` | `mypy` → Success: no issues found in 45 source files |

### 全量 pytest 的 11 项失败说明

`tests/test_check_gate.py`（5）、`tests/test_lock_sync.py`（1）、
`tests/test_pytest_isolation.py`（4）属本机环境性既有失败：缺少可离线同步的 `uv`
依赖缓存与 `.venv` 状态，与本票数据改动无关。

第 11 项 `tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`
为**时序相关的偶发失败**：同一批次里单独运行该用例、以及整文件运行
`tests/test_index_publish.py`（27 passed）均通过；把四个模块放在一起跑
（`test_check_gate` + `test_lock_sync` + `test_pytest_isolation` + `test_index_publish`）
也是 10 failed / 39 passed，不含该项。以上复跑记录见
`docs/runtime-acceptance/ticket-24-baseline-failures.txt`。

## 8. 结论

本票范围内的六条 AC 中，前五条 PASS，第六条 PASS（会话隔离与覆盖完整性成立，
但研究判定口径的人工复核记为 UNVERIFIED）。七个知识工具数量、Runtime 分离、
索引/版本契约与 stdio 纯净性均未受影响：`tools=7`、`batching=40 unmatched=[]`、
`new_version=False`（幂等）、`mypy`/`ruff` 全通过。

## 9. 审查整改记录（2026-10-29）

独立 Reviewer 对 0c40539 / 4598adc 的复核提出三类实质问题，本票据此整改：

1. **收录口径自相矛盾（3 条）**：`get_image_size`、`get_image_type`、`get_lines_xld`
   以 `iconic_object_array` 收录，但官方 Description 只描述单个对象，批量依据仅剩
   `-array` 类型标注；`get_image_size` 的记录自己在 `limits` 里已写明「官方只给出
   `-array` 类型标注，没有『可传多于一张』的文字说明」。这与分片文件头的收录口径
   冲突，已删除这三条，记录数 39 → 36。
2. **类型标注错误（1 条）**：`get_message_param` 的 `GenParamValue` 官方标注为
   `tuple(-array)`，原记录写成 `attribute.value(-array)`，已改正。
3. **章节指针不实（4 条）**：`get_descriptor_model_results`、`get_dl_model_layer`、
   `get_pair_funct_1d`、`get_stereo_model_param` 四页没有 `Result` 标题，已从
   `source_section` 移除。

同时复核了 Reviewer 指出的覆盖不一致：`get_measure_param` 与
`get_surface_model_param` 正文只有「names of the desired properties … corresponding
values」这类泛化句，没有 `get_stereo_model_param` 那种「provide a list (i.e., tuple)
of parameter names and get a list (tuple) of values that has the same length」的明确
批量表述，按本片口径不收录；已在 §2 与 §5 写清这条区分依据。

整改后 `shard-06.jsonl` SHA-256 为
`17c55f5843fd249de6c839cf74700f6fd89238acfcbba500e9885b3dcd00f8fc`。
