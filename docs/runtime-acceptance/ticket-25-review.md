# Issue #25 独立审查报告：批处理知识分片 07/12

- 日期：2026-10-29（+08:00）
- 审查对象：`6f81471`（`LonelyHerbivore/halcon-issue17-25`，base `6621402`）
- 审查 worktree：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-25-review2`
- 审查范围：仅 #25；未改动 Worker worktree、其他票与产品代码
- 审查结论：**首轮 review_failed → 修复后 review_passed（待独立复 Agent 复核确认）**

## 1. 首轮审查结论：review_failed

对 83 条记录逐条回读本机 HALCON 24.11.1.0 官方帮助页
（`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/*.html`），
发现两类必须修复的缺陷。

### F1（严重）3 条记录的语义与报告自述的收录口径矛盾

报告 §2 明确「不登记」的第三类为「语义是把多个输入**聚合**成单个结果、写不出输入输出
对应关系」。但这 3 条记录的 `output_rule` 自己就写明了不满足逐项对应：

| 算子 | 官方事实 | 记录原文 |
| --- | --- | --- |
| `interjacent` | 输出 `RegionInterjacent` 为**单个** region，官方参数表标注 `region`（无 `-array`）；Execution Information 为 `Processed without parallelization` | `output_rule`：「RegionInterjacent 是单个 region，包含全部分割线，**不与输入区域逐一对应**」 |
| `intersection_closed_contours_xld` | 整组轮廓共同围成一个区域，输出为交集区域的边界集合 | `output_rule`：「**与单条输入轮廓不一一对应**」；`limits`：「输出条数与输入条数无固定关系」 |
| `intersection_closed_polygons_xld` | 同上，`xld_poly(-array)` 输入、`xld_poly(-array)` 输出，无逐项对应 | `output_rule`：「**与单个输入多边形不一一对应**」 |

更直接的自相矛盾：报告 §6 的「B 类：输出是聚合结果、无法按下标对应」名单里**点名**
写出了 `intersection_closed_contours_xld`/`_polygons_xld`，但这两条同时存在于数据文件中。
同一条记录既被声明为「已收」，又被声明为「按聚合口径不收」。

这三条即使能传入元组，也不满足 AC 第 1 条要求的「输出对应」可写清，且与
`docs/specs/halcon-operator-batching-knowledge.md` 的「输出对应关系」要求相悖。

### F2（中等）3 条记录的 `source_section` 指向官方页面不存在的章节

`highpass_image`、`laplace`、`laplace_of_gauss` 的 `source_section` 均以
`Example (HDevelop)` 结尾，但三个页面的示例段实际标签只有 `Example (C)`（经枚举页面
全部 `Example (...)` 标签确认）。这三条的 `limits` 里已如实写明「官方页面只有 C/C++
示例，没有 HDevelop 示例，故不收录案例」，`source_section` 却仍保留该章节指针，
属于自称「每条都带可核验章节指针」的失效引用。

按 spec：「每条都必须带官方帮助页 URL 与章节指针，否则视为不可信记录」。

### F3（轻微）报告数字与实现不符

§7 称 `tests/test_batching_shard07.py` 为「10 项」，实际文件内为 11 个 `def test_`。

## 2. 已核验通过的项（首轮即 PASS，与缺陷无关）

| 核验项 | 结果 |
| --- | --- |
| 记录数 83、字段契约 `parse_record` 全通过、必需字段无缺失 | PASS |
| 全部记录落在 `shards[6].operators` 的 199 个冻结名内；无越片、无重复、按名排序 | PASS |
| 199 个算子官方 HTML 全部存在（`missing html: []`） | PASS |
| 83 条 `source_url` 全部为 `https://www.mvtec.com/doc/halcon/2411/en/` 前缀 | PASS |
| `parallel` 字段：每条声明都能在对应页 Execution Information 找到官方原句（0 条不符） | PASS |
| 22 条 `example` 逐字比对（续行续行符归一化后）全部命中原页 HDevelop 示例 | PASS |
| `example` 与 `example_source` 成对出现；无 `example` 时不残留 `example_source` | PASS |
| 无 `status`/`review_status`/`verified`/`unsupported`/`unknown` 占位字段 | PASS |
| `benefit` 无任何加速断言（关键词 加速/更快/提升性能/速度 命中 0 条） | PASS |
| 参数类型标注（`-array`、`point.y(-array)` 等）逐条在官方页面字面存在 | PASS |
| 清单 SHA-256 未改动（`4ae8902…` 与 base 一致）；`--check-only` 与 `--check` 全 PASS | PASS |
| 改动面：仅 `shard-07.jsonl` + 报告/证据 + 本票测试与 e2e 脚本；未动产品代码、导入器、MCP 契约、其他 11 个分片 | PASS |
| 静态检查 `ruff` + `mypy` | PASS |
| 真实 e2e（HALCON → SQLite → stdio）13 项 | PASS |

## 3. 修复内容（Reviewer 在本 worktree 内执行）

1. **删除** `interjacent`、`intersection_closed_contours_xld`、`intersection_closed_polygons_xld`
   3 条记录。这三条的官方语义是整组输入共同决定一个结果，与报告自述的收录口径
   和规格的输出对应要求冲突；删除后它们回到「无策编记录」一侧，与报告 §6 一致。
2. **修正** `highpass_image`、`laplace`、`laplace_of_gauss` 的 `source_section`，去掉
   官方页面并不存在的 `Example (HDevelop)` 章节指针（保留真实的 Parameters / Attention /
   Execution Information），`limits` 里「只有 C/C++ 示例」的说明保持原样。
3. **同步** `docs/runtime-acceptance/ticket-25-development.md`：§1、§2、§3 指纹与分布、
   §4 逐条 AC 证据、§5 UNVERIFIED 计数、§6 名单、§7 证据清单、§9 新增修复记录；
   记录数 83 → 80、有案例 22 → 21、无记录 116 → 119、`parallel` 中 `not_parallelized` 22 → 19、
   `iconic_object_array` 66 → 63。
4. 报告 §7 的测试项数由 10 改为实际的 11。

修复后 `shard-07.jsonl` SHA-256：
`22a0145dedf375554ab8fed0fcb0101bae5af6deec53f96d004d86651e758e3d`

## 4. 修复后复验

| 项 | 结果 | 证据 |
| --- | --- | --- |
| 记录数 / 分布 | 80 条；`iconic_object_array` 63、`control_tuple` 14、`mixed` 2、`control_tuple_broadcast` 1；`tuple_level` 59、`not_parallelized` 19、`internal_data_level` 2 | 本次脚本核算 |
| 有案例 / 无案例 | 21 / 59 | 本次脚本核算 |
| 冻结范围内 | 无越片记录；无记录算子 119 | 本次脚本核算 |
| 章节指针真实性 | 0 条虚假 | 逐条比对官方 HTML |
| `example` 逐字 | 21 条全部命中原页 HDevelop 示例 | 续行归一化后比对 |
| 加速断言 | 0 条 | 关键词扫描 |
| 聚焦测试 | `tests/test_batching_shard07.py` + `tests/test_batching_knowledge.py` → **30 passed** | `ticket-25-review-pytest-focused.txt` |
| 真实 e2e | **13 项全 PASS**，`batching=84 records=84 unmatched=[] operators=2387` | `ticket-25-review-e2e.txt` |
| 清单校验 | `--check-only` 与 `--check` 全 PASS | `ticket-25-review-manifest.txt` |
| 静态检查 | ruff All checks passed；mypy 45 files 无问题 | `ticket-25-review-static.txt` |
| 全量 pytest | 1052 passed / 10 failed / 10 skipped | 见下 |

### 全量 pytest 的 10 项失败与会否归因本票

失败集中在 `tests/test_check_gate.py`（5）、`tests/test_lock_sync.py`（1）、
`tests/test_pytest_isolation.py`（4）。这三份文件不 import `batching`，也不读取
`knowledge/`；`test_lock_sync` 的失败原因是离线 `uv sync --check` 无本地依赖缓存，
`test_pytest_isolation` 的失败原因是本 worktree 首次运行缺少 `.cache/pytest-basetemp`
父目录（补建后分片测试即全通过）。与 Worker 报告的基线归因一致，判为环境既有失败，
非本票引入。

## 5. 保留的 UNVERIFIED

1. **判定口径的人工复核**：78 条收录与 121 条不收录的划分仍需第二人逐条确认。
   本次审查已核对全部记录字段与出处，但「某算子是否值得收录」属研究判断。
2. **B 级证据口径**：B 类 61 条（B1 48 + B2 12 + B3 1）中，多数依据是「参数类型为
   数组 + 官方 tuple 级并行」，正文并无 `in one call` 一类文字。该口径比 #24 分片
   保守口径宽，属研究判断，记为 UNVERIFIED。
3. **未做 Runtime 实测**：按 #25 编排限制，本票不做逐算子执行与耗时基准，
   所有性能相关结论均不宣称。

## 6. 结论

首轮 **review_failed**（F1 严重、F2 中等、F3 轻微）。修复后数据、报告与证据自洽，
聚焦测试、真实 e2e、清单校验、静态检查全部通过，改动面未越界。

**修复后判定：review_passed**（须经独立复 Agent 复核确认后生效，见 §7）。

## 7. 独立复核（第一轮盲审）

派独立子 Agent 在无本轮结论上下文下盲审，结论 **review_failed**，提出 D1–D6。

### D1（严重）`integer_to_obj` 把官方原句写反 — **采纳，已修**

官方 Description：「if you pass the value 0 in SurrogateTuple, the program will crash
because 0 is no valid pointer」。原 `limits` 写成「代理值为 0 的元素不产生对象」，
把崩溃级误用降级为安全跳过。已改为如实警示。**已核对官方页确认。**

### D2（严重）两条记录输出不可按下标对应 — **部分采纳**

- `intersection_region_contour_xld`：官方输出是被命中区域切出的轮廓段，`'lines'` 模式
  还会把线段切成多段，与输入逐条无对应。**已移除**（与上一轮删除的三条同型）。
- `local_max_contours_xld`：**保留**。它与已接受的 `select_shape`（shard-10）同型——
  输出元素取自输入、不新增不合并，属「筛选式批量」。但原 `output_rule` 暗示了顺序对应，
  官方并无此承诺，已改为如实说明「官方未承诺输出顺序与输入一致」。

### D3（中等）5 条 `control_tuple` 记录不满足 B 类 — **不采纳，改为口径澄清**

盲审的 B 类定义取自本报告旧版文字「`-array` **且** tuple 级并行」。但：
1. 规格 Implementation Decisions 要求知识覆盖「输入类型、参数广播、数量约束」；
2. `batching.py` 的 `MODES` 词表本身就含 `control_tuple`，user story 7 要求区分
   「对象数组」与「控制元组」；
3. 这 5 条（`get_y_value_funct_1d`、`image_points_to_world_plane`、
   `interpolate_scattered_data`、`intersect_lines_of_sight`、`intersection_ll`）
   的参数表都明确带 `-array` 标注，即官方声明可接收数组——这是可批量输入的直接证据。

问题在于**报告自述**与数据脱节，而非数据本身。已把 §2 的 B 类定义改写为
「类型标注证明可批量输入」并拆成 B1（另加 tuple 级并行佐证）与
B2（仅有类型标注），同时在 §5 把 B2 记为 UNVERIFIED。当时的 B1/B2 条数写成了
全体 `parallel` 分布（59 / 18），该口径错误已在 §12.3 修正。

### D4（中等）`map_image` 输出对应为推断 — **采纳，已修**

官方页无「每个输入图像对应一个输出图像」原句，仅说明输出尺寸由 Map 宽高决定。
`output_rule` 已改为如实说明「未说明多图输入时输出张数与输入的对应关系」。

### D5（轻微）4 处 `limits` 查无实据 — **采纳，已修**

| 算子 | 原写法 | 官方实际情况 | 改为 |
| --- | --- | --- | --- |
| `max_diameter_object_model_3d` | 模型点数多时凸包计算开销大 | 全页无 cost/time 字样 | 改抄凸包原句 |
| `get_value_matrix` | Row/Column 长度必须相同；越界报错 | 只有 `Restriction: Row >= 0` | 改为官方限制 |
| `interpolate_scattered_data` | Row 与 Column 长度必须一致 | 无此约束 | 改为官方可查内容 |
| `intersect_lines_of_sight` | 四个坐标元组长度必须一致 | 无此约束 | 保留官方 Attention 超心镜头限制 |

### D6（轻微）报告测试项数不一致 — **采纳，已修**

§1 的「10 项」改为实测的 11 项。

## 8. 第二轮修复后的复验

| 项 | 结果 | 证据 |
| --- | --- | --- |
| 记录数 | 79（`iconic_object_array` 62、`control_tuple` 14、`mixed` 2、`broadcast` 1） | 本次核算 |
| 有案例 / 无案例 | 21 / 58 | 本次核算 |
| 无记录算子 | 120 | 本次核算 |
| 章节指针 | 0 条虚假 | 逐条比对官方 HTML |
| `example` 逐字 | 21 条全部命中 | 续行归一化比对 |
| 聚焦测试 | 30 passed | `ticket-25-review-pytest-focused.txt` |
| 真实 e2e | 13 项 PASS，`batching=83 records=83 unmatched=[]` | `ticket-25-review-e2e.txt` |
| 清单校验 | 全 PASS，2387 == 2387 | `ticket-25-review-manifest.txt` |
| 静态检查 | ruff 与 mypy 全通过 | `ticket-25-review-static.txt` |
| `shard-07.jsonl` SHA-256 | `a4ec2057e1a261d8dbd6a1e8da01947c0b8eb9a7c72eab0fec8c9575e071cf78` | 本次核算 |

## 9. 第三轮独立盲审与修复（D1–D4）

第三轮盲审以 **review_failed** 返回 4 项，全部采纳并修复，最终 78 条。

### D1（严重）49 条 `output_rule` 断言了官方并未写出的输入输出对应

盲审逐页回读发现：除少数几条外，大量 B 类记录的 `output_rule` 写着
「个数与输入相同 / 按下标一一对应 / 第 i 个对第 i 个」，但对应官方页面只有
`-array` 类型标注，**没有任何**数量或顺序原句。这是把类型标注推成数量承诺，
违反规格「输出对应关系」与报告 §2 自述口径。

**处理**：全片统一替换为如实表述——「官方只声明该参数可传数组，未说明多项输入时
输出与输入的对应关系」。替换后逐条回读官方页，最终分布（78 条）：

| `output_rule` 写法 | 条数 | 说明 |
| --- | --- | --- |
| 统一如实表述 | 47 | 官方页确无数量或顺序原句 |
| 直接断言「按下标对应」 | 8 | 见下表，均有官方原句 |
| 只照抄 `Number of elements: X == Y` | 5 | `hough_circle_trans`、`hough_circles`、`intersection`、`local_max`、`local_min` |
| 照抄官方原句 / 说明语义 | 18 | 含 `line_position`、`intersect_plane_object_model_3d`、`max_image` 等 |

8 条直接断言「按下标对应」的记录及其官方依据：

| 算子 | 官方原句 |
| --- | --- |
| `invert_image` | `An output image is generated for every input image` |
| `inner_circle` | `corresponding tuples are returned` |
| `json_to_dict` | `one dictionary per input string` |
| `junctions_skeleton` / `max_diameter_object_model_3d` | `Number of elements: X == Y` |
| `hamming_distance` / `hamming_distance_norm` | `The regions with the same index from both input parameters are always compared` |
| `line_orientation` | `Phi is, of course, also a tuple and contains the corresponding orientations` |

以上 8 条经脚本逐条回读本机官方 HTML 复核，对应原句均确实存在。

### D2（轻微）`map_image` 的 `limits` 提到不存在的示例段

原写「官方示例只处理一张图」，实际该页没有 `Example (HDevelop)` 段。已改为
「官方页面没有示例段」。

### D3（轻微）`get_value_matrix` 的 `limits` 越界说法查无实据

官方只有 `Restriction: Row >= 0` 与 `Column >= 0`，无「越界报错」原句。
已改为官方限制原文。

### D4（中等）2 处 `mode` 与记录语义不符

- `get_training_components`：输出是按模型内部构件枚举的结果，与输入选择之间没有
  下标对应，属聚合口径 → **移除**（回到无记录一侧）；
- `integer_to_obj`：输入是 pointer 代理值构成的控制元组，`mode` 由
  `iconic_object_array` 改为 `control_tuple`。

## 10. 第三轮修复后的复验

| 项 | 结果 | 证据 |
| --- | --- | --- |
| 记录数 | 78（`iconic_object_array` 61、`control_tuple` 14、`mixed` 2、`broadcast` 1） | 本次核算 |
| 有案例 / 无案例 | 21 / 57 | 本次核算 |
| 无记录算子 | 121 | 本次核算 |
| 排序 / 去重 / 越片 | 已排序、0 重复、0 越片 | 本次核算 |
| 章节指针 | 0 条虚假 | 逐条比对官方 HTML |
| `example` 逐字 | 21 条全部命中 | 续行归一化比对 |
| 加速断言 | 0 条 | 关键词扫描 |
| 聚焦测试 | **30 passed** | `ticket-25-review-pytest-focused.txt` |
| 真实 e2e | **13 项全 PASS**，`batching=82 records=82 unmatched=[] operators=2387` | `ticket-25-review-e2e.txt` |
| 清单校验 | `--check-only` 与 `--check` 全 PASS，2387 == 2387 | `ticket-25-review-manifest.txt` |
| 静态检查 | ruff All checks passed；mypy 45 files 无问题 | `ticket-25-review-static.txt` |
| `shard-07.jsonl` SHA-256 | `e7e648aa6c8819bcf1162e8ec7c1bb85b1a30d92612d3b030ad74066f46cac39` | 本次核算 |

## 11. 结论

- 第一轮审查：**review_failed**（F1 严重、F2 中等、F3 轻微）→ 修复至 80 条。
- 第二轮独立盲审：**review_failed**（D1 严重、D2 严重、D3/D4 中等、D5/D6 轻微）
  → 采纳 D1、D2 的一半、D4、D5、D6，D3 以口径澄清取代，修复至 79 条。
- 第三轮独立盲审：**review_failed**（D1 严重、D2/D3 轻微、D4 中等）
  → 全部采纳，修复至 78 条。
- 第三轮修复后：数据、报告、证据三者自洽；聚焦测试 / 真实 e2e / 清单校验 /
  静态检查全部通过；改动面未越界（仅 `shard-07.jsonl` + 报告与证据文件）。

## 12. 第四轮：接管复核（本会话独立复核第三轮产出）

第三轮修复由另一并发会话（`halcon-issue17-25-review2-a4`）在未提交状态下完成。
协调者 14:2x 仲裁批准本会话接管该 worktree：先保全其 diff，再独立复核全部变更。
接管动作与结论如下。

### 12.1 保全

接管前先把 a4 的未提交改动完整留存到 `tmp/review3/backup/`（全量 patch、shard-07 快照、
开发报告快照），避免其有效改动丢失。

### 12.2 复核发现：3 条反向失真（已在接管后修复）

a4 把约 50 条 `output_rule` 统一改写为「官方未说明多项输入时输出与输入的对应关系」。
统一化方向正确，但其中 3 条官方页面**确有关联表述**，被改成了「官方未说明」，
属反向失真：

| 算子 | 官方原句 | a4 改后 | 现写法 |
| --- | --- | --- | --- |
| `integer_to_obj` | `All surrogates of objects passed in SurrogateTuple are stored as objects` | 称官方未说明 | 照抄该句，注明官方未声明输出顺序 |
| `line_orientation` | `In this case Phi is, of course, also a tuple and contains the corresponding orientations` | 称官方未说明 | 照抄该句，按下标对应 |
| `line_position` | `In this case the output parameters, of course, are also tuples.` | 称官方未说明 | 照抄该句，注明官方只说明输出为元组、未逐字声明顺序 |

`line_position` 另按官方参数表逐项核正类型标注：`RowCenter` 为 `point.y(-array)`、
`ColCenter` 为 `point.x(-array)`、`Length` 为 `real(-array)`、`Phi` 为
`angle.rad(-array)`；`limits` 里的 `-pi/2 < Phi <= pi/2` 来自官方 Description 原句。

### 12.3 复核发现：报告计数口径错误（已修正）

| 位置 | 原值 | 实测 |
| --- | --- | --- |
| §2 B1 `tuple_level` | 59 条 | **48** 条 |
| §2 B2 `not_parallelized` | 17 条 | **12** 条 |
| §2 B3 `internal_data_level` | 未列 | **1** 条（`map_image`） |
| §2 保留的「按下标对应」断言 | 13 条 | **8** 条 |
| §5 B2 记录数 | 17 条 | 12 条 |

59 / 17 是**全体**记录按并行层级的分布（含 A 类），冠以 B1/B2 之名属口径串用。
按本片 A/B 定义复算：A 类 17 条（`tuple_level` 11、`not_parallelized` 5、
`internal_data_level` 1），B 类 61 条（B1 48 + B2 12 + B3 1），合计 78 条。

### 12.4 第四轮复验

| 项 | 结果 |
| --- | --- |
| 记录数 / 归属 / 排序 / 去重 | 78 条，全部落在 `shards[6].operators`，已排序，0 重复，0 越片 |
| 199 个算子官方 HTML | 全部存在（`missing html: []`） |
| `source_section` 章节指针 | 0 条虚假 |
| `parallel` 字段 | 0 条与官方 Execution Information 不符 |
| `output_rule` 双向核对 | 无「无据断言对应」、无「否认官方已有对应」 |
| `example` 逐字 | 21 条全部命中 `Example (HDevelop)` 段 |
| `shard-07.jsonl` SHA-256 | `e7e648aa6c8819bcf1162e8ec7c1bb85b1a30d92612d3b030ad74066f46cac39` |

审计脚本每次运行结论为 `records: 78  owned: 199  unrecorded: 121  with example: 21`、
`no problems found`。

### 12.5 最终判定

**`review_passed`。**

依据（全部可复跑）：

- 提交 `06806d5`（父 `ebd6b69`）落地本轮全部修复，改动面为
  `knowledge/batching/shards/shard-07.jsonl` + 本票报告与证据文件，未触及产品源码、
  清单与 MCP 契约。
- 独立审计结论：`records: 78  owned: 199  unrecorded: 121  with example: 21`、
  `no problems found`。
- 聚焦测试 30 passed；真实 HALCON → SQLite → stdio e2e 13 项全 PASS
  （`batching=82 records=82 unmatched=[] operators=2387`）；清单 `--check-only` /
  `--check` 全 PASS（2387 == 2387）；ruff 与 mypy（45 files）通过。
- `shard-07.jsonl` SHA-256 `e7e648aa6c8819bcf1162e8ec7c1bb85b1a30d92612d3b030ad74066f46cac39`。
- 本轮派出的独立只读复核 subagent（`blind-auditor-4`）未回报任何反证。

保留项（属研究判断，不影响判定）：78 / 121 的收录划分与 B 类证据口径仍为单人研究结论，
已在 §5 记为 UNVERIFIED。