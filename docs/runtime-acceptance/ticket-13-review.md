# Ticket #13 独立审查报告：M14 会话采集与导出就绪

- 票据：GitHub Issue [#13](https://github.com/LonelyHerbivore/halcon-mcp/issues/13)「M14 会话采集与导出就绪」
- 依据：ADR-0003（`docs/adr/0003-claude-development-session-review.md`）、父规格 #1、覆盖 K8/K15
- 被审基线：`48c433ed9b9faee9e5fb115a87a5c4e5ae111b02`（Developer 最终 HEAD，已核验与本工作树一致）
- 审查分支：`LonelyHerbivore/halcon-issue13-session-review-clean`
- 审查日期：2026-10-30
- 角色：**独立 Reviewer，源码只读**。未修改开发脚本、未修改任何已有原始证据、未启动 #14、未 merge/push/close issue
- 隔离声明：未读取其他 Reviewer 工作树或补丁档案；未查看或传递旧硬币算法与 Golden 真值

## 结论

**review_failed**

被审材料中存在 4 项可复现的实质缺陷，集中在「事件完整性」「失败/重试统计」「时间分离」三处，且对应检查项在开发报告中均被标为 PASS。修复量小（改统计口径、补计数、补字段值），但结论必须回退。

| AC | 内容 | 判定 | 一句话依据 |
| --- | --- | --- | --- |
| AC1 | 官方 orchestration 核验会话与原始事件获取；准备 Run/Task/Dispatch/终端/会话标识关联与中断恢复检查点 | **FAIL** | 检查点 13 个必填字段只填了 7 个，`claude_session_id`/`head_sha` 等 6 项有名无值（见 D4） |
| AC2 | 无算法演练核对初始提示词、补充消息、失败/修复/成功轮次、工具请求/回执完整留存 | **FAIL** | 7 行非 JSON 事件被静默丢弃且未计数（D1）；重试数 7 为跨会话误算，逐会话真实合计 4（D2） |
| AC3 | 记录可核验客户端版本、实际模型、启动配置与来源；缺项准确披露 | **FAIL** | 模型来源漏掉 `Rhy-deepseek-v4.1-flash`，该标识恰好只存在于被丢弃的非 JSON 行中（D1、D5） |
| AC4 | 起始材料只提供原图、任务要求与授权接口；预期数量/旧脚本/最终参数/Golden 留在验收侧 | **PASS** | `halcon test/` 仅 `test img.png`，无 `.hdev` 入库；报告 §6 已如实披露 M12 文档可读风险 |
| AC5 | 原始记录、可读会话、调用分类、产物 SHA-256 本地导出；token/费用/时间附来源；分享副本先审阅敏感信息 | **FAIL** | 导出与指纹实测复现一致，但调用分类统计失真（D2），脱敏未覆盖路径/用户名审阅（D6） |
| AC6 | 有效开发/环境/授权等待分离计时与人工介入登记，沿用项目内默认保留策略 | **FAIL** | 4 个环境类失败仅 2 个计入等待，`untimed=0` 为假，`active_development_ms` 高估（D3） |
| AC7 | 中文就绪报告及独立核验记录；独立角色、源码只读；正式开发等待用户启动 | **FAIL** | 本报告即独立核验记录，但被核验对象未达就绪，不能签发通过 |

## 复现基线（全部在本次审查中实测）

命令统一在本工作树执行，cwd = `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue13-session-review-clean`：

```bash
python scripts/ticket13_session_capture.py selfcheck
# [PASS] 脱敏规则自检 — 6 条用例
# [PASS] 错误识别自检 — 3 条用例
# summary {"PASS": 2, "FAIL": 0, "UNVERIFIED": 0}

python scripts/ticket13_session_capture.py collect \
  --rehearsal-dir "<dev-worktree>/tmp/ticket-13/rehearsal" \
  --initial-prompt docs/runtime-acceptance/ticket-13-initial-prompt.md \
  --transcript /tmp/repro-transcript.md \
  --out /tmp/repro-evidence.json
# summary {"PASS": 11, "FAIL": 0, "UNVERIFIED": 0}

"D:/Halcon MCP/.venv/Scripts/ruff.exe" check scripts/ticket13_session_capture.py
# All checks passed!
```

正向核验结论（这些确实成立，不因下述缺陷而否定）：

- 5 份原始日志的 `sha256` 与 `bytes` 与 `ticket-13-capture-evidence.json` 的 `raw_files[]` **逐项一致**（本次全部复算）。
- 复现生成的 `ticket-13-transcript.md` 与入库版本 **逐字节相同**（`diff` 无输出）。
- 复现生成的 evidence 除 `artifacts[].path` 外与入库版本 **完全相同**（JSON 归一化比对无差异）。
- 业务层失败识别正确：`ok=false` + `error.code` 路径有效，6 个失败回执（`invalid_argument:2`、`protocol_error:2`、`runtime_disabled:2`）全部识别，`runtime_disabled` 未被误判为成功。
- 初始提示词正文 629 字符、SHA-256 `cc47fd33…` 一致，11 个算法线索词确实全部未命中。
- `orca orchestration dispatch-show --task task_00b56832f045` 实测：`run_83c29e7217c3` / `task_00b56832f045` / `ctx_f74474c467a3` / `term_875f823a-…` / `process_incarnation …c84043f8-…` 与 linkage 证据一致（Dispatch 现已 `completed`，报告写 `dispatched` 属当时快照，可接受）。
- `halcon test/test img.png` 的 SHA-256 = `e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506`，与初始提示词里登记的核对值一致；`git ls-files` 无任何 `.hdev`。

---

## 缺陷清单

### D1（严重）非 JSON 事件行被静默丢弃且未计数，报告事件总数失真

**位置**
- `scripts/ticket13_session_capture.py:108` — docstring 明写「坏行跳过**但计数**，便于如实披露」
- `scripts/ticket13_session_capture.py:121-124` — 实际实现 `except json.JSONDecodeError: continue`，**没有任何计数器**
- `docs/runtime-acceptance/ticket-13-development.md:73` — 「合计 **1161** 个事件，8 种类型」

**事实**
5 份原始日志的物理非空行合计 **1168** 行，脚本只统计到 **1161** 个事件，差 7 行。逐文件：

| 文件 | 物理行 | 解析成功 | 被丢弃 |
| --- | --- | --- | --- |
| `raw-01.jsonl` | 134 | 134 | 0 |
| `raw-02.jsonl` | 73 | 71 | 2 |
| `raw-03-resume.jsonl` | 6 | 5 | 1 |
| `run-04/raw-04.jsonl` | 260 | 258 | 2 |
| `run-05/raw-05.jsonl` | 695 | 693 | 2 |

被丢弃的 7 行全部是 `[claude-code:unrecognized_model] {...}` 诊断行，其中 3 行内容为：

```
raw-02.jsonl:63  [claude-code:unrecognized_model] {"model":"Rhy-deepseek-v4.1-flash","query_source":"auto_mode"}
run-04/raw-04.jsonl:94  [claude-code:unrecognized_model] {"model":"Rhy-deepseek-v4.1-flash","query_source":"auto_mode"}
run-05/raw-05.jsonl:45  [claude-code:unrecognized_model] {"model":"Rhy-deepseek-v4.1-flash","query_source":"auto_mode"}
```

**为什么是缺陷**
1. 代码与自身 docstring 承诺不符，「如实披露」在实现层没有落地。
2. 报告 §2.1 只写「合计 1161 个事件」，未披露 7 行被丢弃，读者无法从报告得知原始记录并不完整。
3. ADR-0003 明确要求「原始会话导出后检查事件连续性」。丢弃的行恰恰是**模型来源**的关键线索——`Rhy-deepseek-v4.1-flash` 只出现在这些行里（见 D5）。

**复现**
```bash
cd "<dev-worktree>/tmp/ticket-13/rehearsal"
wc -l raw-01.jsonl raw-02.jsonl raw-03-resume.jsonl run-04/raw-04.jsonl run-05/raw-05.jsonl
# 134 73 6 260 695  → 合计 1168
grep -n "unrecognized_model" raw-0*.jsonl run-0*/*.jsonl
```

**最小修复建议**
`load_events` 增加 `bad_lines` 计数器并在 `collect` 中作为一条独立检查项登记（例如「原始事件完整性」：`physical_lines` / `parsed_events` / `dropped_lines` 三值并列）。`raw_files[]` 增加 `physical_lines` 与 `dropped_lines` 字段。报告 §2.1 改为「1168 物理行，其中 7 行客户端诊断行非 JSON，已单独列出」。不需要把诊断行强行塞进事件流。

---

### D2（严重）「失败后重试」跨会话误算，`retries=7` 失真

**位置**
- `scripts/ticket13_session_capture.py:244-252` — `call_statistics` 的 `failed_so_far` 集合在整批 `uses` 上单调累积，**不按会话边界重置**
- `scripts/ticket13_session_capture.py:642,651,655` — 5 份日志先 `combined.extend()` 合并，再整体统计
- `docs/runtime-acceptance/ticket-13-development.md:139` — 「failed=6 retries=7」
- `docs/runtime-acceptance/ticket-13-development.md:144` — 「**每一类失败都有后续重试**」

**事实**
逐会话独立统计的真实重试合计为 **4** 次，合并统计报 **7** 次：

| 会话 | 独立重试数 | 明细 |
| --- | --- | --- |
| `raw-01.jsonl` | 0 | 权限拒绝后无后续同工具调用 |
| `raw-02.jsonl` | 0 | 本会话无失败 |
| `raw-03-resume.jsonl` | 0 | 无工具调用 |
| `run-04/raw-04.jsonl` | 1 | `validate_hdevelop` |
| `run-05/raw-05.jsonl` | 3 | `validate_hdevelop` ×2、`Bash` ×1 |
| **合计** | **4** | 合并统计报 7 |

多出的 3 次全部是跨会话污染：

1. `raw-02.jsonl#62`、`raw-02.jsonl#70` 两次 `mcp__halcon__get_operator` 被计为「重试」，但 `get_operator` 的失败发生在 `raw-01.jsonl#62`（另一个会话、另一个 `session_id` `b344973d-…`）；`raw-02` 内 `get_operator` 从未失败。
2. `run-05/raw-05.jsonl#44` 的 `validate_hdevelop` 被计为「重试」，但它的「前置失败」是 `run-04/raw-04.jsonl#95/#156`（另一个会话、另一个 `session_id` `32375af0-…`）；`run-05` 的首个 `validate_hdevelop` 调用之前本会话并无该工具失败。

**为什么是缺陷**
这 3 次「重试」是虚假的，报告 §3.2 由此得出「**每一类失败都有后续重试**」的结论不成立——`raw-01.jsonl#62` 的 `protocol_error`（权限拒绝）在本会话内没有任何后续同工具调用，该会话直接以 `result` 结束。该结论正是 AC2「失败/修复/成功轮次」与 AC5「调用分类统计」的核心交付物。

**复现**
```bash
python - <<'EOF'
import importlib.util
from pathlib import Path
spec=importlib.util.spec_from_file_location("t13","scripts/ticket13_session_capture.py")
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
b=Path("<dev-worktree>/tmp/ticket-13/rehearsal")
fs=["raw-01.jsonl","raw-02.jsonl","raw-03-resume.jsonl","run-04/raw-04.jsonl","run-05/raw-05.jsonl"]
merged=[]
for f in fs: merged+=m.load_events(b/f,f)
u,r=m.collect_tool_calls(merged)
print("合并:",len(m.call_statistics(u,r)["retry_calls_after_failure"]))   # 7
tot=0
for f in fs:
    uu,rr=m.collect_tool_calls(m.load_events(b/f,f))
    n=len(m.call_statistics(uu,rr)["retry_calls_after_failure"]); tot+=n
    print(f,n)
print("逐会话合计:",tot)   # 4
EOF
```

**最小修复建议**
在 `call_statistics` 里按 `use["source"].split("#")[0]` 分组，每组独立跑一次 `failed_so_far` 累积，再把结果合并；或给 `collect_tool_calls` 的每条记录带上 `session` 标识并在累积前判断会话切换即重置。同时把报告 §3.2 的 `retries=7` 改成 4，并删掉或改写「每一类失败都有后续重试」——`invalid_argument`（`run-05#46/#54`）在修复前同样没有同工具成功重试，真实链路是 `Bash` 换路径后才成功。

---

### D3（严重）环境等待时间漏计，`untimed=0` 为假，有效开发时间高估

**位置**
- `scripts/ticket13_session_capture.py:846-867` — 只在「失败回执 → 之后第一条 `tool_use`」之间累加；若之后**没有** `tool_use`，该失败既不进 `timed_pairs` 也不进 `untimed_failures`
- `docs/runtime-acceptance/ticket-13-development.md:246` — 「`timed_pairs=2 untimed=0`」
- `docs/runtime-acceptance/ticket-13-development.md:247` — 检查项标 PASS

**事实**
环境类失败回执（`_ENV_WAIT_CODES`）共 **4** 个，只有 2 个计入 `timed_pairs`，另 2 个被静默丢弃：

| 失败回执 | 错误码 | 之后是否有 tool_use | 计入 |
| --- | --- | --- | --- |
| `raw-01.jsonl#62` | `protocol_error` | 无（到 `result` 结束） | 丢弃 |
| `run-04/raw-04.jsonl#95` | `runtime_disabled` | 有（`#155`，10437 ms） | timed |
| `run-04/raw-04.jsonl#156` | `runtime_disabled` | 无（到 `result` 结束） | 丢弃 |
| `run-05/raw-05.jsonl#191` | `protocol_error` | 有（`#369`，6779 ms） | timed |

被丢弃的两条各自到最近一条带时间戳事件（`raw-01#132`、`run-04#258`）的上界差分别为 **10530 ms** 与 **10777 ms**，合计约 **21.3 s** 未进入 `env_or_approval_wait_ms`（当前仅 17216 ms）。因此 `active_development_ms = 245468` 被高估，`untimed=0` 与事实相反。

**为什么是缺陷**
AC6 要求「有效开发/环境/授权等待分离计时」。当前实现把「失败后直接结束会话」这一整类环境等待全部算进有效开发时间，且检查项仍标 PASS。这正是报告 §7.2 自称「上界估算」的相反方向——实际是下界，误差单边偏向「有效开发被高估」。

**复现**
```bash
python - <<'EOF'
import importlib.util, datetime
from pathlib import Path
spec=importlib.util.spec_from_file_location("t13","scripts/ticket13_session_capture.py")
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
b=Path("<dev-worktree>/tmp/ticket-13/rehearsal")
ev=[]
for f in ["raw-01.jsonl","raw-02.jsonl","raw-03-resume.jsonl","run-04/raw-04.jsonl","run-05/raw-05.jsonl"]:
    ev+=m.load_events(b/f,f)
u,r=m.collect_tool_calls(ev)
envfails=[(x["source"],x["error_code"]) for x in r if x["is_error"] and x["error_code"] in m._ENV_WAIT_CODES]
t=m.timing_split(ev,u,r)
print("环境类失败:",len(envfails),envfails)
print("timed_pairs=",t["timed_failure_pairs"],"untimed=",t["untimed_failures"],
      "→ 未归因=",len(envfails)-t["timed_failure_pairs"])
EOF
# 环境类失败: 4
# timed_pairs= 2 untimed= 0 → 未归因= 2
```

**最小修复建议**
在 `timing_split` 中，当失败回执之后找不到 `tool_use` 时，退化为「失败回执 → 该会话 `result` 事件」的时间差，仍计入 `env_wait_ms` 并标记为 `terminal_failure_pairs`（会话终结型等待）；若连 `result` 时间戳都没有，才计入 `untimed_failures`。检查项 status 改为在 `untimed_failures > 0` 时返回 UNVERIFIED 而非 PASS。报告 §7.2 相应更新 `timed_pairs/terminal_pairs/untimed` 三个数。

---

### D4（中）重启检查点 13 个必填字段只填了 7 个，会话标识缺失

**位置**
- `docs/runtime-acceptance/ticket-13-orca-linkage.json:459-461` — `restart_checkpoint.fields_required` 列了 13 个字段名
- `docs/runtime-acceptance/ticket-13-orca-linkage.json` 的 `resolved` 段 — 实际只有 7 个字段有值
- `docs/runtime-acceptance/ticket-13-development.md:97-100` — 报告只列出字段**名字**，未说明哪些有值

**事实**
`resolved` 已填：`run_id`、`task_id`、`dispatch_id`、`terminal_handle`、`terminal_incarnation_id`、`worktree_path`、`branch`。
**未填**：`head_sha`、`claude_session_id`、`last_raw_event_line`、`active_seconds`、`env_wait_seconds`、`approval_wait_seconds`。

其中 `claude_session_id` 是 ADR-0003 第 18 行明确要求的「保存对应 Run、Task、Dispatch、终端**及会话标识**」。该值客观存在且可核验：

```bash
ls ~/.claude/projects/D--Halcon-MCP-tmp-parallel-worktrees-Halcon-MCP-halcon-issue13-session-capture/
# 839e50eb-644c-4965-b326-d81253fbb70b.jsonl   ← Developer worker 终端会话
```

但 `grep -rn "839e50eb" docs/` 在 #13 全部证据中**零命中**。

**为什么是缺陷**
AC1 要求「准备 Run/Task/Dispatch/终端/**会话标识关联**与中断恢复检查点」。当前交付的是一份「字段清单」，而非「已采集的检查点」。报告措辞「检查点字段清单」容易让协调者误以为字段已采集。`head_sha` 缺失尤其影响中断恢复——恢复时必须核对 HEAD 是否漂移。

**复现**
```bash
python -c "
import json;d=json.load(open('docs/runtime-acceptance/ticket-13-orca-linkage.json',encoding='utf-8'))
req=d['restart_checkpoint']['fields_required']
print('缺失:',[f for f in req if f not in d['resolved']])"
# 缺失: ['head_sha','claude_session_id','last_raw_event_line','active_seconds','env_wait_seconds','approval_wait_seconds']
grep -rn "839e50eb" docs/ || echo "会话标识未进入任何 #13 证据"
```

**最小修复建议**
`build_orca_linkage` 增加 `checkpoint_values` 段，填入 `head_sha`（`git rev-parse HEAD`）、`claude_session_id`（worker 终端会话 ID）、`last_raw_event_line`、以及来自 `timing_split` 的 `active_seconds`/`env_wait_seconds`/`approval_wait_seconds`。对确实取不到的字段显式写 `null` 并在报告注明来源缺口，避免「有名无值」。报告 §2.3 表格补一列「已采集/待采集」。

---

### D5（中）模型来源漏记 `Rhy-deepseek-v4.1-flash`

**位置**
- `docs/runtime-acceptance/ticket-13-development.md:181-189` — §5 模型表格
- `docs/runtime-acceptance/ticket-13-development.md:191-196` — 「来源缺口」披露段只提到 `HUB-deepseek-v4.1-flash` 一个不一致项

**事实**
演练中客户端实际打印过**两个**未被识别的模型标识：

```
[claude-code:unrecognized_model] {"model":"HUB-deepseek-v4.1-flash","query_source":"sdk"}        × 4（每会话启动 1 次）
[claude-code:unrecognized_model] {"model":"Rhy-deepseek-v4.1-flash","query_source":"auto_mode"}  × 3（raw-02#63 / run-04#94 / run-05#45）
```

`Rhy-deepseek-v4.1-flash` 在 `docs/` 与 `scripts/` 中零命中，报告完全未提及。

**为什么是缺陷**
AC3 要求「记录可核验客户端版本、**实际模型信息**、启动配置与来源；缺项按证据准确披露」。`auto_mode` 路径使用了一个不同的模型标识，这直接影响「正式开发前必须由用户确认最终归档的模型标识口径」这一结论的完整性——存在第三个候选标识，且它只在 auto 权限模式下出现。而 `raw-01`（`dontAsk` 模式）没有该行，`raw-02/04/05`（`auto` 模式）才有，这一模式相关性本身也是需要披露的事实。

**复现**
```bash
cd "<dev-worktree>/tmp/ticket-13/rehearsal"
grep -n "unrecognized_model" raw-0*.jsonl run-0*/*.jsonl
```

**最小修复建议**
`extract_provenance` 增加 `unrecognized_models[]` 字段（值 + `query_source` + 来源行），报告 §5 表格增一行「客户端未识别模型标识」并列 `HUB-` 与 `Rhy-` 两个，披露其与 `permissionMode` 的对应关系。

---

### D6（提示级）分享副本脱敏未覆盖本地路径与用户名

**位置**
- `scripts/ticket13_session_capture.py:75-92` — 4 条脱敏规则只匹配凭据形状
- `docs/runtime-acceptance/ticket-13-transcript.md:49` — `C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe`
- `docs/runtime-acceptance/ticket-13-development.md` §9.2 第 11 项 — 「分享副本脱敏 PASS / 替换 0 处」

**事实**
凭据类扫描确实干净：对 5 份原始日志做 `sk-[A-Za-z0-9_-]{8,}` / `ANTHROPIC_AUTH_TOKEN` / `api_key` / `Bearer …` 扫描，**零命中**；`selfcheck` 的正反向用例均通过。这一项的正向结论成立。

但可读会话里保留了本机绝对路径与用户名 `asus`。ADR-0003 第 77 行要求「分享副本另行审阅与脱敏」。当前检查项只验证「凭据形状」，未记录「路径/用户名是否需脱敏」的审阅结论。

**最小修复建议**
不必自动替换路径（会破坏可定位性），但应在报告 §9.2 第 11 项后补一句明确的审阅结论：「分享前需由用户确认 `C:\Users\<user>\…` 路径是否保留」，或增加一条 `redaction.review_notes` 字段记录该裁决。属提示级，可与 D1 一并处理。

---

### D7（提示级）事件类型表少列 `system/permission_denied`

**位置** `docs/runtime-acceptance/ticket-13-development.md:64-72`

`event_kinds` 实测 8 种（含 `system/permission_denied: 1`、`result/success: 5`），§2.1 表格解释了 7 类，漏 `system/permission_denied`。该事件恰好是 `raw-01` 权限拒绝路径的关键证据。补一行即可。

---

## 未发现问题、且已独立核实的部分

| 核验点 | 结论 | 依据 |
| --- | --- | --- |
| 产物 SHA-256 清单真实性 | 通过 | 5 份原始日志 + transcript + initial-prompt 共 7 项指纹全部复算一致 |
| 可读会话可复现性 | 通过 | 复现 transcript 与入库版本逐字节相同；回指格式 `<文件>#<行号>` 可定位 |
| `tool_use` ↔ `tool_result` 配对 | 通过 | 15 : 15，`missing=0 orphan=0 duplicated=0`（逐文件独立核验同样成立） |
| 业务层失败识别 | 通过 | `ok=false` + `error.code` 生效，`runtime_disabled` 2 次正确识别为失败 |
| 初始提示词中性 | 通过 | 正文 629 字符，11 个线索词零命中；SHA-256 与 evidence 一致 |
| 起始材料隔离 | 通过 | `git ls-files` 无 `.hdev`；`halcon test/` 仅图片；Golden 仅有假 SHA 契约探针 |
| 起始材料可读风险披露 | 通过 | 报告 §6 已如实指出 `M12-e2e-log.txt` 明写「16 枚 / DynOffset=7」，需 #14 前裁决 |
| Orca 关联 | 通过 | Run/Task/Dispatch/终端/incarnation 与 `dispatch-show` 实测一致 |
| 无算法内容 | 通过 | 全材料无硬币算法、无 Golden 真值；`scripts/check.sh` 未引用 ticket13（无回归面） |
| 静态检查 | 通过 | `ruff check` 与 `ruff format --check` 均通过 |
| 自检子命令 | 通过 | `selfcheck` 2/2 PASS，覆盖脱敏正反向与 `ok=false` 识别 |

## 审查边界与限制

- 原始事件 `tmp/ticket-13/rehearsal/` 受 `.gitignore` 约束不入库。本次审查直接读取 Developer 工作树中的原始日志（只读），未复制、未修改。若该目录被清理，本报告 D1/D2/D3 的复现命令需先按报告 §12 重放演练。
- 未重新执行 `claude -p` 演练。重新执行会产生新会话与新费用，且无法还原当时的事件时间戳，对本报告结论无增益。
- 未修改任何开发脚本或已有证据文件。所有修复建议交由协调者派回 Developer 执行。
- 未启动 #14，未 merge、未 push、未关闭 issue。

## 建议的处理顺序

1. **D1 + D2 + D3** 必须修（同一脚本 `collect` 路径，可一次改完并重跑 `collect` 重新生成 evidence/transcript）。
2. **D4 + D5** 应修（`orca-link` 与 `extract_provenance`，补值 + 补字段）。
3. **D6 + D7** 提示级，可随上述一并处理。
4. 修复后需重新生成 `ticket-13-capture-evidence.json`、`ticket-13-orca-linkage.json`、`ticket-13-transcript.md`，并对新 HEAD 再做一次独立审查。
