# Issue #60 第二轮 Reviewer 返修验收

林爷，本轮在原 Developer 工作树完成最小 Runtime 生命周期修复与独立可移交证据包。产品实际测试提交固定为 `6d09c94f9b46c346488616905659c42f7eb08312`；后续测试证据、证据包、最终身份提交分别记录。包外 `issue60-round2-report.md` 与 `issue60-round2-delivery-receipt.json` 提供最终 SHA、计数及提交矩阵。

## 修复结果

- `validate` 创建记录后统一处理目标解析、权限、来源、保护、可见性、过程缺失及准备期 stale 的预检拒绝；原始 `kind/message/details/field` 保留，并补 `run_id/run_dir`。
- 公开回执同时给出 `failure.details` 和旧 `error`；旧 `error.code/error.kind` 的映射保留，原始 ContractError 标识留在 failure。
- Worker 依赖缺失、歧义、stale、超时、取消及崩溃结论在写完 run.json 后收尾为 rejected/failed；成功验证为带 terminal 标记的 settled，清理侧可直接回收。
- 预检 run.json 写失败时保留 active 并披露写错误；原始失败信息继续保留。派发写 job.json 的 I/O 异常进入结构化 validation_dispatch_failed 终态。
- Worker 退出需有 PID 查询证据；退出未获确认时 recycled=false、owner 保持 active，成功验证改报 worker_cleanup_failed。验证杀树未确认时保留句柄，供 finally close 再次收尾；tasklist 非零退出按可能存活处理。
- 普通 `run_hdevelop` 仍由原 Worker 持有对象，owner 保留 active，验证后的 Region 仍可 inspect；现有 sweep/普通 settled 保守清理契约保持。

## 实测

| 集合 | 最终结果 | 证据 |
| --- | --- | --- |
| 真实 HALCON 24.11 定向 | 14 passed | pytest-directed.log |
| 生命周期公开入口专项 | 16 passed | tdd-green-final.log、lifecycle/green-6d09c94/ |
| 真实 MCP stdio | 31 cases passed | stdio-final.log、../stdio-receipts.json |
| 旧 Runtime 四模块 | 226 passed / 3 failed / 1 skipped | legacy-regression.log |
| 相同旧源码对照 | 226 passed / 3 failed / 1 skipped | legacy-baseline.log |
| 错误定位/几何子集（e58f7a2 补充快照） | 24 passed / 1 已知 failed | geometry-regression.log，与 geometry-baseline.log 相同 |
| Knowledge 七工具 | exit0，halcon_imported=false | knowledge-final.log |
| Ruff / Mypy / Compileall | 通过；57 source files | ruff.log、mypy.log、compileall.log |

真实版本 `24.11.1.0`；最终 stdio 有 16 个实际启动的独占验证 Worker，均回收且无存活 PID。MCP 取消实际发生在准备阶段，落盘 cancelled/130、owner rejected；专项独立覆盖 Worker 阶段 cancelled/130、timeout/124、stale_source/failed。原验收脚本要求每次取消均有 Worker，首次重跑因此在 27 项时触发旧假设；原始失败留于 stdio-preflight-cancel-attempt/，脚本随后按实际阶段核对 Worker 回收或准备期终态，31 项通过。

专项逐项保存公开回执、run.json、owner.json、真实清理预览及 execute_cleanup 结果。失败目录与成功 structure/load/body 目录均在归档后真实删除；普通执行对象目录在活会话下清理仍受保护，inspect count=1。HALCON 执行成功及对象数量仅证明本次契约验收，算法精度保留 UNVERIFIED。

历史三项失败为：旧 parse_error_location 期望 procedure=None，当前返回 main；旧工具清单缺少 read/edit 工具的直接清单断言及 stdio 清单断言。skip 为测试解释器缺 HALCON 绑定的旧测试；真实绑定由本轮定向与 stdio 使用独立 Runtime Python 实测。测试 Python 为 `D:/Halcon MCP/.venv/Scripts/python.exe`，Runtime Python 为 `D:/Halcon MCP/.venv-runtime/Scripts/python.exe`。

## 红绿顺序与偏差

初版产品补丁 `89217a9` 早于本轮新增生命周期专项测试，属于流程偏差。`tdd-red-4c5e8f8.log` 是后来在固定旧源码重新运行的补充回归证据，未称为初版补丁之前的 TDD；旧快照专项 13 failed。

后续确实先红后绿：`tdd-red-89217a9.log` 暴露公开 failure/details 和准备期状态问题，修复后 `tdd-green.log` 为 13 passed；`tdd-red-compat.log` 暴露旧 error 标识兼容问题，最小修复后 `tdd-green-compat.log` 为 1 passed。Spec 自审再发现派发 I/O 异常和 Worker 退出未确认两条路径，`tdd-red-spec.log` 为 2 failed；最小修复 `12b0a87` 后 `tdd-green-spec.log` 为 2 passed。最终 Spec 复核又定位 tasklist 非零退出被误判为已退出的子路径，`tdd-red-probe.log` 为 1 failed，最小一行修复 `6d09c94` 后 `tdd-green-probe.log` 为 1 passed。最终产品统一重跑 `tdd-green-final.log` 16 passed。

## 交付根与历史

原 Reviewer 以 `tmp/issue60` 为根核验旧清单：145 声明、40 存在、105 缺失，40 项 bytes/SHA 匹配。Developer 本地启动时 145 项存在且匹配；差异来自 105 个受忽略规则影响、未被传递的本地文件。两份原始结论保留，未将 Developer 本地存在当成交付完整。

当前权威交付根为 `issue60-round2-evidence.zip` 的解包根；`artifacts/delivery-manifest.json` 与同名 `-38b7` 兼容副本均相对该根。实际交付边界为 artifacts、logs、fixtures；所有声明均从当前可读取文件重新计算 SHA/bytes。两份清单本身由包外独立 SHA 索引和 ZIP SHA 覆盖，避开自引用。

历史目录真实存在并作为普通文件内容纳入新清单：history-38b7-pre-repair、history-f169-pre-repair、history-round1-4c5e8f8、history-reviewer-round2。目录内旧 manifest 是保留失败状态的历史原件；其过时 files 声明不参与当前交付审计。旧源码补充快照取自 Git，旧 ignored 日志在本轮复验后有 9 份内容更新，历史目录的 developer-original-manifest-audit.json 如实记为 136/145 匹配；当前清单始终索引归档文件的实际字节。

## 自审与清理

正常 code-review 的 Standards/Spec 分开记录于 code-review.md；最终 `4c5e8f8…6d09c94` 完整 src 差异两轴均为 0 项剩余问题。临时 Python 源码统一归档、逐项核 SHA 后删除；第一份 temporary-sources.zip 保留 189 份既有临时源码，最终复验恢复和更新的源码另存 temporary-sources-v2.zip 及独立索引。

最终旧回归曾因已归档删除的测试脚本、知识夹具 helper 未恢复而分别产生一次启动失败和额外失败；原日志保留为 legacy-missing-sources-attempt.log、legacy-missing-helper-attempt.log。核 SHA 恢复所需文件后，最终 legacy-regression.log 为 226/3/1，与固定旧源码对照一致。

所有持久化产物与清洁解包验收目录均在 D 盘，Reviewer 工作树仅按协调者授权读取精确文件并复制原始失败证据。
