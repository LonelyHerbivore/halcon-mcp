# Issue #36 独立复审报告（guidance）

- 复审对象：`issue36-agent-guidance-dev` @ `3ba4f8613228a360376382e52a2fc33cd6fb967a`
- 复审分支：`issue36-guidance-final-review`（D 盘独立 worktree）
- 复审返修提交：`6d09af8c62011c6d8bd66c0a1384fec347710e31`（父 `3ba4f86`）
- 结论：**review_passed**（含 1 次返修 + 1 次独立子代理二次复审）

## 1. 复审范围与方法

只审 Issue #36 允许的范围：Agent 面向的指导字符串、工具描述、指南文档与指导回归测试。
未触碰根仓库 `D:\Halcon MCP`（其存在用户未提交改动），未 push、未 merge、未关闭 Issue。

独立核对的事实链：

| 断言 | 核对方式 |
| --- | --- |
| 只改文案与测试 | `git diff --stat 92290b4..3ba4f86`：5 个文件（3 个 server 文案 + 1 个新测试 + 1 个开发报告）；AST 对比三个 server 模块的函数签名，差异为空 |
| 工具数量不变 | 知识 MCP 7 个、Runtime MCP 12 个（`tests/test_agent_guidance.py` 断言 + 实际 `list_tools()`） |
| `run_hdevelop` 契约不变 | `required == ["path"]`；`outputSchema == {"result": {"title": "Result", "type": "string"}}`；不带 `observe` 时仍返回单段 JSON 文本且无 `observation` 块 |
| observe 为可选参数 | `src/halcon_mcp/runtime/observe.py` `ObserveRequest` 的字段、指标名与默认值；`run_hdevelop` 描述中示例字段 `image/regions/metrics/preview` 全部存在 |
| 批量查询字段 | `_compact_operator` 实际返回 7 键 |
| Golden / UNVERIFIED / IoU + 中心距离 | `experiment_contract.py` 中 `ACCEPTANCE_UNVERIFIED`、`center_distance`、`iou` 均存在 |
| `failure.kind` 与错误位置 | `RuntimeFailure.as_dict()` 提供 `kind/message/detail/error_code/error_type/operator/procedure/body_line/physical_line/statement/process_alive` |

## 2. 复审发现与返修

### F1（已修）`outputs` 与回执字段不符

原文案三处（`runtime_mcp_server.py` INSTRUCTIONS 第 3 步、`**observe 是可选项**` 段、
`run_hdevelop` 工具描述「何时用」）写「看 outputs 里的 count/area 等回执」。
实际回执顶层没有 `outputs`：

- `RunRecord.as_dict()`（`src/halcon_mcp/runtime/contract.py:932-962`）的键里只有 `variables`；
- `controller.run()` 追加的键（`controller.py:573-584`）同样没有 `outputs`；
- `outputs` 只作为入参出现在 `request.outputs`（`controller.py:552`），Worker 用它决定读哪些变量，结果写进 `variables`（`worker.py:355,396-402`）。

返修后文案：「用 outputs 指定变量名，读取返回 variables 中的 count/area 等数据」。

### F2（已修）compact 字段清单不完整

`halcon_usage_guide(topic="workflow")` 原文写「compact 只返回
name/signature/one_liner/version/source」，漏了 `kind` 与 `status`。
`_compact_operator`（`src/halcon_mcp/server/tools.py:316-326`）实际返回
`name/kind/status/signature/one_liner/version/source` 共 7 键。已在 workflow 正文与
`get_operator` docstring 同步补齐。

### 未发现问题项

- `halcon-mcp hdev new`、`halcon_usage_guide(topic="generating")`、`validate_hdevelop`
  等被引用的入口在 CLI 与工具清单中真实存在。
- `detail="compact"` / `detail="full"`、`batch`（上限 10）与代码一致。
- observe 的 `metrics` 取值 `count/area/center` 属于 `REGION_METRICS`；`preview` 需 `image`，
  示例同时给了 `image`，可用。
- 「执行成功 / 观察成功 / Golden」三层分层、`UNVERIFIED`、`IoU + 中心距离`、`failure.kind`
  与两轮同因收敛要求均与实现和既有文档一致。
- 未发现安装器、工具数量、参数默认值或执行逻辑的改动。

## 3. 测试与静态检查（本 worktree，`D:/Halcon MCP/.venv/Scripts/python.exe`，`PYTHONPATH=<worktree>/src`）

```text
tests/test_agent_guidance.py                                     16 passed
tests/test_mcp_tools.py + test_runtime_tools.py +
test_mcp_stdio_server.py + test_runtime_observe.py              197 passed
tests/test_runtime_contract.py 追加                             （合计 282 passed）
ruff check src tests                                            All checks passed!
mypy src                                                        Success: 45 source files
```

全量（排除真实 HALCON 与门禁/环境自测）：

```text
1033 passed, 5 skipped in 101.28s
```

跳过项均为本机无 `halcon` 绑定（`test_runtime_halcon.py`、`test_runtime_viewport_halcon.py`、
`test_runtime_probes.py`、`test_runtime_worker.py` 的相关用例）；本票不改执行逻辑。

## 4. 反向探针（测试能否捕获回退）

| 探针 | 操作 | 结果 |
| --- | --- | --- |
| P1 | `git checkout 92290b4 -- src/halcon_mcp/server/{runtime_mcp_server,tools,mcp_server}.py`（还原全部指导文案） | **7 failed / 9 passed** |
| P2 | 仅还原 `src`（保留新增断言） | **3 failed / 13 passed**（对应 F1、F2 三条断言） |
| P3 | 单独删除「纯数值问题不必开预览」句 | 16 passed —— 该句无独立断言（已知覆盖缺口，非缺陷） |

P1/P2 证明新断言能捕获指导回退；P3 说明「数值阶段不开预览」这一条当前只由
`preview` 相关断言间接覆盖。返修已为 F1/F2 增加直接断言。

## 5. 二次独立复审

按协议，复审者自身的改动必须由独立子代理再复审。子代理（独立上下文、未参与返修）
对 `6d09af8` 的结论：**review_passed**，逐项给出文件:行号证据，并独立重跑：

```text
pytest tests/test_agent_guidance.py -q                            16 passed
pytest 相关四套件                                                197 passed
ruff check src tests                                            All checks passed!
mypy src                                                        Success: 45 source files
反向探针（还原 3ba4f86 的 src）                                  3 failed / 13 passed
```

## 6. 最终状态

- 最终 SHA：`6d09af8c62011c6d8bd66c0a1384fec347710e31`
- 分支：`issue36-guidance-final-review`
- 工作区：干净（无未提交改动）
- 未执行：merge、push、关闭 Issue、修改根仓库
- 遗留风险：
  1. 「纯数值阶段不开预览」缺少直接断言（P3）。
  2. 本机无 `halcon` 绑定，真实 HALCON 端到端未在本轮运行；本票不改执行逻辑，
     真实执行回归属 #35 的独立 A/B 范围。
  3. 另一条候选分支 `issue36-guidance-dev @ da9c5ca` 与主分支文案存在措辞差异，
     未合并；本复审只对 `3ba4f86 + 6d09af8` 负责。
