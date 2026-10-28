# M11 独立验收报告：Agent Viewport

- 阶段：M11（Agent Viewport），P0
- 验收对象：提交 **`d95d1c6`**「M11: Agent Viewport 持久窗口、原尺寸保真与滚轮式 Review」
- 验收方：**Worker B（独立验收，全新会话）**
- 日期：2026-10-24
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 /
  HALCON **24.11.1.0**（`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/
  `.venv`（mcp 2.3.0，无 `halcon`）/ `.venv-runtime`（`mvtec-halcon==24111.0.0`）
- 验收方证据目录：`tmp/m11-acceptance/`（`.gitignore` 已忽略 `tmp/`）
- 角色边界：本报告**只做验收判定**，不修改 `src/`、产品测试、CLI、`CHANGELOG.md`
  与开发方报告；验收期 `git diff HEAD` 为空（无任何已跟踪文件改动）。

---

## 0. 验收结论摘要

| 项 | 判定 |
|---|---|
| T11-V1 原图坐标无损 ROI + 源文件哈希不变 | **PASS** |
| T11-V2 focus/zoom/pan 无累计偏移 | **PASS** |
| T11-V3 nearest 放大逐像素正确 + 缩小显式标注 | **PASS** |
| T11-V4 Region/XLD/编号图层可见、隐藏无残留、原几何不变 | **PASS**（定位正确性由验收方另行抽验） |
| T11-V5 focus 定位与边界/超范围/空对象/非整数中心处理 | **PASS**（空对象错误类别与文档不一致，见 §5.5） |
| T11-V6 PNG 按解码像素/类型判无损（8-bit 灰度/RGB、16-bit、real） | **PASS**（2/4 通道缺口见 §5.1） |
| T11-V7 两次 run 同视口一致 + ROI 不改算法数据 | **PASS** |
| T11-V8 真实 MCP 完成 Review + 工具轨迹 + stdout 纯 JSON-RPC | **PASS** |
| 视觉模型内部是否二次缩放 | **UNVERIFIED**（开发方与验收方一致保留） |
| Runtime 8 工具 / 知识 MCP 7 工具 / 旧五工具 schema 兼容 | **PASS** |
| view 生命周期（LRU、失效、关闭、Worker 重启） | **PASS（行为）**，失效 *原因* 归因与文档不符（§5.3） |
| M11 交付项 5「多通道/复杂 domain 给出带映射显示图」 | **FAIL**（2ch/4ch 直接失败，§5.1） |
| 错误契约（接口文档 §2.8 的 kind 表） | **FAIL**（§5.2，3 类 kind 实际不可达） |
| 全局 `alpha.value` 图层生效 | **FAIL**（no-op，§5.4） |
| 静态检查 ruff / mypy | **PASS** |
| 全量单测（带绑定 / 无绑定） | **PASS（无绑定）/ 614 passed + 1 预存在 flake（带绑定）** |
| `scripts/check.sh` 门禁 | **PASS** |

**总判定：不通过（建议退回 Worker A 修复后再验收）**。T11-V1..V8 条款本身全部可达标，
但 M11 交付项 5 的多通道子项与三条对外错误契约存在**可复现的失败/不实声明**，
属于「Agent 会据此误判能力」的问题，不能带病进入 M12。

---

## 1. 独立复跑的命令、退出码与统计

所有命令在 `D:/Halcon MCP`、提交 `d95d1c6` 下执行；证据文件已落 `tmp/m11-acceptance/`。

| # | 命令 | exit | 统计 / 结果 | 证据 |
|---|---|---|---|---|
| 1 | `.venv/Scripts/python.exe -m ruff check src tests scripts` | 0 | `All checks passed!` | `ruff.txt` |
| 2 | `.venv/Scripts/python.exe -m mypy src` | 0 | `Success: no issues found in 37 source files` | `mypy.txt` |
| 3 | `PYTHONPATH=.venv-runtime/Lib/site-packages pytest tests/test_runtime_viewport.py tests/test_runtime_viewport_halcon.py tests/test_runtime_tools.py tests/test_runtime_controller.py -q` | 0 | **112 passed** | `pytest-viewport-with-halcon.txt` |
| 4 | 同上，仅 `test_runtime_viewport*.py -v` | 0 | **53 passed**（41 纯逻辑 + 7 真实 HALCON 的 V1..V7 + 5 其它） | 会话输出 |
| 5 | `PYTHONPATH=... pytest tests -q`（带绑定，全量） | 1 | **614 passed, 1 failed**（`test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`，见 §5.7） | `pytest-full-with-halcon.txt` |
| 6 | `.venv/Scripts/python.exe -m pytest tests -q`（无绑定，全量） | 0 | **582 passed, 5 skipped**（skip 均因 `No module named 'halcon'`） | `pytest-full-no-halcon.txt` |
| 7 | `PYTHONPATH=... python scripts/e2e_m11_viewport.py --workdir tmp/m11-acceptance/e2e --json tmp/m11-acceptance/e2e-evidence.json` | 0 | **PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1** | `e2e-log.txt`、`e2e-evidence.json`、`e2e/` |
| 8 | `bash scripts/check.sh` | 0 | `ALL CHECKS PASSED`（deps / ruff / mypy / gate-self-test 8 passed / pytest 574 passed 5 skipped / mcp-sdk / cli） | `check-sh.txt` |
| 9 | `python -m halcon_mcp.cli.main --home ... runtime view capture --image "halcon test/test img.png" --viewport-width 200 --viewport-height 150 --zoom-factor 4 --pan-row 10 --pan-column 10 --mode both --roi 100,120,199,219 --allow-root . --runs-dir ... --json` | 0 | `ok=true`，center `(159.5,159.5)`，zoom 4，native ROI 100×100 `exact_native_1to1`，display 400×400 `nearest_integer_upscale`，`source_file_unchanged=true`，`source_objects_unchanged=true` | `cli-view.json` |
| 10 | 独立 MCP stdio 会话（`initialize` + `tools/list`，Runtime 与知识 server 各一次） | 0 | Runtime **8** 工具、知识 **7** 工具；`stdout_lines=2, non_protocol=0` | 会话输出 |
| 11 | 生命周期/错误路径探针（本报告 §4、§5 的复现） | — | 见各节 | `probe-*/` |

> 与开发报告的数字对照：582/5skip、e2e 38/0/0/1、check.sh、ruff、mypy **完全一致**；
> 唯一差异是带绑定的全量单测出现 1 个**与 M11 无交集**的偶发失败（§5.7）。

---

## 2. 逐条验收证据（T11-V1..V8 / G11）

判定口径：**PASS** = 验收方独立复跑、有命令与可复核输出；**SKIP** = 本机条件不满足；
**UNVERIFIED** = 本机无法证明，明确不作声称。

### T11-V1 —— PASS

独立 e2e（`tmp/m11-acceptance/e2e-log.txt` 第 4–7 行）：

- V1a：4000×3000 输入 → `width=4000, height=3000, dtype=byte, channels=1, domain_area=12000000`；
- V1b：`native_roi` = `(1200,1600)..(1799,2399)` 800×600，解码后与 `crop_rectangle1` 抽样逐点
  比较 **mismatch=0**，`roundtrip.pixels_equal=true`；
- V1c：源 PNG SHA-256 前后一致（`712a8ddf…`，本次独立运行生成的 4000×3000 素材），
  且回执 `source_file_unchanged=true`；
- V1d：`fidelity=exact_native_1to1`。

另由验收方手验（§1-#9，真实样图 `halcon test/test img.png`）：`native_roi` 100×100 且
`exact_native_1to1`，源文件与源对象均未变。

### T11-V2 —— PASS

- V2a：连续 `zoom_factor=2` 三次 → zooms `[2,4,8]`，center 恒为 `(1500.0, 2000.0)`（无漂移）；
- V2b：zoom=16 下 ROI `50×38` 且 `visible_roi` 覆盖中心，`nearest_integer_upscale`；
- V2c0：zoom=8 时首次 `pan_row=40` 使中心 +5.0（`1500.0 → 1505.0`），证明 pan 以**显示像素**为单位
  且第一次就按 zoom 换算；
- V2c：两次 `pan(40,-80)` 后中心 `(1510.0, 1980.0)`，与期望精确相等（`abs_tol=1e-9`）；
- 往返映射：`test_t11_v2_zoom_pan_have_no_cumulative_drift` 通过，连续/整数两套映射往返误差 < 1e-9。

### T11-V3 —— PASS

- V3a：zoom ∈ {1,2,4,8}，逐显示像素按
  `source = roi_origin + floor(display * roi_size / display_size)` 反查并与实际像素比较，
  **不一致像素数 0**（e2e 与单测两条独立路径都验证）；
- V3b：放大后再取 `native_roi`，与 `crop_rectangle1` 逐点一致，无累计重采样；
- V3c：zoom=0.5 → `fidelity=nearest_resampled_downscale`、`resampled=true`、
  `lossless_vs_source=false`，并带显式 note（不称原始无损）。

### T11-V4 —— PASS

- V4a：`regions/xld/indices` 三个回执齐全（各 16 个对象），抽样 `changed_px=46 > 0`；
- V4b：关图层后与「从未开启图层」的渲染**逐点相同（diff=0）**，`layers_included=false`；
- V4c：16 个 Region 面积逐项相等、16 条 XLD 浮点长度逐项相等，
  `source_objects_unchanged=true`。

验收方**额外抽验定位正确性**（开发报告未单列、计划 T11-V4 明确要求「定位正确」）：
用 `gen_rectangle1(R,50,60,120,140)` 做已知矩形，`mode=fill, color=[255,0,0], alpha=1.0`：

- 矩形内部 3 个采样点：图层图 `[255,255,255]`，无图层图 `[94,103,89]`；
- 矩形外部 3 个采样点：两图完全相同 `[122,99,156]`。
→ 叠加区域与几何位置精确对应，未溢出到矩形外。

### T11-V5 —— PASS（附 §5.5 的类别偏差）

- V5a：`SelectedRegions` 16 个对象，可逐对象 focus；
- V5b：`focus_index=3` → bbox `[71,145,116,190]`，中心 `(93.5,167.5)`，zoom `4.3478`，
  且 `visible_roi` 完整包含 bbox；
- V5c：`focus_index=9999` → `object_index_out_of_range`；不存在的 `focus_object_ref`
  → `object_not_found`；
- V5d：`center=(100.75,200.25)` 原样保留，未被取整；
- V5e：`center=(0,0)` 时 `native_roi.row1=column1=0`、`clipped_to_image=true`，ROI 不越界；
- 「空对象」：验收方实测**错误类别与文档不符**（§5.5），但**有明确结构化错误**，不静默成功。

### T11-V6 —— PASS（限于 byte/uint2 的 1 或 3 通道）

按计划要求比较**解码后的像素与类型**：

- 8-bit 灰度：`source_dtype=decoded_dtype=byte`、`size/channels_match`、`pixels_equal=true`（采样 64 点）；
- 8-bit RGB：`channels=3` 保留、像素相等；
- 16-bit 灰度：`decoded_dtype=uint2`，`[0,1234,32768,65535]` 等值不变；
- `real`：`write_image` 报 `#9001` → 返回 `fidelity=native_roi_linear_mapped`、
  `lossless=false`、`display_mapping{kind:linear_minmax_to_byte, source_min:-2.5, source_max:250.0}`，
  **未静默量化后声称无损**。

验收方另行确认 domain 保留：`reduce_domain` 后的 716 像素 domain，PNG 解码后 `area_center` 仍为 716，
`is_full_domain=false`、`lossless=true`、`pixels_equal=true`。

**但 2/4 通道不达标**（§5.1）：`byte/2ch`、`byte/4ch` 的 `capture_view` 直接 `ok=false`，
既没有无损 PNG，也没有接口文档承诺的 `linear_minmax_to_byte` 显示图。

### T11-V7 —— PASS

- V7a：同一脚本跑两次，同视口下 center/zoom/ROI/像素全等（`pixels_equal=true`）；
- V7b：两次 run 的 Region 面积逐项一致（`[1646,1714,1690,1636]…`），ROI 裁剪与图层渲染不改算法数据。

### T11-V8 —— PASS（8 步）+ 1 项 UNVERIFIED

验收方独立复跑 e2e 的 MCP 子进程路径（`e2e-log.txt` 第 30–38 行）：

| 子项 | 证据 |
|---|---|
| V8a | Runtime `['capture_view','get_run_variables','inspect_runtime','open_view','release_runtime_objects','run_hdevelop','update_view','validate_hdevelop']`；知识 7 工具 |
| V8b | `run_hdevelop` 真实执行并捕获 `['CoinsXld','Image','SelectedRegions']` |
| V8c | `open_view(image_ref=…)` → 300×300 视图 |
| V8d | `update_view(focus_index=1)` → bbox `[27,69,72,113]`，zoom `4.3478` |
| V8e | `update_view(zoom_factor=2)` + `pan(12,-8)` → zoom `8.6957`，center `(50.88,90.08)` |
| V8f | 仅用 `inspect_runtime` 按原图坐标查像素 → `[108,89,95,91]`（无临时 Python 绘图代码） |
| V8g | `capture_view` 返回 `content_types=['text','image','image']` |
| V8h | `stdout_lines=10, non_protocol=0`（验收方另跑 `initialize`+`tools/list`：`stdout_lines=2, non_protocol=0`） |
| V8i | 工具轨迹 8 次调用可复核（`tmp/m11-acceptance/e2e/t11-v8-tool-trace.json`） |

**UNVERIFIED：视觉模型内部是否再次缩放。** 本机只能证明 MCP 交付的是未缩放的 PNG
（尺寸与像素可复核），无法观测客户端/模型内部二次缩放。开发报告与本报告一致**不声称**
「视觉模型逐像素查看了全图」。

### G11 —— 达成（有边界）

Agent 全程可仅用 MCP 工具在原始坐标上聚焦/放大/平移并核对像素；原始对象与文件保真有
逐点与哈希证据；对「视觉模型逐像素」保持 UNVERIFIED。

---

## 3. 兼容性与协议边界

| 断言 | 验收方法 | 结果 |
|---|---|---|
| Runtime 恰 8 工具 | 真实 MCP `tools/list`（§1-#10）+ `test_runtime_server_exposes_eight_tools` | PASS |
| 知识 MCP 恰 7 工具 | 真实 MCP `tools/list` + `test_knowledge_server_still_has_seven_tools` | PASS |
| 旧五工具 schema 未变 | 用 AST 对比 `c981f1a` 与 `d95d1c6` 的 `@server.tool` 参数与返回注解 | 5 个既有工具签名**逐字相同**；仅新增 3 个 |
| 旧五工具行为未变 | 全量回归（无绑定 582 passed / 带绑定 614 passed 除 §5.7 的无关 flake） | PASS |
| stdout 纯 JSON-RPC | e2e V8h + 验收方独立会话 | PASS（`non_protocol=0`） |
| `capture_view` 的 ImageContent | V8g 三个 content block（text + 2 images），且 SDK 缺失时降级为纯文本（`test_capture_tool_returns_text_only_when_no_image`） | PASS |
| 绝对路径授权边界 | `test_view_resolves_relative_image_path_before_dispatch`、`test_view_rejects_image_outside_allowed_roots` | PASS |

验收方另核对**未跟踪文件边界**：`git status` 仅显示 `docs/*.md`（M7–M10 验收/计划）、
`docs/runtime-acceptance/M1x-*` 与 `halcon test/` 为未跟踪；本提交 `d95d1c6` **未把**
`halcon test/`、`tmp/`、HALCON 安装目录或任何 MVTec 资产纳入版本控制。
`halcon test/test img.png` SHA-256 = `e18532cf…`、`detect_coins.hdev` = `0176a170…`，
e2e 前后一致（`e2e-log.txt` 第 39 行「源文件只读」）。验收期间这两个文件与 `src/` 保持只读。

---

## 4. view 生命周期（验收方补充探针）

开发报告 §4.6 只给了设计描述，验收方在其外补了可执行验证（`tmp/m11-acceptance/probe-life/`）：

| 场景 | 观测 | 判定 |
|---|---|---|
| 连续 open 9 次 | 第 9 次回执 `evicted_views=['view_6d92ef5aab11']`、`views_open=8` | PASS（LRU=8 生效） |
| 被淘汰的 id 再 update | `ok=false`，`view_expired`，`reason=evicted` | PASS |
| 显式 `close_views(view_id)` | `closed=true`、`views_open` 递减；再 update → `view_expired(reason=released)` | PASS |
| 控制器关闭后新 Worker 用旧 id | `view_expired`，但 `reason=not_in_worker`（**不是** `worker_restarted`） | 行为 PASS，归因见 §5.3 |
| 已被捕获大图 + 小 `max_pixels` | `capture_too_large`，消息给出「提高 zoom / 给小 roi」 | PASS |
| 非法 `roi`（越界/顺序颠倒） | 结构化拒绝，但 `kind=unknown`（**不是** `roi_out_of_range`） | 见 §5.2 |
| capture 失败后视图是否还可用 | `update_view(zoom)` 仍 `ok=true` | PASS（失败不污染状态） |

---

## 5. 缺陷与不实声明（建议退回 Worker A）

> 以下每条均给出**精确复现方式**与**修复建议**；验收方未修改产品源码。

### 5.1 【FAIL】2 通道 / 4 通道图像无法出图，与交付项 5 和接口文档冲突

**现象**：`open_view` 成功（`channels=2/4`），随后任何 `capture_view`（`display`、`native_roi`、`both`）
都返回：

```json
{"ok": false, "status": "failed",
 "error": {"kind": "unknown", "message": "HALCON error #9005: Wrong number of image components for image output"}}
```

**根因**：`src/halcon_mcp/runtime/viewport.py` 用 `channels <= 4`（`_capture_native_roi` 第 1178 行、
`_write_png` 第 657 行、`_capture_display` 第 1219 行）当「PNG 原生」，但 HALCON `write_image`
只接受 **1 或 3** 通道（验收方实测：1ch OK、2ch `#9005`、3ch OK、4ch `#9005`）。
因此 2/4 通道既不走 `_normalized_display`，也会在 `_write_png` 抛错。

**影响**：M11 交付项 5 明确要求「real/int4/**多通道**或复杂 domain 无法作为普通 PNG 原样表达时，
另提供带映射元数据的视觉显示图」；接口文档 §2.7 也把「2/4 通道报 #9005」写成已处理路径。
实际是**整条 capture 失败**，Agent 拿不到任何图，也拿不到 `display_mapping`。

**复现**（已留证据）：`tmp/m11-acceptance/probe-ch/`、`probe-ch5/`
（`compose2`/`compose4` 的 Image 对象 → `open_view` → `capture_view`）。
对照：5 通道走 `_normalized_display`（`channels > 4`）反而 `ok=true`、
`fidelity=native_roi_linear_mapped`、`channel_truncated=true`。

**修复建议**：把「PNG 原生」判据从 `channels <= 4` 收紧为 `channels in (1, 3)`
（`PNG_NATIVE_CHANNELS = (1, 3)`），在 `_capture_native_roi` / `_capture_display` /
`_write_png` 三处统一使用；2/4 通道改走 `_normalized_display`（4 通道已按「取前 3 通道 +
`channel_truncated`」处理，2 通道需决定是取第 1 通道还是补成 3 通道，并在 `display_mapping`
里显式声明）。同时补一个 2ch/4ch 的真实 HALCON 用例，避免判据再次漂移。

### 5.2 【FAIL】接口文档 §2.8 的 3 个错误 kind 实际不可达

文档承诺的结构化归因，实际对外是 `kind=unknown`：

| 文档声称 | 实际（验收方复现） | 触发方式 |
|---|---|---|
| `roi_out_of_range` | `unknown` + 可读消息 | `capture_view(roi=[0,0,999,63])` / `roi=[10,10,0,0]` |
| `invalid_request`（未知图层键） | `unknown` | `layers={"bogus":{...}}` |
| `layer_required`（图层开但无 ref） | 不报错，返回 `skipped:"region_ref 未指定"` | `layers={"regions":{"enabled":true}}` |

**根因**：`ContractError` 在 `worker.execute_job()` 里被 `classify_runtime_error()` 吞成
`KIND_UNKNOWN`（`execute_job` 只对执行期异常做归因，没有把 `ContractError.kind` 透传）；
而 `KIND_LAYER_REQUIRED` 在 `viewport.py` 里**从未被抛出**（只定义、只导出）。

**影响**：Agent 依据文档写重试/纠错逻辑会落空；`layer_required` 更是「开了图层却没有任何提示地
什么都没画」，与「不静默忽略」的设计原则相悖。

**修复建议**：① 在 `execute_job` 的 `except` 中先判断 `isinstance(exc, ContractError)`，
直接把 `exc.kind` 写进 `failure.kind`（保留 message），不要再走分类器；
② `_draw_layers` 在 `enabled` 且缺 ref 时抛 `ContractError(kind=KIND_LAYER_REQUIRED)`，
或保留 `skipped` 但把 `ok` 标为 false 并在顶层 `error` 里说明——二者择一，但必须与文档一致；
③ 补 3 条断言 kind 的测试（现无）。

### 5.3 【不实声明】Worker 重启后的失效原因不是 `worker_restarted`

开发报告 §4.6 与接口文档 §2.8 都写「Worker 重启 → `view_expired(reason=worker_restarted)`」。
验收方实测：关闭控制器、重启新 Worker 后用旧 `view_id`，得到
`reason=not_in_worker`（因为 `ViewStore` 是纯内存，新进程里既没有条目也没有 `_expired` 记录）。

M10 的 `inspect_runtime` 之所以能给出 `worker_restarted`，是因为它带 `expected_epoch` 参数
并由 controller 注入；Viewport 路径**没有**传 epoch，所以永远拿不到这个原因。

**修复建议**：二选一，且同步文档：① 在 controller 的 view 作业里注入 `expected_epoch`
（与 M10 一致），viewpoint 侧比对后给出 `worker_restarted`；② 或者把文档改成
`reason ∈ {evicted, released, not_in_worker}`，删掉 `worker_restarted`。
`KIND_VIEW_NOT_FOUND` 同样是**定义未使用**（未知 id 统一返回 `view_expired`），需一并统一。

### 5.4 【FAIL】全局 `alpha.value` 图层是 no-op

接口文档 §2.7 图层表写 `alpha` 图层的 `value`「0..1，图层颜色与原图按像素混合」。
实测：同一视野、`include_layers=false`，仅把 `{"alpha":{"value":0.3}}` 从默认 1.0 改掉，
输出 PNG 的 SHA-256 **完全相同**（`probe-alpha2/`）。`_draw_layers` 从未读取 `LAYER_ALPHA`。

真正的混合只发生在 `regions`/`xld`/`indices` 各自的 per-layer `alpha` 上（这条已验证生效：
`alpha=1.0` 与 `0.5` 的输出哈希不同）。

**影响**：Agent 以为调了全局透明度，实际什么都没变；回执里还会把 `alpha.value=0.3` 原样回显，
形成「看起来生效」的假象。

**修复建议**：① 实现：把全局 `alpha.value` 作为 per-layer `alpha` 的乘子（或作为整图与原图的
混合系数）并补测试；② 或者删除该图层，从 `LAYER_KEYS` 与文档中移除，避免假开关。
若保留「预留」语义，至少要在回执里标 `effective=false` 并说明未实现。

### 5.5 【偏差】空对象 focus 的错误类别是 `type_mismatch`

计划 T11-V5 要求「空对象…有明确处理」。实测用 `gen_empty_obj` 或 `select_shape` 筛空后的
Region 做 focus，都得到：

```json
{"kind":"type_mismatch","message":"focus 只支持 region / xld 对象，'EmptyRegions' 是 other"}
```

原因：`inspector.classify_iconic` 对空对象的 `get_obj_class` 返回空元组，落进 `other` 分支，
于是根本走不到 `viewport._focus` 里那条 `count < 1 → object_not_found("不含任何对象")` 的分支。

**影响**：有结构化错误，不静默成功——**功能上可接受**；但错误语义误导（「类型不对」而非
「对象为空」），且 `viewport.py` 里那条空对象分支实际是**死代码**。

**修复建议**：`classify_iconic` 在 `classes` 为空时不要直接判 `other`，可回退为
`OBJECT_TYPE_REGION`（HALCON 空对象在 HDevelop 里常来自 Region 流程），或在 `_focus` 前
允许 `item.object_type == "other" and item.count == 0` 走空对象分支。补一条空对象用例。

### 5.6 【提示】`roi_override` 对 `display` 的影响未在文档写明

`capture_view(mode="both", roi=[...])` 时，`display` 尺寸 = `round(roi_size * zoom)`
（实测 81×71 对 `roi=[50,60,120,140]`、zoom=1）——即显式 ROI **同时改变 display 的视野**，
而不只是换 native_roi。接口文档写「`roi` 只对 `native_roi` 生效」，与实现不符。

**修复建议**：改文档（推荐，因为「display 跟随 ROI」在语义上更自洽），或让 `roi` 只作用于
`native_roi`。

### 5.7 【预存在 flake，非 M11 引入】`test_cleanup_keeps_live_temp_but_reports_dead_ones`

带绑定的全量运行出现 1 次失败；单独重跑 15 次，**6 次失败、9 次通过**（约 40%）。
断言是「旧式临时文件 `knowledge.db.build-1.db` 应被删除」，失败时该文件仍存在。

**根因（已定量确认）**：`publish.cleanup_stale_temp_files` 用
`entry.stat().st_mtime > cutoff`（`min_age_seconds=0` → `cutoff=time.time()`）判「太新」。
Windows 上文件 mtime 精度与 `time.time()` 的对齐会让 **mtime 比 `time.time()` 早读数时大
2.4e-7 秒**；验收方实测 300 次写入中有 33 次（11%）出现该正向偏差，测试因此偶发跳过删除。

**与 M11 的关系**：该测试与 `knowledge/publish.py` 在 `c981f1a → d95d1c6` 间**零改动**
（`git diff --name-only` 为空），属于**预存在**问题，不构成本次退回理由，但会污染门禁稳定性。

**修复建议**：把比较改为 `entry.stat().st_mtime >= cutoff - 1e-3`（或给 `cutoff` 留
1 ms 容差），或测试里先 `os.utime` 把 mtime 回拨。**不要**用「重试测试」掩盖。

---

## 6. 剩余风险（不影响本次判定，但需记录）

1. **视觉模型内部缩放不可验证**——客户端行为，不在仓库可控范围（与开发报告一致保留 UNVERIFIED）。
2. **视图不跨进程**——`view_id` 只在 Worker 会话内有效；CLI 每条命令自建视图。这是既定设计，
   但需要 Agent 侧明确「重启后必须重开视图」。
3. **`native_roi` 对非 PNG 原生类型不是原始数值**——`real/int4/int2/direction/2·4ch（现状失败）`
   需要 `inspect_runtime` 才能取原始值；修复 §5.1 后应统一为「带映射显示图 + `lossless:false`」。
4. **编号图层上限 64 个**（`MAX_INDEX_LABELS`），超出时 `truncated` 显式标注；只画 ROI 内对象。
5. **单次取图 1600 万像素上限 / PNG 48 MB 上限**，超出直接拒绝，不截断、不改尺寸。
6. **图层的线宽/文本在显示网格上栅格化**，放大时线宽不随 zoom 变粗（视觉一致性由 `line_width` 控制）。
7. **`capture_view` 的 ImageContent 依赖 `mcp 2.3.0`**；更早 SDK 退化为纯文本（有测试覆盖）。
8. **e2e 视觉正确性靠数值抽样**——e2e 对图层只证明「有像素变化 + 隐藏后 diff=0」；验收方补的
   已知矩形抽验覆盖了「定位正确」，但更复杂的 XLD 亚像素渲染仍是抽样级别，不是逐像素全图证明。

---

## 7. 验收期间的写入边界

- 已跟踪文件：**零改动**（`git diff HEAD` 为空；`git status` 仅未跟踪的 `docs/*.md`、
  `docs/runtime-acceptance/M1x-*`、`halcon test/`）。
- 新增（本报告）：`docs/runtime-acceptance/M11-acceptance.md`。
- 证据（被 `.gitignore` 忽略）：`tmp/m11-acceptance/`（`ruff.txt`、`mypy.txt`、
  `pytest-*.txt`、`e2e-log.txt`、`e2e-evidence.json`、`e2e/`、`cli-view.json`、`probe-*/`）。
- 未执行：`Setup`、HALCON 安装修改、GitHub 推送、Release 发布、Windows 多用户/SID/ACL 测试。

---

## 8. 建议的退回修复清单（按优先级）

| # | 项 | 位置 | 必须/可选 |
|---|---|---|---|
| 1 | 2/4 通道 capture 失败 → 走声明映射显示图 | `viewport.py` 三处 `channels <= 4` | **必须** |
| 2 | 错误 kind 透传（`roi_out_of_range` / `invalid_request` / `layer_required`） | `worker.execute_job` + `_draw_layers` | **必须** |
| 3 | 修文档或实现 `worker_restarted` / `view_not_found` 语义 | `viewport.py` / `controller.py` / 文档 | **必须**（二选一） |
| 4 | 全局 `alpha.value` 生效或删除 | `viewport.py` `_draw_layers` / 文档 | **必须**（二选一） |
| 5 | 空对象 focus 归因 | `inspector.classify_iconic` / `_focus` | 建议 |
| 6 | `roi` 是否影响 display 的文档表述 | `docs/runtime-mcp-interface.md` | 建议 |
| 7 | `publish.py` mtime 边界容差（预存在 flake） | `knowledge/publish.py` / 对应测试 | 建议（不阻塞 M11） |

修复完成后建议按本报告 §1 的命令原样复跑，并额外补 2ch/4ch、错误 kind、空对象、全局 alpha
四组用例；届时可直接以本报告 §2 的结构复核。

