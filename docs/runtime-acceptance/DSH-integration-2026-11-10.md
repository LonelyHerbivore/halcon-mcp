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

## 当前实现与验收边界

1. 安装向导增加 **DeepSeek Harness（Web）** 独立复选框，默认不勾选；静默安装保持不接触 DSH。
2. 被选中时，先核对原始用户上下文；再读取已存在的 DSH Home/Profile 和 CLI 版本，在不启动 DSH Host 的情况下检查官方 Manager 是否挂载。
3. 将版本、Profile、Manager/Settings 状态与 Knowledge/Runtime 目标 `stdio` 启动参数写入安装根 `dsh-manual-servers.json`。Runtime 仅在引导得到实际 Python 后列出。
4. **接入状态明确标为 `manual_required` / `external_settings_unavailable`；安装器不写 DSH MCP 配置，不自动更新全局指导词。** 用户须先通过官方 Settings 实际注册并验证 Knowledge MCP，之后显式执行 `halcon-mcp guidance install --client dsh`。
5. 卸载不删除用户手动注册的 DSH Server 或官方 Manager；现有 Codex/Claude Code 的归属清理不变，DSH 检测回执文件由安装器删除。

以上是兼容性受限时的安全交付；**并未完成 Issue #43–#45 对自动注册、自动指导词、全生命周期自动清理、DSH 真实工具调用的验收条件**。这三张 Issue 保持 OPEN，不能将本次测试/安装器编译视为整体 Spec PASS。

## 构建与测试证据

- 新增 DSH 合成 Profile 回归：在当前分支的 `tests/test_dsh_integration.py` 中覆盖缺失 Manager、已安装但未挂载、不同 Profile、定制 DSH_HOME、兼容性回执及指导词可重复更新/清理。
- 针对性回归（DSH / Installer / Runtime Controller）最终 `95 passed`；独立完整测试集（跳过门禁自测模块）最终 `1183 passed, 20 skipped`，记录于 `build/dsh-check/pytest-final.log`。先前 `scripts/check.sh` 的主测试集 `1190 passed, 12 skipped`，MCP stdio 与 CLI 通过；但并发子进程门禁自测超时，严格门禁整体为 FAIL。两组 skipped 有运行环境与 `uv` PATH 的差异，不能视为相同的覆盖范围。
- 发行包复验：PyInstaller 冻结、产物/许可证审计、真实 HALCON 24.11.1 的冻结 Runtime Worker 验证（`validate_hdevelop`、`run_hdevelop`、图像 `observe`）及 Inno Setup 编译均通过。
- 同时修复旧发行链路在 Python 3.13 冻结主程序 → Python 3.12 HALCON Worker 时错误继承 `_internal/_ctypes.pyd` 所在 `PYTHONPATH` 和 DLL 搜索目录的问题；Worker 源码隔离到 `_internal/worker_source`，并在创建外部 Python 进程时临时恢复 DLL 搜索目录。
- 编译日志：`build/dsh-check/build-isolated-worker.log` 和最终 Inno 重编译 `build/dsh-check/inno-final.log`；产物：`dist/HALCON-MCP-0.1.0-Setup.exe`（23,103,966 bytes，SHA-256 `b16f0aeabdcb8c77aba4dd4c1caac12c3914b5bfa7f34a81954d9ce1ee783d9c`）；发行清单：`dist/release-manifest.json`（均位于本 D 盘独立工作树，未执行安装）。

## 后续解除门禁的条件

需要有可从外部 Windows Setup 调用、官方支持、带 Settings 修订控制的入口，能对 Manager 的单个 `servers.<name>` 定向 set/unset，并能确认当前 Host/Profile 实际工具连接。获得接口后，先在隔离 DSH Web Profile 上验证真实 `get_operator` 及最小 HDevelop Runtime 调用，再接入 ownership 记录和安全卸载，最后进行 Inno Setup 发行回归。

禁止直接把合成 Profile 单测或 `--dump-config` 结果解释为工具调用成功。
