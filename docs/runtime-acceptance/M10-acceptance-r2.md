# M10 / M10.1 修复 r2 独立复验报告（真实 HALCON 24.11.1.0）

- 阶段：M10（统一对象检查）+ M10.1（Region×Image 关联统计），P0
- 被复验提交：`2305fcf`（`M10 修复 r2: max_bytes 按线上字节计 + 裁剪后回写分页元数据`，task_1b8e5d825b69）
- 基线提交：`eb5daeb`（原验收判 FAIL 的提交）
- 依据：`docs/runtime-acceptance/M10-acceptance.md` §5.1（P1）/ §5.2（P1）/ §5.3（P2）、§7 放行结论；
  `docs/agent-runtime-development-plan-v0.2.md` §M10 / §M10.1；`docs/runtime-mcp-interface.md` §2.4-C
- 复验日期：2026-10-24
- 复验人：独立验收 Worker B（`task_db35b70d5c66`，未参与 M10 实现与 r2 修复）
- 证据目录：`tmp/m10-acceptance-r2-logs/`（`tmp/` 已被 `.gitignore` 忽略，不入库）
- 环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 / HALCON **24.11.1.0**
  （`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/ `mvtec-halcon==24111.0.0`
- 红线遵守：**未修改任何产品源码、测试源码、脚本、配置**；只新增本报告与
  `tmp/m10-acceptance-r2-logs/` 下的验收证据；未运行 Setup；未改动 HALCON 安装、
  系统环境、ACL、venv；`git diff --stat` 全程为空（见 §2）。

---

## 0. 结论摘要

| 复验项 | 结论 | 关键独立证据 |
|---|---|---|
| **T10-3 / 原 P1-1** `max_bytes` 按线上 UTF-8 字节计 | **PASS** | 走真实 MCP stdio 量响应文本：32768 → 32042 B、16384 → 16215 B、8192 → 7516 B；542 档预算细扫（8192–131072）× 2 种模式 **0 次越界** |
| **T10-3 / 原 P1-2** 裁剪后 `returned`/`truncated`/`next_offset`/`object_indices` 自洽 | **PASS** | 统计 32768：`returned=37 == len(items)=37 == len(object_indices)=37`，`next_offset=37`；对象 32768：`returned=116 == len(objects)`，`next=116`；`budget.trimmed_pages` 有留痕 |
| **T10-10 / 原 P1** 按 `next_offset` 翻页不丢对象 | **PASS** | 统计模式 131072 / 32768 / 8192 三档均 **1000/1000**（7 / 27 / 167 页）；对象模式 32768 **1000/1000**（9 页）；原验收失败场景（`qa_offset_probe2.py`）复跑已 1000/1000 |
| **原 P2** 嵌套分页容器可裁到分页内（不再整块丢弃） | **PASS** | 800 pixels @8192：`pixels` 未被丢弃，保留 59 项 + `next_offset=59`，14 页覆盖 **800/800** 且顺序一致；`contours`/`points` 也不再进 `dropped_for_budget` |
| **原 P2（续页可达性）** 嵌套容器 `next_offset` 是否可续页 | **FAIL（新问题）** | `points` / `contours` 的 `next_offset` 按**点数**给出，但请求的 `offset` 按**对象索引**解释：单对象 40000 点被裁到 72 项后 `next_offset=72`，按 72 续页 **返回空且 `points` 键消失**（顶层 `truncated=false`，静默丢点）；100 对象场景按点数续页会 **整批跳过对象** |
| `max_bytes` 极小值（< 16 B）硬约束 | **FAIL（新问题，文档已部分披露）** | `max_bytes=1` 实际返回 `{"ok": true}` = **16 B**（越界 15 B）；`fit_budget` 自身在 `max_bytes=1` 返回 `{}` = 2 B 也已越界；`8 B` 同样返回 16 B |
| 多通道 `channel="all"` 裁剪后按对象成组 | **PASS** | 1000 对象 × 3 通道：3000 条记录、1000 个对象，每个对象恒含 `{1,2,3}` 三通道；通道 1 指标与单独 `channel=1` 逐项相等 |
| 显式 `object_indices` 不给假游标 | **PASS** | 16384 → 3 项 / 32768 → 24 项 / 65536 → 65 项，均 `truncated=true, next_offset=null`，`object_indices == items 的 region_index` |
| T10-1/2/4～T10-9、G10、M9 D1/D2 回归 | **PASS** | M10 E2E **45 PASS / 0 FAIL / 0 SKIP**；M9 E2E **20 PASS / 0 FAIL** |
| 工程门禁（pytest / ruff / mypy / check.sh） | **PASS** | 530 passed 4 skipped（无绑定）/ 556 passed（带绑定）；ruff All checks passed；mypy 35 文件无问题；`check.sh` **ALL CHECKS PASSED** |
| 五工具 / 七工具与 stdout 纯度 | **PASS** | Runtime MCP 恰 5 工具、知识 MCP 恰 7 工具，两者 stdout 均为纯 JSON-RPC |
| 原始资料只读 | **PASS** | `detect_coins.hdev` / `test img.png` SHA-256 复验前后一致 |
| 并发 / 非 24.11 / 非 Windows / license 失败 | **SKIP（沿用原验收口径）** | 本轮未重测，见 §7 |

**一句话结论：** 原验收的两个 P1（T10-3 字节口径与分页元数据、T10-10 静默丢对象）已被
`2305fcf` **真实修复并经独立复验通过**，原放行阻塞解除；但 r2 为嵌套容器新增的
`next_offset` 在 `points` / `contours` 上是**不可达游标（会静默丢点）**，属新引入的 P2 缺陷，
建议放行前修掉或改为不输出该字段。详见 §6 与 §8。

---

## 1. 复验方法（独立于开发方自测）

| 手段 | 说明 |
|---|---|
| 源码核对 | `git diff 2305fcf^ 2305fcf` 逐行阅读产品改动；确认改动范围与提交信息一致 |
| 线上字节口径的**最强证据** | 自写 MCP stdio 客户端（`probe_mcp_wire.py`）：真启动 `runtime serve`，取
  `result.content[0].text` 的 **UTF-8 字节数**，不经过任何产品内省函数 |
| 独立字节计算 | 所有工具层探针用本脚本自己的 `json.dumps(..., ensure_ascii=False, indent=2).encode()` 计数，
  与产品的 `payload_bytes` 对齐只作交叉核对 |
| 预算细扫 | 8192–131072 共 **542 档**（步长 37 / 501），统计与对象两种模式各扫一遍 |
| 翻页覆盖 | 从 `offset=0` 起严格按返回的 `next_offset` 续页，独立断言「覆盖集合 == 期望全集、
  无重复、每页不超预算、`next_offset` 必须前进」 |
| 原失败场景复跑 | 直接运行原验收方的 `tmp/m10-qa-logs/qa_offset_probe2.py`，并另写无页数上限版本 |
| 回归门禁 | pytest（两种环境）/ ruff / mypy / `scripts/check.sh` / M10 E2E / M9 E2E / 工具清单 |

**探针自身的两次修正（保证证据可信，一并披露）**：初版探针把 `pixels` / `points` /
`contours` 的 `next_offset` 当作顶层字段读取（实际在嵌套容器内），以及把 `max_bytes` 设得
小于协议外壳（2048）导致 `oversized`，由此产生的 5 个 FAIL 均为**探针错误**，已修正后重跑；
修正后的 3 个 FAIL 经独立二次复现（`probe_nested_points_cursor.py`、`probe_budget_sweep.py`）
确认为产品行为。

---

## 2. 提交 `2305fcf` 核对结果

```
$ git log -1 --format='%H %s'
2305fcf0573bf26c5ef2b1e6d3bb4d3226dbb880 M10 修复 r2: max_bytes 按线上字节计 + 裁剪后回写分页元数据 (task_1b8e5d825b69)

$ git diff --name-only 2305fcf^ 2305fcf
CHANGELOG.md
docs/runtime-acceptance/M10-development-r2.md
docs/runtime-mcp-interface.md
scripts/e2e_m10_inspector.py
src/halcon_mcp/runtime/contract.py
src/halcon_mcp/runtime/inspector.py
tests/test_runtime_halcon.py
tests/test_runtime_inspector.py

$ git diff 2305fcf^ 2305fcf --stat
 8 files changed, 824 insertions(+), 104 deletions(-)
```

**产品源码改动核对（逐行读过，无越界改动）：**

| 文件 | 实际改动 | 核对结论 |
|---|---|---|
| `contract.py` | `dumps()` 上移到 `payload_bytes()` 之前；`payload_bytes` 改 `len(dumps(payload).encode("utf-8"))`；新增 `_page_items` / `_page_total` / `_explicit_indices` / `_rewrite_top_level_page` / `_rewrite_nested_page` / `_apply_page_trim` / `_trim_page_to_fit`；`_BUDGET_LIST_KEYS`→`_BUDGET_PAGE_KEYS`；`fit_budget` 增加 `trimmed_pages` / `cannot_fit_single_item` 与逐级骨架退化 | 与「字节口径 + 元数据回写 + 嵌套分页」三点一致，无无关改写 |
| `inspector.py` | 仅 `region_statistics()` 的 `items` 由「通道外层」改为「对象外层、通道内层」 | 与「按对象分组裁剪」一致；未触碰 `_region_points` / `_xld_points`（这正是 §6.1 缺陷的来源） |

**工作区核对（复验全程）：**

```
$ git status --porcelain
?? docs/agent-runtime-development-plan-v0.2.md      ← 复验前已存在的未跟踪文件
?? docs/agent-runtime-development-plan.md
?? docs/orca-codex-runtime-coordinator-prompt.md
?? docs/runtime-acceptance/M10-acceptance.md
?? docs/runtime-acceptance/M7-acceptance*.md / M8-* / M9-*
?? "halcon test/"
$ git diff --stat
(空 —— 无任何已跟踪文件被修改)
```

**原始资料只读：**

```
$ sha256sum "halcon test/detect_coins.hdev" "halcon test/test img.png"
0176a170654156600113f84526c6b40a2e40ed85ca5259ff7ec0b0501cebfdca *halcon test/detect_coins.hdev
e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506 *halcon test/test img.png
```

与 M10 原验收记录一致（复验前后同值）。

---

## 3. 验收环境与独立采集

```
$ .venv-runtime/Scripts/python.exe -c "import halcon,sys; print(halcon.get_system('version')); print(sys.version)"
['24.11']
3.12.10 (tags/v3.12.10:0cc8128, Apr  8 2025, 12:21:36) [MSC v.1943 64 bit (AMD64)]
halcon.__file__ = D:\Halcon MCP\.venv-runtime\Lib\site-packages\halcon\__init__.py
HALCONROOT     = F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady
HALCONARCH     = x64-win64
```

---

## 4. 逐项复验明细

### 4.1 【原 P1-1】`max_bytes` 按线上 UTF-8 字节计 —— **PASS**

**命令（最强证据：真实 MCP stdio）**

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_mcp_wire.py
```

**关键输出**

```
[PASS] MCP-1 统计模式 max_bytes=131072 — mcp_text_bytes=130291 over=0 returned=161 next=161
[PASS] MCP-1 统计模式 max_bytes=32768  — mcp_text_bytes=32042  over=0 returned=37  next=37
[PASS] MCP-1 统计模式 max_bytes=16384  — mcp_text_bytes=16215  over=0 returned=17  next=17
[PASS] MCP-1 统计模式 max_bytes=8192   — mcp_text_bytes=7516   over=0 returned=6   next=6
[PASS] MCP-2 对象模式 max_bytes=32768  — mcp_text_bytes=32755  over=0 returned=116 next=116
[PASS] MCP-2 对象模式 max_bytes=8192   — mcp_text_bytes=8083   over=0 returned=23  next=23
PASS 13 / FAIL 2   （2 个 FAIL 均为 max_bytes<16，见 §6.2）
```

**对照原验收 §5.1 的同一场景（修复前 32768 → 57236 B / 1.75×）：**

| 场景 | 修复前（原验收实测） | 复用 r2（本次独立实测） |
|---|---|---|
| 统计 `max_bytes=32768` | 42 项 / 线上 **44454 B**（1.38×） | 37 项 / 线上 **32042 B**（≤ 32768） |
| 对象 `max_bytes=32768` | 208 项 / 线上 **57236 B**（1.75×） | 116 项 / 线上 **32755 B**（≤ 32768） |
| 统计 默认 131072 | 206 项 / 线上 **173027 B** | 161 项 / 线上 **130291 B**（≤ 131072） |
| 纯中文长说明 `fit_budget(4096)` | 字符 23033 → 线上 44755 | `wire == payload_bytes == 4089 ≤ 4096` |

**预算细扫（证明不是「恰好卡住某一档」）**

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_budget_sweep.py
```

```
sampled budgets=542 violations=0          # 统计模式（8192..131072，步长 37/501）
sampled=542 violations=0                  # 对象模式
```

**产品口径与独立口径一致性**：`contract.payload_bytes(page)` 与本脚本独立计算的
`len(json.dumps(page, ensure_ascii=False, indent=2).encode())` 在含中文说明的三种页面上
**逐字节相等**（`A4` 用例：32042/32042、32755/32755、130880/130880）。

### 4.2 【原 P1-2】裁剪后分页元数据自洽 —— **PASS**

**命令**

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_m10_r2.py
```

**关键输出（统计模式 `max_bytes=32768`，1000 个 Region）**

```
[PASS] B1a returned == len(items) 且 < 1000            — returned=37 len=37
[PASS] B1b object_indices 与本页 items 一一对应        — object_indices=37 distinct_items=37
[PASS] B1c truncated=true 且 next_offset=覆盖对象数    — truncated=True next=37 covered=37
[PASS] B2a 对象模式 returned == len(objects)           — returned=116 len=116
[PASS] B2b 对象模式 next_offset=offset+len(objects)    — truncated=True next=116 len=116
[PASS] B3  budget.trimmed_pages 留痕                   — {"items": {"returned": 37, "available_in_page": 1000}}
```

**对照原验收 §5.2 表格（同一场景）：**

| 模式 | 修复前 `returned` / 实际 / `truncated` / `next_offset` | r2 实测 |
|---|---|---|
| 统计 | 1000 / 42 / false / null（实际丢 958） | **37 / 37 / true / 37**（丢 963，可续页） |
| 对象 | 1000 / 208 / false / null（实际丢 792） | **116 / 116 / true / 116**（丢 884，可续页） |

**显式 `object_indices` 不给假游标（`D1`）**

```
max_bytes=16384 → returned=3,  indices=3,  truncated=true, next=null
max_bytes=32768 → returned=24, indices=24, truncated=true, next=null
max_bytes=65536 → returned=65, indices=65, truncated=true, next=null
```

### 4.3 【T10-10】按 `next_offset` 连续翻页不丢对象 —— **PASS**

**原失败场景复跑（`tmp/m10-qa-logs/qa_offset_probe2.py`，原验收即用此脚本判 FAIL）**

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-qa-logs/qa_offset_probe2.py
```

```
== 统计模式 7 指标 · 默认预算 131072 ==
  page1: off=0 got=161 next=161 ... page7: off=966 got=34 next=None
  collected=1000 unique=1000 missing=0 first_missing=[]

== 对象模式：limit=500 按 next_offset 翻页 ==
  collected=1000 unique=1000 missing=0
```

> 注：该脚本内置 `while pages < 8` 的页数上限，在 `max_bytes=32768`（需 27 页）下会打印
> `missing=704`。这是**探针上限**而非产品缺陷——同一场景去掉上限后为 1000/1000（下条）。

**无页数上限版本（`probe_original_scenario.py`，严格按返回的 `next_offset` 续页）**

```
[统计 7 指标 默认131072] pages=7   collected=1000 unique=1000 missing=0 max_page_wire=130447
[统计 7 指标 32768]      pages=27  collected=1000 unique=1000 missing=0 max_page_wire=32753
[统计 7 指标 8192]       pages=167 collected=1000 unique=1000 missing=0 max_page_wire=7541
[统计 mean 默认131072]   pages=3   collected=1000 unique=1000 missing=0 max_page_wire=131016
[对象 max_bytes=None]    pages=3   collected=1000 unique=1000 missing=0 max_page_wire=130929
[对象 max_bytes=32768]   pages=9   collected=1000 unique=1000 missing=0 max_page_wire=32751
```

**主探针的独立翻页断言（含 `next_offset` 必须前进、每页元数据自洽、每页不超预算）**

```
[PASS] C1 统计模式 默认131072 limit=500 覆盖 1000/1000 — pages=7  collected=1000 unique=1000
[PASS] C1 统计模式 32768    limit=500 覆盖 1000/1000 — pages=27 collected=1000 unique=1000
[PASS] C1 统计模式 8192     limit=500 覆盖 1000/1000 — pages=167 collected=1000 unique=1000
[PASS] C2 对象模式 32768    limit=500 覆盖 1000/1000 — pages=9  covered=1000 last=1000
[PASS] C3 非零 offset 起始页元数据自洽            — returned=6 next=506 first_index=501
[PASS] MCP-4 走 MCP 全链路翻页覆盖 1000/1000，每页不超预算 — pages=27 over_budget_pages=0
```

**对照原验收 §5.2 的翻页统计（`limit=500`，`metrics=["mean"]`，默认预算）：原为
`page1=474 → next=500`、`page2=394 → null`，共 868/1000、缺 132；r2 为 3 页 1000/1000、缺 0。**

### 4.4 【原 P2】嵌套分页容器可裁到分页内 —— **PASS（裁剪本身）**

```
[PASS] E1 pixels @8192 被裁到分页内（不再整块丢弃） — wire=8174 returned=59 len=59 next=59
[PASS] E2 pixels 裁剪后元数据与实际项一致           — returned=59 truncated=True next=59 requested=800
[PASS] E3 pixels 按 next_offset 续页覆盖 800/800     — pages=14 covered=800（顺序一致）
[PASS] E6 contours 被裁到分页内并回写元数据          — len=70 returned=70 next=70 wire=8183
[PASS] E4 points 被裁到分页内并回写元数据            — len=72 returned=72 next=72 wire=8186
```

`dropped_for_budget` 中不再出现被裁剪的容器名；`budget.trimmed` 与
`budget.trimmed_pages` 均正确留痕。

### 4.5 多通道按对象分组 —— **PASS**

```
[PASS] F1 单对象三通道 channel=all          — wire=3415 indices=[1] channels=[1,2,3] returned=3
[PASS] F2 1000 对象 × 3 通道裁剪后成组       — pages=200 records=3000 objects=1000，每个对象恒含 {1,2,3}
[PASS] F3 channel=all 的通道 1 指标与单独 channel=1 逐项相等 — objects=20 equal=True
```

多预算复测（`region_stats` + `channel="all"`）：

```
stats all mb=4096  : returned=3  idx=1  next=1  all3=True
stats all mb=8192  : returned=15 idx=5  next=5  all3=True
stats all mb=16384 : returned=36 idx=12 next=12 all3=True
```

即：`next_offset` 按对象计、每页对象都带完整通道组，续页不会把某个对象切成半组。

### 4.6 其余 T10 项与 M9 回归 —— **PASS**

M10 E2E（`scripts/e2e_m10_inspector.py`，真实 HALCON）：

```
PASS 45 / FAIL 0 / SKIP 0
（含 T10-1 硬币 16 枚中心 max_delta=0.0、T10-2 四类 allowed_metrics、T10-4 生命周期
  released/evicted/worker_restarted、T10-5 byte/uint2/real 逐点、T10-6 独立真值、
  T10-7 通道、T10-8 Domain、T10-9 位深与量化直方图、T10-10 分页与昂贵指标、D1/D2）
```

M9 E2E 回归：`PASS 20 / FAIL 0 / SKIP 0`。

### 4.7 工程门禁 —— **PASS**

| 检查 | 命令 | 结果 |
|---|---|---|
| 全量单测（无绑定） | `.venv/Scripts/python.exe -m pytest -q` | **530 passed, 4 skipped**（107 s） |
| 全量单测（带绑定） | `PYTHONPATH=.venv-runtime/Lib/site-packages .venv/Scripts/python.exe -m pytest -q` | **556 passed**（123 s） |
| ruff | `.venv/Scripts/ruff.exe check src tests scripts packaging` | All checks passed |
| mypy | `.venv/Scripts/mypy.exe` | Success: no issues found in 35 source files |
| 工程门禁 | `bash scripts/check.sh` | **ALL CHECKS PASSED** |
| 工具清单 | `probe_tool_list.py` | Runtime **5** 工具 / 知识 **7** 工具，stdout 均纯 JSON-RPC |

### 4.8 原始资料只读 —— **PASS**

见 §2 的 SHA-256（复验前后一致）。

---

## 5. 原验收两个 P1 的逐条闭环

| 原验收 §5 条目 | 原判定 | r2 复验 | 依据 |
|---|---|---|---|
| §5.1 `max_bytes` 按字符计 | P1 FAIL | **PASS（已修复）** | §4.1（MCP 线上 32042/32755/130291 B；542 档零越界；中文 payload 4089 ≤ 4096） |
| §5.2 裁剪后 `returned`/`truncated`/`next_offset`/`object_indices` 未同步 | P1 FAIL | **PASS（已修复）** | §4.2（37/37/37、116/116；显式 indices 不给假游标） |
| §5.2（后果）按 `next_offset` 翻页静默丢对象 | P1 FAIL | **PASS（已修复）** | §4.3（131072/32768/8192 均 1000/1000；MCP 全链路 1000/1000） |
| §5.3 嵌套分页容器整块丢弃 | P2 | **PASS（裁剪层面已修复）** | §4.4（pixels 800/800 续页；不再进 `dropped_for_budget`） |
| §5.4 错误字段 `kind`/`code` 混用 | P2 | **未在本轮范围** | r2 任务只要求两个 P1 + 嵌套分页 P2；`git diff` 亦未触碰 |
| §5.5 `valid_pixel_count` 位置不一致 | P3 | **未在本轮范围（实测仍不一致）** | 同上；独立复测见 §6.3（非空 Region 只在顶层、空 Region 只在 `metrics{}`） |
| §5.6 / §5.7 / §5.8 | P3 | **未在本轮范围** | 同上 |

---

## 6. 本轮新发现的问题（含独立复现）

### 6.1 【P2，r2 引入】`points` / `contours` 的 `next_offset` 不可达，续页会静默丢点

**位置**：`src/halcon_mcp/runtime/contract.py` `_rewrite_nested_page()`（r2 新增），
配合 `inspector.py` `_region_points()` / `_xld_points()` 的 `offset` 语义。

**根因**：`_region_points` / `_xld_points` 的 `offset` 参数是**对象分页偏移**的一部分
（`_inspect_region` 先用 `_page_indices(total, offset, limit)` 选对象，再把同一个 `offset`
传给点集函数当作「跳过前 N 个点」）；而 `_rewrite_nested_page` 回写的
`next_offset = offset + kept` 里的 `kept` 是**本页点数**。两者单位不一致：

- 单对象（`total=1`）：裁剪后 `next_offset=72` → 下次请求 `offset=72` 让
  `_page_indices(1, 72, 2000)` 返回空 → 点集根本不计算 → `points` 键消失、顶层
  `truncated=false`，**调用方看不出还有 39928 点没拿到**。
- 多对象：`next_offset`（点数）被当作对象偏移 → **整批跳过对象**。

**独立复现**

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_nested_points_cursor.py
```

```
P1 单对象 40000 点（Big, max_bytes=8192）
  page1: points_returned=72, truncated=true, next_offset=72
  page2(offset=72): points_key_present=false, points_items=0, top_returned=0, top_truncated=false
  → 游标不可达；且顶层 truncated=false，属静默丢失

P2 100 对象 × 121 点（Small, max_bytes=8192）
  page1: points_returned=35, next_offset=35, 覆盖 object 1
  page2(offset=35): points_returned=46, 覆盖 object 36
  → object 2..35 被整批跳过（静默丢点）

P3 单条 400 点 XLD（Curve, max_bytes=8192）
  page1: contours_returned=70, next_offset=70
  page2(offset=70): contours_key_present=false, items=0
  → 同 P1

对照（未裁剪，max_bytes=1MiB）：Big points returned=2000, truncated=true, next_offset=null
  → 说明「点集 offset」本来就与对象 offset 共用一个参数，r2 之前不给 next_offset 是自洽的
```

**影响**：
- `pixels` 不受影响（`_sample_image_pixels` 的 `offset` 就是点的偏移，独立于对象分页），
  E1–E3 已 800/800 通过。
- `points` / `contours` 受影响：Agent 按文档 §2.4-C「按 `next_offset` 连续请求必须覆盖全部
  数据」去翻页，会拿到空页并误以为取完。
- 该缺陷**不是原 P1 的回归**（原验收时这些容器根本不裁剪，也就没有 `next_offset`），
  但它是 r2 为「嵌套分页」新引入的字段，与 `docs/runtime-mcp-interface.md` §2.4-C 的
  承诺直接冲突。

**建议（供实现方参考，本验收方不实施）**：
1. `_rewrite_nested_page` 对**点集类容器**（`points` / `contours`）不输出 `next_offset`
   （保持 `truncated=true` + `budget.trimmed_pages` 留痕即可），或
2. 为点集引入独立的续页参数（例如 `point_offset`），与对象 `offset` 解耦；
3. 若维持现状，文档 §2.4-C 必须显式排除 `points`/`contours`，不能让调用方误以为可续页。

### 6.2 【P3，文档已部分披露但未完全守住】`max_bytes < 16` 时仍会越界

**位置**：`contract.py` `fit_budget()` 末尾的兜底链 + `controller.py` `inspect()` 在
`fit_budget` 之后执行 `result["ok"] = bool(payload.get("ok", True))`。

**实测（走真实 MCP stdio，`probe_mcp_wire.py` MCP-3）**

```
max_bytes=2048 → 1234 B   ok
max_bytes=1024 → 777 B    ok
max_bytes=256  → 110 B    ok
max_bytes=100  → 16 B     ok
max_bytes=16   → 16 B     ok
max_bytes=8    → 16 B     ✗ 越界 8 B
max_bytes=1    → 16 B     ✗ 越界 15 B
```

**根因**：`fit_budget` 的兜底链最后一档是 `{}`（2 B）与 `{"ok": ...}`（16 B）；
`controller.inspect` 随后**又写回** `result["ok"]`，使最小的 `{}` 变成
`{"ok": true}` = 16 B。因此「输出始终不超 `max_bytes`」在 `max_bytes < 16` 时不成立。
`fit_budget` 单独调用时在 `max_bytes=1` 也会返回 `{}`（2 B）越界 1 B。

**影响**：`docs/runtime-mcp-interface.md` §2.4-C 已写明「低于约 100 字节时只剩 `{}` 或
`{"ok": ...}`，这类取值不可用于任何实际检查，调用方应视为参数错误」——即**文档已把它
定义为不可用取值**，但「输出始终不超 `max_bytes` 是硬性承诺」这句话在 8/1 字节档不成立。
属文档与实现的措辞收紧问题，非阻塞。

**建议**：把文档措辞改为「`max_bytes >= 16` 时保证不超预算；更小的取值不做保证」，
或在 `InspectRequest.__post_init__` 里拒绝 `max_bytes < 16`（返回 `invalid_argument`）。

### 6.3 【P3，原验收 §5.5 未修，确认仍在】`valid_pixel_count` 位置不一致

独立复测（真实 HALCON，`metrics=["mean","valid_pixel_count"]`）：

```
非空 Region（50×50=2500 px）：top_vpc = 2500，metrics = {"mean": 116.4236}          ← metrics{} 内无该键
空 Region（difference 自减）：top_vpc = 0，   metrics = {"mean": null, "valid_pixel_count": null}  ← metrics{} 内有该键
```

即同一指标在两种路径下位置不同，且值相同（0）。与 r2 修复无关（`git diff` 未触碰
`_region_stat_entry` 的该字段），本轮仅记录，不阻塞。

---

## 7. 风险与 UNVERIFIED（沿用原验收口径）

| 项 | 状态 | 说明 |
|---|---|---|
| 多 Worker 并发 | **UNVERIFIED** | HDevEngine 进程级 singleton（M8 结论沿用），本轮仍串行测试 |
| 非 24.11 的 HALCON / 非 Windows 平台 | **UNVERIFIED** | 仅本机 24.11.1.0 + Windows 11 |
| 真实 license 失败场景 | **UNVERIFIED** | 未构造（M8/M9/M10 同口径） |
| 知识库内容检索 | **SKIP（环境）** | 本机无 `data/knowledge.db`，与本任务无关；工具清单（7 个）已核对 |
| 极长会话下 `budget.trimmed_pages` 的累积行为 | **UNVERIFIED** | 每页独立计算，未测跨页状态残留（结构上是每请求重建，风险低） |
| `points`/`contours` 续页 | **FAIL（见 §6.1）** | 不是 UNVERIFIED，是已复现缺陷 |
| `max_bytes < 16` | **FAIL（见 §6.2）** | 已复现；文档已声明该区间不可用 |
| 跨进程对象引用 / LRU=4 run / percentiles 最近秩 / histogram 256 档 / 非强沙箱 | 已知限制（非缺陷） | 与原验收 §6 一致，本轮未改变 |

---

## 8. 放行结论

**M10 / M10.1：两个原 P1 已修复并通过独立复验；原 P2（嵌套分页裁剪）在裁剪层面已修复；
但 r2 为嵌套容器新增的 `next_offset` 在 `points` / `contours` 上不可达（§6.1），
建议作为放行前置条件修掉。**

- 原验收 §7「不予放行」的**两条理由**（①T10-3 字节口径 + 元数据；②T10-10 静默丢对象）
  **全部解除**：§4.1/§4.2/§4.3 均为独立复验 PASS，且在**真实 MCP 线上**验证。
- 剩余阻塞项只有一条新增的 P2（§6.1）：它是 r2 **新引入**的字段语义错误，影响
  `object_ref=Region/XLD + metrics=points/contours` 且触发预算裁剪的场景。该场景在
  M10/M10.1 的核心用例（对象属性、Region×Image 统计、Tuple 分页）中不出现，
  但**违反 `docs/runtime-mcp-interface.md` §2.4-C 的明文承诺**，且属静默数据缺失。
- §6.2（`max_bytes < 16` 越界）为 P3，文档已将该区间定义为不可用取值，不阻塞。

**建议的门禁判定：**

| 判定 | 结论 |
|---|---|
| T10-3（字节口径 + 分页元数据） | **PASS** |
| T10-10（按 `next_offset` 不丢对象） | **PASS**（统计 / 对象 / Tuple / pixels） |
| 原 P2（嵌套分页裁剪） | **PASS** |
| 新增 P2（points/contours 游标不可达） | **FAIL —— 建议修掉后再放行** |
| 若本轮只就「两个原 P1」验收 | **可放行**（原阻塞已全部解除） |

一句话：**原 P1 修复已被独立证实有效；M10 是否达到发布门禁，取决于是否接受
`points`/`contours` 上这个新引入的静默丢点缺陷——本验收方建议不接受，先修。**

---

## 9. 复验产物（`tmp/m10-acceptance-r2-logs/`，均不入库）

**探针脚本（本验收方独立编写，不改产品代码）**

| 文件 | 作用 | 结果 |
|---|---|---|
| `probe_m10_r2.py` | 主复验探针：字节口径、元数据自洽、翻页覆盖、嵌套容器、多通道、退化路径 | PASS 28 / FAIL 3（3 个 FAIL = §6.1×2 + §6.2×1） |
| `probe_mcp_wire.py` | **真实 MCP stdio** 探针：量响应文本 UTF-8 字节数 + 全链路翻页 | PASS 13 / FAIL 2（2 个 FAIL = §6.2） |
| `probe_original_scenario.py` | 原验收失败场景的无页数上限复跑（`limit=500`，多预算） | 全部 1000/1000，0 越界 |
| `probe_budget_sweep.py` | 542 档预算细扫 + 极小预算边界 | 0 处越界（≥8192）；`<16` 见 §6.2 |
| `probe_nested_points_cursor.py` | §6.1 的三条独立复现 + 未裁剪对照 | 缺陷确认 |
| `probe_tool_list.py` | 七工具 / 五工具与 stdout 纯度 | PASS |
| `probe_diag.py` / `probe_diag2.py` … `probe_diag6.py` | 诊断用（定位探针自身错误与产品行为） | 见 `diag-raw.txt` |

**日志与证据**

- `probe-m10-r2-log.txt` / `probe-m10-r2-evidence.json`（主探针）
- `mcp-wire-evidence.json`、`budget-sweep-evidence.json`、`nested-points-cursor-evidence.json`、
  `original-scenario-evidence.json`、`tool-list-evidence.json`
- `e2e-log.txt` / `e2e-evidence.json`（M10 E2E，PASS 45）
- `m9-regress-log.txt`（M9 E2E，PASS 20）
- `pytest-nobind.txt`（530 passed, 4 skipped）、`pytest-withbind.txt`（556 passed）
- `ruff.txt`、`mypy.txt`、`check-sh.txt`（ALL CHECKS PASSED）
- `original-offset-probe-rerun.txt`（原验收 `qa_offset_probe2.py` 复跑）
- 各 `*-work/` 目录：探针的 run 记录与脚本副本

---

## 10. 复验命令一览（可原样重跑）

```sh
cd "D:/Halcon MCP"

# 0) 提交与工作区核对
git log -1 --format='%H %s'
git diff --name-only 2305fcf^ 2305fcf
git status --porcelain && git diff --stat      # 期望 diff --stat 为空
sha256sum "halcon test/detect_coins.hdev" "halcon test/test img.png"

# 1) 主复验探针（真 HALCON 24.11）
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_m10_r2.py

# 2) 真实 MCP 线上字节 + 全链路翻页
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_mcp_wire.py

# 3) 原验收失败场景复跑（无页数上限版）
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_original_scenario.py

# 4) 预算细扫与边界
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_budget_sweep.py

# 5) §6.1 缺陷独立复现
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_nested_points_cursor.py

# 6) 工具清单（5 / 7）
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_tool_list.py

# 7) E2E 与回归门禁
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py --workdir tmp/m10-acceptance-r2-logs/e2e-work
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py
.venv/Scripts/python.exe -m pytest -q
PYTHONPATH=.venv-runtime/Lib/site-packages .venv/Scripts/python.exe -m pytest -q
.venv/Scripts/ruff.exe check src tests scripts packaging
.venv/Scripts/mypy.exe
bash scripts/check.sh
```
