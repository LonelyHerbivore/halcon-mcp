# Ticket #13 开发报告：M14 会话采集与导出就绪（无算法演练）

- 票据：GitHub Issue [#13](https://github.com/LonelyHerbivore/halcon-mcp/issues/13)「M14 会话采集与导出就绪」，父规格 #1，覆盖 K8/K15，遵循 ADR-0003。
- 分支：`LonelyHerbivore/halcon-issue13-session-capture`
- 工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue13-session-capture`（本票独立 worktree）
- base（FF 前）：`49cc3b7`（v0.1.0 旧版，缺少 #17/#31 文档）→ **FF 后 HEAD**：`2109748`（`LonelyHerbivore/halcon-batch-first-issue17`，已通过验收的集成 HEAD）
- 报告日期：2026-10-30（本机 UTC+08:00）
- 客户端：Claude Code **2.1.280**；Orca **1.4.220**（runtime ready）
- 范围：**只做会话采集与导出的就绪核验**。不启动 #14 硬币开发，不运行任何硬币算法，不改 Runtime API、安装器或 #32。

> 本报告的 PASS 只证明**被点名的检查项**通过。凡本环境无法取得真实证据的地方一律标
> UNVERIFIED，不以推断代替实测。

---

## 0. 开工前纠偏（协调者指令）

主协调者发现本工作树初始 HEAD 为 `49cc3b7`（旧版 v0.1.0），缺少已验收的 #17/#31 文档与最新代码。按 `msg_44a73392b321` 指令：

```bash
# fastctx MCP run，cwd = D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue13-session-capture
git status --porcelain        # 空 → 干净
git merge --ff-only 210974894a683dd46cdfb78f0d76d35e25fa7ac0
# Updating 49cc3b7..2109748  Fast-forward  414 files changed
git rev-parse HEAD            # 210974894a683dd46cdfb78f0d76d35e25fa7ac0
ls docs/tickets/halcon-runtime-local-loop/12-m14-session-readiness.md   # 存在
```

FF 成功，未使用 `reset`/`clean`，未触碰集成工作树与预存 Golden JSON。

---

## 1. 结论摘要

| AC | 内容 | 状态 |
| --- | --- | --- |
| AC1 | 按官方 orchestration 协议核验新建会话与原始事件获取方式；准备 Run/Task/Dispatch/终端/会话关联与中断恢复检查点 | **PASS**（13 项检查点全部落值，见 §2.3） |
| AC2 | 无算法演练核对初始提示词、补充消息、失败/修复/成功轮次、工具请求/回执可完整留存；初始提示词单独归档 | **PASS**（行数守恒 1168=1161+7，见 §2.1/§3.2） |
| AC3 | 记录可核验客户端版本、实际模型、启动配置与来源；缺项准确披露 | **PASS**（含 1 项来源缺口，见 §5） |
| AC4 | 起始材料只提供原图、任务要求与授权接口；预期数量/旧脚本/最终参数/Golden 留在验收侧 | **PASS**（可见性核对见 §6） |
| AC5 | 原始记录、可读会话、调用分类、产物 SHA-256 本地导出；token/费用/时间附来源；分享副本先审阅敏感信息 | **PASS**（脱敏审阅结论见 §10.1） |
| AC6 | 有效开发/环境/授权等待分离计时与人工介入登记，沿用项目内默认保留策略 | **PASS**（4/4 环境失败全部归因，见 §7.2） |
| AC7 | 中文就绪报告及独立核验记录；独立角色、源码只读；正式开发等待用户启动 | **PASS**（独立核验见 `ticket-13-review.md`，其判定为 `review_passed @ 6ccd551`，并附独立 subagent 复核证据；流程边界见 §11） |

**阻塞性环境发现（必须由协调者处理）**：当前本机 `halcon-runtime` MCP 返回
`runtime_disabled`，因为注册的 `HALCON_MCP_RUNTIME_PYTHON`
（`C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe`）**没有安装
`mvtec-halcon` 绑定**。这会让 #14 的全部真实执行路径不可用。详见 §8。

---

## 2. 采集通道核验（AC1）

### 2.1 客户端原始事件获取方式

以官方 CLI 参数核对，实测通过：

```bash
claude -p "<prompt>" --output-format stream-json --verbose > raw.jsonl
```

`stream-json` 逐行输出 JSON 事件，实测事件类型：

| 事件 | 含义 | 实测条数 |
| --- | --- | --- |
| `system/init` | 会话启动回执：`claude_code_version`、`model`、`permissionMode`、`cwd`、`session_id`、`tools[]`、`mcp_servers[]` | 5 |
| `assistant` | 助手消息，含 `text` 与 `tool_use` 块；`message.model` 为**实际返回模型** | 38 |
| `user` | 用户消息与 `tool_result` 块（含 `is_error`） | 15 |
| `result` | 终态：`subtype`、`num_turns`、`total_cost_usd`、`usage`、`modelUsage`、`duration_ms` | 5 |
| `system/thinking_tokens` | 思考 token 增量 | 1087 |
| `system/hook_started` / `hook_response` | 钩子生命周期 | 5 / 5 |
| `system/permission_denied` | 客户端拒绝工具调用（`raw-01` 的 dontAsk 模式） | 1 |

合计 **1161** 个 JSON 事件，8 种类型。结论：`stream-json` 覆盖「可见消息 + 工具调用参数 + 工具回执 + 错误 + 会话终态」全链路，满足 ADR-0003「原始会话」定义。

**事件行数守恒（必须披露）**：5 份原始日志的物理非空行合计 **1168**，其中 **7 行**是客户端诊断行，形如
`[claude-code:unrecognized_model] {"model":"...","query_source":"..."}`，**不是合法 JSON**，
因此不进事件流。它们不参与事件类型统计，但逐条留存在
`ticket-13-capture-evidence.json` 的 `event_integrity.dropped_samples`，并参与模型来源提取（见 §5）。
`event_integrity` 同时给出 `physical_lines=1168 / parsed_events=1161 / dropped_lines=7 / conserved=true`，
可核对「物理行 = 解析 + 丢弃」，杜绝静默丢事件。

### 2.2 补充消息（多轮）留存

`claude -p ... --resume <session_id>` 实测：返回的 `init.session_id` 与 `result.session_id`
与首轮**完全一致**（`c0cc70e5-...`），新事件与首轮写入同一份原始记录，可连续审计。
这满足「人工追加消息与时间」的留存要求。

### 2.3 Orca 关联与重启检查点

`orca orchestration worker-show --dispatch ctx_f74474c467a3` 实测取得：

| 字段 | 实测值 |
| --- | --- |
| Run | `run_83c29e7217c3` |
| Task | `task_00b56832f045` |
| Dispatch | `ctx_f74474c467a3`（status `dispatched`，depth 1） |
| 终端句柄 | `term_875f823a-168c-4837-a9a3-4fc2a2c27cb6` |
| 终端 incarnation | `c84043f8-e5a2-4814-9b7e-f7d94656accf`（取自 `terminal list`） |
| 进程 incarnation | `...halcon-issue13-session-capture@@3e27c26d:c84043f8-...` |
| 工作树 / 分支 | 本工作树 / `refs/heads/LonelyHerbivore/halcon-issue13-session-capture` |
| provider / host | `claude` / `local` |
| 启动配置 | `launch.requested = {agent: claude, model: null, effort: null}`，`effective` 相同 |

**检查点实际取值**（`ticket-13-orca-linkage.json` 的 `checkpoint_values`，13 项全部有值）：

| 字段 | 实测值 |
| --- | --- |
| `run_id` | `run_83c29e7217c3` |
| `task_id` | `task_00b56832f045` |
| `dispatch_id` | `ctx_f74474c467a3` |
| `terminal_handle` | `term_875f823a-168c-4837-a9a3-4fc2a2c27cb6` |
| `terminal_incarnation_id` | `c84043f8-e5a2-4814-9b7e-f7d94656accf` |
| `worktree_path` | `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue13-session-capture` |
| `branch` | `refs/heads/LonelyHerbivore/halcon-issue13-session-capture` |
| `head_sha` | `48c433ed9b9faee9e5fb115a87a5c4e5ae111b02` |
| `claude_session_id` | `839e50eb-644c-4965-b326-d81253fbb70b` |
| `last_raw_event_line` | `1122` |
| `active_seconds` | `224.138`（取自 `timing.active_development_ms`） |
| `env_wait_seconds` | `38.546`（取自 `timing.env_or_approval_wait_ms`） |
| `approval_wait_seconds` | `0.0`（演练无独立授权等待段，见 §7.2） |

`claude_session_id` 取自 `~/.claude/projects/<转义 cwd>/` 下最新的 `.jsonl`，
`last_raw_event_line` 为该文件非空行数——两者都是可直接复核的落盘事实。

**恢复规则**：恢复时先核对 Run/Task/Dispatch 三者一致且 Dispatch 未 settlement，用同一
`terminal_handle` 重读原始事件行号，**不重新派发新 Dispatch**。终端 incarnation 以
`terminal list` 为准——`worker-show` 只给 `processIncarnation`，终端重启会换 incarnation，
用旧值当关联键会把恢复点锚在失效进程上。恢复时还要比对 `head_sha`，防止 HEAD 漂移后
把新提交误当作恢复点。

> **重要披露**：`worker-show` 的 `launch.effective.model` 为 `null`，说明 Orca 没有显式
> 指定模型，实际模型来自用户 Claude Code 配置。真实模型必须以 §5 的事件证据为准。

### 2.4 会话记录落盘位置

Claude Code 自身把会话写入
`~/.claude/projects/<cwd 转义>/<session_id>.jsonl`。实测本工作树的
`tmp/ticket-13/rehearsal` 与 `.../probe` 各自生成独立目录。这是一条**独立于
`stream-json` 的第二份原始记录**，可用于交叉核对事件连续性。

---

## 3. 无算法演练（AC2）

### 3.1 演练设计

5 轮演练，全部不含硬币算法内容，共覆盖：

| 轮次 | 目的 | 覆盖点 |
| --- | --- | --- |
| `raw-01` | 权限拒绝路径 | `permission-mode dontAsk` → 工具调用被拒（协议层失败） |
| `raw-02` | 知识 MCP 失败→成功 | `get_operator` 查询不存在算子 → `unavailable`；再查 `threshold` → `ok` |
| `raw-03-resume` | 补充消息 | `--resume` 追加消息，会话 ID 不变 |
| `run-04` | Runtime MCP 环境故障 | 真实 `runtime_disabled`（业务层失败，`is_error` 为空） |
| `run-05` | 完整失败→修复→成功 | 临时 `--mcp-config` 指向正确解释器后，`validate_hdevelop` 从失败走到 `exit_status=0` |

### 3.2 完整性核对结果

```
[PASS] 原始事件存在 — 5 个原始日志
[PASS] 原始事件完整性（物理行 = 解析 + 丢弃） — physical=1168 parsed=1161 dropped=7
[PASS] 事件类型分布 — events=1161 kinds=8
[PASS] tool_use ↔ tool_result 配对 — tool_use=15 tool_result=15 missing=0 orphan=0 duplicated=0
[PASS] 调用分类 — total=15 failed=6 retries=4
       retries_by_session={'run-04/raw-04.jsonl': 1, 'run-05/raw-05.jsonl': 3}
[PASS] 失败与重试留存 — 失败回执 6 次，失败后重试 4 次
```

失败回执的错误码分布：`invalid_argument: 2`、`protocol_error: 2`、`runtime_disabled: 2`。

**重试按会话分组统计**：5 份日志是 5 个互不相干的 Claude Code 会话，跨会话累积会把
「另一个会话里的失败」误当成「本会话的重试」。逐会话真实重试为
`run-04: 1`（`validate_hdevelop` 在 `runtime_disabled` 后重试）、
`run-05: 3`（`validate_hdevelop` ×2、`Bash` ×1），合计 **4** 次；
`raw-01/02/03` 均为 0。

因此**不能笼统说「每一类失败都有后续重试」**，如实情况是：

| 错误码 | 出现次数 | 后续重试 |
| --- | --- | --- |
| `runtime_disabled` | 2 | 有：`run-04#155` 同工具重试 |
| `invalid_argument` | 2 | 有：`run-05` 经 `Glob`/`Bash` 换路径后 `#585` 成功 |
| `protocol_error` | 2 | **部分有**：`raw-01#62` 权限拒绝后本会话直接结束，无后续同工具调用；`run-05#191` 的 `Bash` 路径失败后经 `Glob` 定位，再由 `#369` 的 `Bash` 重试 |

失败→修复→成功的完整链路由 `run-05` 覆盖（`invalid_argument` → 换路径 → `exit_status=0`）。

> **这里修掉了一个真实缺陷**：最初只看 Claude Code 的 `is_error` 字段，业务层失败
> （MCP 正常返回但载荷 `ok=false`，如 `runtime_disabled`）被统计成成功，失败数从 6
> 掉到 2。自检用例已复现该漏判，现按 `ok=false` + `error.code` 识别，并保留自检
> （`selfcheck` 子命令）防止回归。

### 3.3 初始提示词单独归档

`docs/runtime-acceptance/ticket-13-initial-prompt.md`：
SHA-256 = `cc47fd33f54194285accaae8e18219edb26b62cce5cba777de80e85946950d98`，正文 629 字符，
中性检查通过（11 个算法/答案线索词全部未命中）。

归档文件结构刻意分两段：上半是**投给开发会话的提示词原文**，下半是**验收侧保留材料**。
中性检查只扫正文段——否则下半表格里的「Golden / 预期数量」会把检查判成 FAIL，属误报。

---

## 4. 调用分类（AC5）

| 分类 | 次数 | 工具 |
| --- | --- | --- |
| knowledge | 3 | `mcp__halcon__get_operator` |
| runtime | 5 | `mcp__halcon-runtime__validate_hdevelop` |
| file | 1 | `Glob` |
| shell | 2 | `Bash` |
| orchestration-meta | 4 | `ToolSearch` |

分类只按工具名前缀判定，不做语义猜测。`ToolSearch` 单列一类，因为它是工具发现开销，
不应混进「真实开发调用」里。

---

## 5. 客户端、模型与启动配置（AC3）

**客户端与模型记录为两个独立字段**（ADR-0003 要求）：

| 字段 | 实测值 | 来源 |
| --- | --- | --- |
| 客户端版本 | `2.1.280` | `system/init.claude_code_version` |
| 启动配置模型 | `HUB-deepseek-v4.1-flash` | `system/init.model` |
| **实际返回模型** | `deepseek-v4.1-flash` | `assistant.message.model` |
| `modelUsage` 键 | `HUB-deepseek-v4.1-flash` | `result.modelUsage` |
| 权限模式 | `auto`（`raw-01` 为 `dontAsk`） | `system/init.permissionMode` |
| MCP 服务器 | `halcon-runtime`（`connected`，`source=dynamic`） | `system/init.mcp_servers` |
| 暴露工具数 | 39 | `system/init.tools` |

**客户端「未识别模型」诊断行（两个标识，必须一并归档）**
取自 `event_integrity.dropped_samples`，格式
`[claude-code:unrecognized_model] {"model":"X","query_source":"Y"}`：

| 模型标识 | `query_source` | 出现次数 | 与权限模式的对应 |
| --- | --- | --- | --- |
| `HUB-deepseek-v4.1-flash` | `sdk` | 4（每会话启动 1 次，`raw-01` 除外） | 会话启动阶段 |
| `Rhy-deepseek-v4.1-flash` | `auto_mode` | 3（`raw-02#63`、`run-04#94`、`run-05#45`） | **只在 `auto` 权限模式下出现**；`raw-01`（`dontAsk`）无此行 |

> **来源缺口（如实披露）**：启动配置值 `HUB-deepseek-v4.1-flash` 与实际返回
> `deepseek-v4.1-flash` 不一致，客户端同时打出两条 `unrecognized_model` 诊断行。
> `Rhy-deepseek-v4.1-flash` 只在 `auto` 模式的会话里出现，是**第三个候选标识**，
> 说明当前接入的是自定义网关（`ANTHROPIC_BASE_URL` 指向非官方端点），客户端不认
> 这些模型名，且 auto 模式还会额外改写出一个别名。**正式开发前必须由用户确认最终
> 用于归档的模型标识口径**；本报告按「客户端记录的模型标识」原样归档，不做归一化。
>
> 费用 `costBasis` 为 `unknown`，因此 §7 的 `$0.897294` 只能作**估算**，不能当账单。

---

## 6. 起始材料可见性核对（AC4）

`docs/runtime-acceptance/ticket-13-initial-prompt.md` 的提示词正文只包含：原图路径、
任务目标（识别全部硬币并逐枚给出区域/轮廓/编号/中心/面积）、交付物、工具分工与约束。

验收侧保留材料（**不进入开发会话**）：

| 材料 | 本仓库当前状态 |
| --- | --- |
| 预期硬币数量 | 只出现在 `docs/specs/`、`docs/tickets/`、`docs/runtime-acceptance/M8..M12` 等**验收侧文档**中（本报告不复述其具体数值） |
| 旧成功 `.hdev` | `halcon test/` 下**只有** `test img.png`；历史脚本未入库（`.gitignore` 含 `*.hdev`） |
| 最终参数 | 验收侧文档内，未进入起始材料（本报告不复述具体取值） |
| Golden 标注 | 仓库仅有契约探针 JSON（假 SHA 占位），无真实 Golden |

> **仍需协调者在 #14 启动前现场核对的风险**：这些材料虽然不在**起始提示词**里，但
> 仍在本仓库工作树中，开发者会话若主动 `Read`/`Grep` 即可看到，验收侧的 M8..M12
> 文档里含有预期数量与最终参数。ADR-0003 已规定「源码、旧答案或标注的额外读取写入
> 会话分析」，因此**技术上可读、行为上需审计**。
> 建议 #14 采用干净工作树（不含 `docs/runtime-acceptance/`）或先记录本核对结果，由用户裁决。
>
> **本报告刻意不复述上述具体数值**：把预期数量与最终参数写进 `docs/` 下的任何文本，
> 都等于把它们放进 #14 开发会话的工作树，与 AC4「留在验收侧」直接冲突。

---

## 7. 用量与计时分离（AC5/AC6）

### 7.1 实测用量（取自 `result` 事件原始字段）

| 指标 | 值 |
| --- | --- |
| result 事件数 | 5 |
| `total_cost_usd` 合计 | `0.897294`（`costBasis=unknown` → **估算**） |
| input tokens | 111358 |
| output tokens | 2859 |
| cache read tokens | 193792 |
| `duration_ms` 合计 | 262684 |
| `duration_api_ms` 合计 | 156631 |
| `num_turns` 合计 | 20 |

来源逐条可查：`raw-01.jsonl#134`、`raw-02.jsonl#73`、`raw-03-resume.jsonl#6`、
`run-04/raw-04.jsonl#260`、`run-05/raw-05.jsonl#695`。

### 7.2 有效开发 / 环境等待分离

```
[PASS] 有效开发 / 环境等待分离计时 — total=262684ms active=224138ms
       env_wait=38546ms timed_pairs=2 terminal_pairs=2 untimed=0
```

- **总时长**：客户端 `result.duration_ms` 求和，来源明确。
- **环境等待**：失败回执（错误码属环境类）到下一条 `tool_use` 的时间戳差，**上界估算**。
  若失败回执之后**没有**任何 `tool_use`（会话被环境故障直接终结），退化为
  「失败回执 → 本会话最后一条带时间戳事件」的时间差，计入 `terminal_pairs`。
  4 个环境类失败回执全部归因：`timed_pairs=2`（`run-04#95→#155` 10437 ms、
  `run-05#191→#369` 6779 ms）+ `terminal_pairs=2`（`raw-01#62→#133` 10538 ms、
  `run-04#156→#259` 10792 ms），`untimed=0`。
  四项合计 `10437+6779+10538+10792 = 38546`，与 `env_or_approval_wait_ms` 精确闭合。
- **有效开发** = 总时长 − 环境等待。
- **授权等待**：`approval_wait_ms = 0`。演练中没有任何「停下来等用户授权」的时间段；
  `raw-01` 的权限拒绝是客户端 `dontAsk` 模式下的工具拒绝（已按 `protocol_error` 计入
  `env_wait`），用户事后切 `auto` 模式发生在该会话结束之后，未占用会话时长。
- **局限（UNVERIFIED 部分）**：`stream-json` 只给整轮 `duration_ms` 与部分事件时间戳，
  算法思考与工具往返无法进一步细分。正式开发若需精确归因，须客户端提供更细粒度事件。
- **人工介入登记**：`human_intervention_log.required_fields` 已定义 6 个字段
  （时间戳含时区、介入者、类型、内容、观察效果、会话来源引用）。#13 演练**无人工算法介入**；
  演练中的 `dontAsk→auto` 权限模式切换只记为环境操作。

---

## 8. 阻塞性环境发现：Runtime MCP 当前不可用

### 8.1 现象

演练 `run-04` 中两次 `validate_hdevelop` 均返回：

```json
{"ok": false, "error": {"code": "runtime_disabled", "kind": "runtime_disabled",
 "message": "HALCON_MCP_RUNTIME_PYTHON 指向的解释器没有可用的 halcon 绑定:
  C:\\Users\\asus\\AppData\\Local\\Programs\\Python\\Python312\\python.exe
  （需要 `pip install mvtec-halcon`，且 PATH 中能找到 HALCON DLL）"}}
```

### 8.2 根因（实测）

```bash
# ~/.claude.json 中 halcon 与 halcon-runtime 均指向该解释器
"HALCON_MCP_RUNTIME_PYTHON": "C:\\Users\\asus\\AppData\\Local\\Programs\\Python\\Python312\\python.exe"

# 该解释器没有 halcon 绑定
"C:/Users/asus/AppData/Local/Programs/Python/Python312/python.exe" -c "import halcon"
# ModuleNotFoundError: No module named 'halcon'

# 项目自带的 Runtime venv 有绑定
"D:/Halcon MCP/.venv-runtime/Scripts/python.exe" -c "import halcon; print(halcon.__file__)"
# D:\Halcon MCP\.venv-runtime\Lib\site-packages\halcon\__init__.py
```

### 8.3 影响

- 不影响 #13 的就绪核验（采集与导出链路已用临时 `--mcp-config` 走通）。
- **会阻断 #14**：开发会话拿不到可用的 Runtime MCP，无法真实执行 `.hdev`。
- 这是**用户级客户端配置**（`~/.claude.json`），按 `AGENTS.md`「不擅自为其他 Agent 客户端
  生成或应用配置」，本 Worker **未修改**，交由协调者/用户处理。

### 8.4 建议修复（供协调者决策，未执行）

把 `halcon` 与 `halcon-runtime` 两个 MCP 条目的 `HALCON_MCP_RUNTIME_PYTHON` 指向
`D:\Halcon MCP\.venv-runtime\Scripts\python.exe`（该解释器已实测可 `import halcon`）。

---

## 9. 可复现脚本与证据清单

### 9.1 脚本

`scripts/ticket13_session_capture.py`，三个子命令：

```bash
# 规则自检（脱敏 + 错误识别）
python scripts/ticket13_session_capture.py selfcheck

# 从原始事件导出可读会话、分类统计、来源、用量、计时与指纹
python scripts/ticket13_session_capture.py collect \
  --rehearsal-dir tmp/ticket-13/rehearsal \
  --initial-prompt docs/runtime-acceptance/ticket-13-initial-prompt.md \
  --transcript docs/runtime-acceptance/ticket-13-transcript.md \
  --out docs/runtime-acceptance/ticket-13-capture-evidence.json

# 采集 Orca Run/Task/Dispatch/终端关联与重启检查点字段
python scripts/ticket13_session_capture.py orca-link \
  --dispatch ctx_f74474c467a3 \
  --out docs/runtime-acceptance/ticket-13-orca-linkage.json
```

静态检查：`ruff check` 通过，`ruff format --check` 通过。

### 9.2 检查项汇总（12 项，全部 PASS）

`ticket-13-capture-evidence.json` 的 `checks_total=12`、`summary={"PASS":12,"FAIL":0,"UNVERIFIED":0}`：

| # | 检查项 | 结论 |
| --- | --- | --- |
| 1 | 原始事件存在 | PASS |
| 2 | 原始事件完整性（物理行 = 解析 + 丢弃） | PASS |
| 3 | 事件类型分布 | PASS |
| 4 | tool_use ↔ tool_result 配对 | PASS |
| 5 | 调用分类 | PASS |
| 6 | 失败与重试留存 | PASS |
| 7 | 客户端与模型来源 | PASS |
| 8 | token / 费用 / 耗时 | PASS |
| 9 | 有效开发 / 环境等待分离计时 | PASS |
| 10 | 初始提示词单独归档且中性 | PASS |
| 11 | 产物 SHA-256 清单 | PASS |
| 12 | 分享副本脱敏 | PASS |

`orca-link` 另有 4 项：Run/Task/Dispatch 关联、终端与工作树绑定、终端标识、
重启检查点实际取值，全部 PASS。

> **修掉的真实缺陷（累计）**：
> 1. 摘要原先在最后两项检查登记之前就算完，打印 PASS 数 9 而实际检查 11 项 → 改为最后统一计算并输出 `checks_total`。
> 2. 最初只看 `is_error`，业务层失败（`ok=false` + `error.code`，如 `runtime_disabled`）被算成成功 → 改为双路识别并加 `selfcheck` 防回归。
> 3. 7 行非 JSON 客户端诊断行被静默丢弃 → 增加「原始事件完整性」检查项与 `event_integrity` 证据块。
> 4. 「失败后重试」跨会话累积，把 4 次算成 7 次 → 改为按会话分组统计并输出 `retries_by_session`。
> 5. 环境等待只认「失败回执 → 下一条 tool_use」，会话被环境故障直接终结的 2 段等待被漏计 → 增加 `terminal_pairs` 退化路径。
> 6. 重启检查点只列字段名、无实际值 → 增加 `checkpoint_values`，13 项全部落值。

### 9.3 证据文件

| 文件 | 内容 |
| --- | --- |
| `docs/runtime-acceptance/ticket-13-development.md` | 本报告 |
| `docs/runtime-acceptance/ticket-13-initial-prompt.md` | 初始提示词（单独归档） |
| `docs/runtime-acceptance/ticket-13-capture-evidence.json` | 采集证据（分类/来源/用量/计时/指纹） |
| `docs/runtime-acceptance/ticket-13-orca-linkage.json` | Orca 关联与重启检查点 |
| `docs/runtime-acceptance/ticket-13-transcript.md` | 可读会话（回指原始事件） |
| `tmp/ticket-13/rehearsal/**.jsonl` | 5 份原始事件（**临时，不入库**，见 §11） |

原始事件的 SHA-256 已写入 `ticket-13-capture-evidence.json` 的 `artifacts[]`，共 7 个产物。

---

## 10. 保留策略

沿用 ADR-0006 与项目默认保留：所有记录留在项目目录内，不自动删除，清理只能由用户显式发起。
原始日志原样保留并计算指纹；分享副本另行脱敏审阅。

### 10.1 脱敏审阅结论（分享前必读）

自动脱敏只覆盖**凭据形状**：`sk-…`、`"api_key": "…"`、`Bearer …`、`token=…` 四类，
并有正反向自检。本次对 5 份原始日志做凭据扫描，**零命中**，可读会话替换 0 处。

**本机路径与用户名不做自动替换**（替换会破坏「原始记录可定位」这一硬要求）。当前
可读会话中保留了 `C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe`
这类绝对路径。**分享到项目外之前，需由用户明确裁决这些路径是否保留**；该裁决已写入
`ticket-13-capture-evidence.json` 的 `redaction.review_notes`。

---

## 11. 未完成项与风险

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 独立核验记录 | **已出具** | `docs/runtime-acceptance/ticket-13-review.md`（独立 Reviewer 角色，源码只读） |
| 核验独立性边界 | **须用户裁决** | 本轮由同一 Reviewer 会话在自述工作树内完成修复，再由**无共享上下文的独立 subagent** 对最新 HEAD 复核；修复者与审查者并非两个独立人员，详见下方说明 |
| Runtime MCP 不可用 | **阻塞 #14** | §8，需用户/协调者修复 `HALCON_MCP_RUNTIME_PYTHON` |
| 模型标识口径 | **UNVERIFIED** | 三个候选标识（含 `Rhy-deepseek-v4.1-flash`），需用户确认归档口径 |
| 费用口径 | **估算** | `costBasis=unknown` |
| 逐事件精确计时 | **UNVERIFIED** | `stream-json` 粒度不足，等待类耗时为上界估算 |
| 起始材料物理隔离 | **建议项** | 验收侧材料仍在工作树中可读，需 #14 启动前裁决 |
| 原始事件入库 | **不入库** | `tmp/` 受 `.gitignore` 约束；如需长期留存须另行决定 |

> **关于核验独立性（如实披露）**：ADR-0003 与 Issue #13 AC7 要求「独立角色、源码只读」的
> 核验。本轮的实际流程是：Reviewer 首轮对 `48c433e` 出具 `review_failed`（发现 D1–D7），
> 随后按用户授权**在同一 Reviewer 工作树内亲自修复**，每轮修复后启动**无共享上下文的独立
> subagent** 对最新 HEAD 做只读复核（`7ac86f2` → `6ccd551` → `1b78584` 各一轮，末轮 7/7
> 断言全部成立）。这满足「复核者与被复核内容无共享上下文」，但**不满足「修复者与审查者为
> 两个独立人员」**。若用户要求更严格的人员级独立，需另派一名未参与修复的 Reviewer 重审
> 当前 HEAD。

---

## 12. 复现命令（完整）

```bash
cd "D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue13-session-capture"

# 1. 规则自检
python scripts/ticket13_session_capture.py selfcheck

# 2. 采集证据
python scripts/ticket13_session_capture.py collect \
  --rehearsal-dir tmp/ticket-13/rehearsal \
  --initial-prompt docs/runtime-acceptance/ticket-13-initial-prompt.md \
  --transcript docs/runtime-acceptance/ticket-13-transcript.md \
  --out docs/runtime-acceptance/ticket-13-capture-evidence.json

# 3. Orca 关联（--evidence 用于把计时三项填进检查点）
python scripts/ticket13_session_capture.py orca-link \
  --dispatch ctx_f74474c467a3 \
  --evidence docs/runtime-acceptance/ticket-13-capture-evidence.json \
  --out docs/runtime-acceptance/ticket-13-orca-linkage.json

# 4. 静态检查
"D:/Halcon MCP/.venv/Scripts/ruff.exe" check scripts/ticket13_session_capture.py
"D:/Halcon MCP/.venv/Scripts/ruff.exe" format --check scripts/ticket13_session_capture.py
```

原始事件需先重放演练才能重建（`tmp/` 不入库）。重放方法见 §2.1 的 `claude -p` 命令，
`run-05` 另需临时 `--mcp-config`（指向 `.venv-runtime`）。
