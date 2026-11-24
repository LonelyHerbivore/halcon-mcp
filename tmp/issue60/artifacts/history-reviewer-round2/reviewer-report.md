# Issue #60 返修独立 Reviewer 报告

审查工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/issue60-reviewer-repair-20261124`

HALCON：24.11.1.0。产品源码固定提交：`2ed993e088cba7b5d24142cd1fddfb5f66f3742d`；证据生成身份：`65ca82a94d32cfb6adb3a9eccf3eb12fced42245`；证据包身份：`20c4951c74d06a5e2d7cb71c343a17ab62c91927`；最终身份收尾提交：`4c5e8f8dd8380e71777c8954e9b637e8a17c975e`。当前审查 HEAD 为最终身份提交，工作树干净；未修改产品源码。

## 结论

**review_failed**。P1-2 证据 manifest 包含大量当前不存在的文件；P2-1 的 Worker 阶段依赖/来源失败、并发 stale、取消和超时仍留下 `owner.json state=active`，清理侧无法直接回收。P1-1 语义过滤修复真实通过，产品源码 SHA 与环境双文件身份一致，但上述两个阻断项使本次返修不能 `review_passed`。

## 阻断缺陷（按严重度）

### P1-2：delivery manifest 声明 145 项，当前证据包缺失 105 项

- 位置：`tmp/issue60/artifacts/delivery-manifest.json:10`；同样影响 `tmp/issue60/artifacts/delivery-manifest-38b7.json`。
- 复现：以 `tmp/issue60` 为 manifest 根目录逐项检查 `files[].path`、`files[].bytes`、`files[].sha256`；声明 145 项，当前实际存在 40 项，缺失 105 项；40 项现存文件的 SHA 和字节数均匹配。
- 缺失示例：`artifacts/f0a3138-mcp-requests.json`、`artifacts/first-mcp-stdout.jsonl`、`logs/compare-base.log`、`logs/native-probe-2.json`、`logs/pytest-final-f0a3138.log`、`logs/versions-latest.json`。
- 影响：manifest 无法作为当前证据包的完整内容寻址清单；报告所称 24 项文件 SHA/字节核验无法由当前交付物复现。身份字段虽然均指向产品 `2ed993e`、测试 `65ca82a`、封存 `20c4951`，但文件集合本身不完整。
- 原始结果：`tmp/issue60-reviewer-repair/logs/reviewer-manifest-integrity.json`；产品文件逐项重算：`tmp/issue60-reviewer-repair/logs/run-independent-product-file-check.json`。

### P2-1：Worker 阶段验证失败、stale、取消/超时仍保留 active owner

- 位置：`src/halcon_mcp/runtime/controller.py:1161` 只调用 `evidence.mark_run_finished(...)`；`src/halcon_mcp/runtime/evidence.py:284` 的 `mark_failed` 在产品源码中没有调用点。
- 复现案例：真实 HALCON 24.11 / stdio 回执中，`dependency_missing`、`dependency_ambiguous`、Worker 阶段 `stale_source`、`timeout`、`cancelled` 均有 `run.json`，但 `owner.json.state=active`，`owner_verdict` 为 `("refused", "owner_stale")` 或 `("refused", "owner_worker_alive")`；Worker 回执同时证明 `recycled=true`、`top_pid_alive_after=false`。
- `dependency_missing` 和 `dependency_ambiguous` 的 `run.json` 保留了失败 `kind/message`，但缺少要求中的嵌套 `details`，且失败对象中没有对应的 `run_id/run_dir`；这与预检拒绝分支的原始 ContractError 证据格式不一致。
- 对照：`protected_source`、`procedure_not_visible`、`procedure_not_found` 预检分支已写 `run.json`，`owner.json.state=rejected`，`owner_verdict=("cleanable", "owner_rejected")`，说明返修只覆盖了部分路径。
- 影响：来源歧义/缺失、并发变化和取消/超时后的失败记录无法按当前清理契约直接回收，必须 `force_stale` 或人工处理；失败 PID 还可能被复用而使 `owner_worker_alive` 长期阻塞清理。
- 原始结果：`tmp/issue60-reviewer-repair/logs/reviewer-rejection-audit-current.json`；P1 受保护回执：`tmp/issue60-reviewer-repair/p1/logs/p1-owner-audit-current.json`；31 项 stdio 原始回执：`tmp/issue60-reviewer-repair/artifacts/stdio-receipts.json`。

## AC 逐项结论

| AC | 结果 | 独立证据与说明 |
| --- | --- | --- |
| 1 目标、三格式、validation_level、expected_sha256、环境披露 | PASS | 14 项定向测试与 31 项 stdio 通过；目标、候选、依赖 SHA、HALCON 24.11.1.0、Worker epoch/PID 均可见。 |
| 2 可达依赖裁剪、同名/缺失/private/ambiguous/unresolved/嵌套 | PASS（功能）；P2-1 终态缺陷另计 | 14 项定向测试真实覆盖 missing/private/ambiguous、嵌套和无关过程；歧义与缺失返回结构化失败，但其 Worker 阶段 owner 仍 active。 |
| 3 相对候选、连续版本、缓存隔离 | PASS | A/B/A 绑定、嵌套 303、401/无效/402、expected SHA stale 均通过；Worker 阶段并发 stale 的所有权缺陷列入 P2-1。 |
| 4 structure/load/body 分层与非执行 | PASS | 14 项测试与 31 项 stdio 证明 body 非执行、sentinel 仅显式 run 后出现；execution/algorithm_accuracy 保持 UNVERIFIED。 |
| 5 stale、失败/取消/超时恢复、对象生命周期 | FAIL | 恢复和对象 inspect 功能通过，但 Worker 阶段 stale、取消、超时的 owner 仍 active/refused，未达到可清理失败终态。 |
| 6 stdio、HALCON、旧 Runtime/对象契约、Knowledge 七工具 stdout | PASS（运行）；FAIL（交付清单） | 31 项 stdio、Knowledge 七工具、ruff/mypy/compileall 均通过；delivery manifest 缺 105 项，故证据包完整性仍阻断。 |

## P1-1 独立复现

- 原 Reviewer 红灯逻辑（扫描注释行）保留于历史 `tmp/issue60/logs/reviewer-red-24.11-comment-protected.log`。
- 本次用 HALCON 24.11.1.0 将公开 `Foo` 转为真实受保护 `FooProtected.hdpl`，再验证四种目标：注释含 `Foo()` 的 `Comment` 成功 `body_verified=true`；无注释 `NoComment` 成功；真实 `Foo(Check)` 的 `RealCall` 准确拒绝 `protected_source`；动态字符串边界 `Dynamic` 未误识别为真实调用并成功加载。
- 当前实现 `src/halcon_mcp/runtime/validation.py:48` 的 `_called_names` 仅处理 `SourceLine.kind == "statement"`，并在 `:50-58` 排除控制词；P1-1 修复成立。动态/别名等无法静态识别的真实调用仍按产品声明依赖 HALCON 原生 used-name 证据，无法唯一绑定时应保持结构化失败或 UNVERIFIED。
- 关键回执：`tmp/issue60-reviewer-repair/p1/logs/p1-summary.json`、`tmp/issue60-reviewer-repair/p1/logs/p1-results.json`。

## 通过项与回归结果

- 当前 Worktree 定向真实 HALCON：14 passed，exit 0，见 `tmp/issue60-reviewer-repair/logs/reviewer-pytest-current.log`。
- 当前 Worktree 独立 MCP stdio：31 cases passed，exit 0，见 `tmp/issue60-reviewer-repair/logs/reviewer-stdio-current.log`。
- Knowledge 七工具纯 JSON-RPC stdout：exit 0、`halcon_imported=false`，见 `tmp/issue60-reviewer-repair/logs/reviewer-knowledge.log`。
- Ruff、Mypy（57 source files）、Compileall：均 exit 0，见 `tmp/issue60-reviewer-repair/logs/reviewer-ruff.log`、`reviewer-mypy.log`、`reviewer-compileall.log`。
- `execution-environment.json` 与 `execution-environment-38b7.json` 的 `product_files`、`source_files`、`source_sha256` 完全一致；八项当前产品文件逐项重算均匹配，见 `tmp/issue60-reviewer-repair/logs/run-independent-product-file-check.json`。
- final summary、stdio summary、manifest 的产品/测试/封存/历史身份关系一致指向 `2ed993e`、`65ca82a`、`20c4951`、历史 `f169754`；身份矩阵见 `tmp/issue60-reviewer-repair/logs/reviewer-identity-matrix.json`。

## 交付物与清理

- 原始命令和状态：`tmp/issue60-reviewer-repair/reviewer-commands.log`。
- 临时源码归档：`tmp/issue60-reviewer-repair/artifacts/reviewer-temporary-test-sources.zip`，SHA256=`e290b6664985892e3eb23ec81989ab0c8cf3f149b76732603a94b8a364fca0be`；审查目录最终无临时 `*.py` 源码。
- 本报告及所有复核产物位于 D 盘审查 Worktree；未修改 Developer Worktree 或产品代码。
