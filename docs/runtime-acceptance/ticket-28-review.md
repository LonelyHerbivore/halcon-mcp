# Issue #28 独立复核报告：批处理知识分片 10/12

- 日期：2026-10-29（+08:00）
- 角色：独立 Reviewer（Claude Code Worker，Orca Dispatch `ctx_468596acc94a`）
- 复核对象：Developer 提交 `fd548d3eff63f7dbfb640fc3836272c10a9b7b76`
  （分支 `LonelyHerbivore/halcon-issue17-28-developer`）
- 复核 worktree：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-28-reviewer`
  （分支 `LonelyHerbivore/halcon-issue17-28-reviewer`，初始 HEAD 与 Developer 完全一致）
- 冻结契约：#18 `docs/specs/halcon-operator-batching-knowledge.md`、
  `src/halcon_mcp/knowledge/batching.py`、`knowledge/batching/halcon-24.11.manifest.json`
- 验收依据：GitHub Issue #28 Acceptance Criteria

## 0. 结论

**review_passed**（三轮独立复核后最终判定）。

首轮复核判 review_failed：Developer 提交在覆盖度、契约合规、官方 URL/章节、
`parallel` 受控值、官方案例真实性、端到端链路上均达标，但存在 **14 处超出官方
文字可证范围的事实性缺陷**，已在复核 worktree 直接修复并提交 `854d539`（§3）。
修复后交独立 subagent 盲审，又经两轮 REVIEW_FAILED → 修复 → 复验，
依次提交 `e976ae3`（§3bis，8 处）与 `8856d5b`（§3ter，4 处）。
第三轮独立复核返回 REVIEW_PASSED，其提出的 2 处非阻塞残留亦已修正。
最终 6 类审计全零、23/23 官方案例逐字可验、11 项聚焦测试与 125 项知识测试
PASS、真实 stdio 端到端 15 项 PASS。

## 1. 复核方法（不采信 Developer 报告）

独立建立 review worktree，与 Developer 提交对齐后，用**本机真实官方文档**作为
唯一真值来源重新核验，不使用 Developer 的任何中间产物或结论：

- 官方真值：`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/*.html`
  （HALCON 24.11.1.0，2712 个算子页）
- 自写独立解析器：按 `<span id="参数名" class="parname"> … (input_control|input_object|output_object|output_control) </span><span>类型</span>`
  结构提取**每个参数的官方类型标注**，与记录文字逐项比对。
- 章节真值：`<h2 id="…">` 标题集合 + 页内加粗小标题（如 `Attention:`）。
- 案例真值：页面 `Example (HDevelop)` 段，规范化空白与 `\` 续行后逐字比对。
- 交叉验证：另用项目自带 `halcon` MCP `get_operator` 读取签名做第二来源比对。

## 2. 通过项（独立验证结果）

| 检查维度 | 结果 | 独立证据 |
| --- | --- | --- |
| 分片归属 | PASS | 93 条全部落在 `shards[9].operators` 的 199 个冻结算子内；无跨片、无重复名、按名升序 |
| 覆盖度 | PASS | 199/199 个算子页在本机真实存在（`owned without official html: 0`）；93 条有记录、106 条无记录 |
| 字段契约 | PASS | 全部 93 条通过 `parse_record`；无 `status/review_status/verified/unsupported/unknown` 等逐算子状态字段 |
| 官方 URL | PASS | 93/93 `source_url` 均为 `https://www.mvtec.com/doc/halcon/2411/en/<operator>.html` 且与算子名一致 |
| 官方章节指针 | PASS | 声称的 h2 章节全部真实存在；`Attention` 为页内加粗小标题（全项目既有惯例，107 条记录同用法） |
| `parallel` 受控值 | PASS | 93/93 与官方 Execution Information 一致（`not_parallelized` 89、`tuple_level` 2、`internal_data_level` 2）；逐页验证 `tuple level` / `internal data level` 原文 |
| 官方案例真实性 | PASS | 23/23 条 `example` 逐字来自官方 `Example (HDevelop)` 段（规范化后 100% 命中）；无案例的 70 条整条省略 `example`，无 null/空串占位 |
| 引用的官方原文 | PASS | 记录中「」引用的官方原文 100% 可在对应页面逐字找到 |
| 无越界改动 | PASS | `fd548d3` 与 `854d539` 均只改 `knowledge/batching/shards/shard-10.jsonl`；清单、导入器、产品代码、其他分片零改动 |
| 端到端链路 | PASS | 真实 HALCON → `index update` → 已发布 SQLite → 真实 stdio：15 项全 PASS（`batching=528 unmatched=[] operators=2387`、`tools=7`） |
| 七工具与 Knowledge/Runtime 隔离 | PASS | stdio 实测 `tools=7`，Knowledge MCP 只读、stdout 纯协议 |

## 3. 发现并修复的缺陷（14 处）

全部缺陷的共性：**记录文字超出了官方参数表类型标注所能证明的范围**，
属于 #18 规格明令禁止的「据参数名或类型猜测批量能力」。

### 3.1 九条把标量「参数名」写成可一次设多项（最严重）

官方参数表中这些算子的 `GenParamName` / `ParamName` / `LayerName` 标注为
**标量**（`attribute.name` 或 `string`，无 `-array`），一次调用只能设**一个**参数名；
只有对应的**值**参数 `GenParamValue` / `ParamValue` 才是 `attribute.value(-array)`。

| 算子 | 官方 `GenParamName`/`ParamName` 类型 | 原记录错误表述 |
| --- | --- | --- |
| `set_dl_model_param` | `attribute.name`（标量） | 「可一次给出多项参数值」 |
| `set_deep_ocr_param` | `attribute.name`（标量） | 同上 |
| `set_metrology_model_param` | `attribute.name`（标量） | 「可一次给出多项参数值（如相机内参与平面位姿）」 |
| `set_surface_model_param` | `attribute.name`（标量） | 「可一次给出多项参数值」 |
| `set_sheet_of_light_param` | `attribute.name`（标量） | 「一次调用可给出多项参数值」 |
| `set_dl_pruning_param` | `attribute.name`（标量） | 「可一次给出多项参数值」 |
| `set_dl_model_layer_param` | `ParamName` = `attribute.name`、`LayerName` = `string`（均标量） | 「可一次给出多项参数值」 |
| `set_compute_device_param` | `string`（标量） | 「可一次给出多项参数值」 |
| `set_camera_setup_param` | `attribute.name`（标量） | 「可一次对多相机设置多项参数」 |

决定性反证：这些页面的 Description 中**完全没有** `multiple` / `tuple of` /
`in one call` / `at once` 一类批量措辞（逐页全文检索为空）。其中
`set_sheet_of_light_param` 官方原文明确写 **"set or change a single parameter"**。

修复：统一改为「单个参数名的取值可以一次给成元组，不必把该参数拆成多次调用」，
并在 `input_rule` 显式标注参数名参数为标量。

### 3.2 `set_calib_data_cam_param`：虚构参数名 + 类型失真

- 记录提到 `OfficialCameraIdx`，**该名称在官方页面根本不存在**（页面参数只有
  `CalibDataID` / `CameraIdx` / `CameraType` / `CameraParam`）。
- `CameraParam` 官方类型为 **`campar`**（单个相机的完整内参），记录误写为 `number-array`。
- 修复：删除虚构名称；`CameraParam` 类型改为 `campar`；`benefit` 改为
  「`CameraIdx` 是 `number-array`，可一次为多个相机索引设置初始内参」。

### 3.3 两处引用官方页面不存在的算子名

- `set_camera_setup_cam_param`：`output_rule` 声称「执行 `calibrate_cameras` 前所有
  相机都必须设置」，但 `calibrate_cameras` **在该页面完全不出现**。修复：删除该断言。
- `set_line_style`：`output_rule` 写「用于之后 `disp_xld`、`disp_obj` 等输出算子」，
  官方页面只点名 **`disp_region` / `disp_line` / `disp_polygon`**。修复：改为官方点名的三个。

### 3.4 三条 `mode=mixed` 越界

`set_camera_setup_param`、`set_io_channel_param`、`set_scene_3d_instance_param`
均**没有任何图标输入参数**（全部为 `input_control`），`mixed` 语义要求同时存在
图标数组与控制元组。修复：三者的 `mode` 改为 `control_tuple`。

修复后 `mode` 分布：`control_tuple` 70、`iconic_object_array` 15、
`control_tuple_broadcast` 8、`mixed` 0。

## 3bis. 第二轮修复（独立 subagent 复核 `854d539` 后）

第一轮修复提交 `854d539` 交由独立 subagent 用官方 HTML 盲审，返回 REVIEW_FAILED，
指出 3 类同构漏修与 3 处次要失真。逐条用官方原文独立确认后修复，提交 `e976ae3`：

| 算子 | 问题 | 官方证据 | 修复 |
| --- | --- | --- | --- |
| `set_regularization_params_class_mlp` | 仍写「可一次给出多项正则参数的初始值」，与已修 9 条同构越界 | 参数表 `GenParamName (input_control) string`（标量）；原文 "The regularization parameter to be set is specified with GenParamName"；"Alternatively, four values can be specified" 指**同一**参数的取值元组 | 改为「单个参数名的取值可给成元组」，`input_rule` 标注 `GenParamName` 为标量 |
| `set_regularization_params_ocr_class_mlp` | 同上 | 参数表 `GenParamName (input_control) string`（标量） | 同上 |
| `set_dl_pruning_param` | 可设参数清单来源写成 `get_dl_pruning_param` | 本页原文 "…is given in **get_dl_model_param**"；`get_dl_pruning_param` 页不含 "settable parameters" | 两处改为 `get_dl_model_param` |
| `set_dl_model_layer_weights` | 页面有 `Example (HDevelop)` 但记录漏采 | 官方示例含 `set_dl_model_layer_weights (WeightsArray, DLModelHandle, 'conv', 'weights')` | 补入 example + example_source，source_section 追加 Example (HDevelop) |
| `set_lut` | 同上 | 官方示例循环体 `set_lut(WindowHandle,LUTs[i])` | 同上 |
| `set_calib_data` | 「修改 CalibDataID 状态」归到 Attention | 该页**无** Attention 章节；原文在 Execution Information（"modifies the state of the following input parameter…"） | 改为 Execution Information |
| `set_data_code_2d_param` | 「重置训练状态」泛化到所有参数修改 | 原文作用域限定 `'default_parameters'`："In addition to the parameter values, the training state of the model is reset." | 收窄到 `GenParamName='default_parameters'` |
| `set_bar_code_param_specific` | `GenParamName` 类型写成 `string(-array)/attribute.name(-array)` 二选一 | 官方单一类型 `attribute.name(-array)` | 改为单一类型 |

第二轮修复后：6 类独立审计全零、官方案例 23/23 逐字可验、
`mode` = `control_tuple` 70 / `iconic_object_array` 15 / `control_tuple_broadcast` 8、
11 项聚焦测试与 125 项知识测试 PASS、真实 stdio 端到端 15 项 PASS。

## 3ter. 第三轮修复（独立 subagent 复核 `e976ae3` 后）

第二轮复核返回 REVIEW_FAILED，指出 `set_bar_code_param_specific` 的组合表越界
（仅改了 `input_rule` 类型，`benefit`/`limits` 仍与官方组合表冲突）及 2 处次要断言。
逐条用官方原文确认后修复，提交 `8856d5b`：

| 算子 | 问题 | 官方证据 | 修复 |
| --- | --- | --- | --- |
| `set_bar_code_param_specific` | `benefit` 称「三者都可传多值元组」、`limits` 称「全为多值或多值与单值混用」 | 官方组合表 4 行：`(single,single,single)` / `(single,multi,multi)` / `(multi,single,multi)` / `(multi,single,single)`，**GenParamName 列恒为 single-valued** | 逐条列出四种合法组合并点明 GenParamName 恒为单值；`benefit` 改为「CodeTypes 与 GenParamValue 可传多值元组」 |
| `set_scene_3d_instance_pose` | `limits` 称「位姿长度须为 7」 | 该页全文无 `7`、无 `Number of elements`、无 `length` | 改为「官方未在本页声明位姿的长度要求」 |
| `set_aop_info` | `limits` 称 InfoName「只支持」两项 | Description 只列 `max_threads`/`split_level`，但参数表 Suggested values 另含 `'model'` | 如实区分 Description 段与参数表 Suggested values |

第三轮独立复核返回 **REVIEW_PASSED**，另提 2 处非阻塞残留，已一并修正：
`set_bar_code_param_specific.input_rule` 的「三个多值元组」改为官方原文的
「一个多值元组对另一个多值元组」（官方原句为两个多值元组）；两份报告的
`shard-10.jsonl` SHA-256 同步为最终值。

> 复核者实测确认：`set_bar_code_param` 的 `source_section` 引用 `Attention` 属**正确**——
> 该页以 `<span class="parcat">Attention:</span>` 行内小标题形式存在（全仓 107 条
> Attention 引用中 106 条为 h2、1 条为本条的行内形式），不是缺陷。

## 4. 修复后独立复验

| 检查 | 结果 |
| --- | --- |
| mode 与官方类型标注自洽（iconic/control/mixed） | 0 问题 |
| 「」引用官方原文逐字存在 | 0 问题 |
| `example` 逐字来自官方 `Example (HDevelop)` | 23/23，0 问题 |
| 官方有 HDevelop 案例但记录未采集 | 0 条 |
| `source_section` 章节真实存在 | 0 问题 |
| 记录中的算子名在本页出现 | 0 问题 |
| 记录中的参数名真实存在且类型一致 | 0 问题 |
| 聚焦测试 `tests/test_batching_shard10.py` | 11 passed |
| 知识相关测试（batching/shard/knowledge） | 125 passed, 4 skipped（缺 halcon 绑定） |
| 真实 stdio 端到端 `scripts/e2e_issue28_batching.py` | 15 项全 PASS |

## 5. 指纹（复核修复后）

| 项目 | 值 |
| --- | --- |
| `shard-10.jsonl` SHA-256 | `6b52b039d3d74f4c676329fdaee23744f6f7d91830a3897b6ec106c5ce9ea3ac` |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |
| 本片冻结算子数 / 已查阅 / 有记录 / 无记录 | 199 / 199 / 93 / 106 |
| 官方案例 / 无案例 | 23 / 70 |

## 6. 未验证与边界（UNVERIFIED）

1. **Runtime 实测**：本机 `halcon` Python 绑定不可用
   （`HALCON_MCP_RUNTIME_PYTHON` 指向的解释器无 `mvtec-halcon`），
   因此无法用真实算子调用反证「一次只能设一个参数名」。
   该判定依据为**官方参数表类型标注 + Description 无批量措辞**，属文档级证据，
   非运行时实测 → 结论强度记为文档级。
2. **B 级证据的收录口径**：本片 `set_*_param` 家族多数依据「参数类型标为 `-array`」，
   证据强度弱于正文明确批量表述的 A 类；本复核已把越界的 9 条收紧到类型可证范围，
   但「是否应收录」仍属研究判断。
3. **全量 pytest**：本 worktree 无法离线安装 dev 依赖（`ruff` 等不在 uv 缓存），
   全量 pytest 未跑；已跑与本票相关的 125 项知识测试全通过。

## 7. 未做的动作（按任务边界）

- 未合并、未关闭 Issue、未推送共享分支。
- 未修改其他分片、清单、导入器、Setup、Golden JSON、系统配置或 C 盘项目文件。
