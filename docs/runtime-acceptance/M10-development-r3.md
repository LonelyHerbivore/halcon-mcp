# M10 / M10.1 修复报告（r3）：点集续页游标与 `max_bytes` 下界

- 阶段：M10（统一对象检查）+ M10.1（Region×Image 关联统计），P0
- 被修复提交：`2305fcf`（`M10 修复 r2: max_bytes 按线上字节计 + 裁剪后回写分页元数据`）
- 依据：`docs/runtime-acceptance/M10-acceptance-r2.md` §6.1（P2，阻塞）、§6.2（P3）；
  §8 放行结论；`docs/runtime-mcp-interface.md` §2.4-C
- 日期：2026-10-24
- 环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 / HALCON **24.11.1.0**
  （`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/ `mvtec-halcon==24111.0.0`
- 角色声明：本文由实现方（Worker A）撰写，是修复自测报告，**不是**独立验收结论。
  `docs/runtime-acceptance/M10-acceptance-r2.md` 未做任何修改。
- 证据目录：`tmp/m10-r3/`（`tmp/` 已被 `.gitignore` 忽略，不入库）

---

## 0. 结论摘要

| r2 复验缺陷 | 判定 | r3 处理 | 独立证据 |
|---|---|---|---|
| §6.1 `points` / `contours` 的 `next_offset` 不可达（静默丢点） | **P2 阻塞** | **已修复**：点偏移与对象分页偏移解耦（新增 `point_offset`） | 单对象 40000 点 604 页覆盖 40000/40000；100 对象覆盖 100/100；XLD 400 点 7 页与一次性取全逐点一致 |
| §6.2 `max_bytes < 16` 仍越界（8/1 B 返回 16 B） | **P3** | **已修复**：新增 `MIN_INSPECT_BYTES = 128`，低于下界按 `invalid_request` 拒绝 | 1/8/16/17/64/127 全部 `ok=false` + `error.code=invalid_request`；128 B 起线上字节 ≤ 预算 |
| 既有 P1（T10-3 字节口径 + 元数据；T10-10 不丢对象） | 已 PASS | **保持**，无回归 | M10 E2E **51 PASS / 0 FAIL**；542 档预算细扫 0 越界 |
| 五工具 / 七工具兼容 | 已 PASS | **保持** | Runtime 恰 5 工具、知识恰 7 工具，stdout 纯 JSON-RPC |

---

## 1. 缺陷根因（逐条对应 r2 复验）

### 1.1 §6.1 点集游标不可达

`inspector.inspect_objects()` 在**未显式给 `object_indices`** 时按对象分页：

```python
indices = _page_indices(total, offset, limit)      # offset = 对象偏移
_inspect_region(..., offset=offset)                # 同一个 offset 又被当成点偏移
```

而 r2 在 `contract._rewrite_nested_page()` 里给嵌套容器回写
`next_offset = offset + kept`，其中 `kept` 是**点数**。于是：

- 单对象（`total=1`）：`next_offset=68` → 下次 `offset=68` 让
  `_page_indices(1, 68, 2000)` 返回空 → 点集根本不计算、`points` 键消失，
  顶层 `truncated=false`，调用方以为取完了；
- 多对象：点偏移被当作对象偏移，**整批跳过对象**（r2 实测 object 2..35 丢失）。

### 1.2 §6.2 极小预算越界

`fit_budget()` 的兜底链最后一档是 `{}`（2 B）与 `{"ok": ...}`（16 B）；
`controller.inspect()` 之后又写回 `result["ok"]`，把 `{}` 顶成 `{"ok": true}`
= 16 B。因此 `max_bytes=8/1` 仍发出 16 B，与「输出始终不超预算」的硬承诺冲突。

---

## 2. 改了什么

### 2.1 `src/halcon_mcp/runtime/contract.py`

| 改动 | 说明 |
|---|---|
| 新增 `MIN_INSPECT_BYTES = 128` | 预算下界；低于它连「结论 + `oversized` 标记」都放不下 |
| `InspectRequest.max_bytes` 校验 | 由 `1..MAX` 改为 `MIN_INSPECT_BYTES..MAX`，越界抛 `ContractError(kind=invalid_request)` |
| `InspectRequest.point_offset` | 新字段（默认 0），校验 `>= 0`，随 `as_job()` 下发 Worker |
| `fit_budget()` 入口守卫 | `max_bytes < MIN_INSPECT_BYTES` 直接抛 `ContractError`，防内部调用绕过校验 |
| `_rewrite_nested_page(data, container, key, kept)` | 新增 `data` 参数以识别请求模式；点集回写 `resume` / `resume_note`；未保住任何点时 `next_offset=null` + `resume="unsupported"` |
| 兜底骨架 | 删除裸 `{"ok": ...}` 档；新增 `{"ok", "truncated": true, "returned": 0, "next_offset": null, "budget": {"oversized": true}}`（约 118 B）；若下界被绕过则抛错而不发越界响应 |
| 常量导出 | `MIN_INSPECT_BYTES` / `RESUME_OFFSET` / `RESUME_POINT_OFFSET` / `RESUME_UNSUPPORTED` / `POINT_SET_RESUME_NOTE` / `POINT_SET_TRUNCATED_NOTE` 进 `__all__` |

### 2.2 `src/halcon_mcp/runtime/inspector.py`

- `inspect_objects()`：
  ```python
  points_pageable = bool(explicit)                      # 显式 indices → offset 本就是点偏移
  point_offset = offset if points_pageable else int(job.get("point_offset") or 0)
  ```
- `_inspect_region()` / `_inspect_xld()` 增加 `point_offset` / `points_pageable` 参数，
  点集调用改用 `point_offset`，并调用新增的 `_mark_point_resume()`。
- `_mark_point_resume()`：`truncated` 时写 `resume`（`point_offset` / `offset`）、
  `next_offset = offset + returned`、`resume_note`；`returned == 0` 时
  `resume="unsupported"` 且 `next_offset=None`（不给会让调用方原地打转的游标）。
- 新增 `offset_note`：当 `offset` 超出对象总数且请求了点集指标时，显式说明
  「这是对象分页偏移，点集续页请用 `point_offset`」，不再静默返回空页。

### 2.3 工具层 / MCP schema / CLI

| 层 | 改动 |
|---|---|
| `runtime/tools.py` | `inspect_runtime(..., point_offset=0, ...)`；`max_bytes` 改为**只夹上限**（`None` → 默认值，超出上限 → 上限），下界交给 `InspectRequest` 拒绝，避免「1 B 被悄悄抬成默认值」 |
| `server/runtime_mcp_server.py` | MCP 工具 schema 增加 `point_offset: int = 0` 并透传 |
| `cli/main.py` | `runtime inspect --point-offset N` |
| `runtime/controller.py` | 结果里的 `request` 回显 `point_offset`，便于复现 |

### 2.4 文档与脚本

- `docs/runtime-mcp-interface.md`
  - 输入表补 `point_offset`、`max_bytes` 最小值；
  - 字段表补 `resume` / `resume_note` / `offset_note`；
  - 新增 **§2.4-C1「点集的两个 offset」**：`offset`（对象）/ `point_offset`（点）/
    容器内 `offset`（始终是点偏移）/ 顶层 `next_offset`（对象）四者对照，含两种请求
    模式下该把 `next_offset` 回传给谁；
  - 新增 **§2.4-C2「`max_bytes` 下界」**，并说明拒绝响应本身不受预算约束（约 245 B）。
- `scripts/e2e_m10_inspector.py`：新增 `check_t10_11`（点集续页三场景 + 误用回执）
  与 `check_t10_12`（极小预算拒绝 + 边界值不越界）。
- `CHANGELOG.md`：新增「修复（M10 r2 独立复验 P2）」小节。

---

## 3. 关键设计取舍

### 3.1 为什么选「新增 `point_offset`」而不是「不输出 `next_offset`」

r2 复验给了三条建议：①点集不输出 `next_offset`；②引入独立 `point_offset`；
③文档排除点集。选择 ② 的理由：

- ①会让「点集被裁剪」变成**不可续页**，单对象 40000 点只能靠提高 `max_bytes`
  硬取，与 M10 的「上下文保护 + 可续页」目标冲突；
- ③只是把缺陷写进文档；
- ②能同时满足「不丢数据」与「不误导」，且**向后兼容**：显式 `object_indices`
  的旧用法里 `offset` 本来就是点偏移，行为完全不变（实测 P3 场景 604 页仍可达）。

代价：新增一个请求参数（MCP schema / CLI / 工具层 / Worker 作业各一处透传），
以及 4 个内部常量。已在文档 §2.4-C1 写清四者的关系。

### 3.2 为什么 `MIN_INSPECT_BYTES` 取 128 而不是 16

- 16 / 17 B 只是「一个 JSON 对象」的下限；实测 16–117 B 区间能塞进
  `{"ok": true, "truncated": true, "returned": 0}`（95 B）但**塞不进**
  `budget.oversized` 标记，会退化成「静默的成功」——正是 §6.2 批评的那种误导；
- 128 B 能容纳「结论 + `truncated` + `returned` + `oversized`」完整骨架（实测 118 B），
  也容纳最短结构化错误（100 B）；
- 该区间本来就被文档定义为「不可用于任何实际检查」，改为**显式拒绝**比发出
  越界或误导响应更有价值。

### 3.3 拒绝响应为什么不遵守 `max_bytes`

`max_bytes` 约束的是**结果**。若拒绝响应也必须 ≤ 1 B，调用方拿不到任何可读信息，
只会看到协议层截断——比越界更糟。因此 `invalid_request` 响应约 245 B，
并在文档 §2.4-C2 明示「调用方应视为参数错误并提高 `max_bytes`」。
这与 r2 复验 §6.2 的建议（「在 `InspectRequest.__post_init__` 里拒绝
`max_bytes < N`，返回 `invalid_argument`」）一致，只是把 kind 定为
`invalid_request`（与既有 `ContractError` 默认类别统一，工具层映射为
`error.code`）。

---

## 4. 真实 HALCON 验证证据

### 4.1 点集续页（`tmp/m10-r3/probe_points_cursor.py`）

```
[P1] 单对象点数=40000 唯一=40000 pages=604 resume=point_offset
[PASS] P1 单对象 40000 点按 next_offset 续页覆盖全部
[P2] objects=100 points=1100 pages=36 per=[11]
[PASS] P2 多对象场景续页不跳过任何对象
[P3] objects=1 points=40000 pages=604 resume=offset
[PASS] P3 显式 object_indices 按 offset 续页仍可达
[P4] contours objects=7 pages=48 counts={1: 187, 2: 265, 3: 297, 4: 1441, 5: 215, 6: 245, 7: 289}
[PASS] P4 contours 按 point_offset 续页与一次性取全的结果逐点一致

FAILURES=0
```

P4 的判据是「**逐点序列**与显式 `object_indices` 一次性取全的结果相等」——
XLD 亚像素坐标本身允许重复（闭合轮廓首尾点），因此不能用集合去重来判完整性。

### 4.2 `max_bytes` 边界（`tmp/m10-r3/probe_budget_floor.py`）

```
[PASS] 请求层拒绝 max_bytes=1 — wire=245 kind=invalid_request
[PASS] 请求层拒绝 max_bytes=8 — wire=245 kind=invalid_request
[PASS] 请求层拒绝 max_bytes=16 — wire=245 kind=invalid_request
[PASS] 请求层拒绝 max_bytes=17 — wire=245 kind=invalid_request
[PASS] 请求层拒绝 max_bytes=64 — wire=245 kind=invalid_request
[PASS] 请求层拒绝 max_bytes=127 — wire=245 kind=invalid_request
[PASS] max_bytes=128 线上字节不超预算 — wire=118 oversized=True
[PASS] max_bytes=512 线上字节不超预算 — wire=460 returned=0 oversized=True
[PASS] max_bytes=4096 线上字节不超预算 — wire=3960 returned=4
[PASS] max_bytes=8192 线上字节不超预算 — wire=8030 returned=16
[PASS] max_bytes=32768 线上字节不超预算 — wire=32504 returned=88
FAILURES=0
```

### 4.3 真实 MCP stdio 全链路（`tmp/m10-r3/probe_mcp_wire_r3.py`）

```
[PASS] MCP max_bytes=1/8/16/64/127 显式拒绝（invalid_request） — wire=245
[PASS] MCP max_bytes=128   线上字节 <= 预算 — wire=118  returned=0   oversized=true
[PASS] MCP max_bytes=512   线上字节 <= 预算 — wire=460  returned=0   oversized=true
[PASS] MCP max_bytes=4096  线上字节 <= 预算 — wire=3958 returned=4   next=4
[PASS] MCP max_bytes=8192  线上字节 <= 预算 — wire=8028 returned=16  next=16
[PASS] MCP max_bytes=32768 线上字节 <= 预算 — wire=32501 returned=88 next=88
[PASS] MCP max_bytes=131072 线上字节 <= 预算 — wire=130901 returned=376 next=376
[PASS] MCP points 按 point_offset 全链路续页覆盖 40000 点 — pages=603 collected=40000 unique=40000 resume_ok=true
[PASS] MCP contours 按 point_offset 全链路续页覆盖 400 点 — pages=7 collected=400
[PASS] MCP 误把点偏移传给 offset 时返回 offset_note — wire=2099
[PASS] MCP 对象分页按 next_offset 覆盖 1000/1000 — collected=1000 unique=1000

PASS 15 / FAIL 0
```

### 4.4 复跑 r2 复验方的探针（不改动其脚本）

`tmp/m10-acceptance-r2-logs/probe_budget_sweep.py`（542 档 × 2 模式）：

```
sampled budgets=542 violations=0            # 统计模式
sampled=542 violations=0                    # 对象模式
新冒烟：max_bytes=128 wire=118 over=0；256→118；512→458
        max_bytes=1..100 → wire=245，keys=['error','ok']（结构化拒绝）
```

`tmp/m10-acceptance-r2-logs/probe_nested_points_cursor.py`（r2 的缺陷复现脚本）：
其三个用例仍按**旧口径**（把点集的 `next_offset` 传给顶层 `offset`）编写，因此
`page2` 仍是空页——但现在是**显式**的：响应带 `offset_note`
（「offset=100 是对象分页偏移……续页请传给 point_offset」），且按新口径
（`point_offset`）续页可达（见 §4.1/§4.3）。该脚本本身未修改，作为历史证据保留。

### 4.5 回归门禁

| 检查 | 命令 | 结果 |
|---|---|---|
| M10 E2E（真实 HALCON） | `.venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py` | **PASS 51 / FAIL 0 / SKIP 0**（含新增 T10-11 / T10-12） |
| M9 E2E（真实 HALCON） | `.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py` | **PASS 20 / FAIL 0 / SKIP 0** |
| 全量单测（无绑定） | `.venv/Scripts/python.exe -m pytest -q` | **534 passed, 4 skipped** |
| 全量单测（带绑定） | `PYTHONPATH=.venv-runtime/Lib/site-packages .venv/Scripts/python.exe -m pytest -q` | **560 passed** |
| ruff | `.venv/Scripts/ruff.exe check src tests scripts packaging` | All checks passed |
| mypy | `.venv/Scripts/mypy.exe` | Success: no issues found in 35 source files |
| 工程门禁 | `bash scripts/check.sh` | **ALL CHECKS PASSED** |
| 工具清单 | `tmp/m10-acceptance-r2-logs/probe_tool_list.py` | Runtime **5** / 知识 **7**，stdout 纯 JSON-RPC |
| 源资料只读 | `sha256sum "halcon test/detect_coins.hdev" "halcon test/test img.png"` | 修复前后一致（`0176a170…` / `e18532cf…`） |

> 带绑定全量测试首轮出现一次 `tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`
> 失败（文件刚写入的 mtime 精度与 `min_age_seconds=0` 的既有竞态，M9 开发报告 §7 已记录）；
> 单独重跑与次轮全量均通过，与本轮改动无关。

---

## 5. 契约变化清单（调用方需要知道的）

| 变化 | 影响 | 兼容性 |
|---|---|---|
| 新增输入 `point_offset` | 按对象分页取点集时用它续页 | 新增可选参数，默认 0；旧调用不受影响 |
| `points` / `contours` 容器新增 `resume` / `resume_note` | 说明下次把 `next_offset` 传给哪个参数 | 纯新增字段 |
| 顶层新增 `offset_note` | `offset` 超出对象总数时的显式说明 | 纯新增字段 |
| `max_bytes < 128` → `invalid_request` | 极小预算从「越界返回」改为「明确拒绝」 | **行为变更**，按 r2 §6.2 的建议收紧 |
| 点集容器 `next_offset` 语义 | 现在**总是**点偏移（此前在对象分页模式下是错位的点数） | 显式 `object_indices` 场景行为不变 |

---

## 6. 遗留与边界

| 项 | 状态 | 说明 |
|---|---|---|
| r2 §6.3 `valid_pixel_count` 位置不一致 | **未修**（r3 任务范围外，P3） | 非空 Region 只在顶层、空 Region 也在 `metrics{}`；本轮未触碰 |
| r2 §5.4 错误字段 `kind`/`code` 混用 | **未修**（P2，范围外） | 工具层 `error.code` / Worker `error.kind` 仍分属两层 |
| 极小预算拒绝响应 245 B | **有意为之** | 结果受预算约束，错误说明不受；已在文档 §2.4-C2 明示 |
| 单页多点裁剪后 `points.next_offset` 可达性 | **已验证** | 118 档 × 5 种点数的纯逻辑扫描确认 `next_offset` 恒为 `offset+kept`（点偏移） |
| 多 Worker 并发 / 非 24.11 / 非 Windows / license 失败 | **UNVERIFIED（沿用）** | 与 M8/M9/M10 同口径 |
| 长会话 `budget.trimmed_pages` 跨页状态 | **UNVERIFIED（沿用）** | 每请求重建，结构上无残留 |

---

## 7. 复现命令

```sh
cd "D:/Halcon MCP"

# 点集续页与预算边界（真 HALCON）
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-r3/probe_points_cursor.py
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-r3/probe_budget_floor.py
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-r3/probe_mcp_wire_r3.py

# E2E 与门禁
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py --workdir tmp/m10-r3/e2e
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py
.venv/Scripts/python.exe -m pytest -q
PYTHONPATH=.venv-runtime/Lib/site-packages .venv/Scripts/python.exe -m pytest -q
.venv/Scripts/ruff.exe check src tests scripts packaging
.venv/Scripts/mypy.exe
bash scripts/check.sh
sha256sum "halcon test/detect_coins.hdev" "halcon test/test img.png"
```
