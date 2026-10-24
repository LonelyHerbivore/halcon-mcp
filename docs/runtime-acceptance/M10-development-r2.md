# M10 / M10.1 修复报告（r2）：预算字节口径与裁剪后分页元数据

- 阶段：M10（统一对象检查）+ M10.1（Region×Image 关联统计），P0
- 被修复提交：`eb5daeb`（`M10: 统一对象检查与 Region×Image 灰度统计`）
- 依据：`docs/runtime-acceptance/M10-acceptance.md` §5.1（P1）/ §5.2（P1）/ §5.3（P2）
- 日期：2026-10-24
- 环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 / HALCON **24.11.1.0**
  （`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/ `mvtec-halcon==24111.0.0`
- 角色声明：本文由实现方（Worker）撰写，是修复自测报告，**不是**独立验收结论。
  `docs/runtime-acceptance/M10-acceptance.md` 由验收方保留，本次未改动。
- 证据目录：`tmp/m10-fix-logs/`（`tmp/` 已被 `.gitignore` 忽略，不入库）

---

## 1. 验收方判定与本次修复的对应关系

| 验收项 | 原判定 | 根因 | 修复后状态 |
|---|---|---|---|
| **T10-3** `max_bytes` 按字符数计 | FAIL | `payload_bytes()` 只 `len(json.dumps(...))`，未含 `indent=2` 缩进与 UTF-8 多字节 | **已修复**：与 `dumps_tool()` 同一口径 |
| **T10-3** 裁剪后元数据未回写 | FAIL | `fit_budget()` 只改列表，不动 `returned/truncated/next_offset` | **已修复**：统一回写并留痕 |
| **T10-10** 按 `next_offset` 翻页静默丢对象 | FAIL | 同上（首页被裁后 `next_offset` 仍是 `limit`，第二页从 500 开始） | **已修复**：续页覆盖 1000/1000 |
| **§5.3** 嵌套分页容器整块丢弃 | P2 | `_BUDGET_LIST_KEYS` 只认顶层 list；`pixels/points/contours/tuple.items` 是 dict | **已修复**：可裁到分页内并回写嵌套元数据 |
| §5.4 错误字段 `kind`/`code` 不一致 | P2 | 工具层 `_error()` 用 `code`、Worker 用 `kind` | 未在本次范围（见 §6） |
| §5.5–5.7 | P3 | — | 未在本次范围 |

T10-1/2/4/5/6/7/8/9、M9 D1/D2、五工具/七工具兼容性均保持（见 §4 回归证据）。

---

## 2. 改了什么

### 2.1 `src/halcon_mcp/runtime/contract.py`（核心）

**a) 字节口径（P1-1）**

```python
# 之前：数的是「字符数」，且无 indent
return len(json.dumps(payload, ensure_ascii=False, allow_nan=False))
# 现在：与 dumps_tool() 完全相同的文本，数其 UTF-8 字节
return len(dumps(payload).encode("utf-8"))
```

`dumps()` 被上移到 `payload_bytes()` 之前（函数体不变），这样预算判定与线上
输出是**同一段序列化逻辑**，不存在两套口径漂移。

**b) 分页元数据回写（P1-2）**

新增/重写了这些内部函数：

| 函数 | 作用 |
|---|---|
| `_page_items(value)` | 取出容器里的数据列表（顶层 `list` 或嵌套 `{items: [...]}`） |
| `_page_total(container, key)` | 容器总项数（`count` / `requested` / `region_count` / `length`） |
| `_explicit_indices(data)` | 识别「显式 `object_indices`」请求（不是按 offset 翻页） |
| `_rewrite_top_level_page(data, key, kept)` | 回写 `returned/truncated/next_offset/object_indices` |
| `_rewrite_nested_page(container, key, kept)` | 回写嵌套容器的同类元数据 |
| `_apply_page_trim(...)` | 应用「保留前 N 项」，同时更新元数据 |
| `_trim_page_to_fit(..., budget)` | 二分查找最大可行前缀（按组裁剪） |

要点：

- **裁剪粒度按组**：`region_stats` 的 `items` 是「对象 × 通道」的扁平列表，
  二分时以 `group = len(channels)` 为步长，保证一个对象的所有通道同进同出。
- **测量时含裁剪说明本身**：每次二分试探前先把 `budget.trimmed_pages[key]`
  写进去，再用 `payload_bytes` 判定——否则会出现「裁到刚好，加完说明又超预算」。
- **`next_offset` 口径**：统计模式按**对象**计（`offset + kept // group`），
  对象模式 / Tuple / pixels 按条计；`truncated` 与 `next_offset` 始终保持
  「`next_offset is None` ⇔ `truncated is False`」。
- **显式 `object_indices`**：不是 offset 分页，被裁剪时 `next_offset=null` +
  `truncated=true`，由 `budget.trimmed_pages` 说明少了多少，避免给调用方一个
  会跳数据的假游标。
- **summary 模式的 Tuple**：保持原有语义（首段采样、不按 offset 翻页），
  只把 `truncated` 置真，不改写它的 `next_offset`。

**c) 嵌套容器（P2）**

`_BUDGET_LIST_KEYS` → `_BUDGET_PAGE_KEYS`，判定条件从 `isinstance(..., list)`
改为 `_page_items(...)`，因此 `pixels` / `points` / `contours` / `tuple.items`
都能被裁到分页内，而不是整块进 `dropped_for_budget`。裁剪后回写：
`pixels.returned/truncated/next_offset`、`points.returned/truncated/next_offset`、
`tuple.items.returned/truncated/next_offset`。

无总数的点集（`points` / `contours`）被裁剪时按「还有后续」处理
（`truncated=true` + `next_offset=offset+kept`）——宁可多翻一页空页，
也不静默丢点。

**d) 预算不可满足时的退化**

当 `max_bytes` 连一条记录都放不下（小于固定协议外壳）时，原实现会发出
**超预算的骨架**。现在逐级退化：

1. 分页骨架 + `dropped_for_budget` + 完整 `budget`；
2. 骨架 + 极简 `budget`；
3. 只有骨架；
4. `{"ok": ..., "budget": {..., "budget_impossible": true}}`；
5. `{"ok": ...}` → `{}`。

输出**始终**不超 `max_bytes`（这是硬约束）；第 4 步会显式标
`budget_impossible`，第 5 步说明 `max_bytes` 小到不可用。文档
`docs/runtime-mcp-interface.md` §2.4-C 已写明建议 `max_bytes >= 8192`。

新增 `budget.trimmed_pages` 与 `budget.cannot_fit_single_item` 两个留痕字段。

### 2.2 `src/halcon_mcp/runtime/inspector.py`

`region_statistics()` 的 `items` 由「通道外层、对象内层」改为
**「对象外层、通道内层」**。

原因：裁剪是按前缀做的，若通道在外层，`items` 前缀 = 「channel 1 的全部对象」，
`object_indices` 却按对象计——两者对不上，续页必然错位。改成对象外层后，
`items[:k*group]` 恰好对应 `object_indices[:k]`，元数据与数据天然同构。

**行为差异（只影响多通道）**：`channel="all"` 时 `items` 的排列顺序变化；
`(region_index, channel)` 键集合与数值不变。现有断言（T10-7 用 dict 按 channel
取值）不受影响，已实测通过。

### 2.3 测试与脚本

| 文件 | 改动 |
|---|---|
| `tests/test_runtime_inspector.py` | +7 用例：字节口径、CJK 不超预算、统计元数据回写、连续翻页覆盖、多通道按对象分组、嵌套 pixels 裁剪、预算不可满足退化 |
| `tests/test_runtime_halcon.py` | T10-10 分页断言从「两页各 500」改为「首页被裁 + 按 `next_offset` 续页覆盖 1000/1000」，并断言每页 `payload_bytes <= 默认预算` |
| `scripts/e2e_m10_inspector.py` | T10-3 增 3 步（线上字节、元数据自洽、续页覆盖 1000/1000）；T10-10 增 2 步（元数据自洽、独立翻页覆盖 1000/1000） |
| `tmp/m10-fix-logs/probe_budget_fix.py` | 独立真实 HALCON 探针（15 项断言），不依赖产品单测 |

### 2.4 未改动

`docs/runtime-acceptance/M10-acceptance.md`（由验收方保留）、HALCON 安装、
`halcon test/` 原始资料（SHA-256 前后一致）、系统环境/ACL、Setup、
`pyproject.toml`、`uv.lock`、知识 MCP 的七工具。

---

## 3. 关键实测（HALCON 24.11.1.0）

### 3.1 修复前后对照（同一 1000 Region 场景）

| 场景 | 修复前（验收 §5.1/§5.2 实测） | 修复后（本次实测） |
|---|---|---|
| 统计 `max_bytes=32768` | 42 项 / 线上 44454 B（1.38×） | **37 项 / 线上 32042 B（≤32768）** |
| 对象 `max_bytes=32768` | 208 项 / 线上 57236 B（1.75×） | **116 项 / 线上 32724 B（≤32768）** |
| 默认 131072 统计 | 206 项 / 线上 173027 B | **376 项 / 线上 130879 B（≤131072）** |
| 统计裁剪后 `returned` | 1000（实际 42） | **37（= `len(items)`）** |
| 统计裁剪后 `next_offset` | `null` | **37** |
| 统计裁剪后 `object_indices` | 1000 个 | **37 个，与 `items` 一一对应** |
| 按 `next_offset` 翻页（limit=500） | 取回 421/900（缺 579） | **取回 1000/1000（3 页）** |
| `max_bytes=8192` 翻页 | — | **63 页取回 1000/1000** |
| 800 点 `pixels`，`max_bytes=8192` | 整块消失 | **59 项 + `next_offset=59`，续页覆盖 800/800** |

### 3.2 端到端（`scripts/e2e_m10_inspector.py`）

```
PASS 45 / FAIL 0 / SKIP 0
```

其中新增/加强的 5 步：

- `T10-3 线上 UTF-8 字节数（ensure_ascii=False + indent=2）不超 max_bytes` — wire=32724
- `T10-3 裁剪后分页元数据自洽（returned/truncated/next_offset）` — returned=116 next=116
- `T10-3 按 next_offset 续页覆盖 1000/1000 个对象，无重复无丢失`
- `T10-10 裁剪后 returned/truncated/next_offset/object_indices 与实际 items 一致` — returned=37
- `T10-10 按 next_offset 连续翻页覆盖 1000/1000 个 Region（max_bytes=32768）` — pages=12

原有 T10-1/2/4/5/6/7/8/9 与 D1/D2 全部仍 PASS。

### 3.3 独立探针（`tmp/m10-fix-logs/probe_budget_fix.py`）

```
PASS 15 / FAIL 0
```

覆盖：两个模式的线上字节、默认预算、元数据一致性、三种预算
（默认 / 32768 / 8192）下的连续翻页覆盖、多通道分组、pixels 嵌套裁剪与续页、
纯中文说明文本的字节口径。

---

## 4. 回归证据（`tmp/m10-fix-logs/`）

| 检查 | 命令 | 结果 |
|---|---|---|
| 全量单测（无绑定） | `.venv/Scripts/python.exe -m pytest -q` | **530 passed, 4 skipped** |
| 全量单测（带绑定） | `PYTHONPATH=.venv-runtime/Lib/site-packages .venv/Scripts/python.exe -m pytest -q` | **556 passed** |
| ruff | `.venv/Scripts/ruff.exe check src tests scripts packaging` | All checks passed |
| mypy | `.venv/Scripts/mypy.exe` | Success: no issues found in 35 source files |
| 工程门禁 | `bash scripts/check.sh` | **ALL CHECKS PASSED** |
| M10 E2E | `.venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py` | **PASS 45 / FAIL 0 / SKIP 0** |
| M9 E2E 回归 | `.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py` | **PASS 20 / FAIL 0 / SKIP 0** |
| 预算独立探针 | `.venv-runtime/Scripts/python.exe tmp/m10-fix-logs/probe_budget_fix.py` | **PASS 15 / FAIL 0** |
| 源资料只读 | `sha256sum "halcon test/detect_coins.hdev" "halcon test/test img.png"` | 与修复前一致（`0176a170…` / `e18532cf…`） |
| 五工具 / 七工具 | M9 E2E T9-4a + check.sh | Runtime MCP 五工具、知识 MCP 七工具均在 |

日志文件：`pytest-nobind.txt`、`pytest-withbind.txt`、`ruff.txt`、`mypy.txt`、
`check-sh.txt`、`e2e-log.txt`、`e2e-evidence.json`、`m9-regress-log.txt`、
`probe-budget-fix-log.txt`、`probe_budget_fix.json`，以及探针脚本
`probe_budget_fix.py`。

---

## 5. 契约变更（对调用方可见）

新增字段（只增不改，向后兼容）：

| 字段 | 出现条件 | 含义 |
|---|---|---|
| `budget.trimmed_pages[key].returned` | 该容器被裁剪 | 本页实际保留项数 |
| `budget.trimmed_pages[key].available_in_page` | 该容器被裁剪 | 本页裁剪前原有项数 |
| `budget.cannot_fit_single_item` | 单条都放不进预算 | 需要提高 `max_bytes` 的容器名 |
| `budget.oversized` | 退化为骨架 | 已丢弃大量字段（原有字段，语义收紧） |

语义收紧（**可能有调用方依赖旧值**）：

1. `payload_bytes` 现在是 UTF-8 字节数（不是字符数）——若外部代码复用它，
   数值会变大，这是修复目标本身。
2. 多通道 `channel="all"` 的 `items` 排列改为「对象外层、通道内层」。
3. 裁剪后的 `returned/truncated/next_offset/object_indices` 与 `items` 严格一致
   （此前是裁剪前的值）。
4. 预算极小时（< 固定外壳）响应会退化为骨架甚至 `{}`，不再发超预算内容。

`docs/runtime-mcp-interface.md` §2.4-C 已补完整说明。

---

## 6. 未处理（明确留给后续）

- **§5.4（P2）错误字段 `kind` / `code` 混用**：不在本次任务范围（任务只要求
  修两个 P1，可一并修 P2 嵌套分页）。它是行为/契约变更，需要单独的兼容决策
  （Agent 已经在用 `error.kind` 判分支），因此本次只记录不改。
- **§5.5（P3）`valid_pixel_count` 位置**：`metrics.valid_pixel_count` 在非空 Region
  下缺失。属可用性一致性问题，非阻塞。
- **§5.6（P3）时间预算跳过标注粒度**、**§5.7（P3）未声明 `capture` 也占 LRU 槽位**：
  未在本轮处理。
- **§5.8（P3）CLI `--help` 在 cp950 控制台崩溃**：环境问题（非 M10 引入），
  本次测试统一用 `PYTHONIOENCODING=utf-8` 规避。

---

## 7. 文件清单

改动：

- `src/halcon_mcp/runtime/contract.py`（`payload_bytes` / `dumps` / 预算裁剪与元数据回写）
- `src/halcon_mcp/runtime/inspector.py`（多通道按对象分组）
- `tests/test_runtime_inspector.py`（+7 用例）
- `tests/test_runtime_halcon.py`（T10-10 分页断言改为按 `next_offset` 续页）
- `scripts/e2e_m10_inspector.py`（T10-3 / T10-10 增加预算与续页断言）
- `docs/runtime-mcp-interface.md`（§2.4-C 字节预算口径与字段说明）
- `CHANGELOG.md`（M10 修复条目与本机验证）

证据（`tmp/`，不入库）：`tmp/m10-fix-logs/`。
