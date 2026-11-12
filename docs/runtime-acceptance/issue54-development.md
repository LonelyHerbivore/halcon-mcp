# Issue #54：旧版基线与条件化方案发现指导

状态：Developer 自测与独立 Review/Test PASS；main 集成复验见阶段交接。日期：2026-11-13。

## 固定版本与范围

- 父规格：GitHub #53；工单：#54。完整本地规格保留于原工作区 `docs/specs/vision-solution-discovery.md`。
- A：main `aec503b2a3d1c3d819f59b5ed06e13ef50f25027`，源码通过 `git archive` 冻结。
- B 产品提交：`dcf4817`，只修改托管指导、Knowledge Server Instructions、工具描述及 usage guide。
- 开发分支：`integration/vision-solution-discovery`；工作树：`D:/Halcon MCP/tmp/vision-solution-discovery/worktree`。
- HALCON 24.11.1.0，schema 2；索引 SHA-256 `303f6ada10e5e01b7fd749bfdca8d307e15022a367c7a95fdcad805812145e23`，复制到任务内只读查询，保留原安装内容。
- Claude Code 2.1.280；实际模型映射 `Hub-gpt-6.1-sol(xhigh)`，来源为初始化与原始模型事件。
- 六类任务、原始图像来源和 SHA-256 在 `baseline/tasks.json` 冻结；测量脚本在修改产品前建立。

## 实现

复杂、开放式视觉问题在选择算法前，按目标、约束及图像变化通过 `get_guide_links` 或 `search_knowledge(kind="guide")` 发现官方方案，按需阅读少量页面及示例。简单阈值、形态学、已指定算子或明确修改任务直接查询算子与示例。无结果或页面不可读时保留实际状态并继续探索。官方来源、版本、页码和 Runtime 真实检测质量核验贯穿流程。

Knowledge 三处指导共享简短规则；客户端托管指导采用对应英文文案，保留原有 HDevelop 创建/读取/编辑、批量、实验复用、诊断及验证规则。查询实现、schema、Runtime 产品代码均沿用 A。

## 自测证据

下列路径相对 `D:/Halcon MCP/tmp/vision-solution-discovery/`：

- `baseline/manifest.json`：旧源码、指导、检索实现、索引及环境标识。
- `baseline/source-A.zip`、`baseline/source-A/`：可复现旧源码；`baseline/knowledge-home/`：固定索引。
- `baseline/contract-A.json`、`baseline/contract-B.json`：真实 stdio initialize、tools/list、32 条指南查询、workflow/overview 和失败响应。
- `baseline/behavior-audit.json`：实际指导加载、文件读取范围、会话 SHA、token、客户端费用估计和耗时。
- `behavior/{A,B}-{simple,mark}/`：原始 `events.jsonl`、完整提示词、metadata、summary；`config/projects/experiment/<session>.jsonl` 含 `instructions` 附件及工具轨迹。
- 测量工具：`prepare_baseline.py`、`freeze_tasks.py`、`run_behavior.py`、`capture_contract.py`、`summarize_behavior.py`、`audit_behavior.py`。

执行命令使用项目 `.venv/Scripts/python.exe`，设置 `PYTHONUTF8=1` 与本工作树 `PYTHONPATH=.../src`：

1. `run_behavior.py A simple` / `A mark` 在修改指导前完成；修改后同样运行 `B simple` / `B mark`。
2. `capture_contract.py A` / `B`：七工具 input_schema 完全一致，32 条查询响应逐项一致，workflow 文本按预期变化。
3. `pytest tests/test_guidance.py tests/test_agent_guidance.py tests/test_solution_discovery54_temp.py -q`：33 passed，见 `guidance-tests-B-final.log`。覆盖托管区块更新、编码/换行、用户文本保留、幂等性、原有 Runtime 契约和新增指导。
4. `ruff check` 三个修改的产品文件、`git diff --check`：PASS。
5. `pytest tests/test_mcp_stdio_server.py -q`：3 passed，见 `stdio-tests-B.log`。
6. `summarize_behavior.py` / `audit_behavior.py`：四会话均结束，工具请求回执配对完整，Read 路径均在对应实验目录，实际指导内容与 A/B 组别匹配。

| 采样 | Session ID | 总工具调用 | 指南查询/读取 | 毫秒 |
| --- | --- | ---: | ---: | ---: |
| A-simple | 83892cdc-6801-486b-b94f-c44681b7b91f | 4 | 0 | 57096 |
| A-mark | 6b63fb3c-872c-45b2-b88c-6ce199ce4b2a | 10 | 2 | 89123 |
| B-simple | f3b6fd44-85dd-4a12-938f-b2e736cfd4d5 | 5 | 0 | 38394 |
| B-mark | f2b12343-7892-4c50-b337-4ad47b59d9a8 | 15 | 7 | 94799 |

## 实证限制与失败记录

本轮止于首个可实施方案，未启用 Runtime 执行，算法正确性为 UNVERIFIED。A 已主动发现指南；B 复杂样本调用成本增加。单次采样的耗时和客户端费用估计仅为原始观察，完整 A/B/C 的重复实验及质量判定由 #56 承担。

首轮多行命令行提示被 Windows shell 截断，两个样本已归档为 `behavior/invalid-A-*-commandline`，排除统计；修复为 stdin 传递完整提示后重新建独立会话。旧测试首次缺少 `.cache/pytest-basetemp` 父目录，补建后重跑通过。新增临时测试首次误用 SDK 字段别名 `inputSchema`，改为实际 `input_schema` 后 33 项通过。日志保留真实失败与复验。

用户真实全局配置保持原状；本次通过 `CLAUDE_CONFIG_DIR` 隔离安装与会话记录。模拟升级以现有 `update_guidance` 安装路径验证。已删除新增临时测试源，保留运行证据。

## 独立 Reviewer/Tester

原生 teammate `issue54-reviewer` 独立核对完整 `aec503b..dcf4817`，产品代码只读；最终 `review_passed=true`、`tests_passed=true`、findings=[]。回执 `D:/Halcon MCP/tmp/vision-solution-discovery/issue54-review.json`。

独立执行结果：33 tests passed（`reviewer-pytest.log`）；重采真实 stdio 的七工具、32 查询及指导响应，与 Developer B 记录完全一致（`reviewer-stdio.log`、`baseline/reviewer-contract-B.json`）；核验归档内容、索引、六输入 SHA、查询实现和 A/B 时间顺序（`reviewer-evidence.json`）。四会话原始 instructions 附件证实加载正确指导，工具调用均有回执，显式文件读取范围符合任务目录约定。Reviewer 临时核验脚本亦已删除。
