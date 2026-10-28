# M10 / M10.1 独立验收报告（真实 HALCON 24.11.1.0）

- 阶段：M10（统一对象检查）+ M10.1（Region×Image 关联像素统计），均 P0
- 被验收提交：`eb5daeb`（`M10: 统一对象检查与 Region×Image 灰度统计`，task_a429ab8a12fc）
- 依据：`docs/agent-runtime-development-plan-v0.2.md` §M10（T10-1～T10-5、G10）、
  §M10.1（T10-6～T10-10）、§0/§附录的强制规范；`docs/runtime-mcp-interface.md`
- 参照但**不采信**：`docs/runtime-acceptance/M10-development.md`（实现方自测）、
  `M10-e2e-log.txt` / `M10-e2e-evidence.json`、`M10-*-pytest/ruff/mypy.txt`
- 验收日期：2026-10-24
- 验收人：独立验收 Worker（`task_99ea2a760814`，未参与 M10 实现）
- 证据目录：`tmp/m10-qa-logs/`（`tmp/` 已被 `.gitignore` 忽略，不入库）
- 环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 / HALCON **24.11.1.0**
  （`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/ `mvtec-halcon==24111.0.0`
- 红线遵守：未修改产品源码、测试、脚本、配置、venv、HALCON 安装、系统环境、ACL、
  用户资料；未运行 Setup；未执行 Windows 多用户/SID/ACL 测试；仅写入本报告与
  `tmp/m10-qa-logs/`；未删除或回滚任何既有改动（`git diff` 全程为空）

---

## 0. 结论摘要

| 验收项 | 结论 | 关键独立证据 |
|---|---|---|
| **T10-1** 硬币 Region=16、面积 1592–1740、16 中心一致 | **PASS** | 16 个面积与 16 个中心**逐项完全相等**（中心 `max_delta=0.0`），真值由验收方**绕过产品代码**重跑同一算法得到 |
| **T10-2** Image/Region/XLD/HTuple 合法属性 + allowed_metrics | **PASS** | 混合捕获 `['Con','Cross','Img','Reg']` + `['Nums','Str']`，四类 `allowed_metrics` 正确；请求不适用指标返回 `unsupported_metrics` 且对象项内不出现该字段 |
| **T10-3** 1 万元素 Tuple、上千对象摘要/分页/字节上限 | **FAIL** | Tuple 分页正确；但 `max_bytes` 按**字符数**而非字节计（实测 32768 → 线上 57266 B，1.76×）；且预算裁剪后 `returned/truncated/next_offset` **未更新**，208/1000 个对象变为不可达 |
| **T10-4** 崩溃/释放/重启/跨 run/内存生命周期 | **PASS** | `released`/`evicted`/`worker_restarted` 三因均实测；跨 run 拒绝；强杀后进程消失并自动重启；40 次运行+释放仅 +116～308 KB |
| **T10-5** byte/uint2/real 逐点 + Domain 外读法 | **PASS** | byte 119/136/174 与 `get_grayval` 一致；uint2 0/1000/32768/65535；real 0.5/−3.25/1.25/7.75；越界 `pixel_out_of_range`；Domain 外像素带 `in_domain=false` 但仍给原值 |
| **T10-6** 已知灰度与独立 Python 真值 | **PASS** | 2 个 Region × 7 项指标 `max_delta=0.0`（容差 1e-9）；结果声明总体标准差定义与逐指标算子来源 |
| **T10-7** Image/通道、缺 image_ref、非法通道 | **PASS** | 三通道 10/100/200 逐通道精确；缺 channel→`channel_required`；channel=9→`invalid_channel`；缺 image_ref→`image_required` |
| **T10-8** Domain 交集 / region_only / 空 Region / 边缘 Region | **PASS** | intersection 3600（60×60）、region_only 10000、空 Region `sample_count=0` 且均值 `null`；部分交叠 121/100/0 均精确 |
| **T10-9** byte/uint2/real 精度、量化 histogram、entropy 限制 | **PASS** | uint2 与 real 均值/方差/极值与原始绑定**完全相同**；`quantized=true, bins=256`；uint2 entropy 返回 `#9001` 结构化错误 |
| **T10-10** 1000+ Region 分页/预算/昂贵指标 | **FAIL** | 单请求裁剪与时间预算生效；但**按 `next_offset` 翻页会丢对象**（实测取回 421/868 个，缺失 132～579 个） |
| **G10** 仅输入对象 ID + 指标即可得原始变量/统计 | **PASS（附缺陷）** | 全程无需 Agent 写 Python；但 T10-3/T10-10 的分页缺陷会让 Agent 在预算裁剪时**静默少拿对象** |
| M9 D1（`iconic_inputs` / CLI `--iconic`） | **PASS** | 手写 `.hdvp`（非产品 writer）：工具层 Count=[16]、CLI rc=0 Count=[16]、Procedure 输入 Image 可作 image_ref（means 87.7454/106.2048/97.3479） |
| M9 D2（`serve` try/finally） | **PASS** | 会话内 Worker 2 个 → 关闭 stdin 2 s 后 0 个，rc=0，stdout 3/3 纯 JSON |
| 全量回归（pytest / ruff / mypy / check.sh / M9 E2E） | **PASS** | 523 passed 4 skipped（无绑定）/ 549 passed（带绑定）；ruff、mypy、`check.sh` 全绿；M9 E2E PASS 20/FAIL 0 |
| 七工具 stdout 与只读边界 | **PASS** | Runtime MCP 恰 5 工具、知识 MCP 恰 7 工具；两者 stdout 均为纯 JSON-RPC；导入知识 MCP 后 `halcon` 未进 `sys.modules` |
| 原始资料只读 | **PASS** | 三个原始文件 SHA-256 验收前后一致（见 §2） |

**汇总（本验收方判定）：PASS 13 / FAIL 2 / SKIP 0 / UNVERIFIED 3（见 §6）。**

**放行结论：不予放行。** T10-3 与 T10-10 是本阶段明确列出的验收项，其「大小上限生效」
与「分页/截断正确」两条在实际翻页场景下不成立，且失效方式是**静默少给对象**——Agent
会以为拿全了数据。修复后需针对 §5 的 3 个 P1/P2 缺陷复验，其余 8 项与 D1/D2、全量回归
均已独立取得 PASS 证据，可直接复用本报告。

---

## 1. 被验收内容与源码核对

```
git rev-parse HEAD  ->  eb5daebe9c007329f9d1443733434903d3238c85
git show --stat eb5daeb  ->  27 files, +6345 / -39
```

独立核对：

| 核对点 | 实测 |
|---|---|
| 产品源码是否被本验收改动 | `git diff` **为空**；`git status --porcelain` 与验收开始时一致（仅原有未跟踪文档与 `halcon test/`） |
| 新增源码 | `src/halcon_mcp/runtime/inspector.py`（1342 行）、`controller.py` 新增 `inspect/release_objects`、`worker.py` 的 `_inspect_job`、`tools.py` 的 `inspect_runtime/release_runtime_objects`、`runtime_mcp_server.py` 五工具、`cli/main.py` 的 `runtime inspect/release` 与 `--capture-*` |
| 知识 MCP 是否被动过 | `import halcon_mcp.server.mcp_server` 后 `'halcon' in sys.modules is False`；`import halcon_mcp.cli.main` 后仍为 `False` |
| 工具数量 | Runtime `tools/list` = `validate_hdevelop` / `run_hdevelop` / `get_run_variables` / `inspect_runtime` / `release_runtime_objects`（**5**）；知识 MCP = 7 |
| 执行能力是否默认获得 | 知识 MCP 的 7 工具中不含任何 runtime/执行工具 |

---

## 2. 验收环境（本轮独立采集）

```bash
.venv-runtime/Scripts/python.exe -c "import halcon; print(halcon.get_system('version'))"
# ['24.11']
.venv-runtime/Scripts/python.exe -V   # Python 3.12.10
.venv-runtime/Lib/site-packages      # halcon/, mvtec_halcon-24111.0.0.dist-info/
```

原始资料基线哈希（验收开始 / 结束两次采集**完全一致**）：

| 文件 | SHA-256 |
|---|---|
| `halcon test/detect_coins.hdev` | `0176a170654156600113f84526c6b40a2e40ed85ca5259ff7ec0b0501cebfdca` |
| `halcon test/test img.png` | `e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506` |
| `halcon test/detect_coins_result.png` | `8ffec712ac949df05421f6ed4ed01aa8d87070b4c8fad624fc3518d0b435f9d5` |

---

## 3. 独立验收方法与证据

**不复用开发方断言**：验收方自写 20 个探针（`tmp/m10-qa-logs/qa_*.py`），
所有真值由**原始 `halcon` 绑定**重新计算或由独立 Python 统计得出；`.hdev` 测试脚本
由探针**手写 XML**生成（不调用产品 `writers.hdevelop`），以避免「同一实现自证」。

| 脚本 | 覆盖 | 结果 |
|---|---|---|
| `qa_independent_probe.py` | T10-1/2/3/4/5/6/7/8/9/10 主链路 | 36 PASS / 2 FAIL |
| `qa_extra_probe.py` | 时间预算、全量释放、内存、五/七工具与 stdout | 9 PASS / 0 FAIL |
| `qa_d1d2_probe.py` | M9 D1a/D1b/D1c + D2 | 6 PASS / 0 FAIL |
| `qa_extra3_probe.py` | percentiles/histogram/entropy 与原始算子逐值比对 | 5 PASS / 0 FAIL |
| `qa_geom_probe.py` | circularity/bbox/points、XLD length/bbox | 4 PASS / 0 FAIL |
| `qa_mixed_probe.py` | T10-2 混合对象 | 见 §4.2 |
| `qa_domainpx_probe.py` | Domain 外像素、边缘/部分交叠 Region | 见 §4.5/§4.8 |
| `qa_charac_probe.py` / `qa_offset_probe2.py` / `qa_page_probe.py` | 预算与翻页缺陷定量复现 | 见 §5 |
| `qa_budget_nested_probe.py` / `qa_pixels_budget.py` | 嵌套分页容器与预算 | 见 §5.3 |
| `qa_mcp_e2e.py` | MCP 会话内 run→inspect→release→inspect | PASS |

关键命令（均可复现）：

```bash
# 开发方 e2e 复跑（不采信其结论，只作对照）
.venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py \
  --workdir tmp/m10-qa-logs/e2e-workdir --json tmp/m10-qa-logs/qa-e2e-evidence.json
# -> PASS 41 / FAIL 0 / SKIP 0（与开发方声明一致；但其断言未覆盖 §5 的翻页场景）

# 验收方独立探针
.venv-runtime/Scripts/python.exe tmp/m10-qa-logs/qa_independent_probe.py
# -> PASS 36 / FAIL 2（两个 FAIL 即 §5.1/§5.2）

# 全量回归
bash scripts/check.sh                                  # ALL CHECKS PASSED
.venv/Scripts/python.exe -m pytest -q                  # 523 passed, 4 skipped
PYTHONPATH=".venv-runtime/Lib/site-packages" \
    .venv/Scripts/python.exe -m pytest -q              # 549 passed
.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py --workdir tmp/m10-qa-logs/m9-regress
# -> PASS 20 / FAIL 0 / SKIP 0
```

---

## 4. 逐项验收明细

### 4.1 T10-1 硬币 Region —— **PASS**

真值来源：验收方用原始绑定独立重跑 `mean_image(51,51) → dyn_threshold(5,'dark') →
closing_circle(2.0) → fill_up → opening_circle(1.0) → connection → select_shape`。

| 项 | 产品 | 独立真值 |
|---|---|---|
| `count` | 16 | 16 |
| `area[0..3]` | 1646, 1714, 1690, 1636 | 1646, 1714, 1690, 1636（**逐项相等**） |
| 面积范围 | 1592–1740 | 1592–1740 |
| 中心 16 组 | — | **`max_delta = 0.000e+00`** |
| `circularity` 16 项 | — | `max_delta = 0.00e+00` |
| `bbox[0]` | `[27, 69, 72, 113]` | `[27, 69, 72, 113]`（顺序 `[row1,column1,row2,column2]`） |

### 4.2 T10-2 混合对象与 `allowed_metrics` —— **PASS**

一个 run 内同时捕获 `Con`(XLD)/`Cross`(XLD)/`Img`(Image)/`Reg`(Region) 与
`Nums`/`Str`(HTuple)：

| 对象 | 实际类型 | `allowed_metrics` | 请求不适用指标 |
|---|---|---|---|
| `Img` | image | `size/type/channels/domain/pixels` | `area` → `unsupported_metrics=['area']` |
| `Reg` | region | `count/area/center/circularity/bbox/points` | `size` → `['size']` |
| `Con` | xld | `count/length/bbox/contours` | `area` → `['area']` |
| `Nums` | tuple | `length/types/items` | `area` → `['area']` |

不适用指标**不会**出现在对象项里（无编造值）；`object_type="region"` 查 Image →
`type_mismatch`。XLD 长度与独立折线计算一致（27.58623440651072 / 13.890756818834602），
bbox 与 `smallest_rectangle1_xld` 完全一致，亚像素点保持 float。

### 4.3 T10-3 大 Tuple / 多对象 / 预算 —— **FAIL**

通过的子项：

| 子项 | 实测 |
|---|---|
| 1 万元素 Tuple，`limit=5` | `length=10000`、`returned=5`、`truncated=true`、`next_offset=5`、整体 1522 B |
| 30 万元素 Tuple | `stored_length=200000`、`store_truncated=true`，并给出「超出部分无法事后检索」说明 |
| 1000 Region，`limit=3, offset=10` | `count=1000`、索引 `[11,12,13]`、`next_offset=13` |
| 默认 `detail=summary` | 单对象 1992 B，不含点集，不撑满上下文 |

失败的两个子项见 §5.1（预算按字符计）与 §5.2（裁剪后分页元数据未更新）。

### 4.4 T10-4 生命周期 —— **PASS**

| 场景 | 实测 |
|---|---|
| 跨 run 引用 `run_other:Box` | `cross_run_reference` |
| 显式释放（单 run） | `status=expired, reason=released` |
| 显式释放（全部，`run_id=null`） | `released_count=2, remaining_runs=[]`，旧引用 `reason=released` |
| 未声明 capture | 结构化拒绝（`object_not_found` + `available=[]`），不编造 |
| LRU 逐出 | 第 5 个持引用 run → 最早的 `reason=evicted` |
| 外部强杀 Worker | 进程消失；下一次 run 自动重启成功 |
| 重启后的旧引用 | `reason=worker_restarted`；新 run 引用照常可用 |
| 40 次运行 + 释放 | 叶子进程工作集 262344 → 262460 KB（**+116 KB**）；另一轮 255628 → 255944 KB（**+316 KB**） |

### 4.5 T10-5 位深与像素采样 —— **PASS**

| 用例 | 产品 | 真值 |
|---|---|---|
| byte (10,20)/(100,200)/(299,299) | 119 / 136 / 174 | `get_grayval` 同值 |
| uint2 | 0 / 1000 / 32768 / 65535 | 同 |
| real | 0.5 / −3.25 / 1.25 / 7.75 | 同（含负数与小数） |
| 越界 (300,0) | `pixel_out_of_range` + `width=300,height=300` | — |
| Domain 外像素 (0,0)/(90,90) | `value=200, in_domain=false` | `get_grayval` 同为 200 |

坐标约定在结果里显式声明（row 自上而下、column 自左向右、0 起）。

### 4.6 T10-6 已知样本统计 —— **PASS**

构造 10×10 已知灰度 + 2 个 Region（每个 25 像素），独立 Python 计算总体均值/总体方差：

| 指标 | 结果 |
|---|---|
| mean / stddev / variance / min / max / range / sample_count | 两项 Region 全部 `max_delta = 0.0`（容差 1e-9） |
| 方差定义 | 结果含 `variance_definition`：「Deviation（总体标准差，除以 N）；variance = Deviation²」 |
| 算子来源 | `sources` 逐项给出 `halcon:intensity` / `intensity.deviation**2` / `min_max_gray(percent=0)` / `area_center(effective_region)` |

与开发方声明的「Deviation 是总体标准差」结论**一致**（我用独立 Python 总体方差复算确认）。

### 4.7 T10-7 Image / 通道 —— **PASS**

`compose3(10/100/200)` + 4×4 Region：

| 请求 | 结果 |
|---|---|
| 不给 `channel` | `channel_required`（明确说明「不默认把多通道混合成灰度」） |
| `channel="all"` | `{1: 10.0, 2: 100.0, 3: 200.0}` 逐通道精确 |
| `channel=9` | `invalid_channel` |
| 只给 `region_ref` 不给 `image_ref` | `image_required`（**注意字段名为 `code`，见 §5.4**） |
| Region 对象检查 | 不要求 image_ref，`object_type=region` 正常 |

### 4.8 T10-8 Domain 与空结果 —— **PASS**

| 策略 / 场景 | `region_area` | `sample_count` | 均值 |
|---|---|---|---|
| `intersection`，Region 0..99 × Domain 20..79 | 10000 | **3600** | 42.0 |
| `region_only`，同一组合 | 10000 | **10000** | 42.0 |
| 部分交叠 10..30 × Domain 20..79 | 441 | **121** | 200.0 |
| 10×10 全在 Domain 外 | 100 | **0** | `null` + 说明 |
| 70..90 跨 Domain 边界 | 441 | **100** | 200.0 |
| 空 Region（`difference(All,All)`） | 0 | **0** | `null`，**不把 HALCON 的 0.0 当均值** |

`domain_policy` 在结果顶层与每个 item 内均回显。

### 4.9 T10-9 位深与信息完整性 —— **PASS**

| 项 | 产品 | 原始绑定真值 |
|---|---|---|
| uint2 mean / variance | 1551.609375 / 81492165.3630371 | **完全相同** |
| uint2 min / max | 0.0 / 65535.0 | 同 |
| real mean / min / max | 0.21875 / 0.0 / 2.0 | 同（含负数） |
| 非 byte histogram | `quantized=true`、`bins=256`、带 `quantization_note` | `gray_histo` 量化 |
| byte histogram | 与 `gray_histo` **逐 bin 相同**，`quantized=false`（累计 20 个 0 值） | 同 |
| uint2 entropy | `error.kind=unsupported_image_type`、`error_code=9001`、带改用建议 | 原始报 `#9001` |
| byte entropy | 1.1863137138648348 | `entropy_gray` 1.1863137138648348 |
| percentiles | `p50=123, p95=127`，`method=nearest_rank（不插值）` | 独立最近秩复算一致 |

### 4.10 T10-10 批量与预算 —— **FAIL**

通过的子项：

| 子项 | 实测 |
|---|---|
| 1000 Region 单请求（7 指标，`max_bytes=32768`） | 返回 42 项、`bytes_truncated=true`、`trimmed=['items']`、耗时 ~0.2–0.3 s |
| 昂贵指标按需 | 不请求 → `metrics` 里没有 `histogram`；请求 → `bins=256` + `p50/p95` |
| 时间预算（`time_budget_ms=1`） | `time_exceeded=true`，昂贵指标置 `null` 并带 `skipped_*` / `note`；放宽到 60 s 后同一请求全部算完 |
| 1000 Region 上下页对象索引不重叠（**未触发裁剪时**） | 500 + 500，`next_offset` 500 / `None` |

失败的子项见 §5.1、§5.2：**一旦发生预算裁剪，按 `next_offset` 翻页就无法取回全部对象**。

### 4.11 G10 —— **PASS（附缺陷）**

Agent 仅凭 `run_id` + `object_ref`（或 `region_ref` + `image_ref`）+ 指标名，即可取得：
对象计数/面积/中心/圆度/bbox/亚像素点、Image 尺寸/类型/通道/Domain/原始像素、HTuple
分页采样，以及 Region×Image 的 mean/stddev/variance/min/max/range/valid_pixel_count、
percentiles/histogram/entropy。全程未写 Python、未依赖 FastCtx。MCP 端到端
（`run → inspect → release → inspect`）在**同一服务会话**内成功，stdout 全部为合法 JSON-RPC。

但 §5.1/§5.2 的分页缺陷意味着：当结果被预算裁剪时，Agent 会**以为拿全了**。

### 4.12 M9 遗留 D1 / D2 复验 —— **PASS**

| 项 | 实测 |
|---|---|
| D1a 工具层 `iconic_inputs` | 手写 `.hdvp` → `status=ok`、`Count=[16]`、`applied_iconic_inputs.Image` 与传入路径一致 |
| D1b CLI `--iconic NAME=PATH` | rc=0、`Count=[16]` |
| D1c Procedure **输入** Image 作 image_ref | 3 个 Region 的 mean 87.7454 / 106.2048 / 97.3479（非空、互不相同） |
| D2 `serve` 退出清理 | 会话内 Worker **2 个** → 关闭 stdin 2 s 后 **0 个**，rc=0 |
| D2 stdout | 3/3 行合法 JSON-RPC，诊断只在 stderr |

### 4.13 全量回归 —— **PASS**

| 项 | 结果 |
|---|---|
| `bash scripts/check.sh` | **ALL CHECKS PASSED**（deps / ruff / mypy / gate-self-test / pytest / mcp-sdk / cli 全 PASS） |
| `pytest -q`（无绑定） | **523 passed, 4 skipped**（4 项均为缺 `halcon` 的 skip） |
| `pytest -q`（`PYTHONPATH=.venv-runtime/Lib/site-packages`） | **549 passed** |
| `ruff check src tests scripts packaging` | `All checks passed!` |
| `mypy` | `Success: no issues found in 35 source files` |
| M9 E2E 回归 | **PASS 20 / FAIL 0 / SKIP 0** |
| 开发方 M10 E2E 复跑 | **PASS 41 / FAIL 0 / SKIP 0**（exit=0；其断言未覆盖裁剪后的翻页） |
| 知识 MCP 七工具 / Runtime 五工具 | 均为纯 JSON-RPC，无日志污染 |

---

## 5. 发现的问题（含独立复现）

### 5.1 【P1】`max_bytes` 按「字符数」而非「字节数」计，实际线上体积约为预算的 1.7–2 倍

- 位置：`src/halcon_mcp/runtime/contract.py:1185` `payload_bytes()`
  ```python
  return len(json.dumps(payload, ensure_ascii=False, allow_nan=False))
  ```
  `len()` 计的是**字符数**；且未计 `dumps_tool()` 的 `indent=2` 缩进与 UTF-8 多字节。
- 实测（`qa_charac_probe.py`，1000 个 Region）：

  | 模式 | `max_bytes` | 返回项 | `payload_bytes` | **实际发送文本** | 倍数 |
  |---|---|---|---|---|---|
  | 统计 | 131072 | 206 | 130568 | **173027 B** | 1.33× |
  | 统计 | 32768 | 42 | 32171 | **44454 B** | 1.38× |
  | 统计 | 1048576 | 1000 | 606551 | **795094 B** | 1.31× |
  | 对象 | 131072 | 858 | 131005 | **230983 B** | **1.76×** |
  | 对象 | 32768 | 208 | 32658 | **57236 B** | **1.75×** |

- 对照纯中文说明文本时差距更大（`qa_bytes_probe.py`：字符 23033 → 紧凑 UTF-8 23905 →
  `indent=2` 线上 44755）。
- 文档 `docs/runtime-mcp-interface.md` §2.4 写的是「结果 JSON **字节**上限」，
  开发方自测报告 §3.6 也写「用**真实序列化字节数**判定」——实测两者均不成立。
  因此 T10-3「大小上限生效」只能算**近似生效**：8 KiB 的预算可以发出 14 KiB，
  128 KiB 的默认预算可以发出 226 KiB 进 Agent 上下文。

### 5.2 【P1】预算裁剪 `items`/`objects` 后，`returned` / `truncated` / `next_offset` / `object_indices` 未同步更新 → 按 `next_offset` 翻页**静默丢对象**

- 位置：`contract.py:1216` `fit_budget()` 只改 `data[key]` 列表本身，不回写
  `inspector.py` 在裁剪前算好的分页元数据。
- 复现（`qa_offset_probe2.py`，900 个落在图内的 Region，`limit=500` 逐页翻）：

  ```
  统计模式 7 指标 · 默认预算 131072
    page1: off=0   got=211 last=211 next=500 trimmed=['items']
    page2: off=500 got=210 last=710 next=None trimmed=['items']
    collected=421 unique=421 missing=579  first_missing=[212,213,214,215]

  统计模式 7 指标 · max_bytes=32768
    page1: off=0   got=47 last=47  next=500 trimmed=['items']
    page2: off=500 got=46 last=546 next=None trimmed=['items']
    collected=93  unique=93  missing=907  first_missing=[48,49,50,51]
  ```

- 独立探针主链路（`limit=500`，`metrics=["mean"]`，默认预算）：
  `page1=474 → next_offset=500`、`page2=394 → null`，**共取回 868/1000，缺 132**
  （缺 475–500、895–1000）。
- 单请求时的元数据同样自相矛盾（`qa_meta_probe.py`，`max_bytes=32768`）：

  | 模式 | `returned` | 实际 `len(items/objects)` | `truncated` | `next_offset` | 实际丢掉 |
  |---|---|---|---|---|---|
  | 统计 | 1000 | 42 | `false` | `null` | 958 |
  | 对象 | 1000 | 208 | `false` | `null` | 792 |

  `object_indices` 仍列 1000 个索引，与返回的 42/208 项不一致。
- 影响：直接违反 T10-3「大小上限生效 + 只返回所请求页」与 T10-10「分页/截断正确」；
  对 Agent 是**静默数据丢失**——它无法从结果里看出「还有 958 个没拿到」。
- 为什么开发方自测没发现：其 e2e 与单测都在**未触发裁剪**的页上验证 `next_offset`
  （500+500 恰好各 ~122 KB 字符，未超 131072），而裁剪断言只检查 `bytes_truncated`
  与 `len(items) < 1000`，不检查裁剪后的 `next_offset` 是否可达。

### 5.3 【P2】嵌套分页容器无法被预算裁剪：超限时整块丢弃而非截断分页

- `fit_budget` 的 `_BUDGET_LIST_KEYS` 只认**顶层 list**；而 `tuple.items`、
  `image.pixels`、`region.points`、`xld.contours` 实际都是 **dict**（含自己的
  `offset/limit/returned/next_offset/items`），永远不会命中。
- 实测（`qa_pixels_budget.py`、`qa_nested_diag.py`）：

  | 场景 | 结果 |
  |---|---|
  | 800 个 pixels，`max_bytes=8192` | `pixels` 键**整块消失**，`oversized=true`，`dropped_for_budget` 列出 21 个键 |
  | 2000 点 XLD 轮廓，`max_bytes=8192` | 同上（`contours` 被丢弃） |
  | 1600 个 pixels，默认 131072 | 未裁剪（字符 96648 / 线上 170670 B） |

  即：**要么不裁（实际超预算），要么全丢**——没有「裁到分页内」的中间档。
- 影响：Agent 若为省上下文传小 `max_bytes` 取点集，会拿到空手而归且只能靠
  `dropped_for_budget` 猜到原因；不构成 T10 判定失败，但属实质可用性缺陷。

### 5.4 【P2】错误对象字段命名不一致：一半 `error.kind`、一半 `error.code`

| 场景 | 字段 | 值 |
|---|---|---|
| `image_required` | **`code`** | `image_required` |
| `invalid_argument`（detail 非法） | **`code`** | `invalid_argument` |
| `unsupported_metric` | **`code`** | `unsupported_metric` |
| `object_not_found` | `kind` | `object_not_found` |
| `type_mismatch` | `kind` | `type_mismatch` |
| `cross_run_reference` | `kind` | `cross_run_reference` |
| `object_index_out_of_range` | `kind` | `object_index_out_of_range` |
| `channel_required` / `invalid_channel` / `pixel_out_of_range` | `kind` | 同名 |

根因：`ContractError` 在工具层被 `_error(exc.kind, ...)` 转成 `{"code": ...}`，
而 Worker 返回的结构化错误走 `{"kind": ...}`。文档 `runtime-mcp-interface.md` §4.1
统一写成 `kind` 且给了 `error.code="runtime_disabled"` 的旧约定，两种并存。
影响：Agent 用 `error.kind` 判分支时会漏掉 `image_required`（M10.1 最常见的错误之一）。

### 5.5 【P3】`valid_pixel_count` 在两种路径下位置不一致

| 场景 | 顶层 `valid_pixel_count` | `metrics` 内 |
|---|---|---|
| 非空 Region（2500 像素） | **2500** | **缺失**（`metrics` 只有 `mean`） |
| 空 Region | 0 | **`null`**（存在） |

请求了 `valid_pixel_count` 时，非空结果的 `metrics{}` 里没有该键，与「每个 item 的
`metrics` 含所请求指标」的输出契约不符；空结果反而两处都有。

### 5.6 【P3】时间预算跳过的标注粒度不一致

`time_budget_ms=1`、`limit=200`：第 1 个 item 带 `skipped_histogram` /
`skipped_entropy`，其余 **199 个**只带通用 `{'note','skipped':'time_budget'}`；
`percentiles` 已置 `null` 但**没有任何 `skipped_percentiles` 键**（199 个）。
文档写「超时会把该指标置 null 并标注 `skipped_*=time_budget`」——实际只在部分对象上成立。

### 5.7 【P3】未声明 `capture` 的运行也占用 LRU 槽位

`qa_lru_probe.py`：先捕获 1 个 run，再跑 4 次**不捕获**的 run，原始引用即被
`evicted`。空 run 也进 `store_runs`。这与文档「LRU 超过 4 个 run」字面一致，
但让「无引用的运行」挤掉有价值引用，长会话中引用寿命远短于预期。

### 5.8 【P3，环境问题，非 M10 引入】CLI `--help` 在 cp950 控制台下崩溃

`halcon-mcp ... --help`（含 `--help` 本身、`hdev --help`）在未设置
`PYTHONIOENCODING` 时抛 `UnicodeEncodeError: 'cp950' codec can't encode ...`，rc=1；
设置 `PYTHONIOENCODING=utf-8` 后 rc=0。属终端代码页问题（`scripts/env.sh` 已统一
固定 UTF-8），不是 M10 引入的缺陷，仅记录以免后续误判。

---

## 6. 风险与 UNVERIFIED

| 项 | 状态 | 说明 |
|---|---|---|
| 多 Worker 并发 | **UNVERIFIED** | HDevEngine 是进程级 singleton（M8 结论沿用），当前串行；本阶段未测并发 |
| 非 24.11 的 HALCON / 非 Windows 平台 | **UNVERIFIED** | 仅在本机 24.11.1.0 + Windows 11 验证 |
| 知识库内容检索 | **UNVERIFIED（环境）** | 本机无 `data/knowledge.db`，`get_operator` 返回 `unavailable`；与 M10 无关，属既有环境状态 |
| 真实授权失败样本 | **UNVERIFIED** | 未构造 license 失败场景（M8/M9 同口径） |
| 跨进程对象引用 | 已知限制（非缺陷） | 引用不落盘、不跨进程；CLI 需 `runtime inspect --script`。文档 §3.8/§7 已写明 |
| LRU = 4 run | 已知限制 | 见 §5.7，空 run 也占槽位 |
| `percentiles` 为最近秩 | 已知限制 | 与 numpy 默认线性插值不同，结果内已标注 |
| `histogram` 256 档 | 已知限制 | 非 byte 为量化分布，`quantized=true` 已标注 |
| 不是强沙箱 | 已知限制 | `--allow-root` 只是路径边界，Worker 以当前用户身份运行 |

---

## 7. 放行结论

**M10 / M10.1 不予放行。**

理由（全部有独立复现）：

1. **T10-3 FAIL**：`max_bytes` 计字符不计字节，实际线上体积为预算的 1.31–1.76 倍；
   预算裁剪后 `returned/truncated/next_offset/object_indices` 与真实返回项不一致。
2. **T10-10 FAIL**：按 `next_offset` 翻页在裁剪场景下丢失对象（实测 421/868/93 而非 1000），
   且**没有任何字段提示丢失**。这是 Agent 无法自愈的静默数据缺失。

建议的最小修复（供开发方参考，本验收方不实施）：

1. `payload_bytes` 改为 `len(json.dumps(**compact**, ensure_ascii=False).encode("utf-8"))`
   并与 `dumps_tool` 的 `indent=2` 对齐（或直接以 `dumps_tool` 的字节数为唯一口径）。
2. `fit_budget` 裁剪列表后，回写 `returned = len(trimmed)`、
   `next_offset = offset + len(trimmed)`（小于总数时）、`truncated = True`、
   `object_indices = object_indices[:len(trimmed)]`；嵌套容器（`*.items`）同样处理。
3. 统一错误对象字段（建议一律 `error.kind`，`code` 作为兼容别名保留）。
4. `valid_pixel_count` 统一放进 `metrics{}`（空/非空一致）。

其余 8 项验收（T10-1/2/4/5/6/7/8/9）、G10、M9 D1/D2 回归、全量 pytest（两种环境）、
ruff、mypy、`scripts/check.sh`、M9 E2E、五/七工具 stdout 与原始资料只读，**全部 PASS**，
修复后复验可直接引用本报告，无需重跑。

---

## 8. 本次验收产物

- 本报告：`docs/runtime-acceptance/M10-acceptance.md`
- 证据（`tmp/` 已忽略，不入库）：`tmp/m10-qa-logs/`
  - `qa-independent-log.txt` / `qa-independent-evidence.json`（主链路 36 PASS / 2 FAIL）
  - `qa-e2e-log.txt` / `qa-e2e-evidence.json`（开发方 e2e 复跑 PASS 41）
  - `qa-extra-log.txt` / `qa-extra-evidence.json`（预算、释放、内存、五/七工具）
  - `qa-d1d2-log.txt` / `qa-d1d2-evidence.json`（M9 D1/D2）
  - `qa-extra3-evidence.json`、`qa-extra2-evidence.json`、`qa-mcp-e2e.json`
  - `qa-pytest-nobind.txt`、`qa-pytest-withbind.txt`、`qa-ruff.txt`、`qa-mypy.txt`、
    `qa-check-sh.txt`、`qa-m9-regress-log.txt`
  - 缺陷复现脚本：`qa_offset_probe2.py`、`qa_charac_probe.py`、`qa_page_probe.py`、
    `qa_meta_probe.py`、`qa_budget_nested_probe.py`、`qa_pixels_budget.py`、
    `qa_bytes_probe.py`、`qa_lru_probe.py`、`qa_skipann_probe.py`
