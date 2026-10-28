# M12 独立验收报告 r2（Worker B，只读复核返修）

- 阶段：M12（P1）——真实指标驱动的自动参数迭代（`sweep_parameters` / `compare_runs` / `build_golden`）
- 验收对象：提交 `5769f97`（M12 返修 r2），基线 `21d732c`
- 依据：`AGENTS.md`、`docs/agent-runtime-development-plan-v0.2.md` §3/§4/§M12、
  `docs/runtime-mcp-interface.md` §2.9、首轮独立报告 `M12-acceptance.md`、
  返修方自测 `M12-development-r2.md`
- 验收方角色：独立复验（Worker B）。**未修改任何产品源码、脚本、测试或 Setup**；
  本轮只新增中文报告与本目录下的 `M12-acceptance-r2-*.txt/json` 证据。
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 /
  HALCON **24.11.1.0**（`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`，
  `version.txt`=24.11.1.0）/ `mvtec-halcon` 绑定在 `.venv-runtime`
- 日期：2026-10-25

---

## 项目最终状态（2026-10-28）

项目负责人正式宣布 **M12：PASS**。本节是项目状态决策记录，保留下面原始独立
复验中的 `UNVERIFIED` 与 P2 风险描述，作为后续风险与改进项，不再阻塞 M12
进入 PASS 状态。

## 0. 结论摘要

| 项 | 判定 | 依据 |
|---|---|---|
| 阻塞② M11 回归脚本八工具断言 | **PASS** | 子集断言正确；真实重跑 `PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1`（§2.1） |
| 非阻塞③ `shifted` 重复计数 | **部分修复，引入新缺陷（P2）** | 重复计数确实消除，但被 `split`/`merged` 认领后，配对的 Golden 从所有归因桶里消失（§2.3） |
| 非阻塞④ 未审核 Golden 的数量差披露 | **PASS（含 1 处文案缺陷）** | `count_delta` / `count_mismatched_candidates` / `count_mismatches[]` 真实可复现；`note` 文案在 verified Golden 下与事实不符（§2.4） |
| 非阻塞⑤ `error.code` / `error.kind` 同值 | **部分修复（P2）** | M12 工具层与实验层确已同值；但文档宣称的「总是同值」不成立：M10/M11 路径仍为 kind-only（§2.5） |
| 非阻塞⑥ Golden 文件 sha 与输入图 sha 分离 | **PASS** | 回执新增 `golden_sha256`/`golden_file`，实测 `bd464a6d…` ≠ 输入图 `e18532cf…`（§2.6） |
| 非阻塞⑦ 删除 `build_golden` 的 `name` 死参数 | **PASS** | 函数签名与 MCP schema 均无；旧客户端仍传 `name` 时被忽略且不报错（§2.7） |
| 非阻塞⑧ `test_index_publish` flake | **未复现（仍记为已知风险）** | 单用例连跑 10 次 **0 失败**（首轮曾 10 次失败 2 次） |
| 单测（无绑定 / 带绑定） | **PASS** | 独立复跑 `623 passed / 6 skipped`、`675 passed` |
| ruff / mypy / `scripts/check.sh` | **PASS** | 独立复跑：`All checks passed!`、`40 source files`、`ALL CHECKS PASSED` |
| M12 真实 HALCON E2E | **PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1** | 独立重跑 `tmp/m12-accept-r2`（§1） |
| M9 / M10 / M11 / 知识 MCP 回归 | **PASS** | 20/0/0、51/0/0、38/0/0（1 UNVERIFIED）、`REAL_HALCON_E2E: PASS`（7 工具） |
| Runtime 11 工具 / 知识 MCP 7 工具 / stdout 纯协议 | **PASS** | 真实 `tools/list` + 子进程逐行 JSON 解析（§1.2） |
| **Golden 人工独立审核** | **UNVERIFIED（阻塞未解除）** | 本环境无授权审核者；`verified=false`；未发现任何伪造签署（§3） |
| **M12 总体验收** | **不可判完整 PASS** | 机制层达标；精度验收（MVP-3）仍缺人工真值（§6） |

一句话：**返修把首轮列出的 6 项可验证问题修掉了，M11 回归证据脚本恢复健康、Golden 文件 sha
与输入图 sha 已正确分离；但「shifted 去重」的修法矫枉过正，会让被更具体归因认领的 Golden
从所有桶里消失（随机场景 7.2%，返修前为 0），且 `error.code` 同值只覆盖了 M12 新代码、
文档却声称全局成立。Golden 人工审核仍无可授权审核者，因此 M12 精度验收继续 UNVERIFIED。**

---

## 1. 本轮独立重跑的命令与结果

```sh
# 1) 无绑定全量
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m pytest tests -q
# -> 623 passed, 6 skipped in 145.37s       证据 M12-acceptance-r2-pytest.txt

# 2) 带 HALCON 绑定全量
PYTHONIOENCODING=utf-8 PYTHONPATH=".venv-runtime/Lib/site-packages" \
    .venv/Scripts/python.exe -m pytest tests -q
# -> 675 passed in 211.71s                  证据 M12-acceptance-r2-pytest-halcon.txt

# 3) 静态检查
.venv/Scripts/python.exe -m ruff check src tests scripts packaging   # All checks passed!
.venv/Scripts/python.exe -m mypy                                     # 40 source files, no issues
#                                          证据 M12-acceptance-r2-ruff.txt / -mypy.txt

# 4) 工程门禁
bash scripts/check.sh                       # -> ALL CHECKS PASSED
#                                          证据 M12-acceptance-r2-check-sh.txt

# 5) M12 真实 HALCON E2E（全部由我独立生成，未复用 Worker A 的 tmp/m12-r2-e2e）
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m12_experiment.py \
    --workdir tmp/m12-accept-r2 --json tmp/m12-accept-r2/e2e-evidence.json
# -> PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1
#    证据 M12-acceptance-r2-e2e.txt / -e2e.json

# 6) 历史阶段回归
.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py     # PASS 20 / FAIL 0 / SKIP 0
.venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py  # PASS 51 / FAIL 0 / SKIP 0
.venv-runtime/Scripts/python.exe scripts/e2e_m11_viewport.py   # PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1
.venv/Scripts/python.exe scripts/e2e_real_halcon.py            # REAL_HALCON_E2E: PASS（tools=7）
#    证据 M12-acceptance-r2-{m9,m10,m11,knowledge}-regress.txt

# 7) 首轮新增的 7 项单测单独跑
.venv/Scripts/python.exe -m pytest tests -q -k "shifted_pair_is_not_counted_twice or \
  unverified_golden_still_discloses_count_delta or count_mismatch_for_unverified_golden or \
  tool_errors_carry_both_code_and_kind or no_dead_name_parameter or \
  reports_golden_file_sha256 or warns_when_marked_verified_without_reviewer"
# -> 7 passed, 3 skipped, 619 deselected   证据 M12-acceptance-r2-new-tests.txt
```

### 1.1 E2E 关键行（真实 HALCON 24.11.1.0）

```
[PASS] T12-0b 独立管线生成候选 Golden（16 枚） — count=16 verified=False
       image_sha256=e18532cfa51c golden_sha256=bd464a6d780b golden_file=...\m12-accept-r2\golden.json
[UNVERIFIED] T12-G Golden 独立审核 — build_golden 的产物只是候选真值…
[PASS] T12-1d 预算内找到 DynOffset∈[3,7]、16 枚、与 Golden 一一对应 — params={'DynOffset': 7} min_iou=0.913298
[PASS] T12-2[split_plus_missed]            counts={'matched':14,'split':1,'missed':1}
[PASS] T12-2[merged_plus_false_positive]   counts={'matched':14,'merged':1,'false_positive':1}
[PASS] T12-2[shifted]                      counts={'matched':15,'shifted':1,'false_positive':0,'missed':0}
[PASS] T12-2[missed_plus_false_positive]   counts={'matched':15,'false_positive':1,'missed':1}
[PASS] T12-3b 超时 status=timeout exit=124 / T12-3d 失败 status=failed
[PASS] T12-4c 原脚本 0176a170… 与原图 e18532cf… 整轮前后逐字节不变
[PASS] M12-CLIb CLI 生成的 Golden 默认 verified=false（不自我认证）
```

`shifted` 场景由首轮的 `shifted1+fp1+missed1` 收敛为 `shifted1 / error_count=1`，
与返修报告 §1.3 一致。

### 1.2 独立探针（不依赖仓库内快照）

| 探针 | 结果 | 证据 |
|---|---|---|
| Runtime `tools/list` | **11** 个：`build_golden, capture_view, compare_runs, get_run_variables, inspect_runtime, open_view, release_runtime_objects, run_hdevelop, sweep_parameters, update_view, validate_hdevelop` | `-tools-probe.txt` |
| 知识 `tools/list` | **7** 个 | 同文件 |
| stdout 纯协议 | 逐行 `json.loads` 全部成功；`[halcon-runtime]` 只在 stderr | 同文件 |
| `build_golden` schema | 无 `name`；`additionalProperties` 未声明（= 允许未知字段） | `-name-removal-probe.txt` |
| Golden 文件指纹 | `bd464a6d780b…f0f8e`，53066 B，`verified=false`、`verified_by=null`、count=16 | 现场 `sha256`（§2.6） |
| 输入图指纹 | `e18532cfa51c…4506`（与 `golden.source_image_sha256` 相同，与 Golden 文件指纹不同） | 同上 |

---

## 2. 逐项复验（对照首轮 `M12-acceptance.md` §7）

### 2.1 阻塞②：M11 回归脚本八工具断言 —— **PASS**

代码（`scripts/e2e_m11_viewport.py:770-787`）：

```python
m11_tools = {"open_view", "update_view", "capture_view"}
m11_base_tools = {"validate_hdevelop", "run_hdevelop", "get_run_variables",
                  "inspect_runtime", "release_runtime_objects"}
record(..., (m11_tools | m11_base_tools) <= set(names), ...)
```

- **正确性**：断言集合恰为 M11 结束时 Runtime 的八个工具（M9 三 + M10 两 + Viewport 三），
  不锁死总数，与 `e2e_m9_runtime.py:495-503` 的 T9-4a 同一范式；后续阶段新增工具不会再
  让这份证据脚本失效。真实 `tools/list` 返回 11 个工具，子集成立。
- **额外改进**：旧记录标签写「知识 MCP 仍 7」，但旧断言从未检查知识 MCP——标签与断言不符。
  新标签去掉了这句未经验证的话，属于修正而非退化。知识 MCP 七工具本轮由
  `e2e_real_halcon.py`（`stdio 七工具 — tools=7`）与 `tools-probe` 独立证实。
- **残余风险（可接受）**：子集断言不设上界，因此「M12 三工具被误删」不会被 M11 E2E 抓到。
  这一缺口由 M12 E2E（T12-1b/T12-2/M12-CLIa..d 真实调用三工具）覆盖，非阻塞。

真实重跑：`PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1`（UNVERIFIED 为原有的「视觉模型内部
是否再次缩放」，与 M12 无关）。

### 2.2 非阻塞③：`shifted` 归因重复计数 —— **重复计数已消除，但引入 P2 缺陷**

先确认返修目标已达成。真实 HALCON `shifted` 场景：

```
counts={'matched':15,'shifted':1,'false_positive':0,'missed':0}  error_count=1
```

首轮同一场景为 `shifted1+fp1+missed1`（error_count=3）。单测
`test_shifted_pair_is_not_counted_twice` 与我的独立构造一致：
一次 4px 位移现在恰好 1 个 error。

**但修法产生了新的归因空洞。** 去重逻辑（`experiment_contract.py:720-749`）在
「shifted 配对被更具体的 `split`/`merged` 认领」时**整条丢弃** shifted 条目，
同时又把该 predicted / golden 从 `false_positive` / `missed` 过滤掉：

```python
kept_shifted = [item for item in diff.shifted if item.get("index") not in claimed_predicted]
diff.shifted = kept_shifted
diff.false_positives = [s for s in leftover_predicted if s.index not in shifted_predicted]
diff.missed        = [s for s in leftover_golden    if s.index not in shifted_golden]
```

问题在于 `shifted_golden` 是在**丢弃之前**采集的：被丢弃那条 shifted 所配对的 Golden
既不进 `missed`、也不进 `shifted`、也不被 `split`/`merged` 提及，于是从所有归因桶里消失。

**最小复现**（`-attribution-gap-minimal.txt`，两个 100×100 / 100×70 矩形，纯 RLE，无 HALCON）：

```python
P1=(1,0..100,0..100)  P2=(2,0..100,70..200)
G1=(1,0..100,0..70)   G2=(2,0..100,70..100)
```

| 版本 | counts | error_count | golden#1 出现在哪个桶 |
|---|---|---|---|
| 旧 `21d732c` | matched0 / split1 / **shifted1** / **missed1** | 3 | shifted + missed（重复计入，即首轮批评的问题） |
| 新 `5769f97` | matched0 / split1 / shifted0 / missed0 | 1 | **任何桶都没有** |

`attribution_note` 写的是「1 个位移配对同时落入更具体的 merged/split 归因，只按
merged/split 记一次」，但该 split 条目只提到 `golden_index=2`，**完全没提 golden#1**。
所以「按 merged/split 记一次」这句说明与事实不符：golden#1 的问题没有被任何条目记录。

**影响面（随机量化，`-attribution-regression-compare.txt`）**：
同一批 400 个随机矩形场景（seed=7），用 `git show 21d732c:` 取回旧版契约模块并排跑：

```
golden 归因缺口：旧(21d732c)=0   新(5769f97)=29  (7.2%)
出现 attribution_note 的场景 = 91；新 error_count < 旧 的场景 = 100
```

- **不影响 PASS/FAIL 判定**：`-attribution-gap-verdict-probe.txt` 显示这 29 个缺口场景
  **全部已判失败**，400 场景中「判 PASS 却有 golden 未归因」= 0。首轮担心的「数量陷阱」判定未被削弱。
- **但影响证据准确性**：Agent/用户按 `missing` 找「哪几枚 Golden 没对上」时会被误导；
  `error_count` 与 CSV 计数在这类场景下**少记**（1 而不是真实的 2 处缺陷）。
  返修报告 §1.3「一处错误 = 一个 error 现在成立」的说法在本场景不成立。

**建议修法（供下一轮参考，本次不代改）**：丢弃 shifted 条目时，若其 `golden_index`
未被 `split`/`merged` 覆盖，则应把它补进 `missed`（并让 note 只说明「predicted 侧不重复计入
fp」），即「按对象逐侧去重」而不是「整条丢弃」。

### 2.3 非阻塞④：未审核 Golden 的数量差披露 —— **PASS（1 处文案缺陷）**

真实 HALCON 验证：

| 场景 | 证据 | 结果 |
|---|---|---|
| `sweep` + 未审核 Golden（CLI，`tmp/m12-accept-r2/cli-sweep`） | `-e2e.txt` M12-CLIc | `selection.basis=exploration`；条目 `count=5, golden_count=16, count_delta=-11, selection_basis=exploration`；`summary.count_mismatched_candidates=[{candidate_index:1, count:5, golden_count:16, count_delta:-11}]` |
| `compare_runs` + 未审核 Golden（真实两次 run：5 枚 vs 16 枚） | `-unverified-compare-probe.txt` | `count_only_trap=[]`（设计如此）、`count_mismatches=[{label:run1, count:5, golden_count:16, count_delta:-11, verdict:not_evaluated}]` |
| `sweep` + 无 Golden（`explore/`） | 现场 `sweep.json` | `count_delta=null`、`count_mismatched_candidates=[]`——没有 Golden 就不该编造差值，正确 |

判定逻辑未被削弱：exploration 下 `count_only_trap` 仍为空，符合「只披露不判定」的定位，
文档 §2.9 也已明写这一点。

**文案缺陷（P3）**：`compare_runs` 的 `count_mismatches[].note` 是硬编码
「仅披露数量差异；Golden 未审核时判定不升级为 geometry_failed」。在 Golden **已 verified**
时该句与事实相反。实测（`-count-mismatch-note-probe.txt`，verified Golden + 5 枚 run）：

```
verdict = geometry_failed          # 判定确实升级了
note    = "仅披露数量差异；Golden 未审核时判定不升级为 geometry_failed"   # ← 与上面矛盾
```

建议让 note 按 `golden.verified` 分支，或改成中性表述「仅披露数量差异，不单独构成判定」。

### 2.4 非阻塞⑤：`error.code` / `error.kind` 同值 —— **M12 范围 PASS，文档宣称过头（P2）**

M12 新代码确实同值（真实 MCP 子进程实测，`-error-fields-probe.txt`）：

| 调用 | `code` | `kind` | 同值 |
|---|---|---|---|
| `compare_runs(["only_one"])` | `invalid_argument` | `invalid_argument` | ✅ |
| `compare_runs(["a","b"])`（都缺几何） | `geometry_unavailable` | `geometry_unavailable` | ✅ |
| `build_golden("nope.png")` | `input_missing` | `input_missing` | ✅ |
| `sweep_parameters` 脚本不存在 | `invalid_request` | `invalid_request` | ✅ |
| 深层 `run_invalid`（`unavailable_runs[]`） | `run_invalid` | `run_invalid` | ✅（`-m12-deep-error-probe.txt`） |

**但「总是同值」不成立。** 同一份 MCP 会话里，M10/M11 路径仍只有 `kind`（`-error-code-presence-probe.txt`）：

| 调用 | keys | `code` | `kind` |
|---|---|---|---|
| `inspect_runtime` 对象不存在 | `['kind','message']` | **None** | `object_not_found` |
| `inspect_runtime` 跨 run 引用 | `['kind','message']` | **None** | `cross_run_reference` |
| `open_view` 引用失效 | `['kind','message']` | **None** | `view_expired` |
| `update_view` / `capture_view` 未知 view | `['kind','message']` | **None** | `view_not_found` |

成因是三处未被纳入返修：`controller.py:640`、`inspector.py:362`、`inspector.py:1119`。

文档 `docs/runtime-mcp-interface.md:527-531` 现在写的是
「**自 M12 返修起两者总是同值出现**……调用方按任一字段读取都能得到同一个错误标识」。
这与实测冲突，属于**过度承诺**。首轮验收的原文只是「建议统一（或文档明确两套边界）」，
若本轮不打算覆盖 M10/M11 路径，文档应改为「M12 三工具与实验层同值；M9–M11 工具仍只有
`kind`」，而不是声称全局成立。这是文档准确性问题，不是运行行为回归，故记 P2。

### 2.5 非阻塞⑥：Golden 文件 sha 与输入图 sha 分离 —— **PASS**

| 检查 | 结果 |
|---|---|
| `build_golden` 回执新增 `golden_sha256` / `golden_file` | ✅ 实测 `bd464a6d780b…f0f8e` / `...\tmp\m12-accept-r2\golden.json` |
| 与 `hashlib.sha256(落盘文件)` 一致 | ✅ 我独立复算相同 |
| 与输入图 sha 不同 | ✅ `image_sha256=e18532cfa51c…4506`，两者确实不同 |
| 未给 `output_path` 时为 `null` | ✅ 代码路径正确 |
| E2E T12-0b 同时记录两者 | ✅ `-e2e.json` 的 `evidence.image_sha256` / `golden_sha256` / `golden_file` 三字段齐全 |
| `M12-halcon-evidence.json` 订正 | ✅ `golden_sha256=bd464a6d…`、旧值留作 `golden_sha256_previous`、新增 `sha_field_note` |
| Golden 可复现 | ✅ `build_golden`、CLI `runtime golden`、首轮 `tmp/m12-accept-b`、Worker A 的 `tmp/m12-r2-e2e` 四处产物 sha256 **全部** = `bd464a6d…`（53066 B） |

**残余小问题（P3）**：
1. `M12-halcon-evidence.txt` 仍写「Golden 落盘: `D:\Halcon MCP\tmp\m12-evidence\golden.json`」，
   而 `tmp/m12-evidence/` 在本机不存在（我现场确认）。sha 值可复现，但**路径不可复现**。
2. `sweep.json` 的 `golden` 块只有 `count/verified/verified_by/method/source_image_sha256/note`，
   **不含 Golden 文件 sha**；`compare_*.json` 干脆没有 `golden` 块。因此「这次 sweep 用的到底
   是哪个 Golden 文件」仍只能靠路径推断，证据链未完全闭合。建议在 sweep/compare 的 golden
   块里加 `sha256`（`build_golden` 已能给出，只是未透传）。

### 2.6 非阻塞⑦：删除 `build_golden` 的 `name` 死参数 —— **PASS**

| 检查 | 结果 |
|---|---|
| `runtime_tools.build_golden` 签名 | 无 `name`（`inspect.signature` 断言通过） |
| MCP `inputSchema.properties` | `['background_mask','evidence_dir','image_path','mark_verified','max_area','min_area','offset','output_path','verified_by']`，无 `name` |
| `runtime_mcp_server.build_golden` 形参 | 已移除，且不再转发 |
| 文档是否仍描述 `name` | 无 |
| **向后兼容** | schema 未声明 `additionalProperties: false`，旧客户端继续传 `name` 时被忽略：实测返回 `ok=True, count=16`，不报错 |

补充：`sweep_parameters` 的 `name` 参数**保留是正确的**——它真实用于证据目录后缀
（`sweep.py:242  sweep_id = _sweep_id(request.name)`），不是死参数。

### 2.7 非阻塞⑧：既有 flake —— **未复现**

`tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`
单用例连跑 10 次，**0 次失败**（首轮 10 次失败 2 次）。仍按「时钟分辨率竞态」记为已知风险，
`knowledge/publish.py` 本轮未被触碰，与 M12 无关。

---

## 3. Golden 人工独立审核：仍 **UNVERIFIED（阻塞）**

本轮我不接受任何机制标记替代人工审核，也没有发现伪造：

| 事实 | 独立复核结果 |
|---|---|
| `build_golden` 默认不置 verified | ✅ `mark_verified=False`，CLI 需显式 `--mark-verified` |
| 现场 Golden | `verified=False`、`verified_by=None`、count=16、sha256 `bd464a6d…` |
| E2E 使用的 verified 只用于机制验证 | ✅ `verified_by="scripts/e2e_m12_experiment.py（机制验证，非人工审核）"` |
| 返修是否伪造审核人 | ✅ 未发现；`mark_verified=true` 无 `verified_by` 时**新增** warning，方向正确 |
| 全仓是否有真实人工审核记录 | 无（无审核人、日期、方法、逐枚确认） |

与首轮结论一致：**T12-1 只能读作「与算法候选 Golden 一一对应」，G12 的位置质量只能算机制演示，
MVP-3「经独立 Golden 空间对应确认的 16 枚」不成立。**

---

## 4. 本轮新发现汇总

| 编号 | 类型 | 描述 | 阻塞? |
|---|---|---|---|
| N1 | 正确性 / 证据 | `shifted` 去重整条丢弃，导致被 `split`/`merged` 认领配对的 Golden 从所有归因桶消失；随机 400 场景 7.2%（旧版 0%）。判定结论不受影响（0 例假 PASS），但 `error_count` 少记、无法回答「哪几枚没对上」 | 否（P2） |
| N2 | 文档准确性 | 接口文档声称 `error.code`/`error.kind`「总是同值」；实测 `inspect_runtime`（object_not_found / cross_run_reference）、`open_view`（view_expired）、`update_view`/`capture_view`（view_not_found）仍为 kind-only | 否（P2） |
| N3 | 文案 | `count_mismatches[].note` 硬编码「Golden 未审核时判定不升级」，在 verified Golden 下与 `verdict=geometry_failed` 矛盾 | 否（P3） |
| N4 | 证据链 | `sweep.json` / `compare_*.json` 的 golden 块不含 Golden 文件 sha；`M12-halcon-evidence.txt` 的落盘路径 `tmp/m12-evidence/` 已不存在 | 否（P3） |
| N5 | 回归证据 | M11 T11-V8a 改为纯子集断言，无「M12 三工具仍在」的上界/成员校验（由 M12 E2E 覆盖） | 否（P3，可接受） |

N1 是本轮返修**引入**的（旧版无此缺口），建议下一轮优先处理：修法为「丢弃 shifted 条目时，
若其 `golden_index` 未被 split/merged 覆盖，则补进 `missed`」。

---

## 5. 与首轮报告的对照

| 首轮条目 | 首轮判定 | 本轮判定 |
|---|---|---|
| §7.1-1 Golden 人工审核 | UNVERIFIED（阻塞） | **UNVERIFIED（阻塞，未解除）** |
| §7.1-2 M11 回归脚本 8 工具 | FAIL | **PASS**（38/0/0/1） |
| §7.2-3 shifted 重复计数 | 建议修 | **部分修复 + 新增 N1（P2）** |
| §7.2-4 未审核数量差披露 | 建议修 | **PASS（N3 文案 P3）** |
| §7.2-5 code/kind 统一 | 建议修 | **M12 范围 PASS；文档过头（N2, P2）** |
| §7.2-6 Golden sha 标注 | 建议修 | **PASS（N4 证据链 P3）** |
| §7.2-7 `name` 死参数 | 建议修 | **PASS** |
| §7.2-8 `test_index_publish` flake | 记录 | **未复现（仍记录）** |

---

## 6. 剩余阻塞与下一步

### 6.1 阻塞（放行前必须解决）

**唯一阻塞仍是 Golden 人工独立审核**，与本轮代码无关：

1. 由**与实现方、验机方都独立**的真实审核者，对照原图/叠加图逐枚确认 16 枚硬币的中心与轮廓；
2. 记录审核人、日期、方法、所审 Golden 的 sha256（当前候选值 `bd464a6d…`）与逐枚确认记录；
3. 用 `build_golden --mark-verified --verified-by "<审核人>/<日期>/<方法>"` 重新生成并归档；
4. 用该 Golden 重跑 T12-1 / G12，届时才能把「与人工 Golden 一一对应」写进验收结论。

**人工审核所需最小材料**（本轮已备齐，可直接交付审核者）：

| 材料 | 位置 / 值 |
|---|---|
| 原始图 | `halcon test/test img.png`，sha256 `e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506`，300×300 / byte / 1ch |
| 候选 Golden | `tmp/m12-accept-r2/golden.json`，sha256 `bd464a6d780b289681d4b6f6de2a64c5cd983df65f06065c20142c19a1fd0f8e`，53066 B，16 枚，面积 1623–1771 px² |
| 逐枚几何 | 同上文件的 `shapes[]`（index / area / row / column / bbox / runs 游程） |
| 叠加图（预测 vs Golden 对照） | `tmp/m12-accept-r2/sweep/<sweep_id>/images/candidate_06.png`（300×300/3ch；绿=预测、橙=Golden、红=假阳性、蓝=漏检、品红=位移） |
| 复现命令 | `PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m12_experiment.py --workdir tmp/m12-accept-r2` |

审核者只需回答「这 16 枚的中心/轮廓是否与真实硬币一致」，并在 `verified_by` 里留下
可追溯的身份与日期；**不得**由实现方或验收方代签。

### 6.2 建议下一轮处理的非阻塞项

- **N1（优先）**：`diff_shapes` 丢弃 shifted 时按 Golden 侧补 `missed`，消除归因空洞；
  并加一条回归单测（用本文 §2.2 的最小复现）。
- **N2**：要么把 `controller.py:640`、`inspector.py:362/1119` 也补上 `code`，要么把
  `runtime-mcp-interface.md` 的「总是同值」改为「M12 三工具与实验层同值；M9–M11 仍只有 `kind`」。
- **N3**：`count_mismatches[].note` 按 `golden.verified` 分支或改中性表述。
- **N4**：sweep/compare 的 golden 块补 `sha256`；订正 `M12-halcon-evidence.txt` 的落盘路径。

---

## 7. 边界与未执行项

- 未运行 Setup、未安装/卸载、未推送、未发布。
- 未做任何 Windows 多用户 / SID / ACL 测试（按 AGENTS.md 永久移除）；相关能力仍 **UNVERIFIED**。
- 未修改 `src/`、`scripts/`、`tests/`、`packaging/`、`docs/runtime-mcp-interface.md`；
  `git status` 中已跟踪文件无改动（本轮只有新增的验收报告与证据）。
- 未启动任何后续 Worker，未触碰 M13/M14。
- 既有 flake `test_index_publish` 本轮 10 次未复现，但不据此宣称已修复。

---

## 8. 最终判定

- **PASS**：M11 八工具子集断言（38/0）、`shifted` 重复计数消除、数量差披露机制、
  Golden 文件 sha 与输入图 sha 分离、`name` 死参数删除、单测 623/675、ruff、mypy、
  `check.sh ALL CHECKS PASSED`、M12 E2E 32/0/0/1、M9/M10/M11/知识 MCP 回归、工具数量与 stdout 纯净。
- **部分修复**：`shifted` 去重（新增 N1 归因空洞，P2）；`code`/`kind` 同值（M12 范围达成，
  但文档宣称全局成立，P2）。
- **UNVERIFIED（阻塞）**：Golden 人工独立审核 → T12-1「与人工 Golden 一一对应」、G12 位置质量、
  MVP-3 精度验收均不可判 PASS。
- **放行意见**：**M12 仍不可标记为完整 PASS。** 返修质量较首轮明显提升，首轮列出的可验证
  问题已基本闭环；须先（a）由合法独立审核者补齐 Golden 并用它重跑 T12-1/G12，
  （b）修掉 N1 归因空洞或至少在下轮报告中如实披露，方可升级为完整 PASS。

---

## 9. 证据清单（本轮新增，均已随本报告提交）

| 内容 | 路径 |
|---|---|
| 本报告 | `docs/runtime-acceptance/M12-acceptance-r2.md` |
| M12 E2E（真实 HALCON） | `M12-acceptance-r2-e2e.txt`、`M12-acceptance-r2-e2e.json` |
| pytest（无绑定 / 带绑定） | `M12-acceptance-r2-pytest.txt`、`M12-acceptance-r2-pytest-halcon.txt` |
| ruff / mypy / check.sh | `M12-acceptance-r2-ruff.txt`、`-mypy.txt`、`-check-sh.txt` |
| 新增 7 项单测 | `M12-acceptance-r2-new-tests.txt` |
| M9 / M10 / M11 / 知识 MCP 回归 | `M12-acceptance-r2-{m9,m10,m11,knowledge}-regress.txt` |
| 工具数量与 stdout 探针 | `M12-acceptance-r2-tools-probe.txt` |
| 错误字段探针 | `M12-acceptance-r2-error-fields-probe.txt`、`-error-code-presence-probe.txt`、`-m12-deep-error-probe.txt`、`-mcp-inspect-error-probe.txt` |
| 归因去重探针 | `M12-acceptance-r2-shifted-dedupe-probe.txt`、`-attribution-gap-minimal.txt`、`-attribution-gap-rootcause.txt`、`-attribution-coverage-probe.txt`、`-attribution-gap-verdict-probe.txt`、`-attribution-regression-compare.txt`、`-false-pass-probe.txt` |
| 数量差披露探针 | `M12-acceptance-r2-unverified-compare-probe.txt`、`-count-mismatch-note-probe.txt` |
| `name` 删除兼容性 | `M12-acceptance-r2-name-removal-probe.txt` |
| E2E 原始工作目录（临时，不入库） | `tmp/m12-accept-r2/` |
