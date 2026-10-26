# 票据 #8 开发报告：MCP 取消与断连恢复

- 日期：2026-10-26（+08:00）
- Issue：[#8 MCP 取消与断连恢复](https://github.com/LonelyHerbivore/halcon-mcp/issues/8)，父规格 #1，ADR-0006 T07/T09
- 开发前 base_sha：`687b49954c4a2726eaafde20aff5fd5377d09fbd`（完整 SHA；`git merge-base 687b499 HEAD` 与之一致）
- 原双轴审查基点（base_sha）：`687b49954c4a2726eaafde20aff5fd5377d09fbd`；原双轴审查 HEAD：`1672234`
- 增量复核范围：`1672234...HEAD`；最终产品 tip：`5af5347`（`peer→client_cancel` 修复），
  其后仅文档提交
- 真实验收冻结点：`83dda18`（真实 HALCON stdio 运行 `e2e-final-83dda18` 的代码状态；与下面的审查 HEAD 是两件事）
- 最终产品 tip（审查 HEAD）：`3b83620` 之后新增「并发失败历史」检查点，见 §4.1 末尾提交
- 增量复核审查 HEAD：原为 `83dda18`；第二轮只读复核 `5af5347`；本轮（并发失败历史修复）以 `3b83620` 为固定原 base 做增量双轴复审
- 报告提交：本文件所在提交，见分支 tip
- 工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/local-loop-ticket-08`（分支 `local-loop-ticket-08`）
- 依据：Issue #8 六条 AC、ADR-0006、`docs/runtime-mcp-interface.md` §5.1

## 1. 交付概要

本票为 Runtime MCP 增加**取消传递、断连检测、归属登记与清理证据**，并把检测/清理
上限写成可测契约。产品改动集中在取消桥（`runtime/cancellation.py` 新增）、Controller
的进程树回收、归属表与工具回执；测试侧另交付一个真实 HALCON 的 stdio 验收脚本。

| 文件 | 改动 |
| --- | --- |
| `src/halcon_mcp/runtime/cancellation.py`（新增） | 实验归属记录、stop 块、取消信号、清理块、四项时延常量 |
| `src/halcon_mcp/runtime/controller.py` | 进程树回收（`taskkill /F /T`）、Worker 重启计数、`_pid_alive` |
| `src/halcon_mcp/runtime/contract.py`、`experiment_contract.py` | 回执中的 stop/cleanup/failure 结构化字段 |
| `src/halcon_mcp/runtime/sweep.py`、`tools.py`、`server/runtime_mcp_server.py` | 取消桥接线、`get_experiment_status` 第 12 个工具、断连路径 |
| `tests/test_runtime_mcp_cancel.py`（新增）、`tests/test_runtime_cancellation.py`（新增） | 真实 MCP 受控同步、四类中断可分、清理只及本连接 |
| `tests/test_ticket08_e2e_generators.py`（新增） | e2e 生成物纯测试（compile、接线、树链判定、断连门禁） |
| `scripts/e2e_ticket08_cancellation.py`（新增，测试侧） | 真实 HALCON stdio 验收脚本，不参与产品运行 |
| `docs/runtime-mcp-interface.md` §5.1 | 归属、取消来源、四项上限、断连两条可观测路径、本地历史读取 |

`get_experiment_status` 是 AC1（归属与本地历史读取）与 AC4（中断原因可读）的明确
要求；AC1 要求「设定可测的检测和清理时延上限」，本票把它落到四个常量并写进 §5.1。

## 2. 契约（`docs/runtime-mcp-interface.md` §5.1）

1. **连接与实验归属**：每个 stdio 连接一个 `connection_id`；每次工具调用登记一条实验
   记录（`connection_id`/`experiment_id`/`kind`/`status`/`worker_pid`/`stop`/`cleanup`），
   归属表落盘为 `<runs_dir>/../ownership.json`，断连后可复查。
2. **取消来源分开披露**：`stop.kind` 取 `client_cancel`（`notifications/cancelled`）、
   `disconnect`（连接结束）或 sweep 的 `budget`/`passed`；单次运行超时由回执
   `status="timeout"`（退出码 124）与 `failure.kind="timeout"` 表达；Worker 异常由
   `status="worker_crashed"` 表达。四类中断互不同值。
3. **可测上限**（保守值，超时即未达标）：取消传递 250 ms（`CANCEL_DETECTION_MAX_MS`）、
   单次清理 15 s（`CLEANUP_MAX_SECONDS`）、同连接扫尾 60 s
   （`CLEANUP_MAX_SWEEP_SECONDS`）、断连检测 5 s（`DISCONNECT_DETECTION_MAX_SECONDS`）。
4. **断连两条可观测路径**：①stdin EOF；②客户端不读 stdout、服务端写回执失败。只关
   读端而服务端尚未写任何内容时，服务端侧无可观测事件，该阶段不作承诺（UNVERIFIED）。
5. **本地历史读取**：断连/取消后新连接可读旧实验终态、中断原因、已完成结果与清理
   证据；旧对象引用按既有原因（如 `worker_restarted`）披露。

## 3. 验收标准对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| AC1 归属/取消/断连/客户端响应/历史读取契约与时延上限 | PASS | §5.1（`be44569`）；常量 `cancellation.py`；`get_experiment_status` 回执含 `latency_bounds`；真实运行 E8-1 工具数 12、`history_persisted=true` |
| AC2 真实 stdio 客户端在候选运行中及候选间取消；当前执行结束、后续候选停止、整棵进程树退出 | PASS | `e2e-final-83dda18/evidence.json`：E8-2 `stop.kind=client_cancel`、`tree_stopped=true`、settled 0.406 s；E8-3 `cancel_observed=true`、`released_by=cancel_event`、放行 94 ms、`candidates_entered=1`、`candidates_not_run=[2..6]`；E8-4a 三 PID 全部退出 |
| AC3 真实断连结束所属实验并保存证据，核对归属与清理范围 | PASS | E8-4：断连前 `exp_996cf47f67e1` 为 `running` 且 `active_experiment` 匹配（11:04:42），断连后 `status=disconnected`、`stop.kind=disconnect`、`cleanup.started/tree_stopped=true`、settled 0.406 s、服务 exit 0；`ownership.json` 落盘 |
| AC4 已完成候选、结果与中断原因留存；主动取消/断连/超时/Worker 异常分别披露 | PASS（两类真实：主动取消、断连；两类纯测试：超时、Worker 异常；失败明细进归属历史：纯测试） | 真实：E8-2（运行中取消）与 E8-3（候选间取消）同为**主动取消** `stop.kind=client_cancel`，E8-4 为**断连** `stop.kind=disconnect`。工具回执层（`tests/test_runtime_mcp_cancel.py::test_interrupt_kinds_are_distinguishable_in_result_and_history`）：断言**工具回执** `crashed["status"]=="worker_crashed"` 且带 `failure`、超时回执 `status="timeout"`（`failure.kind="timeout"`、`exit_status=124`）。归属记录层（同一测试的 registry 断言）：`crashed_record.stop is None`、`timeout_record.stop is None`，**未**断言归属记录的 `status`；"谁也别覆盖谁"由 `stop.kind` 区分。真实运行未构造超时与 Worker 崩溃。并发与失败明细（§4.4）：`tests/test_runtime_failure_history.py` **11 项**纯测试覆盖直接异常、取消后异常、真三线程并发（回放异常）、断连后异常、仅取消无异常、已失败后再取消、结构化失败原样、`finally` 合并不覆盖、旧文件兼容与重载、`ownership.status` 委托层历史可读 |
| AC5 重连/取消后新实验创建新 Worker；旧引用准确披露失效原因；串行与 stdout 纯协议 | PASS | E8-5b：新连接 `conn_f6f832e63a34`、新 Worker 6188 ≠ 旧 19404、旧引用 `worker_restarted`、历史可见旧实验；E8-6 stdout 0 violations；串行为既有设计（HDevEngine 进程级 singleton） |
| AC6 开发、真实 HALCON 验收、进程退出与恢复证据、中文报告、基线、带时区时间、本地提交 | 开发与真实验收 PASS；审查**待结算** | 开发：本票在同一 Claude Worker 内以 `Skill(implement)` + TDD 完成，`Skill(code-review)` 派生 Standards/Spec 双轴（原审查者属上一会话、已不可寻址，后续增量复核由本 Worker 内两个独立只读子代理承担，未新增 Orca Worker）；真实验收：`e2e-final-83dda18/`（`generated_at 2026-10-26T11:04:50+0800`）；进程退出与恢复：E8-4/E8-5b；报告：本文件；基线：§1/§3；本地提交：§4.1。审查结论以协调者核验为准，本报告不代结 |

**保持 UNVERIFIED（按既定裁决，不扩产品）**：

1. Golden 正式空间精度：E8-3 使用候选 Golden（`verified=false`），只验生命周期。
2. OS 写异常的类型/errno：写失败用例只断言 `stop.kind`、清理与时延，不断言异常类型
   或 errno；异常文本属实现细节。
3. 静默半关闭（只关读端、服务端尚未写任何内容）阶段的服务端检测。

## 4. TDD 与证据

### 4.1 本地提交（base 之后，本票相关）

`95195be` → `1b05617` → `1672234` → `ea4aec3` → `be44569` → `2a008f4`（合入 #5/#6/#7/#10 集成基线）
→ `88db8d1` → `196ed19` → `4c9c94e` → `31951d8` → `7495bca` → `83dda18` → … → `5af5347` → `3b83620`
→ 本轮「并发失败历史」检查点（归属记录新增 `failure`，见 §4.4）

### 4.2 纯单元与真实运行

| 切片 | 首次 RED | GREEN |
| --- | --- | --- |
| 写失败重启后仍存活、run.json 写失败 | `tmp/local-loop/ticket-08/wave-03/tdd/red-writefail.log`、`red-persist-write-failure.log` | 同轮后续运行 |
| AC4 四类中断可分（纯测试） | — | `ac4-unit-20261026T095816/run.log`（1 passed） |
| 相关回归 | — | `ac4-unit-20261026T095816/related.log`、`fixtures-static-20261026T100828/related.log`（25 passed） |
| e2e 生成器纯测试 | — | `light-check-tip.txt` 末次 11 passed / 0.95 s，exit 0 |
| 真实 HALCON stdio 验收（E8-1…E8-7） | 首次 `e2e-final-7495bca`（E8-4 FAIL，见 §5.2） | `e2e-final-83dda18/evidence.json` 全部 PASS |
| 定向回归（`test_runtime_mcp_cancel.py` + `test_runtime_cancellation.py`） | — | `e2e-final-83dda18/regression-pytest.log` 25 passed / 25.89 s，exit 0 |
| 静态检查 | — | `light-check-tip.txt`（ruff 两文件全过）、`e2e-final-83dda18/mypy-src.log`（`Success: no issues found in 43 source files`，exit 0） |

真实运行命令分三种口径记录，三者不互相替代：

**（1）计划命令**（启动前经 status 报告、也是协调者授权中的形态）：

```
cwd = D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/local-loop-ticket-08
PYTHONPATH = <本树>/src;<本树>/tests
D:/Halcon MCP/.venv/Scripts/python.exe scripts/e2e_ticket08_cancellation.py \
  --workdir tmp/local-loop/ticket-08/wave-03/e2e-final-83dda18 \
  --runtime-python D:/Halcon MCP/.venv-runtime/Scripts/python.exe
```

**（2）实际展开命令**（首次探测包装脚本的变量在后台子 shell 中为空，`--workdir`
参数值为空串；脚本因此回落到默认 workdir）：

```
cwd = D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/local-loop-ticket-08
PYTHONPATH = <本树>/src;<本树>/tests
D:/Halcon MCP/.venv/Scripts/python.exe scripts/e2e_ticket08_cancellation.py \
  --workdir "" \
  --runtime-python D:/Halcon MCP/.venv-runtime/Scripts/python.exe
```

脚本把结果写进了 `e2e-final-83dda18/`（`evidence.json` 的 `workdir` 字段即该目录，
`generated_at 2026-10-26T11:04:50+0800`），与计划目录一致，证据未被覆盖。

**（3）原始包装路径与 exit 来源**（按实际留存如实记录）：

- 包装命令是**一次性内联 shell 片段**，**未另存文件**；原始包装文本不可复原。
- `run-meta.txt` 实际只有 6 行，内容为：一行「修正说明」（11:13:16 后补）、一行
  脚本 sha256、一行 `git=83dda18`、两行说明文字、一行 `regression: … 25 passed, exit=0`。
  **其中没有 `cmd:` 行，也没有 `exit=` 行**。
- 第（2）段的实际展开命令与空 `--workdir` 依据的是：脚本在该参数为空时回落到默认
  workdir 这一行为，加上 `evidence.json` 里的 `workdir` 字段确实指向
  `e2e-final-83dda18`；它是**事后根据现场推断并核对证据**写入的，不是当时保存的原文。
- **本次运行的退出码：UNVERIFIED**。包装脚本当时的 `wait` 返回值没有留存，`run-meta.txt`
  也没有记录；`evidence.json` 中全部条目为 PASS、`generated_at` 正常，只能说明运行走到了
  收尾写证据这一步。
- 后续迭代（`31951d8` 之后）的两次真实/回归运行改用更直接的记录方式，其 exit 见
  `regression-pytest.log`（25 passed，exit 0）与 `light-check-tip.txt` 各段（均带 exit 行）。

- 主进程/服务解释器：`D:/Halcon MCP/.venv/Scripts/python.exe`；Runtime Worker 解释器：
  `D:/Halcon MCP/.venv-runtime/Scripts/python.exe`（Python 3.12.10，
  `halcon.__file__ = D:\Halcon MCP\.venv-runtime\Lib\site-packages\halcon\__init__.py`，
  dist-info `mvtec_halcon-24111.0.0`；主 `.venv` 的 `find_spec('halcon')` 为 `None`）。
- 输入指纹：`scripts/e2e_ticket08_cancellation.py` 运行前后同为
  `3fa21faa1768fa2359ad1d74d2abde5fe4633e549d6b098b2daea25479e78938`；原件脚本/图像
  SHA 前后一致（E8-7）。

### 4.3 断连时 Worker 树的实测链

| 角色 | PID | 实测依据 |
| --- | --- | --- |
| ownership 登记 PID | 19404 | `get_experiment_status.worker_pid` |
| wrapper（受监督 Worker 入口） | 19252 | wrapper 自报 `worker_pid`；`StartTime 2026-10-26T11:04:41.1045236+08:00` |
| sleeper（孙进程） | 15844 | `halcon_grandchild.pid`；`StartTime 11:04:41.1680671+08:00` |

- wrapper 的父 PID = 19404、sleeper 的父 PID = 19252，`chain_mode=via_parent`，
  即 `.venv` 启动层介入；`registered_pid_matches_wrapper=false`。
- 断连后三个 PID 逐一确认退出（`exit_confirmed` 三项均 true）。
- **登记 PID 的 StartTime 未采集**：本轮验收夹具只采集 wrapper 与 sleeper 的
  StartTime，登记 PID 的创建时间在两次 `get_experiment_status` 查询之间没有被采样。
  这是夹具采样范围所致，不对产品的进程元数据能力作结论；报告按实际字段列示，不外推。

### 4.4 并发失败历史补丁（`3b83620` 之后）

**缺口**：取消/断连线程与执行路径并发时，Worker 崩溃的明细只出现在客户端异常文本里，
归属记录只剩「已取消」；直接异常路径的归属记录也没有失败明细。契约允许给归属记录
新增可选 `failure`，不改 schema 版本。

**产品改动**（最小兼容，3 个文件 +58/−3）：

| 位置 | 改动 |
| --- | --- |
| `ExperimentRecord` | 新增 `failure: dict \| None = None`；`_load` 缺键按 `None` 读回；`schema_version` 仍为 1 |
| `_Ownership._record_failure` | 只写 `failure`，**不**决定终态；`stop` 与 `failure` 两份证据互不覆盖 |
| `execute` | 直接异常、回放异常两处真实异常调用 `_record_failure`；终态与结果收尾完全沿用原流程（未新增取消分流）。并发用例的路径是：取消信号**已置位**，工具线程经 `runner.wait()` 取得回放异常，随后 `finally` 里的 `_settle` 命中 `active.cancelled` 分支，写入 `cancelled` 与 `stop`（`_settle` 中 `fallback_status` 只在该分支未命中时生效）；其它路径保持既有终态规则 |
| `_settle` | 在原状态门**之前**保存回执里可靠的结构化 `failure`，再走原有状态/结果收尾 |
| `_failure_of` / `_structured_failure` | 只记 `exception_type` + `message`（原文，不裁剪），不据此推断 `worker_crashed` 等终态；结构化失败原样转存 |
| `docs/runtime-mcp-interface.md` §5.1 | 补 5 行 `failure` 契约 |

**测试**：`tests/test_runtime_failure_history.py`，**11 项**纯内存单元（无 stdio/HALCON/子进程）。
其中两项来自增量复审：

- **并发竞态（真三线程交错）**：主测试线程等 `entered` 后调用 `ownership.cancel_all`
  （真实 `_CallRunner` 启动回放线程），工具线程里 `execute` 同步运行首轮 `call` 并抛
  `_CallInterrupted`，`runner.wait()` 拿到回放线程抛出的**同一个**异常对象；断言
  `stop.kind=client_cancel` 与 `failure`（回放异常）同时留存。线程身份用
  `current_thread() is thread` 判定首轮，`Event` 交错、无 sleep；`finally` 先放行回放，
  再依次 join 工具线程与回放线程，均有上限且存活断言在 `finally` 之后。
  **`track_replay` 与 `execute` 收尾的先后**：`_CallRunner._run` 的 `finally` 先
  `track_replay` 再 `updated.set()`，`runner.wait()` 要等 `updated` 才返回，因此收尾
  发生在其后（happens-before），本节不把它记作竞态；Spec 轴第二轮的相反推测已按其
  复核结论处理（原文保留、附撤回依据）。
- **历史读取**：覆盖 `ownership.status(include_history=True)` 委托层能看到 `failure`。
  `get_experiment_status` **工具返回的 JSON 层**尚未覆盖，需后续定向 stdio 验证。
- 结构化 `failure` 用例补断言 `status == "cancelled"`，证明转存明细不改写终态。

**回归证明口径（如实）**：

- `green-v3-converged.log`：检查点 `4571b76` 的 GREEN，9 passed / 0.88 s，exit 0；日志头带
  被测源与测试文件 SHA-256。
- 增量复审后的补测：`authorized-run-20261026T0501.log`（1 failed / 9 passed，夹具身份判别
  错误）、`authorized-run-20261026T0502-identity-fix.log`（11 passed / 0.90 s，exit 0，
  修正后唯一一次运行）。两份均保留原件。
- `ruff-v3.log`、`mypy-v3.log`（检查点）、`ruff-p3p6p1p2.log`、`mypy-p3p6p1p2.log`
  （补测后）：均 exit 0。
- RED 的**基线不可考**：`red-v2.log` 头部写「恢复 HEAD `3b83620`」，但同轮备份
  `impl-v2/` 为 75330 字节（HEAD 版不在盘上），恢复进 `src` 的实际是含 `failure` 的
  中间态；被测源指纹未落盘。故该次运行**不构成「旧产品 RED」证明**，基线记
  **UNVERIFIED**（见 `concurrent-fix/ANNOTATION-red-v2-and-runs.txt`）。更早的
  `red-final.log` 有同样的错误标签，一并撤回。真实自洽的旧产品反向证据只到「新测试
  首次在未完成实现上 7 failed」（`red-1.log`/`red-2.log`/`red-3.log`，夹具问题已并入
  披露，见下）。
- **夹具偏差**：早期测试用「无人放行的 `wait(5)` + 手工 `_Context`」造取消、用「普通
  抛错」冒充回放、用 `failed=True` 强迫产品扩参数、`finally` 用例只手工调
  `merge_cleanup`。协调者核对后重写为：`call` 内同步置位取消、回放用
  `_CallInterrupted` + `attempts==2` 证明真走回放、`finally` 走真实 `execute`、
  断连用例在 `call` 内造 disconnected 并置位断连来源。
- **过程顺序偏差**：本轮先改产品、后建 RED，末轮的重跑不能写成「最初即遵循 TDD」。
- `green-v2.log` 被同名覆盖 3 次（首跑 2 failed、二次 1 failed），内容未保留，已在旁注披露；
  自此每次运行使用唯一文件名。

**对既有结论的影响**：`tests/test_runtime_mcp_cancel.py` 中「Worker 异常」用例只断言
工具回执 `status="worker_crashed"` 与归属记录 `stop is None`，不断言归属记录 `status`；
本次新增的 `failure` 不改变该断言，也不改变取消/断连的终态与 `stop.kind`。

## 5. 偏差与风险

1. **真实运行的启动包装失误（如实披露）**：`e2e-final-83dda18` 那次运行的外层包装
   脚本里变量为空，`--workdir` 实际传成空串，脚本按默认 workdir 写入
   `e2e-final-83dda18/`（`evidence.json` 的 `workdir` 字段即该目录，`generated_at`
   11:04:50）；同时我自设的「首失败即停」监测循环未进入。协调者裁定：功能证据有效，
   监测层单独记 **FAIL**，本轮未出现需要触发监测的 FAIL，监测措施未受验；
   600 s 外层硬上限同样随包装失效。16 s 这一数字来自**我事后记下的启动时刻 11:04:34**
   与 `evidence.json` 的 `generated_at 11:04:50` 之差，启动时刻本身没有留存的文件证据，
   因此只作参考；**退出码未留存（UNVERIFIED，见 §4.2 第（3）段）**。`run-meta.txt`
   与后补说明分开记录，不将后补说明写成原始逐时日志。未因监测层失效再跑整套。
2. **首次真实运行失败原件保留**：`e2e-final-7495bca/`（11:04 之前一次运行，10:37–10:41）
   E8-4 FAIL，根因是断连发生在实验正常结束之后（该实验 `status=ok`、`stop=null`，
   服务端 stderr 记 `marked_disconnected: []`、`cancelled: []`）；同轮还暴露出树链
   等待判据拿登记 PID 直接比 wrapper PID，导致白等 120 s。修正见 `7495bca`、`83dda18`。
   原件未覆盖。
3. **上限的实测口径**（分开记，不混写）：
   - **250 ms 取消传递：UNVERIFIED**。§5.1 与常量只证明「已规定上限」；本轮没有独立
     测得「取消从收到到被 Worker 观察」的耗时，增量复核也指出该上限无实测断言。
   - **15 s 清理上限：有保守上界证据，但不是逐项测量**。E8-2 的 0.406 s 是取消后的
     端到端完成时间（检测 + 结束进程树 + 落盘），可作为「本轮清理 ≤ 15 s」的保守上界，
     其中各项耗时未被单独分离。
   - **候选间取消的 94 ms**：实测值是「测试侧发出 `notifications/cancelled` 到 bootstrap
     观察到同一个 `cancel_event` 置位并写下 `released`」的间隔，属该观察点上的测量，
     不推广为 250 ms 上限的通过证据。
4. **断连场景只覆盖「在途实验被中断」**：E8-4 断连时进行中的实验被标为 `disconnected`
   并清理，属中断路径；「其它连接的实验不受影响」由纯测试
   （`test_client_disconnect_cleans_only_own_experiments` 的 `conn_other`）覆盖，
   stdio 单连接脚本无法真实覆盖。
5. **超时与 Worker 异常仅为纯测试证据**：真实运行未构造这两类中断（硬造会引入
   额外故障注入），AC4 对应结论依赖 `test_runtime_mcp_cancel.py` 的纯测试。
6. **过程性命令偏离与原始路径**：
   - `e2e-final-7495bca/`：失败原件（E8-4 FAIL）。当轮 `main()` 在某个场景捕获
     FAIL 后**继续执行后续场景**，所以同一份日志里 E8-4 FAIL 之后仍有 E8-7/E8-6/E8-3
     的 PASS——这些 PASS 不属于失败前的同一场景，报告按条分列，不改写原件。
   - `light-check-tip.txt`：e2e 生成器纯测试的多次探索运行（含一次前一进程未结束时
     重复启动导致的超时堆栈）原样保留，每次重跑前以「runN time」行分隔，末次为定稿
     结果（11 passed / 0.95 s）；增量复核处置后的相交回归 153 passed 记在同文件
     「recheck-fix」段。
   - 监测包装失效：原始包装为一次性内联片段、**未保存**；空 `--workdir` 的依据与退出码
     缺失的情况见 §4.2 第（3）段。`run-meta.txt` 只有 6 行后补说明，没有 `cmd:`/`exit=`
     行，不当作逐时日志。
   - **增量复核后的回归并非「无 stdio」**：`153 passed`（`light-check-tip.txt`
     「recheck-fix」段，11:35，原始命令 `pytest tests/test_runtime_cancellation.py
     tests/test_ticket08_e2e_generators.py tests/test_runtime_mcp_cancel.py
     tests/test_runtime_tools.py -q`，exit=0、32.63 s）包含 `test_runtime_mcp_cancel.py`
     内的真实 stdio 服务与 relay 子进程，HALCON 侧虽是替身，仍属 stdio 负载；
     `105 passed`（终端直读，命令 `pytest tests/test_runtime_evidence.py
     tests/test_runtime_procedure_sweep.py tests/test_runtime_objectives.py -q`，
     exit=0）以及全范围 `ruff check src tests scripts`（终端直读，exit=0）
     **没有落盘原始日志**，此处如实标注为未留存，不补造。此后的最终收尾（删除未使用的
     `SOURCE_PEER` 常量）已把 `ruff check src tests scripts`、`mypy src` 与
     `test_runtime_cancellation.py` + `test_ticket08_e2e_generators.py` +
     `test_runtime_tools.py`（145 passed / 8.46 s，**不含 stdio**）三项原始日志补落到
     `light-check-tip.txt` 的「final time」段，exit 均为 0。
   - **执行偏差**：这两次回归与全范围 ruff 发生在「只授权 mypy 落盘」那一轮之后、
     收到协调者暂缓消息之前，属我自行追加的验证，未经授权；结论只用于确认
     `peer` 修复未破坏相交用例，不作为新增验收证据。此后未再启动任何负载。
7. **`mypy` 只覆盖 `src`**：`pyproject.toml` 的 `[tool.mypy] files = ["src"]`，
   `tests/` 与 `scripts/` 不在严格检查范围内；对这两目录曾单独跑过，存在
   `type: ignore` 未使用等与严格模式相关的告警，未纳入门禁口径。
8. **合并带入的非本票代码**：`2a008f4` 合入 #5/#6/#7/#10 的集成基线，`sweep.py`、
   `tools.py`、`runtime_mcp_server.py` 的大段 diff 来自合并；本票相关 hunk 为取消桥、
   归属、清理、stop 块与 e2e 夹具。

## 6. 兼容与只读边界

- 知识 MCP 仍为 **7 工具、只读、不执行 `.hdev`**；`runtime` 子命令不改动 `serve` 的
  行为与 schema。
- Runtime MCP 自 Ticket #8 起为 **12 工具**；原五工具（`validate_hdevelop`、
  `run_hdevelop`、`get_run_variables`、`inspect_runtime`、`release_runtime_objects`）
  的名称、参数与返回结构未变。`Resolve` 注入参数走 SDK `skip_names`，**不进**
  `input_schema`（真实 `tools/list` 实测）。
- 两个 server 的 stdout 只承载 JSON-RPC（E8-6 实测 0 violations）。

## 7. 审查

- 原双轴审查（基点 `687b499`，审查 HEAD `1672234`）：`tmp/local-loop/ticket-08/wave-03/code-review/`
  下 `standards-axis-full.md`、`spec-axis-full.md` 与 `adjudication.md`。原 Standards
  第 7 项在交付时即被截断，事实保留、不补写。
- Spec 轴一条基于文件名的推测（「写失败用例 evidence 文件名带 badprobe 后缀，说明测试
  有截获环境变量」）经核实为**误报**：写失败用例没有截获或改写任何环境变量，故障形态
  是「客户端 relay 停止读取 stdout（只关读端）→ 经仍打开的 stdin 发一条正常
  `tools/call` → 服务端真实写回执失败」（`tests/test_runtime_mcp_cancel.py` 的
  `StdioRuntime.detach` 与 `_call_after_detach`）。证据中带 `badprobe` 的目录是更早
  一轮的探索性证据目录名，与当前用例无关。
- 增量复核（基点 `1672234...HEAD`）：原两轴审查者属上一会话的子代理，会话结束后已不可
  寻址，本 Worker 内各新建一个只读增量复核子代理（独立上下文、两轴互不共享），未新增
  Orca Worker。原文见 `code-review/recheck-standards.md`、`code-review/recheck-spec.md`，
  裁决见 `code-review/recheck-adjudication.md`。
  - **已修**：`stop.kind` 出现文档未列的第五个取值 `peer`（Standards 硬违规）。对端
    `notifications/cancelled` 镜像后 `cancel_stop_block` 实测返回 `peer`，与 §5.1 取值表
    冲突；改为镜像时记 `client_cancel`，删除 `_STOP_TEXT` 的 `peer` 条目与 `_stop_kind`
    的 `peer` 特判，两处断言改为恰等于 `client_cancel`。
  - **复核后撤回两条**：①「取消信号置位时 Worker 崩溃被误披露为取消」——`_settle` 只在
    `active.cancelled` 为真时走取消分支，崩溃时信号未置位，走 `failed`，两者互斥；
    ②「`check_tree_report` 未核实父 PID 就是 service」——登记 PID 取自服务的
    `worker_pid`，报告只记实测值，不构成缺陷。
  - **留作已知偏差**：250 ms 取消传递上限无实测断言（见 §5.3）；「已完成候选在断连时
    留存」与「其它连接不受影响」缺真实断连证据；超时/Worker 异常仅纯测试证据。
  - **第二轮两轴只读复核**：Standards 确认修复有效、`stop.kind` 取值域内无残留，
    并指出 `SOURCE_PEER` 成死常量（已在收尾提交删除）；Spec 确认四类缺口落点准确、
    badprobe 更正已入 §7。
  - **Spec 留下的争议点**（如实登记）：Spec 复核坚持 `runtime_mcp_server.py` 的
    `_settle(active, fallback_status="failed")` 在异常路径可能把 Worker 崩溃误标为
    `client_cancel`。本 Worker 的判断是：该分支仅在 `active.cancelled`
    （`signal.is_set()`）为真时写取消终态，而 Worker 崩溃时取消信号未被置位，因此走
    `failed`；纯测试 `test_interrupt_kinds_are_distinguishable_in_result_and_history`
    断言崩溃记录 `status="worker_crashed"`、`stop is None`，与判断一致。真实运行未构造
    Worker 崩溃，此点**未获真实证据**，两方结论并存，交由协调者裁决。
  - **该争议的后续（协调者裁决 `msg_6e669e21041c`）**：并发前提下「两分支互斥」的论证
    不成立——先取消、后异常时 `status=cancelled`、`stop.kind=client_cancel`，(A)「取消后
    回放抛异常」的失败明细在归属记录里不可读；协调者批准最小兼容修复，见 §4.4。
    `concurrent-fix/concurrent-crash-*` 为当时的纯内存探针与原始输出。
  - **本轮增量双轴复审**：固定原 base `687b49954c4a2726eaafde20aff5fd5377d09fbd`，
    增量范围 `3b83620...<新 HEAD>`，Standards/Spec 两个独立只读子代理并行，原文与聚合
    另存 `concurrent-fix/code-review/`。

## 8. 建议后续

- 主根整合后统一跑全量 `pytest` 与 `check.sh`；E8-2 时延与 250 ms/15 s 的逐项对照
  可在整合后由基准测试补齐。
- 人工 Golden 审核后，E8-3 的正式空间精度可升级。
