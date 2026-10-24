# M12 返修开发报告 r2（Worker A）

- 阶段：M12（P1）——真实指标驱动的自动参数迭代（`sweep_parameters` / `compare_runs` / `build_golden`）
- 触发：独立验收报告 `docs/runtime-acceptance/M12-acceptance.md`（判定机制 PASS，
  **Golden 人工独立审核 UNVERIFIED 为阻塞**，`scripts/e2e_m11_viewport.py` 硬编码 8 工具导致回归证据 FAIL）
- 依据：`AGENTS.md`、`docs/agent-runtime-development-plan-v0.2.md` §M12 / §3 / §4、`docs/runtime-mcp-interface.md` §2.9、`docs/runtime-acceptance/M12-development.md`
- 性质：**实现方（Worker A）返修与自测报告**，不是独立验收结论。独立复核仍由验收方另出。
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 / HALCON **24.11.1.0**
  （`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`，`version.txt`=24.11.1.0、`get_system('version')`=24.11）/ `mvtec-halcon` 绑定在 `.venv-runtime`
- 日期：2026-10-24（返修），证据重跑跨至 2026-10-25 00:0x
- 约束遵守：未运行 Setup、未推送、未发布、未做 SID/ACL 测试；知识 MCP 仍七工具、stdout 仍纯 JSON-RPC。

---

## 0. 结论摘要

| 项 | 结论 | 依据 |
|---|---|---|
| Golden 人工独立审核 | **UNVERIFIED（仍阻塞）** | 已向协调者确认本环境**无可授权的独立人工审核者**；未伪造审核人/签署，未把自动管线标为人工真值 |
| `scripts/e2e_m11_viewport.py` 8 工具断言 | **已修复 → PASS 38 / FAIL 0** | 改为「M11 八工具仍在」的子集断言，不锁死总数；真实 HALCON 重跑归档 |
| Golden sha256 证据标注 | **已修正** | 新增 `golden_sha256` / `golden_file` 回执字段；`M12-halcon-evidence.{txt,json}` 订正为 `bd464a6d…`（build_golden 与 CLI 两条路径一致） |
| `shifted` 重复计数 | **已修复** | 位移配对不再同时进 `false_positive` / `missed`；一处缺陷只贡献 1 个 error |
| 未审核 Golden 的数量差披露 | **已修复** | 新增 `count_delta`；`sweep`/`compare` 分别输出 `count_mismatched_candidates` / `count_mismatches`（只披露不判定） |
| 错误字段 `code` vs `kind` | **已统一** | 工具层与实验层现在总是同值，调用方认一个字段即可 |
| `build_golden` 的 `name` 死参数 | **已删除** | 工具函数与 MCP schema 均不再声明 |
| 单测（无绑定 / 带绑定） | **PASS** | 623 passed / 6 skipped；675 passed |
| ruff / mypy / `check.sh` | **PASS** | 全通过（40 源文件）；`ALL CHECKS PASSED` |
| M12 真实 HALCON E2E | **PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1** | 独立重跑 `tmp/m12-r2-e2e` |
| M9 / M10 / M11 / 知识 MCP 回归 | **PASS** | 20/0/0、51/0/0、38/0/0（1 UNVERIFIED）、`REAL_HALCON_E2E: PASS`（7 工具） |
| 既有 flake `test_index_publish` | **仍存在（非本次引入）** | 本轮首次全量再现 1 次失败，单文件重跑 27 passed；根因与修复建议见 §6 |

一句话：**机制层与证据层的可验证问题已全部修掉（M11 回归脚本、sha 标注、重复计数、
未审核披露、错误字段、死参数），但「16 枚硬币的人工独立审核」在本环境无法合法取得，
因此 Golden 仍为 UNVERIFIED，M12 精度验收（MVP-3）仍不得判 PASS——这一条不是本
Worker 能靠代码解决的。**

---

## 1. 逐项处置（对照验收报告 §7）

### 1.1 阻塞项 ①：Golden 人工独立审核 —— UNVERIFIED（未解除）

**做了什么**：先向协调者发起 `ask`，确认本环境是否有可授权的独立人工审核者。

> 协调者回复（原文）：「无，当前没有可授权的独立人工审核者。请按 UNVERIFIED 阻塞处理：
> 不得伪造人工签署或将自动管线 Golden 标为人工真值；继续修正 M11 8 工具断言、证据 sha
> 标注及可安全验证的问题，更新中文返修报告并如实报告仍未满足的 Golden 门禁。」

**因此本轮没有**：

- 没有生成 `mark_verified=true` 的 Golden 作为「人工真值」；
- 没有编造审核人、日期、方法或逐枚确认记录；
- 没有用 E2E 内部的机制标记冒充人工审核。

**当前 Golden 事实链（真实可复现）**：

| 事实 | 值 |
|---|---|
| 生成方式 | `build_golden` 独立管线：`median_image(circle,41,'mirrored') → dyn_threshold(4,'dark') → fill_up → connection → select_shape(area,1300..2100)` |
| 条目数 / 面积 | 16 枚；1623–1771 px²（均值 1688.8） |
| `verified` / `verified_by` | `false` / `null` |
| Golden 文件 sha256 | `bd464a6d780b289681d4b6f6de2a64c5cd983df65f06065c20142c19a1fd0f8e`（53066 B） |
| 可复现性 | `build_golden` 产物与 CLI `runtime golden` 产物**字节相同**（同 sha256） |
| 输入图 sha256 | `e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506`（**这不是 Golden 文件的 sha**） |

**仍缺的**：一名真实独立审核者逐枚确认 16 枚硬币的中心/轮廓，并记录审核人、日期、
方法、Golden sha256 的签署材料。补齐后应按
`--mark-verified --verified-by "<审核人>/<日期>/<方法>"` 重新生成 Golden，再用它重跑
T12-1/G12。**本报告的 T12-1/G12 结论一律只能读作「与算法候选 Golden 一一对应」。**

### 1.2 阻塞项 ②：M11 回归证据脚本（已修复）

`scripts/e2e_m11_viewport.py` 原断言 `m11_tools <= set(names) and len(names) == 8`，
M12 后 Runtime 为 11 工具 → 必然 FAIL。改为与 `scripts/e2e_m9_runtime.py:495-503` 同
思路的子集断言：

```python
m11_tools = {"open_view", "update_view", "capture_view"}
m11_base_tools = {"validate_hdevelop", "run_hdevelop", "get_run_variables",
                  "inspect_runtime", "release_runtime_objects"}
record(..., (m11_tools | m11_base_tools) <= set(names), ...)
```

真实重跑：`PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1`（UNVERIFIED 项是原有的「视觉模型
内部是否再次缩放」，与本次无关）。归档：`M12-development-r2-m11-regress.txt`。

### 1.3 非阻塞 ③：`shifted` 归因重复计数（已修复）

原实现把中心超容差的配对退回池子后，又进入 `false_positive` / `missed`，一处缺陷记
3 项（`error_count` 与 CSV 计数被夸大）。

修复（`experiment_contract.diff_shapes` 末尾）：

- `shifted` 点名的 predicted 不再计入 `false_positive`，其配对的 golden 不再计入 `missed`；
- 若该 predicted 已被更具体的 `split`/`merged` 认领，则丢弃这条 `shifted`，并写
  `geometry.attribution_note` 说明丢弃数与原因。

真实 HALCON 重跑后的归类变化（T12-2 四类扰动）：

| 扰动 | 修复前 counts | 修复后 counts |
|---|---|---|
| split + missed | matched 14 / split 1 / missed 1 | 同（未受影响） |
| merged + FP | matched 14 / merged 1 / **shifted 1** / FP 1 | matched 14 / merged 1 / **shifted 0** / FP 1 |
| shifted 8px | matched 15 / shifted 1 / **FP 1 / missed 1** | matched 15 / **shifted 1** / FP 0 / missed 0 |
| missed + FP | matched 15 / FP 1 / missed 1 | 同（未受影响） |

判定结论不变（四类仍全部 `geometry_failed` + `count_only_trap`），但「一处错误 = 一个
error」现在成立。新增单测：
`test_shifted_pair_is_not_counted_twice`（要求 `error_count == 1`、FP/missed 均为 0）。

### 1.4 非阻塞 ④：未审核 Golden 时的数量差披露（已修复）

原行为：Golden 未 `verified` → `not_evaluated/exploration` → `count_only_trap` 恒为空，
连「5 vs 16」都不产生任何字段。

修复（**只披露，不判定**）：

- `Verdict.as_dict()` 新增 `count_delta = count - golden_count`；
- `sweep` 条目新增 `golden_count` / `count_delta` / `selection_basis`；
  `summary.count_mismatched_candidates` 列出所有数量不符的候选；
- `compare_runs` 新增顶层 `count_mismatches[]`（`count` / `golden_count` / `count_delta`）。

`count_only_trap` 的语义保持不变（仍是「数量与 Golden 相同但空间判定失败」），所以
未审核场景下它依然为空——这一点在文档里已明写，避免被误读。

新增单测：`test_unverified_golden_still_discloses_count_delta`、
`test_compare_runs_discloses_count_mismatch_for_unverified_golden`。

### 1.5 非阻塞 ⑤：错误字段命名 `code` / `kind`（已统一）

- 工具层 `_error()` 现在写 `{"code": X, "kind": X, "message": ...}`；
- 实验层新增 `_error_payload()`（`sweep.py`），四处深层错误（候选拒绝、
  `geometry_unavailable`、`run_not_found`、`run_invalid`）统一走它。

调用方按 `error.code` 或 `error.kind` 读到的都是同一个值。文档 §2.9 已补说明。
新增单测：`test_tool_errors_carry_both_code_and_kind`。

### 1.6 非阻塞 ⑥：Golden sha256 / 输入图 sha 证据标注（已修正）

**根因**：`build_golden` 回执只有 `image_sha256`，报告与 E2E detail 只能拿到输入图
指纹，被当成 Golden 的 sha 引用（`M12-e2e-log.txt` 里的 `sha256=e18532cf…`）。

**修复**：

- `build_golden` 回执新增 `golden_sha256` / `golden_file`（落盘后由 `save_golden` 的
  真实指纹填充，未落盘时为 `null`）；
- E2E 的 T12-0b 打印改为 `image_sha256=… golden_sha256=… golden_file=…` 并写进证据；
- `M12-halcon-evidence.{txt,json}` 订正：
  - `golden_sha256` = `bd464a6d…`（旧记录 `a4545039…` 保留为 `golden_sha256_previous`
    并注明「本机任何产物中都找不到，已作废」）；
  - 新增 `sha_field_note` 明写「`image_sha256` 是输入图指纹」；
- 文档 `docs/runtime-mcp-interface.md` §2.9 明确两个字段不可混用。

新增单测：`test_build_golden_reports_golden_file_sha256`（断言回执 sha 等于落盘文件
的 sha256，且不等于输入图 sha）。

### 1.7 非阻塞 ⑦：`build_golden` 的 `name` 死参数（已删除）

工具函数签名与 MCP server 注册都移除了 `name`；MCP schema 里不再出现该字段。
新增单测：`test_build_golden_no_dead_name_parameter`。

### 1.8 非阻塞 ⑧：既有 flake（未修，非本次范围）

`tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`
在本轮**首次**全量跑时失败 1 次，单文件重跑 `27 passed`。与 `M12-development.md` §5.4
记录的根因一致（`knowledge/publish.py` 用 `mtime > time.time() - 0` 判定，Windows
时钟分辨率下 `st_mtime` 可能略大于随后采样的 `time.time()`）。该模块属 M4/M5 知识索引，
不在本次返修范围内，按项目约定只记录不修改。

---

## 2. 可复现命令与结果（本轮实测）

```sh
# 1) 无绑定全量
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m pytest tests -q
# -> 623 passed, 6 skipped       证据 M12-development-r2-pytest.txt

# 2) 带 HALCON 绑定全量（借用 .venv-runtime site-packages）
PYTHONIOENCODING=utf-8 PYTHONPATH=".venv-runtime/Lib/site-packages" \
    .venv/Scripts/python.exe -m pytest tests -q
# -> 675 passed                  证据 M12-development-r2-pytest-halcon.txt

# 3) 静态检查
.venv/Scripts/python.exe -m ruff check src tests scripts packaging   # All checks passed!
.venv/Scripts/python.exe -m mypy                                     # 40 source files, no issues
#                                证据 M12-development-r2-ruff.txt / -mypy.txt

# 4) 工程门禁
bash scripts/check.sh            # -> ALL CHECKS PASSED
#                                证据 M12-development-r2-check-sh.txt

# 5) M12 真实 HALCON E2E
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m12_experiment.py \
    --workdir tmp/m12-r2-e2e --json docs/runtime-acceptance/M12-development-r2-e2e.json
# -> PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1
#    证据 M12-development-r2-e2e-log.txt

# 6) 历史阶段回归
.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py     # PASS 20 / FAIL 0
.venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py  # PASS 51 / FAIL 0
.venv-runtime/Scripts/python.exe scripts/e2e_m11_viewport.py   # PASS 38 / FAIL 0 / UNVERIFIED 1
.venv/Scripts/python.exe scripts/e2e_real_halcon.py            # REAL_HALCON_E2E: PASS（tools=7）
```

---

## 3. T12-1 / G12 重跑（真实 HALCON，返修后）

`tmp/m12-r2-e2e/sweep/sweep_t12-1_*/sweep.json`：

| 候选 | DynOffset | count | verdict | matched | min IoU | mean IoU | error |
|---|---|---|---|---|---|---|---|
| 1 | 12 | 5 | geometry_failed | 5 | 0.9088 | 0.9474 | 11 |
| 2 | 11 | 7 | geometry_failed | 7 | 0.9157 | 0.9543 | 9 |
| 3 | 10 | 9 | geometry_failed | 9 | 0.9285 | 0.9638 | 7 |
| 4 | 9 | 12 | geometry_failed | 12 | 0.9260 | 0.9641 | 4 |
| 5 | 8 | 14 | geometry_failed | 14 | 0.9010 | 0.9648 | 2 |
| 6 | **7** | **16** | **pass** | **16** | 0.9133 | 0.9706 | **0** |

- `selection.basis=golden`、`best={DynOffset:7}`、`stop_reason=候选 6 已通过独立 Golden 的空间判定…`；
- 起点 5 枚判 `geometry_failed`（missed=11），说明判定走空间对应而非计数；
- `source_integrity.unchanged=true`；脚本 `0176a170…`、输入图 `e18532cf…` 整轮前后一致；
- CSV 23 固定列、6 数据行，逐候选 verdict 与 JSON 一致。

**限定（必须与上表同时阅读）**：这里的 Golden 是 `verified=true` 的**机制验证标记**
（`verified_by="scripts/e2e_m12_experiment.py（机制验证，非人工审核）"`），
**不是人工审核真值**。因此 T12-1 只能记作「与算法候选 Golden 一一对应」；G12 的
「位置质量」只能算机制演示。

---

## 4. T12-2 / T12-3 / T12-4 重跑结论

- **T12-2**：四类扰动（拆分+漏检、粘连+假阳性、单枚位移 8px、漏检+假阳性）CoinCount
  均 16，全部 `geometry_failed` 且各命中 1 条 `count_only_trap`；同一批比较里正常 run
  仍判 `pass`。修复重复计数后各类归因更干净（见 §1.3 表）。
- **T12-3**：两次相同输入 shapes 逐位一致（16 对象、diff error 0）；超时
  `status=timeout/exit=124`、失败 `status=failed`（结构化 failure）、取消
  `candidates_run=1/stopped_early=true/not_run=2`，三者 `run.json` 均保留；之后新
  Worker 自动恢复（`status=ok`、`restarts=3`）。
- **T12-4**：脚本与输入图 SHA-256 前后逐字节相同；`source_integrity.unchanged=true`；
  每次运行记录的输入图 sha 集合只有 `e18532cf…` 一个值；叠加图为独立 3 通道 PNG
  （HALCON 读回 300×300/3ch）；判定可**仅凭 shapes.json 游程几何**离线复算，2 条全部
  一致（0 不一致），证明渲染像素不参与判定。

---

## 5. 关于两次 E2E 运行叠加图字节不同的说明（如实披露）

同一轮返修中我跑了两遍 `e2e_m12_experiment.py`（`tmp/m12-r2-e2e` 在 23:46 与 23:49），
两次的 `images/candidate_NN.png` **文件 sha256 不同**，但：

- 尺寸相同（300×300、3 通道），判定结果、counts、IoU 逐项相同；
- 叠加图由 `write_image` 生成，判定链路不读它（T12-4e 已用游程几何离线复算验证）。

因此**判定可复现**成立；**PNG 字节级可复现**不作承诺（PNG 元数据/编码器细节可能
引入差异）。这条写在这里，避免后续复核者误以为「字节不同 = 结果不可复现」。

---

## 6. 已知风险与边界

| 项 | 状态 | 说明 |
|---|---|---|
| Golden 人工独立审核 | **UNVERIFIED（阻塞未解除）** | 本环境无合法独立审核者；未伪造 |
| MVP-3 精度验收 | **仍不可判 PASS** | 依赖上一条 |
| T12-1 / G12 | **机制级 PASS** | 与「算法候选 Golden」一一对应，非人工真值 |
| `test_index_publish` 偶发 | **既有缺陷，未修** | 根因见 §1.8；不在本次范围 |
| PNG 叠加图字节级复现 | **不承诺** | 判定不依赖渲染像素（§5） |
| Windows 多用户/SID/ACL | **UNVERIFIED（永久移除）** | 按任务要求不做自动化门禁，未执行任何 SID/ACL 操作 |
| Setup / 推送 / 发布 | **未执行** | 遵守任务约束 |

---

## 7. 改动清单

**产品源码**

- `src/halcon_mcp/runtime/experiment_contract.py`：`GeometryDiff.note` + `attribution_note`；
  `diff_shapes` 末尾去重（shifted 不再重复计入 fp/missed）；`Verdict.as_dict` 新增 `count_delta`。
- `src/halcon_mcp/runtime/sweep.py`：新增 `_error_payload`（code/kind 同值）并替换四处
  深层错误；条目新增 `golden_count` / `count_delta` / `selection_basis`；
  `summary.count_mismatched_candidates`；`compare_runs` 顶层 `count_mismatches[]`。
- `src/halcon_mcp/runtime/tools.py`：`_error` 同时写 `code` 与 `kind`；`build_golden`
  删除 `name` 死参数、回执新增 `golden_sha256` / `golden_file`、
  `mark_verified` 无 `verified_by` 时给 `warning`。
- `src/halcon_mcp/server/runtime_mcp_server.py`：移除 `build_golden` 的 `name` 形参与转发。

**脚本**

- `scripts/e2e_m11_viewport.py`：T11-V8a 改为子集断言（M11 八工具仍在，不锁死总数）。
- `scripts/e2e_m12_experiment.py`：T12-0b 打印并记录 `image_sha256` / `golden_sha256` / `golden_file`。

**测试（+6 项，全部通过）**

- `tests/test_runtime_experiment.py`：`test_shifted_pair_is_not_counted_twice`、
  `test_unverified_golden_still_discloses_count_delta`、
  `test_compare_runs_discloses_count_mismatch_for_unverified_golden`。
- `tests/test_runtime_tools.py`：`test_tool_errors_carry_both_code_and_kind`、
  `test_build_golden_no_dead_name_parameter`、`test_build_golden_reports_golden_file_sha256`、
  `test_build_golden_warns_when_marked_verified_without_reviewer`。

**文档与证据**

- `docs/runtime-mcp-interface.md`：§2.9 补 `golden_sha256`/`golden_file`、
  `count_mismatches`、`count_mismatched_candidates`、重复计数消除说明、错误字段同值说明。
- `docs/runtime-acceptance/M12-halcon-evidence.{json,txt}`：订正 `golden_sha256`、
  新增 sha 字段语义说明与旧值作废记录。
- 新增证据：`M12-development-r2-{pytest,pytest-halcon,ruff,mypy,check-sh}.txt`、
  `M12-development-r2-e2e.{json,log.txt}`、`M12-development-r2-{m9,m10,m11,knowledge}-regress.txt`。
- 本报告：`docs/runtime-acceptance/M12-development-r2.md`。

**未改动**：知识 MCP 全部代码（仍七工具、仍不导入 `halcon`）、M9/M10/M11 产品行为、
`knowledge/publish.py`（flake 只在报告记录）。

---

## 8. 最终判定（本 Worker 自查，不替代独立验收）

- **PASS**：M11 回归证据脚本（38/0）、单测（623 / 675）、ruff、mypy、`check.sh`、
  M12 E2E 机制项（32/0）、T12-2、T12-3、T12-4、M9/M10/知识 MCP 回归、以及本轮
  六项返修（重复计数、数量差披露、错误字段、死参数、sha 标注、Golden sha 回执）。
- **机制级 PASS（不等同精度验收）**：T12-1、G12——Golden 为算法候选真值。
- **UNVERIFIED（阻塞未解除）**：Golden 人工独立审核 → MVP-3 精度验收不可判 PASS。
- **放行意见**：代码与证据层问题已修完；**M12 仍不可标记为完整 PASS**，须等合法
  独立人工审核补上 Golden 后才可升级。
