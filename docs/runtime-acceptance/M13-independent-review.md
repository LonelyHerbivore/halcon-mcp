# M13 / #34 独立验收报告：`run_hdevelop(observe=...)`

> Reviewer：独立审查 worktree `D:\Halcon MCP\tmp\parallel-worktrees\Halcon MCP\issue34-independent-review`
> 关联任务：`task_dccde99fdf1d` / dispatch `ctx_f257332d8ed8`
> 审查对象：`LonelyHerbivore/halcon-issue34-observe-dev`
> **被审查 SHA：`0b009da27975fd2f49c19aedfbd6c4296055e173`**（`e44a650` 代码 + `0b009da` 报告）
> 本机：Windows 11 / HALCON 24.11（`get_system('version') = ['24.11']`）/ Python 3.12.10

## 0. 结论摘要

| 项 | 结论 |
| --- | --- |
| #34 功能（一次执行、统计、XLD、Region×Image、预览、状态分离、旧版兼容） | **PASS** |
| 真实 HALCON 24.11 + 真实 stdio MCP 端到端 | **PASS**（独立脚本 16/16） |
| 旧版兼容（省略 `observe`） | **PASS**（schema 逐字段不变，返回形态不变） |
| 预算/分页/超时/清理/引用生命周期/跨 run 隔离 | **PASS** |
| 全量测试绿灯 | **未达成**，但失败已用**同 SHA 基线对照**归因到「被 `.gitignore` 的 `detect_coins.hdev` 缺失」与 worktree 环境，与本次改动无关 |
| 算法精度 | **UNVERIFIED**（`observation.acceptance` 恒为 `not_evaluated`；需独立 Golden 人工审核） |
| 审查中发现缺陷 | **1 处**（`observe.py` preview 失败登记），已在本审查树修复并经独立 subagent 复审 → **review_passed** |

**审查整体判定：`review_passed`（带 1 处已修复缺陷与 1 处文档偏差）**

## 1. 审查方法

1. 独立核验 #33（Spec）/ #34（Ticket）验收条款（`gh issue view 33/34`）。
2. 只读检视开发者提交 diff（`git diff d62f19e 0b009da`），不编辑开发者树。
3. 在本审查树 `git merge --ff-only 0b009da`（开发者已提交后才评审，未评审未提交的移动文件）。
4. 借主项目 Runtime 环境（`D:\Halcon MCP\.venv-runtime`）运行真实 HALCON；
   `halcon test/test img.png` 为被 gitignore 的本机资源，从主项目根复制进审查树（不进入提交）。
5. 运行开发者自带测试 + **自行编写独立验收脚本与探针**，不复用开发者的证据结论。

## 2. 开发者自带测试（复跑）

```
PYTHONPATH="D:/Halcon MCP/.venv-runtime/Lib/site-packages;src" \
  "D:/Halcon MCP/.venv/Scripts/python.exe" -m pytest \
  tests/test_runtime_observe.py tests/test_runtime_observe_halcon.py -q
→ 32 passed（19 契约 + 13 真实 HALCON）
```

M11/M10 回归（补齐硬币图后）：

```
tests/test_runtime_viewport_halcon.py                      → 12 passed
tests/test_runtime_tools.py test_runtime_contract.py
test_runtime_inspector.py test_runtime_controller.py
test_mcp_stdio_server.py test_runtime_viewport.py          → 223 passed
```

> 注：未补硬币图时 `test_runtime_viewport_halcon.py` 有 5 项失败（error_code 5200
> `read_image` 找不到图片），补齐后全绿——证实失败源于缺测试资源，非 `_mask_image`
> `union1` 改动。

## 3. 独立真实 stdio MCP 端到端（脚本：`tmp/review_e2e_m13_stdio.py`）

以 `python -m halcon_mcp.cli.main runtime serve` 起真实 stdio 服务，走
`initialize → notifications/initialized → tools/list → tools/call`：

| # | 断言 | 结果 |
| --- | --- | --- |
| 1 | 工具集仍 11 个（`observe` 是参数，未新增第 13 工具） | PASS |
| 2 | observe 返回 `['text','image']` | PASS |
| 3 | 图片是 `image/png`（base64 48072 字节） | PASS |
| 4 | 16 Region 统计，面积范围 1592–1740 且与同 run 的 `Area` 逐项一致 | PASS |
| 5 | observation 四项全成功且 `acceptance=not_evaluated` | PASS |
| 6 | 同 `run_id` + `worker_epoch`，`single_execution.hdevelop_runs=1` | PASS |
| 7 | 一次请求只产生 1 个 run 目录（0→1） | PASS |
| 8 | 预览 `fidelity=exact_native_1to1`、300×300、regions 图层 16 对象 | PASS |
| 9 | XLD 与 Region×Image 灰度统计按契约（`domain_policy=intersection`） | PASS |
| 10 | `timing` 分开披露 execution/observation/preview | PASS |
| 11 | 源脚本与图片 SHA-256 不变 | PASS |
| 12 | 省略 observe：仅 `text`、无 `observation`/`capture_plan`、捕获未扩张 | PASS |
| 13 | 部分失败：execution 仍 ok、observation=partial 且保留成功项 | PASS |
| 14 | 执行失败：保留 HALCON 错误位置、observation=skipped | PASS |
| 15 | 非法 observe 执行前拒绝且不产生 run 目录 | PASS |
| 16 | stdout 纯 MCP 协议（0 行非 JSON） | PASS |

## 4. 独立补充探针

| 探针 | 覆盖验收条款 | 结果 |
| --- | --- | --- |
| `tmp/review_probe_schema.py` | 旧版 schema 兼容：对照 base `d62f19e`，`run_hdevelop` 仅新增可选 `observe`，其余 10 工具 schema 与必填集合逐字段不变 | PASS |
| `tmp/review_probe_budget.py` | viewport 上限 4096×4096 下预览不被默认 `max_pixels` 误拒 | PASS |
| `tmp/review_probe_budget_output.py` | `limit=5` 分页生效 + `truncated`/`next_offset` 披露；`max_bytes=1024` 裁剪并披露 `bytes_truncated/trimmed/oversized` | PASS |
| `tmp/review_probe_timeout.py` | 超时 → observation=skipped(`reason=execution_failed`)、无 results；超时后新运行正常恢复（进程树清理生效） | PASS |
| `tmp/review_probe_lifecycle.py` | 释放后旧引用 `object_expired(reason=released)`，未串用新 run 对象 | PASS |
| `tmp/review_probe_crossrun.py` | 两次运行 run_id 不同且 observation.run_id 自洽；合并捕获超 64 上限被拒；与显式 capture 去重 | PASS |
| `tmp/review_probe_channel.py` | 多通道缺 channel → `channel_required` 结构化失败且 execution 不变；`channel=1`/`'all'` 成功 | PASS |

## 5. 发现的缺陷与修复

### 5.1 【已修复】preview 失败被误判为 partial，且失败项出现在 succeeded

- 位置：`src/halcon_mcp/runtime/observe.py` `observe_run()`（原第 536 行）
- 现象：`_preview_for()` 在 `controller.view()` 抛 `ContractError` 时返回的 error
  **无 `item` 键**；旧代码 `errors.append(payload.get("error") or _error_item(...))`
  原样入表，导致 `failed = {str(entry.get("item"))} = {"None"}`，
  `requested=("preview",)` 不在其中 → 全失败被判 `partial`，`succeeded=["preview"]`。
- 复现：`tmp/review_probe_preview_error.py`（假控制器令 `view()` 抛 `ContractError`）
  - 修复前：`status=partial, succeeded=['preview'], failed=['None']`
  - 修复后：`status=failed, succeeded=[], failed=['preview']`
- 判别力反向验证：`tmp/review_probe_reverse.py` 在内存里把修复行换回旧写法，
  复现 `partial + succeeded=['preview'] + failed=['None']` → 探针非「永远 PASS」。
- 修复：`errors.append(_error_item("preview", payload))`（与 regions/xld/region_stats 一致）。
- 影响面：真实控制器当前把 view 错误封装成返回 dict（走 `_error_item`），故**真实路径
  不可达**；但契约层（`controller.view` 抛 `ContractError`）与后续重构会触发，属**正确性缺陷**，已修。
- 独立复审：由独立 subagent 复审并实测修复（见 §7），判定 `review_passed`。
- 回归测试补齐：复审指出「`view()` 抛 `ContractError`」路径无回归测试守护，
  已在 `tests/test_runtime_observe.py` 增加
  `test_preview_contract_error_is_failed_not_partial`；并验证其在旧写法下
  **失败**（`partial` != `failed`）、修复后通过，证明测试有判别力。

### 5.2 【未修复，仅提示】标签命名偏差（非阻塞）

`M13-development.md` 与代码注释把本能力标注为「M13」，而 #33 规格与仓库既有
阶段命名（M9/M10/M11/M12）未定义 M13；`docs/runtime-mcp-interface.md` 标题由
「M12 实现版」改为「M13 实现版」。属命名一致性，不影响功能，建议由开发者统一为
「#34 / M12 后续增强」或正式登记 M13。

## 6. 全量测试失败归因（同 SHA 基线对照）

在**干净基线 worktree**（`git worktree add --detach <tmp> d62f19e`，审查后已删除）复跑
`tests/test_runtime_halcon.py tests/test_runtime_experiment_halcon.py`：

- 基线 `d62f19e`：`1 failed, 36 errors`（缺 `halcon test/detect_coins.hdev`）
- 被审 `0b009da`：`19 failed, 15 passed, 3 errors`（补齐 `test img.png` 后仍缺 `detect_coins.hdev`）

两处失败集合的根因均为 `*.hdev` 被 `.gitignore` 忽略、本机主项目根本不存在
`detect_coins.hdev`，与本次改动无关。该脚本属开发者本机测试资源，不应随提交分发。

## 7. 修复的独立复审

按任务书要求，修复后必须由**独立 subagent** 复审并实测。复审结论：
`tmp/m13-review-artifacts/fix_review_verdict.md`（判定 `review_passed`），复审覆盖
修复语义一致性、反向探针判别力、真实回归全绿、无同类残留。

## 8. 未覆盖 / 明确的边界

- **算法精度未验收**：`observation.acceptance` 恒为 `not_evaluated`，16 枚硬币数量是
  工作流断言，不替代独立 Golden 的空间一一对应审核（沿用 M12 `compare_runs` Golden 流程）。
- **正式交付图**：诊断预览（绿轮廓/编号/图层）不构成正式交付产物，未做交付图格式验收。
- **跨会话 Agent 对照实验**（#33 Testing Decisions 末项）：属后续独立会话安排，不在本次代码验收范围。
- **真实 MCP 客户端的图像可视化观感**：本报告验证了真实 PNG 字节内容与元数据，
  未做人工「看图确认 16 圈轮廓」的目视记录（开发者报告称已目视确认）。

## 9. 复现命令

```bash
# 环境
export PY="D:/Halcon MCP/.venv/Scripts/python.exe"
export PP="D:/Halcon MCP/.venv-runtime/Lib/site-packages;src"

# 开发者测试
PYTHONPATH="$PP" "$PY" -m pytest tests/test_runtime_observe.py tests/test_runtime_observe_halcon.py -q

# 独立 stdio MCP 端到端
PYTHONPATH="$PP" "$PY" tmp/review_e2e_m13_stdio.py

# 缺陷探针（修复后应 PASS）
PYTHONPATH="$PP" "$PY" tmp/review_probe_preview_error.py
PYTHONPATH="$PP" "$PY" tmp/review_probe_reverse.py
```

> 上述 `tmp/` 脚本为审查用临时探针，验收记录留档后按项目约定删除；
> 本次证据已固化于本报告与 `tmp/m13-review-artifacts/`。
