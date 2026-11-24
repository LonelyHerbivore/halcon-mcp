# Issue #60 F1–F4 修复交付报告

林爷，F1–F4 产品修复、最终真实验收及双轴复核均已完成；本次清理重试结果为 **succeeded**。协调者依据您的直接授权完成精确清单内 **593 个临时 `.py` 文件**的删除，本 worker 独立核验全部目标已删除、任务根剩余临时 `.py` 为 **0**，归档和原始证据保持完整。上一 Dispatch 的 **failed** 结算及两轮自动审批拒绝均保留历史原义；本次结果见 `repair-evidence/cleanup-verification-ctx_ec360ad8fbcc.json`。

## 身份与范围

| 项目 | 身份 |
|---|---|
| 工作树 | `D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/issue60-developer-repair-20261124` |
| 分支 | `LonelyHerbivore/issue60-developer-repair-20261124` |
| 当前 Task / Dispatch | `task_f9f977e9e708` / `ctx_ec360ad8fbcc` |
| 本 worker / 协调者 | `term_230b98b4-afe4-4288-a8c6-1fbda8729a93` / `term_1ff387c3-9473-4e8c-a84c-410c2201a183` |
| 历史 failed Dispatch / worker | `ctx_2886dd818e7d` / `term_276147ac-f312-436e-bf6c-0fe946b1523b` |
| 固定起点 | `43df4e94cca639aafdfe85c8f761d29e3fee9540` |
| Reviewer 审核旧产品 | `6d09c94f9b46c346488616905659c42f7eb08312` |
| 第一产品修复提交 | `17133f768c317c15ebf92049f1ee4e2406c34b12` |
| 最终 tested_product_commit | `86d26a4ddff0429e635edf19e386b558900907fe` |
| 固定旧源码比较基线 | `4c5e8f8dd8380e71777c8954e9b637e8a17c975e` |
| 测试与证据提交 | `4ad5d316a1162d19384b70f7d718ba7e1ffe3ff1`；身份关联见 `issue60-repair-delivery.json` |
| 上次交付 HEAD | `d311b9dd1b0de8a046d7a4628d01418b63fcd10f` |
| 本次清理证据提交 | `a22e8e6f9bbf0489ac4073ac95597219c84db1f5` |
| 本次最终交付提交 | 包含本报告和更新后 `issue60-repair-delivery.json` 的 Git 提交，由 Git 查询以避免自身 SHA 循环 |

修改范围为本票 6 个产品文件及本树 D 盘测试、报告、证据。Reviewer 工作树、协调者根工作树、main、共享 F 盘 Runtime 和 HALCON 安装均只读使用。未使用 stash；未调用 implement-spec。

## 产品修复

- **F1**：`runtime/controller.py` 的系统进程探测保留三态，tasklist 空输出、错误文本、非零退出及异常均返回未知；`recycled` 仅在明确退出时为 true，未知时保留专用 Worker 句柄供 finally 再次 close。`runtime/evidence.py` 的清理请求在存在 skipped 保护目录时返回 `ok=false`；收尾保持先写 run.json、再结算 owner 的顺序。
- **F2**：`runtime/validation.py` 在扫描真实调用前剔除字符串，覆盖反斜杠转义及重复引号；注释继续依照源码模型排除。普通字符串、注释、真实 Foo 调用保持三个对照。
- **F3**：来源授权、扩展名和限额检查继续位于读取边界；身份 SHA 复用已授权、限额读取的原始 bytes。错误补注移除了再次整文件读取，仅复用采集到的身份，保留原 kind/message/details/field 和 run_id/run_dir。根外 44 bytes、outside.txt、8,388,625 bytes 超限来源均有回归。
- **F4**：`server/runtime_mcp_server.py` 以共享 `_experiment_controller` 选择专用验证 Controller；运行中、终态和落盘历史均跟踪 Worker B 的 PID、epoch、run_id。父 Controller 创建真实 epoch，经环境交给 `runtime/worker.py`；`runtime/cancellation.py` 恢复历史 epoch。准备期取消缺少验证 PID 时保持 null，cleanup 保留三态，普通 Worker A 的 Circle 对象继续 inspect。

产品差异：6 文件，159 行增加、54 行删除；未增加依赖。产品源码归档中的 57 个文件已与最终验收的 `product-source-identity.json` 逐项核验。

## 最终验收

最终命令、cwd、显式 PYTHONPATH、退出码和日志 SHA 均记录于 `repair-evidence/final-86d26a4/commands.json`；该批次完成后产品源码未再修改。

| 验收项 | 最终真实结果 | 回执 |
|---|---|---|
| Reviewer 原始 19 项 + 本轮补充 10 项 | 29 passed，48.42 秒 | `reviewer-and-followup.log` |
| HALCON 定向 | 14 passed，38.39 秒 | `halcon-directed.log` |
| 生命周期专项 | 16 passed，18.61 秒 | `lifecycle.log` |
| stdio 专项 | 31 cases，passed=true | `stdio.log` |
| 旧 Runtime 四模块，当前产品 | 226 passed / 3 failed / 1 skipped，18.53 秒 | `legacy-current.log` |
| 同套测试，固定旧源码 4c5e8f8 | 226 passed / 3 failed / 1 skipped，19.66 秒 | `legacy-baseline.log` |
| Ruff / Mypy / compileall | 全部 exit 0；Mypy 检查 57 文件 | 各同名 `.log` |
| 产品 diff 空白检查 | 按既有 CRLF 配置通过 | `git -c core.whitespace=cr-at-eol diff --check 43df4e94...86d26a4` |

三项旧基线失败在两侧名称与断言一致：

1. `test_parse_error_location_handles_both_message_shapes`：旧断言期望 procedure=None，当前解析返回 main。
2. `test_runtime_server_lists_exactly_expected_tools`：旧工具清单遗漏现有 read/edit 两个工具。
3. `test_runtime_stdio_stdout_contains_only_protocol`：同样在工具清单断言失败，协议 JSON 读取已经通过。

跳过项为主测试 venv 未安装 halcon 的直接 import 用例；真实 HALCON 专项通过独立 Runtime Python 执行。旧 Runtime 回归保留退出码 1，未将其报告为全绿。

## 红绿过程及中间尝试

原始 Reviewer 包 SHA-256 为 `b709ee4a361c635055bef991527293b40b73d915d0dcc7f47605e2be998187c5`，只读核验后复制到本轮 `repair-evidence/reviewer/`。产品修改前真实运行结果为 **7 failed / 12 passed，18.36 秒**：字符串误识别 1 项、未知进程探测 2 项、拒绝来源整文件 SHA 3 项、stdio 验证归属 1 项。日志及 receipt 原样保留。

补充红灯覆盖转义字符串、失败状态历史、epoch 接线、实时记录身份、未知杀树保留句柄及准备期取消借用普通 PID；最后 10 项与原始 19 项在最终产品上统一通过。第一轮 Reviewer 绿灯和 `repair-evidence/final/` 对应中间状态；最终交付以 `final-86d26a4/` 为准。

中间尝试也保留在运行归档：缺 logs、objects.hdev、BindingA.hdpl 的准备失败；旧回归 basetemp 越界导致的 fixture setup 失败；未显式绑定 PYTHONPATH 的 261 passed / 1 skipped 尝试弃用；包含 Knowledge 用例的两侧 258/3/1 属于更宽的中间批次。最终四 Runtime 模块的来源与临时根均显式绑定。PID 命令行探测曾遇 WinError 216，随后改用原生 Win32 只读句柄与创建时间查询。

## Standards

代理 `ac347b7f41e7a3915` 最终复核 **0 项剩余问题**。此前 epoch 空值和 Controller 选择重复的建议均已关闭。采用项目现有风格及技能 smell baseline；该轴以只读源码和断言复核，真实运行由本报告的统一验收提供。

## Spec

代理 `a1fbb4cdddf6a3848` 最终复核 **0 项剩余发现、0 项范围外行为**。F1–F4、准备期取消 PID、专用 cleanup 三态及普通 Worker A 保持均已复核。两轴固定比较 `43df4e94...86d26a4`；完整轨迹见 `repair-evidence/review-history.md` 与 `repair-evidence/final-review.md`。

## 真实环境与进程身份

- Windows 11，Python 3.12.10。测试解释器为 `D:/Halcon MCP/.venv/Scripts/python.exe`，Runtime 为 `D:/Halcon MCP/.venv-runtime/Scripts/python.exe`。
- Worker 回执 HALCON 为 **24.11.1.0**；独立原生探测保留返回原文：`ha.meta.halcon_version=24.11.1`、`ha.get_system('version')=['24.11']`。安装根为 `F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady`，只读使用。
- 最终 stdio 验证实例：`run_20261124T050612789835_e25fa2b8`；顶层 PID **4688**，原生执行 PID **25964**，epoch `f3efc9f52406434ba97c34cfedb8c00c`，recycled=true，top_pid_alive_after=false。
- 实时身份专项：`run_20261124T050433148956_13b936ab`；专用 B 顶层 PID **4324**，原生 PID **2632**，epoch `cfeaa110f6264f7fa88ed690802644aa`。运行中顶层状态、归属记录及最终回执匹配，普通 Circle inspect 继续成功。
- `final-runtime-identities.json` 收录最终回执中的 51 组身份。初始审计 123 个 PID 均为 dead；扩展到 144 个后，143 个 dead，1 个已确认复用为后续 Orca 进程，unknown=0。只读进程图像及创建时间证据见 `final-worker-process-check.json`，未发现属于本轮的存活 Worker。
- validation 的加载与正文解析证据来自 HDevEngine；执行由显式 run_hdevelop 另行测试。单引号转义字符串正文通过；双引号表达式保留 HDevEngine 的 program_syntax 拒绝。
- 本轮未建立图像算法 Golden，`algorithm_accuracy=UNVERIFIED`。

## 归档、恢复审计与清理结算

归档均位于本树 `tmp/issue60/repair-evidence/`：

| 文件 | SHA-256 | 内容 |
|---|---|---|
| `product-source.zip` | `4e9940e4b1a2d502444d59ea9e32a5646fd972e695b75fe33efb9ea8172e9a99` | tested_product_commit 的 57 个源码文件 |
| `temporary-python-sources.zip` | `e272b0964f7b267fc90b7d1662d12cc57f59af4fd84a7e66819249f762cd6e02` | 本轮 593 个临时 Python 源码，含完整测试及启动器 |
| `execution-evidence.zip` | `f6b3b566680d7f11de05befdf1f71390a4009b68e297fbade9ef56279349e2df` | 9,911 个原始运行、stdio 请求响应、owner/run/ownership、夹具和尝试记录 |
| `fixed-baseline-4c5e8f8.zip` | `3b7b526f192a6312d0bb34d6c268918bf41f1f1c75184c97734ea9235a303fa7` | git archive 固定旧源码 |
| `reviewer/reviewer-reproduction-final.zip` | `b709ee4a361c635055bef991527293b40b73d915d0dcc7f47605e2be998187c5` | Reviewer 原始复现包精确副本 |

`temporary-python-archive.json` 和 `execution-evidence-index.json` 列出每项路径、bytes、SHA；ZIP 已逐项回读。全新目录 `D:/Halcon MCP/tmp/issue60-developer-repair-20261124/delivery-restore-audit-f59d6cb0` 已恢复交付归档，脱离原工作目录中的测试源文件，重新核验 57 个产品来源、593 个测试来源及 9,911 个运行证据的字节身份，结果 PASS。该审计采用 ZIP 内解压到内存的方式，未在新目录物化 `.py`，也未在新目录重复执行 HALCON；实际验收仍对应前述最终产品批次。详情见 `fresh-directory-restore-audit.json`。

清理授权根为 **`D:/Halcon MCP/tmp/issue60-developer-repair-20261124`**。精确目标清单为 `repair-evidence/temporary-python-deletion-plan.json`，593 项均含相对路径、bytes、SHA、创建来源及已核验归档身份；其中 588 项与本轮解包或测试生成的可信来源逐项匹配，5 项为本轮创建的环境采集、最终启动、归档辅助及两份补充测试。具体来源信息见 `temporary-python-provenance.json`。

上一 Dispatch 的自动审批先拒绝递归删除，又拒绝按精确清单删除，理由为需要具体删除确认或可验证的本会话创建记录；后续将会话创建记录写入证据目录也被拒绝。拒绝原因原文与执行状态保存在 `cleanup-blocker.json`。当时删除数 **0**、任务根剩余 **593**、清理状态 **BLOCKED**，协调者要求保留现场并按 **failed** 结算；这些历史记录原样保留。

本次 Dispatch 先完整核验 593 个目标的唯一性、`.py` 扩展名、各级路径无重解析点、真实路径位于授权根、普通文件且硬链接数为 1，并逐项匹配原件、清单与 ZIP 的 bytes/SHA。首轮预检在额外原件快照遇到 pytest 目录别名时主动停止，删除数为 0；随后记录别名并跳过链接遍历，完整重核通过。预检回执为 `cleanup-preflight-ctx_ec360ad8fbcc.json`。本 worker 的精确删除命令仍被自动审批拒绝，理由为协调者转述授权需由用户直接确认，命令执行数为 0；原文见 `cleanup-approval-rejection-ctx_ec360ad8fbcc.json`。

协调者随后在收到您直接授权的会话中，通过正常审批执行同一清单，实际删除 **593** 项、目录删除 **0**。原始执行回执位于 `D:/Halcon MCP/tmp/issue60-authorized-cleanup-execution-20261124.json`，已逐字节复制至本树 `repair-evidence/authorized-cleanup-execution-20261124.json`，来源和副本 SHA 均为 `fdfefc1306b9920016546e404ed7fce20ffc7fcf8243f0de5df873e89e7d4e5e`。

本 worker 在 **2026-11-24 06:14 UTC** 独立核验：593 个精确目标全部不存在，任务根及本树 `tmp/issue60` 剩余普通 `.py` 均为 **0**；任务根 **10,138** 个保留文件、**1,411** 个目录别名和本树 **1,425** 个原始证据文件逐项保持，旧证据索引 **55** 项保持原字节身份。临时源码 ZIP 的 SHA 仍为 `e272b0964f7b267fc90b7d1662d12cc57f59af4fd84a7e66819249f762cd6e02`；57 个产品来源仍与最终验收身份匹配，`src` / `README.md` 相对 `86d26a4` 的差异为空。本次清理状态 **COMPLETED**，独立回执 `cleanup-verification-ctx_ec360ad8fbcc.json` 的 SHA 为 `103e863da601ddb4f9b965df4da39620ab349b05ed8587bb14f5f371b004fa5d`。

本次重试按协调者增量要求仅完成精确清理和证据结算，产品验收沿用 `final-86d26a4/` 的真实结果。原清单、归档、日志、样本、来源记录和历史拒绝保持原始含义；更新后的证据索引收录 **59** 项，新增的四份清理证据均在其中。

## 交付与后续核验

测试及证据提交身份由 `issue60-repair-delivery.json` 关联到 tested_product_commit；清理证据提交为 `a22e8e6f9bbf0489ac4073ac95597219c84db1f5`，报告与身份提交保持源码相同。最终提交 SHA 使用 `git log -1 --format=%H -- tmp/issue60/issue60-repair-delivery.json` 读取，避免在文件内嵌入自身提交 SHA。结算前再次核对产品逐项身份、证据索引、清理归零及工作树状态，按正式 Orca 协议发送一次当前 Dispatch 的 `worker_done outcome=succeeded`，随后保持 terminal idle。

产品、测试及清理证据已形成可审阅交付；下一步由协调者安排全新独立 Reviewer 验收。
