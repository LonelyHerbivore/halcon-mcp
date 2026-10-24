# M12 独立验收报告（Worker B，只读复核）

- 阶段：M12（P1）——真实指标驱动的自动参数迭代（`sweep_parameters` / `compare_runs` / `build_golden`）
- 验收对象：提交 `21d732c`（M12: 真实指标驱动的自动参数迭代）
- 依据：`AGENTS.md`、`docs/decisions.md`、`docs/agent-runtime-development-plan-v0.2.md` §M12（T12-1..T12-4、G12、MVP-3）、`docs/runtime-acceptance/M12-development.md`、`docs/runtime-mcp-interface.md` §2.9
- 验收方角色：独立验收（Worker B）。**未修改、未提交、未回滚任何产品源码**；`git status` 中无已跟踪文件变更，只在 `tmp/` 下产生临时证据，并在本目录新增 `M12-acceptance-*.txt/json` 证据副本与本报告。
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 / HALCON **24.11.1.0**（`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`，`version.txt`=24.11.1.0，`hrun 24.11`）/ `mvtec-halcon` 绑定在 `.venv-runtime`
- 日期：2026-10-24

---

## 0. 结论摘要

| 项 | 判定 | 依据 |
|---|---|---|
| 工具数量（Runtime 11 / 知识 MCP 7） | **PASS** | 真实 `tools/list`（runtime=11、knowledge=7）+ 单元测试集合相等断言 |
| 静态检查（ruff / mypy） | **PASS** | 复核运行全通过（40 源文件） |
| 单元/集成测试（无绑定） | **PASS** | 复核 `616 passed, 6 skipped` |
| 单元/集成测试（带 HALCON 绑定） | **PASS** | 复核 `668 passed` |
| 工程门禁 `scripts/check.sh` | **PASS** | 复核 `ALL CHECKS PASSED`（9 项 `[PASS]`） |
| T12-1（5 → 16 自动命中） | **PASS（机制级）** | 真实 HALCON 复核：5→7→9→12→14→16，DynOffset=7 判 `pass` |
| T12-2（四类数量不变扰动必须拒绝） | **PASS** | 四类扰动 CoinCount 均为 16，全部 `geometry_failed` + `count_only_trap` |
| T12-3（可复现 / 超时 / 失败 / 取消不丢历史） | **PASS** | 两次几何逐位一致；timeout(124)/failed(1) 的 `run.json` 保留；取消保留已完成候选 |
| T12-4（源哈希不变、预览不参与判定） | **PASS** | 脚本/输入图 SHA-256 前后一致；RLE 几何可离线复算 |
| G12（5→16 改进闭环 + 位置质量 + 可复现记录） | **PASS（机制级）** | 逐候选表 + min/mean IoU + sweep.json/csv/images |
| **Golden 人工独立审核** | **UNVERIFIED（阻塞）** | 见 §5：只有 `build_golden` 自动管线产物，`verified=false`，无任何人工审核记录 |
| M12 真实 HALCON E2E | **PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1** | 独立重跑，工作目录 `tmp/m12-accept-b` |
| M11 行为回归 | **行为 PASS / 证据脚本 FAIL 1** | 单测与 V1–V7、V8b–V8i 全通过；`e2e_m11_viewport.py` 的 T11-V8a 硬编码 8 工具 |
| M9 / M10 / 知识 MCP 回归 | **PASS** | E2E 分别 PASS 20/0/0、PASS 51/0/0、REAL_HALCON_E2E PASS（7 工具） |
| **M12 总体验收是否放行** | **不可无条件放行** | 附带条件的机制验收通过；**MVP-3「精度验收 PASS」不成立**，阻塞项见 §7 |

一句话：**实现与「数量陷阱」判定机制真实可用且可复现，但 Golden 仍只是自动管线生成的候选真值，缺独立人工审核证据；因此 T12-1 的「与人工 Golden 一一对应」与 MVP-3 精度验收只能记 UNVERIFIED，M12 整体不得标记为完全 PASS。**

---

## 1. 复核命令与结果（本次独立重跑）

```sh
# 1) 无绑定全量
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m pytest tests -q
# -> 616 passed, 6 skipped  exit=0       证据 M12-acceptance-pytest-rerun.txt

# 2) 带 HALCON 绑定全量（借用 .venv-runtime site-packages）
PYTHONIOENCODING=utf-8 PYTHONPATH=".venv-runtime/Lib/site-packages" \
    .venv/Scripts/python.exe -m pytest tests -q
# -> 668 passed  exit=0                  证据 M12-acceptance-pytest-halcon-rerun.txt

# 3) 静态检查
.venv/Scripts/python.exe -m ruff check src tests scripts packaging   # All checks passed!
.venv/Scripts/python.exe -m mypy                                     # 40 source files, no issues
#                                        证据 M12-acceptance-ruff.txt / M12-acceptance-mypy.txt

# 4) 工程门禁
bash scripts/check.sh
# -> ALL CHECKS PASSED（deps/ruff/mypy/gate-self-test/pytest/mcp-sdk/cli 等 9 项 [PASS]）
#                                        证据 M12-acceptance-check-sh-rerun.txt

# 5) M12 真实 HALCON E2E
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m12_experiment.py \
    --workdir tmp/m12-accept-b --json tmp/m12-accept-b/e2e-evidence.json
# -> PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1  exit=0
#    证据 M12-acceptance-e2e-rerun.txt / M12-acceptance-e2e-rerun.json

# 6) 历史阶段 E2E 回归
.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py         # PASS 20 / FAIL 0
.venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py      # PASS 51 / FAIL 0
.venv-runtime/Scripts/python.exe scripts/e2e_m11_viewport.py       # PASS 37 / FAIL 1
.venv/Scripts/python.exe scripts/e2e_real_halcon.py                # REAL_HALCON_E2E: PASS（tools=7）
#    证据 M12-acceptance-m9-regress.txt / -m10- / -m11- / -knowledge-regress.txt
```

补充的独立取证（不依赖仓库内的 `.txt` 快照）：

- **真实 MCP 进程 `tools/list`**：runtime Server 返回 **11** 个工具（`build_golden, capture_view, compare_runs, get_run_variables, inspect_runtime, open_view, release_runtime_objects, run_hdevelop, sweep_parameters, update_view, validate_hdevelop`）；知识 Server 返回 **7** 个（`search_knowledge, get_operator, search_examples, read_example, get_guide_links, read_guide_section, halcon_usage_guide`）。
- **stdout 纯 JSON-RPC**：对 `runtime serve` 真子进程逐行解析 initialize/tools/list/3×tools/call，5 行全部为合法 JSON；诊断 `[halcon-runtime]` 只在 stderr。
- **几何可复算**：用自写 RLE 交集实现（不调用产品代码）对 `shapes.json` 复算 IoU/匹配，T12-1 命中候选（`run_..._e42a0690`）为 16/16、fp=0、missed=0、min IoU=0.9133，与工具输出一致；四类扰动的 `matched` 数（14/15/14/15）也逐一复现。
- **Golden 面积自洽**：16 个对象 `area == Σ(run 长度)` 全部成立；质心由游程独立复算与文件值偏差 < 1e-2。
- **Golden 可复现**：连续两次独立 `build_golden` 与 CLI `runtime golden` 产物字节相同（sha256 `bd464a6d…`）。

---

## 2. 工具数量与兼容性

| 检查 | 方法 | 结果 |
|---|---|---|
| Runtime = 11 工具 | 真实 `tools/list` + `tests/test_runtime_tools.py`（集合相等） | PASS |
| 知识 MCP = 7 工具 | 真实 `tools/list` + `test_knowledge_server_still_has_seven_tools` | PASS |
| M11 八工具未改名/未删除 | 上述集合断言；`git show 21d732c` 中 `runtime_mcp_server.py` 唯一删除行是 INSTRUCTIONS 里的一句说明文字 | PASS |
| 知识 MCP 不导入 `halcon` | `mcp_server.py` 无 `import halcon`；`e2e_real_halcon.py` 正常 | PASS |
| stdout 纯协议 | 子进程逐行 JSON 解析 + `test_runtime_stdio_stdout_contains_only_protocol` | PASS |

---

## 3. T12-1（5 → 16 自动参数迭代）

真实 HALCON 重跑（`tmp/m12-accept-b/sweep/sweep_t12-1_*/sweep.json`）：

| 候选 | DynOffset | count | verdict | matched | missed | min IoU | mean IoU |
|---|---|---|---|---|---|---|---|
| 1 | 12 | 5 | geometry_failed | 5 | 11 | 0.9088 | 0.9474 |
| 2 | 11 | 7 | geometry_failed | 7 | 9 | 0.9157 | 0.9543 |
| 3 | 10 | 9 | geometry_failed | 9 | 7 | 0.9285 | 0.9638 |
| 4 | 9 | 12 | geometry_failed | 12 | 4 | 0.9260 | 0.9641 |
| 5 | 8 | 14 | geometry_failed | 14 | 2 | 0.9010 | 0.9648 |
| 6 | **7** | **16** | **pass** | **16** | **0** | 0.9133 | 0.9706 |

- 起点 5 枚**不是**按数量放行：判 `geometry_failed`（missed=11），说明判定走空间对应而非计数。
- `source_integrity.unchanged=true`；脚本 SHA-256 `0176a170…bfdca`、输入图 `e18532cf…54506` 整轮前后一致。
- 6 张叠加图落盘为独立 3 通道 PNG（HALCON `read_image` 读回 300×300/3ch/byte 成功）。
- CSV 23 固定列、utf-8-sig、6 数据行，逐候选 verdict 与 JSON 一致。
- **限定**：本次 `pass` 依赖的 Golden 是 `build_golden` 自动管线产物（`verified=true` 仅由 E2E 脚本以 `verified_by="scripts/e2e_m12_experiment.py（机制验证，非人工审核）"` 置位），**不是人工审核真值** → 该项只能算机制级 PASS（见 §5）。

## 4. T12-2（数量仍 16，但空间结构错 → 必须拒绝）

以正常脚本（DynOffset=5，16 枚）为对照 run，四个扰动脚本全部用真实 HALCON 算子构造（`difference`/`connection`/`union2`/`move_region`/`gen_circle`），均覆写回 `SelectedRegions`：

| 扰动 | CoinCount | verdict | matched | merged | split | shifted | FP | missed | count_only_trap |
|---|---|---|---|---|---|---|---|---|---|
| 拆 1 枚成两半 + 漏 1 枚 | 16 | geometry_failed | 14 | 0 | 1 | 0 | 0 | 1 | 命中 |
| 两枚粘连 + 假阳性 | 16 | geometry_failed | 14 | 1 | 0 | 1 | 1 | 0 | 命中 |
| 单枚位移 8px | 16 | geometry_failed | 15 | 0 | 0 | 1 | 1 | 1 | 命中 |
| 漏 1 枚 + 假阳性 | 16 | geometry_failed | 15 | 0 | 0 | 0 | 1 | 1 | 命中 |

- 四个 `comparisons[]` 都 `available=true`，对照组 run 始终判 `pass` → 拒绝只针对错误结构，不是「一律不通过」。
- `count_matches=true` 且 `count_only_trap` 各命中 1 条，「数量相同也不能判通过」写进 `reason`。
- 我自己实现的 RLE 匹配复现了全部四个 `matched` 数，未见「按数量放行」路径。

## 5. Golden 独立审核：**UNVERIFIED（阻塞项）**

现有唯一 Golden 证据链：

| 事实 | 证据 |
|---|---|
| 生成方式是**算法管线**：`median_image(circle) → dyn_threshold('dark') → fill_up → connection → select_shape(area)` | `src/halcon_mcp/runtime/experiment.py:295+`；`golden.json` 的 `method/note` |
| 工具默认 `mark_verified=false`，CLI 需显式 `--mark-verified` | `tools.py:736`、`cli/main.py:471` |
| 仓库内 `golden.json`（`tmp/m12-accept-b`）为 `verified=false`、`verified_by=None`、count=16 | 现场复现，sha256 `bd464a6d…` |
| E2E 使用的 `verified=true` 只用于「验证判定机制」，`verified_by` 自述「机制验证，非人工审核」 | `scripts/e2e_m12_experiment.py:706-716`；`sweep.json.golden.verified_by` |
| 全仓无任何人工审核记录（无审核人、无签署、无逐枚确认文件） | `grep -ri "人工审核\|human review\|verified_by"` 仅命中实现/自测文档 |
| Golden **不是**被测脚本输出的复制品（可排除「复制预测当真值」） | Golden 面积 1623–1771 px²，被测脚本（DynOffset=5）M9 实测 1592–1740；DynOffset=5 与 Golden 的 min IoU≈0.93 < 1 |

**判定：`docs/agent-runtime-development-plan-v0.2.md` §3「Golden：M12 正式图形精度验证前须独立审核 16 枚硬币的真实中心、轮廓；不可直接把现有算法预测复制为 Ground Truth」这一条未满足。**

因此：

- `build_golden` 产物（count=16）**不能**作为「几何正确性」的替代，也不能把「数量 16」当作真值正确；
- T12-1 中「与**人工** Golden 一一对应」只能降级为「与**算法候选** Golden 一一对应」；
- G12 的「位置质量」只能算机制演示；
- **MVP-3「真实参数调优从 5 枚改进至经独立 Golden 空间对应确认的 16 枚」= UNVERIFIED**，M12 不得宣称精度验收 PASS。

## 6. T12-3 / T12-4

- **可复现**：同输入同参数两次运行 `shapes` 列表逐位相同（16 对象），`diff_shapes` error_count=0。
- **超时**：循环脚本 `status=timeout`、`exit_status=124`，`run.json` 存在；候选进表且 `verdict=not_evaluated`。
- **失败**：语法错误脚本 `status=failed`、`exit_status=1`、`failure` 字段保留（`HDevEngine error #4`），`run.json` 存在；同时验证了 §5.1 的 `call` 未绑定修复（失败原因不再被 Worker 自身异常冒充）。
- **取消**：`candidates_run=1, stopped_early=true, not_run=2, reason=调用方取消…`，已完成候选证据保留。
- **恢复**：超时/取消后新 Worker 可继续运行（`status=ok`、16 枚、`restarts≥2`）。
- **T12-4**：脚本与输入图 SHA-256 前后逐一相等，`source_integrity.unchanged=true`；每次运行 `image_sha256` 集合只有一个值；叠加图是 `write_image` 独立 PNG 副本，判定链只用 Region 游程几何（离线复算 2 条、判定不一致 0 条）。

---

## 7. 阻塞项与返修建议

### 7.1 阻塞（放行前必须解决）

1. **Golden 缺人工独立审核（UNVERIFIED）**
   - 现状：只有自动管线候选真值，`verified=false`；E2E 的 `verified=true` 是机制验证标记。
   - 要求：由独立方逐枚确认 16 枚硬币的中心/轮廓（可对照叠加图与原始图），记录审核人/日期/方法，然后用 `--mark-verified --verified-by` 重新生成并归档（含 sha256），再用该 Golden 重跑 T12-1/G12。
   - 影响：T12-1「人工 Golden 一一对应」、G12「位置质量」、MVP-3 精度验收均不可判 PASS。

2. **M11 回归证据脚本失效（证据层阻塞，非产品行为回归）**
   - `scripts/e2e_m11_viewport.py:774` 断言 `len(names) == 8`，M12 后 Runtime 为 11 工具 → 独立重跑 `[FAIL] T11-V8a Runtime MCP 暴露 8 工具`，整体 `PASS 37 / FAIL 1`。
   - 产品行为本身无回归：M11 单测 + V1–V7、V8b–V8i 全通过（133 passed 相关用例），知识 MCP 仍 7 工具。
   - 建议：按 `scripts/e2e_m9_runtime.py:495-503` 的做法改为「M11 三工具仍在 + 知识 MCP 7 工具」的子集断言，不锁死总数；修复后重跑并归档 M11 回归证据。

### 7.2 非阻塞（建议后续修正，不改变本次判定）

3. **`shifted` 归因重复计数**：`diff_shapes` 在中心距离超容差时先把配对的 predicted/golden 从 used 集合 `discard`，随后又进入 `false_positive` / `missed`（实测「单枚位移」场景 predicted#16 同时出现在 `shifted`+`false_positive`，golden#1 出现在 `missed`，一处缺陷记 3 项）。判定仍为失败、不影响结论，但 `error_count` 与 CSV 计数会夸大，建议 shifted 项不再重复计入 fp/missed（或在条目里注明 triple-count）。
4. **未审核 Golden 时 `count_only_trap` 恒为空**：Golden 未 verified 走 `not_evaluated`（设计如此），导致连「5 vs 16」这种明显数量差也不产生 `geometry_failed`/trap。建议在 exploration 模式下仍输出「数量差」字段（仅披露、不判定），避免使用者误以为比较没做。
5. **错误字段命名不统一**：M12 工具层 `_error()` 用 `error.code`（如 `compare_runs` 参数不足 → `code=invalid_argument`），实验层/`compare_runs` 深层用 `error.kind`（如 `geometry_unavailable`、`run_not_found`）。建议统一（或文档明确两套边界），否则调用方需同时兼容两种字段。
6. **`M12-halcon-evidence.json` 的 `golden_sha256` 不可复现**：文档记录 `a4545039…`，而独立两次生成 + CLI 生成均为 `bd464a6d…`（内容自洽、确定性可复现）。该 sha 在本机任何产物中都找不到，疑为旧版 Golden 快照；同时 `M12-e2e-log.txt`/E2E detail 里把**输入图** sha（`e18532cf…`）标成了 Golden 的 `sha256`。建议重生成这两处证据并注明对应文件路径。
7. **`build_golden` 的 `name` 参数未被使用**（`tools.py:730`），属死参数，建议删除或接线。
8. **既有 flake（非 M12 引入，已独立复现）**：`tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones` 单用例连跑 10 次失败 **2 次**；`src/halcon_mcp/knowledge/publish.py` 与 `tests/test_index_publish.py` 最后修改均为 `49cc3b7`（v0.1.0），`21d732c` 未触碰。根因与开发报告 §5.4 一致（`mtime > time.time()-0` 的时钟分辨率竞态）。本次 `scripts/check.sh` 复核为 `ALL CHECKS PASSED`，但门禁仍有偶发失败风险，建议按报告建议加时钟容差。

---

## 8. 证据清单

| 内容 | 路径 |
|---|---|
| 本报告 | `docs/runtime-acceptance/M12-acceptance.md` |
| 无绑定 pytest 复核 | `docs/runtime-acceptance/M12-acceptance-pytest-rerun.txt` |
| 带 HALCON pytest 复核 | `docs/runtime-acceptance/M12-acceptance-pytest-halcon-rerun.txt` |
| ruff / mypy | `docs/runtime-acceptance/M12-acceptance-ruff.txt`、`M12-acceptance-mypy.txt` |
| `check.sh` 复核 | `docs/runtime-acceptance/M12-acceptance-check-sh-rerun.txt` |
| M12 E2E（真实 HALCON） | `docs/runtime-acceptance/M12-acceptance-e2e-rerun.txt`、`M12-acceptance-e2e-rerun.json` |
| M9 / M10 / M11 / 知识 MCP 回归 | `M12-acceptance-m9-regress.txt`、`-m10-`、`-m11-`、`-knowledge-regress.txt` |
| E2E 原始工作目录（临时，不入库） | `tmp/m12-accept-b/`（`golden.json`、`sweep/`、`compare/`、`runs/`、`sweep-timeout|failed|cancel/`） |

---

## 9. 最终判定

- **PASS**：工具数量与兼容性、静态检查、单测（无绑定/带绑定）、工程门禁、T12-1（机制级）、T12-2、T12-3、T12-4、G12（机制级）、M9/M10/知识 MCP 回归。
- **FAIL**：M11 回归证据脚本 T11-V8a（硬编码 8 工具，产品行为无回归）。
- **UNVERIFIED**：Golden 人工独立审核（阻塞）→ T12-1 的「与人工 Golden 一一对应」与 MVP-3 精度验收不可判 PASS。
- **放行意见**：**M12 不可无条件放行**。实现质量与「数量陷阱」判定机制可接受；须先补人工独立审核的 Golden 并用其重跑 T12-1/G12，同时修正 M11 回归脚本的陈旧工具数断言，方可把 M12 记为完整 PASS。
