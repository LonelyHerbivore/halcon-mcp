# Issue #60 N1/N2/S1 普通返修报告

林爷，本轮结论为 **repair_passed / outcome succeeded**。N1/N2 与动态确认的 S1 已完成最小修复，最终产品 `af7a5a529cb9880487896bed55bd11721178cdfa` 通过全新目录完整及最小入口的真实复验；双轴、退出审计和临时源码清理已结算。主分支集成及后续独立 Reviewer 由主协调者继续处理。

## 身份与范围

- Task：`task_4d9d866117d2`；Dispatch：`ctx_b8e34d19076d`。
- 固定起点：`2a1b90622ac251c7c619465302c12491a3a232bc`；起点干净。
- 完整 #60 基线：`52cbff4f7dd48d563ad0db9f801807212b437793`。
- 旧 Runtime：`4c5e8f8dd8380e71777c8954e9b637e8a17c975e`。
- 当前产品检查点：`af7a5a529cb9880487896bed55bd11721178cdfa`；前序产品提交 `a90d2ecc75c1e058fe74b84f0d1c5be34941ccfd`、`c9926d11802b7434fde6db3dae648028d6bd492a`。
- 唯一产品修改者为本 Worker；main、根用户工作区、Reviewer 工作树、HALCON 安装保持只读；无推送或 GitHub 写入。
- 任务根：`D:/Halcon MCP/tmp/issue60-n1-n2-repair-20261124`，创建前确认不存在。
- 普通 TDD 与普通 code-review；原 implement-spec 拒绝保持有效。已读根 AGENTS、编排规范、README、GLOSSARY、decisions、Runtime 接口及权威 Issue #60/#57。
- 测试 Python `.venv`，真实 Runtime Python `.venv-runtime`，HALCON 24.11.1.0；共享 Runtime MCP 停用，真实执行经 D 盘配置的 stdio/Worker。

## 当前已确认与已修复

- N1：本机知识 MCP 完整 import 帮助确认所在过程、声明以下生效及后声明覆盖；真实红灯 AB/BA 显式 run=22/11、validate 均失败。现按调用行维护作用域，候选闭包与 Worker 绑定使用同一来源证据；保留真歧义结构化失败、原生 used names 与目标/依赖 SHA。
- N2：真实 writer 正常退出后，原版仍活的顶 Worker/引擎被 cleanup 删除证据；原始与 owner 更新失败组合均已重现红灯。现派发及最终持久化前登记 Worker，更新失败保持 pending 未知保护；已登记 Worker 明确退出后可清理。
- S1：公开 CLI 动态确认混合删除/保护跳过返回 ok=false 却退出0、缺 error.kind 且打印完成；现 JSON/文本均退出1，error.kind=cleanup_partial。
- 退出探测异常：真实 validate 红灯后，现保留 run_id/run_dir/failure 与 active owner，探测结果按未知处理。
- 两项历史行序用例的必要契约修正有原/新源码 SHA 与官方/原生对照；其余旧断言保持原义。

## 六项 AC 与最终固定验收

AC1–AC6 均为 **PASS**：文件/Procedure/层级及版本身份、词法作用域与同名来源、候选相对路径与缓存隔离、真实阶段披露、保原件/恢复/保守清理、真实 stdio/HALCON 和兼容回归均有最终实证。

| 最终集合 | 真实结果 | 退出码 |
| --- | --- | --- |
| 原 Reviewer/followup | 29 passed | 0 |
| HALCON 定向 | 14 passed（含两项有依据的契约修正） | 0 |
| 生命周期 | 16 passed | 0 |
| stdio | 31 cases / passed=true | 0 |
| Reviewer7 / R1–R4补充 | 7 passed / 17 passed | 0 / 0 |
| N1/N2/S1及审查反例 | 新增29 passed，其中load_local6 | 0 |
| 旧 Runtime 当前 / 固定4c5e8f8 | 各226 passed / 3 failed / 1 skipped | 1 / 1 |
| Knowledge / 协议 | 32 passed / 1 passed，未导入halcon | 0 / 0 |
| Ruff / Mypy / 57源码编译 / 完整diff | 全通过 | 各0 |
| 全新完整 / 另一全新最小入口 | 均实跑通过，源码前后SHA一致 | 0 / 0 |

N2最终实证：writer PID38220真实exit0；顶Worker38212、引擎36712在plan/execute_cleanup前后均原生Wait=258、创建时间不变，删除0；run_id=`run_20261124T141954311856_a9141177`、epoch=`8139219de118487c808feee8ab2088e2`。finally关闭自有复制stdin后顶层Wait=0、引擎不存在87；明确退出后cleanup删除1。owner更新失败组合writer5536 exit0，顶34880/引擎20032同样前后存活、删除0，最后均退出；其待登记身份继续保守保护。

## 已完成执行与原始证据

- `red-n1`：2 failed，真实 exit1；`green-n1`：2 passed，exit0。
- `red-n2`：1 failed，exit1；`red-n2-owner`：2 failed，exit1；`green-n2`：2 passed，exit0。
- `red-extra`：3 failed，exit1；`green-extra`：3 passed，exit0。
- 扩展作用域原版：10 failed/3 passed；初次修复版：2 failed/11 passed；指定目标及真歧义定向修正已通过。所有失败轮保留。
- 首次完整继承：29、16生命周期、31stdio、Reviewer7、R1-R4补充17、Knowledge32/协议1、Ruff/Mypy/编译/diff均通过。
- 首次 HALCON 定向：11 passed/3 failed；两项为旧行序歧义契约，第三项未选中声明覆盖状态已恢复原契约，待最终完整复验。
- 旧 Runtime 当前/固定对照两侧各 226 passed/3 failed/1 skipped，真实 exit1；三项旧失败未修改。
- 原始命令/真实退出码/源码 SHA：任务根 `logs/*/command.json`；原始协议、run/owner、PID/epoch/run_id：各执行根 artifacts/temp 中。
- 第一轮全新目录完整入口真实 exit1：原生 used names 重复项造成绑定重复已修复；过深目录使普通 inspect 与 fakeworker 写结果触发 Windows 路径长度限制，全部原始失败保留，该范围外问题未改产品。
- 最终短路径完整入口 `full2 → f2`、另一全新最小入口 `min2 → m2` 均已真实exit0；完整显式 `--source-root`，最小省略该参数验证默认当前工作树。恢复清单 `artifacts/final-fresh-extraction-v2.json`，命令 `logs/final-full-v2/command.json` 与 `logs/final-minimal-v2/command.json`。
- 完整自包含包SHA：`2939cd11f28ee67d9dc298bbeb76184127d911360b98891770e42e27dce7b10b`；最小包SHA：`6faa2a4a840c2a0aa39c299789aef08cc872f8a930947c0527c408ddb1c9bf53`。两包入口均要求全新D盘evidence-root，建议使用短根；使用方式见 `REPRODUCE.md`。
- Reviewer历史继承部分与最小部分的实跑含义保持原记录；本轮最终组合默认入口额外完整真实运行并通过。

## 审查与后续检查点

- Standards、Spec 两轴已按完整基线及本轮变更启动，仅静态只读。
- Spec 提出普通 run 启动前拒绝留下 pending、长本地可达链 import 标注重复计数两项，已在 `red-review` 真实取得 2 failed；修复后 `green-review` 取得 4 passed（含两项原生重复名称绑定复验）。当前双轴复审最终 `af7a5a5`。
- 双轴最终：Standards 0 硬违反、1 项低优先级既有 helper 命名建议（保留并披露）；Spec 0 未解决发现。完整最终范围及本轮范围均已复审，见 `code-review.md`。
- 最终完整入口 `f2` 与最小入口 `m2` 均实际 exit0，产品前后 SHA 一致。固定 29/14/16/31/7/17、Knowledge32/协议1 与新增29项全通过；新增集合含6个 load_local。
- 旧 Runtime 两侧最终各226 passed/3 failed/1 skipped，真实exit1；三项失败名称与全部E断言逐字一致，见 `f2/inherited/legacy-comparison.json`。
- Worker 最终审计：957身份/654 PID，全部有明确退出或复用结论，unknown=0，32身份有原生创建时间复用证据；61项缺失epoch全部来自固定旧Runtime，保持UNVERIFIED披露。
- 临时源码清理：710个普通 `.py` 已逐项核验来源/SHA/bytes、硬链接数1及父链无reparse，归档回读后精确删除；剩余0、目录删除0，8,868个目录与1,032个别名全部保留。清理命令真实exit0。
- 执行证据归档：10,186成员、35,649,399字节，CRC及每成员SHA/bytes回读一致，含全部红灯、失败、真实命令、最终绿灯、退出/清理回执。
- 执行归档SHA：`c680442e34837f9b07216bd7f6dc049e9f14608b3daaa0be8b1fd289c1aa2511`。
- 临时源码归档SHA：`5c0a5b0dc06b76cf8b4ebba863ff18f454a16ab84e3357721b0048ebd2a068ef`。
- 本次最终交付 HEAD 由外部 worker_done 关联，避免自引用。

`algorithm_accuracy=UNVERIFIED`。R2 本地化注入、R3 错误通道组合、R4 元数据异常与 N2 自然发生率继续为 UNVERIFIED；默认 validate 保持零执行，显式 run 单独验值。
