# #34 最新集成基线独立复审报告：`run_hdevelop(observe=...)`

- 日期：2026-11-01（Asia/Taipei）
- **被审基线**：`integration/issue-16` @ `7b08b98`（相对旧基点 `d62f19e` 共 **217 个新提交**）
- **被审集成提交**：`2a0bde9`（集成分支 `LonelyHerbivore/issue34-latest-integration` @ `b0b7dcc`）
- **复审 worktree**：`D:\Halcon MCP\tmp\parallel-worktrees\Halcon MCP\issue34-latest-final-review`
- **复审修复提交**：`6809496`
- 环境：Windows 11 / Python 3.12.10 / mcp 2.3.0 / **HALCON 24.11.1.0（真实）**

> 本报告的 PASS 只证明被点名的断言通过。算法精度仍是 **UNVERIFIED**：
> `observation.acceptance` 恒为 `not_evaluated`，精度需独立 Golden 人工验收。

## 0. 结论

| 项 | 结论 |
| --- | --- |
| #34 功能落在最新基线 | **PASS** |
| 真实 HALCON 24.11 + 真实 stdio MCP 端到端 | **PASS**（独立脚本 32/32） |
| 旧接口兼容（省略 `observe`） | **PASS**（12 工具、schema 逐字段不变） |
| 与 217 个新提交的冲突 | **发现 2 处，均已修复** |
| 预算 / 分页 / 生命周期 / 跨 run 隔离 | **PASS** |
| 静态检查 | **PASS**（ruff + mypy strict） |
| 基线回归 | **PASS**（失败集合与修复前逐项一致） |
| 独立复审（独立 subagent） | **review_passed** |
| 算法精度 | **UNVERIFIED** |

## 1. 与最新基线的冲突（本轮重点）

### 1.1 【已修复】`run_hdevelop` 的 outputSchema 被 `-> Any` 退化

- 位置：`src/halcon_mcp/server/runtime_mcp_server.py`
- 根因：`5188f08` 为让 `_observe_content` 返回 `CallToolResult`，把注册函数的返回注解从
  `-> str` 改成 `-> Any`。`tool_with_watch` 用 `get_type_hints` 把注解解析成真类型，
  SDK 于是按返回类型生成 outputSchema。
- 实测（mcp 2.3.0，真实 `tools/list`）：

  | 注解 | `run_hdevelop.outputSchema.properties.result` |
  | --- | --- |
  | `-> str`（基线 `7b08b98`） | `{"title": "Result", "type": "string"}` |
  | `-> Any`（集成 `2a0bde9`） | `{"title": "Result"}` ← **`type` 丢失** |

  这是旧客户端可观测的契约变化，与 `docs/runtime-mcp-interface.md` §2.10
  「返回结构逐字不变」的承诺冲突。
- **前提被证伪**：`-> str` 同样能返回含 `Image` 的 `CallToolResult`
  （与既有 `capture_view` 同一模式；SDK 对 `CallToolResult` 走短路分支，只校验
  `structured_content`）。实测 `-> str` 下内容块 `["text", "image"]`、
  `structured_content == {"result": <同一段文本>}` 均正常。
- 修复：注解改回 `-> str`，用 `cast(str, ...)` 说明类型（运行期无副作用）。

### 1.2 【已修复】观察阶段不响应取消（Ticket #8 语义缺口）

- 位置：`src/halcon_mcp/runtime/observe.py`、`src/halcon_mcp/runtime/tools.py`
- 现象：统计/预览作业调用 `controller.inspect(...)` / `controller.view(...)` 时
  **没有传 `cancel_event`**。观察阶段同样阻塞在 Worker 上，因此取消必须等全部观察项
  跑完才生效。
- 实测（假 controller，每项 1.0s，共 4 项，取消在 0.2s 置位）：

  | | 执行的观察项 | 总耗时 |
  | --- | --- | --- |
  | 修复前 | `inspect, inspect, view:open, view:capture`（4/4） | 4.00s |
  | 修复后 | `inspect`（1/4） | 1.00s |

  真实 HALCON 复测：取消置位 → 返回 **0.20s**，
  `observation.status=partial`、`succeeded=['regions']`、
  `not_run=['xld','region_stats','preview']`、`reason='cancelled'`。
- 修复：`tools.run_hdevelop` → `observe_run(cancel_event=...)` →
  `_inspect_for` / `_region_stats_for` / `_preview_for` →
  `controller.inspect/view(..., cancel_event=...)` 全链路透传；
  取消置位后不再发起剩余观察项。
- 随之新增 `observation.not_run[]`：未执行的项既不计入 `succeeded[]` 也不计入
  `failed[]`。原逻辑 `succeeded = [i for i in requested if i not in failed]`
  会把「没跑的项」算成成功，属真实缺陷。
- 状态收敛：

  | 情形 | `status` | `reason` | `not_run` |
  | --- | --- | --- | --- |
  | 全部跑成 | `ok` | — | 不出现 |
  | 部分跑成后取消 | `partial` | `cancelled` | 列出未跑项 |
  | 一项都没跑成（取消） | `skipped` | `cancelled` | 列出全部 |
  | 执行本身失败 | `skipped` | `execution_failed` | 不出现 |
  | 所有已执行项失败 | `failed` | — | 不出现 |

  > 一项都没跑成时用 `skipped` 而非 `failed`：没有任何项「失败」，它们只是没执行。

## 2. 独立验证

### 2.1 真实 HALCON 测试（`M13-final-review-pytest.txt`）

```
pytest tests/test_runtime_observe.py tests/test_runtime_observe_halcon.py -q
→ 38 passed
```

### 2.2 静态检查（`M13-final-review-ruff-mypy.txt`）

```
ruff check src tests → All checks passed!
mypy src (strict)    → Success: no issues found in 45 source files
```

### 2.3 回归（`M13-final-review-regression.txt`）

```
10 个回归文件（viewport_halcon / tools / contract / mcp_stdio_server /
controller / inspector / viewport / mcp_cancel / cancellation /
failure_history）→ 355 passed
```

全量 `pytest -q`：**35 failed / 1101 passed / 3 skipped / 3 errors**。
失败集合与修复前**逐项完全一致**（`diff` 为空），全部归因于基线既有的
本机夹具缺失（`halcon test/detect_coins.hdev` 被 `.gitignore`）与 worktree 环境
（`test_lock_sync` / `test_pytest_isolation` / `test_check_gate`）：

| 失败组 | 原因 | 是否本次引入 |
| --- | --- | --- |
| `test_runtime_halcon.py` / `test_runtime_experiment_halcon.py` / `test_runtime_procedure_sweep_halcon.py` | 缺本机夹具 `detect_coins.hdev` | 否 |
| `test_check_gate.py` / `test_lock_sync.py` / `test_pytest_isolation.py` | worktree 无独立 `.venv`、门禁自测不适用 | 否 |

### 2.4 独立 stdio MCP 端到端（自行编写，未复用开发者脚本）

脚本：`M13-final-review-stdio-evidence.py`（自包含，可复跑）
输出：`M13-final-review-stdio.txt` → **32 PASS / 0 FAIL**，关键断言：

- 工具仍 **12 个**；`run_hdevelop` 含 `observe` 且 `required=["path"]`。
- observe 响应 `['text','image']`，图片 `image/png`（base64 48072 字节）。
- 一次调用：Region 16 枚、面积与同 run 的 `Area` 逐项一致、XLD 16 条、
  Region×Image 灰度统计 16 项、`acceptance=not_evaluated`、
  `single_execution.hdevelop_runs=1`、`worker_epoch` 已披露。
- 预览 `fidelity=exact_native_1to1`、300×300；`timing` 分开披露
  execution/observation/preview。
- 源脚本与图片 SHA-256 不变；一次 observe 只产生 1 个 run 目录。
- 省略 `observe`：仅 `text`、无 `observation`/`capture_plan`、执行照常（`CoinCount=16`）。
- 非法 `observe` 执行前拒绝且不产生 run 目录；未知指标 → `unsupported_metric`。
- 缺变量 → 执行仍 `ok`、`observation=failed`、响应不含图片。

### 2.5 其它独立探针

| 探针 | 覆盖 | 结果 |
| --- | --- | --- |
| `probe_budget_lifecycle.py` | `limit`/`offset` 分页、`max_bytes` 裁剪披露、跨 run 隔离、释放后 `object_expired` | 8/8 PASS |
| `probe_viewport_max.py` | 4096×4096 最大视口不被默认 `max_pixels` 误拒 | PASS |
| `probe_cancel_base.py` | 基线（无 observe）取消同样产生 2 个 run → 取消重放属 Ticket #8 既有机制 | 已归因 |
| `probe_str_image.py` | `-> str` + `CallToolResult(Image)` 可行性；`str \| CallToolResult` 被 SDK 拒绝 | 证实修复方向 |

## 3. 与最新基线的兼容性

`run_hdevelop` 相对基线**仅新增可选 `observe`**，`required` 仍为 `["path"]`，
其余 11 个工具的 `properties` / `required` / `outputSchema` 逐字段一致
（`tmp/i34-final-review/schema_diff.py` 对照 `7b08b98` 与修复后 HEAD）。

## 4. 独立复审

按任务书要求，修复后由**未参与实现**的独立 subagent 复审，结论 **`review_passed`**：

- 复核 `git diff`（无夹带无关改动）、ruff、mypy、25 契约测试、38 真实 HALCON 测试、
  355 回归测试全绿；
- 自行编写真实 stdio 探针验证 outputSchema 与返回形态；
- 自行编写取消探针 + **反向验证**（去掉修复后断言必须失败）证明测试有判别力；
- 确认取消链路在真实 `RuntimeController.inspect`（`controller.py:613`）与
  `view`（`controller.py:764`）内部确实经 `_dispatch(..., cancel_event=...)` 生效。

复审提出的 3 条非阻断建议已全部处理：

| 建议 | 处理 |
| --- | --- |
| P3-1 注释对 `-> Any` 后果的描述不够精确 | 注释已改为写明实测结果（`type` 丢失、schema 退化为 `{"result":{"title":"Result"}}`） |
| P3-2 接口文档未同步 `not_run` / `reason="cancelled"` | `docs/runtime-mcp-interface.md` §2.10 已补「取消」小节与状态表 |
| P3-3 取消导致一项未跑成时 `status=failed` 语义不准确 | 改为 `skipped`（`reason="cancelled"`），并补断言 |

## 5. 状态判定

| 项 | 结论 |
| --- | --- |
| #34 功能落到最新基线 | **PASS**（真实 HALCON + 真实 stdio 双通道） |
| 旧接口兼容（省略 `observe`） | **PASS**（12 工具、schema 逐字段不变） |
| 旧 MCP 契约 / 知识 MCP 七工具 | **PASS**（未触碰） |
| 预算 / 分页 / 超时 / 生命周期 / 跨 run 隔离 | **PASS** |
| 取消（含观察阶段） | **PASS**（修复后 0.20s 响应） |
| 静态检查 | **PASS**（ruff + mypy strict） |
| 基线回归 | **PASS**（失败集合与修复前逐项一致） |
| 算法精度 | **UNVERIFIED**（`acceptance=not_evaluated`） |

## 6. 边界与未覆盖

- **算法精度未验收**：16 枚硬币是工作流断言，不替代独立 Golden 的空间一一对应审核。
- **正式交付图**：诊断预览不构成交付产物。
- **取消重放产生的第二个 run 目录**：属 Ticket #8 既有机制（基线无 observe 时同样发生），
  本次未改动。
- 未合并到任何分支、未关闭 GitHub issue（按任务书由 Coordinator 处理）。

## 7. 复现命令

```bash
cd "D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/issue34-latest-final-review"
export PY="D:/Halcon MCP/.venv/Scripts/python.exe"
export PYTHONPATH="D:/Halcon MCP/.venv-runtime/Lib/site-packages;src"

# 契约 + 真实 HALCON
"$PY" -m pytest tests/test_runtime_observe.py tests/test_runtime_observe_halcon.py -q

# 静态检查
"$PY" -m ruff check src tests
"$PY" -m mypy src

# 独立 stdio E2E（32 断言）
"$PY" docs/runtime-acceptance/M13-final-review-stdio-evidence.py

# 取消透传探针（含反向验证说明）
"$PY" docs/runtime-acceptance/M13-final-review-probe-cancel.py
```

> 其余一次性探针（分页/字节预算/生命周期/schema 对照/最大视口）见报告 §2.5 的结论，
> 脚本留在 worktree 的 `tmp/i34-final-review/`（gitignored，不随提交分发）。
