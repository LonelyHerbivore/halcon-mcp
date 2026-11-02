# Issue #38 开发报告：HDevelop 多错误源码定位

- 源码基线（worktree 起点）：`main` @ `ed8aa1dbbd569dbea1741a41d74f8b25d8ba79a5`
- 规格：`docs/specs/hdevelop-runtime-error-location.md`（GitHub #37 / ready-for-agent）
- 工作分支：`LonelyHerbivore/issue38-hdevelop-error-dev`（D 盘独立 worktree）
- 变更性质：**仅增强 Runtime 错误规范化与位置映射**。无新工具、无参数/成功返回变更、
  无执行逻辑变更、无安装器与 Knowledge MCP 改动。

## 1. 问题与实现

#36 硬币检测真实发生 `invalid program lines: 44, 42, 45, 43`：旧正则只认单数
`invalid program line`，复数列表整条映射失败，Agent 因此误判
`dev_set_color` / `dev_set_line_width` 不可用。本票在**既有缝隙**上补齐。

### 1.1 改动文件

| 文件 | 变更 |
| --- | --- |
| `src/halcon_mcp/runtime/contract.py` | 复数/单数正则、`parse_error_locations`、`body_nodes_per_procedure`、`_map_one_location`、`map_error_locations`、`RuntimeFailure.errors/errors_meta/location_source` |
| `src/halcon_mcp/runtime/worker.py` | `_failure_from_exception` 用 `map_error_locations` 输出 `errors[]` 与来源归属 |
| `src/halcon_mcp/runtime/controller.py` | `_location_source`：执行文件归属 + 原件/副本结构比对；`validate`/`run` 下发 |
| `src/halcon_mcp/runtime/sweep.py` | `failure_detail` 白名单补 `errors` / `errors_meta` / `location_source` |
| `docs/runtime-mcp-interface.md` | §4「多错误诊断 `failure.errors[]`」契约 |
| `tests/test_hdevelop_error_locations.py` | 16 项纯解析单测（不需要 HALCON） |
| `tests/test_runtime_error_locations_halcon.py` | 4 项真实 HALCON 24.11 回归 |
| `tests/test_hdevelop_error_locations_stdio.py` | 2 项真实 MCP stdio 回归 |
| `tests/test_runtime_contract.py` | 1 条旧断言按 #38 新口径修订（见 §4） |
| `docs/runtime-acceptance/issue38-hdevelop-error-location.md` | 本报告 |

### 1.2 关键机制（全部本机实测）

- **复数正则**：`invalid program lines?:\s*([0-9][0-9,\s]*)`，按 HALCON **原顺序**解析
  （`44, 42, 45, 43` 不排序），去重，上限 `MAX_ERRORS=16` 并显式披露 `truncated`。
- **Procedure 独立编号**：`body_nodes_per_procedure` 让每个 procedure 的 body 从 1 重编，
  杜绝把多个 body 拼成一个索引导致串号。
- **装载期 procedure 身份**：`Error(s) in procedure 'main':` 已在消息里，`_procedure_from_message`
  直接取用（本机实测三种形状：单 procedure 单错、单 procedure 多错、多 procedure 各报）。
- **反证**：合法的 `dev_set_color`(38) / `dev_set_line_width`(39) 不在报错列表里，映射结果
  只有 for / area_center(Index,...) / disp_message / endfor 四个节点。
- **来源归属**：`location_source.original_matches_executed` 仅当隔离副本与原件的
  procedure/body 节点结构一致时为 true；原件 SHA-256 不变。
- **无法解析即 unresolved**：`reason` ∈ {`no_line_in_message`, `xml_unparsable`,
  `procedure_ambiguous`, `procedure_not_found`, `line_out_of_range`}，绝不猜附近算子。
- **执行不变**：未改 Worker 生命周期、超时/取消、observe、对象引用、常量改写与 stdout 协议。

## 2. 真实证据（命令与原始日志）

证据目录：`tmp/issue38-dev/evidence/`（D 盘，随 worktree 保留）。

### 2.1 真实 HALCON 24.11 复现（重建的可移植夹具）

原 `halcon test/detect_coins.hdev` 未在 worktree（`.gitignore` 排除 `*.hdev`）；
按协调者 2026-11-02 指示**基于历史 JSONL 证据重建最小可移植夹具**，并在测试内生成。
重建夹具经 `D:\Halcon MCP\.venv-runtime` 的真实 HDevEngine 复现**同一**消息：

```text
HDevEngine error #4: Error(s) in procedure 'main':
there are invalid program lines: 44, 42, 45, 43
```

映射结果（`.venv-runtime` 真 HALCON，`kind=program_syntax`）：

| index | body_line | physical_line | statement | resolved |
| --- | --- | --- | --- | --- |
| 1 | 44 | 49 | `disp_message (WindowHandle, Index, 'image', ...)` | true |
| 2 | 42 | 47 | `for Index := 1 to CoinCount by 1` | true |
| 3 | 45 | 50 | `endfor` | true |
| 4 | 43 | 48 | `area_center (Index, SingleArea, SingleRow, SingleColumn)` | true |

标量主错误 = 第一条（`main` / 44 / 物理行 49）；`dev_set_color` / `dev_set_line_width`
**不在**结果中。日志：`evidence/halcon-run.log`、`evidence/wide.log`。

### 2.2 测试与静态检查

| 验证 | 命令（要点） | 结果 | 日志 |
| --- | --- | --- | --- |
| 解析单测 | `pytest tests/test_hdevelop_error_locations.py` | **16 passed** | `wide.log` |
| 真实 HALCON #38 | `pytest tests/test_runtime_error_locations_halcon.py`（真绑定） | **4 passed** | `h38-halcon.log` |
| 真实 stdio #38 | `pytest tests/test_hdevelop_error_locations_stdio.py`（真实 `runtime serve`） | **2 passed** | `h38-stdio.log` |
| #38 + observe/viewport 真 HALCON | 上述三套 + `test_runtime_observe_halcon.py` + `test_runtime_viewport_halcon.py` | **31 passed** | `halcon-suite.log` |
| 受影响宽回归 | 9 套 runtime 回归（contract/worker/tools/failure_history/controller/experiment/observe/evidence + 解析单测） | **421 passed, 1 skipped** | `wide.log` |
| 全量（排除真 HALCON 与门禁/环境自测） | `pytest tests --ignore=...真HALCON... --ignore=...门禁...` | **1049 passed, 3 skipped** | `full.log` |
| ruff | `ruff check src/halcon_mcp/runtime tests/test_hdevelop_error_locations*.py tests/test_runtime_error_locations_halcon.py` | **All checks passed!** | `ruff.txt` |
| mypy | `mypy src/halcon_mcp/runtime/{contract,controller,worker,sweep}.py` | **Success: no issues (4 files)** | `mypy.txt` |

skip 全部为「本机知识 MCP 环境无 `halcon` 绑定」（`test_runtime_probes`/`test_runtime_worker`），
与本票无关。**真实 HALCON 与 stdio 用例在独立 Runtime 解释器下运行，无 skip。**

### 2.3 兼容性（#38 明确要求）

- 旧 `failure` 标量字段（`kind`/`message`/`detail`/`error_code`/`error_type`/`operator`/
  `procedure`/`body_line`/`body_line_scheme`/`physical_line`/`statement`/`process_alive`）
  **逐字保留**，只映射第一条错误（`test_failure_payload_keeps_legacy_fields_and_adds_errors`）。
- 旧 `run.json` 无新字段仍可读回（`test_old_failure_payloads_without_new_fields_still_load`）。
- 成功脚本、observe 省略/开启、超时/取消、对象引用回归：真实 HALCON 31 passed 与全量覆盖。

## 3. 提交

- Developer 分支：`LonelyHerbivore/issue38-hdevelop-error-dev`
- 提交信息：`feat(#38): 支持 HDevelop 多行语法错误的完整源码定位`（含本报告；
  SHA 见 Orca 交付回报，因报告随提交入库无法自引自身哈希）。
- 未 push、未 merge、未关闭 #38；主编排另派独立 Reviewer 验收。

## 4. 已知修订与边界

| 项 | 说明 |
| --- | --- |
| `test_runtime_contract.py` 旧断言 | `parse_error_location` 对装载期消息原返回 `procedure=None`；#38 起必须给出 `Error(s) in procedure '...'` 里的身份，断言据新口径更新（原逻辑与规格冲突） |
| 夹具重建性质 | 原硬币 `.hdev` 不在仓库；#38 回归用历史日志重建的最小可移植夹具，**不是**原件。四节点（for / area_center(Index,...) / disp_message / endfor）与真实消息一致，列为重建证据 |
| `MAX_ERRORS=16` / `MAX_STATEMENT_CHARS=200` | 上下文预算上限，超限显式披露；如需调整属后续调优 |
| 未覆盖 | 无法预见的所有 HALCON 错误格式（按规格用可靠退化）；轻量实验台（ADR-0008）与临时 Procedure 复用不在本票 |

## 5. 独立 Reviewer 复审与 P0 返修

独立 Reviewer（Orca `task_379183898a74`）审查 `8a450b3`，发现并确认一个 **P0 兼容性回归**
（Coordinator 已授权 Reviewer 在独立 worktree 精准修复，见 `ctx_7806e0f25ce6`）：

- **症状**：`map_error_locations` 只识别复数装载期形状 `invalid program lines: ...`，
  不识别具名运行错误 `in procedure: 'main' line: N`。worker 本轮改用该函数产出旧标量字段，
  导致所有算子级运行错误（`#1201 set_tposition` / `#1303 select_shape` / `#5200 read_image`）
  的 `procedure/body_line/physical_line/statement` 退化为 `None`、`errors[]` 为空。
- **真机复现**：`.venv-runtime` 真 HALCON，`read_image` 指向缺失文件 → 修复前返回
  `{"procedure":null,"body_line":null,"physical_line":null,"statement":null,"errors":[]}`。
- **根因**：`map_error_locations` 未复用 `parse_error_locations`（后者两种形状都认）。
- **修复**：`map_error_locations` 改为以 `parse_error_locations` 为统一位置真相源；
  无位置时 scalar 复用 `_map_one_location` 空结果（消除死代码 `if not errors` 分支）。
- **回归用例**：`test_named_runtime_error_keeps_legacy_scalar_fields`（纯解析）、
  `test_failure_from_exception_keeps_named_error_legacy_fields`（worker 真实链路）、
  `test_named_runtime_error_keeps_legacy_fields_real_halcon`（真 HALCON）。
- **修后实测**：真 HALCON + stdio 7 passed；runtime 宽回归 303 passed；ruff / mypy 干净；
  具名形状 scalar 与基线逐字段一致；复数形状顺序/去重/截断/`errors_meta` 不变。

### 5.1 Reviewer 追加发现：真机测试断言了 HALCON 不保证的顺序

返修后压测发现原真机用例把 HALCON 报错顺序写死成 `44, 42, 45, 43`，而 HALCON 24.11
**自身顺序不稳定**：同机、同夹具、重复运行约 8% 给出 `44, 42, 43, 45`（43/45 互换）。
20 轮压测原断言有 1 轮失败，确认是非确定性而非环境抖动。

映射层本身是对的（实测 `44,42,45,43`→原样、`44,42,43,45`→原样、`45,44,42,43`→原样），
符合规格「顺序永远保持 HALCON 原样、不排序」。因此修真机断言：
- 断言 `errors[]` 顺序 `==` 从**该次真实消息**里解析出的顺序；
- 另断言四个节点**集合**固定（`sorted(...) == sorted(EXPECTED_LINES)`）；
- 旧标量 = `reported[0]`（HALCON 本次的第一条）。

`test_runtime_error_locations_halcon.py` 与 `test_hdevelop_error_locations_stdio.py` 同时修正。

**压测证据**：真机用例 20/20 通过、stdio 用例 8/8 通过；全套 runtime 回归 310 passed。