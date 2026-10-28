# M10 / M10.1 修复 r3 独立复验报告（真实 HALCON 24.11.1.0）

- 阶段：M10（统一对象检查）+ M10.1（Region×Image 关联统计），P0
- 被复验提交：`c981f1a`（`M10 修复 r3: 点集续页游标解耦 + max_bytes 下界拒绝`，task_ece551296c46）
- 上一轮复验：`docs/runtime-acceptance/M10-acceptance-r2.md`（对 `2305fcf` 判 §6.1 P2 阻塞、§6.2 P3）
- 依据：`M10-acceptance-r2.md` §6.1 / §6.2 / §8；`docs/runtime-mcp-interface.md` §2.4-C / §2.4-C1 / §2.4-C2
- 复验日期：2026-10-24
- 复验人：独立验收 Worker B（`task_90dfe9580e14`，未参与 M10 实现、r2 修复与 r3 修复）
- 环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 / HALCON **24.11.1.0**
  （`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/ `mvtec-halcon==24111.0.0`
- 证据目录：`tmp/m10-acceptance-r3-logs/`（`tmp/` 已在 `.gitignore` 中，不入库）
- 红线遵守：**未修改产品源码、测试源码、脚本、配置或任何既有开发报告**；只新增本报告与
  `tmp/m10-acceptance-r3-logs/` 下的验收探针/日志；`git diff --stat` 全程为空（见 §2）。

---

## 0. 结论摘要

| 复验项 | 判定 | 关键独立证据 |
|---|---|---|
| **§6.1（P2 阻塞）** `points`/`contours` 的 `next_offset` 不可达、续页静默丢点 | **PASS（核心缺陷已修复）** | 单对象 40000 点按 `point_offset` **604 页覆盖 40000/40000**、无重复；100 对象 × 121 点 **100/100 对象、12100 点无重复**；XLD **400 点 7 页**与一次性取全**逐点逐序一致**；真实 MCP stdio 全链路同结论 |
| §6.1 附带：误把点偏移传给顶层 `offset` | **PASS** | 超出对象总数时响应带 `offset_note`（明确指向 `point_offset`），不再静默空页 |
| §6.1 附带：显式 `object_indices` 旧用法兼容 | **PASS** | `resume="offset"`，按 `offset` 续页 **605 页覆盖 40000/40000**，行为与 r2 前一致 |
| §6.1 附带：`resume` / `resume_note` 字段与 `resume="unsupported"` 退化 | **PASS** | 每页 `resume=point_offset`（对象分页模式）；`max_bytes` 2460–2500 时 `returned=0, next_offset=null, resume="unsupported"`，**不产生原地打转游标** |
| **§6.2（P3）** `max_bytes < 16` 仍越界 | **PASS（已修复）** | 1/8/16/17/64/100/127 **全部 `ok=false` + `error.code=invalid_request`（245 B）**；`fit_budget()` 直调同样抛 `ContractError`；**128 B 起线上字节 ≤ 预算**（128→118、512→460、4096→3590、32768→32065、131072→130315） |
| 原 P1-1 字节口径（线上 UTF-8） | **PASS（无回归）** | 工具层 32065 / 130315 B、真实 MCP 线上 32064 / 130314 B，均 ≤ 预算；203×2 档预算细扫 0 越界；r2 的 542×2 档细扫复跑 0 越界 |
| 原 P1-2 裁剪后分页元数据 | **PASS（无回归）** | 统计模式 `returned == len(items) == len(object_indices)`、`next=37`；对象模式 `returned == len(objects)`、`next=115` |
| 原 P2 嵌套 `pixels` 续页 | **PASS（无回归）** | 800 坐标 **14 页 800/800**，顺序一致 |
| `channel="all"` 裁剪后按对象成组 | **PASS（无回归）** | 三档预算下每个对象恒含 `{1,2,3}`，`returned` 为通道数整数倍 |
| 显式 `object_indices`（统计模式）不给假游标 | **PASS（无回归）** | 16384/32768/65536 → `truncated=true, next_offset=null`，索引与 items 一一对应 |
| T10-3 / T10-10 / T10-1…T10-9、D1/D2、M9 回归 | **PASS** | **M10 E2E 51 PASS / 0 FAIL / 0 SKIP**；**M9 E2E 20 PASS / 0 FAIL / 0 SKIP** |
| 工程门禁（pytest / ruff / mypy / check.sh） | **PASS** | 534 passed + 4 skipped（无绑定）/ 560 passed（带绑定）；ruff `All checks passed!`；mypy 35 文件无问题；`check.sh` **ALL CHECKS PASSED**（首轮 1 例已知 mtime 竞态 flaky，单跑与次轮全通过，见 §6） |
| 五工具 / 七工具与 stdout 纯度 | **PASS** | Runtime 恰 **5** 工具、知识恰 **7** 工具，两者 stdout 全部为 JSON-RPC 行 |
| 原始资料只读 | **PASS** | `detect_coins.hdev` / `test img.png` SHA-256 复验前后一致 |
| 并发 / 非 24.11 / 非 Windows / license 失败 | **SKIP（沿用 M8/M9/M10 口径）** | 本轮未重测，见 §8 |

**一句话结论：** `c981f1a` **真实修复**了 r2 指出的两点——点集续页游标由不可达改为按 `point_offset`
可连续翻页（三场景均 100% 覆盖、无重复、无整批跳对象），`max_bytes < 128` 由「越界伪成功」改为
「结构化拒绝」。既有 P1/P2 与 E2E、工程门禁全部无回归。**M10 / M10.1 达到放行门禁**；本轮仅剩
两条 P3 级文档/可用性观察（§8.1、§8.2），不构成放行阻塞。

---

## 1. 复验方法（独立于开发方自测）

| 手段 | 说明 |
|---|---|
| 源码核对 | `git show c981f1a` 逐文件阅读；确认改动与提交信息、开发报告一致，无越界改写 |
| 自写探针 | 全部探针由本验收方新写（`tmp/m10-acceptance-r3-logs/probe_*.py`），不调用产品的分页内省函数，只用公开入口 `run_hdevelop` / `inspect_runtime` / `release_runtime_objects` |
| 线上字节的最强证据 | 自写 MCP stdio 客户端（`probe_budget_floor_r3.py` 的 `McpStdio`、`probe_mcp_cursor.py`）：真启 `runtime serve` 子进程，量 `result.content[0].text` 的 **UTF-8 字节数** |
| 翻页覆盖断言 | 严格「本页 `next_offset` + 本页 `resume`」驱动续页；独立断言覆盖集合 == 期望全集、无重复、`next_offset` 必须严格前进、每页不超预算 |
| 旧脚本原样复跑 | 直接运行 r2 复验方的 `probe_m10_r2.py` / `probe_budget_sweep.py` / `probe_nested_points_cursor.py` / `probe_tool_list.py`，**不改脚本**，作为历史口径对照 |

**探针自身的修正（一并披露，保证证据可信）**：`probe_budget_floor_r3.py` 初版把「`max_bytes=128/256`
时为 `oversized` 骨架、`returned=0`、`next_offset=null`」误判为元数据不自洽，产生 3 个 FAIL。
核对 `docs/runtime-mcp-interface.md` §2.4-C2 后确认这是**文档化行为**（骨架无数据时不给游标），
随后把断言改成「有数据才要求 `next_offset`，无数据必须是 `oversized` 或 `next_offset=null`」，
重跑 **PASS 39 / FAIL 0**。该修正只影响本探针的判断口径，不涉及产品代码。

**旧脚本的 4 个 FAIL 属口径差异，不是回归**（详见 §5.3）：E5/E7 仍按 r2 缺陷时的写法把点集的
`next_offset` 传给顶层 `offset`；G2/G3 仍断言 `max_bytes<128` 时应「不越界返回」，而 r3 已按
`M10-acceptance-r2.md` §6.2 的建议改为**显式拒绝**。两者都是 r3 有意变更的行为。

---

## 2. 提交 `c981f1a` 核对结果

```
$ git log -1 --format='%H %s'
c981f1a4b880d43b3cc0096e46c6222098d987a7 M10 修复 r3: 点集续页游标解耦 + max_bytes 下界拒绝 (task_ece551296c46)

$ git show --stat c981f1a
 CHANGELOG.md                                      |  29 +++
 docs/runtime-acceptance/M10-development-r3.md     | 281 ++++++++++++
 docs/runtime-mcp-interface.md                     |  46 ++++-
 scripts/e2e_m10_inspector.py                      | 149 +++++++++-
 src/halcon_mcp/cli/main.py                        |   5 +
 src/halcon_mcp/runtime/contract.py                | 114 +++++++++--
 src/halcon_mcp/runtime/controller.py              |   1 +
 src/halcon_mcp/runtime/inspector.py               |  73 +++++++-
 src/halcon_mcp/runtime/tools.py                   |  10 +-
 src/halcon_mcp/server/runtime_mcp_server.py       |   2 +
 tests/test_runtime_inspector.py                   |  66 +++++-
 tests/test_runtime_tools.py                       |  14 ++
 12 files changed, 757 insertions(+), 33 deletions(-)
```

**产品改动核对（逐行读过，无越界改动）：**

| 文件 | 实际改动 | 核对结论 |
|---|---|---|
| `contract.py` | 新增 `MIN_INSPECT_BYTES=128`；`InspectRequest.max_bytes` 下界校验 + `point_offset` 字段与 `as_job()`；`fit_budget()` 入口守卫与兜底骨架改写（删除裸 `{"ok":...}`）；`_rewrite_nested_page()` 增加 `data` 参数并回写 `resume`/`resume_note` | 与「下界拒绝 + 点集续页解耦」两点一致 |
| `inspector.py` | `inspect_objects()` 计算 `points_pageable` / `point_offset`；`_inspect_region` / `_inspect_xld` 透传；新增 `_mark_point_resume()`；新增 `offset_note` | 与「点偏移与对象分页偏移解耦」一致；`_region_points` / `_xld_points` 的取点逻辑本身未改（只改调用方传什么 offset） |
| `tools.py` | `inspect_runtime(..., point_offset=0, ...)`；`max_bytes` 改为**只夹上限**（下界交给 `InspectRequest` 拒绝） | 关键：不再把 1 B 悄悄抬成默认值 |
| `runtime_mcp_server.py` | `inspect_runtime` schema 增加 `point_offset` 并透传 | 与 MCP 契约一致 |
| `cli/main.py` | 新增 `--point-offset` | 与 CLI 契约一致 |
| `controller.py` | `request` 回显 `point_offset` | 便于复现，纯新增字段 |

**工作区核对（复验全程）：**

```
$ git status --porcelain
?? docs/agent-runtime-development-plan-v0.2.md      ← 复验前已存在的未跟踪文件
?? docs/agent-runtime-development-plan.md
?? docs/orca-codex-runtime-coordinator-prompt.md
?? docs/runtime-acceptance/M7-*.md / M8-*.md / M9-*.md / M10-acceptance.md / M10-acceptance-r2.md
?? "halcon test/"

$ git diff --stat
(空 —— 无任何已跟踪文件被修改)

$ sha256sum "halcon test/detect_coins.hdev" "halcon test/test img.png"
0176a170654156600113f84526c6b40a2e40ed85ca5259ff7ec0b0501cebfdca *halcon test/detect_coins.hdev
e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506 *halcon test/test img.png
```

哈希与 M10 原验收、r2 复验记录一致（复验前后同值）。

---

## 3. 【原 §6.1 P2 阻塞】点集续页游标可达性 —— **PASS**

### 3.1 工具层三场景（`probe_points_cursor_r3.py`）

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r3-logs/probe_points_cursor_r3.py
```

```
[PASS] A0 基线脚本执行（BigPoints/ManySmall/Curve） — run_id=run_20261024T080919339860_4474a921
[PASS] A1 单对象 40000 点按 next_offset 续页覆盖 40000/40000 且无重复 — pages=604 collected=40000 unique=40000 resume={'point_offset': 603} over=0
[PASS] A1b 单对象点集续页每页 resume=point_offset — resumes={'point_offset': 603} pages=604
[PASS] A1c 单对象点集坐标落在 200x200 区块内（0..199） — row_range=(0,199)
[PASS] A2 多对象场景续页覆盖 100/100 个对象，每个对象 121 点，无重复无丢点 — pages=407 objects=100 counts=[121] unique=12100 resume={'point_offset': 406}
[PASS] A3 XLD contours 按 point_offset 续页与一次性取全逐点一致（含顺序） — pages=7 paged=400 one_shot=400 equal=True resume={'point_offset': 6}
[PASS] A4 把点偏移误传给顶层 offset（超出对象总数）时带 offset_note，不静默返回空 — offset_note=offset=72 是**对象分页偏移**，已超出对象总数 1……
[PASS] A4b 多对象把点数当 offset 时（offset < 对象总数）不静默：返回对象窗口并从该对象继续，点集 offset 独立为 0 — objects_first=[36, 37, 38] points_offset=0
[PASS] A5 显式 object_indices 时 offset 仍是点偏移（向后兼容），续页覆盖 40000/40000 — pages=605 collected=40000 resume={'offset': 604}
[PASS] A6 极小预算下点集不给「指回自身」的游标（next_offset=null 或严格前进） — wire128=118 points@128=None
PASS 10 / FAIL 0
```

**对照 r2 §6.1 的两个原始失败场景：**

| 场景 | r2 实测（缺陷） | r3 独立实测 |
|---|---|---|
| 单对象 40000 点，按 `next_offset` 续页 | page1 `next_offset=72`；page2（`offset=72`）**`points` 键消失、顶层 `truncated=false`**（静默丢点） | page1 `next_offset=16`、`resume="point_offset"`；按 `point_offset` 续页 **604 页覆盖 40000/40000，unique=40000**；误用顶层 `offset` 时带 `offset_note` |
| 100 对象 × 121 点，按点数当对象偏移续页 | page2（`offset=35`）落到 object 36 → **object 2..35 整批跳过** | 按 `point_offset` 续页 **407 页覆盖 100/100 对象、每对象 121 点、unique=12100** |
| 单条 400 点 XLD | page2（`offset=70`）`contours` 键消失 | 按 `point_offset` **7 页取全 400 点**，且与一次性 `object_indices=[1]` 取全**逐点逐序相等** |

> A3 的判据用「**逐点序列**相等」而不是集合去重：XLD 亚像素坐标允许重复（闭合轮廓首尾点），
> 与开发报告 §4.1 的说明一致，这里独立确认。

### 3.2 真实 MCP stdio 全链路（`probe_mcp_cursor.py`）

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r3-logs/probe_mcp_cursor.py
```

```
[PASS] G0 MCP stdio 执行 run_hdevelop — status=ok run_id=run_20261024T084400894842_ddbb113b
[PASS] G1 MCP 全链路：单对象 40000 点按 point_offset 续页覆盖 40000/40000 且无重复 — pages=604 collected=40000 unique=40000 over=0 resumes={'point_offset': 603}
[PASS] G2 MCP 全链路：多对象续页覆盖 100/100 个对象、每个 121 点 — pages=407 objects=100 counts=[121]
[PASS] G3 MCP 全链路：contours 续页与一次性取全逐点一致（400 点） — pages=7 paged=400 one_shot=400 equal=True
[PASS] G4 MCP 全链路：点偏移误传顶层 offset 时返回结构化 offset_note — wire=2114
[PASS] G5 MCP request 回显 point_offset（可复现） — request.point_offset=40 points.offset=40
PASS 6 / FAIL 0
```

即：修复不只在工具层成立，在**真实 MCP 协议线上**同样成立（响应文本里 `points.offset` / `next_offset` /
`resume` 与请求 `point_offset` 完全对应）。

### 3.3 `resume="unsupported"` 退化路径（文档 §2.4-C1 承诺）

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r3-logs/probe_unsupported2.py
```

```
{"sampled": 26,
 "states": {"absent": 23, "present:returned=0:resume=unsupported:next=None": 3},
 "unsupported_hits": [
   {"max_bytes": 2460, "wire": 2446, "returned": 0, "next": null,
    "note": "本页连一个点都放不进 max_bytes：没有可续页的位置，请提高 max_bytes 后重试。"},
   {"max_bytes": 2480, ...}, {"max_bytes": 2500, ...}]}
```

`points` 容器保留、`returned=0` 的档位上确实给出 `next_offset=null` + `resume="unsupported"` +
`resume_note`，**不会**返回一个指回自身的游标。该路径在真实预算下可达，文档承诺与实现一致。

### 3.4 CLI 入口（`--point-offset`）

```sh
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m halcon_mcp.cli.main --home tmp/m10-acceptance-r3-logs/cli-work/home \
  runtime inspect --script tmp/m10-acceptance-r3-logs/cli-work/cli.hdev --object Big \
  --metric points --detail items --limit 2000 --point-offset 100 --max-bytes 4096 --json
```

```
request.point_offset= 100
points.offset= 100 returned= 18 truncated= True next= 118 resume= point_offset
first item= {'object_index': 1, 'row': 0, 'column': 100}
wire bytes= 4013
```

CLI 的 `--point-offset` 与工具层、MCP schema 行为一致（同一 `InspectRequest`）。

### 3.5 §6.1 判定

**PASS。** r2 §6.1 的两个具体缺陷（单对象续页返回空页且静默；多对象整批跳对象）在工具层与真实
MCP 全链路均**不再复现**；点集的 `offset`/`next_offset` 现在恒为点偏移，并被 `resume` 明确指引。
显式 `object_indices` 的既有语义未被破坏（`resume="offset"`，605 页仍可达 40000/40000）。

---

## 4. 【原 §6.2 P3】`max_bytes` 下界 —— **PASS**

### 4.1 下界拒绝（工具层 + `fit_budget` 直调）

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r3-logs/probe_budget_floor_r3.py
```

```
[PASS] B1 工具层拒绝 max_bytes=1（invalid_request，不发越界响应） — wire=245 code=invalid_request
[PASS] B1 工具层拒绝 max_bytes=8（invalid_request，不发越界响应） — wire=245 code=invalid_request
[PASS] B1 工具层拒绝 max_bytes=16（invalid_request，不发越界响应） — wire=245 code=invalid_request
[PASS] B1 工具层拒绝 max_bytes=17（invalid_request，不发越界响应） — wire=245 code=invalid_request
[PASS] B1 工具层拒绝 max_bytes=64（invalid_request，不发越界响应） — wire=245 code=invalid_request
[PASS] B1 工具层拒绝 max_bytes=100（invalid_request，不发越界响应） — wire=245 code=invalid_request
[PASS] B1 工具层拒绝 max_bytes=127（invalid_request，不发越界响应） — wire=245 code=invalid_request
[PASS] B2 fit_budget 直调 max_bytes=1 抛 ContractError（下界守卫） — max_bytes 必须 >= 128（当前 1）……
[PASS] B2 fit_budget 直调 max_bytes=8 抛 ContractError（下界守卫）
[PASS] B2 fit_budget 直调 max_bytes=127 抛 ContractError（下界守卫）
```

**对照 r2 §6.2 的实测（修复前）：**

| `max_bytes` | 修复前（r2 实测） | r3 独立实测 |
|---|---|---|
| 1 | `{"ok": true}` = **16 B（越界 15 B）** | `ok=false` + `error.code="invalid_request"`（245 B，文档 §2.4-C2 声明错误响应不受预算约束） |
| 8 | 16 B（越界 8 B） | 同上 |
| 16 / 17 / 64 / 100 / 127 | 16 B / 16 B / 16 B / 16 B / 110 B（越界或误导性「成功」） | 同上，统一拒绝 |
| `fit_budget(payload, 1)` 直调 | 返回 `{}` = 2 B（越界 1 B） | 抛 `ContractError(kind=invalid_request)` |

### 4.2 128 起线上 UTF-8 字节不超预算（工具层）

```
[PASS] B3 工具层 max_bytes=128    线上 UTF-8 字节不超预算 — wire=118  returned=0 oversized=True
[PASS] B3 工具层 max_bytes=256    线上 UTF-8 字节不超预算 — wire=118  returned=0 oversized=True
[PASS] B3 工具层 max_bytes=512    线上 UTF-8 字节不超预算 — wire=460  returned=0 oversized=True
[PASS] B3 工具层 max_bytes=4096   线上 UTF-8 字节不超预算 — wire=3590 returned=1  next=1
[PASS] B3 工具层 max_bytes=8192   线上 UTF-8 字节不超预算 — wire=7539 returned=6  next=6
[PASS] B3 工具层 max_bytes=32768  线上 UTF-8 字节不超预算 — wire=32065 returned=37 next=37
[PASS] B3 工具层 max_bytes=131072 线上 UTF-8 字节不超预算 — wire=130315 returned=161 next=161
```

### 4.3 真实 MCP stdio 全链路

```
[PASS] B5 MCP 拒绝 max_bytes=1（invalid_request）   — wire=245 code=invalid_request
[PASS] B5 MCP 拒绝 max_bytes=8 / 16 / 17 / 64 / 100 / 127 — wire=245 code=invalid_request
[PASS] B5 MCP max_bytes=128    响应文本 UTF-8 字节 <= 预算 — wire=118   budget=128    returned=0   oversized=True
[PASS] B5 MCP max_bytes=256    响应文本 UTF-8 字节 <= 预算 — wire=118   budget=256    returned=0   oversized=True
[PASS] B5 MCP max_bytes=512    响应文本 UTF-8 字节 <= 预算 — wire=460   budget=512    returned=0   oversized=True
[PASS] B5 MCP max_bytes=4096   响应文本 UTF-8 字节 <= 预算 — wire=3588  budget=4096   returned=1   next=1
[PASS] B5 MCP max_bytes=8192   响应文本 UTF-8 字节 <= 预算 — wire=7538  budget=8192   returned=6   next=6
[PASS] B5 MCP max_bytes=32768  响应文本 UTF-8 字节 <= 预算 — wire=32064 budget=32768  returned=37  next=37
[PASS] B5 MCP max_bytes=131072 响应文本 UTF-8 字节 <= 预算 — wire=130314 budget=131072 returned=161 next=161
[PASS] B5 MCP stdout 全为 JSON-RPC（无调试输出污染） — lines=16
```

拒绝消息（MCP 线上原文）：

```
max_bytes 必须在 128..1048576；低于 128 时连最小的合法响应 ({"ok": ...} = 128 B) 都装不下，
无法保证「输出不超预算」的硬约束
```

### 4.4 点集请求的预算边界

```
[PASS] B4 点集请求 max_bytes=128  不超预算且游标不倒退 — wire=118  oversized=True
[PASS] B4 点集请求 max_bytes=256  不超预算且游标不倒退 — wire=118  oversized=True
[PASS] B4 点集请求 max_bytes=512  不超预算且游标不倒退 — wire=478  oversized=True
[PASS] B4 点集请求 max_bytes=4096 不超预算且游标不倒退 — wire=4081 returned=19 next=19 resume=point_offset
[PASS] B4 点集请求 max_bytes=8192 不超预算且游标不倒退 — wire=8148 returned=68 next=68 resume=point_offset
```

### 4.5 旧细扫脚本复跑（不改脚本）

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_budget_sweep.py
```

```
sampled budgets=542 violations=0
=== 对象模式细扫 ===
sampled=542 violations=0
=== 极小预算（传给工具的真实结果）===
  max_bytes=1  wire=245 over=244 keys=['error', 'ok']
  max_bytes=16 wire=245 over=229 keys=['error', 'ok']
  max_bytes=100 wire=245 over=145 keys=['error', 'ok']
  max_bytes=128 wire=118 over=0  keys=['budget', 'next_offset', 'ok', 'returned', 'truncated']
  max_bytes=256 wire=118 over=0
  max_bytes=512 wire=458 over=0
```

`over=` 那一列是把「错误响应 245 B」与「小于 128 的预算」直接相减的**旧口径**结果：r3 之后这类请求
根本不该发结果，`docs/runtime-mcp-interface.md` §2.4-C2 已明确「拒绝响应本身不受该预算约束」。
扣除该口径差异后，**128 及以上全部 `over=0`**。

### 4.6 §6.2 判定

**PASS。** `max_bytes < 128` 从「越界伪成功 / 静默丢数据」改为**统一、可读、不可重试错**的结构化拒绝；
`>= 128` 的每一档都在真实 MCP 线上验证 ≤ 预算；`fit_budget()` 的内层守卫也被独立验证（直调即抛错），
不存在「绕过工具层仍可越界」的路径。

---

## 5. 既有 P1/P2 回归 —— **PASS**

### 5.1 自写回归探针（`probe_regress_r3.py`）

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r3-logs/probe_regress_r3.py
```

```
[PASS] C0  基线脚本执行 — run_id=run_20261024T083018078300_12f4a1c2
[PASS] C1  对象模式按 next_offset 覆盖 1000/1000，每页不超预算且元数据自洽 — pages=9 collected=1000 unique=1000 over=0
[PASS] C2  统计模式按 next_offset 覆盖 1000/1000，returned/object_indices/next_offset 自洽 — pages=28 collected=1000 unique=1000 over=0 first_wire=32062 first_returned=37
[PASS] C3  嵌套 pixels 按 next_offset 续页覆盖 800/800 且顺序一致、不超预算 — pages=14 collected=800 equal=True over=0
[PASS] C4  channel=all 裁剪后按对象成组（每个对象恒含 1/2/3 三通道） — cases=3
           [{"max_bytes":4096,"wire":3606,"items":3,"objects":1,"all3":true,"next":1},
            {"max_bytes":8192,"wire":8010,"items":15,"objects":5,"all3":true,"next":5},
            {"max_bytes":16384,"wire":15656,"items":30,"objects":10,"all3":true,"next":10}]
[PASS] C5a 统计模式显式 object_indices 被裁剪时 truncated=true 且 next_offset=null（r2 D1 回归） — cases=3
           [16384→returned=3/next=null, 32768→24/null, 65536→65/null，indices_match=true]
[PASS] C5b 对象模式显式 object_indices：returned==len(objects) 且不超预算（元数据自洽） — cases=3
[PASS] C6  预算细扫（128..131072，统计与对象两模式）零越界 — sampled=203×2 violations=0
PASS 8 / FAIL 0
```

对照 r2 复验的同场景数据（原 P1/P2 判 PASS 时的实测）：统计 `32768 → 37 项 / 32042 B`，本次
`37 项 / 32062 B`；对象 `32768 → 116 项`，本次 `115 项 / 32509 B`——差异只是 1000 个对象的
逐条测量抖动（`wire` 与条目数按内容微调），结论一致。

### 5.2 原脚本原样复跑（`probe_m10_r2.py`，不改脚本）

```sh
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_m10_r2.py
```

```
[PASS] A1 统计模式 max_bytes=32768：独立计算的线上 UTF-8 字节不超预算 — wire=32065 items=37
[PASS] A2 对象模式 max_bytes=32768：独立计算的线上 UTF-8 字节不超预算 — wire=32509 objects=115
[PASS] A3 默认预算 131072：统计模式线上字节不超预算 — wire=130903 returned=376
[PASS] A4 产品 payload_bytes 与独立 JSON 计算完全一致（含中文说明与缩进） — 32065/32065、32509/32509
[PASS] B1a/B1b/B1c 统计模式 returned=37 == len(items) == len(object_indices)，next=37
[PASS] B2a/B2b 对象模式 returned=115 == len(objects)，next=115
[PASS] B3  budget.trimmed_pages 留痕 — {"items": {"returned": 37, "available_in_page": 1000}}
[PASS] C1 统计模式 131072 / 32768 / 8192 按 next_offset 覆盖 1000/1000（7 / 28 / 167 页）
[PASS] C2 对象模式 32768 覆盖 1000/1000（9 页）
[PASS] C3 非零 offset 起始页元数据自洽 — returned=6 next=506 first_index=501
[PASS] D1 显式 object_indices 被裁剪时 truncated=true 且 next_offset=null — 3 档全部成立
[PASS] E1/E2/E3 pixels 裁到分页内（58 项，next=58）且 14 页覆盖 800/800
[PASS] E4 points 嵌套容器可被裁到分页内并回写元数据 — len=68 returned=68 next=68 wire=8130
[PASS] E6 contours 嵌套容器可被裁到分页内并回写元数据 — len=66 returned=66 next=66 wire=8107
[PASS] F1/F2/F3 channel=all 单对象三通道、1000×3 成组、通道 1 与单独 channel=1 逐项相等
PASS 27 / FAIL 4
```

**4 个 FAIL 全部是「旧口径 vs r3 有意变更」，不是回归**：

| FAIL | 原因 | 判定 |
|---|---|---|
| `E5` / `E7` | 脚本按 r2 缺陷期的写法，把点集的 `next_offset`（点数）传给**顶层 `offset`** 续页 → 现在会拿到 `points` 键消失的空页。但 r3 的契约是「按对象分页时传给 `point_offset`」，本报告 §3.1/§3.2 用新口径验证 **40000/40000 与 400/400** 全通过 | 口径差异（旧脚本未改） |
| `G2` / `G3` | 断言 `max_bytes = 1/16/64` 时应「不越界返回」；r3 按 `M10-acceptance-r2.md` §6.2 的建议改为**显式拒绝**（245 B），旧断言自然不成立 | 有意的行为变更 |

`E5`/`E7` 的失败信息 `returned 字段与条目数不一致 offset=68 returned=None entries=0` 恰好证明：
**旧口径下仍是空页**。因此本报告不仅看「新脚本 PASS」，还用 `probe_points_cursor_r3.py` 与
`probe_mcp_cursor.py` 独立重建了续页链路，避免只用开发方新增的 E2E 自证。

### 5.3 T10-3 / T10-10 专项（M10 E2E 内）

来自 `e2e-m10.log`（真实 HALCON）：

```
[PASS] T10-3 1 万元素 Tuple 只回摘要页（limit=5, truncated, next_offset=5）
[PASS] T10-3 1000 个 Region 按对象索引分页
[PASS] T10-3 字节上限生效且显式标注（max_bytes=32768）
[PASS] T10-3 线上 UTF-8 字节数（ensure_ascii=False + indent=2）不超 max_bytes
[PASS] T10-10 1000 Region 单次请求受字节预算裁剪并标注 — returned=37 wire=32065
[PASS] T10-10 裁剪后 returned/truncated/next_offset/object_indices 与实际 items 一致 — 37/37/37/37
[PASS] T10-10 按 next_offset 连续翻页覆盖 1000/1000 个 Region（max_bytes=32768） — pages=12
[PASS] T10-10 昂贵指标按需计算（不请求不算，请求才算）
```

### 5.4 §6.3（r2 遗留 P3，本轮范围外）

`valid_pixel_count` 位置不一致**仍然存在**（独立复测，仅记录）：

```
非空 Region（50×50）：top_vpc=2500，metrics_keys=["mean"]                     ← metrics{} 内无该键
空 Region（difference 自减）：top_vpc=0，metrics_keys=["mean","valid_pixel_count"]  ← metrics{} 内有该键
```

与 r2 §6.3 一致，`c981f1a` 未触碰该字段（`git show` 已核对）。属范围外 P3，不阻塞。

---

## 6. 工程门禁与 E2E

| 检查 | 命令 | 结果 |
|---|---|---|
| M10 E2E（真实 HALCON） | `.venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py --workdir tmp/m10-acceptance-r3-logs/e2e-work --json …` | **PASS 51 / FAIL 0 / SKIP 0** |
| M9 E2E（真实 HALCON） | `.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py --workdir …` | **PASS 20 / FAIL 0 / SKIP 0** |
| 全量单测（无绑定） | `.venv/Scripts/python.exe -m pytest -q` | **534 passed, 4 skipped**（111.06 s） |
| 全量单测（带绑定） | `PYTHONPATH=.venv-runtime/Lib/site-packages .venv/Scripts/python.exe -m pytest -q` | **560 passed**（125.65 s） |
| ruff | `.venv/Scripts/ruff.exe check src tests scripts packaging` | `All checks passed!` |
| mypy | `.venv/Scripts/mypy.exe` | `Success: no issues found in 35 source files` |
| 工程门禁（首轮） | `bash scripts/check.sh` | **CHECKS FAILED**（1 例 flaky，见下） |
| 工程门禁（次轮） | `bash scripts/check.sh` | **ALL CHECKS PASSED** |
| 工具清单 | `tmp/m10-acceptance-r2-logs/probe_tool_list.py` | Runtime **5** 工具 / 知识 **7** 工具，stdout 全部 JSON-RPC |
| 源资料只读 | `sha256sum "halcon test/detect_coins.hdev" "halcon test/test img.png"` | 复验前后一致 |

**首轮 `check.sh` 的 1 例失败（已定性为既有 flaky，非本轮改动）：**

```
FAILED tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones
E  AssertionError: assert not True
E    + where True = exists()
E    + where exists = WindowsPath('.../.cache/pytest-basetemp/run-16252-.../data/knowledge.db.build-1.db')
  1 failed, 525 passed, 4 skipped in 52.74s
[FAIL] pytest
```

该用例断言 `publish.cleanup_stale_temp_files(data, min_age_seconds=0)` 会删掉「刚写入」的旧式临时文件，
本质依赖文件 mtime 精度与 `min_age_seconds=0` 的竞态（M9 开发报告 §7 已记录同类现象）。独立重跑：

```
$ .venv/Scripts/python.exe -m pytest -q tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones
1 passed in 0.07s
```

次轮 `bash scripts/check.sh` → `526 passed, 4 skipped` + `ALL CHECKS PASSED`。该用例与本轮
`c981f1a` 改动（runtime/contract/inspector/tools）无文件交集，判 **PASS（环境 flaky）**。

---

## 7. 契约可执行性核查（`resume_note` 的边界）

这一节专门检验「文档写的续页方式，照着做能不能真的取全」——因为 r2 的缺陷本质就是
「文档承诺 vs 实际行为不一致」。

### 7.1 点集页与对象页是两个独立的循环

`probe_window_semantics.py`（`limit=16`，100 对象 × 121 点）：

```
[OBS] D1 默认 limit=16 时 — points.truncated=True top.truncated=True top.next_offset=16 objects_in_points=1
[OBS] D2 只翻点集页（offset=0, limit=16）能覆盖的对象数 — pages=122 objects=16/100 missing=84
[OBS] D3 limit=2000（对象总数）时 — points_returned=2000 objects=17 top_truncated=False top_next=null
```

`probe_paired_paging.py`（组合翻页：外层对象窗口 + 窗口内 `point_offset` 重置为 0）：

```
[OBS] E1 组合翻页（对象窗口 + 窗口内点偏移）覆盖全部点 — windows=7 pages=961 objects=100/100 points=12100/12100 dup=0
[OBS] E2 offset=16 且 point_offset=0 时点集起点 — objects=[17] points_offset=0 resume=point_offset
[OBS] E3 offset=16 且 point_offset=1936（全局累计）时 — items=0 returned=0
```

**结论（P3，非阻塞）**：`point_offset` 是**相对当前对象窗口**的点偏移（每个窗口从 0 开始），
不是全局累计。因此「取全某个 Region 集合的全部点」需要**两层循环**：外层按顶层 `next_offset`
翻对象窗口，内层按容器 `next_offset` 传给 `point_offset`（每窗口重置）。

`docs/runtime-mcp-interface.md` §2.4-C1 写的是「按对象分页时用 `point_offset` 续页并**保持
`offset` 不变**」——这句在**单对象或只需对象窗口内**的场景完全正确；但如果对象总数大于
`limit`，严格照做只会拿到前 `limit` 个对象的点。`probe_follow_doc.py` 的 F1（严格照做，
`offset=0`、`limit=16`、`point_offset` 续到底）：

```
[OBS] F1 pages=149 objects=16/100
      terminal={"points_truncated": false, "points_next": null, "points_resume": null,
                "top_truncated": true, "top_next": 16, "top_count": 100, "top_returned": 16}
```

即点集页取完时顶层仍是 `truncated=true, next_offset=16`——**不会静默**（调用方看顶层字段能发现
还有对象窗口未取），但 `resume_note` 只说了「保持 offset 不变」，没有提示还需翻对象窗口。
建议文档补一句「`point_offset` 相对当前对象窗口；对象窗口本身仍需按顶层 `next_offset` 翻页」。

### 7.2 `point_offset` 越界没有回执

`probe_follow_doc.py`：

```
[OBS] F2 point_offset 超出总点数时 — ok=True items=0 truncated=False next=None note_keys=[]
[OBS] F3 point_offset=40000（恰好等于总点数）— items=0 truncated=False next=None
```

**结论（P3，非阻塞）**：`point_offset` 超出总点数（或恰等于总数）时返回 `ok=true` + 空 `items` +
`truncated=false`，容器里只有通用 `note`，**没有**像顶层 `offset` 那样的 `offset_note`。
语义上这是「已经取完」（与 `pixels` 的 `offset >= requested` 一致），不算丢数据；但 Agent 若把
`point_offset` 误当成全局累计偏移传入，就会得到「成功但无数据」。建议后续版本在
`point_offset >= 总点数` 且仍有对象未覆盖时补一个提示（与 `offset_note` 同风格）。

### 7.3 对象模式 + 显式 `object_indices` 的顶层 `next_offset`（既有行为，非本轮引入）

`probe_explicit_loop.py`（`object_ref=Many`, `object_indices=1..20`, `limit=1000`）：

```
{"offset": 0,  "returned": 20, "first": 1, "truncated": true, "next": 20}
{"offset": 20, "returned": 20, "first": 1, "truncated": true, "next": 40}
...
{"pages": 8, "distinct_object_tuples": 1}
```

即：显式 `object_indices` 下 `next_offset` 会持续前进（`offset + len(indices)`），但每页**返回的还是同一组
对象**，按它续页会无限循环；`truncated` 也恒为 `true`（因为 `indices[-1]=20 < count=1000`）。

该行为可追溯到 `eb5daeb`（`git log -S` 确认），`2305fcf` 与 `c981f1a` 均未改动这段代码：

```
$ git log --oneline -S 'payload["next_offset"] = offset + len(indices) if payload["truncated"] else None' -- src/halcon_mcp/runtime/inspector.py
eb5daeb M10: 统一对象检查与 Region×Image 灰度统计 (task_a429ab8a12fc)
```

**判定：与本轮修复无关的既有 P3**（文档 §2.4-C 已声明「显式 `object_indices` 被裁剪时
`next_offset=null`」，但只在**被裁剪**时成立；未被裁剪时仍会给游标）。建议由后续任务处理
（最简做法：显式 `object_indices` 时顶层一并 `next_offset=null`），**不作为 M10 放行条件**——
它在 r2 复验中未被提出，且与本轮两个缺陷无因果关系。

---

## 8. 逐项判定与放行结论

### 8.1 明细表

| 编号 | 复验项 | 判定 | 证据位置 |
|---|---|---|---|
| §6.1-a | 单对象 points 续页可达 | **PASS** | §3.1 A1/A1b/A1c、§3.2 G1 |
| §6.1-b | 多对象 points 不整批跳对象 | **PASS** | §3.1 A2、§3.2 G2 |
| §6.1-c | XLD contours 续页逐点一致 | **PASS** | §3.1 A3、§3.2 G3 |
| §6.1-d | 误用顶层 `offset` 有结构化说明 | **PASS** | §3.1 A4/A4b、§3.2 G4 |
| §6.1-e | 显式 `object_indices` 向后兼容 | **PASS** | §3.1 A5 |
| §6.1-f | `resume` / `resume_note` / `unsupported` | **PASS** | §3.3 |
| §6.1-g | CLI `--point-offset` 与 MCP schema | **PASS** | §3.4、§6（5/7 工具 schema 含 `point_offset`） |
| §6.2-a | `max_bytes < 128` 显式拒绝 | **PASS** | §4.1、§4.3 |
| §6.2-b | `fit_budget()` 内层守卫 | **PASS** | §4.1 B2 |
| §6.2-c | `>= 128` 线上字节 ≤ 预算 | **PASS** | §4.2、§4.3、§4.5 |
| 原 P1-1 | 线上 UTF-8 字节口径 | **PASS（无回归）** | §5.1 C1/C2、§5.2 A1–A4 |
| 原 P1-2 | 裁剪后分页元数据自洽 | **PASS（无回归）** | §5.1 C1/C2、§5.2 B1/B2/B3 |
| 原 P2 | 嵌套 `pixels` 可裁可续 | **PASS（无回归）** | §5.1 C3、§5.2 E1–E3 |
| — | `channel="all"` 按对象成组 | **PASS（无回归）** | §5.1 C4、§5.2 F1–F3 |
| — | 显式 `object_indices` 不给假游标（统计） | **PASS（无回归）** | §5.1 C5a、§5.2 D1 |
| — | M10 E2E（含新增 T10-11/T10-12） | **PASS 51/0/0** | §6 |
| — | M9 E2E | **PASS 20/0/0** | §6 |
| — | pytest / ruff / mypy / check.sh | **PASS** | §6 |
| — | 五工具 / 七工具 + stdout 纯度 | **PASS** | §6 |
| — | 源资料只读 | **PASS** | §2 |
| §6.3 | `valid_pixel_count` 位置不一致 | **未修（范围外 P3）** | §5.4 |
| §7.1 | `point_offset` 相对对象窗口的文档表述 | **观察项（P3，文档）** | §7.1 |
| §7.2 | `point_offset` 越界无回执 | **观察项（P3）** | §7.2 |
| §7.3 | 对象模式显式 indices 的 `next_offset` 可循环 | **既有 P3（非本轮引入）** | §7.3 |
| — | 多 Worker 并发 / 非 24.11 / 非 Windows / license 失败 | **UNVERIFIED（沿用）** | §9 |

### 8.2 放行结论

**M10 / M10.1：达到放行门禁。**

- r2 的唯一阻塞项（§6.1 P2：点集 `next_offset` 不可达、静默丢点）**已被 `c981f1a` 真实修复**，
  且在工具层与真实 MCP stdio 两条链路上独立验证：单对象 40000 点、多对象 100×121、XLD 400 点
  三类场景**全部 100% 覆盖、零重复、零静默丢失**。
- r2 的 §6.2（P3：`max_bytes < 16` 越界）**已被修复**，且修复方式（下界拒绝）比原建议更严格：
  连 `fit_budget()` 直调都被守卫。
- 既有 P1（字节口径、分页元数据）、原 P2（嵌套分页裁剪）、`channel=all`、显式 `object_indices`
  全部无回归；M10 E2E 51/0、M9 E2E 20/0、pytest 534+4skip / 560、ruff、mypy、`check.sh` 均通过。
- 剩余三项为 **P3 文档/可用性观察**（`point_offset` 相对窗口的表述、越界无回执、
  显式 indices 顶层游标的既有行为），均不影响「取全数据」的正确性，也不在 r2 的放行前置条件里。
  建议另开任务处理，**不阻塞 M10 放行**。

---

## 9. 风险与 UNVERIFIED（沿用原口径）

| 项 | 状态 | 说明 |
|---|---|---|
| 多 Worker 并发 | **UNVERIFIED** | HDevEngine 进程级 singleton（M8 结论沿用），本轮仍串行 |
| 非 24.11 的 HALCON / 非 Windows | **UNVERIFIED** | 仅本机 24.11.1.0 + Windows 11 |
| 真实 license 失败 | **UNVERIFIED** | 未构造（M8/M9/M10 同口径） |
| 知识库内容检索 | **SKIP（环境）** | 本机无 `data/knowledge.db`；工具清单（7 个）已核对 |
| 极长会话 `budget.trimmed_pages` 跨页状态 | **UNVERIFIED** | 每请求重建，结构上无残留 |
| `point_offset` 相对窗口语义 | **观察项（P3）** | 见 §7.1，不影响数据完整性 |
| 对象模式显式 indices 的 `next_offset` | **既有 P3** | 见 §7.3，`eb5daeb` 引入，非本轮 |
| 跨进程对象引用 / LRU=4 run / percentiles 最近秩 / histogram 256 档 / 非强沙箱 | 已知限制（非缺陷） | 与原验收 §6 一致 |

---

## 10. 复验产物与命令一览

### 10.1 产物（`tmp/m10-acceptance-r3-logs/`，均不入库）

| 文件 | 作用 | 结果 |
|---|---|---|
| `probe_points_cursor_r3.py` | 点集续页三场景 + 误用回执 + 显式 indices + 极小预算游标 | PASS 10 / FAIL 0 |
| `probe_budget_floor_r3.py` | 下界拒绝（工具层 + `fit_budget` 直调 + MCP stdio）+ 线上字节 | PASS 39 / FAIL 0 |
| `probe_regress_r3.py` | 对象/统计翻页、pixels、channel=all、显式 indices、预算细扫 | PASS 8 / FAIL 0 |
| `probe_mcp_cursor.py` | 真实 MCP stdio 全链路的点集续页 | PASS 6 / FAIL 0 |
| `probe_window_semantics.py` / `probe_paired_paging.py` / `probe_follow_doc.py` | 对象窗口 × 点偏移语义观察、越界回执 | 观察项（§7） |
| `probe_unsupported.py` / `probe_unsupported2.py` | `resume="unsupported"` 可达性 | 3 处命中（§3.3） |
| `probe_explicit_objmode.py` / `probe_explicit_loop.py` | 显式 indices 顶层游标（既有行为） | §7.3 |
| `probe_vpc.py` | `valid_pixel_count` 位置（§6.3） | §5.4 |
| `e2e-m10.log` / `e2e-m10.json` | M10 E2E | PASS 51 / FAIL 0 / SKIP 0 |
| `e2e-m9.log` / `e2e-m9.json` | M9 E2E | PASS 20 / FAIL 0 / SKIP 0 |
| `pytest-nobind.txt` / `pytest-withbind.txt` | 全量单测 | 534+4skip / 560 |
| `ruff.txt` / `mypy.txt` / `check-sh.txt` / `check-sh-rerun.txt` | 静态检查与工程门禁 | 首轮 1 flaky，次轮 ALL CHECKS PASSED |
| `tool-list.log` | 5 / 7 工具与 stdout 纯度 | PASS |
| `r2-probe-*.log` | r2 复验方脚本原样复跑 | 见 §4.5 / §5.2 |
| `*-evidence.json` / `*.json` | 结构化证据 | — |

### 10.2 复跑命令

```sh
cd "D:/Halcon MCP"

# 0) 提交与工作区核对
git log -1 --format='%H %s'
git show --stat c981f1a
git status --porcelain && git diff --stat          # 期望 diff --stat 为空
sha256sum "halcon test/detect_coins.hdev" "halcon test/test img.png"

# 1) 点集续页（工具层）
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r3-logs/probe_points_cursor_r3.py

# 2) 预算下界 + 线上字节（工具层 + 真实 MCP stdio）
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r3-logs/probe_budget_floor_r3.py

# 3) 点集续页（真实 MCP stdio 全链路）
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r3-logs/probe_mcp_cursor.py

# 4) 既有 P1/P2 回归
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r3-logs/probe_regress_r3.py

# 5) r2 复验方脚本原样复跑（历史口径对照）
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_m10_r2.py
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_budget_sweep.py
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_nested_points_cursor.py
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe tmp/m10-acceptance-r2-logs/probe_tool_list.py

# 6) E2E 与工程门禁
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py \
  --workdir tmp/m10-acceptance-r3-logs/e2e-work --json tmp/m10-acceptance-r3-logs/e2e-m10.json
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py \
  --workdir tmp/m10-acceptance-r3-logs/m9-work --json tmp/m10-acceptance-r3-logs/e2e-m9.json
.venv/Scripts/python.exe -m pytest -q
PYTHONPATH=.venv-runtime/Lib/site-packages .venv/Scripts/python.exe -m pytest -q
.venv/Scripts/ruff.exe check src tests scripts packaging
.venv/Scripts/mypy.exe
bash scripts/check.sh
```
