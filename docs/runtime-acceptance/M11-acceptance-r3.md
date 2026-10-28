# M11 P1 独立复验（r3）— Viewport 状态污染修复

- 复验对象：提交 `2018b79`「M11 P1 小修: 失败请求不再污染视图图层状态（task_febf93f4e24d）」
- 验收依据：`docs/runtime-acceptance/M11-acceptance-r2.md` §5.1（P1 必修）
- 复验方：**Worker B（全新 Claude Code 会话，独立复验，全程未修改产品源码）**
- 日期：2026-10-24
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 /
  HALCON **24.11.1.0** / `.venv`（无 `halcon`）/ `.venv-runtime`（`mvtec-halcon==24111.0.0`）
- 证据目录：`tmp/m11-p1-acceptance-b/`（`tmp/` 已被 `.gitignore:27` 忽略）
- 写入边界：本报告是**唯一新增的跟踪路径**；`git diff --stat` 为空，
  `git status --porcelain --untracked-files=no` 为空

---

## 0. 结论摘要

| 验收点 | 判定 | 证据 |
|---|---|---|
| 非法 capture（缺 `region_ref`/`xld_ref`/`indices.region_ref`）返回 `layer_required` | **PASS** | §2.1、`probe-p1-log.txt` |
| 失败 capture 不污染 ViewState（既有合法 layers 原样保留） | **PASS** | §2.1、`probe-p1-log.txt` |
| 失败后不带 layers 的普通 capture 必须成功 | **PASS** | §2.2 |
| 非法 `update` 返回 `layer_required`，且同请求的 zoom/center 不部分应用 | **PASS** | §2.3 |
| 合法 regions/xld 更新持久，后续无 layers capture 仍带图 | **PASS** | §2.4 |
| 渲染/结构化失败回滚（`roi_out_of_range`、`object_not_found`、`capture_too_large`） | **PASS** | §2.5 |
| viewport 单测（无绑定） | **PASS**（48 passed） | §3 #1 |
| 带 HALCON 24.11.1.0 的相关测试 | **PASS**（91 / 12 / 622 passed） | §3 #2 #3 #4 |
| ruff / mypy / `bash scripts/check.sh` | **PASS**（exit 0 / exit 0 / exit 0） | §3 #5 #6 #7 |
| 跟踪文件零改动（未改 src/tests/scripts/CLI/CHANGELOG/M11-development.md） | **PASS** | §4 |

**总判定：P1 缺陷已修复，通过独立复验。**
由修复②引入的「一次参数错误把视图用废」副作用不再复现；失败请求无副作用，
成功请求的图层更新仍持久，语义与 `M11-acceptance-r2.md` §5.1 的期望一致。

> 说明（非缺陷）：r2 §5.1 描述的原始形态是「全新视图、本来就没有任何 `region_ref`」。
> 复验方额外构造了 r2 未覆盖的形态——**视图已有合法 `region_ref`、请求显式清空它**
> （等价于「已开启但缺 ref」）。两种形态均返回 `layer_required` 且状态不变（§2.1）。

---

## 1. 复跑环境与证据

全部命令在 `D:/Halcon MCP`、提交 `2018b79` 下执行；先 `source scripts/env.sh`
把 TEMP/PYCACHE 约束在仓库内（与门禁一致）。带绑定运行一律用
`PYTHONPATH=.venv-runtime/Lib/site-packages`，不改产品依赖。

| 文件 | 内容 |
|---|---|
| `probe_p1.py` | 独立探针源码（不依赖开发方测试，29 条断言） |
| `probe-p1-log.txt` / `probe/probe-p1-results.json` | 探针逐条结果 |
| `pytest-viewport-unit.txt` | viewport 单测 |
| `pytest-viewport-halcon-only.txt` | 带绑定的 viewport 测试（12 项） |
| `pytest-with-halcon.txt` | 带绑定的相关测试（viewport / viewport_halcon / tools） |
| `pytest-full-with-halcon.txt` | 带绑定全量 |
| `ruff.txt` / `mypy.txt` / `check-sh.txt` | 静态检查与门禁 |

---

## 2. 独立验证（不依赖开发方测试）

探针在真实 HALCON 24.11.1.0 上执行一段硬币分割脚本，留下 `Image` /
`SelectedRegions`（16 个 Region）/ `CoinsXld` 三个图标对象，再通过
`RuntimeController.view()` 走真实 Worker 路径。

**结果：29 / 29 PASS，exit=0。**

### 2.1 非法 capture 被拒且不污染既有合法 layers —— PASS

对 `{regions:region_ref, xld:xld_ref, indices:region_ref}` × `{display, both, native_roi}`
× `{seeded, fresh}` 共 18 种组合逐一验证。`seeded` = 视图已带合法
`regions.region_ref`；`fresh` = 全新视图无任何 ref。

每次断言四件事：被拒 `error.kind == "layer_required"` 且消息点名缺失字段、
拒绝前普通 capture 成功、拒绝后普通 capture 仍成功、`view.layers` 与拒绝前一致
（seeded 时合法 `regions.region_ref` 原样保留；被拒图层仍 `enabled=false`）。

| 组合 | 结果 |
|---|---|
| regions × display/both/native_roi × seeded/fresh（6） | PASS |
| xld × display/both/native_roi × seeded/fresh（6） | PASS |
| indices × display/both/native_roi × seeded/fresh（6） | PASS |

> 复验方法学备注：`merge_layers` 是**部分更新**语义，`{enabled: true}` 会沿用既有
> `region_ref`，因此「已有合法 ref」场景不会触发缺失；该场景必须显式
> `region_ref=""` 才构成「已开启但缺 ref」。探针首轮正是因未清空而 3 项 FAIL，
> 修正探针后全绿——这是探针自身的预期错误，不是产品缺陷（同类误判见 r2 §1 #15）。

### 2.2 失败后普通 capture 仍成功 —— PASS

18 种组合中每一次被拒后立即发 `{"view_id": ..., "mode": "display"}`，
`ok=true`、`display.layers_included` 与拒绝前一致，未出现 r2 §5.1 的「视图变砖」。

### 2.3 非法 update 先验证后提交 —— PASS

`update` 同时携带 `zoom=4.0`、`center_row=10`、`center_column=10` 与非法
`layers.xld`（缺 `xld_ref`）：返回 `layer_required`、`actions=[]`，
且下一次 capture 的 geometry `zoom` 仍为 1.0、`native_roi.row1` 仍为 30
（未被部分应用）。对照：合法 `update`（`zoom_factor=2` + `regions.alpha=0.5`）
返回 `actions=["zoom_factor","layers"]` 且载荷持久。

### 2.4 合法 layers 持久 —— PASS

- 合法 capture（`regions` + 真实 `region_ref`）后，不带 layers 的 capture
  仍输出 `layers` 回执 `ref="SelectedRegions"`；
- 再用 `update` 叠加 `xld`（真实 `xld_ref`），随后无 layers capture 同时带
  `regions=SelectedRegions` 与 `xld=CoinsXld`；
- `mode=native_roi` 成功提交的 layers 同样持久，后续 `display` 真实绘制。

### 2.5 失败回滚（渲染异常 / ROI 错误）—— PASS

| 场景 | kind | 回滚 |
|---|---|---|
| 合法 layers + `roi=[-5,0,50,50]` | `roi_out_of_range` | PASS（后续 capture 成功，`regions.enabled=false`） |
| 合法 layers + `regions.region_ref=<run>:NoSuchObject`（渲染期解析失败） | `object_not_found` | PASS（异常路径同样回滚） |
| 合法 layers + `max_pixels=10`（结构化失败，非异常） | `capture_too_large` | PASS |
| `open` 时自带非法 layers，随后两次 capture | `layer_required` ×2，消息一致 | PASS（状态可预期，不随机恶化） |
| 同视图 `update` 置 `enabled=false` / 改回合法 `region_ref` | — | PASS（一次调用即恢复，无需重启 Worker） |

`object_not_found` 一例证明 `capture_view` 的 `except Exception: 回滚; raise`
分支有效：异常经 Worker 转成结构化 `failure` 后，ViewState 仍是失败前的值。

---

## 3. 门禁与测试命令

| # | 命令 | exit | 结果 |
|---|---|---|---|
| 1 | `.venv/Scripts/python.exe -m pytest tests/test_runtime_viewport.py -q` | 0 | **48 passed** |
| 2 | `PYTHONPATH=.venv-runtime/Lib/site-packages .venv/Scripts/python.exe -m pytest tests/test_runtime_viewport_halcon.py -q` | 0 | **12 passed** |
| 3 | 同 #2，`tests/test_runtime_viewport.py tests/test_runtime_viewport_halcon.py tests/test_runtime_tools.py` | 0 | **91 passed** |
| 4 | 同 #2，全量 `pytest tests -q`（带绑定） | 0 | **622 passed** |
| 5 | `.venv/Scripts/python.exe -m ruff check src tests scripts` | 0 | `All checks passed!` |
| 6 | `.venv/Scripts/python.exe -m mypy src` | 0 | `Success: no issues found in 37 source files` |
| 7 | `bash scripts/check.sh` | 0 | `ALL CHECKS PASSED`（deps / ruff / mypy / gate-self-test 8 passed / pytest 576 passed 5 skipped / mcp-sdk / cli） |
| 8 | `PYTHONPATH=... .venv/Scripts/python.exe tmp/m11-p1-acceptance-b/probe_p1.py` | 0 | **PASS 29 / FAIL 0** |

未带绑定单独运行 `tests/test_runtime_viewport_halcon.py` 时 pytest 返回
**exit=5（1 skipped，`pytest.importorskip("halcon")`）**——这是预期的
「无绑定跳过」，不算通过也不算失败；带绑定 #2 已覆盖。

---

## 4. 改动边界核对

```
$ git diff --stat
（空）
$ git status --porcelain --untracked-files=no
（空）
$ git log --oneline -1
2018b79 M11 P1 小修: 失败请求不再污染视图图层状态 (task_febf93f4e24d)
```

未修改 `src/`、`tests/`、`scripts/`、CLI、`CHANGELOG.md`、
`docs/runtime-acceptance/M11-development.md`、`M11-acceptance-r2.md`；
未运行 Setup、未改动 HALCON 安装、未做 SID/ACL。
新增跟踪文件仅本报告；探针与日志全部落在 `tmp/m11-p1-acceptance-b/`（已忽略）。

---

## 5. 剩余风险与未决项

| # | 项 | 状态 | 说明 |
|---|---|---|---|
| 1 | 修复只覆盖 `capture_view` / `update_view`；`open_view` 仍直接接受非法 layers | **已确认，非回归** | `open` 后首次 capture 稳定报 `layer_required`，且用一次 `update` 即可恢复（§2.5 F1/F2）。这是创建期校验缺失，不是状态污染；是否在 open 阶段前置拒绝属于设计取舍，本次不作为缺陷 |
| 2 | 回滚粒度是「整次 layers 配置」而非「单个图层字段」 | 观察 | 失败请求整体回滚是期望语义；但若未来希望「部分字段生效」，需重新定义契约 |
| 3 | 并发 capture 对同一 view 的 layers 提交 | **UNVERIFIED** | Controller 串行执行 Worker 作业，并发路径未构造验证；本次不声称 |
| 4 | `native_roi` 模式下不绘制图层，但仍接受并持久 layers | 观察 | 与 r2 #15 一致：native_roi 不会被「污染」也不绘制；持久化语义在 §2.5 E4 已验证 |
| 5 | 真实 Agent（MCP 客户端）端到端 | **SKIP（本轮）** | P1 小修不涉及协议层；M11 E2E 已由 r2 §3 覆盖，本轮未重跑 |
| 6 | 无绑定全量首跑的历史 flake | 未复现 | 本轮带绑定全量 622 passed 一次通过；`check.sh` 内 pytest 576 passed 5 skipped 亦一次通过 |

---

## 6. 复验结论

`2018b79` 的 P1 修复达成 r2 §5.1 的全部要求：
**非法 capture / update 返回 `layer_required` 且失败请求零副作用，失败后普通
capture 立即可用，合法 layers 更新持久，渲染异常与 ROI/尺寸类失败同样回滚。**
产品源码在复验期间零改动，门禁全绿。建议随 M11 关闭该 P1 项。
