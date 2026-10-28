# Issue #22 开发报告：批处理知识研究分片 04/12

- 日期：2026-10-28（+08:00）
- Issue：[#22 HALCON 批处理知识研究 04/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/22)，父规格 #17，前置 #18
- 分支：`LonelyHerbivore/halcon-issue17-22`；工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-22`
- base：`6621402`（`integration/issue-16` 已合入 #18 最小纵向切片的受控集成点）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、Issue #22 六条 AC、`docs/runtime-acceptance/ticket-18-development.md`

## 1. 交付概要

本票只做一件事：把**分片 04/12** 的 199 个有效算子名逐个对照本机 HALCON 24.11
官方 Operator Reference，把**有官方文字依据**的批处理语义写成该分片独立的策编
JSONL；再通过 #18 已冻结的 JSONL → SQLite → `get_operator` 路径验证对 Agent 可用。

- **改动文件**：`knowledge/batching/shards/shard-04.jsonl`（唯一产品数据改动，106 条记录）
- **本票新增的验证资产**：`tests/test_shard04_batching.py`（8 项分片专属回归）、
  `scripts/e2e_issue22_shard04.py`（13 项真实 e2e，与既有 `e2e_issue18_batching.py`
  同一形态），以及 §6 的 4 份证据文件。
- **未改动**：导入器 `knowledge/batching.py`、`knowledge/build.py`、七个知识工具、
  `halcon_usage_guide`、Runtime MCP、`current.json` 发布逻辑、其他 11 个分片、清单文件。

## 2. 研究范围与汇总证据（不建逐算子状态表）

| 项目 | 数值 |
| --- | --- |
| 分片算子名数量（清单冻结范围） | **199**（`dev_set_system` … `fft_generic`） |
| 实际逐个查阅的官方页面 | **199 / 199**（本机页面全部存在，页面版本均为 24.11.1.0） |
| 生成策编记录 | **106** |
| 记录模式分布 | `iconic_object_array` 76、`control_tuple` 16、`control_tuple_broadcast` 13、`mixed` 1 |
| 记录并行标注分布 | `tuple_level` 63、`not_parallelized` 34、`internal_data_level` 9 |
| 带官方案例的记录 | **10**（全部来自同页 `Example (HDevelop)` 章节） |
| 未生成记录 | **93**（分类见 §3.3，均属无官方批量依据或交互式绘制） |
| 分片清单指纹 | `halcon-24.11.manifest.json` sha256 `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |
| 本分片文件指纹 | `shard-04.jsonl` sha256 `702393520ea5a51be19a41254686c0320c94679603a136a5298cda961daa2fe1`（77422 字节） |

清单自洽复核：`python scripts/build_batching_manifest.py --check-only` → 7 项全 PASS
（12 片、无重复 2387、升序、198..199、文件齐全、计数一致）。

## 3. 逐条 AC 对照

### AC1 逐个核对分片 04 的每个有效算子名，不臆测广播

**PASS**。199 个名字全部打开本机 `doc/html/reference/operators/<name>.html`
（HALCON-24.11-Progress-Steady，页面版本 24.11.1.0），抽取 Description /
Attention / Parameters / Execution Information / Example (HDevelop) 五个章节正文后
逐条判断。**广播语义只采信页面里显式出现的「Parameter Broadcasting」段落**，
`(-array)` 类型标注与签名本身不作为广播依据（见 §3.1 的反例处理）。

### AC2 只写有官方依据的结构化短记录，逐条附版本与章节；不伪造、不建状态字段

**PASS**。106 条记录均带 `halcon_version: "24.11"`、`source_url`（本算子官方页）、
`source_section`（真实存在的章节名）。校验脚本对全部记录做了三项机器核对：

1. `source_section` 里每个章节名都必须在该页面真实存在且非空 —— **286 个章节指针全部命中**；
2. `parallel` 取值必须与官方 Execution Information 原文逐字对应，且当官方同时列出
   其他并行级别时，`limits` 必须如实注明 —— 22 条多级并行算子已注明；
3. `source_url` 必须是本算子自己的官方页。

全部分片记录中不存在 `status` / `review_status` / `verified` / `unsupported` /
`unknown` 任何逐算子状态字段（由 `test_shard04_records_stay_inside_its_manifest_scope`
与 e2e `shard-04-data-contract` 双重断言）。

### AC3 官方案例只在真实存在时摘录；无案例省略字段；单对象案例不得称批量

**PASS**。10 条带 `example` 的记录，其 `example` 均为该页 `Example (HDevelop)`
章节里**原文出现**的调用片段（校验脚本做空白归一与续行 `\` 归一后逐字比对，
10/10 命中）。其中 9 条在 `limits` 里显式写明官方示例不是批量示例：

- `distance_pl` / `distance_pp` / `distance_ps`：单次单组参数调用；
- `distance_sl` / `distance_sr` / `distance_ss`：示例用 `for` 循环逐次调用单组参数；
- `disp_ellipse` / `elliptic_axis`：示例把批量算子的输出喂给显示，本身仍是单组调用；
- `dual_rank`：示例只传一张图。

`expand_region` 是唯一真正的批量示例（示例把 `connection` 的输出整批传入一次调用），
该条已如实标注为批量用法。

无案例的 96 条记录**完全没有** `example` / `example_source` 键（不是 null、不是空串）。

### AC4 沿用 #18 数据契约、分片专属输出、不重叠；交付汇总证据

**PASS**。字段集合严格等于 `batching.py` 的 `_REQUIRED_FIELDS` ∪ `_OPTIONAL_FIELDS`；
`load_batching()` 走完整校验（清单归属、越片、重复名、受控词表、MVTec 来源、版本），
106 条全部通过且无一条落在其他分片。跨片不重叠由清单冻结保证（分片 04 的 199 个名字
与其他 11 片互斥，`--check-only` 的 `no-duplicates` 项覆盖）。

### AC5 导入测试索引后抽查 compact/full 具体返回，保持工具兼容

**PASS**，真实 stdio 回执见 §5。抽查覆盖四种形态：

| 形态 | 算子 | 实测返回 |
| --- | --- | --- |
| 广播 + 有案例 | `distance_pp` | `{"mode": "control_tuple_broadcast", "benefit": …, "example": "distance_pp (Row1, Column1, Row2, Column2, Distance)"}` |
| 控制元组 + 无案例 | `disp_circle` | `{"mode": "control_tuple", "benefit": …}`，无 `example` 键 |
| 图标对象数组 + 有案例 | `elliptic_axis` | `{"mode": "iconic_object_array", …, "example": "elliptic_axis(Seg,Ra,Rb,Phi)"}` |
| 无 batching | `dev_set_system` | 只有原签名，`batching` 键不存在 |

full 模式另给出 `input_rule` / `output_rule` / `parallel` / `source_url` / `source_section`；
`batch` 多名称查询保持请求顺序、重复项保留，第三条（`dev_set_system`）如实为 `None`。

### AC6 一轮新会话可完成；预算不足须提交可恢复部分并标 UNVERIFIED

**PASS**。本票在一轮会话内完成全部分片研究，未留半途状态；仍存在的未验证项见 §7。

## 3.1 关键取舍：广播与并行的判定规则

1. **广播只认「Parameter Broadcasting」段落**。13 个 `distance_*` 页面有该段落，
   因此记为 `control_tuple_broadcast`。`distance_pc` / `distance_point_line` /
   `distance_point_pluecker_line` 页面**没有**该段落，但正文明确写「one or several
   points」/「input tuples can define 1 or n points」，属于**元组整体表达批量**，
   记为 `control_tuple`，并在 `input_rule` 里引用原文句子。
2. **`(-array)` 不等于批量**。`disp_arc` 的 `BeginRow/BeginCol` 标注为 `-array`，
   但正文另写「draw several arcs with one call by using tuple parameters」，两者
   表述不完全一致；记录如实写明这一点，并把 `limits` 标为「以实机行为为准」。
3. **并行与批量分两栏**。`dilation_circle` 等 12 个形态学算子页面明确写「applied
   to each input region separately」并同时是 `tuple_level`，因此既写
   `iconic_object_array` 又写 `tuple_level`；`expand_gray` / `expand_region` 页面
   明确写「processes all regions simultaneously」，因此 `limits` 里点明**批量调用
   与逐区域调用的语义不同，不能把 for 循环等价替换**。
4. **`fast_threshold` 反向提示**。官方 Attention 明说 SSE2 多核机器上 `threshold`
   很可能更快，记录照抄该约束，避免 Agent 误以为 `fast_*` 一定更快。

## 3.3 未生成记录的 93 个算子分类（不设状态字段，仅汇总）

| 分类 | 数量 | 说明 |
| --- | --- | --- |
| 交互式绘制 | 20 | `draw_*`：正文明确要求鼠标交互，无批量语义 |
| 语言构造 / 页面无执行信息 | 11 | `else` `elseif` `endfor` `endif` `endswitch` `endtry` `endwhile` `exit` `executable_expression` `export_def` `encrypt_serialized_item`：属语法构造，页面无 Execution Information，无批处理语义 |
| 单帧可视化 | 1 | `disp_caltab`：把标定板模型投影到窗口，输入为单个标定板描述与相机参数，无批量语义 |
| HDevelop 开发态设置 | 12 | `dev_*`：窗口/工具/更新开关，控制参数本身是单值 |
| 单对象或无批量证据 | 49 | 如 `dual_quat_compose`、`evaluate_class_*`、`eigenvalues_*`、`do_ocr_single*`、`disp_image`、`edges_sub_pix`、`edges_object_model_3d` 等：页面未写可批量输入，或仅写内部并行而无批量调用形式 |

**缺 `batching` 字段只表示本分片没有策编知识，不表示该算子不支持批处理。**

其中 9 个算子的官方参数表已标注对象数组输入（`difference_closed_contours_xld`、
`difference_closed_polygons_xld`、`disp_obj`、`disp_xld`、`dist_ellipse_contour_xld`、
`distance_contours_xld`、`distance_transform`、`drag_region2`、`drag_region3`），
本票未为其单独策编记录。这是**覆盖缺口**，需在后续补研时按官方正文决定是否登记，
不能据此认定它们没有批量语义。

## 4. 实际命令与结果

```bash
# 1) 静态检查
.venv/Scripts/ruff.exe check src tests scripts packaging      # All checks passed!
.venv/Scripts/mypy.exe                                        # Success: no issues found in 45 source files

# 2) 分片清单自洽
python scripts/build_batching_manifest.py --check-only
# → 7 项全 PASS（12 片 / 无重复 2387 / 升序 / 198..199 / 文件齐全 / 计数一致）

# 3) 聚焦测试（本票新增 8 项 + #18 既有 19 项）
python -m pytest -q tests/test_shard04_batching.py tests/test_batching_knowledge.py
# → 27 passed

# 4) 相关回归
python -m pytest -q tests/test_shard04_batching.py tests/test_batching_knowledge.py \
  tests/test_knowledge_index.py tests/test_index_publish.py tests/test_mcp_tools.py \
  tests/test_mcp_stdio_server.py tests/test_cli.py
# → 165 passed

# 5) 真实 e2e（本票新增，含对官方页面的逐条交叉核对）
python scripts/e2e_issue22_shard04.py        # → 13 项全 PASS

# 6) #18 e2e 回归（同一策编源、同一索引链路）
python scripts/e2e_issue18_batching.py       # → 13 项全 PASS

# 7) 全量
python -m pytest -q                          # → 10 failed, 1049 passed, 10 skipped
```

**关于全量测试的 10 个失败**：`test_check_gate.py`(5)、`test_lock_sync.py`(1)、
`test_pytest_isolation.py`(4)，失败原因均为该 worktree 缺 `.venv`、`uv` 不可用、
子进程缺 `ComSpec`，属**既有环境缺陷**；单独复跑同三组得到**完全相同的 10 个失败**
（`10 failed, 12 passed`），与 #18 报告记录一致，非本票回归。

## 5. 真实 e2e 回执（`scripts/e2e_issue22_shard04.py`，全文见证据文件）

```
[PASS] curated-source-loads — records=110
[PASS] shard-04-data-contract — records=106/199 sorted+unique+in-scope
[PASS] shard-04-matches-official-pages — records=106 sections=286 examples=10
[PASS] index-imports-shard04 — batching=110 unmatched=[] operators=2387
[PASS] index-update-idempotent — new_version=False
[PASS] current-json-published — db_file=versions/knowledge-20261028T225657-e1ec0897.db
[PASS] stdio-seven-tools — tools=7
[PASS] compact-broadcast-with-example — {"mode": "control_tuple_broadcast", …,
        "example": "distance_pp (Row1, Column1, Row2, Column2, Distance)"}
[PASS] full-broadcast-rules — {"parallel": "internal_data_level",
        "source_url": "https://www.mvtec.com/doc/halcon/2411/en/distance_pp.html"}
[PASS] compact-control-tuple-no-example — {"mode": "control_tuple", "benefit": …}
[PASS] compact-iconic-array-with-example — {…, "example": "elliptic_axis(Seg,Ra,Rb,Phi)"}
[PASS] operator-without-curated-entry-omits-batching — signature=dev_set_system( : : SystemParameter, Value : )
[PASS] batch-keeps-order-and-batching — modes=['control_tuple_broadcast', 'control_tuple', None]
RESULT: PASS
```

真实环境：HALCON 24.11.1.0，operators=2387 / examples=1002 / guides=1599；
策编记录合计 110 条（#18 的 4 条 + 本片 106 条），`batching_unmatched=0`。

`shard-04-matches-official-pages` 是本票最关键的证据：它把 106 条记录逐条对回
本机官方帮助页，核对 **286 个章节指针全部真实存在且非空**、**全部 `parallel` 取值与
Execution Information 原文逐字一致**、**10 条 `example` 全部能在官方示例原文中找到**。

## 6. 证据文件

| 文件 | 内容 |
| --- | --- |
| `docs/runtime-acceptance/ticket-22-e2e.txt` | 本票 e2e 全部 13 项回执（含官方页面交叉核对，`RESULT: PASS`） |
| `docs/runtime-acceptance/ticket-22-pytest.txt` | 聚焦 + 相关回归 pytest 输出（165 passed） |
| `docs/runtime-acceptance/ticket-22-full-suite.txt` | 全量 pytest 输出（含 10 个既有环境失败） |
| `docs/runtime-acceptance/ticket-22-static.txt` | ruff / mypy / 清单自洽输出 |

## 7. 未验证（UNVERIFIED）与已知边界

- **未做逐算子 Runtime 实测或性能基准**：本票按规格只做文档研究，`benefit` 文案
  一律用「可能减少重复调用」，没有任何加速承诺。标 **UNVERIFIED**（不在本票范围）。
- **`disp_arc` 的批量语义存在文档内部张力**：正文说可一次画多条弧，但参数类型标注
  只把起点标为数组。记录如实保留这一矛盾并提示以实机行为为准，**该条目的批量调用
  形式未在 HALCON 中实跑验证**，标 **UNVERIFIED**。
- **`expand_gray` / `expand_gray_ref` 的官方示例是 C++ 代码**：本机页面的
  `Example (HDevelop)` 章节里实际放的是 C++ 片段（`ExpandGray1` / `ExpandGrayRef`），
  不是 HDevelop 调用，因此**未摘录 `example`**；批量调用的 HDevelop 形式未实跑，
  标 **UNVERIFIED**。（`expand_region` 不属此列：该页有真正的 HDevelop 示例，
  已按原文摘录。）
- **冻结发行包内策编源可读性**：沿用 #18 的结论，本票未构建 PyInstaller/Setup，
  分片能否在冻结产物中被 `default_batching_root()` 读到仍为 **UNVERIFIED**。
- **`check.sh` 未运行**：依赖 `uv` 与完整 `.venv`，该 worktree 无此环境；改以
  ruff + mypy + pytest 三条等价检查代替，`check.sh` 结论 **UNVERIFIED**。
- **其他 11 个分片仍为待研究状态**：本票只填分片 04，跨分片完整覆盖由后续票负责。

## 8. 兼容性影响

- 只新增策编数据，未改代码；`SCHEMA_VERSION`、表结构、工具签名、Runtime 契约、
  stdio 纯净性、`current.json` 不可变发布语义**全部未变**。
- 七个知识工具数量不变（e2e 实测 `tools=7`），Knowledge / Runtime 进程分离不变。
- 索引内容指纹因策编源变化而更新，重复构建保持幂等（e2e `index-update-idempotent`）。
- 缺 `batching` 字段的算子行为与 #18 之前完全一致，签名、来源、版本照常返回。
