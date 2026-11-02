# Issue #36 开发报告：优化 HALCON MCP 的 Agent 使用指导

- 源码基线：`integration/issue-16` @ `92290b4107fe5f182dac9717c0f5260d6ccd83d5`
- 工作分支：`issue36-agent-guidance-dev`（D 盘独立 worktree）
- 变更性质：**仅 Agent 面向的指导文案 + 指导回归测试**。无新增工具、无参数/返回结构变更、无执行逻辑变更、无安装器变更。

## 1. 变更范围

| 文件 | 变更 |
| --- | --- |
| `src/halcon_mcp/server/runtime_mcp_server.py` | 服务级 `INSTRUCTIONS` 重写为典型流程；`run_hdevelop` 描述补充 `observe` 的启用时机与边界 |
| `src/halcon_mcp/server/tools.py` | `USAGE_GUIDE` 的 `overview` / `workflow` / `generating` 正文补充批量查询、错误归因、交付与可选 Runtime 执行路径 |
| `src/halcon_mcp/server/mcp_server.py` | `halcon_usage_guide` 工具描述同步（说明新增覆盖点） |
| `tests/test_agent_guidance.py` | 新增指导文案与兼容性回归测试（16 项） |
| `docs/runtime-acceptance/issue36-agent-guidance.md` | 本报告 |

## 2. 指导内容要点

### 2.1 Runtime 服务级 `INSTRUCTIONS`

按「批量查算子 → 生成合法 XML → 数值试探 → 一次 `observe` → 按需 Viewport」给出五步流程：

1. `get_operator(batch=[...], detail="compact")` 一次核对本任务真正要用的算子；仅对需要参数细节的那一个算子查 `detail="full"`；多对象操作优先控制元组与原生批量算子。
2. 用 `halcon-mcp hdev new` 或 `halcon_usage_guide(topic="generating")` 生成合法 HDevelop XML 骨架，必要时 `validate_hdevelop` 校验一次。
3. 先做数值试探，看 `outputs` 的 `count`/`area` 回执；纯数值问题不开预览。
4. 首次得到有效 Image/Region/XLD 且任务需要判断形状/视觉效果时，**默认在同一次 `run_hdevelop` 里**给
   `observe={image:'Image', regions:'SelectedRegions', metrics:['count','area','center'], preview:true}`，一次执行拿到统计与诊断叠加图。
5. 仅在需要细看 ROI 时用 `open_view/update_view/capture_view`，不为同一结果重复执行脚本。

同时明确三层精度分层（执行成功 / 观察成功 / Golden 判定），以及失败收敛（保留真实 `failure.kind`，同一假设连续两轮同因失败即停止重试）。

原有负向边界逐字保留：可选执行服务、不做图像推理、不声称检测结果正确、取消/断连语义、时延上限。

### 2.2 `run_hdevelop` 工具描述

保留原有全部字段说明（`parameters` / `iconic_inputs` / `constants` / `capture_*` / `observe` / `variables` / 超时），新增：

- `observe` 标注为**可选**，并写明「先数值试探 → 首次有效对象后默认一次 observe」的时机；
- 纯数值探索不必开 `preview`；需要 ROI 细节时再用 Viewport，禁止为同一结果重复执行；
- 执行成功与观察成功都不等于算法正确，预览不构成 PASS，精度仍需独立 Golden。

### 2.3 知识 MCP 指南

- `overview`：补充批量 compact 查询入口、批量优先但允许 `for` 的例外、以及「本服务不执行代码，执行属于独立可选 Runtime MCP」。
- `workflow`：新增第 8、9 条 —— 算子名查不到时按 `kind`/`next_steps` 处理，执行报错保留真实错误位置与 `failure.kind`，同一失败假设连续两轮同因失败即换证据归因；真实执行后直接用 Runtime 返回的数值整理 CSV/JSON，不为导出再写 HDevelop 算子链。
- `generating`：新增「用 Runtime MCP 执行（可选）」段落，说明 `validate_hdevelop` / `run_hdevelop` 路径与 `observe` 一次取统计+预览；保留原有 XML 规则与「未真实运行不得称 PASS」。

## 3. 兼容性说明

- 工具数量不变：知识 MCP 仍 7 个，Runtime MCP 仍 12 个（含 `get_experiment_status`）。
- `run_hdevelop` 的 `required` 仍为 `["path"]`，`outputSchema` 仍是 `{"result": {"title": "Result", "type": "string"}}`。
- 不带 `observe` 的旧调用仍返回一段 JSON 文本，响应中不出现 `observation` 块。
- 无新增参数、无默认值调整、无返回结构变化、无安装器改动。

## 4. 测试证据

环境：Windows 11，`D:\Halcon MCP\.venv`（Python 3.12），`PYTHONPATH` 指向本 worktree 的 `src`，临时产物约束在 worktree 的 `tmp/` 与 `.cache/`。

```text
# 新增指导回归
tests/test_agent_guidance.py ................ 16 passed in 1.24s

# 相关既有回归（知识工具 / Runtime 工具 / stdio / observe / 契约）
tests/test_mcp_tools.py tests/test_runtime_tools.py tests/test_mcp_stdio_server.py \
tests/test_runtime_observe.py tests/test_runtime_contract.py
266 passed in 20.92s

# 全量（排除真实 HALCON 与门禁自测；本机无 halcon 绑定，相关用例 skip）
tests -q --ignore=<*_halcon.py> --ignore=test_e2e_ticket09_preflight.py \
  --ignore=test_check_gate.py --ignore=test_lock_sync.py \
  --ignore=test_env_isolation.py --ignore=test_pytest_isolation.py
1033 passed, 4 skipped in 82.75s

# 静态检查
ruff check src/halcon_mcp/server tests/test_agent_guidance.py  → All checks passed!
mypy src/halcon_mcp/server/{runtime_mcp_server,tools,mcp_server}.py tests/test_agent_guidance.py
  → Success: no issues found in 4 source files
```

### 4.1 未纳入本次运行的用例及原因

| 用例 | 原因 |
| --- | --- |
| `test_lock_sync.py` | 断言 `uv sync --check`；worktree 无本地 `.venv`，使用共享 venv，属环境状态而非本票变更 |
| `test_env_isolation.py` | 同上，校验 venv 与 lockfile 同步 |
| `test_pytest_isolation.py` | 硬编码 `PROJECT_ROOT/.venv/Scripts/python.exe`，worktree 内不存在该解释器（`FileNotFoundError`），属环境前提缺失 |
| `test_*_halcon.py`、`test_e2e_ticket09_preflight.py` | 本机 Python 环境无 `halcon` 绑定，用例 skip；本票不改执行逻辑 |
| `test_check_gate.py` | 会端到端调用 `scripts/check.sh` 再触发 pytest，属门禁自测 |

以上均为环境前提差异，与本票的文案变更无因果关系。

## 5. 未做与边界

- 未新增工具、未修改任何 Runtime 执行逻辑或 Worker 行为。
- 未修改安装器、未修改 `AGENTS.md` / `GLOSSARY.md` / `CLAUDE.md` / `docs/specs/*`。
- 未进行真实 HALCON 端到端运行：本票只改指导文本，真实 HALCON 回归留给独立验收与 #35 的 A/B 实验。
- 指导文案中的收益表述保持克制：只说明「减少重复往返/重复执行」，未声称任何精度或性能提升。
