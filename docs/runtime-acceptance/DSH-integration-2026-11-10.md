# DeepSeek Harness 官方 MCP Manager 接入：兼容性门禁（2026-11-10）

关联：Spec #42、Issue #43 → #44 → #45。开发分支 `integration/deepseek-harness-42`。

## 已核验的外部接口

- 幻16现有 `dsh --version`：`0.2.2-rc.1`。
- 此版本 `dsh --help` 仅列出 Profile 启动、配置 dump、插件管理；`dsh plugin --profile ... add` 转发给 pnpm。未提供官方公开的 `mcp add/remove` 或外部 Settings 版本化写入 CLI。
- 本地已安装 `@deepseek-ai/dsh-settings`、`@deepseek-ai/dsh-config-editor`、`@deepseek-ai/dsh-mcp-client`；未找到官方 `@deepseek-ai/dsh-mcp-manager`。该 Web Profile 中存在直接挂载的 mcp-client，不等同于官方 Manager 已挂载。
- 上游官方 Manager 文档要求 Settings/ConfigEditor 保留 inherited servers 并使用修订检查。外部 Setup 若自行修改 `cordis.patch.yml` 的完整 `config.servers`，可能覆盖其他条目，因此不得作为兼容替代。
- 上游官方 `@deepseek-ai/dsh-agent-instructions` 确认读取 `$DSH_HOME/AGENTS.md`。当前 `guidance --client dsh` 支持该文件及已有 HALCON MCP 标记区块语义。

官方资料：
- https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-manager/README.md
- https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/settings/settings/README.md
- https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/cli/reference/README.md
- https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/context/agent-instructions/README.md

## 本轮新增：DSH 0.2.2-rc.1 自动接入实现

1. 本地 npm registry 对 `@deepseek-ai/dsh-mcp-manager@0.2.2-rc.1` 返回 **404**；当前 Web Profile 的官方 Manager 未挂载，且 CLI 无外部 Settings 修订写入接口。当前版本不能声称已安装 Manager。
2. 使用本版本**已发布的官方 `@deepseek-ai/dsh-mcp-client`**：在 HALCON 安装根生成专用 `dsh/halcon-mcp-bundle`（`package.json` + `cordis.patch.yml`），由官方 `dsh plugin --profile web add <bundle>` 命令挂载。每个服务拥有不同的 `serverName` 与 `id`，无须直接重写用户 Profile 的 YAML/Settings。
3. 在安装器勾选 DSH 后，执行 `lifecycle dsh-sync`：检查版本、Profile、已有同名服务和安装器归属，先注册 Knowledge，Runtime Python 就绪时同时注册 Runtime；验证组成配置中的插件，再向 `$DSH_HOME/AGENTS.md` 写入 HALCON 标记指导区块。重复安装幂等；同名外来条目拒绝覆盖。当前一个安装根仅支持一个目标 DSH Profile（Web 首期），避免不同 Profile 共享 Bundle 目录时误删。
4. 卸载通过 `lifecycle dsh-remove` 使用官方 `dsh plugin ... remove`，仅移除记录中属于当前安装根的 Bundle，并检查被管理补丁的 SHA-256；官方 MCP Client、其它 Bundles 和原用户插件均保留。构建产物和真实用户的 DSH Profile 尚未被安装器执行/修改。
5. 实测 D: 隔离 Home：官方 CLI 添加 Bundle 成功，`--dump-config` 展示 `halcon` + `halcon-runtime` 两个插件；`lifecycle dsh-sync` 返回 `configured`，HALCON 指导文件已写入；隔离 DSH Web Host 实际启动；补齐本地测试索引后，Knowledge 加载 2387 个算子、1002 个示例、1599 项指南，Runtime 同时启动。冻结 exe 通过官方 CLI 完成真实注册、卸载和重复卸载。仍需在 Host 内实际列举及调用 MCP 工具才能宣称 DSH 工具端到端通过。

**规格差异**：当前交付为官方 Client Bundle 接入，未满足 Spec #42 中“首先安装/激活官方 MCP Manager 并通过 Manager Settings 保存”的字面要求。待官方 Manager 兼容发布后，应迁移为 Manager 原生接口并增加独立工具调用验证。在此之前，禁止把 Bundle 注册成功等同于 Manager 接入验收。
## 构建与测试证据

- DSH 合成 Profile 回归：`tests/test_dsh_integration.py` 覆盖 Manager 兼容探测；新增 `tests/test_dsh_client_bundle.py` 覆盖官方 CLI 接入、幂等、外部同名冲突、缺失 Runtime、单 Profile 门禁、原用户配置保护、卸载及 Bundle 内容 SHA-256 校验。新功能定向回归 `105 passed`，Ruff 与 mypy 均通过。
- 本轮最终完整独立测试集（排除旧并发门禁自测 `tests/test_check_gate.py`）：**`1193 passed, 20 skipped`**，日志 `build/dsh-sandbox/full-suite-final.log`；新增 DSH + Installer + Runtime Controller 定向回归：**`105 passed`**。跳过项主要是 `.venv` 无 HALCON 绑定、`uv` 缺失与部分夹具缺失。此前 `scripts/check.sh` 主测试集曾通过但门禁自测在 Windows 并发子进程环节超时，严格门禁尚不能标记整体 PASS。- 发行包复验：PyInstaller 冻结、产物/许可证审计、真实 HALCON 24.11.1 的冻结 Runtime Worker 验证（`validate_hdevelop`、`run_hdevelop`、图像 `observe`）及 Inno Setup 编译均通过。
- 同时修复旧发行链路在 Python 3.13 冻结主程序 → Python 3.12 HALCON Worker 时错误继承 `_internal/_ctypes.pyd` 所在 `PYTHONPATH` 和 DLL 搜索目录的问题；Worker 源码隔离到 `_internal/worker_source`，并在创建外部 Python 进程时临时恢复 DLL 搜索目录。
- 本轮发行日志：`build/dsh-sandbox/release-final.log`；最终产物：`dist/HALCON-MCP-0.1.0-Setup.exe`（23,113,693 bytes，SHA-256 `8f57ed5f02b6e6cec487ba7e6178f0ba840ef230702d2fbf6b254a976a9bde15`）；发行清单：`dist/release-manifest.json`（均位于本 D 盘独立工作树，未执行 Setup）。

## 当前部署与验收下一步

旧 `dsh-probe --report` 保留为只读 Manager 兼容探测；新自动接入命令为 `lifecycle dsh-sync --dsh-profile web --runtime-python <已验证 Python>`，卸载为 `lifecycle dsh-remove`。运行时回执的 `tool_probe=host_reload_required` 表示插件已写入 DSH 组成配置，需由用户重新启动目标 Profile 验证工具列表。采用隔离 DSH Home 验收，以免改变现有 Web 用户的插件和设置。