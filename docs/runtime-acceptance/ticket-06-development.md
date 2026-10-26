# Ticket #6 开发报告：Procedure 输入驱动的参数实验

- 票据：GitHub Issue #6「Procedure 输入驱动的参数实验」（Part of #1），覆盖 R3/K11、ADR-0004、父规格 T02。
- 仓库：`LonelyHerbivore/halcon-mcp`，分支 `LonelyHerbivore/local-loop-ticket-06`（独立工作树）。
- 固定开发前 base_sha：`33d966c6b3e7a838d5b1ef72455d040dc774ba58`。
- 编排：Orca Run `run_8f655a3db38b`；Task `task_6c65738efc08`；Dispatch `ctx_863e771f5bf8`；
  终端 `term_0b63ddf1-d03d-4279-a3d0-0cb7a9d4368d`。
- 报告时间：2026-10-26 04:05（+0800，本机 `date +%z` 实测 `+0800`）；对应冻结 HEAD 见 §8。
- 证据目录：`tmp/local-loop/ticket-06/`（`preparation/`、`tdd/`、`real-halcon/`、`review-r1/`、`review-r2/`）。
- **人工 Golden 与正式精度结论归 #11 与用户**，不在本票 AC6 范围。

---

## 1. 结论摘要

| AC | 内容 | 状态 | 依据 |
| --- | --- | --- | --- |
| AC1 | sweep 复用 `run_hdevelop` 的过程选择、控制输入与 iconic 输入契约；参数搜索与固定输入组合及校验 | **PASS** | `SweepRequest`/`sweep_parameters`/MCP schema 新增 `procedure`/`parameters`/`iconic_inputs`；`validate_procedure_inputs` 在启动 Worker 前拒绝五类组合误用；纯单测 `tests/test_runtime_procedure_sweep.py` |
| AC2 | 公开 MCP 真实 HALCON 证明控制参数与 iconic 输入影响结果；映射输出进入 sweep/compare 与历史 | **PASS** | 真实 HALCON：Offset=12/5 计数不同、换图后计数与几何改变、自定义映射四个角色全部读出；**完整 MCP stdio 已于 `3aa548d` 实跑**：`tools/list` 暴露三新参数，`tools/call sweep_parameters` 真实 Procedure `count=[5,16]`，`stdio/run.log` 14 项检查全 true |
| AC3 | 真实外部 Procedure 覆盖引用失效、缺输入、错误类型/维度、加载/调用失败的准确诊断 | **PASS** | `real-halcon/run-final3.log` 6 passed：缺图标参数 `input_not_initialized`(#21060, body_line 1)、类型错误 `operator_param`、未知过程 `param_not_found`(#4)、grid 维度 `invalid_request`、缺图 `input_missing`+`field`、**引用失效 `released` + Worker 重启 `worker_restarted`**（旧 5 passed 日志 `run-public-final2.log` 保留原 SHA） |
| AC4 | 实验前后核对原程序、过程库及图像指纹；改常量只在隔离副本；输入身份与来源留存 | **PASS** | `controller.py:431/435` 对 `request.script` 本身取 SHA，`533` 执行后核同一文件——`.hdvp` 时即过程库自身；Procedure 模式候选 `constants_applied` 恒空；真实 HALCON 用例核对过程库与图像前后 SHA；条目 `input_images` 带 `source=iconic_input` 与前后指纹 |
| AC5 | 保留 main 实验与单次运行兼容回归；额外矩形完整案例继续暂缓 | **PASS** | `test_sweep_main_mode_discloses_no_procedure_inputs` 逐字段核对 main 路径；相关纯单测 337 passed；未做额外矩形案例 |
| AC6 | 中文报告、源码基线、时区与本地提交；审查按用户最新授权由本票同一 Claude 执行（人工 Golden 归 #11，不计入本票 AC6） | **PASS（审查项）** | 本票由单个 Claude Worker 完成 `/implement`，真实 `Skill(code-review)` 内部以 Standards/Spec 两个并行 subagent（`model=opus`，后台）复核完整 `33d966c...HEAD`，r1/r2 两轮全文见 §5 与 `review-r1/`、`review-r2/`，r3 增量复核见 §5.4 与 `review-r3/`；不另设 Orca 独立 B Worker |

---

## 2. 实现范围

### 2.1 契约（`src/halcon_mcp/runtime/sweep.py`）

- `SweepRequest` 新增 `procedure`、`parameters`（固定控制输入）、`iconic_inputs`（固定图标输入），
  以及 `targets_procedure` / `control_inputs()`。
- `validate_procedure_inputs()` 在 **Worker 启动前**拒绝（`sweep_parameters` 在取锁与
  建证据目录之前先调用一次，`run_sweep` 内再校验一次；组合错误不留下证据目录或所有权标记）：
  - `parameter_conflict`：同名键既固定又在 grid 中搜索（`field=grid.<名字>`）；
  - `base_constants_require_main`：Procedure 模式再传 `base_constants`；
  - `parameters_require_procedure` / `iconic_inputs_require_procedure`：main 模式误用；
  - `input_missing`：`iconic_inputs` 指向的文件不存在（`field=iconic_inputs.<名字>`）；
    单次运行的 `run_hdevelop` 对同一情况仍报既有的 `invalid_argument`（裁决：不改其错误形状），
    每个入口的既有错误码与 `code==kind` 保持不变。
- `_run_candidate`：Procedure 模式把 `parameters ∪ grid` 作为 Procedure 控制输入，
  并把 `iconic_inputs` 原样送入，`constants` 恒空；main 模式代码路径逐字保持。
- 回执：顶层 `mode` / `procedure` / `parameters` / `iconic_inputs`；条目新增
  `effective_parameters`、`applied_iconic_inputs`（原样取自 Worker 回执）、`failure_detail`。
- `compare_runs`：`runs[]` 追加 `mode` / `procedure` / `parameters` / `iconic_inputs`；
  旧记录缺 `procedure` 时为 `null`（**不用脚本 stem 反推**，见 §5 review-r1 Spec 第 8 条）。

### 2.2 工具与 MCP schema

- `tools.sweep_parameters` 新增关键字参数 `procedure` / `parameters` / `iconic_inputs`
  （既有位置参数与默认值不变）。
- `server/runtime_mcp_server.py` 的 `sweep_parameters` schema 与描述同步。

### 2.3 兼容

- main 模式（`.hdev` 无 procedure 或 `procedure="main"`）的请求、常量改写、回执字段不变；
  `tests/test_runtime_procedure_sweep.py::test_sweep_main_mode_discloses_no_procedure_inputs`
  逐字段核对，既有 `test_runtime_tools.py` / `test_runtime_experiment.py` 全量回归通过。

---

## 3. TDD 记录

| 切片 | RED（首次） | GREEN |
| --- | --- | --- |
| 1 Procedure 模式与固定 parameters 逐候选送入 | `tdd/slice1-red.log`：`TypeError: sweep_parameters() got an unexpected keyword argument 'procedure'`（exit=1） | `tdd/slice1-green.log`：1 passed |
| 2 组合校验（同名 / main 误用 / 与 base_constants / 缺图） | 5 failed（`assert True is False`：全部被静默接受） | `tdd/slice2-green.log`：6 passed |
| 3 回执/条目/历史与 compare 披露 | 3 failed（`KeyError: 'mode'`） | `tdd/slice3-green.log`：9 passed |
| 4 MCP schema | 1 failed（`KeyError: 'procedure'`） | `tdd/slice4-green.log`：10 passed |
| 真实 HALCON | `real-halcon/run1.log`（`TypeError: ...'parameters'`，即真实环境下的 RED）→ `run2.log` → `run3.log` | `real-halcon/run-public-final2.log`：5 passed |

说明：切片 2 的第一次 RED 之后有两处**测试期望**被实测纠正（拒绝发生在启动 Worker 前、不返回
`entries`；「缺图标参数」由 Worker 真实失败而非请求校验），原件保留在 `tdd/` 与 `real-halcon/`。

---

## 4. 验证结果

### 4.1 环境

- 知识侧解释器：根 `.venv/Scripts/python.exe`（只读复用）；`PYTHONPATH` 显式指向本树 `src`。
- 真实 HALCON：同一解释器 + `PYTHONPATH=<本树 src>;D:/Halcon MCP/.venv-runtime/Lib/site-packages`。
  `real-halcon/env-check.log` 记录：`tools/sweep/worker` 的 `__file__` 均指向本树 `src`，
  `halcon/__init__.py` 指向根 `.venv-runtime`，`halcon_version=['24.11']`。
- **导入路径风险（如实披露）**：根 `.venv` 内含 editable 的 `_editable_impl_halcon_mcp.pth`
  （指向主根 `D:\Halcon MCP\src`），位于 `sys.path` 后段；本树 `src` 由 `PYTHONPATH` 前置。
  本票全部命令均显式前置本树 `src` 并有 `__file__` 证据，但 `.pytest_cache` 之外的
  `import halcon_mcp` 若未带 `PYTHONPATH` 会落到主根源码。

### 4.2 本票记录

| 项 | 版本 | 命令/证据 | 结果 |
| --- | --- | --- | --- |
| 纯单测（本票） | `c3fd7c8` 后 | `pytest tests/test_runtime_procedure_sweep.py` | 10 passed |
| 相关纯单测 | `03b6f58` 后 | `pytest tests/test_runtime_procedure_sweep.py tests/test_runtime_tools.py tests/test_runtime_experiment.py tests/test_runtime_contract.py` | 272 passed |
| **真实 HALCON 定向** | `c3fd7c8` 产品（`run-public-final2.log`） | `pytest tests/test_runtime_procedure_sweep_halcon.py -v` | **5 passed，exit=0**（3.43s），原图 SHA `e18532cf…` 前后一致 |
| 预合后纯单测 | 合并 `f14b38e` | `pytest` 上述 5 个模块 + `test_runtime_evidence.py` | 337 passed |
| 预合后全集 | `f14b38e` | `pytest tests/ --ignore=test_check_gate --ignore=*_halcon --ignore=*_stdio` | **876 passed / 5 failed / 7 skipped**；5 failed 全为本树固定环境门 |
| ruff / mypy | `f14b38e` | `ruff check src tests` / `mypy` | 全通过；mypy 41 files |
| 完整 MCP stdio | — | 见 §8.3（`3aa548d` 实跑） | PASS |
| `scripts/check.sh` | — | 未执行（同上） | **UNVERIFIED** |

**5 项环境门（如实保留，不笼统全 PASS）**：`test_lock_sync::test_venv_is_synchronized_with_lockfile_and_dev_extra`、
`test_pytest_isolation` 的 4 项。本树没有自己的 `.venv`，`uv sync --locked --extra dev --check`
在根虚拟环境上必然不匹配；`test_check_gate` 两项同因（`[FAIL] uv sync --locked --extra dev --check --offline`）。
与 `crash-recovery-03-20261025.md` 所记 #8 的 10 项固定环境门同源。

### 4.3 真实 HALCON 度量（公开 `sweep_parameters`）

来源：`tests/test_runtime_procedure_sweep_halcon.py::test_procedure_sweep_control_and_iconic_inputs_change_measurements`。

| 事实 | 观测 |
| --- | --- |
| 控制输入影响测量 | grid `Offset∈{12,5}`、固定 `MinArea=900`：`count(12) < count(5) = 16` |
| 固定输入随候选送出 | 两个候选 `effective_parameters.MinArea == 900` |
| iconic 输入影响测量 | 换成 300×300 纯灰图后 `count == 0`，`input_images[0].sha256 == sha256(blank)` |
| 自定义映射贯穿 | `count=FoundCount / areas=FoundArea / rows=FoundRow / columns=FoundColumn` 全部读出，`output_diagnostic=None`，`len(centers)==count` |
| 输入身份与来源 | `applied_iconic_inputs == {"Image": <resolve(原图)>}`；`source=iconic_input` 的 `sha256` 等于磁盘原图 |
| 原始指纹 | 过程库与图像实验前后 SHA-256 相等；`source_integrity.unchanged == true` |

### 4.4 失败诊断实测（`real-halcon/diag-matrix.json`、`missing-param-receipt.json`、`missing-proc-entry.json`）

| 场景 | 公开返回 | 实测值 |
| --- | --- | --- |
| 图标输入文件不存在 | `ok=false` + `error` | `code=kind=input_missing`，`field=iconic_inputs.Image`，执行前拒绝、不产生候选（公开纯单元探针 `public/missing-image-public-probe.json` 复核） |
| Procedure 声明 Image 却没给 | 候选进表 `status=failed` | `failure=input_not_initialized`，`failure_detail.error_code=21060`，`body_line=1`，`physical_line=23` |
| 控制输入类型错误（`MinArea="big"`） | 候选进表 `status=failed` | `failure=operator_param`（HALCON 参数类型错误），`error_code` 非空 |
| 未知过程名 | 候选进表 `status=failed` | `failure=param_not_found`，`error_code=4`，`body_line/physical_line=null`（HALCON 不提供位置，**不编造**） |
| grid 维度错误（`Offset` 给数组） | 执行前拒绝 | `code=kind=invalid_request`，`message` 含 `grid[Offset].values 必须是数字`，无 `entries` |

---

## 5. 审查记录

起点：`git diff 33d966c...HEAD`，冻结 HEAD `c3fd7c8`，时间 2026-10-25T19:33Z 起，
使用真实 `Skill(code-review)`，两个独立上下文 subagent 并行（`model=opus`，后台方式，
约 14 分钟完成）。原文落盘：`review-r1/standards-axis.md`、`review-r1/spec-axis.md`。

### 5.1 Standards 轴（r1 摘要，判断性项见原文）

1. 接口契约 `docs/runtime-mcp-interface.md` §2.9 未同步 → **已修**（本轮 §2.9 输入表、
   Procedure 模式表、条目字段、compare `runs[]`、#5 中间状态注记）；
2. ticket-06 报告缺失 → **本文件**；
3. `mode` 与分页/Viewport 的同名字段冲突 → 按裁决「沿用既有 Runtime execution mode 作用域，
   不改 GLOSSARY」，报告与契约里均写全限定（`sweep` 的 `mode=procedure|program`）；
4. 测试注释文件名不符 → **已修**；
5–10（smell：`targets_procedure` 双份判定、缺图校验与契约层重复、嵌套条件、
   `control_inputs` 命名、`_error_from_exception` 绕路）→ 判断性，未阻塞；其中 8 的
   嵌套条件已随裁决删除（改为 `null`）。

### 5.2 Spec 轴（r1 摘要，原文保留于 `review-r1/spec-axis.md`）

1. AC4「过程库指纹」缺口 → **撤回**：`controller.py:431/435` 对 `request.script`（`.hdvp`
   时即过程库本身）取 SHA，`533` 执行后核同一文件；真实 HALCON 用例亦核对过程库前后 SHA。
   **本报告保留 r1 原文，并以本条为原 Spec 轴的明确撤回。**
2. AC2 完整 stdio → 当时范围外未完成，如实标 UNVERIFIED；后于 `3aa548d` 短槽实跑并改判 PASS（见 §8.3）（AC6 审查项已按最新授权改由同一 Claude 开发 + 真实 `Skill(code-review)` 内置双轴记录）；
3. 范围蔓延：`failure_detail` 与 `ContractError.field` → **裁决保留（最小加法）**；全局
   code/kind 重映射 → **裁决撤回**，`tools.py` 已恢复既有出口，`code==kind` 且各入口既有值不变；
4. `_load_run_geometry` 新增 `script` 字段 → 披露于 §2.1；
5. 旧记录 `procedure` 由 stem 推导 → **已改为 `null`**。

### 5.3 review-r2（返修与预合增量）

复核范围 `c3fd7c8..HEAD`（含返修 `03b6f58`、预合 `f14b38e`、文档 `1fdb963`），原两轴
分别复核，完整正文 `review-r2/standards-axis.md`、`review-r2/spec-axis.md`（同一 subagent
继续，后台方式，约 9 分钟）。

| 轴 | 结论 | 处置 |
| --- | --- | --- |
| Standards | r1 六项**全部处置**；新增 2 条硬性、2 条判断性 | H1 `input_missing` 文档表述与实际代码不符 → **已修**（§2.9 改为只写 `sweep` 侧，并加 `run_hdevelop` 差异注记）；H2 预合 #10 的公开字段无契约 → **已修**（§2.9 先补简表，合入主根 `1ee6cd7` 后按协调者分工改为指向 §7.2 的引用，避免两份契约漂移）；J1 `_space_refusal.candidates_total=0`、J2 `space_policy`/`_schedule_policy` 路径 → **不修**，属 #10 代码面，超出本票范围，转入报告 §7 |
| Spec | **AC4 撤回成立**：`controller.py:435/533` 在 Procedure 模式下核对的即 `.hdvp` 过程库本身，`sweep.py` 整轮前后亦核对；返修合规、无旧记录反推；预合无 #6 语义回归；AC2/AC3/AC6 的 UNVERIFIED 标注与证据一致 | 唯一问题同 Standards H1 → **已修** |
| 合并语义 | 两轴均确认 `validate_procedure_inputs` 与 #10 盘前/候选间余量检查并存，`ContractError`/`ExperimentError` 出口与 `field` 透出均未丢失 | — |

### 5.4 review-r3（`2c85ff2` 前置校验增量）

对本票唯一的产品改动增量做只读复核：**单个 `general-purpose` 增量复核子代理**（`model=opus`，
后台只读，未运行测试，耗时约 57 s）。这是对既有双轴意见的增量复核，不构成第三次完整双轴审查；
完整双轴仅为 r1/r2（真实 `Skill(code-review)` 的 Standards/Spec 两个并行 subagent）。完整正文原样落盘：
`tmp/local-loop/ticket-06/review-r3/consistency-fix.md`。

| 轴 | 结论 | 处置 |
| --- | --- | --- |
| 既有错误码兼容 | 五个错误码 `code/kind/field` 与改动前一致（校验函数未动，两次调用抛同一批异常） | — |
| 锁语义 | 前置校验在 `ctx.lock` 外，与 `golden_missing` 前置位置一致；失败不建目录、不启 Worker、不占锁；锁内校验保留为纵深防御 | — |
| main 与 `run_hdevelop` | 行为不变 | — |
| 判断性 1 | 受拒用例只覆盖 `input_missing` 的「不遗留证据目录」 | **已处置**：参数化覆盖 `parameter_conflict` |
| 判断性 2 | 引用失效用例断言偏弱 | **已处置**：补同 Worker 新引用可用与 `ensure_worker()` 重建后核 `worker_restarted`；`3aa548d` 实跑通过 |

### 5.5 全部审查正文路径

| 轮次 | 路径 |
| --- | --- |
| r1（`33d966c..c3fd7c8`） | `tmp/local-loop/ticket-06/review-r1/standards-axis.md`、`review-r1/spec-axis.md` |
| r2（`c3fd7c8..1fdb963`） | `tmp/local-loop/ticket-06/review-r2/standards-axis.md`、`review-r2/spec-axis.md` |
| r3（`2c85ff2`/`3aa548d` 增量） | `tmp/local-loop/ticket-06/review-r3/consistency-fix.md` |

---

## 6. 预合（#10）

- 目标：`a7c33f38dcd70703cff873d9a06e717fd49ea782`（`git merge-base` 为 `33d966c`）。
- `git merge --no-edit` 在 `sweep.py` / `tools.py` 报整文件伪冲突：本机 `F:/Git/etc/gitconfig`
  设 `core.autocrlf=true`，主仓设 `false`，两侧行尾不一致。按授权在工作树内用
  `git merge-file` 对 **LF 规范化**的三方版本（theirs=#10, base=33d966c, ours=#6）行级重做，
  两文件零冲突写回；语义同时保留 #6（`procedure`/`validate_procedure_inputs`/`effective_parameters`/
  `failure_detail`）与 #10（`evidence` / 空间策略）。合并提交 `f14b38e`，父 `03b6f58` + `a7c33f3`。
- 未动主根、未 push。

---

## 7. 风险与未决

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 完整 MCP stdio | **已实跑（`3aa548d`）** | `stdio/run.log` 退出码 0、14 项检查全 true；stdout 由 MCP SDK 客户端独占 |
| `scripts/check.sh` / 全量 pytest | **UNVERIFIED** | 协调裁决留最终主根统一；本树只跑纯单测全集（876 passed / 5 env-gate failed） |
| Procedure 下对象引用失效 | **已实跑（`3aa548d`）** | `released` 与 `worker_restarted` 均经公开入口验证（`run-final3.log`） |
| 审查编排 | 已按授权落地 | 单 Claude 完成开发，真实 `Skill(code-review)` 内置 Standards/Spec 双轴并行；不另设独立 B Worker |
| `mode` 术语 | 已披露 | 新增 `sweep.mode=procedure|program`，未登记 GLOSSARY（裁决） |
| editable `.pth` 指向主根 | 已披露 | §4.1；所有本票命令显式前置本树 `src` |
| #10 判断项 J1/J2 | 转交 | `_space_refusal.candidates_total=0`、`space_policy`/`_schedule_policy` 两条策略路径属 #10 代码，本票不改；已在 review-r2 正文记录 |

---

## 8. 提交清单

| 提交 | 内容 |
| --- | --- |
| `834d4e7` | Procedure 输入驱动的参数实验：sweep 复用 run_hdevelop 契约 |
| `68af161` | 公开边界：Procedure 输入诊断结构化，sweep 回执 procedure 取 stem |
| `c3fd7c8` | 公开边界诊断全部经 sweep_parameters；失败条目保留 failure_detail |
| `03b6f58` | review-r1 返修：撤回全局 code/kind 重映射，历史 procedure 不猜 |
| `f14b38e` | 预合 `a7c33f3`（#10），冲突按 LF 规范化三方合并 |

产品与报告文件 SHA-256（本报告提交前采集）：`sweep.py` `61bc7b36…`、`tools.py` `cd64796c…`、
`contract.py` `234ba826…`、`test_runtime_procedure_sweep.py` `24ed79dd…`、
`test_runtime_procedure_sweep_halcon.py` `bcdc24e2…`（纯注释调整前）。

| `1fdb963` | 文档：§2.9 Procedure 输入契约与 ticket-06 中文开发报告 |
| `a18c3a9` | 文档：§2.9 空间/证据字段表、`input_missing` 表述修正；报告 review-r2 结果 |
| `2c85ff2` | review-r3 证据一致性：缺图/维度错误期望按公开实测修正，输入校验前置到副作用之前 |
| `efd866b` | 准备：AC3 `released`/`worker_restarted` 真实用例、AC2 stdio 脚本与待槽清单 |
| `3aa548d` | 复核处置：受拒用例覆盖 `parameter_conflict` 无副作用，引用失效补 Worker 重建事实 |
| `e1e8143` | 合入主根 `1ee6cd7`（#10 文档；重复空间表改为 §7.2 引用）与 §8.3 最终真实结果 |

最终提交 SHA 以 worker_done 给出为准，避免自引用提交循环。

### 8.1 证据一致性复核（第三轮，协调者指出）

协调者只读本树发现「真实测试 docstring 写 `input_missing`、断言仍是 `invalid_argument`，
报告 AC3/§4.4 同样」，要求先经公开纯单元核实际行为，再修测试与报告期望，产品不向旧日志靠拢。
复核结果与处置：

| 场景 | 公开入口实测（本树源码，显式 `PYTHONPATH`） | 处置 |
| --- | --- | --- |
| 缺图标输入文件 | `code=kind=input_missing`，`field=iconic_inputs.Image`，`candidates_run=0`，无证据目录（`tmp/local-loop/ticket-06/real-halcon/missing-image-public-probe.json`） | 真实测试断言与报告 AC3/§4.4 改为 `input_missing`；纯单测补充 `kind`/`field` 与「副作用前拒绝」用例 |
| grid 维度错误（`Offset` 给数组） | `code=kind=invalid_request`，消息 `grid[Offset].values 必须是数字`，无 `entries` | 真实测试断言与报告改为 `invalid_request`；§2.9 错误表新增该行 |
| 固定 `parameters` 与 `grid` 重名 | `code=kind=parameter_conflict`，`field=grid.Offset`，不产生候选 | 修 §2.9 `parameters` 行「grid 重名会覆盖」的自相矛盾表述 |
| 缺图前是否留下副作用 | 原先 `run_sweep` 先建证据目录/写所有权标记再校验，失败会留下空目录 | `sweep_parameters` 在取锁与建目录前先调 `validate_procedure_inputs`；`run_sweep` 内保留二次校验；新增纯单测守住 |

产品代码只做这一处前置校验调整，错误码/字段与既有契约不变。按协调者要求另对本段增量做了
只读复核（单个 `general-purpose` 增量复核子代理，约 57 s，未运行测试；复核正文原样落盘于
`tmp/local-loop/ticket-06/review-r3/`，文件索引见 §5.1）：结论为既有五个错误码的
`code/kind/field` 与改动前一致、锁外前置校验无竞态且失败不占锁/不建目录/不启动 Worker、main 与
`run_hdevelop` 行为不变；两条判断性意见已处置——受拒用例改为参数化覆盖 `missing_image` 与
`parameter_conflict` 的「不遗留证据目录」，引用失效用例补「同 Worker 新引用可用、`ensure_worker()`
确实重建后再核 `worker_restarted`」。纯请求侧另记录了各预检错误的 `code/field` 矩阵
（`tmp/local-loop/ticket-06/real-halcon/precheck-matrix.json`，含本树 `tools.__file__`）。
本轮命令与结果：
`tests/test_runtime_procedure_sweep.py tests/test_runtime_procedure_sweep_halcon.py`
= 16 passed（含真实 HALCON 5 项，运行槽为本票既有定向授权；补强后的引用失效用例属待槽清单，尚未运行）；`test_runtime_procedure_sweep.py
test_runtime_experiment.py test_runtime_tools.py` = 205 passed；ruff/mypy 通过。
旧日志 `run-public-final2.log` 的 5 passed 及其 SHA 仍对应当时提交，保留原文，不回改
（原件保留在主根 `D:/Halcon MCP/tmp/local-loop/ticket-06/real-halcon/`，本树同名文件未复制）。

### 8.3 最终真实结果（HEAD `3aa548d`，短槽已由协调者放行）

| 项 | 命令 | 结果 | 证据 |
| --- | --- | --- | --- |
| 真实 HALCON 定向（6 项） | `pytest tests/test_runtime_procedure_sweep_halcon.py -v`（`timeout 300`） | **6 passed，退出码 0，5.84 s** | `real-halcon/run-final3.log`（SHA `cbe486d7…`） |
| 完整 MCP stdio（AC2） | `acceptance_stdio.py --out tmp/local-loop/ticket-06/stdio/run`（`timeout 300`） | **退出码 0，14 项检查全 true** | `stdio/run.log`、`run/stdio-summary.json`、`run/stdio-session.json` |
| 首次 stdio 失败原件 | 同上 | 退出码 1：脚本误用 `Tool.inputSchema`（SDK 字段为 `input_schema`）→ `AttributeError`；仅改脚本字段名后重跑 | `stdio/run-attempt1.log`（SHA `49ae3e6c…`，**保留不改**） |

- 真实 HALCON：原 5 项诊断（缺图 `input_missing` + `field`、缺图标参数
  `input_not_initialized` #21060 body_line 1、类型错误 `operator_param`、grid 维度
  `invalid_request`、未知过程 `param_not_found` #4）全部通过，**新增
  `released` / `worker_restarted`** 也通过。
- stdio：`tools/list` 暴露 `procedure` / `parameters` / `iconic_inputs`；`tools/call`
  真实执行 Procedure 两候选 `count=[5, 16]`（Offset=12/5），自定义映射
  `FoundCount` 全命中，`applied_iconic_inputs` 来自 Worker 回执，
  `source_integrity.unchanged=true`。
- 指纹：原图 SHA `e18532cfa51c…` 与旧证据一致，过程库 SHA `903b136e…`；本树
  `src/halcon_mcp/runtime/tools.py` 的 `__file__` 解析到本工作树；Python 3.12.10。
  汇总见 `real-halcon/final3-manifest.json`。
- AC2 由「stdio 未跑 UNVERIFIED」**改判 PASS**；AC3 的「引用失效 UNVERIFIED」
  **改判 PASS**。本轮产品与测试零改动，纯单元 13 / 205 passed 维持。
- 后续纯文档：重复空间简表已改为指向 §7.2 的引用，并合入主根 `1ee6cd7`（仅 #10 文档）。

### 8.4 证据边界（如实区分）

| 项 | 现有证据 | 边界 |
| --- | --- | --- |
| stdio 往返 | 真实 `ClientSession` + `stdio_client` 会话：初始化、`tools/list`、`tools/call` 全链路，回执 14 项检查全 true | **未**逐行捕获原始 stdout。客户端把协议流独占，本脚本只看结构化回执；「stdout 逐行纯 JSON-RPC」的原始审计按协调裁决留主根统一（同 `tests/test_runtime_evidence_stdio.py` 的既有做法），本票不为它再占槽 |
| 真实 HALCON | `run-final3.log` 6 passed（`pytest -v`，退出码 0） | 只跑本票定向文件，未跑全集/`check.sh` |
| 审查 | r1/r2/r3 全文路径见 §5.5 | r3 为单个 `general-purpose` 增量复核子代理（约 57 s，未运行测试），不是又一次完整双轴 |

### 8.2 待槽执行清单（历史计划：当时「等 #7 归还后通知」，**已按此执行**，结果见 §8.3）

命令（均显式本树 `src` 与 Runtime 解释器，超时 300 s/条，失败即停不重试）：

```bash
cd "D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/local-loop-ticket-06"
# 1) 现有 5 项真实诊断 + 修正后的缺图/维度 + 新增 released/worker_restarted，同一文件定向回归
PYTHONPATH="$(cygpath -w "$PWD/src");$(cygpath -w "D:/Halcon MCP/.venv-runtime/Lib/site-packages")" \
  "D:/Halcon MCP/.venv/Scripts/python.exe" -m pytest tests/test_runtime_procedure_sweep_halcon.py -v -p no:cacheprovider \
  2>&1 | tee tmp/local-loop/ticket-06/real-halcon/run-final3.log
# 2) AC2 完整 MCP stdio（独立子进程会话，stdout 纯 JSON-RPC）
PYTHONPATH="$(cygpath -w "$PWD/src")" "D:/Halcon MCP/.venv/Scripts/python.exe" \
  tmp/local-loop/ticket-06/stdio/acceptance_stdio.py --out tmp/local-loop/ticket-06/stdio/run \
  2>&1 | tee tmp/local-loop/ticket-06/stdio/run.log
```

当时已就绪、随后执行的产物：`tests/test_runtime_procedure_sweep_halcon.py::test_procedure_sweep_public_diagnostics_for_expired_reference`
（公开运行产生 `Coins` 引用 → `release_runtime_objects` → `inspect_runtime` 核 `released`；另一 run 后
`Worker` 重启核 `worker_restarted`）与 `tmp/local-loop/ticket-06/stdio/acceptance_stdio.py`。
两者已于 `3aa548d` 在同一短槽内执行，结果见 §8.3；旧 5 passed 日志保持原 SHA 不动。
