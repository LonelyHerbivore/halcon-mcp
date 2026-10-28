# M11 独立复验报告 r2：Agent Viewport 修复回合

- 阶段：M11（Agent Viewport），P0
- 复验对象：提交 **`43403b2`**「M11 修复: 独立验收 §8 四项必修（2/4 通道、错误 kind、
  生命周期归因、全局 alpha）」，含初版 `d95d1c6`
- 复验方：**Worker B（全新会话独立复验，全程未修改产品源码）**
- 日期：2026-10-24
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 /
  HALCON **24.11.1.0** / `.venv`（mcp 2.3.0，无 `halcon`）/
  `.venv-runtime`（`mvtec-halcon==24111.0.0`）
- 证据目录：`tmp/m11-acceptance-r2/`（`tmp/` 已被 `.gitignore` 忽略）
- 写入边界：`git status --porcelain --untracked-files=no` 为**空**（零跟踪文件改动）；
  本报告是唯一新增的跟踪路径

---

## 0. 复验结论摘要

| 项 | 判定 | 证据 |
|---|---|---|
| 修复①：2/4 通道 capture 不再 `#9005`、降通道显式声明 | **PASS** | §2.1、`probe-log.txt` |
| 修复②：`ContractError.kind` 原样透传（`roi_out_of_range`/`invalid_request`/`layer_required`） | **PASS** | §2.2、`probe-log.txt` `probe2-log.txt` |
| 修复③：`worker_restarted` 与 `view_not_found`/`not_in_worker` 分离 | **PASS（首次调用）**，重复调用归因 **UNVERIFIED** | §2.3、§5.5 |
| 修复④：全局 `alpha.value` 真实改变像素（乘子） | **PASS** | §2.4、`probe2-log.txt` |
| T11-V1..V8（真实 HALCON 24.11.1.0 E2E） | **PASS**（V8 视觉模型内部缩放 **UNVERIFIED**） | §3、`e2e-log.txt` |
| Runtime 8 工具 / 知识 7 工具 / stdout `non_protocol=0` | **PASS** | §4、`mcp-log.txt` |
| viewport 单测（无绑定 / 带绑定） | **PASS**（48 / 118） | §4 |
| 全量 pytest（无绑定 / 带绑定） | **PASS**（584 passed 5 skipped / 621 passed） | §4、§5.6 |
| ruff / mypy / `bash scripts/check.sh` | **PASS**（exit 0 / exit 0 / exit 0） | §4 |
| 旧五工具 schema 逐字未变 | **PASS**（AST 对比 `c981f1a` vs `43403b2`） | §4 |
| **新发现**：`layer_required` 被拒后视图状态被污染（仅 display 系模式） | **FAIL（P1，建议立即修）** | §5.1、`probe5-log.txt` |

**总判定：四项必修全部达标，M11 修复回合通过复验。** 但复验方额外发现 1 个
**由修复②引入的副作用**（§5.1）：一次缺 `*_ref` 的 display capture 被拒后，该请求的
图层配置已写入 `ViewState`，导致此后每次 `display` / `both` capture 都继续失败，
直到显式发一次 `enabled=false`。这**不推翻**四项修复的达成，也不影响 T11-V1..V8，
但会让 Agent 在收到一次参数错误后把视图「用废」，建议作为 M12 的前置小修（改动约 5 行）。

---

## 1. 独立复跑命令、退出码与统计

全部命令在 `D:/Halcon MCP`、提交 `43403b2` 下执行；`source scripts/env.sh` 先执行以
约束 TEMP/PYCACHE 到仓库内（与门禁一致）。

| # | 命令 | exit | 结果 | 证据 |
|---|---|---|---|---|
| 1 | `.venv/Scripts/python.exe -m ruff check src tests scripts` | 0 | `All checks passed!` | `ruff.txt` |
| 2 | `.venv/Scripts/python.exe -m mypy src` | 0 | `Success: no issues found in 37 source files` | `mypy.txt` |
| 3 | `.venv/Scripts/python.exe -m pytest tests/test_runtime_viewport.py -q` | 0 | **48 passed** | `pytest-viewport-unit.txt` |
| 4 | `PYTHONPATH=.venv-runtime/Lib/site-packages .venv/Scripts/python.exe -m pytest tests/test_runtime_viewport.py tests/test_runtime_viewport_halcon.py tests/test_runtime_tools.py tests/test_runtime_controller.py -q` | 0 | **118 passed** | `pytest-viewport-with-halcon.txt` |
| 5 | 同 #4，全量 `pytest tests -q`（带绑定） | 0 | **621 passed** | `pytest-full-with-halcon.txt` |
| 6 | 全量 `pytest tests -q`（无绑定），首跑 | 1 | **583 passed, 1 failed, 5 skipped**（预存在 flake，§5.6） | `pytest-full-no-halcon.txt` |
| 7 | 同 #6 重跑 | 0 | **584 passed, 5 skipped** | `pytest-full-no-halcon-rerun.txt` |
| 8 | `PYTHONPATH=... .venv/Scripts/python.exe scripts/e2e_m11_viewport.py --workdir tmp/m11-acceptance-r2/e2e --json tmp/m11-acceptance-r2/e2e-evidence.json` | 0 | **PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1** | `e2e-log.txt`、`e2e-evidence.json`、`e2e/` |
| 9 | `bash scripts/check.sh` | 0 | `ALL CHECKS PASSED`（deps / ruff / mypy / gate-self-test 8 passed / pytest 576 passed 5 skipped / mcp-sdk / cli） | `check-sh.txt` |
| 10 | 真实 MCP stdio（Runtime 与知识各一次 `initialize`+`tools/list`） | 0 | Runtime **8** 工具、知识 **7** 工具、`non_protocol=0` | `mcp-log.txt`、`mcp/mcp-results.json` |
| 11 | 独立探针：四项修复 + 错误 kind + 生命周期 + alpha | 1 | 原始输出 **35 PASS / 2 FAIL**（1 项是 §5.1 的真实缺陷，1 项是 alpha 探针的状态串扰，见 §2.4 末尾） | `probe-log.txt`、`probe/probe-results.json` |
| 12 | 独立探针：状态污染与 alpha=0 精确对照 | 1 | **6 PASS / 1 FAIL**（即 §5.1 缺陷） | `probe2-log.txt`、`probe2/probe2-results.json` |
| 13 | 独立探针：污染触发面 + `roi`→display 语义 | 0 | **5 PASS / 2 FAIL**（§5.1、§5.3） | `probe3-log.txt`、`probe3/probe3-results.json` |
| 14 | 独立探针：空对象 focus、`capture_too_large` | 0 | **5 PASS / 1 FAIL**（§5.4） | `probe4-log.txt`、`probe4/probe4-results.json` |
| 15 | 独立探针：污染范围（regions/xld/indices × display/native_roi） | 0 | 原始输出 **2 PASS / 4 FAIL**；其中 3 个 FAIL 是 §5.1 的真实缺陷，第 4 个 FAIL 是探针**错误预期**（它假定 `native_roi` 也会被污染，实测不会被污染） | `probe5-log.txt`、`probe5/probe5-results.json` |

> 与开发报告 §10.3 的数字对照：621 passed、e2e 38/0/0/1、`check.sh`、ruff、mypy
> **完全一致**；无绑定全量首跑出现 1 次预存在 flake（§5.6），重跑 584 passed 与开发
> 报告一致。

---

## 2. 四项必修逐条复验

判定口径：**PASS** = 复验方独立复跑、有命令与可复核输出（不依赖开发方测试）；
**UNVERIFIED** = 本机无法证明，明确不作声称。

### 2.1 修复①：2/4 通道 capture 不再整条失败 —— PASS

复现素材：`compose2` / `compose4` 生成的 byte 2ch/4ch TIFF（PNG 写不出，只能 TIFF 存）。

| 断言 | 实测 | 证据 |
|---|---|---|
| 2ch / 4ch `open_view` 成功并回显 `channels` | `channels=2` / `channels=4` | `probe-log.txt` |
| `display` / `native_roi` / `both` 三种 mode 全部 `ok=true`，`error=None` | 6/6 通过（此前均为 `#9005`） | 同上 |
| `native_roi.lossless=false`、`fidelity=native_roi_linear_mapped` | 2ch/4ch 均如此 | 同上 |
| `display_mapping.kind="channel_reduced_to_png"` + `used_channels` + `channel_truncated=true` | 2ch → `[1]`；4ch → `[1,2,3]` | 同上 |
| PNG 解码后通道 ∈ {1,3} | 2ch → 1；4ch → 3 | 同上 |
| 被保留通道逐点等于源通道（56 采样点） | 2ch/4ch 均 `True`（非占位色） | 同上 |
| `display` 分支同样声明映射且 `lossless_vs_source=false` | `preview_channels` = 1 / 3 | 同上 |
| 修复前的失败形态 | 开发方 `M11-fix-before.txt` 记录 `#9005` 4 failed | **仅引用开发方证据**——复验方未回退源码，未独立复核该 before 快照；本行不构成 PASS 依据 |

> 语义取舍记录：2ch 取第 1 通道、4ch 取前 3 通道属**产品决策**，实现与文档
> （`docs/runtime-mcp-interface.md` §2.7 表格）一致，且 `lossless=false` +
> `channel_truncated=true` + `note` 三处显式披露，未把「缺通道」伪装成无损。

### 2.2 修复②：错误 `kind` 原样透传 —— PASS

| 触发 | 期望 `kind` | 实测 | 消息质量 |
|---|---|---|---|
| `roi=[0,0,999,63]`（越界） | `roi_out_of_range` | ✅ | 给出合法区间约束 |
| `roi=[10,10,0,0]`（顺序颠倒） | `roi_out_of_range` | ✅ | 同上 |
| `layers={"bogus":{...}}`（未知图层键） | `invalid_request` | ✅ | 列出可用图层 |
| `layers.regions.enabled=true` 缺 `region_ref` | `layer_required` | ✅ | 消息含 `region_ref` 与两种纠正方式 |
| `layers.xld.enabled=true` 缺 `xld_ref` | `layer_required` | ✅ | 消息指向 `xld_ref`（不是笼统 regions） |
| `layers.indices.enabled=true` 缺 `region_ref` | `layer_required` | ✅ | 消息指向编号场景 |
| `layers.alpha.value=1.5` | `invalid_request` | ✅ | 指明 0..1 |
| `max_pixels=100` 对 64×48 图 | `capture_too_large` | ✅ | 给「提高 zoom / 给小 roi」建议 |
| `focus_index=9999` / 不存在对象 | `object_index_out_of_range` / `object_not_found` | ✅（e2e V5c） | — |
| 未知 `view_id` | `view_not_found` + `status=not_found` + `reason=not_in_worker` | ✅ | 带 `known_views[]` |

`probe-log.txt` 中「kind 图层缺 ref / xld / indices」三行早期显示为 `regions` 的
消息，是探针在**同一视图**上连续发 3 次请求、状态已被第一次污染所致；用干净视图
重测（`probe2-log.txt` D 行）三条消息分别正确指向 `xld_ref` / `region_ref`。

### 2.3 修复③：`worker_restarted` 与 `view_not_found` 分离 —— PASS（首次调用）

同一控制器内四个生命周期场景，全部由复验方独立触发（`probe-log.txt` 末段）：

| 场景 | 实测 | 判定 |
|---|---|---|
| 未知 id（本进程从未创建） | `kind=view_not_found`、`status=not_found`、`reason=not_in_worker`、带 `known_views` | PASS |
| `close_views(view_id)` 后再用 | `kind=view_expired`、`reason=released` | PASS |
| 第 9 次 `open` 触发 LRU | `evicted_views=[view_498cc…]`（正是第一个）、`views_open=8` | PASS |
| 被淘汰 id 再用 | `kind=view_expired`、`reason=evicted` | PASS |
| **`_kill()` 杀 Worker 后用旧 id** | `kind=view_expired`、`status=expired`、**`reason=worker_restarted`** | PASS（此前为 `not_in_worker`） |

**未覆盖项（UNVERIFIED，不声称）**：Worker 重启后对同一 `view_id` 的**第二次及后续**
调用是否仍报 `worker_restarted`。复验方原计划探针已按指示停止。代码层面可读出风险：
`controller.view()` 在 `status ∈ {expired, not_found}` 时把该 view 从 `_view_epochs`
弹出（`src/halcon_mcp/runtime/controller.py:774-780`），因此第二次调用不再携带
`expected_epoch`，按 `_require_view` 的分支会退化为 `view_not_found(reason=not_in_worker)`。
建议把该移除条件收窄为「仅 `not_found`，或视图已被重建」，让归因可重复（见 §6）。

### 2.4 修复④：全局 `alpha.value` 生效 —— PASS

用真实硬币 run（16 个 Region）在同一视图上做哈希与逐像素对照（`probe2-log.txt`、
`probe-log.txt`）：

| 断言 | 实测 |
|---|---|
| `alpha.value=1.0` 与默认一致 | 回执带 `{layer:"alpha", value:1.0, effective:true}` |
| `value=0.3` 改变像素 | sha `7a5359eb…` → `febaf565…`（不同） |
| `value=0.3` 与 `0.5` 可区分（乘子单调） | `febaf565…` ≠ `63eb57fa…` |
| `regions` 回执 `alpha_breakdown{layer,global,effective}` | `{1.0, 0.3, 0.3}` |
| `alpha=0`（显式 `enabled=true`）时叠层完全消失 | sha 与 `include_layers=false` **完全相同**（`53cb2c2e…`） |
| `enabled=false` 时按 1.0（等同默认） | sha 与 1.0 完全一致 |

> 复验方第一轮 `probe-log.txt` 里「alpha=0」一行 FAIL 是**探针自身**的状态串扰
> （前一次请求已把 `enabled` 置 false，`merge_layers` 只改 `value` 不改 `enabled`），
> 用干净视图重测（`probe2-log.txt`）为 PASS。该串扰恰好暴露了 §5.2 的图层持久化语义。

---

## 3. T11-V1..V8 复验（真实 HALCON 24.11.1.0）

`e2e-log.txt`：**PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1**，与开发报告一致。

| 条款 | 关键证据（复验方独立运行） | 判定 |
|---|---|---|
| T11-V1 原图坐标无损 ROI + 源哈希不变 | 4000×3000 → `native_roi` 800×600，`crop_rectangle1` 对比 mismatch=0；源 PNG sha 前后一致；`fidelity=exact_native_1to1` | PASS |
| T11-V2 focus/zoom/pan 无累计偏移 | zooms `[2,4,8]` 中心恒 `(1500,2000)`；首次 pan 即按 zoom 换算；两次 pan 精确等于期望 | PASS |
| T11-V3 nearest 逐像素 + 缩小显式标注 | zoom 1/2/4/8 反查不一致像素 **0**；zoom=0.5 → `nearest_resampled_downscale` | PASS |
| T11-V4 图层可见、无残留、原几何不变 | regions/xld/indices 各 16 对象、changed_px=46；隐藏后 diff=0；面积/长度逐项相等 | PASS |
| T11-V5 focus 定位与边界/超范围/非整数中心 | bbox `[71,145,116,190]`、zoom 4.3478、`object_index_out_of_range`、`clipped_to_image` | PASS（空对象归因见 §5.4） |
| T11-V6 PNG 按解码像素/类型判无损 | 8-bit 灰度/RGB、uint2 往返、real 线性映射声明 | PASS（2/4 通道由 §2.1 补齐） |
| T11-V7 两次 run 同视口一致 + ROI 不改数据 | 像素全等、两次 run 面积一致 | PASS |
| T11-V8 真实 MCP 完整 Review | 8 工具、`run_hdevelop` 真实执行、open→focus→zoom→pan→inspect→capture、`content_types=['text','image','image']`、`stdout_lines=10 non_protocol=0`、8 次调用轨迹 | PASS |
| 视觉模型内部是否二次缩放 | 只能证明 MCP 交付未缩放 PNG | **UNVERIFIED** |

e2e 的 V4a 回执行现在包含 `alpha` 图层条目（`applied` 中新增 `'alpha'`），与修复④一致。

---

## 4. 工具面、静态检查与门禁

| 断言 | 方法 | 结果 | 证据 |
|---|---|---|---|
| Runtime 恰 8 工具 | 真实 stdio `tools/list` | `capture_view, get_run_variables, inspect_runtime, open_view, release_runtime_objects, run_hdevelop, update_view, validate_hdevelop` | `mcp-log.txt` |
| 知识 MCP 恰 7 工具 | 同上 | `get_guide_links, get_operator, halcon_usage_guide, read_example, read_guide_section, search_examples, search_knowledge` | 同上 |
| stdout 纯 JSON-RPC | 两 server 各 `initialize`+`tools/list` | `stdout_lines=2, non_protocol=0`（各） | 同上 |
| 旧五工具 schema 逐字未变 | AST 对比 `c981f1a` vs `43403b2` 的 `@server.tool` 参数与返回注解 | 5 个**全部 SAME**；新增仅 3 个 | 会话输出 |
| ruff | `ruff check src tests scripts` | exit 0 `All checks passed!` | `ruff.txt` |
| mypy | `mypy src` | exit 0，37 源文件无问题 | `mypy.txt` |
| `scripts/check.sh` | 全门禁 | exit 0 `ALL CHECKS PASSED` | `check-sh.txt` |

---

## 5. 缺陷与风险（复验方新增发现 + 上轮未修建议项）

> 以下每条均给**精确复现方式**与**修复建议**；复验方未修改任何产品文件。

### 5.1 【FAIL / P1】`layer_required` 被拒后视图被永久污染（修复②引入的副作用）

**现象**：任一 `display` 模式的 `capture_view` 因缺 `*_ref` 被拒后，**此后每次
`display` / `both` 模式的 capture** 都以同一个 `layer_required` 失败（重跑 3 个图层
各 1 次，3/3 复现）；只有显式发一次 `layers.<layer>.enabled=false` 才恢复。
`native_roi` 模式与 `update_view` 不受影响（它们不经过 `_draw_layers`）。

**根因**（`src/halcon_mcp/runtime/viewport.py` `capture_view`，第 1164-1166 行）：

```python
if job.get("layers"):
    state.layers = merge_layers(base=state.layers, update=job["layers"])   # 先提交
...
payload["display"] = _capture_display(...)   # 由 _draw_layers 校验 *_ref 并抛 layer_required
```

校验发生在 `_draw_layers`，而 `state.layers` 在进入绘制前已被替换。抛错后
`regions.enabled=true, region_ref=None` 留在视图状态里，形成「视图变砖」。

**复现**（`tmp/m11-acceptance-r2/probe5-log.txt`，3/3 图层可复现）：

```sh
PYTHONPATH=".venv-runtime/Lib/site-packages" .venv/Scripts/python.exe \
  tmp/m11-acceptance-r2/probe_poison.py --workdir tmp/m11-acceptance-r2/probe5
# [FAIL] regions 缺 ref 被拒后，普通 capture 仍应成功 — after_kind=layer_required
# [FAIL] xld     缺 ref 被拒后，普通 capture 仍应成功 — after_kind=layer_required
# [FAIL] indices 缺 ref 被拒后，普通 capture 仍应成功 — after_kind=layer_required
# [FAIL] 污染同样影响 native_roi 模式 — status=ok
#        ↑ 这一行是探针的**错误预期**：实测 native_roi 不受影响（它不经过 _draw_layers）
# [PASS] update_view 不受影响（仍成功）
# [PASS] enabled=false 一次后持久恢复
```

同一现象可用 `probe_state.py` 的 C 行独立复核（`probe2-log.txt`）：
`bad_kind=layer_required` → 紧随其后的 `after_status=failed after_err=layer_required`。

**影响**：Agent 一次参数写错就丢失视图（需重开），与修复②「让纠错分支可达」的初衷
相反；且失败是**静默持久**的，容易误判为「视图坏了」。

**修复建议（约 5 行，两种择一）**：
1. **先验证后提交**（推荐）：把 `merge_layers` 的结果存到局部变量，调用一个新的
   `validate_layers(merged, store)`（把 `_draw_layers` 开头的 `*_ref` 校验抽出来）
   通过后再 `state.layers = merged`；
2. **失败回滚**：`previous = state.layers` 后提交，`except ContractError:` 时
   `state.layers = previous` 再上抛。

两种都要补一条回归：`缺 ref 被拒 → 再发普通 capture → 必须 ok`。

### 5.2 【文档不符】`layers` 参数并非「本次取图的覆盖」

`docs/runtime-mcp-interface.md:336` 写 `layers`「本次取图的图层覆盖（**不改变视图状态**）」，
但实现每次 capture 都写回 `state.layers` 并持久（开发方 `test_fix4` 也依赖这一持久性）。
复验方实测：先 `alpha.value=0.3` 再只发 `alpha.enabled=false, value=0.1`，后者仍保持
`enabled=false`（`probe-log.txt` 的 alpha=0 行即由此触发）。
**建议**：改文档为「本次取图的图层更新，会持久到后续 capture（与 `update_view` 的
layers 同义）」，或改为真正的临时覆盖（浅拷贝后再绘制）。这是**既有**偏差，非本轮引入。

### 5.3 【建议】`roi` 仍会改变 `display` 的尺寸，文档未同步

`docs/runtime-mcp-interface.md:334` 仍写「只对 `native_roi` 生效」。实测
（`probe3-log.txt`）：64×48 视口、`roi=[10,20,40,60]` 时 `display` 从 64×48 变为
**41×31**（= ROI 尺寸），`native_roi` 同为 41×31。上轮 §5.6 建议未修。
**建议**：改文档（推荐，语义更自洽）或让 `roi` 只作用于 `native_roi`。

### 5.4 【建议】空对象 focus 仍归因为 `type_mismatch`

`probe4-log.txt`：`gen_empty_obj` 得到的 `EmptyRegions` 做 `focus_object_ref` 时
`kind=type_mismatch`、消息「'EmptyRegions' 是 other」；计划 T11-V5 期望「空对象」有
明确处理，文档 §2.8 写 `object_not_found`「…或对象为空」。有结构化错误、不静默成功，
但语义误导，且 `viewport._focus` 的空对象分支仍是死代码。上轮 §5.5 建议项未修。
**建议**：`inspector.classify_iconic` 在 `classes` 为空时回退为 region，或在 `_focus`
前允许 `object_type=="other" and count==0` 走 `object_not_found`。

### 5.5 【UNVERIFIED / 建议】`worker_restarted` 归因只稳定一次（代码可读，未实测）

`controller.view()` 在 `status ∈ {expired, not_found}` 时弹出 `_view_epochs[view_id]`
（`src/halcon_mcp/runtime/controller.py:774-780`）。因此重启后**第二次**用同一 id
将不再带 `expected_epoch`，按 `_require_view` 会退化为
`view_not_found(reason=not_in_worker)`。复验方按指示停止新增探针，故标 UNVERIFIED，
不作失败判定。
**建议**：仅在 `status=="not_found"`（或视图被重建）时弹出，保留重启归因的可重复性；
补一条「连续两次调用都报 `worker_restarted`」的断言。

### 5.6 【预存在 flake，非 M11 引入】`test_index_publish` 的 mtime 边界

- 无绑定全量首跑：`1 failed, 583 passed`，失败项
  `test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`；
- 单独重跑 10 次：**1 次失败 / 9 次通过**（约 10%，与上轮 §5.7 记录的 40% 同源，
  概率随机器负载变化）；
- 全量重跑：`584 passed`（exit 0），`check.sh` 内 pytest 亦 `576 passed`。
- **与本提交无交集**：`git diff d95d1c6 43403b2 -- tests/test_index_publish.py
  src/halcon_mcp/knowledge/publish.py` **为空**。

**建议**（不阻塞 M11）：把 `entry.stat().st_mtime > cutoff` 改为带 1 ms 容差的比较，
或测试里先 `os.utime` 回拨 mtime；不要用重试掩盖。

### 5.7 仍保留的 UNVERIFIED 与既定风险

1. **视觉模型内部是否二次缩放**：本机不可观测，与开发报告一致**不声称**。
2. **视图不跨进程**：`view_id` 仅 Worker 内存有效，重启需重开（既定设计）。
3. **2 通道取第 1 通道 / 4+ 通道取前 3**：语义取舍已在文档与回执中声明，非默认无损。
4. **`native_roi` 对非 PNG 原生类型不是原始数值**：需 `inspect_runtime` 取原始值。

---

## 6. 若仍需修复：精确回退/修复清单

| # | 项 | 位置 | 级别 | 建议改动 |
|---|---|---|---|---|
| 1 | `layer_required` 被拒后视图被污染 | `runtime/viewport.py` `capture_view` 入口 | **P1（建议 M12 前置）** | 校验通过后再提交 `state.layers`，或 `except ContractError` 时回滚；补 1 条「拒绝后普通 capture 仍成功」的回归 |
| 2 | `layers` 持久化与文档不符 | `docs/runtime-mcp-interface.md:336` | P2（文档） | 改文案为「会持久到后续 capture」或改成浅拷贝临时覆盖 |
| 3 | `roi` 影响 display 尺寸 | `docs/runtime-mcp-interface.md:334` | P2（文档） | 与实现对齐（推荐改文档） |
| 4 | 空对象 focus 归因 | `runtime/inspector.py` / `viewport._focus` | P3 | 空 `classes` 回退 region，或 `other+count==0` 走 `object_not_found` |
| 5 | `worker_restarted` 归因可重复性 | `runtime/controller.py:774-780` | P3 | 收窄 epoch 弹出条件 + 断言连续两次归因 |
| 6 | `publish.py` mtime flake | `knowledge/publish.py` + 测试 | P3（不阻塞） | 1 ms 容差或 `os.utime` 回拨 |

复跑方式：§1 的 15 条命令原样执行即可对照本报告复核。

---

## 7. 复验期间的写入边界

- 已跟踪文件：**零改动**（`git status --porcelain --untracked-files=no` 为空；
  `git diff HEAD --stat` 为空）。
- 新增（本报告）：`docs/runtime-acceptance/M11-acceptance-r2.md`。
- 证据（`tmp/` 已被 `.gitignore` 忽略）：`tmp/m11-acceptance-r2/` 下
  `ruff.txt`、`mypy.txt`、`pytest-viewport-unit.txt`、`pytest-viewport-with-halcon.txt`、
  `pytest-full-no-halcon.txt`、`pytest-full-no-halcon-rerun.txt`、
  `pytest-full-with-halcon.txt`、`check-sh.txt`、`e2e-log.txt`、`e2e-evidence.json`、
  `e2e/`（含 `t11-v8-tool-trace.json`）、`mcp-log.txt`、`mcp/mcp-results.json`、
  5 组探针脚本（`probe_fixes.py`、`probe_state.py`、`probe_extra.py`、
  `probe_extra2.py`、`probe_poison.py`、`probe_mcp.py`）与 `probe*-log.txt`、
  `probe{1..5}/*-results.json`。
- 未执行：`Setup`、HALCON 安装修改、GitHub 推送、Release、Windows 多用户/SID/ACL。
- 未修改：`src/`、`tests/`、`scripts/`、CLI、`CHANGELOG.md`、`M11-development.md`、
  `M11-acceptance.md`（旧报告保持原样）。
