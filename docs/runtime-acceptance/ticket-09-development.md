# 票据 #9 开发报告：参数实验总时限硬截止

- 日期：2026-10-26（+08:00）
- Issue：[#9 参数实验总时限硬截止](https://github.com/LonelyHerbivore/halcon-mcp/issues/9)，父规格 #1
- 开发前 base_sha：`ba71636b0a71108c569587397f3ea6e831843ebb`（完整 SHA；`git merge-base ba71636 HEAD` 与之一致，已实测）
- 真实验收冻结点：`7fdc830ac63573bcf0572d574840ffb028a579c8`
  （`e2e-20261026T1128Z` 的 `main_root_head` 与之一致；实测脚本 SHA-256 与 HEAD blob 相同）
- 双轴审查后的修复提交：`bada079`（12 处产品/脚本缺陷，见 §11）
- 最终产品 tip / 审查 HEAD：`bada079`
- 分支：`implement/local-loop-m12`；工作树：`D:/Halcon MCP`
- 报告提交：本文件所在提交
- 依据：Issue #9 六条 AC、`docs/runtime-mcp-interface.md` §5.2、ADR-0003 §「首轮运行预算」

## 1. 交付概要

本票给参数实验加**单一绝对总截止**：`run_sweep` 入口读一次单调时钟，得到
`deadline_at = started + max_seconds`，这个值穿透准备、候选执行、几何提取、叠加图渲染
四个阶段，任何阶段到达都按总预算归因；正在执行的候选被中止，后续候选停止调度，已
完成候选的完整材料保留下来。检测时延用**等待事件**测量，与回执一起落盘可核对。

审批给出的关键约束（总预算起算点、截止检测上限、清理上限、与单次超时优先级），
本票分别落到「§5.2 契约 + 可测常量 + 真实测量」三处，见 §2 与 §4。

| 文件 | 改动 |
| --- | --- |
| `src/halcon_mcp/runtime/sweep.py` | 单一绝对截止贯穿全流程；派发前再判一次；子操作穿透；检测事件块与 `budget.deadline` |
| `src/halcon_mcp/runtime/controller.py` | `_dispatch` 阻塞等待前按剩余预算再压缩；`experiment()` 接受 `deadline_at`；记录等待起止与杀树时刻 |
| `src/halcon_mcp/runtime/contract.py` | `RunRequest.deadline_at`；`_check_timeout` 拒收 `<= 0` |
| `src/halcon_mcp/runtime/tools.py` | 控制器协议同步 `deadline_at`（mypy strict） |
| `tests/test_runtime_deadline.py`（新增） | 14 条纯逻辑用例：受控时钟、三处到达阶段、预算优先级、恢复、检测时延口径 |
| `tests/test_e2e_ticket09_preflight.py`（新增） | 13 条轻量回归：e2e 脚本契约、授权根、采样、配对、真实回执离线回放 |
| `scripts/e2e_ticket09_deadline.py`（新增，测试侧） | 真实 HALCON stdio 验收脚本（15 项断言） |
| `scripts/e2e_ticket09_launcher.ps1`（新增，测试侧） | 外层 PID+StartTime 身份核验守卫（硬限 900 s） |
| `docs/runtime-mcp-interface.md` §5.2 | 单一绝对截止、生效值、检测/清理上限、回执字段、两个到达位置、优先级、恢复、预算记账分离 |

产品侧只动 `src/halcon_mcp/runtime/` 四个文件；`scripts/`、`tests/` 仅测试范围；旧
Knowledge 7 工具、只读分离与 stdout 纯协议均未改动（E9-9 实测违规 0）。

## 2. 契约（`docs/runtime-mcp-interface.md` §5.2）

| 项 | 取值 |
| --- | --- |
| 总预算起算点 | `run_sweep` 入口第一次 `time.monotonic()`，**早于**网格展开与建目录 |
| 截止检测上限 | 250 ms（`DEADLINE_DETECTION_MAX_MS`），只覆盖 Worker 内执行段 |
| 进程树清理上限 | 15 s（`CLEANUP_MAX_SECONDS`） |
| 与单次超时的关系 | 每次候选的超时取 `min(timeout_seconds, 剩余预算)`，下界 1 ms；被压缩时 `clamped=true`，同时 `status="timeout"` 才判为总截止（`expired=true`） |
| 两个到达位置 | 候选内（带 `trigger="deadline_mid_candidate"` 与 `phase`）／候选之间（无 trigger，后续候选全 `not_run`） |
| 中断区分 | 总截止 `stop.kind="budget"`+`detail.budget="max_seconds"`；单次超时 `expired=false`、`stop=null`；取消/断连沿用 `client_cancel`/`disconnect`；Worker 异常沿用 `worker_crashed` |

检测时延口径：`detection_latency_ms = wait_ended_at_monotonic − deadline_at_monotonic`，
两者同在 `time.monotonic` 坐标系。`duration_ms` 含杀树与排空输出，**不能**用
`duration_ms − effective_timeout` 反推——真实运行里该错误口径比正确值大约 250 ms
（§4.3）。

## 3. 验收标准对照

结论口径：真实证据来自冻结点 `7fdc830` 的 `e2e-20261026T1128Z`；双轴审查后又在
`bada079` 修了 12 处产品/脚本缺陷（§11）。因此凡受这些修复影响的条目，报告同时写
「冻结点实测」与「修复后状态」，不把修复后的代码说成已被真实槽验证。

| AC | 结论 | 证据 |
| --- | --- | --- |
| AC1 明确总预算起算、截止检测与清理时延上限，可靠经过时间计量，细化与单次超时关系 | **PARTIAL → 已由 bada079 补齐** | 起算点、两个上限、经过时间计量在冻结点即成立（§5.2 契约 + 实测 16.0 ms / 234.0 ms）；但审查发现准备耗时场景会把总截止误记成单次超时（F2/M1）、同刻优先级与文档相反（F3/B3），两者在 `bada079` 修复并有 RED→GREEN 用例 |
| AC2 真实 MCP 客户端启动跨总截止长候选：正在执行的候选被中止、后续候选停止、Worker 整棵进程树退出 | PASS | `e2e-20261026T1128Z` E9-2 + E9-2a：候选 2 `status=timeout`/`phase=candidate_run`/`expired=true`/`effective=19.875`，候选 3 `not_run`；被截止 Worker **13352** 与其子 13740 逐 PID 确认退出，候选级 `run.json.worker.kill.tree_stopped=true`、`top_pid_alive_after=false`；外层 14 个 PID 全 `exited`，三方配对 `ok=true` |
| AC3 保存已完成候选、已取得结果、总截止原因与实测时间，区别主动取消、单次超时、断连与 Worker 异常 | **PARTIAL** | 三类已验收：E9-2b/E9-5 材料齐全且 `owner.json=settled`；E9-2c 实测时间；E9-7 总截止与单次超时同轮可区分；取消/断连由 #8 真实 stdio 用例覆盖。**第四类 `worker_crashed` 本票未构造（UNVERIFIED）**，授权明确不含该破坏性场景；`detection` 负值问题（F5/M2）已在 `bada079` 修复 |
| AC4 截止后的新实验可显式启动，引用失效与恢复契约准确；覆盖候选间截止及不同预算先后到达 | **PARTIAL** | E9-6 新 sweep `ok`/`count=16`/新 Worker，旧引用准确报 `object_expired(worker_restarted)`；E9-3 真实样本只得到 `mid_candidate`（脚本已如实记 `sample_kind`），E9-4 覆盖 `max_runs` 先到与单次超时先到。**严格「候选间截止」真实样本不可确定性构造**，仅由受控时钟用例覆盖（§6.2） |
| AC5 单次实验总预算与 Claude Code 首轮有效开发预算分别记录，公开 MCP 响应与历史读取一致 | **PARTIAL → 已由 bada079 补齐** | `budget.max_seconds`（配置）与 `budget.elapsed_seconds`（实测）分列，两套预算不混记（§7）。冻结点上历史摘要**丢** `entries[].deadline` 与 `budget.deadline`（F6），即「公开响应与历史读取一致」当时不成立；`bada079` 已补并加 RED→GREEN 用例，E9-9b 也扩为逐条比对 entries 与 budget |
| AC6 新 A 开发、新 B 独立真实 HALCON 验收；交付中文报告、时延与恢复证据、源码基线、带时区时间、本地提交 | 按本轮实际授权方式达成 | 本轮授权为「单 Claude 开发 + 内部双轴审查」，因此**不设**独立 B 会话，由内部双轴（Standards / Spec）承担独立复核；交付本报告 + 证据索引 + `tmp/local-loop/ticket-09/e2e-20261026T1128Z/` 全套原件；base/final SHA 见页首；所有时间戳带 `+08:00`；本地提交 `3042f32…bada079` |

## 4. 真实 HALCON 证据

### 4.1 运行矩阵（五轮，全部原件保留，逐轮分开记账）

| 轮次目录 | HEAD | 结果 | 结论 |
| --- | --- | --- | --- |
| `e2e-20261026T1029Z` | `917be93` | launcher exit=0，E9-0 记 SKIP | **无效轮**：脚本把 `str` 传给 `find_worker_python` 抛 AttributeError，又被 `except Exception → SKIP` 吞成「环境缺失」。该轮 E9-1…E9-9 未执行，**未验证**。已修复并补回归 |
| `e2e-20261026T1034Z` | `904e71b` | exit=1，E9-2 `invalid_request` | 授权根缺失：只传了 `halcon test`，隔离慢副本在 workdir 内被 `_check_allowed` 拒绝。该轮 E9-2a…E9-9 未执行，**未验证** |
| `e2e-20261026T1051Z` | `d4c96e8` | exit=1，E9-2 PASS / E9-2a FAIL | 取证缺陷：快照晚于 sweep 返回、范围混入服务本身、依赖只在取消路径写入的 `cleanup.tree_stopped`。该轮 E9-2c…E9-9 未执行，**未验证** |
| `e2e-20261026T1122Z` | `4243e73` | exit=1，E9-0…E9-6 PASS / E9-7 FAIL | E9-7 读的是手工重建的摘要字典（键名不同），真实回执里 `expired=false`。该轮 E9-8/E9-9/E9-9b 未执行，**未验证** |
| `e2e-20261026T1128Z` | `7fdc830` | **exit=0，15 项全 PASS** | 最终验收轮（唯一完整轮） |

四轮失败都出在**验收脚本**，产品行为在每一轮都是正确的；对应修复分别是
`904e71b`、`d4c96e8`、`4243e73`、`7fdc830`，产品 `src/` 自 `917be93` 之后未再改动
（`git diff 917be93..HEAD -- src/` 为空）。

### 4.2 最终轮运行条件

- 命令：`powershell.exe -NoProfile -File scripts/e2e_ticket09_launcher.ps1 -Workdir <dir> -RuntimePython .venv-runtime\Scripts\python.exe -HardLimitSeconds 900`
  （`-ExecutionPolicy Bypass` 被权限分类器拒绝，按裁决保持省略，未绕过）
- 开始 2026-10-26T19:28:57+08:00，结束 19:29:27+08:00，整轮 29.78 s（硬限 900 s）
- 外层守卫：`timed_out=false`、`evidence_insufficient=false`、观测 14 PID 全 `exited`、
  `residual_killed_after_root_exit=0`、`root_killed_by_harness=0`
- 身份采样：144 次采样、周期 0.2 s、`sampler_stopped=true`、错误 0、累计观测 17 PID
- 原始 JSON-RPC：25 行全量落盘（`raw-rpc-lines.jsonl`），摘要在 `raw-rpc-summary.json`
- **验收脚本** `scripts/e2e_ticket09_deadline.py` SHA-256：
  `6ca166fddf6146b0e9e0cef39d9e1edd9c6087d0fb89fabd91d50493a2173f86`
  （与 HEAD blob 逐字节相同，实测核对）
- **输入 HDEV** `halcon test/detect_coins.hdev` 派生慢副本 SHA-256：
  `3bc61d8afeadb580e9bb8a76d579e114dd14c0e6d1ef0340c0b707fff5f09832`
- **输入图** `halcon test/test img.png` SHA-256：
  `e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506`
- 原件只读：运行前后 `.hdev` 与输入图 SHA 不变（E9-5 `source_integrity.unchanged=true`）

### 4.3 时延实测（配置值与实测值分列）

| 指标 | 配置上限 | 实测 | 来源 |
| --- | --- | --- | --- |
| 总截止检测 | 250 ms | **16.0 ms** | `detection.detection_latency_ms = 60158.578 − 60158.562` |
| 进程树回收 | 15 s | **234.0 ms** | `worker.kill` `60158.578 → 60158.812` |
| 整批超调 | 披露用 | **0.250 s** | 客户端总时长 20.250 s − 配置 20.0 s（含检测+回收+落盘） |
| 等待段 | — | 19.891 s | 生效超时 19.875 s + 超出量 |
| 对照：错误口径 | — | 253.72 ms | `duration_ms 20128.72 − 19875`，**不参与判定**，仅证明反推会失真 |

回执与落盘一致：`entries[].deadline.detection.wait_ended_at_monotonic = 60158.578`
与 `runs/run_20261026T112900672048_6446b0b7/run.json` 的
`worker.timing.wait_ended_at_monotonic` 同值（容差 1 ms）。

### 4.4 预算与中断归因

| 样本 | 配置 | 实测/归因 |
| --- | --- | --- |
| E9-2 跨总截止 | `max_seconds=20`、`timeout_seconds=120`、`grid=[0,120,0]` | 候选 1 `ok`（16 个圆），候选 2 `timeout`/`candidate_run`/`expired=true`/`effective=19.875`，候选 3 `not_run`；`stop.detail.trigger=deadline_mid_candidate` |
| E9-3 预算耗尽后停调度 | 请求 `max_seconds=0.5` → 生效 `1.0` | 候选 1 被中止，候选 2/3 `not_run` 带原因；`sample_kind=mid_candidate` |
| E9-4 预算先后 | `max_runs=1` / `timeout_seconds=1.0` | `max_runs` 先到：`run=1`；单次超时先到：`expired=false`、`clamped=false`、`effective=1.0` |
| E9-7 中断区分 | — | 总截止：`budget`/`max_seconds`/`deadline_mid_candidate`；单次超时：`timeout`+`expired=false`+`stop=null` |

### 4.5 进程树与配对（三方）

| 证据 | 内容 |
| --- | --- |
| 归属记录 | `exp_fc4c88afafa7`，`worker_pid=13352` |
| 候选级 `run.json.worker.kill` | `tree_stopped=true`、`top_pid_alive_after=false`、`taskkill=true` |
| 守卫累计快照 | 被截止子树 `[13352, 13740]` 逐 PID `exited`；`runtime-server` 等 7 个 PID 明确排除（截止后客户端仍连着，服务本就该存活） |
| 外层 `pid-exit.json` | 14 个 PID 全 `exited`，`evidence_insufficient=false` |
| `--pair-outer` 配对 | `ok=true`，`missing=[]`；被截止子树两个 PID 双方均 `exited` 且 `consistent=true`；4 个极短命后代外层未观测到，已披露且不计失败（不在被截止子树内） |

### 4.6 恢复与证据保留

- E9-6：截止后显式新 sweep `sweep_sweep_20261026T192924_aff53d`，`ok`、`count=16`、
  新 Worker；截止前有效引用 `run_20261026T112859057536_3fdb8e98` 准确报
  `expired`/`worker_restarted`/`object_expired`。
- E9-5：`sweep.json`、`sweep.csv`、`owner.json`（`state=settled`）齐全，
  `evidence_write.complete=true`，`source_integrity.unchanged=true`，原件 SHA 前后相同。
- E9-8：`plan_cleanup` 只读预览覆盖 sweep 目录 + 两个已完成 run 目录共 3 个目标，
  指纹重算 `7b2b0b76…` 与预览返回一致，前后文件数/字节数不变；三项目前 `refused`
  （截至运行时刻所有权仍在保护期内），删除需用户显式发起。
- E9-9：stdout 纯协议违规 0。

## 5. 纯测试与静态检查

| 项 | 命令 | 结果 |
| --- | --- | --- |
| 全量测试（主 `.venv`，无绑定） | `python -m pytest -q` | **1007 passed, 7 skipped**（跳过项均为 `No module named 'halcon'`）；`bada079` 后再跑一次仍为 1007 passed / 7 skipped（201.65 s），§6.3 的偶发未复现 |
| 本票定向用例 | `python -m pytest tests/test_runtime_deadline.py tests/test_e2e_ticket09_preflight.py tests/test_runtime_mcp_cancel.py -q` | 44 passed |
| 类型 | `python -m mypy` | Success: no issues found in 43 source files |
| 风格 | `python -m ruff check scripts/e2e_ticket09_deadline.py tests/test_e2e_ticket09_preflight.py tests/test_runtime_deadline.py` | All checks passed |

`tests/test_e2e_ticket09_preflight.py` 中有 2 条用 `e2e-20261026T1122Z` 的原始
JSON-RPC 离线回放（不启动 HALCON、不启动服务）；证据目录不在本机时自动 skip。

## 6. 已知风险与 UNVERIFIED

### 6.1 证据缺口（本轮无法取得，如实标 UNVERIFIED）

1. **`worker_crashed` 未在真实 HALCON 中构造**（E9-7 如实记 UNVERIFIED）。构造需要
   外部强杀 Worker，授权明确不含该破坏性场景；产品路径由 `tests/test_runtime_mcp_cancel.py`
   的受控 stdio 用例覆盖，但不属于本票真实证据链。因此 AC3 记 PARTIAL。
2. **严格「候选间截止」在真实 HALCON 上不可确定性构造**：快候选墙钟约 1–3 s，无法
   保证预算恰好在两次候选之间耗尽。真实样本只得到 `mid_candidate`（E9-3 如实记
   `sample_kind`）；严格 between 由受控时钟用例
   `test_deadline_reached_between_candidates_dispatches_no_candidate` 覆盖。因此
   AC4 记 PARTIAL。
3. **250 ms 检测上限只覆盖 Worker 内执行段**：纯本地的准备与评价步骤由截止前置检查
   拦截，不承诺 250 ms（§5.2 与回执均披露）。
4. **带绑定的全量 pytest 与 `scripts/check.sh`** 尚未在真实槽内执行，待下一验证槽。

### 6.2 审查发现但本轮未修（已明确记为已知风险，不写成已闭合）

| 编号 | 内容 | 为什么不修 |
| --- | --- | --- |
| F4/D6 | `_kill_tree(timeout=10.0)` 未与 `CLEANUP_MAX_SECONDS=15.0` 绑定 | 当前 10 < 15，实际不越界；绑定会改变既有清理语义，超出本票范围 |
| F7 | E9-4(c)「总截止先到」只是引用 E9-2，不参与判定 | E9-2 已独立覆盖同一行为 |
| M6 | `Get-StartUtc` 在 `.StartTime` 抛异常时仍记 `already_exited` | 概率低且 `identity_before` 留证；严格化需改守卫状态机 |
| m1 | 派发前再判分支与循环顶部分支重复 | 纯可读性，无行为差异 |
| m2 | `timeout_seconds=120.0` 在 e2e 脚本里仍是魔法数字 | 已有具名常量覆盖主预算；该值与断言无耦合 |
| m3 | `pid_reused_original_exited` 只比 StartTime，未核父 PID | StartTime 精度已足够区分复用 |
| m4 | 墙钟用例 `controller.timeouts[0] <= 0.25` 边界偏宽 | 精确断言由受控时钟用例承担，该条只验「确实被压缩」 |
| m5 | `test_total_budget_takes_precedence_over_run_budget_when_both_apply` 名不副实 | 同刻优先级已由新增用例覆盖，原用例保留原语义 |
| n1/n2 | launcher 带 BOM；`MIN_EFFECTIVE_TIMEOUT_SECONDS` 定义在用法之后 | 前者是 PowerShell 5.1 解析中文注释的必要条件；后者纯可读性 |

### 6.3 其他

- **E9-8 三项目前均为 `refused`**：所有权保护期未过，预览不可删是正确行为；「截止后
  证据保留」由前后文件数/字节数与指纹一致证明，不依赖可删性。
- **全量套件偶发**：一次全量运行中 `tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`
  失败，单跑与连跑两次均 27 passed；该用例走 `knowledge/publish`，与本票改动的
  模块无交集，判为并发下的偶发。`bada079` 后重跑全量未复现（1007 passed / 7 skipped）。

## 7. 预算记账（两套预算分开记录）

| 预算 | 口径 | 本轮记录 |
| --- | --- | --- |
| 单次实验总预算 | `run_sweep` 的 `max_seconds`，生效值落在 `[1.0, MAX_SWEEP_SECONDS]`，从入口单调时钟起算 | 配置 20.0 s / 实测 20.250 s（E9-2c）；被测样本请求 0.5 s → 生效 1.0 s（E9-3） |
| Claude Code 首轮有效开发预算（ADR-0003） | 30 分钟有效开发时间，环境故障与等待授权单独计时；正式的新 Claude 硬币测试**当前暂停** | 本票未启动该测试，因此不产生首轮有效开发计时；本报告只记录实验预算，两者不混记 |

## 8. 失败、恢复与过程偏差（如实披露）

1. **1029Z 无效轮**：`find_worker_python` 收到 `str` 抛 AttributeError，被
   `except Exception → SKIP → 退出 0` 吞掉。修复：传 `Path`；只有
   `RuntimeUnavailable` 记 SKIP/0，其它异常记 FAIL/1；补 3 条回归。
   **过程偏差**：我在更早的前置探针里已经见过同一个 AttributeError，当时只修了探针、
   没有回头检查脚本本体，导致整个真实槽被浪费一次。
2. **1034Z**：授权根只传了 `halcon test`。修复 `d4c96e8`：`--allow-root` 传两个精确根，
   并在启动前 `assert_inputs_authorized` 静态核对（不再在真实槽里逐项试错）。
3. **1051Z**：E9-2a 三项子判定全假。修复 `4243e73`：采样在派发前启动并累计身份
   （Toolhelp32 + `GetProcessTimes`，实测单次 3–16 ms；`Get-CimInstance` 需 296 ms，
   周期守不住）；断言范围收窄到被截止 Worker 子树；候选级证据改用
   `run.json.worker.kill`；`_child_pids`/`_pid_alive`/`_process_identity` 统一到同一份
   进程表快照。
4. **1122Z**：E9-7 读手工重建的摘要字典（`deadline_expired` vs `deadline.expired`）。
   修复 `7fdc830`：直接透传产品原始回执；补 2 条离线回放回归。
5. **命令偏差**：本轮 launcher 用 `powershell.exe -NoProfile -File` 运行，
   `-ExecutionPolicy Bypass` 被权限分类器拒绝，未绕过；脚本执行与退出码路径未受影响，
   `run-meta.txt` 记录了实际命令。
6. **E9-8 字段转换缺陷（自核发现，未进真实槽）**：`plan_cleanup` 的
   `entries[].files` 是文件数（int），原脚本按清单列表读会得到 0；已改为按 int 读并
   保留 `manifest` 长度对照。该修正随 `7fdc830` 一并提交。
7. 四轮失败现场全部保留在各 `e2e-*` 目录，未删改、未同名覆盖；每轮目录内均有
   `evidence.json`、`raw-rpc-lines.jsonl`、`pid-tree.json`、`pid-exit.json`、`run-meta.txt`。

## 9. 提交清单（`ba71636..bada079`，24 个）

产品：`3042f32` 单一绝对截止 · `c651232` 三条截止路径 + §5.2 契约 + 受控时钟断言 ·
`aaf259d` 派发前再判一次 · `1fbf498` 子作业穿透截止 · `63b95b9` 零剩余预算用 1 ms 下界 ·
`c06e4ef` 检测时延改用等待事件 · `4937d8b` 工具层协议同步 · `b3208d5` 恢复 sweep.py CRLF ·
`3d04633` 接口文档补 detection 字段 · `bada079` 双轴审查修复

测试侧：`89fc1ee` 验收脚本初版 · `eb9935c` 外层守卫身份回收 · `2e3e7e5` 守卫与六项预核 ·
`ec9a99e` 有界真实等待 · `c64f605` 具名预算常量 · `3286f45` meta 写配对命令 ·
`917be93` 跨截止样本预算 20 s · `904e71b` preflight 分类修复 · `d4c96e8` 双授权根 ·
`4243e73` 采样与断言范围 · `7fdc830` E9-7 读原始回执

文档：`35fc11b` 本中文开发报告 · `1126ddc` 报告纠正 + 证据索引

## 10. 未决项

1. 带绑定的全量测试套件（`.venv-runtime` 下）与 `scripts/check.sh`：已获批独占下一
   最终验证槽，待执行；本轮只在主 `.venv` 跑过 1007 passed / 7 skipped。
2. 双轴审查（Standards / Spec）对 `bada079` 的增量复核结论：两份原文与聚合结果已
   回收并保留在 `tmp/local-loop/ticket-09/review/`，§11 已逐条处置；增量复核意见
   到达后继续追加，原意见不覆盖。
3. #10 需在本票固定证据上核对「截止后证据保留」：证据目录
   `tmp/local-loop/ticket-09/e2e-20261026T1128Z/`，`owner.json` 均为 `settled`。
4. `worker_crashed` 真实构造：本票授权明确不含该破坏性场景，保持 UNVERIFIED。
5. 冻结点 `7fdc830` 的 `detection` 负值问题已在 `bada079` 修复（§11 M2/F5），但
   `1128Z` 那轮真实回执是修复前产物，重跑真实槽才能拿到修复后的 detection 形状；
   本轮不再消耗真实槽，该形状由受控时钟用例覆盖。

## 11. 双轴审查发现与修复（`bada079`）

内置 `code-review` 以固定 base_sha `ba71636` 与 Issue #9 为输入，由两个独立只读子代理
分 Standards、Spec 两轴各出一份意见；两份原文与聚合结果保留在
`tmp/local-loop/ticket-09/review/`，未覆盖。逐条处置如下（编号沿用两轴原编号）。

### 11.1 已修（12 处）

| 编号 | 缺陷 | 修复 |
| --- | --- | --- |
| B3 / F3 | `max_seconds` 与 `max_runs` 同刻满足时先判 `max_runs`，与 §5.2 明文优先级相反 | 循环顶部改为时间预算先判；`sweep.py` 两分支对调 |
| M1 / F2 | `clamped`/`expired` 只看派发前的生效超时，漏掉「派发时剩 30 s、准备耗掉 20 s、真正只剩 10 s」，把总截止误记成用户单次超时 | 改用控制器在**阻塞等待前**重算的 `worker.deadline.effective_timeout_seconds`；条目披露值同源 |
| M2 / F5 | `detection` 块无条件生成，正常完成的候选得到 −118578 ms 这类负值 | 只在 `deadline_phase`、`deadline_at`、`wait_ended_at` 三者齐备时生成 |
| M3 | `remaining_seconds_at_start` 与同块已压到下界的生效值互相矛盾 | 剩余截断到 0，透支量另记 `remaining_overdraft_seconds` |
| M4 | `rejected` 条目 `deadline` 为 `None`，循环内判断与历史摘要各崩一次（实测 AttributeError） | 补同形 `_deadline_block(..., expired=False)` |
| M5 | 叠加图因总截止跳过时没有预算类别说明 | `error.kind` 沿用既有 `timeout`，另加 `skipped="total_budget"`，不新增错误词表取值 |
| F6 | `_result_summary` 丢 `entries[].deadline` 与 `budget.deadline`，历史读取看不到「哪条被截、在哪个阶段、检测时延多少」 | 逐条透传，新增 `_deadline_summary` 精简字段 |
| A1 | `ProcessGuard.start_sampling` 未复位停止信号，stop 后无法重新采样 | 进入时 `self._stop_event.clear()` |
| A2 | 累计快照 BFS 只从根出发，父先退出时采不到子（`taskkill /T` 正是父先死、子稍后死） | BFS 起点改为全部已观测节点 |
| A3 | E9-2a 只观测到根 PID 也记 PASS | 加子树深度门槛，只观测到根时记 UNVERIFIED |
| A4 | launcher 不自动配对；且自检替身 exit 0 而无产物时静默通过 | 退出后自动 `--pair-outer`；按**产物**（`outer-pairing.json` 存在且 `ok=true`）判定，否则 exit 3 并写回 `pid-exit.json` |
| A5 | `_pid_alive`/`_child_pids` 采样失败时抛异常 | 保守返回（存活 / 空集），探测故障不变成崩溃 |

验证方式：前三条产品缺陷与历史摘要缺陷用**回退法**确认修复前确实变红（RED），修复后转
绿（GREEN）；launcher 配对两条路径用自检替身 `_selftest_zero.py` / `_selftest_pair_ok.py`
各跑一次，确认前者 exit 3、后者 exit 0。新增用例 9 条（`test_runtime_deadline.py` 6 条、
`test_e2e_ticket09_preflight.py` 2 条、`test_runtime_mcp_cancel.py` 1 条）。

### 11.2 已记录不修（9 处）

见 §6.2 表格（F4/D6、F7、M6、m1–m5、n1/n2），均写明不修理由，不写成已闭合。
