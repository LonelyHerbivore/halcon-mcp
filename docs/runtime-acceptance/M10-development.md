# M10 / M10.1 开发与自测报告：统一对象检查与 Region×Image 灰度统计

- 阶段：M10（统一对象检查）+ M10.1（Region×Image 关联统计），均为 P0
- 依据：`docs/agent-runtime-development-plan-v0.2.md` §1「M10」「M10.1」
- 范围：`inspect_runtime`、`release_runtime_objects`、`run_hdevelop` 的捕获参数、
  Worker 侧对象引用表与 Inspector；**不含** M11 Viewport、M12 参数扫描
- 前置修复：M9 独立验收 P2 的 D1（MCP/CLI 的 `iconic_inputs`）与 D2（`serve` 的
  `try/finally` 关闭）
- 日期：2026-10-24
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 /
  HALCON **24.11.1.0**（`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/
  `mvtec-halcon==24111.0.0`（`.venv-runtime`）
- 结论：**T10-1 ~ T10-10 与 G10 全部取得真实 HALCON 证据**；
  `scripts/e2e_m10_inspector.py` → **PASS 41 / FAIL 0 / SKIP 0**
- 角色声明：本文由实现方（Worker）撰写，是自测报告，**不是**独立验收结论；
  独立验收另见 `docs/runtime-acceptance/M10-acceptance.md`（由验收方撰写）。

---

## 1. 这次做了什么

### 1.1 新增源码

| 文件 | 作用 |
|---|---|
| `src/halcon_mcp/runtime/inspector.py`（新） | Worker 侧实现：`ObjectStore`（按 run 保存 HObject/HTuple 引用）、`capture_run`、`classify_iconic`、`inspect_objects`（HTuple/Image/Region/XLD）、`region_statistics`（M10.1）、`release_objects`、`_Deadline` 时间预算 |
| `src/halcon_mcp/runtime/contract.py` | 新增 `InspectRequest`、指标/对象类型常量表、`normalize_metrics`、`resolve_object_ref`（含跨 run 拒绝）、`fit_budget`（二分裁剪 + 显式标注）、`stat_metric_sources`、`payload_bytes`；`RunRequest` 增加 `capture_iconic` / `capture_control` |
| `src/halcon_mcp/runtime/worker.py` | 进程级 `WORKER_EPOCH` 与惰性 `ObjectStore`；执行成功路径捕获引用（失败路径绝不读 iconic）；`inspect` / `release` 作业类型；Procedure **输入**图标参数的引用登记 |
| `src/halcon_mcp/runtime/controller.py` | `inspect()` / `release_objects()`；检查作业落在 `<run_dir>/inspections/<job_id>/`；`run.json` 增加 `objects` / `object_refs` / `lifetime`；Worker 结构化错误原样上抛 |
| `src/halcon_mcp/runtime/tools.py` | `inspect_runtime` / `release_runtime_objects` 语义层；`run_hdevelop` 透传捕获参数 |
| `src/halcon_mcp/server/runtime_mcp_server.py` | 新增 `inspect_runtime` / `release_runtime_objects` 两个 MCP 工具（共五工具）；`run_hdevelop` 增加 `iconic_inputs`（D1）与捕获参数；`serve()` 改为 `try/finally` 关闭控制器（D2） |
| `src/halcon_mcp/cli/main.py` | 新增 `runtime inspect`（含 `--script` 同会话执行+检查）、`runtime release`；`runtime run` 增加 `--iconic` / `--capture-iconic` / `--capture-control` |

### 1.2 新增测试与脚本

| 文件 | 项数 | 覆盖 |
|---|---|---|
| `tests/test_runtime_inspector.py`（新） | 30 | 引用解析/跨 run、请求校验、生命周期（released/evicted/worker_restarted/not_in_worker）、指标契约、Tuple 分页与存储截断、`fit_budget` 三级降级 |
| `tests/test_runtime_halcon.py`（扩充） | +11（11→22） | T10-1..T10-10 的真实 HALCON 用例（含 XLD 亚像素、1000 Region 批量、Worker 重启） |
| `tests/test_runtime_tools.py`（扩充） | +6（24→30） | `inspect_runtime` / `release_runtime_objects` 的参数透传、夹取、拒绝、MCP schema |
| `scripts/e2e_m10_inspector.py`（新） | 41 步 | D1/D2 + T10-1..T10-10 端到端，写 JSON 证据 |

### 1.3 未改动

`pyproject.toml`、`uv.lock`、知识 MCP 的七个工具与 `serve` 行为、安装器、HALCON 安装目录、
`halcon test/` 原始资料（SHA-256 验收前后一致）、系统环境变量、ACL/SID、Setup。

---

## 2. 可复现命令

```sh
# 1) 真实 HALCON 端到端（D1/D2 + T10-1..T10-10），写 JSON 证据
.venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py \
    --workdir tmp/m10-e2e --json docs/runtime-acceptance/M10-e2e-evidence.json
#   -> exit=0，PASS 41 / FAIL 0 / SKIP 0

# 2) M9 端到端回归（确认执行链路未被 M10 破坏）
.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py --workdir tmp/m9-regress
#   -> PASS 20 / FAIL 0 / SKIP 0

# 3) 全量回归
bash scripts/check.sh                                  # ALL CHECKS PASSED
.venv/Scripts/python.exe -m pytest -q                  # 523 passed, 4 skipped
PYTHONPATH=".venv-runtime/Lib/site-packages" \
    .venv/Scripts/python.exe -m pytest -q              # 549 passed
```

入库证据（`docs/runtime-acceptance/`）：`M10-e2e-log.txt`、`M10-e2e-evidence.json`、
`M10-m9-regress-log.txt`、`M10-m9-regress-evidence.json`、`M10-pytest.txt`、
`M10-pytest-with-halcon.txt`、`M10-ruff.txt`、`M10-mypy.txt`、`M10-check-sh.txt`。

---

## 3. 关键设计决定（全部有本机实测依据）

### 3.1 引用只存在 Worker 进程内存

`run_hdevelop` 的 `capture_iconic` / `capture_control` 决定「留什么」。不声明就不留：
引用占 Worker 内存，默认全留会让长会话无限增长。

`run.json` 只记录 `object_refs{run_id, worker_epoch, iconic[], control[]}` 与
`lifetime{}`，**不落盘对象本身**。Worker 重启后 epoch 不匹配，检查返回
`status="expired"` + `reason="worker_restarted"`，不悄悄重跑脚本。

失效原因四类：`released`（显式释放）、`evicted`（LRU 超过 4 个 run）、
`worker_restarted`（epoch 不匹配）、`not_in_worker`（从未捕获或已被丢弃）。

### 3.2 Domain 必须显式取交集（M10.1 的核心坑）

HALCON 官方 Notes 明确写着 `intensity` / `min_max_gray` / `gray_histo` /
`entropy_gray` **都忽略 Image 已有的 Domain**。本机实测：

```
区域 circ(中心 60,100 半径 20) 面积 1264；图像 Domain 为 60×60 矩形时
intensity(circ, img) == intensity(circ, dom_img) == 92.5807...  ← 完全一样，Domain 被忽略
```

因此 `domain_policy=intersection` 由本模块显式做
`intersection(Region, get_domain(Image))` 再统计；`region_only` 直接在 Region 上统计，
并在结果里声明该策略。实测对照（T10-8）：

| 策略 | Region 面积 | sample_count |
|---|---|---|
| `intersection`（Region 0..99 与 Domain 20..79 交叠） | 10000 | **3600** |
| `region_only` | 10000 | **10000** |

### 3.3 方差/标准差定义

`stddev` 直接取 HALCON `intensity` 的 Deviation。本机实测（1646 像素区域）：

| 量 | 值 |
|---|---|
| HALCON Deviation | 3.927992573039671 |
| Deviation² | 15.429125653854815 |
| 独立 Python **总体**方差 | 15.429125653855069（差 2.5e-13） |
| 独立 Python 样本方差 | 15.429125703...（差 ~5e-8，量级 0.0012 的标准差） |

结论：**Deviation 是总体标准差（除以 N）**。N=1 时 HALCON 规定 Deviation=0.0，
因此 `variance=0.0`——这与「样本方差无定义」不同，已在契约里写明。

### 3.4 直方图量化与 entropy 类型限制

| 图像类型 | `gray_histo` | `entropy_gray` |
|---|---|---|
| byte | 256 档 = 原始灰度分布 | 支持 |
| uint2 | 量化到 256 档（实测 0→bin0、1000→bin3、32768→bin128、65535→bin255） | **#9001 拒绝** |
| real | 量化到 256 档 | **#9001 拒绝** |

因此 `histogram` 结果带 `quantized` 与 `quantization_note`；`entropy` 失败时按对象
返回结构化 `error`（含 `error_code` 与「改用 histogram/mean」的提示），其余指标照常返回。

### 3.5 多通道不隐式混灰度

实测 `intensity(Rgb, 1×1 区域)` 返回 **1.875**，等于通道 1 的均值——也就是说 HALCON
对多通道图像默认只算第一通道，而不是「混合」。任何「默认取第一通道」都会让 Agent
误以为拿到了彩色信息，因此本实现要求：

- 通道数 > 1 且未给 `channel` → `channel_required`；
- `channel="all"` → 逐通道分别返回（实测三通道 1.875 / 13.125 / 25.625，互不相同）；
- 越界通道 → `invalid_channel`。

### 3.6 预算：字节 + 时间双约束，任何裁剪都留痕

`fit_budget` 三级降级：先缩短长说明字符串 → 再二分裁剪最大的分页列表 → 仍超限则只留
标量骨架并写 `dropped_for_budget`。每级都用**真实序列化字节数**判定（所以预算说明自身
的字节也被算进去）。时间预算 `_Deadline` 在昂贵指标（percentiles/histogram/entropy）
之间检查，超时会把该指标置 `null` 并标注 `skipped_*=time_budget`。

实测：1000 个 Region 请求 7 项指标 + `max_bytes=32768` → 返回 42 项、`bytes_truncated=true`、
`trimmed=["items"]`；分两页各 500 项则可完整取回，索引不重叠。

### 3.7 一个被自己抓到的真实缺陷：Procedure 输入图像无法被检查

第一版实现只从「输出图标参数」按名读取引用，因此 Procedure 的**输入** `Image`
（`iconic_inputs` 传进去的）在 `inspect_runtime` 里是 `object_not_found`——恰好会堵死
M10.1 最核心的「Region×Image」场景（Procedure 路径下 image_ref 拿不到）。

修复：Worker 在设置输入图标参数时保留该对象引用，捕获时按名登记（`preset_objects`），
并用端到端脚本 D1c 验证「Procedure 的输入 Image 可作为 image_ref 参与统计」。

### 3.8 CLI 的引用语义（诚实边界）

对象引用**不跨进程**。因此 `halcon-mcp runtime run` 与 `halcon-mcp runtime inspect <run_id>`
是两次独立进程，后者必然 `object_expired(worker_restarted)`——这是正确行为，不是缺陷。
为了不让 CLI 用户撞墙，新增 `runtime inspect --script <path>`：在**同一个** Controller
里先执行再检查。文档 §7 已显式写清这一点。

---

## 4. 逐项验收（自测）

### D1 / D2（M9 验收 P2 的回归）—— PASS

| 项 | 实测 |
|---|---|
| D1a MCP/工具层 `iconic_inputs` | `.hdvp` + `Image` 输入 → `Count=[16]`，`applied_iconic_inputs.Image` 与传入路径一致 |
| D1b CLI `--iconic` | rc=0，`Count=[16]` |
| D1c Procedure 输入图像参与统计 | `region_ref=Coins, image_ref=Image` → 3 个 Region 的 mean = 87.7454 / 106.2048 / 97.3479 |
| D2 `serve` 退出清理 | 退出前 2 个 Worker 进程 → 关闭 stdin 并等待 2 s 后 **0 个**，rc=0，无「关闭失败」日志 |
| D2b 同会话 MCP run + 引用 | `ok=true`，`object_refs.iconic=['SelectedRegions']`，stdout 全部是 JSON |

### T10-1 硬币 Region —— PASS

`count=16`，`area` 范围 **1592–1740 px²**，16 个 `center` 与同次 run 的
`Row`/`Column` **逐元素相等**（不是近似）。

### T10-2 混合对象与 allowed_metrics —— PASS

| 对象 | 结果 |
|---|---|
| Image | 300×300、`byte`、1 通道、Domain 面积 90000（`is_full_domain=true`） |
| Region | `allowed_metrics=[count, area, center, circularity, bbox, points]`；请求 `size` → `unsupported_metrics=["size"]`，对象项里**没有** `size` 字段 |
| XLD | 2 条轮廓，长度 27.5862 / 13.8908，bbox `[10.5,5.5,30.0,25.0]`，5 个亚像素点原样返回（float） |
| HTuple | `length=16`，`items` 前 3 项与 `variables.Area` 一致 |

### T10-3 大 Tuple / 多对象 —— PASS

| 场景 | 实测 |
|---|---|
| `Big := [1:10000]`，`limit=5` | `length=10000`、`returned=5`、`truncated=true`、`next_offset=5` |
| 1000 个 Region，`limit=3, offset=10` | `count=1000`、索引 `[11,12,13]`、`next_offset=13` |
| 1000 个对象 + 4 指标，`max_bytes=32768` | 返回 208 项、`bytes_truncated=true`、`trimmed=["objects"]`、JSON ≤ 32768 B |

### T10-4 生命周期 —— PASS

| 场景 | 实测 |
|---|---|
| 跨 run 引用 | `cross_run_reference`（拒绝，不混用） |
| 显式释放 | `status="expired"`、`reason="released"` |
| Worker 被杀 | 进程消失；下一次 run 自动重启成功 |
| 重启后旧引用 | `reason="worker_restarted"`；新 run 的引用照常可用 |
| 40 次运行 + 释放 | 叶子进程工作集 254 792 KB → 255 092 KB（**+300 KB**） |

### T10-5 byte / uint2 / real 逐点 —— PASS

| 用例 | 产品返回值 | 期望 |
|---|---|---|
| byte (10,20)/(100,200)/(299,299) | 119 / 136 / 174 | 与 `halcon.get_grayval` 相同 |
| uint2 | 0 / 1000 / 32768 / 65535 | 原样 |
| real | 0.5 / -3.25 / 1.25 / 7.75 | 原样（含负数与小数） |
| 越界 (300,0) | `pixel_out_of_range` + 尺寸说明 | 结构化错误 |

### T10-6 已知样本统计 —— PASS

取前 3 个硬币 Region，用**逐点坐标 + 独立 Python 统计**重算，逐项比对：

- 容差：`abs=1e-9`（decimal 级差异全部为浮点求和顺序导致）
- `mean` / `stddev` / `variance` / `min` / `max` / `range` / `sample_count` 全部一致
- 结果里带 `variance_definition` 原文（总体标准差定义）

### T10-7 Image / 通道 —— PASS

缺 `channel` → `channel_required`；`channel=all` → 1.875 / 13.125 / 25.625；
`channel=9` → `invalid_channel`；Region 对象检查不要求 `image_ref`。

### T10-8 Domain 与空结果 —— PASS

见 §3.2；空 Region → `sample_count=0`、所有指标 `null` + 「没有有效像素」说明
（HALCON 原生 `intensity` 会返回 0.0，本实现**不**把它当均值）。

### T10-9 位深与信息完整性 —— PASS

| 项 | 实测 |
|---|---|
| uint2 mean/variance/min/max | 6206.4375 / 297078761.62 / 0.0 / 65535.0（与独立真值一致，容差 1e-9 / 1e-6） |
| 非 byte 直方图 | `quantized=true`、`bins=256`、note 含「量化」 |
| entropy_gray(uint2) | `error.error_code=9001`，消息含 `uint2`，附带改用建议 |
| real 统计 | mean=0.21875、min=0.0、max=2.0、直方图 `quantized=true` |

### T10-10 批量与预算 —— PASS

| 项 | 实测 |
|---|---|
| 1000 Region 单次请求（7 指标，`max_bytes=32768`） | 返回 42 项，`bytes_truncated=true`，耗时 ~0.36 s |
| 分两页取完 1000 个 | 500 + 500，索引不重叠，`next_offset` 语义正确 |
| 昂贵指标按需 | 不请求 → 结果里没有 `histogram`；请求 → `bins=256`、`p50`/`p95` 等百分位 |

### G10 —— 达成

Agent 只需 `run_id` + `object_ref`/`region_ref`+`image_ref` + 指标名，即可拿到：
对象计数/面积/中心/圆度/bbox/亚像素坐标、Image 尺寸/类型/通道/Domain/原始像素、
HTuple 分页采样，以及 Region×Image 的均值/标准差/方差/极值/有效像素数。
全程不写 Python，也不依赖 FastCtx。

### 回归

| 项 | 结果 |
|---|---|
| `bash scripts/check.sh` | `ALL CHECKS PASSED` |
| `pytest -q`（无绑定） | **523 passed, 4 skipped**（4 项均为缺 `halcon` 的 skip） |
| `pytest -q`（带绑定） | **549 passed** |
| `ruff check src tests scripts packaging` | `All checks passed!` |
| `mypy` | `Success: no issues found in 35 source files` |
| M9 e2e 回归 | PASS 20 / FAIL 0 / SKIP 0 |
| 原始资料 | `detect_coins.hdev` / `test img.png` / `detect_coins_result.png` SHA-256 未变 |

---

## 5. 已知风险与边界（不掩饰）

1. **引用不跨进程、不落盘**：CLI 两次调用之间引用必然失效（`worker_restarted`）。这是
   设计决定，不是缺陷；文档与 CLI 帮助都已写明，并给出 `inspect --script` 单进程入口。
2. **LRU 只有 4 个 run**：长会话中第 5 个 run 会挤掉最早的引用（`evicted`）。要保留更多
   需要重新运行脚本，或显式分批处理。
3. **`percentiles` 用最近秩、不插值**：数值上不会与 numpy 默认线性插值完全一致；
   这是有意的（避免引入统计口径分歧），已在输出里标 `method=nearest_rank`。
4. **`histogram` 是 256 档**：对非 byte 图像是量化结果，`quantized=true`。要精确分布
   请用 `percentiles`（基于原始像素）或自行分箱统计。
5. **`entropy_gray` 只支持 byte 等少数类型**：uint2/real 会返回结构化错误，这是 HALCON
   的限制，不是本实现的取舍。
6. **新生成的 Region 会被 HALCON 裁剪到图像尺寸**：实测在未读图像前 `gen_rectangle1(290,10,400,100)`
   得到空区域。因此 `region_only` 的像素数也是裁剪后的结果——文档已注明。
7. **未验证**：多 Worker 并发（HDevEngine 进程级 singleton，当前串行）、非 24.11 的
   HALCON、非 Windows 平台、真实授权失败样本。这些沿用 M8/M9 的 UNVERIFIED 口径。
8. **不是强沙箱**：`--allow-root` 只是路径边界；Worker 以当前用户身份运行。

---

## 6. 文件清单

新增源码 1 个（`runtime/inspector.py`）、新增测试 1 个（`tests/test_runtime_inspector.py`）、
新增脚本 1 个（`scripts/e2e_m10_inspector.py`）、新增报告与证据 9 个；
修改源码 6 个（`contract.py`、`worker.py`、`controller.py`、`tools.py`、
`runtime_mcp_server.py`、`cli/main.py`）、修改测试 2 个、修改文档 5 个
（`docs/runtime-mcp-interface.md`、`docs/decisions.md`、`README.md`、`CHANGELOG.md`、`AGENTS.md`）。

---

## 7. 遗留建议（下一阶段）

1. M11 Viewport 会复用本阶段的 `object_ref` 与 `lifetime` 语义：**不要**另起一套引用
   体系，直接按 `run_id:name` 查同一份 Worker 引用表即可。
2. `fit_budget` 目前对 `objects` 是「从尾部裁」，M11 若要「优先保留 focus 的那个对象」，
   需要让调用方传入保留索引——不要在预算层猜。
3. 若要支持跨进程检查（例如 CLI 查历史 run），必须先把对象**序列化落盘**（HALCON
   `serialize_object`）并重新定义生命周期；那是新阶段的范围，不在本次偷偷做。
4. M12 参数扫描会产生大量 run，需要显式配额 + 定期 `release_runtime_objects`，
   否则 LRU 会把有意义的引用挤掉。
