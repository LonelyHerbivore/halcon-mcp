# M11 开发与自测报告：Agent Viewport 持久窗口、原尺寸保真与滚轮式 Review

- 阶段：M11（Agent Viewport），P0
- 依据：`docs/agent-runtime-development-plan-v0.2.md` §M11 与验收条目 T11-V1..T11-V8 / G11
- 范围：`open_view` / `update_view` / `capture_view` 三工具、`view_id` 生命周期、
  原图尺寸与 center/zoom/pan/focus、`native_roi` 原坐标无损裁剪、display 最近邻
  放大与缩小重采样标记、双向坐标映射、Region/XLD/编号/alpha 图层开关；
  **不含** M12 参数扫描
- 日期：2026-10-24
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 /
  HALCON **24.11.1.0**（`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/
  `mvtec-halcon==24111.0.0`（`.venv-runtime`）/ `mcp 2.3.0`（`.venv`）
- 角色声明：本文由实现方（Worker A）撰写，是**自测**报告，**不是**独立验收结论。
  独立验收由后续验收方另行出具（本 Worker 不启动、不代写）。
- 证据目录：`tmp/m11-*`（`tmp/` 被 `.gitignore` 忽略）；可入库副本在
  `docs/runtime-acceptance/M11-*`。

---

## 0. 结论摘要

| 项 | 结果 |
|---|---|
| 工具数量 | **Runtime 8 工具**（原 5 + Viewport 3）；**知识 MCP 仍严格 7 工具**；原五工具 schema/行为**未改** |
| stdout 协议 | 两个 server 的 stdout **全程纯 JSON-RPC**（T11-V8h：`stdout_lines=10, non_protocol=0`） |
| T11-V1..V7 | **真实 HALCON 24.11.1.0 全部 PASS**（`tests/test_runtime_viewport_halcon.py` 7 项 + e2e 25 步） |
| T11-V8 | **PASS**（真实 MCP stdio 子进程，8 步 + 2 步基线/只读复核）；1 项 **UNVERIFIED**（视觉模型内部缩放） |
| 端到端 | `scripts/e2e_m11_viewport.py` → **PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1** |
| 修复回合（§8 四项必修） | **全部修复**；4 项新回归「失败前 4 failed → 成功后 4 passed」（见 §10） |
| 单测（无绑定） | **584 passed, 5 skipped**（skip 仅因 `.venv` 未装 `halcon`） |
| 单测（带绑定） | **621 passed, 0 skipped**（含修复回合新增 4 项 HALCON 回归） |
| 静态检查 | `ruff` 全通过；`mypy` 37 个源文件无问题 |
| 门禁 | `bash scripts/check.sh` → **ALL CHECKS PASSED** |

---

## 1. 这次做了什么

### 1.1 新增源码

| 文件 | 行数 | 作用 |
|---|---|---|
| `src/halcon_mcp/runtime/viewport_contract.py`（新） | 1040 | **纯逻辑契约层**（不导入 `halcon`）：`ViewGeometry` / `compute_geometry`、连续与整数两套双向坐标映射、`apply_zoom` / `apply_pan` / `clamp_center` / `fit_zoom_and_center`、`classify_fidelity`、图层 `default_layers` / `merge_layers`、三个 Request 模型、`linear_display_mapping` |
| `src/halcon_mcp/runtime/viewport.py`（新） | 1343 | **Worker 侧渲染**：`ViewStore`（LRU 8）、原坐标 `crop_rectangle1`、`zoom_image_size` 最近邻、Region outline/fill、XLD、质心编号、alpha 逐通道混合、PNG 落盘 + 解码后逐点往返校验、`real` 等类型的声明式线性映射 |

### 1.2 改动的既有文件

| 文件 | 改动 |
|---|---|
| `runtime/controller.py` | 新增 `view()`（统一派发 open/update/capture/close，作业落 `work/views/<job_id>/`）、`close_views()`；`_dispatch()` 增加 `result_name`；**`view()` 先把图像路径绝对化再授权检查**（见 §5 缺陷 1/2） |
| `runtime/worker.py` | 新增 `_VIEWS` / `view_store()` / `_view_job()`；`execute_job()` 增加 `kind="view"` 分支与 `result_path` 参数（PNG 落在本次作业目录的 `images/`） |
| `runtime/tools.py` | 新增 `open_view` / `update_view` / `capture_view` / `close_views` / `_view_call`；`Controller` Protocol 增加 `view()` |
| `server/runtime_mcp_server.py` | 新增三个 MCP 工具；`capture_view` 返回 **JSON 文本 + 真实 `ImageContent`**（`_capture_content`）；`INSTRUCTIONS` 补充 viewport 流程 |
| `cli/main.py` | 新增 `runtime view open\|capture` 及全部参数；`_parse_roi` / `_layer_overlays` / `_cmd_runtime_view` / `_report_view` |
| `tests/test_runtime_tools.py` | `RUNTIME_TOOLS` 改为 8 项；`_FakeController` 增加 `view()` |
| `tests/test_runtime_controller.py` | 假 Worker 支持 `kind="view"`；新增 2 项回归（相对路径绝对化、越界拒绝） |
| `docs/runtime-mcp-interface.md` | 新增 §2.7 / §2.8，更新工具计数与兼容边界 |
| `CHANGELOG.md` | 新增 M11 章节 |

### 1.3 新增测试与脚本

| 文件 | 项数 | 覆盖 |
|---|---|---|
| `tests/test_runtime_viewport.py`（新） | 41 | 几何/保真度/双向映射/状态/图层/请求校验/工具层透传/MCP schema（8 工具、知识 7 工具） |
| `tests/test_runtime_viewport_halcon.py`（新） | 7 | T11-V1..V7 的真实 HALCON 逐像素、位深、图层、focus、双 run 一致性 |
| `scripts/e2e_m11_viewport.py`（新） | 39 步 | T11-V1..V8 端到端（含真实 MCP stdio 子进程与工具轨迹） |

### 1.4 未改动

`pyproject.toml`、`uv.lock`、知识 MCP 的七个工具与 `serve` 行为、安装器、HALCON 安装目录、
`halcon test/` 原始资料（验收前后 SHA-256 一致）、系统环境变量、ACL/SID、Setup。

---

## 2. 可复现命令

```sh
# 0) 环境
cd "D:/Halcon MCP"

# 1) 静态检查
.venv/Scripts/python.exe -m ruff check src tests scripts        # All checks passed!
.venv/Scripts/python.exe -m mypy src                            # Success: 37 files

# 2) 全量单测（无 HALCON 绑定：.venv 里没有 halcon）
.venv/Scripts/python.exe -m pytest tests -q
#   -> 582 passed, 5 skipped

# 3) 全量单测（带真实 HALCON：把 .venv-runtime 的 site-packages 借给 .venv）
PYTHONPATH="$(pwd)/.venv-runtime/Lib/site-packages" \
    .venv/Scripts/python.exe -m pytest tests -q
#   -> 615 passed

# 4) M11 端到端（T11-V1..V8，写 JSON 证据）
PYTHONPATH="$(pwd)/.venv-runtime/Lib/site-packages" \
    .venv/Scripts/python.exe scripts/e2e_m11_viewport.py
#   -> PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1
#   -> 证据：tmp/m11-e2e/e2e-m11.json、tmp/m11-e2e/t11-v8-tool-trace.json

# 5) 工程门禁（依赖 + ruff + mypy + 门禁自测 + pytest + MCP SDK + CLI）
bash scripts/check.sh                                           # ALL CHECKS PASSED

# 6) CLI 手验（相对路径 + 自建视图，一条命令走完 open→zoom/pan→取图）
.venv/Scripts/python.exe -m halcon_mcp.cli.main --home tmp/m11-cli-home \
    runtime view capture --image "halcon test/test img.png" \
    --viewport-width 200 --viewport-height 150 \
    --zoom-factor 4 --pan-row 10 --pan-column 10 \
    --mode both --roi 100,120,199,219 \
    --allow-root . --runs-dir tmp/m11-cli-runs --json
```

入库证据（`docs/runtime-acceptance/`）：`M11-e2e-log.txt`、`M11-e2e-evidence.json`、
`M11-v8-tool-trace.json`、`M11-pytest.txt`、`M11-pytest-with-halcon.txt`、
`M11-ruff.txt`、`M11-mypy.txt`、`M11-check-sh.txt`。

---

## 3. 工具数量变化与兼容性证据

### 3.1 决策

需求原文写「Runtime 五工具」与「新增 open_view/update_view/capture_view」并存，存在歧义。
已向协调者确认，采用 **A 方案**：

> 原有 Runtime 五工具全部保留且既有 schema/行为保持兼容；新增三个独立 viewport 工具，
> 因此 Runtime 共 8 个工具；知识 MCP 仍严格保持 7 个工具。

### 3.2 证据

| 断言 | 证据 | 结果 |
|---|---|---|
| Runtime 恰 8 工具 | `tests/test_runtime_viewport.py::test_runtime_server_exposes_eight_tools`；e2e `T11-V8a` | `['capture_view','get_run_variables','inspect_runtime','open_view','release_runtime_objects','run_hdevelop','update_view','validate_hdevelop']` |
| 知识 MCP 恰 7 工具 | `tests/test_runtime_viewport.py::test_knowledge_server_still_has_seven_tools`；`tests/test_mcp_tools.py` | 7 个知识工具名全部一致 |
| 原五工具 schema 未变 | `git diff src/halcon_mcp/server/runtime_mcp_server.py` 只新增三个 `@server.tool` 与 `_capture_content`，未触碰原五工具定义 | 原五工具的参数/返回结构零改动 |
| 原五工具行为未变 | 全量回归 582/615 passed，M9/M10 用例全绿 | 无回归 |
| stdout 纯 JSON-RPC | e2e `T11-V8h`：真实 MCP 子进程 `stdout_lines=10, non_protocol=0` | 通过 |

`capture_view` 返回的 `ImageContent` 属于 MCP 协议内的 content block，**不是** stdout 上
额外打印的文本；JSON-RPC 帧本身仍完整且唯一。

---

## 4. 关键设计决定（全部有本机实测依据）

### 4.1 display 网格必须能整除，否则会产生假的重采样

几何计算取 `target = max(1, round(viewport / zoom))` 作为 ROI 尺寸，
显示尺寸取 `round(roi * zoom)`，因此：

- zoom=1 → ROI 尺寸 == 视口尺寸 → **严格 1:1**，不产生差一行/差一列的伪重采样；
- zoom 为整数倍 → 显示网格恰好是 ROI 的整数倍 → 每个显示像素唯一对应一个原始像素。

早期实现直接取 `viewport/zoom` 的浮点值再取整，实测出现过「显示高 176 而 ROI 180」
导致同一原始行被采样两次的情形，逐像素核对立刻暴露。改为「先定 ROI 再定显示」后，
T11-V3 的 ×1/×2/×4/×8 不一致像素数恒为 **0**。

### 4.2 整数采样映射必须与 HALCON `zoom_image_size` 完全一致

本机实测（`tmp/m11-probe/probe_v3.py` 等多轮探针）确认 HALCON 的 nearest 规则是

```
source = roi_origin + floor(display * roi_size / display_size)
```

而不是四舍五入或 `(display+0.5)*scale`。契约层把这条规则原样写进
`display_to_source()`，于是测试可以直接用它对每个显示像素反查原始坐标并与
`get_grayval` 比较——这就是 T11-V3 能给出「0 个不一致」的原因，而不是靠宽松容差。

连续映射（给交互用）另给一套像素中心约定：

```
source = roi_origin + (display + 0.5) * roi_size / display_size - 0.5
```

两套映射在结果里都声明，且连续映射与 `source_to_display_continuous` 互为精确逆变换
（实测浮点误差 < 1e-9）。

### 4.3 `fidelity` 是硬承诺，不是形容词

| 值 | 判定条件 | 实测证据 |
|---|---|---|
| `exact_native_1to1` | zoom == 1 且 ROI 未裁剪重采样 | T11-V1d / T11-V3a |
| `nearest_integer_upscale` | zoom 为整数倍 > 1 | T11-V2b / T11-V3a |
| `nearest_resampled_upscale` | 非整数倍放大（有采样点被跳过） | 单测 `classify_fidelity` |
| `nearest_resampled_downscale` | zoom < 1 | T11-V3c |
| `native_roi_linear_mapped` | 非 PNG 原生类型 | T11-V6d |

缩小图**永不**标注为原始无损；只有 `fidelity=exact_native_1to1` 且未叠加图层时，
显示图才与原图逐像素一致——这条写进 `coordinate_note`，由机器可读字段声明，
不依赖调用方读文档。

### 4.4 PNG 无损的判定标准是「解码后的像素与类型」

T11-V6 明确要求比较**解码后的像素与类型**而非文件哈希。实现因此：

1. `write_image(..., 'png')` 落盘；
2. 立刻 `read_image` 重新解码；
3. 比较尺寸/类型/通道数，并抽样最多 64 个点逐点比对，结果写进
   `roundtrip{pixels_equal, dtype_match, channels_match, method}`。

实测结论：

| dtype | 通道 | 结果 |
|---|---|---|
| `byte` | 1 | 无损（`decoded_dtype=byte`） |
| `byte` | 3 | 无损（通道数保留） |
| `uint2` | 1 | 无损（`decoded_dtype=uint2`，`0/1234/32768/65535` 等值不变） |
| `real` | 1 | `write_image` 报 **#9001** → 走声明映射 |
| `int4` / `int2` / `direction` | 1 | 同为 #9001 → 走声明映射 |
| 任意 | 2 / 4 | 报 **#9005** → 走声明映射 |

因此 `native_roi` 只在 `byte`/`uint2` 且 1 或 3 通道时给无损 PNG；其余返回
`ok=true` 的显示图 + `mapping{kind:"linear_minmax_to_byte", source_min, source_max,
lossless:false}`，并显式说明「这不是原始数值」。**绝不静默量化后声称无损。**

### 4.5 图层是渲染，不碰原始几何

每次 `capture_view` 都记录源对象的「签名」（Region 的逐项面积、XLD 的逐项浮点长度），
取图后再算一次并比对：

- T11-V4c：16 个 Region 面积逐项相等、16 条 XLD 浮点长度逐项相等 → `source_objects_unchanged=true`；
- T11-V4b：先开图层取图、再关图层取同一视野，与「从未开启图层」的渲染**逐点相同**（diff=0），
  证明没有残留画线；
- T11-V1c / T11-V7b：源 PNG / `.hdev` 的 SHA-256 前后一致。

`paint_region(..., [r,g,b])` 在 3 通道图上会把**所有通道**都设成最后一个分量（本机实测
三色全变蓝），因此实现改为「逐通道 `paint_gray` + `compose3`」，alpha 也按通道混合。

### 4.6 视图状态与对象引用同一套生命周期

视图表与 M10 的 `ObjectStore` 都只活在 Worker 进程内存里，共享 `WORKER_EPOCH`：

- Worker 重启 → `view_expired(reason=worker_restarted)`；
- 超过 `MAX_VIEWS=8` → LRU 淘汰，被淘汰的 id 列在 `evicted_views[]`；
- 未知 id → `view_not_found` + `known_views[]`。

这条语义在 MCP 会话内完全够用（同一 `runtime serve` 进程可连续 update/capture），
但 CLI 每条命令都是新进程——因此 CLI 在没有 `--view-id` 时会用
`--image/--image-ref` 在本次调用内自建视图再取图，并在错误信息里写清原因。

### 4.7 pan 的单位是显示像素

人手拖拽的直觉单位是屏幕像素，因此 `pan_row/pan_column` 按当前 zoom 换算：
`Δsource = Δdisplay / zoom`。实测两处：

- CLI 手验（zoom=1、viewport 200×150）：`--pan-row 10 --pan-column 10` 让中心从
  `(149.5, 149.5)` 精确变为 `(159.5, 159.5)`，ROI 同步平移 10 像素；
- e2e `T11-V2c0`（zoom=8）：`pan_row=40` 让中心 +5.0，而不是 +40。

两次连续 pan 的中心精确等于单次合计（`T11-V2c`），无累计漂移。

`center` / `pan` / `zoom` / `zoom_factor` / `focus` 的冲突一律 `invalid_request`：
`center` 与 `pan` 互斥、`zoom` 与 `zoom_factor` 互斥、`focus` 与 `center`/`pan`/`zoom`
互斥（focus 自己会算 zoom）。宁可报错，不猜调用方意图。

---

## 5. 开发期发现并修复的缺陷

| # | 缺陷 | 影响 | 处理 |
|---|---|---|---|
| 1 | `_check_allowed` 用相对路径与绝对根做 `relative_to` | CLI 传相对 `--image` 时合法路径被判「不在授权工作目录内」 | 先 `abspath` 再比较 |
| 2 | Worker 的 CWD 是 `work/`，相对图像路径在 Worker 侧解析 | 即使绕过授权检查也会变成「图像文件不存在」 | `RuntimeController.view()` 先 `resolve()` 再把绝对路径写进作业 |
| 3 | `runtime view capture` 只在给 `--zoom-factor/--center-row/--focus` 时才 update | **只给 `--pan-row/--pan-column` 会静默失效** | 任一视野参数（含 zoom/center_column/pan）都触发 update |
| 4 | `runtime view capture` 不给 `--view-id` 时把 `None` 送进 `CaptureViewRequest` | 报 `view_id 形式应为 view_<hex>: None` | 改为用 `--image/--image-ref` 在本进程内先 open |
| 5 | `float(smallest_rectangle1(...))` | `TypeError`（每个元素是 1 元组列表） | 增加 `_first()` 解包 |
| 6 | `paint_region` 三色全蓝 | 图层颜色错误 | 改逐通道 `paint_gray` + `compose3` |
| 7 | `_normalized_display` 经 `int4` 中转 | 缩放值错误 | 直接依赖 `convert_image_type(byte)` 的截断/四舍五入（实测 −5→0、300→255） |

缺陷 1/2 已各自补了回归测试（`tests/test_runtime_controller.py` 新增 2 项），
缺陷 3 由 CLI 手验与 e2e 覆盖。

---

## 6. 逐项验收（自测证据）

> 判定口径：**PASS** = 真实 HALCON + 可复现命令；**SKIP** = 本机条件不满足；
> **UNVERIFIED** = 本机无法证明，明确不声称。

### T11-V1 —— PASS

4000×3000 输入图，`native_roi` 宽高/逐像素/原图坐标完全一致，源文件 SHA-256 不变。

| 子项 | 证据 | 结果 |
|---|---|---|
| V1a 打开返回原图尺寸/dtype | e2e `T11-V1a` | `4000×3000, dtype=byte, channels=1, domain_area=12000000` |
| V1b 尺寸/逐像素/坐标一致 | e2e `T11-V1b`；`test_t11_v1_...` | `roi=(1200,1600)..(1799,2399) 800×600`，与 `crop_rectangle1` 解码后逐点比较 **mismatch=0** |
| V1c 源文件哈希不变 | e2e `T11-V1c`；`captured["source_file_unchanged"]` | SHA-256 前后一致 |
| V1d 1:1 标注正确 | e2e `T11-V1d` | `fidelity=exact_native_1to1` |

### T11-V2 —— PASS

| 子项 | 证据 | 结果 |
|---|---|---|
| V2a 连续 zoom ×2/×4/×8 中心不漂移 | e2e `T11-V2a` | 三次 zoom 后中心恒为 `(1500.0, 2000.0)` |
| V2b 可见范围含中心、ROI≈viewport/zoom | e2e `T11-V2b` | `roi=50×38`（zoom=16 下 800/16、600/16 取整），`nearest_integer_upscale` |
| V2c0 首次 pan 即按 zoom 换算 | e2e `T11-V2c0` | zoom=8 下 `pan_row=40` → 中心 +5.0（`1500.0 → 1505.0`） |
| V2c 两次累计精确相加 | e2e `T11-V2c` | 中心 `(1510.0, 1980.0)` == 期望（+5 两次、−10 两次） |
| 正反映射无累计偏移 | `test_t11_v2_zoom_pan_have_no_cumulative_drift` | 连续/整数两套映射往返误差 < 1e-9 |

### T11-V3 —— PASS

| 子项 | 证据 | 结果 |
|---|---|---|
| V3a 每个显示像素 == 正确原始采样值 | e2e `T11-V3a`；`test_t11_v3_...` | ×1/×2/×4/×8 不一致像素数 **0** |
| V3b 放大后再取 native_roi 仍逐点一致 | e2e `T11-V3b` | 无累计重采样 |
| V3c 缩小图标注为 display | e2e `T11-V3c` | `nearest_resampled_downscale` + 显式 note |

### T11-V4 —— PASS

| 子项 | 证据 | 结果 |
|---|---|---|
| V4a Region + XLD + 编号可见且被应用 | e2e `T11-V4a` | `regions/ xld/ indices` 三个回执齐全，`changed_px=46 > 0` |
| V4b 隐藏后无残留 | e2e `T11-V4b` | 与「无图层渲染」**diff=0** |
| V4c 原始 Region 面积 / XLD 浮点长度不变 | e2e `T11-V4c`；`test_t11_v4_...` | 逐项相等 |

### T11-V5 —— PASS

| 子项 | 证据 | 结果 |
|---|---|---|
| V5a 可逐对象 focus | e2e `T11-V5a` | 硬币 Region 16 个 |
| V5b focus(index=3) 命中 bbox 且铺满视野 | e2e `T11-V5b` | bbox `[71,145,116,190]`，中心 `(93.5,167.5)`，zoom 4.3478 |
| V5c 超范围/不存在明确报错 | e2e `T11-V5c` | `object_index_out_of_range` / `object_not_found` |
| V5d 非整数中心原样保留 | e2e `T11-V5d` | `(100.75, 200.25)` 未被取整 |
| V5e 边界 ROI 裁剪并标注 | e2e `T11-V5e` | `clipped_to_image=true` |

> 说明：focus 的中心取**bbox 中心**（不是质心）；质心在 `inspect_runtime` 里另给。
> 单测断言两者相差 ≤ 1 px。

### T11-V6 —— PASS

| 子项 | 证据 | 结果 |
|---|---|---|
| V6a 8-bit 灰度无损 | e2e `T11-V6a`；`test_t11_v6_...` | `size/dtype/channels/pixels_equal` 全 True |
| V6b 8-bit RGB 无损 | e2e `T11-V6b` | `channels=3`，像素相等 |
| V6c 16-bit 端到端 | e2e `T11-V6c` | `decoded_dtype=uint2`，`[0,1234,32768,65535]` 等值 |
| V6d real 不伪造无损 | e2e `T11-V6d` | `native_roi_linear_mapped` + `linear_minmax_to_byte(-2.5, 250.0)` |

### T11-V7 —— PASS

| 子项 | 证据 | 结果 |
|---|---|---|
| V7a 两次 run 同视口结果完全一致 | e2e `T11-V7a`；`test_t11_v7_...` | 坐标/倍率/ROI/像素全等 |
| V7b ROI 裁剪与渲染不改算法数据 | e2e `T11-V7b` | 两次 run 面积逐项一致 |

### T11-V8 —— PASS（8 步）+ 1 项 UNVERIFIED

真实 MCP stdio 子进程，**不写任何临时绘图 Python 代码**，只用工具完成 Review：

| 子项 | 结果 |
|---|---|
| V8a Runtime 8 工具 / 知识 7 工具 | PASS |
| V8b `run_hdevelop` 真实执行并捕获 Image/Region/XLD | PASS（`refs=['CoinsXld','Image','SelectedRegions']`） |
| V8c `open_view` 建立视图 | PASS（300×300，`image_ref` 源） |
| V8d `update_view(focus)` 定位第 1 个硬币 | PASS（`[27,69,72,113]`，zoom 4.3478） |
| V8e `update_view(zoom ×2 / pan)` | PASS（zoom 8.6957，中心 `(50.88, 90.08)`） |
| V8f 仅用 MCP 按原图坐标查像素 | PASS（`inspect_runtime` → `[108,89,95,91]`） |
| V8g `capture_view` 同时返回 JSON + 真实 PNG | PASS（`content_types=['text','image','image']`） |
| V8h stdout 纯 JSON-RPC | PASS（`stdout_lines=10, non_protocol=0`） |
| V8i 工具轨迹保留 | PASS（`M11-v8-tool-trace.json`，8 次调用可复核） |
| **视觉模型内部是否再次缩放** | **UNVERIFIED** |

UNVERIFIED 的理由：本机只能证明 MCP 传输的是**未缩放的 PNG 文件**（尺寸/像素可复核），
无法观测客户端/模型内部是否二次缩放。因此本报告**不声称**「视觉模型逐像素查看了全图」，
只声称「MCP 交付了未缩放的像素，Agent 可通过 `native_roi` + `inspect_runtime` 精确核对数值」。
这正是计划 §M11 第 6 条与 G11 的要求。

### G11 —— 达成（有边界）

- Agent 可在原始坐标上移动、放大、聚焦（V8a..V8g 全部由工具完成）；
- 原始数据与几何引用保真（V4c / V7b / 源文件哈希）；
- 不声称视觉模型逐像素看全图（V8 的 UNVERIFIED 显式保留）。

---

## 7. 已知风险与边界（不掩饰）

1. **视觉模型内部缩放不可验证**（见上）。这是客户端行为，不在本仓库可控范围。
2. **视图不跨进程**。Worker 重启后 `view_id` 失效；CLI 必须用 `--image/--image-ref`
   在单次调用内自建视图。这是与 M10 对象引用一致的既定设计，不是缺陷。
3. **`native_roi` 对非 PNG 原生类型不是无损数值**。`real`/`int4`/`int2`/`direction`
   与 2/4 通道图走 `linear_minmax_to_byte` 映射，返回值带 `lossless:false` 与
   `source_min/source_max`。需要原始数值时用 `inspect_runtime` 按坐标取。
4. **编号图层最多 64 个标签**（`MAX_INDEX_LABELS`），超出时显式 `truncated`。
   只画落在当前 ROI 内的对象，避免为不可见对象生成文本位图。
5. **单次取图像素上限 1600 万**（`MAX_CAPTURE_PIXELS`），超出直接
   `capture_too_large`，不截断、不偷偷改尺寸。PNG 体积上限 48 MB。
6. **图层位置在显示网格上做最近邻**：outline 线宽、文本都用显示分辨率栅格化后
   贴回，因此放大时线宽不随 zoom 变粗——视觉一致性该由 `line_width` 控制，
   而不是让几何随 zoom 变化。
7. **CLI `runtime view` 与 MCP 语义的差异**：MCP 会话可复用 `view_id`，CLI 不能。
   已在文档与错误信息里写明。
8. **`capture_view` 的 `ImageContent`** 依赖 `mcp 2.3.0` 的 `mcp.server.mcpserver.Image`；
   更早的 SDK 版本没有该类型，会退化为纯文本（`test_capture_tool_returns_text_only_when_no_image`
   覆盖该降级路径）。

---

## 8. 文件清单

新增：

```
src/halcon_mcp/runtime/viewport_contract.py
src/halcon_mcp/runtime/viewport.py
tests/test_runtime_viewport.py
tests/test_runtime_viewport_halcon.py
scripts/e2e_m11_viewport.py
docs/runtime-acceptance/M11-development.md        （本文）
docs/runtime-acceptance/M11-e2e-log.txt
docs/runtime-acceptance/M11-e2e-evidence.json
docs/runtime-acceptance/M11-v8-tool-trace.json
docs/runtime-acceptance/M11-pytest.txt
docs/runtime-acceptance/M11-pytest-with-halcon.txt
docs/runtime-acceptance/M11-ruff.txt
docs/runtime-acceptance/M11-mypy.txt
docs/runtime-acceptance/M11-check-sh.txt
```

修改：

```
src/halcon_mcp/runtime/controller.py
src/halcon_mcp/runtime/worker.py
src/halcon_mcp/runtime/tools.py
src/halcon_mcp/server/runtime_mcp_server.py
src/halcon_mcp/cli/main.py
tests/test_runtime_tools.py
tests/test_runtime_controller.py
docs/runtime-mcp-interface.md
CHANGELOG.md
```

---

## 9. 遗留建议（下一阶段，不在 M11 范围）

1. **M12 参数扫描**可复用 Viewport 的 `focus` + `native_roi` 做「同一枚硬币跨参数对比」，
   避免每次重新实现裁剪逻辑。
2. 若后续需要**跨会话视图**，可考虑把视图状态序列化到 `work/views/`（只存中心/zoom/
   图层，不存像素），重启后按需重建——但必须显式声明重建的是「视野」而非「像素」。
3. `real` 图的显示映射目前是 min/max 线性。若后续需要按物理量（如深度 mm）解释，
   应新增可选 `display_range` 参数，而不是改默认行为。

---

## 10. 修复回合（独立验收 §8 四项必修）

- 依据：`docs/runtime-acceptance/M11-acceptance.md` §5.1–§5.4 与 §8（**该报告只读，
  本回合未作任何修改**）
- 范围：仅修四项必修缺陷；M11 既有功能与 M9/M10 行为不变
- 证据目录：`tmp/m11-fix/`（可入库副本为 `docs/runtime-acceptance/M11-fix-*.txt`）

### 10.1 逐项修复

| # | 缺陷（验收原文） | 根因 | 修复 | 失败前 → 成功后 |
|---|---|---|---|---|
| 1 | 2/4 通道 capture 直接 `#9005`（§5.1，必须） | 判据写成 `channels <= 4`；HALCON `write_image(png)` 只接受 1/3 通道 | 新增 `PNG_NATIVE_CHANNELS=(1,3)` 与 `_display_ready()`：2ch 保留第 1 通道、4+ch 保留前 3 通道，返回 `display_mapping.kind="channel_reduced_to_png"`（`used_channels` / `channel_truncated` / `lossless=false`） | `test_fix1_...` FAIL → PASS |
| 2 | 错误 kind 不可达（§5.2，必须） | `execute_job` 把 `ContractError` 交给 `classify_runtime_error` 变成 `unknown`；`KIND_LAYER_REQUIRED` 只定义未抛出 | `execute_job` 先判 `isinstance(exc, ContractError)` 原样透传 `exc.kind`；`_draw_layers` 缺 `*_ref` 时抛 `layer_required` | `test_fix2_...` FAIL → PASS |
| 3 | 重启归因错成 `not_in_worker`（§5.3，必须） | Viewport 未传 epoch，纯内存表无法区分「重启」与「未知 id」 | controller 记录 `view_id → epoch` 并在后续调用注入 `expected_epoch`；Worker 比对后给 `view_expired(reason=worker_restarted)`；未知 id 给 `view_not_found(status=not_found, reason=not_in_worker)` | `test_fix3_...` FAIL → PASS |
| 4 | 全局 `alpha.value` 是 no-op（§5.4，必须） | `_draw_layers` 从未读取 `LAYER_ALPHA` | 把 `value` 当乘子：`effective = layer_alpha × global_alpha`，每个图层回执带 `alpha_breakdown`；无叠加层时不追加该条 | `test_fix4_...` FAIL → PASS |

第 5 项（空对象 focus 归因）与第 6/7 项（文档表述、`publish.py` mtime flake）属
**建议**级，本回合**未改动**，符合「仅修四项必修」的范围约束。

### 10.2 失败前 / 成功后证据

```sh
# 失败前：把产品源码暂存回退到提交 d95d1c6，只保留新测试
git stash push -- src/halcon_mcp/runtime/{viewport,viewport_contract,worker,controller}.py
PYTHONPATH="$(pwd)/.venv-runtime/Lib/site-packages" \
  .venv/Scripts/python.exe -m pytest tests/test_runtime_viewport_halcon.py -q \
  -k "fix1 or fix2 or fix3 or fix4"      # -> 4 failed, 7 deselected
git stash pop

# 成功后
PYTHONPATH="$(pwd)/.venv-runtime/Lib/site-packages" \
  .venv/Scripts/python.exe -m pytest tests/test_runtime_viewport_halcon.py -q
#   -> 11 passed（7 项 T11-V1..V7 + 4 项本次回归）
```

证据文件：`docs/runtime-acceptance/M11-fix-before.txt`（4 failed）、
`docs/runtime-acceptance/M11-fix-after.txt`（4 passed, 7 deselected）。

### 10.3 复跑统计（本机 HALCON 24.11.1.0）

| 命令 | 结果 |
|---|---|
| `.venv/Scripts/python.exe -m pytest tests -q` | **584 passed / 5 skipped**（skip 仅因 `.venv` 无 `halcon`） |
| `PYTHONPATH=".venv-runtime/Lib/site-packages" .venv/Scripts/python.exe -m pytest tests -q` | **621 passed / 0 skipped** |
| `ruff check src tests scripts` | All checks passed（exit=0） |
| `mypy src` | Success: no issues found in 37 source files（exit=0） |
| `bash scripts/check.sh` | **ALL CHECKS PASSED**（exit=0，9 项全 PASS） |
| `scripts/e2e_m11_viewport.py` | **PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1**（唯一 UNVERIFIED 仍是「视觉模型内部是否再次缩放」） |

> 关于门禁耗时：`check.sh` 单次约 3–4 分钟（含 deps / ruff / mypy / 门禁自测
> 57 s / 全量 pytest / MCP SDK / CLI）。中途一次 `check.sh` 因新测试里的
> `SIM108`（ruff 要求三元式）而 `[FAIL] ruff`，格式化后复跑为 `ALL CHECKS PASSED`。
> 另有一次全量（带绑定）出现 `test_index_publish.py::test_cleanup_keeps_live_temp...`
> 失败——这是验收报告 §5.7 已记录的**预存在 flake**，单独复跑即通过，两次
> 全量复跑均为 621 passed。

### 10.4 文档同步

- `docs/runtime-mcp-interface.md`：§2.7 增补 `view_not_found` / `reason` 语义、
  图层 `*_ref` 缺失即 `layer_required`、`alpha` 为全局乘子与 `alpha_breakdown`；
  §2.8 错误表增加「`kind` 一律透传」说明与 `reason` 列；`native_roi` 的非原生
  分支补 `channel_reduced_to_png` 表。
- `CHANGELOG.md`：新增「M11 修复回合」章节，逐条对应 §5.1–§5.4。

### 10.5 本轮仍不声称的事项

- **视觉模型内部是否再缩放**：仍为 UNVERIFIED（本机不可观测）。
- **多 Worker 并发 / SID / ACL / Setup / 安装目录**：按约束未触碰。
- **跨进程视图复用**：仍不支持，属既定设计（Worker 内存态）。

---

## 11. P1 小修：失败请求不得污染视图图层状态

- 依据：`docs/runtime-acceptance/M11-acceptance-r2.md` §5.1（P1，必修）。
  **该验收报告为只读，本回合未作任何修改。**
- 范围：仅 `capture` / `update` 的图层提交时序与一条回归测试；工具数量、
  协议输出、既有图层语义均未变。
- 证据目录：`tmp/m11-p1/`（入库副本 `docs/runtime-acceptance/M11-p1-*.txt`）

### 11.1 缺陷与根因

复验 §5.1 指出：`display` / `both` 取图时若 `layers` 里的 `regions` / `xld` /
`indices` 缺对应引用（`region_ref` / `xld_ref`），会被
`ContractError(kind="layer_required")` 正确拒绝；**但拒绝之前 `ViewState.layers`
已经被写入**（原 `capture_view` 先 `state.layers = merge_layers(...)`，再进
`_draw_layers` 校验），于是视图被永久卡在非法图层配置上——此后即使不发
`layers` 的普通 capture 也持续返回 `layer_required`，只能显式
`enabled=false` 才恢复。`update_view` 是同一写法，存在同样的问题。

根因是**校验时机晚于状态提交**：校验藏在渲染器内部，而渲染器只在校验通过后才
有机会失败，调用方已无「原状态」可回退。

### 11.2 修复方式（先验证后提交 + 异常回滚，双保险）

1. **把校验前移并复用**：`viewport_contract.py` 新增
   `LAYER_REQUIRED_REFS = {regions: region_ref, xld: xld_ref, indices: region_ref}`
   与公开函数 `validate_layers(layers)`；`_draw_layers` 与提交路径共用同一份规则，
   不会出现两套判据。
2. **先验证后提交**：`capture_view` 把本次 `layers` 合并进**局部变量**
   `candidate_layers` 并先 `validate_layers`，通过后才写 `state.layers`；
   校验失败直接返回 `ok=false / kind=layer_required`，并带
   `note="本次 layers 未写入视图状态；既有图层配置保持不变"`。
   `update_view` 同样先校验，失败时连 `center` / `zoom` 都不做部分更新。
3. **异常/失败回滚**：整次 capture 包在 `previous_layers = state.layers` 的
   保护里，`_capture_with_layers` 抛异常或返回 `ok=false`（ROI 越界、写盘失败、
   渲染拒绝等）时一律回滚。也就是说**任何失败请求都无副作用**，不只是缺 `*_ref`
   这一种。

成功路径语义不变：校验通过即写回 `state.layers`，后续 capture 继续沿用，
`layers` 的持久化行为与 M11 实现一致。

### 11.3 回归测试与失败前/成功后证据

新增 `tests/test_runtime_viewport_halcon.py::test_p1_rejected_layers_do_not_poison_the_view`：
用真 HALCON 跑 coin 流水线建视图，然后

1. 对 `regions` / `xld` / `indices` × `display` / `both` 逐个发缺 `*_ref` 的
   `layers`，断言 `kind == "layer_required"` 且消息里点名缺失字段；
2. **紧接着发一次不带 `layers` 的普通 capture，断言 `ok is True`**（这就是
   「视图没变砖」的直接症状）；
3. 断言 `view.layers[*].enabled` 仍为 `False`；
4. 发一次非法的 `update`（改 `layers` 同时改 `zoom`），断言同样被拒且视图不变；
5. 再发一次**合法**的 `regions` 图层更新，断言其在后续 capture 中真实生效
   （`applied["regions"]["ref"] == "SelectedRegions"`），再叠一层 `xld`
   （`applied["xld"]["ref"] == "CoinsXld"`），证明成功路径仍持久化。

```sh
# 失败前：仅回退产品源码到上一提交，保留新测试
git stash push -- src/halcon_mcp/runtime/viewport.py \
                  src/halcon_mcp/runtime/viewport_contract.py
PYTHONPATH="$(pwd)/.venv-runtime/Lib/site-packages" \
  .venv/Scripts/python.exe -m pytest tests/test_runtime_viewport_halcon.py -q \
  -k "p1"                                  # -> 1 failed（复现污染）
git stash pop

# 成功后
PYTHONPATH="$(pwd)/.venv-runtime/Lib/site-packages" \
  .venv/Scripts/python.exe -m pytest tests/test_runtime_viewport_halcon.py -q \
  -k "p1"                                  # -> 1 passed
```

失败前输出正是复验描述的症状：

```text
E  AssertionError: regions 缺 ref 被拒后普通 capture 仍应成功：
   {'kind': 'layer_required', 'message': 'regions 图层已开启但没有
   region_ref：无法确定画哪个 Region。…'}
```

证据：`M11-p1-before.txt`（1 failed）、`M11-p1-after.txt`（1 passed）。

### 11.4 复跑统计（本机 HALCON 24.11.1.0）

| 命令 | 结果 | exit |
|---|---|---|
| `pytest tests/test_runtime_viewport.py -q` | **48 passed** | 0 |
| `PYTHONPATH=.venv-runtime/Lib/site-packages pytest tests/test_runtime_viewport_halcon.py -q` | **12 passed** | 0 |
| `.venv/Scripts/python.exe -m pytest tests -q` | **584 passed / 5 skipped**（skip 仅因 `.venv` 无 `halcon`） | 0 |
| `PYTHONPATH=.venv-runtime/Lib/site-packages python -m pytest tests -q` | **622 passed** | 0 |
| `ruff check src tests scripts packaging` | All checks passed | 0 |
| `mypy src` | Success: no issues found in 37 source files | 0 |
| `bash scripts/check.sh` | **ALL CHECKS PASSED** | 0 |

> 过程中曾出现一次 `[FAIL] ruff`（新测试里残留未使用的 `import halcon as ha`），
> 删除后 ruff 与 `check.sh` 均恢复正常；另发现编辑测试文件时把行尾由 CRLF 改成
> LF，导致 `git diff` 出现 1800 行噪声，已恢复 CRLF，最终差异仅 86 行新增。

### 11.5 本轮明确未做的事

- 未修改 `M11-acceptance-r2.md`（只读验收报告）。
- 未运行 Setup、未改 HALCON 安装、未做 SID / ACL，未触碰多 Worker。
- 复验 §5.2（`layers` 是否应持久化的文档表述）与 §5.3（`roi` 改显示尺寸未同步
  文档）属**建议/既有偏差**，本回合按范围约束**未改动**，仍留在
  §9「遗留建议」项下。
- 七/八工具兼容与 stdout 纯协议未受影响（全量含 MCP SDK stdio probe 与 CLI 门禁）。
