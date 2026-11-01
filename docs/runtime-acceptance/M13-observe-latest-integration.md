# M13 / #34 最新集成报告：`run_hdevelop(observe=...)` 落到 `integration/issue-16`

- 日期：2026-11-01（Asia/Taipei）
- **目标基线**：`integration/issue-16` @ `7b08b98`（"文档：确认 M12、M13 通过并归档验收资料"）
- **来源分支**：`LonelyHerbivore/halcon-issue34-observe-dev` @ `50dcb87`（`e44a650` → `0b009da` → `50dcb87`，原始基点 `d62f19e`）
- **交付 HEAD**：`2a0bde98553b4501d94832784eff49a625082c4d`
- 工作树：`D:\Halcon MCP\tmp\parallel-worktrees\Halcon MCP\issue34-latest-integration`（独立 D 盘 worktree，干净）
- HALCON：24.11.1.0（`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`，只读）
- 规格 / 验收：#33（spec，`ready-for-agent`）、#34（acceptance）

> 本报告的 PASS 只证明被点名的断言通过。算法精度仍是 **UNVERIFIED**：
> `observation.acceptance` 恒为 `not_evaluated`，精度需独立 Golden 人工验收。

## 1. 做了什么

把已审计的 #34 三个提交用 `git cherry-pick -x` 依次落到最新基线：

| # | 目标提交 | 来源 | 说明 |
| --- | --- | --- | --- |
| 1 | `5188f08` | `e44a650` | observe 主体（新增 `runtime/observe.py`、`run_hdevelop` 参数、`viewport._mask_image` 多对象合并、工具描述与 `_observe_content`、两份测试） |
| 2 | `f5bc607` | `0b009da` | 开发报告（因命中基线已有的 M13 知识查询报告，重命名为 `M13-observe-development.md`） |
| 3 | `2a0bde9` | `50dcb87` | 独立验收返修 + 新基线 API 适配（见 §3） |

不属于 #34 的基线后续变更（Ticket #8 取消/归属、Ticket #9 截止、Ticket #10 空间门禁、
M12→integration 的 `sweep`/`evidence`/`controller` 演化等）全部原样保留，未做全局改写。

## 2. 冲突与解析

`cherry-pick` 在三个文件报冲突，根因**只有一类**：基线把这几个文件存成了 **CRLF**，
而来源提交是 **LF**，Git 因此把整文件判成一个冲突块（`tools.py` 单块跨 1176 行）。

- 解法：先 `git checkout HEAD --` 还原基线内容，再用 `git apply --ignore-whitespace`
  在 LF 视图上打补丁（`patch --fuzz=3` 逐 hunk 落位），最后把两个源文件恢复为
  基线原有的 CRLF，保持行尾风格不变。
- 真正需要人工判断的只有两处，且都是基线后续演进造成的：

  | 文件 | 基线现状 | 处理 |
  | --- | --- | --- |
  | `docs/runtime-mcp-interface.md` | 标题已是「M12 实现版」，且多出 Ticket #8 的「十二工具」段落 | 保留基线文字，只把 M13 说明并进去（`仍共十二工具`，不是来源里的「十一工具」） |
  | `src/halcon_mcp/server/runtime_mcp_server.py` | 工具体包在 `ownership.execute(...)` 里，签名末尾有 `cancel_event` | 把来源的 `payload = ...` / `_observe_content` 结构**叠在** `ownership.execute` 之上，`observe` 参数插入 `capture_control` 与 `limit` 之间 |

  另有一处**签名遗漏**是解析补丁时被 fuzz 吃掉、随后修回的：`tools.py::run_hdevelop`
  必须新增 `observe: Mapping[str, Any] | None = None` 关键字参数（否则测试
  `TypeError: run_hdevelop() got an unexpected keyword argument 'observe'`）。

## 3. 适配最新功能面时改的代码

### 3.1 `_observe_content` 返回 `CallToolResult`（**真实缺陷，新基线才暴露**）

- 基线自 `issue/16` 起给 `run_hdevelop` 挂了 `tool_with_watch`（Ticket #8 取消注入）。
  该装饰器用 `get_type_hints` 解析注解，把 `-> Any` 从字符串变成真类型，SDK 于是为
  `run_hdevelop` 生成**结构化输出模型**。
- `_observe_content` 原本返回内容列表 `[TextContent, Image]`；列表里的 `Image` 参与
  `model_dump` 时 pydantic 直接崩：`Unable to serialize unknown type: Image`，真实 stdio
  表现为 `Error executing tool run_hdevelop`（`is_error=true`，图片与 JSON 全丢）。
- 旧基线没有注入，注解停留在字符串，所以这条缺陷此前从未出现。
- 修复：改为返回 `CallToolResult`，`structuredContent` 保持 `{"result": <同一段 JSON 文本>}`，
  与省略 `observe` 时逐字一致；图片只走内容块。SDK 对 `CallToolResult` 走短路分支，
  只校验 `structured_content`。
- 证据：真实 stdio 复现（修复前 `is_error=true`，`PydanticSerializationError:
  Unable to serialize unknown type: <class 'mcp.server.mcpserver.utilities.types.Image'>`；
  修复后 `['text','image']` 正常，见 §4.3）、回归
  `test_observe_content_wraps_image_in_call_tool_result`。

### 3.2 `viewport._mask_image` 的 `union1`

最新基线 `viewport.py` 仍是单对象写法，来源提交的 `union1` 合并**原样保留**（多对象
Region 叠加图只画第一圈是 #34 复现过的真实缺陷）。基线 `viewport.py` 与来源逐字节一致。

## 4. 验证

### 4.1 静态检查（`M13-observe-latest-ruff-mypy.txt`）

| 项 | 结果 |
| --- | --- |
| `ruff check src tests scripts packaging` | **All checks passed!** |
| `mypy`（strict，45 源文件） | **Success: no issues found** |

> 来源提交的 import 顺序触发了 `ruff I001`（`observe` 被放在 `sweep` 之后），
> 已按 `ruff --fix` 归位，未改变语义。

### 4.2 定向测试（`M13-observe-latest-pytest-halcon.txt`、`M13-observe-latest-pytest.txt`）

| 命令 | 结果 |
| --- | --- |
| `pytest tests/test_runtime_observe.py -q` | **22 passed**（19 契约 + 3 新回归/适配） |
| `PYTHONPATH=<.venv-runtime site>;src pytest tests/test_runtime_observe.py tests/test_runtime_observe_halcon.py tests/test_runtime_viewport_halcon.py tests/test_runtime_tools.py tests/test_mcp_stdio_server.py -q` | **167 passed**（真实 HALCON） |
| `pytest -q --ignore=test_check_gate.py --ignore=test_lock_sync.py --ignore=test_pytest_isolation.py` | **1032 passed, 11 skipped** |

skip 全部是缺 `halcon` 官方绑定的用例（未计为通过）。

### 4.3 真实 stdio MCP 端到端（`M13-observe-latest-stdio.txt`）

脚本：`docs/runtime-acceptance/M13-observe-latest-stdio-evidence.py`（自包含，可复跑），
真实 `python -m halcon_mcp.cli.main runtime serve` 子进程 + MCP ClientSession。

**30 PASS / 0 FAIL**，关键断言：

- 工具仍 **12 个**（`observe` 是参数，未新增第 13 工具）；`run_hdevelop` schema 含
  `observe` 且不在 `required`（`required=["path"]`，见 `M13-observe-latest-schema.txt`）。
- observe 响应 **`['text','image']`**，图片 `image/png`（base64 48488 字节）。
- 一次调用：Region **16** 枚，面积与同 run 的 `Area` 逐项一致；`observation.status=ok`；
  `acceptance=not_evaluated`；`single_execution.hdevelop_runs=1`；`worker_epoch` 已披露。
- 预览 `fidelity=exact_native_1to1`、300×300、`regions` 图层 **16 个对象**。
- `timing` 分开披露 execution/observation/preview。
- 源脚本与图片 SHA-256 不变；一次 observe 只产生 1 个 run 目录。
- 省略 `observe`：仅 `text`、无 `observation`/`capture_plan`、执行照常（`CoinCount=16`）。
- 非法 `observe` 执行前拒绝且不产生 run 目录；未知指标 → `unsupported_metric`。
- 缺变量 → 执行仍 `ok`、`observation=failed`（`object_not_found`）、响应不含图片。
- XLD 与 Region×Image 灰度统计按契约（`domain_policy=intersection`）。

### 4.4 基线回归

`test_runtime_viewport_halcon.py` 等 M9/M10/M11/M12 回归在真实 HALCON 下全绿
（见 §4.2 第二条）。基线自身在 worktree 环境失败的 3 个用例：

| 用例 | 原因 | 是否本次引入 |
| --- | --- | --- |
| `test_lock_sync` | worktree 无独立 `.venv`，与 lockfile 不同步 | 否，基线同样失败 |
| `test_pytest_isolation` | 同上，按 `PROJECT_ROOT` 解析会话根 | 否，基线同样失败 |
| `test_check_gate` | 门禁自测（内部会重跑全量），worktree 环境不适用 | 否，基线同样失败 |

**无其他基线失败。** 基线 `7b08b98` 在真实 HALCON 下无与本改动相关的失败。

## 5. 状态判定

| 项 | 结论 |
| --- | --- |
| #34 功能落到最新基线 | **PASS**（真实 HALCON + 真实 stdio 双通道） |
| 旧接口兼容（省略 `observe`） | **PASS**（文本、结构与 `structuredContent` 均不变） |
| 旧 MCP 契约 / 知识 MCP 七工具 | **PASS**（12 工具未增删，知识侧未触碰） |
| 静态检查 | **PASS**（ruff + mypy strict） |
| 基线回归 | **PASS**（除 3 个 worktree 环境用例，基线同样失败） |
| 算法精度 | **UNVERIFIED**（`acceptance=not_evaluated`） |

## 6. 独立性声明

本节由集成 worker 记录：改动只落在本 worktree 的上述文件；主检出
（`D:\Halcon MCP`）的 `AGENTS.md`、`GLOSSARY.md`、`CLAUDE.md`、未跟踪规格文件与
主 checkout 分支均未修改，未 merge、未关闭 issue。**合并前必须由独立 Reviewer 在
本 SHA（`2a0bde9`）上复查**。
