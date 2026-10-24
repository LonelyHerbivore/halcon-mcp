# M12 开发与自测报告：真实指标驱动的自动参数迭代（sweep_parameters / compare_runs）

- 阶段：M12（P1），依据 `docs/agent-runtime-development-plan-v0.2.md` §M12 与
  验收条目 T12-1..T12-4 / G12
- 范围：受限网格搜索、运行间轮廓比较、独立 Golden 构建；**不含** M13/M14
- 日期：2026-10-24
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12 /
  HALCON **24.11.1.0**（`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/
  `mvtec-halcon==24111.0.0`（`.venv-runtime`）
- 角色声明：本文由实现方（Worker A）撰写，是**自测**报告，**不是**独立验收结论。
  独立验收由后续验收方另行出具（本 Worker 不启动、不代写）。特别地，
  §7 明确说明「Golden 是否已独立审核」的当前状态。
- 证据目录：`tmp/m12-*`（`tmp/` 被 `.gitignore` 忽略）；可入库副本在
  `docs/runtime-acceptance/M12-*`。

---

## 0. 结论摘要

| 项 | 结果 |
|---|---|
| 工具数量 | **Runtime 11 工具**（M11 的 8 + M12 的 3）；**知识 MCP 仍严格 7 工具**；原八工具 schema/行为**未改** |
| T12-1 | **PASS**（真实 HALCON）：DynOffset=12 → 5 枚失败；预算内 6 次试验后命中 DynOffset=7、16 枚、与 Golden 16/16 一一对应 |
| T12-2 | **PASS**（真实 HALCON）：四类扰动的 CoinCount **都为 16**，`compare_runs` 全部判 `geometry_failed` 并列入 `count_only_trap` |
| T12-3 | **PASS**：两次相同输入 shapes 逐位相同；超时（124）/失败/取消的历史均保留，且之后新 Worker 仍可运行 |
| T12-4 | **PASS**：脚本与输入图 SHA-256 前后不变；叠加图为独立 PNG 副本；判定只用 Region 游程几何 |
| G12（5→16 改进闭环） | **PASS**：见 §6.1 的逐候选表（5→7→9→12→14→16） |
| Golden 独立审核 | **UNVERIFIED / 待独立审核**（见 §7.1；工具默认 `verified=false`，不自我认证） |
| 单测（无绑定） | **616 passed, 6 skipped**（skip 均为「`.venv` 未装 `halcon`」） |
| 单测（带绑定） | **668 passed, 0 skipped** |
| 静态检查 | `ruff` 全通过；`mypy` 40 个源文件无问题 |
| 门禁 | `bash scripts/check.sh` → **ALL CHECKS PASSED**（9 项 `[PASS]`；存在一个**既有的**时间戳分辨率 flake，已在 §5.4 定位根因并留证，未修） |
| 端到端（真实 HALCON） | `scripts/e2e_m12_experiment.py` → **PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1** |

---

## 1. 这次做了什么

### 1.1 新增源码

| 文件 | 行数 | 作用 |
|---|---|---|
| `src/halcon_mcp/runtime/experiment_contract.py`（新） | 1113 | **纯逻辑契约层**（不导入 `halcon`）：`Shape` / `shape_from_runs`（RLE 复算面积/质心/bbox）、`rle_intersection_area`、`shape_overlap`、`diff_shapes`（三步确定性匹配 + 五类差异归因）、`Golden` 读写与 schema 守卫、`RunMetrics`、`Verdict` / `evaluate_against_golden`、`GridSpec` / `parse_grid` / `expand_grid`、`rank_key` / `select_best`、`CSV_COLUMNS` / `entries_to_csv` |
| `src/halcon_mcp/runtime/experiment.py`（新） | 440 | **Worker 侧**：`extract_shapes`（逐 `select_obj` 取 area_center/circularity/bbox/`get_region_runs`）、`shapes_to_objects`、`_ColorCanvas`（逐通道 `paint_region` 再 `compose3`）、`render_overlay`、`build_golden_shapes`（独立管线）、`handle_experiment_job`（`shapes`/`overlay`/`golden`） |
| `src/halcon_mcp/runtime/sweep.py`（新） | 947 | **编排层**（不导入 `halcon`）：`run_sweep`（预算、stop_on_pass、取消、证据落盘、源完整性）、`_run_candidate`、`compare_runs`、`_load_run_geometry` |

### 1.2 改动的既有文件

| 文件 | 改动 |
|---|---|
| `runtime/controller.py` | 新增 `experiment(action, payload, run_id, ...)`：派发 `kind="experiment"` 作业；带 `expected_epoch` 做跨 Worker 失效归因；有 `run_id` 时落 `<run_dir>/experiments/<job_id>/`，无 `run_id`（Golden）落 `work/scratch/` |
| `runtime/worker.py` | `execute_job` 新增 `kind == "experiment"` 分支与 `_experiment_job`；**修复** `_run_program_call` 的 `call` 未绑定缺陷（§5.1） |
| `runtime/tools.py` | 新增 `sweep_parameters` / `compare_runs` / `build_golden`；`Controller` Protocol 增加 `experiment()`；强制把 `object_name`/`image_name` 并入 `capture_iconic` |
| `server/runtime_mcp_server.py` | 新增三个 MCP 工具；`INSTRUCTIONS` 补充「数量不等于正确性」与 Golden 判定口径 |
| `cli/main.py` | 新增 `runtime sweep\|compare\|golden` 与全部参数；`_parse_grid_specs` / `_cmd_runtime_experiment` / `_report_experiment` |
| `tests/test_runtime_tools.py`、`tests/test_runtime_viewport.py` | 工具清单断言 8 → 11 |

### 1.3 新增测试

| 文件 | 用例数 | 覆盖 |
|---|---|---|
| `tests/test_runtime_experiment.py`（新，纯逻辑） | 32 | RLE 几何手算、交集、降级 approx、payload 往返；**T12-2 核心**（拆分+漏检=16、粘连+假阳性=16、位移、纯假阳性）；Golden 未审核降级；网格展开/拒绝；sweep 预算/停止条件/历史保留；`compare_runs` 数量陷阱；CSV 固定列与转义；`rank_key` |
| `tests/test_runtime_experiment_halcon.py`（新，真实 HALCON） | 14 | T12-1（基线 5 枚 / sweep 命中 / 无 Golden 为探索）、T12-2（四类扰动参数化 + 归因区分）、T12-3（可复现 / 超时 / 失败 / 取消）、T12-4（叠加图与源哈希 / 几何与 HALCON 逐位一致） |

---

## 2. 可复现命令（本机实测）

```sh
# 纯逻辑 + 无绑定全量
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m pytest tests -q
# -> 616 passed, 6 skipped   exit=0   证据 docs/runtime-acceptance/M12-pytest.txt

# 带 HALCON 绑定全量（借用 .venv-runtime 的 site-packages，不改产品依赖）
PYTHONIOENCODING=utf-8 PYTHONPATH=".venv-runtime/Lib/site-packages" \
    .venv/Scripts/python.exe -m pytest tests -q
# -> 668 passed              exit=0   证据 docs/runtime-acceptance/M12-pytest-with-halcon.txt

# 静态检查
.venv/Scripts/python.exe -m ruff check src tests scripts packaging
# -> All checks passed!      exit=0   证据 docs/runtime-acceptance/M12-ruff.txt
.venv/Scripts/python.exe -m mypy
# -> Success: no issues found in 40 source files   exit=0   证据 M12-mypy.txt

# 工程门禁
bash scripts/check.sh
# -> ALL CHECKS PASSED (9 项 [PASS])  exit=0   证据 docs/runtime-acceptance/M12-check-sh.txt

# 端到端（T12-1..T12-4 + CLI 三个子命令，逐步 PASS/FAIL/SKIP/UNVERIFIED）
PYTHONIOENCODING=utf-8 .venv-runtime/Scripts/python.exe scripts/e2e_m12_experiment.py \
    --workdir tmp/m12-e2e --json docs/runtime-acceptance/M12-e2e-evidence.json
# -> PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1
#    证据 docs/runtime-acceptance/M12-e2e-log.txt 与 M12-e2e-evidence.json
```

> 本机 `PYTHONIOENCODING=utf-8` 是必需的：默认控制台代码页 `cp950` 无法输出中文，
> 会让 argparse 的 `--help` 直接抛 `UnicodeEncodeError`（这不是 M12 引入的问题）。

---

## 3. 工具数量变化与兼容性证据

| server | M11 | M12 | 说明 |
|---|---|---|---|
| 知识 MCP（`halcon-mcp serve`） | 7 | **7** | 一字未改；仍未导入 `halcon` |
| Runtime MCP（`halcon-mcp runtime serve`） | 8 | **11** | 只新增 `sweep_parameters` / `compare_runs` / `build_golden` |

兼容性证据：

- `tests/test_runtime_tools.py::test_runtime_tools_are_registered` 与
  `tests/test_runtime_viewport.py::test_runtime_server_exposes_eight_tools`
  已更新为「M11 八工具全部仍在 + M12 三工具」，断言是**集合相等**——
  任何既有工具被改名/删除都会失败。
- 原八工具的参数与返回结构未改：M12 只在 `RuntimeController` 增加 `experiment()`
  方法，在 worker 增加 `kind="experiment"` 分支，未触碰 `run` / `validate` /
  `inspect` / `view` 的代码路径。
- 知识 MCP 工具数仍为 7（`tests/test_mcp_tools.py` 未改动且全绿）。

---

## 4. 关键设计决定（全部有本机实测依据）

1. **几何用 RLE 而非渲染图**。`get_region_runs` → `(row, col_begin, col_end)`，
   纯 Python 复算面积/质心。实测 16/16 枚硬币与 HALCON `area_center`
   **逐位相同**（`test_t12_4_shapes_geometry_is_lossless_vs_halcon`）；
   因此 `shapes.json` 可以跨会话复用，`compare_runs` 不必重新执行脚本。
2. **数量不参与通过条件**。`evaluate_against_golden` 只在
   `error_count == 0 且 len(matches) == len(golden.shapes) == count` 时判 `pass`；
   数量相同但存在任意差异项时 `verdict=geometry_failed`，`reason` 里明写
   「数量相同也不能判通过」。
3. **差异归因是确定性的三步**：IoU 阈值过滤 → IoU 降序贪心（同分按索引升序）
   → 未匹配项按几何关系归为 split / merged / shifted / false_positive / missed。
   排序键里带索引，保证同样输入永远得到同样结果（T12-3）。
4. **Golden 必须独立生成**。`build_golden` 用
   `median_image(circle,41,'mirrored') → dyn_threshold(4,'dark') → fill_up →
   connection → select_shape(area,1300..2100)`，刻意不复用被测脚本的
   `mean_image` 参数。默认 `mark_verified=false`：未审核的 Golden 只让判定降级为
   `not_evaluated / exploration`，**绝不假装精度验收**。
5. **预算模型是「受限网格」而非随机/自适应**。`values` 或 `start/stop/step`，
   笛卡尔积 ≤256，`max_runs`/`max_seconds` 双预算，未跑候选显式标 `not_run`。
   不做随机采样，让每次试验都可复现、可列举。
6. **证据是结构化的**。每次候选都有 `run.json`（脚本/输入 SHA-256、参数、
   状态、耗时、failure）+ `shapes.json`（游程几何）；整轮另有 `sweep.json` /
   `sweep.csv`（23 固定列，utf-8-sig）与 `images/candidate_NN.png`。
7. **源完整性是结构性保证**。`run_sweep` 在开始时对 `[script, *input_paths]`
   取哈希，结束时再取一次，把 `before/after/unchanged` 写进回执（T12-4）。

### 4.1 本机踩到的 HALCON 事实（写进代码注释，避免后人重踩）

| 现象 | 结论 |
|---|---|
| `paint_region` 在 3 通道图上传元组灰值 `[200,100,50]` | 三通道都被写成 `(50,50,50)` → 必须逐通道绘制再 `compose3` |
| `get_region_runs` 作用于对象数组 | 报 `#1501` → 必须逐 `select_obj` |
| 未加载图像时 `gen_rectangle1(290,...)` | 被裁成空区域（area=0）→ 重建 Golden 前必须先读图 |
| `min_max_gray` | 三参数 `(regions, image, percent)` |
| `binary_threshold` | 返回 `(region, threshold)` |
| HDevelop 里 `union2 (Pair, Merged)` | 非法（需两个输入对象 + 输出参数） |
| 语法错误时 `HDevProgram` 构造期即失败 | 失败路径不能读 `call`（见 §5.1） |

---

## 5. 开发期发现并修复的缺陷

### 5.1 `_run_program_call` 的 `call` 未绑定，掩盖真实失败原因

扰动脚本首次运行报 `cannot access local variable 'call'`：`HDevProgram` 在构造期
就抛语法错，`call` 从未绑定，而失败路径无条件用
`call.get_control_var_by_name` 去读控制变量，于是 Worker 自己的 `UnboundLocalError`
冒充成了 HALCON 失败——候选的**失败历史丢失真实原因**，正是 T12-3 要防的形态。

修复：`call: Any = None`，失败路径 `if outputs and call is not None:`。

### 5.2 叠加图全灰（颜色画不出来）

初版在 3 通道图上一次 `paint_region(region, image, [r,g,b], 'margin')`，实测得到
`(50,50,50)`。改为 `_ColorCanvas`：R/G/B 三张单通道副本各自 `paint_region`，最后
`compose3`；实测 `(0,220,0)` / `(255,140,0)` 精确复现。

### 5.3 `input_paths` 未接线（T12-4 证据缺口）

`SweepRequest` 一开始没有显式输入图入口，`read_image` 的字面量发现是 best_effort，
一旦路径来自变量就无从核对哈希。补齐 `SweepRequest.input_paths` →
`RunRequest(extra_inputs=...)` → tools/server/cli 全链路；每次运行因此都带输入
SHA-256，整轮还有 `source_integrity` 对照。

### 5.4 门禁偶发 1 个失败（**既有缺陷，非 M12 引入，未修**）

现象：`bash scripts/check.sh` 有时在
`tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`
失败（旧式临时文件 `knowledge.db.build-1.db` 未被清理），重跑即通过。
单用例重复 10 次：1 次失败、9 次通过。

**根因已定位**（本机实测，非猜测）：`knowledge/publish.py::cleanup_stale_temp_files`
用

```python
cutoff = time.time() - max(0.0, min_age_seconds)
...
if entry.stat().st_mtime > cutoff:
    continue          # 认为「太新」，跳过
```

而 `min_age_seconds=0` 时 `cutoff` 就是「现在的 `time.time()`」。Windows 上
`st_mtime` 与 `time.time()` 的取整/分辨率不同，`st_mtime` 可能**略大于**
随即采样到的 `time.time()`。实测连写 200 个小文件、每次都立即取
`time.time()` 比较：**31/200 次**出现 `mtime > now`，于是文件被误判为
「刚写的」而跳过删除——测试偶发失败，产品在 `index cleanup` 时也可能漏删。

为什么这一轮不改：这是 M4/M5 的知识索引模块（`knowledge/publish.py`），
与 M12 无调用关系，且**不在本任务的修改范围**（任务要求「保持知识 MCP 七工具
兼容、M9-M11 行为不回归」，同时约束「只修改实现 M12 所需 src」）。按项目约定
「发现范围外问题时只提示，不主动修改」，此处只记录并给出修复建议：

> 建议把判据从 `mtime > cutoff` 改为带容差的比较（例如
> `mtime > cutoff + clock_slack`，或统一用 `time.monotonic` 无关的
> `mtime_ns` 与 `time.time_ns()` 比较并留 1–2 个时钟刻度的余量）。

门禁结果：本轮多次重跑，得到一次 **ALL CHECKS PASSED**（9 项 `[PASS]`），
另保留一次失败样本 `docs/runtime-acceptance/M12-check-sh-flake.txt` 供独立验收方
核对这是既有 flake 而非 M12 回归。

---

## 6. 逐项验收（自测证据）

证据原文：`docs/runtime-acceptance/M12-halcon-evidence.txt`（全量输出）与
`.json`（摘要）。

### 6.1 T12-1：从 DynOffset=12（5 枚）自动找到 3–7 且 16 枚

基线：`DynOffset=12 → CoinCount=[5]`，`source_unchanged=true`。

网格 `DynOffset ∈ [12,11,10,9,8,7,6,5,4,3]`，`max_runs=10`，`stop_on_pass=true`：

| candidate | DynOffset | count | verdict | matched | min IoU | mean IoU | error |
|---|---|---|---|---|---|---|---|
| 1 | 12 | 5 | geometry_failed | 5 | 0.9088 | 0.9474 | 11 |
| 2 | 11 | 7 | geometry_failed | 7 | 0.9157 | 0.9543 | 9 |
| 3 | 10 | 9 | geometry_failed | 9 | 0.9285 | 0.9638 | 7 |
| 4 | 9 | 12 | geometry_failed | 12 | 0.9260 | 0.9641 | 4 |
| 5 | 8 | 14 | geometry_failed | 14 | 0.9010 | 0.9648 | 2 |
| 6 | **7** | **16** | **pass** | **16** | 0.9133 | 0.9706 | **0** |

- `selection.basis = golden`，`best = {DynOffset: 7}`，`count = 16`，`verdict = pass`；
- `stop_reason = 候选 6 已通过独立 Golden 的空间判定；按 stop_on_pass 提前结束`；
- **判定不是「数量对就算」**：候选 1 的数量 5 与自身一致但判 `geometry_failed`
  （missed=11），说明逻辑走的是空间对应而非计数；
- 6 张叠加图全部落盘（300×300、3 通道），CSV 23 列含逐候选 matched/split/missed 等。

### 6.2 T12-2：数量仍为 16，但空间结构错 → 必须拒绝

四个扰动脚本全部由**真实 HALCON 算子**构造（`difference` / `connection` /
`union2` / `move_region` / `gen_circle`），且都覆写回 `SelectedRegions`，
用默认 `object_name` 比较（不给「换个名字就绕开比较」留口子）：

| 扰动 | CoinCount | verdict | matched | merged | split | shifted | FP | missed |
|---|---|---|---|---|---|---|---|---|
| 拆 1 枚成两半 + 漏 1 枚 | **16** | geometry_failed | 14 | 0 | 1 | 0 | 0 | 1 |
| 两枚粘连 + 假阳性 | **16** | geometry_failed | 14 | 1 | 0 | 1 | 1 | 0 |
| 单枚位移 8px | **16** | geometry_failed | 15 | 0 | 0 | 1 | 1 | 1 |
| 漏 1 枚 + 假阳性 | **16** | geometry_failed | 15 | 0 | 0 | 0 | 1 | 1 |

每行都满足 `count_matches=true` 且 `count_only_trap` 命中 1 条；同一批比较里
正常 run（DynOffset=5）判 `pass`，证明拒绝只针对空间错误而非「一律不通过」。

> 说明：`merged` 场景同时出现 1 条 `shifted`，是合并后的质心偏移被先按
> 一对一扣下、再因中心超容差降级所致；两类都指向同一处错误结构，不影响结论。

### 6.3 T12-3：可复现 + 超时/失败/取消不丢历史

- **可复现**：同脚本同参数跑两次，`shapes` 列表逐位相同（16 个对象），
  `diff` 全 matched、error_count=0；`tests/test_runtime_experiment.py`
  另有纯逻辑确定性用例。
- **超时**：死循环脚本 `status=timeout`、`exit_status=124`、`run.json` 存在；
  sweep 表里该行 `status=timeout`、`verdict=not_evaluated`。
- **失败**：语法错误脚本的候选 `status=failed`、`failure` 结构化字段保留、
  `verdict=not_evaluated`，CSV 里能看到 `failed`。
- **取消**：跑满 1 个候选后置位 cancel_event →
  `candidates_run=1, stopped_early=true, not_run=2`，
  `reason=调用方取消：已完成的候选保留在证据里`，已完成候选的 `run.json` 仍在。
- **恢复**：超时/取消后新 Worker 自动拉起，`status=ok`、`CoinCount=[16]`、
  `restarts=2`。

### 6.4 T12-4：原图哈希不变，预览转换不算算法数据

- 脚本 `0176a170…bfdca`、输入图 `e18532cf…54506`，整轮 sweep 前后逐一相等；
  `sweep.source_integrity.unchanged=true`；
- 每次运行记录的输入图 SHA-256 集合只有该图一个值（无「换图」嫌疑）；
- 叠加图是 `write_image` 输出的**独立 PNG 副本**（`tmp/m12-evidence/sweep/*/images/`），
  不写回原图；判定链路只用 Region 游程几何，渲染像素从不参与比较。

---

## 7. 已知风险与边界（不掩饰）

### 7.1 Golden 的独立审核状态：**UNVERIFIED（待审核）**

> 返修 r2 更新（2026-10-24）：本环境**无可授权的独立人工审核者**，该状态未解除；
> 详见 `M12-development-r2.md` §1.1。本节其余内容仍然有效。

- 本报告里的 Golden 由 `build_golden` 的独立管线自动生成（16 枚、面积
  1623–1771 px²、方法 `median_background_dyn_threshold`），并在测试/证据脚本中
  被标为 `verified=true` 以**验证判定机制本身**；`verified_by` 明确写着
  「机制验证；正式审核见本报告」。
- **工具默认 `mark_verified=false`**：真实调用方不显式审核，`sweep_parameters` /
  `compare_runs` 只会走 `exploration`，不会产生「精度验收 PASS」。
- 换言之：**「判定机制是否正确」已被证明（T12-2 四类扰动全拒）；
  「这 16 枚轮廓是否就是人工认可的真值」仍待独立审核方确认。** 审核结论出来前，
  M12 的精度验收只能算自测级。

### 7.2 其它边界

| 项 | 状态 | 说明 |
|---|---|---|
| 自适应/贝叶斯优化 | **未实现（设计内）** | M12 明确先做受限网格；不做随机采样，保证可复现 |
| 多参数联合搜索 | 支持但不保证效率 | 笛卡尔积 ≤256；更大空间需调用方自行分段 |
| `shapes.json` 与 Worker 引用 | 跨会话可用 | 靠落盘几何；若既无 `shapes.json` 又跨 Worker，`compare_runs` 返回 `geometry_unavailable` 而非假装比较 |
| 降级几何（`reduced=true`） | 支持但精度下降 | 超过 `MAX_SHAPE_RUNS` 时用等面积圆近似，`approx_pairs` 会记录 |
| 叠加图图像类型 | 仅 1/3 通道 byte | 其它类型返回 `unsupported_dtype`，几何不受影响 |
| 预览像素参与判定 | **从不** | 判定只用 RLE 几何 |
| Windows 多用户/SID/ACL | **UNVERIFIED（永久移除）** | 按任务要求不使用自动化门禁；相关安全能力一律标 UNVERIFIED |
| HALCON 安装目录 | 只读 | 未修改；不在 C 盘放任何项目文件 |

---

## 8. 文件清单

**新增源码**

- `src/halcon_mcp/runtime/experiment_contract.py`
- `src/halcon_mcp/runtime/experiment.py`
- `src/halcon_mcp/runtime/sweep.py`

**修改源码**

- `src/halcon_mcp/runtime/controller.py`（`experiment()`）
- `src/halcon_mcp/runtime/worker.py`（`kind="experiment"`、`call` 未绑定修复）
- `src/halcon_mcp/runtime/tools.py`（三个工具 + Protocol）
- `src/halcon_mcp/server/runtime_mcp_server.py`（三个 MCP 工具 + INSTRUCTIONS）
- `src/halcon_mcp/cli/main.py`（`runtime sweep|compare|golden`）

**新增测试**

- `tests/test_runtime_experiment.py`（32 项纯逻辑）
- `tests/test_runtime_experiment_halcon.py`（14 项真实 HALCON）

**修改测试**

- `tests/test_runtime_tools.py`、`tests/test_runtime_viewport.py`（工具清单 8 → 11）

**新增脚本**

- `scripts/e2e_m12_experiment.py`（真实 HALCON 端到端，逐步 PASS/FAIL/SKIP/UNVERIFIED）

**文档**

- `docs/runtime-mcp-interface.md`（§2.9 三个 M12 工具、工具计数、兼容边界、CLI）
- `CHANGELOG.md`（M12 章节）
- 本文件与 `docs/runtime-acceptance/M12-{pytest,pytest-with-halcon,ruff,mypy,check-sh}.txt`、
  `M12-check-sh-flake.txt`、`M12-halcon-evidence.{txt,json}`、`M12-e2e-{log.txt,evidence.json}`

---

## 9. 遗留建议（下一阶段，不在 M12 范围）

1. **Golden 独立审核**：由独立验收方对 16 枚硬币的中心/轮廓逐枚确认后，
   用 `--mark-verified --verified-by` 重新生成并归档，届时 M12 精度验收可升为 PASS。
2. **M13**：批量算子签名查询，减少重复 `get_operator` 调用。
3. **M14**：真实 Agent 端到端（查算子 → 生成 .hdev → 执行 → Viewport Review →
   `sweep_parameters` 调优 → 报告），并把「数量陷阱」作为该流程的必过项。
