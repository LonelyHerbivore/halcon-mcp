# Issue #60 第一轮历史开发报告

> 林爷，本文件保留第一轮历史结论与身份。第二轮返修的当前中文交付报告为 `issue60-round2-report.md`，实际测试源码由该报告记录；当前文件计数、清单 SHA 与提交矩阵均以该报告及旁置交付回执为准。原始第一轮报告另存于 `artifacts/history-round1-4c5e8f8/issue60-development-report.md`。

林爷，本报告对应唯一 Developer 的本地交付；GitHub、main、集成分支均未写入。

## 1. 身份与结论

- 仓库：LonelyHerbivore/halcon-mcp；父票 #57；本票 #60。
- Orca Task（本次元数据修正）：`task_514424b03a41`；当前 Dispatch：`ctx_f72b6287a64e`；Worker：`term_231ad125-01e1-464a-9d33-4d0c26aa747c`；前序证据 Task：`task_2e385be0e032`；历史 Dispatch：`ctx_f77ba1d1999e`、`ctx_d60025753c0c`、`ctx_41bce40d98fb`。
- 工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/issue60-developer-20261123`。
- 固定 base：`52cbff4f7dd48d563ad0db9f801807212b437793`；产品源码身份 `product_commit` 为 `2ed993e088cba7b5d24142cd1fddfb5f66f3742d`；测试证据生成身份 `evidence_test_commit` 为 `65ca82a94d32cfb6adb3a9eccf3eb12fced42245`；当前证据包封存身份 `evidence_package_commit` 为 `20c4951c74d06a5e2d7cb71c343a17ab62c91927`；本次返修修改 `src/halcon_mcp/runtime/controller.py`、`src/halcon_mcp/runtime/evidence.py`、`src/halcon_mcp/runtime/validation.py`。
- 历史最终产品提交：`f169754dbb09394d8d6871c07111bce0ea6b1277`；`2ed993e088cba7b5d24142cd1fddfb5f66f3742d` 是本次返修产品源码提交，`65ca82a94d32cfb6adb3a9eccf3eb12fced42245` 是测试证据生成身份，`20c4951c74d06a5e2d7cb71c343a17ab62c91927` 是证据包封存身份，三者职责分开记录。
- 本票提交链：`a263b7a`（实现）、`eaf2871`（旧错误文本兼容）、`f0a3138`（接口/歧义/语义返修）、`6c6230c`（层级范围）、`f169754`（local 原生依赖范围）、`38b7c7a`（可达作用域裁剪及测试证据）、`65ca82a`（测试证据生成）、`1963a14`（证据包封存及身份修正）。
- 本次修复产品版本的测试证据：14 项真实 HALCON 定向回归、31 项真实 MCP stdio、Knowledge 七工具、ruff/mypy/compileall 均通过；17 个验证 Worker 均记录 `recycled=true` 且 `top_pid_alive_after=false`。
- 历史 f169754 证据仍单独保留并明确标注；旧回归同环境对照的 **226 passed / 3 failed / 1 skipped** 属于历史记录，不计入 38b7 重跑结果。
- 当前结论：本次修复后的可达 Procedure 作用域、语义调用筛选与预检拒绝终态均已重新复验；`2ed993e` 是产品源码提交，`65ca82a` 是测试身份，`20c4951` 是证据包封存提交，报告、执行环境、stdio 回执、汇总和 manifest 同时披露三种身份。

## 2. 逐 AC 覆盖

| AC | 结果与证据 |
| --- | --- |
| 1 确切目标、三格式、层级、哈希、环境 | 支持 path + procedure + validation_level + expected_sha256；hdev 默认 main，库默认文件主名；目标/候选/依赖 SHA、HALCON 24.11.1.0、Runtime Python、PID/epoch 均返回。14 项测试与原始 MCP 见下。 |
| 2 同名、相对/嵌套、缺失、不可见、歧义 | 精确 A/B 库同名目标分别真实执行得 Check=101/202；嵌套=303；目录或作用域 used name 存在多文件候选时结构化 dependency_ambiguous；private 目标 procedure_not_visible；真实调用缺失来源 dependency_missing；未知来源 dependency_unresolved；无关兄弟过程不进入可达候选快照。 |
| 3 相对候选、连续版本、缓存隔离 | 公共父目录布局快照；绝对/环境 import 定点重定位；同路径合法401→无效语句→合法402，三次独立 epoch 与对应 SHA；显式执行输出401/402。 |
| 4 分层与非执行 | structure/load/body 分别披露；库 load 仅 import_statement_load_only；body 用同接口局部 wrapper + HDevProgram/load_local；validate 从未调用 execute。哨兵默认不存在，显式运行后内容 explicit-only，Check=707。execution/algorithm_accuracy 保留 UNVERIFIED。 |
| 5 原件、失败、取消、超时、恢复 | 原始/依赖哈希前后复核；真实 concurrent 变更给 stale_source 并保留外部新内容；默认验证原件不写；超时124、MCP取消130；回收独占验证进程后恢复；既有运行 Worker 的 Region 对象仍可 inspect。 |
| 6 stdio/HALCON/旧接口/错误对象回归 | 最终31项 stdio；旧 hdev、hdvp、#5200真实运行错误、对象count/area/center、失败恢复；Knowledge七工具；错误/几何匹配定向回归27通过；完整旧集合三项已有失败逐项对照。 |

## 3. 架构与接口决策

- 保持 Knowledge 只读七工具、独立可选 Runtime、Worker 协议、结果/对象/取消语义，未新增 MCP 工具或产品依赖。
- `ValidateRequest` 保留旧前三字段，新增 `validation_level="structure"|"load"|"body"`（默认body）、`expected_sha256`。
- MCP 与 CLI 同步参数；CLI 为 `runtime validate PATH --procedure NAME --validation-level body --expected-sha256 HASH --json`。
- 新模块 `runtime/validation.py` 复用 `readers/source.py`：源模型、可见性、接口、保护/未知语义、SHA；创建稳定快照和仅解析用 driver。
- 快照保留公共父目录下相对布局；跨盘采用分盘前缀。Windows长路径曾暴露完整绝对镜像过长，已改共同父目录前缀并真实复验。
- 输入/输出接口使用同接口局部 wrapper，输入变量由接口原生声明；通过加载 wrapper 触发目标正文解析。无输入赋值执行、无算法调用执行；支持四类参数及向量接口。
- 每次 HALCON 验证使用独立 `RuntimeController`/新 Worker，finally close；持有对象的运行 Worker 保持原 PID/epoch。
- 目标 source/candidate、依赖 source/candidate SHA 均记录；driver SHA 单独校验；Worker加载前后核候选，父进程准备后及验证后核原件/依赖及目录清单。
- 依赖清单按目标及静态可识别调用的可达 Procedure 生成，`dependency_inventory_scope=target_and_reachable_procedure_imports`；无关兄弟过程裁剪出候选快照，同时保留未选择过程的 import 声明为 `UNVERIFIED` 证据。真正绑定证据采用目标 native used names；多候选通过结构化失败退出，保留 candidate_sources。
- `.hdev` 指定本地过程以程序文件加载再 `load_local`，used names 来自所选过程；整程序加载约束仍披露。
- #59 edit/create 的 `.hdpl` 提交检查保持 import-statement-load/body_verified=false；本票能力只在明确 validate 请求接入。
- 本票保护只识别并披露，未生成密码、未运行 protect/unprotect；#61跨文件多行映射保留后续，location_source 标 resolved=false/cross_file_mapping_deferred。
- 边界：每文件8MiB、快照32MiB/128文件、1024过程、256 imports、目录4096项；受现有60s默认/600s上限及整树取消回收约束。

## 4. 证据入口

以下路径均相对本报告目录：

- `artifacts/final-evidence-summary.json`：`product_commit=2ed993e`、`evidence_test_commit=65ca82a`、`evidence_package_commit=20c4951`，31 项逐次控制值、target/dependencies、coverage、HALCON环境、17 个验证 Worker 回收及失败均保持原样。
- `artifacts/mcp-requests.json`、`artifacts/mcp-stdout.jsonl`、`artifacts/stdio-receipts.json`：本次 `2ed993e` 修复版本的原始 MCP 请求/响应/解包回执；`artifacts/stdio-summary.json` 为同批 31 项压缩汇总，旧 38b7 原始副本位于 `artifacts/history-38b7-pre-repair/`。
- `artifacts/execution-environment.json`、`artifacts/execution-environment-38b7.json`：分别披露 `product_commit=2ed993e`、`evidence_test_commit=65ca82a`、`evidence_package_commit=20c4951`、实际 cwd/PYTHONPATH/环境、本树导入模块与 SHA、统一 `product_files/source_files/source_sha256`、fixture 逐文件 SHA。
- `runs/stdio/<run_id>/job.json`、`worker-result.json`、`run.json` 与 `sources/`：逐次真实作业及候选，run_id由汇总索引定位。
- `logs/stdio.stderr` 与 `work/*.stderr.log`：本次 MCP 连接清理、原生 Worker stderr；`logs/stdio-final-repair.log`、`logs/evidence-final-summary-repair.log`、`logs/environment-final-repair.log`、`logs/pytest-final-repair.log` 为本次修复回执，旧 38b7 日志继续保留。
- `logs/scope-candidate-38b7.log` 与 `logs/scope-candidate-f169.log`：同环境可达作用域差异证据，38b7 通过，f169 历史实现按预期暴露未裁剪兄弟过程。
- `artifacts/delivery-manifest.json`、`artifacts/delivery-manifest-38b7.json`：证据文件的 SHA、字节数，以及 `product_commit=2ed993e`、`evidence_test_commit=65ca82a`、`evidence_package_commit=20c4951`、历史 f169 标识。
- `fixtures/public/`：全部自制无客户数据的库与显式运行 driver，保留原样供独立复验。

## 5. 技术切片、TDD与最终真实数值

- 本机知识 MCP 官方来源：HALCON 24.11.1.0，`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/import.html`。官方说明 import 为声明、相对声明所在文件、过程内/声明位置作用域、缺失路径仍有效、目录非递归；已据此使用原生加载判定调用而非字符串匹配。
- API依据：官方绑定 `D:/Halcon MCP/.venv-runtime/Lib/site-packages/halcon/hdevengine.py` 的 HDevProgram/load_local/get_used_procedure_names；本机 `include/hdevengine/HDevEngineCpp.h` 和 programmers_guide相关页仅只读。
- `logs/native-probe-1.json`：直接对库调用load_local返回真实HDevEngine #4；首轮 procedure_path 早于样本创建导致外部发现失败，原始失败保留。
- `logs/native-probe-2.json`：修正初始化顺序后，HDevProgram加载精确import+调用语句的driver，有效库成功，Bad库正文报 #4/unresolved procedure call；全程无execute。随后用原生 `<library/>` 自制库在公开入口与真实stdio复证。

| TDD循环 | 实际红灯 | 绿灯/修复 |
| --- | --- | --- |
| 精确库正文 | `tdd-red-1.log`：hdpl被旧入口拒绝，exit1 | `tdd-green-1.log`：新目标/分层/独占Worker/零执行哨兵 |
| 相对嵌套 | `tdd-red-2.log`：随机单文件副本丢相对依赖 | `tdd-green-2.log`：嵌套布局与目标/依赖SHA |
| 层级/版本 | `tdd-red-3.log`：公开入口缺新增参数 | `tdd-green-3.log`：load/body、合法/错/合法、expected SHA |
| 旧格式失败 | `tdd-red-4.log`：原生错误兼容字段缺失 | `tdd-green-4.log`：真实#4保留 |
| 旧hdvp接口 | `tdd-red-5.log`：input/output_control_params缺失 | `tdd-green-6.log`：8项通过，含长路径/并发修复 |
| 输入/歧义/语义 | `parameter-red.log`、`review-red.log` | `wrapper-green.log`、`review-green.log` |
| 无关缺失import | `scope-red.log` | `scope-green.log` |
| 覆盖范围 | `layer-red.log` | `layer-green.log` |

最终证据命令均从本工作树执行，先 `source tmp/issue60/task-env.sh`，测试Python固定 `D:/Halcon MCP/.venv/Scripts/python.exe`，Runtime固定 `D:/Halcon MCP/.venv-runtime/Scripts/python.exe`。

```sh
python -m pytest tmp/issue60/test_issue60.py tmp/issue60/test_extended.py tmp/issue60/test_review_findings.py --basetemp tmp/issue60/temp/pytest-final-repair -q
python tmp/issue60/acceptance_stdio.py
python tmp/issue60/check_knowledge.py
python -m ruff check src/halcon_mcp
python -m mypy src/halcon_mcp
python -m compileall -q src/halcon_mcp
```

这里的 `python` 均代表上述显式测试解释器；本次临时脚本从 `artifacts/temporary-test-sources.zip` 恢复，验证后删除，归档清单与 SHA 保持不变。

- `logs/pytest-final-repair.log`：本次返修定向真实 HALCON 24.11 回归 **14 passed，48.78s，exit0**。
- `logs/stdio-final-repair.log`：本次真实 MCP stdio **31 cases passed，exit0**；覆盖控制输出401/402、A101/B202/A101、nested303、sentinel707、恢复1；旧 `logs/pytest-final-38b7.log` 与 `logs/stdio-final-38b7.log` 为返修前证据。
- `logs/evidence-final-summary-repair.log`：`mcp-stdout.jsonl` 有31条非空 JSON-RPC 2.0 响应记录（含 initialize、tools/list 和29条工具响应）；请求清单有34条记录，其中30条工具调用，取消的请求 ID 27 没有直接响应。17个验证 Worker 均 `recycled=true`、`top_pid_alive_after=false`，汇总 `worker_recycle_verified=true`；旧 `logs/evidence-final-summary-38b7.log` 保留返修前边界。
- 协议计数口径已写入 `artifacts/final-evidence-summary.json`、`artifacts/stdio-summary.json`：31项 `stdio-receipts` 是验收回执数，包含请求27的 durable cancellation 记录；31条 stdout 记录是原始响应数，两者保持可复验区分。
- HALCON真实版本为 **24.11.1.0**；回执内有Python版本/解释器、HALCONROOT环境、worker_epoch、initial_available/loaded清单。
- 超时 `exit_status=124`、MCP取消 `exit_status=130`、失败后恢复与对象 inspect 均在本次31项 stdio 回执中复验；运行 Worker 与验证 Worker PID隔离。
- `logs/knowledge-final-38b7.log`：七工具清单正确、exit0、`halcon_imported=false`；原stdout在 `artifacts/knowledge-stdout.jsonl`。
- `logs/static-check-38b7.log`：ruff 全源码通过、mypy **57 source files** 无类型问题、compileall 通过。
- `logs/scope-candidate-38b7.log`：可达作用域裁剪定向测试 **1 passed，exit0**；`logs/scope-candidate-f169.log`：同测试在历史 f169 **1 failed，exit1**，证明本次返修差异。
- `logs/pytest-final-f169754.log`、`logs/stdio-final-f169754.log`、`logs/compare-final-f169754.log`：仅作历史 f169 证据，未改写为38b7结果。

## 6. 历史回归与 38b7 同环境对照

只读复制共享测试到 `compare-suite/tests/`，固定base源码由 `git archive 52cbff4... src` 提取至本树 `compare-base/src/`。
自制 conftest 仅固定临时根及测试模块 PROJECT_ROOT，测试断言原样保留；通过ISSUE60_COMPARE_SRC选择base或本树src，子进程沿同PYTHONPATH。未在共享根运行后续测试。

相同测试集合：test_runtime_contract.py、test_runtime_controller.py、test_runtime_tools.py、test_runtime_worker.py；均使用本树副本、同测试Python、同环境脚本，仅源码根和独占basetemp标签不同。

| 版本 | 日志 | 结果 |
| --- | --- | --- |
| base52cbff4 | `logs/compare-base.log` | 历史固定基线：226 passed / 3 failed / 1 skipped，24.21s，exit1 |
| f169754 | `logs/compare-final-f169754.log` | 历史产品证据：226 passed / 3 failed / 1 skipped，24.08s，exit1 |
| 2ed993e | `logs/pytest-final-repair.log` | 本次返修定向真实 HALCON：14 passed，48.78s，exit0 |
| 38b7c7a（历史） | `logs/pytest-final-38b7.log` | 旧 38b7 产品证据：14 passed，68.51s，exit0，保留作返修前边界 |
| f169754 → 38b7c7a | `logs/scope-candidate-f169.log` / `logs/scope-candidate-38b7.log` | 历史同环境裁剪回归：f169 1 failed，38b7 1 passed |

三项相同失败：
1. `test_parse_error_location_handles_both_message_shapes` 旧断言期望procedure=None；base及最终实际为main。
2. `test_runtime_server_lists_exactly_expected_tools` 旧RUNTIME_TOOLS清单缺read/edit工具。
3. `test_runtime_stdio_stdout_contains_only_protocol` JSON协议均已解析，失败点仍是上述旧工具清单。

skip为`test_dev_impl_rejects_incomplete_recorder`，测试Python缺halcon绑定；在同隔离环境加入官方Runtime site-packages后，base/最终各1 passed（compare-base-binding.log/compare-final-binding.log）。最终实际HALCON/取消/对象证据另由31项stdio提供。

`regression-2.log`另有27 passed的错误分类/定位和几何匹配定向测试，包含same-count split/missed、merged、shifted几何误判防护。#59的300项证据使用了前票专项归档集合；本次集合为旧M9四模块230项，测试准备/断言版本各异，未将两者统计混同。

## 7. 误用共享测试环境的偏差记录（排除通过证据）

有两次扩展回归错误地以 `D:/Halcon MCP/tests/...` 绝对路径运行；加载了共享conftest。此偏差已正式报告协调者；共享目录维持现场，未自行清理或回滚。

- 当时cwd一直为本任务工作树，测试Python仍为指定 `.venv/Scripts/python.exe`；首轮命令用本树`PYTHONPATH`执行四个共享绝对测试文件，原命令/回执见会话工具记录，原日志为`pytest-runtime-final2.log`。
- 原始结果 **225 passed / 4 failed / 1 skipped**；新增后缀提示改写造成1项本票回归，已改回“只接受”，`pytest-suffix-final.log`定向绿灯，最终同环境集合恢复为226 passed/3既有failed/1skip。
- 四文件命令实际为 `python -m pytest 'D:/Halcon MCP/tests/test_runtime_contract.py' '.../test_runtime_controller.py' '.../test_runtime_tools.py' '.../test_runtime_worker.py' --basetemp tmp/issue60/temp/pytest-regression-final2 -q`。
- 真实HALCON旧模块误用命令为设置 `PYTHONPATH="$PWD/src;D:/Halcon MCP/.venv-runtime/Lib/site-packages"` 后运行共享绝对`test_runtime_halcon.py`。Git Bash到Windows环境路径转换与共享测试根导致实际加载共享`D:/Halcon MCP/src/halcon_mcp/runtime/controller.py`，并读取不存在的`D:/Halcon MCP/halcon test/detect_coins.hdev`。该轮的通过/失败均排除本票证据，日志`pytest-halcon-final2.log`保留。
- 共享conftest路径：`D:/Halcon MCP/tests/conftest.py`，其pytest_configure覆盖显式basetemp及TEMP/PYTHONPYCACHEPREFIX。
- 日志已知共享写入根：`D:/Halcon MCP/.cache/pytest-basetemp/run-21876-e3368496`、`.../run-31096-ce77086c`；对应conftest session临时根为`D:/Halcon MCP/tmp/pytest/session-21876-e3368496`、`.../session-31096-ce77086c`；Python缓存配置为`D:/Halcon MCP/.cache/pycache`。退出时共享conftest有自身atexit清理行为；开发者未另行扫描/删除共享目录。
- 两个更早的本树`tests/...`命令因文件缺失exit4/no tests ran，日志`pytest-runtime-final.log`/`pytest-halcon-final.log`保留。
- 后续全部使用本树测试副本、自制隔离conftest、本树源码与task-env，实际源码身份见execution-environment.json，最终同环境对照已替代误用结果。

## 8. 双轴 code-review 与返修

已调用正常 `code-review`，固定base完整diff；两个原生子代理独立审查Standards/Spec，未调用被拒绝的implement-spec，也未换入口复刻其受限流程。

### Standards

初审发现：多候选绑定仍PASS、跨文件来源未明确、未知语义覆盖过强、仓库未见新增测试；smell为validation模块职责集中和字段重复。

- 多候选改dependency_ambiguous/FAIL；未知行为语义body返回UNSUPPORTED；structure如含warnings或非UTF8返回UNVERIFIED并保留xml_parsed/编码/警告。
- 跨文件位置明确resolved=false/cross_file_mapping_deferred；#61按用户范围留后续。
- 测试按用户明确授权采用临时源文件，实际运行后归档+逐项SHA核验再删除；该要求优先于建议测试入Git。
- 第二次复核指出未使用缺失import总体层级及structure层披露问题，已逐条红绿修复（layer-red/green）。
- 最终Standards结论：6c6230c两个返修hunk无剩余阻碍；后续f169754仅选中过程native used及范围披露，已自审与真实测试。职责集中smell保留为维护建议，未为本票额外拆分架构。

### Spec

初审发现：输入参数driver实参未声明、同名绑定未证实仍PASS、无关过程依赖误拒绝、跨文件位置。已用同接口局部wrapper修复输入与向量；歧义明确失败；无关缺失声明保持UNVERIFIED并原生验证Good成功；本地过程get_used改为目标原生结果。

最终Spec复核：完整52cbff4...f169754未见新的虚假PASS；本次 `2ed993e` 返修在既有可达过程裁剪快照基础上修正语义调用筛选与预检拒绝回收，并由真实 HALCON 24.11 复验注释、无注释、真实调用、动态边界、嵌套库、无关缺失 import、歧义绑定与非执行行为。当前测试证据逐项指向本次产品源码 SHA，`65ca82a` 负责证据生成，`20c4951` 负责证据包封存。

## 9. 限制与留后续

- 可达范围依赖静态可识别的 Procedure 调用名；动态构造、别名或无法静态识别的调用仍依赖 HALCON 原生 used-name 证据，无法唯一绑定时保留 `UNVERIFIED`/结构化失败。
- 原生API只给used名称，存在多文件候选时返回歧义；未以搜索顺序假装文件绑定。
- 保护、未知行为、未知import表达式、非UTF8加载均准确披露限制。structure可读取更广编码的XML，但相应HALCON验证能力保留UNVERIFIED。
- `.hdev`加载仍涉及整程序原生加载约束；目标库load层仍只有import声明证据，body层才解析目标wrapper。
- 执行只经显式run_hdevelop；算法精度没有独立Golden，本票UNVERIFIED。
- #61多行跨文件错误映射、#62保护转换编辑闭环、#63全链路未启动。
- 未构建安装包、未推送、未合main、未关票；共享Runtime停用，未修改其配置/产物，HALCON安装仅只读。

## 9.1 Reviewer 返修闭环

- **P1-1**：`_called_names` 只扫描 `SourceLine.kind == "statement"`；`logs/reviewer-red-24.11-comment-protected.log` 保留旧逻辑扫描注释 `Foo()` 后得到 `protected_source` 的红灯，`logs/reviewer-green-24.11-comment-protected.log` 保留 HALCON 24.11.1.0 的注释/无注释/真实调用/动态边界复验。注释和无注释路径均由 HALCON 24.11 真实加载，真实调用继续在预检阶段拒绝受保护来源，原生 used-name 绑定仍保留。
- **P2-1**：预检 `ContractError` 先写入含原始 `kind/message/details/run_id/run_dir` 的 `run.json`，再把 `owner.json` 置为 `state=rejected`；清理侧返回 `("cleanable", "owner_rejected")`。受保护、路径/来源拒绝与歧义/动态边界均覆盖，成功、取消、超时、Worker 回收由 14 项 HALCON 定向回归和 31 项 stdio 回执复验。
- **证据边界**：旧 38b7 原始证据已复制到 `artifacts/history-38b7-pre-repair/`；历史 f169 证据保持原路径和 SHA，均不冒充本次修复结果。

## 10. 清理与交付状态

- 临时Python源码归档：`artifacts/temporary-test-sources.zip`，276个显式相对路径项；SHA256=`bdb614edaa796b561da2074952c5420f196e5fc631f3ce6ab72ccd8500da7363`。
- `artifacts/test-source-manifest.json`逐项记录path/bytes/SHA；历史276项归档已核zip条目集合、安全相对路径和每项字节/SHA。归档包含自制验收、stdio客户端、复制旧测试、固定base代码及自制假Worker，原始测试断言可独立恢复。
- 本次恢复8个临时Python验收源码，验收后均已删除；`tmp/issue60/**/*.py` 最终无结果。自制HDevelop样本/driver、所有原MCP、运行快照、manifest与失败日志继续保留。
- 旧 38b7 产品源码与 README 保持历史提交内容；本次仅修改三处返修产品代码与 D 盘证据文件，未改动无关产品代码。
- 本次最终身份为：产品提交 `2ed993e088cba7b5d24142cd1fddfb5f66f3742d`，测试证据生成提交 `65ca82a94d32cfb6adb3a9eccf3eb12fced42245`，证据包封存提交 `20c4951c74d06a5e2d7cb71c343a17ab62c91927`；三者未向远端或 main 写入。
- 历史 f169 证据与旧 38b7 产品证据分别保留；本次修复证据、临时源码归档、清理边界和最终证据文件路径均已更新。
- `implement-spec`的既有disable-model-invocation/自动审批拒绝持续保留；本任务只做授权普通开发、TDD与正常code-review。





- 元数据文件实际 SHA：`final-evidence-summary.json`=`c6ffdd4c97f3419e4f7e6b28195093062fcb51810643b734418d71525e551928`；`stdio-summary.json`=`b464eea499bf350f18c33bb9ac7e9a16323769d067835bbb1574d4e099d8c99e`；`execution-environment.json`=`a90e99e07fe33dc680eb38f11798f93c2ee3b80dd376e562b4e49da76554c3e2`；`delivery-manifest.json`=`81e48705357031f2d2725b3e112a040cb17149420e906ee9888c0d6a30648010`。
