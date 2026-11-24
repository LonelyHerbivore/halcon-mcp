# Issue #60 R1–R4 返修交付

林爷，本轮仅修改 Reviewer 的 R1–R4，产品集中在三个 Runtime 文件，新增 29 行、删除 22 行。原 29 / 14 / 16 / 31 集合、Reviewer 七项与本轮补充通过，旧 Runtime 当前与固定基线的三项失败按原义保留。Spec 初审发现的 R4 元数据失败路径追加真实红灯后完成返修，补充集合增至 17 项，最终双轴复核均为 0 项问题。

## 身份与范围

- Task / Dispatch：`task_0282816f5abe` / `ctx_e1a8d1f171bc`。
- 起点 HEAD：`4f19eed4d365724c7b7d7622aff6866f86db10df`，首次核验工作树干净。
- 前轮产品：`86d26a4ddff0429e635edf19e386b558900907fe`；本轮初次候选：`fecd0485cc05eb7965921fc55b7b520fcbb6380f`；最终固定产品：`1056270205da63389d9a52bf47ad8369502b45c6`。
- 完整 #60 基线：`52cbff4f7dd48d563ad0db9f801807212b437793`；旧 Runtime 对照：`4c5e8f8dd8380e71777c8954e9b637e8a17c975e`。
- 工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/issue60-developer-repair-20261124`；本轮专属根：`D:/Halcon MCP/tmp/issue60-r1-r4-repair-20261124`，首次以 `exist_ok=False` 创建。
- 已阅读 README、GLOSSARY、源码与现有测试风格；先委派只读架构定位，再沿公开 tools → Controller → candidate → Worker → run/owner/实验归属链修复。
- Reviewer 目录只读；复制的 reproduction / execution 归档 SHA 分别核对为 `772e775580c27b065cca297830fb82a775a4b412e47e39b5eb898ebb7f65fa27` / `38f4c222d865397f8fc0877816826ba66603c08a4e38005d1b45c0a55ebd14b0`。

## 修复与先红后绿

| 项目 | 红灯与根因 | 最小修复及绿灯证据 |
|---|---|---|
| R1 路径 | 原入口七项中的 API / stdio 引号路径失败；另用 201 项接口触发真实 HDevelopWriteError，API 抛异常、stdio 通用错误 | driver 和重定位 import 统一采用 HALCON 实测支持的双引号路径；生成器错误转 candidate_generation_failed，复用既有 run_id/run_dir/failure/run.json/rejected owner 收尾。公开 API、真实 stdio、Unicode/空格/&/单引号及绝对依赖快照通过 |
| R2 退出本地化 | 注入中文 exit0/非空 stdout/空 stderr，真实 Worker 已退出仍误报保护 | 保留查询错误与空输出的未知状态，结合原生进程同步证据判断退出；中文和英文退出均允许终态 |
| R3 错误通道 | 英文无匹配 stdout + Access denied stderr，延后 close 后真实 Worker 存活却 recycled=true | stderr 错误先保留未知；stdout 存活行与原生 dead 冲突也保持未知。存活、未知、冲突时真实 cleanup 删除 0，已确认退出可删除 1 |
| R4 证据分层 | 实际子进程加载前 stale/version 拒绝与加载后 stale 共三项失败，native load 事件明确区分 | target_loading / program_loaded 只随实际阶段变化；program/load_local 目标完成后先结算 coverage，再查询元数据。加载前 UNVERIFIED，真实加载失败 FAIL，下游拒绝保留 PASS 与原 failure，stale 时 snapshot_verified=false。七项动态用例通过 |

原生 import 比较实测：反斜杠转义、重复单引号均导致 unresolved procedure call；双引号与环境变量形式成功。产品选择双引号，两个候选生成点保持一致。官方依据为 HALCON `24.11.1.0`、`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/import.html`；真实实验及失败原文保存在 `import-quoting/`。

R4 使用独立测试模块包裹真实 Worker 的 serve/execute_job，记录 `_load_program` 开始/成功事件，注入候选变化、版本门禁响应及加载后的元数据读取错误。HALCON 加载始终真实执行；初版加载失败夹具返回 unknown 后改为真实语法错误 `Value := )`，校正前日志保留，确认红灯为 3 failed / 3 passed，首修后为 6 passed。Spec 再发现元数据查询失败仍覆盖加载证据，新增实际 Worker 故障注入得到 1 failed；1056270 将所有 program/load_local 分支的加载结算前移，最终七阶段用例及全部 17 项补充通过。该 API 异常属于故障注入，其自然发生场景保持未验证。

## 固定源码最终验收

实际运行 Python `3.12.10`，测试解释器 `D:/Halcon MCP/.venv/Scripts/python.exe`，Runtime 解释器 `D:/Halcon MCP/.venv-runtime/Scripts/python.exe`；mvtec-halcon `24111.0.0`，绑定原生版本 `24.11.1`，Worker 回执 `24.11.1.0`。HALCON 安装只读；共享 Runtime MCP 保持停用。

| 集合 | 真实结果 | 耗时 / 退出码 |
|---|---|---|
| Reviewer 原集合与补充 | 29 passed | 46.30s / 0 |
| HALCON 定向 | 14 passed | 36.33s / 0 |
| 生命周期 | 16 passed | 17.71s / 0 |
| MCP stdio | 31 cases, passed=true | 35.75s / 0 |
| Reviewer 新增七项 | 7 passed；修复前为 3 passed / 4 failed | 13.31s / 0 |
| 本轮补充 | 17 passed | 27.04s / 0 |
| 旧 Runtime 当前 | 226 passed / 3 failed / 1 skipped | 18.59s / 1 |
| 固定旧基线 | 226 passed / 3 failed / 1 skipped | 19.35s / 1 |
| Knowledge | 32 passed | 4.67s / 0 |
| 七工具与真实纯协议 | 1 passed，halcon_imported=false | 1.53s / 0 |
| Ruff / Mypy / 编译 / 完整 #60 diff 空白 | 全通过；57 个 Python 文件 | 全部 0 |

三项旧失败两侧名称、断言一致：`test_parse_error_location_handles_both_message_shapes` 的旧断言期望 procedure=None，实际为 main；`test_runtime_server_lists_exactly_expected_tools`、`test_runtime_stdio_stdout_contains_only_protocol` 的旧工具清单遗漏 read/edit。skip 来自主测试解释器直接导入 halcon；独立 Runtime 的真实 HALCON 集合已执行。Knowledge 七工具与 stdout 纯协议另有通过探针。

## 正常双轴评审

完整最终比较为 `git diff 4f19eed4d365724c7b7d7622aff6866f86db10df...1056270205da63389d9a52bf47ad8369502b45c6`，包含 fecd048、1056270 两个提交和三个文件全部 hunk。Standards / Spec 独立并行审查，Spec 初审的元数据阶段问题经过动态红灯返修；最终 Standards 为 0 项违规 / 0 项 smell，Spec 为 0 项遗漏 / 0 项扩展 / 0 项实现错误。完整分轴报告见 `code-review.md`，原始缺陷和返修过程保留。

## 归档恢复与命令

最终自包含 `repair-reproduction.zip` 共 11 成员，包含 107 项必要历史输入的 inputs.zip；源码归档 `product-source-1056270.zip` 有 60 个文件成员，逐项与最终树字节一致，其中 Python 源码 57 项。最终入口从新建 `fresh-restored-entry-final/` 恢复后实际运行：

```bash
PYTHONIOENCODING=utf-8 PYTHONDONTWRITEBYTECODE=1 \
  'D:/Halcon MCP/.venv/Scripts/python.exe' \
  'D:/Halcon MCP/tmp/issue60-r1-r4-repair-20261124/fresh-restored-entry-final/reproduce.py' \
  --source-root 'D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/issue60-developer-repair-20261124' \
  --artifact-root 'D:/Halcon MCP/tmp/issue60-r1-r4-repair-20261124/final-after-review'
```

该完整入口真实退出 **0**；57 项源码前后 SHA 一致，所有期望退出码匹配。main 可采用同一入口更换 `--source-root` 和新的 `--evidence-root`；别名 `--artifact-root` 已实际使用。完整命令、cwd、环境、真实退出码、耗时及日志 SHA 位于执行归档 `final-after-review/commands.json`。cwd/PYTHONPATH 指向所选树；TEMP/TMP/TMPDIR、配置、profile 与缓存均设置在本轮自有 D 盘根。

原 Reviewer 完整红灯保存在 `red-reviewer/`，生成异常红灯在 `red-preparation/`，R4 确认红灯在 `red-worker-stages-confirmed/`，评审补充红灯在 `red-metadata-stage/`。fecd048 首次全绿的归档及准备清理清单另存 `*-fecd048.*`、`*-pre-review.*`，未执行其旧清理计划。校正前的试验失败及原始 Reviewer 容器继续保留。

## Worker 退出与临时源码清理

最终 Win32 审计覆盖 **732 个已记录 Worker 身份、466 个 PID**，`all_recorded_workers_exited=true`，观测时间 `2026-11-24T10:59:38.525558+00:00`。按 PID / epoch / run_id / native 与 Controller 身份保留来源；使用带完整 ctypes 签名的 OpenProcess、WaitForSingleObject(0)、GetProcessTimes、QueryFullProcessImageNameW。已退出采用正向同步/不存在证据；PID 被复用时保留晚于原运行的创建时间或不同当前映像。拒绝访问的中间 unknown 回执仍在，进一步查得 svchost.exe 等当前映像后才确认原 Python Worker 已退出；无无关进程终止操作。详见 `worker-exit-audit.json`。

最终精确创建/恢复清单共 **571 个临时普通 .py**。先执行 `cleanup_sources.py --prepare`，对每项验证普通文件、硬链接数1、父链无目录别名、实际路径受根约束，并归档回读核 bytes/SHA；完整执行证据也逐成员核验后，再执行同一脚本 `--delete`。实际删除 **571**，独立复查剩余普通 .py **0**，目录删除 **0**，**967 个目录别名全部保留**。清理计划、源备份和回执分别为 `temporary-source-cleanup-plan.json`、`temporary-python-sources.zip`、`temporary-source-cleanup-receipt.json`；本次删除成功。源备份 SHA 为 `ea64fa6b5736031eb9728718329d55bc8353635b4eb3f8aab2eede04e9ecfb84`。

## 证据身份与剩余未验证项

- 最终复验入口 SHA：`94e863ec4d369470a93668f5bd25391912d28080306c42f733f4a8f2e971f572`。
- 最终执行证据：`execution-evidence.zip`，15,796 成员，SHA `ead78716f15653e27b4490b681b2fbff3cbdf041b83dce810174ad4030214238`；逐成员 bytes/SHA 见 `execution-member-manifest.json`。
- 产品、测试输入、执行证据和清理身份分开记录；`artifact-identities.json` / `delivery-manifest.json` 给出交付字节身份。报告固定产品 SHA，最终证据提交 SHA 由 Git 与正式 worker_done 给出，避免自引用。
- R2 属本地化响应注入，系统语言切换尚未验证；R3 的 stdout/stderr 组合及 R4 元数据异常为明确故障注入，自然发生场景尚未验证。
- 默认 validate 保持零执行，显式 run 的执行/对象观察按真实结果披露；本票无图像 Golden，algorithm_accuracy 始终 **UNVERIFIED**。
- main、根用户工作区、Reviewer 目录与 HALCON 安装均维持原状；未 stash/clean、未推送/GitHub 写入/发布，未读取或导出会话记录，原 implement-spec 拒绝未重试。既有 F2/F3/F4 与原对象契约由完整回归复核，历史失败、审批拒绝及前轮清理证据继续保留。

产品修复、正常双轴评审、最终真实验收、自包含入口恢复及本轮临时源码清理均已完成。
