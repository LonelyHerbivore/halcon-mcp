# DSH 官方 MCP Client 接入验收（2026-11-10）

关联 Spec #42、Issues #43 → #44 → #45。开发分支 `integration/deepseek-harness-42`。

## 正式接入路线

- 本机 DSH `0.2.2-rc.1` 的 Web/TUI 均已配置 `@deepseek-ai/dsh-mcp-client@0.2.2-rc.1`。FastCtx 也是通过 `serverName: fastctx`、`transport: stdio`、`fastctx.exe serve` 接入。
- `@deepseek-ai/dsh-mcp-manager@0.2.2-rc.1` 在已检查包源返回 404。用户已批准改为**官方 MCP Client + 官方 DSH CLI 注册受管 Bundle**作为正式方案；Manager 不再是安装或验收门槛。
- 在 HALCON 安装根生成 `dsh/halcon-mcp-bundle`，通过 `dsh plugin --profile <profile> add <bundle>` 挂载两个官方 `@deepseek-ai/dsh-mcp-client` 实例；卸载使用 `dsh plugin ... remove`。不直接覆盖用户 Profile 的 YAML/Settings。
- `halcon` 对应 `halcon-mcp.exe serve`，`halcon-runtime` 对应 `halcon-mcp.exe runtime serve` 并传入 `HALCON_MCP_RUNTIME_PYTHON`。成功注册后维护 `$DSH_HOME/AGENTS.md` 中的 HALCON 标记区块。当前一个安装根仅管理一个 Profile。
- 旧 `dsh-probe` 仍为 **Manager 只读兼容诊断**，Manager 缺失不表示官方 Client 接入失败。正式接入命令为 `lifecycle dsh-sync`；卸载命令为 `lifecycle dsh-remove`。

## 已验收证据

| 验收项目 | 状态 | 依据 |
| --- | --- | --- |
| 官方 CLI 注册、组成配置检查 | PASS | `dsh-sync=configured`，可见两项 MCP |
| DSH Host 工具发现 | PASS | `ctx.tools.schemas()` 列出目标工具 |
| Knowledge 调用 | PASS | `mcp__halcon__get_operator('threshold')` |
| Runtime 调用 | PASS | `validate_hdevelop` 成功；`run_hdevelop` 输出 `Smoke=42` |
| 官方 CLI 移除及清理 | PASS | `dsh-remove=removed`，重复为 `untracked` |
| 定向测试、静态检查 | PASS | 95 passed；Ruff / mypy 通过 |
| 完整回归（排除旧 Windows 并发门禁自测） | PASS | 1212 passed、20 skipped |
| 冻结 Runtime Worker、PyInstaller/Inno 编译、许可审计 | PASS | 发行门禁通过 |
| 真实 Setup.exe 首装/重装/升级/卸载 | UNVERIFIED | 未在真实安装环境执行 |
| DSH 全局指导词前置条件 | PASS | 隔离 Profile 的 `AGENTS.md` 标记区块、官方 `dsh-agent-instructions` 挂载均通过 |
| 新 DSH 会话实际加载指导词 | UNVERIFIED | 仍需真实新会话模型上下文核验 |
| 官方 Client 缺失时的安装/就绪路径 | PASS（隔离 Profile） | 按 DSH 0.2.2-rc.1 精确版本安装；Host 工具调用与卸载均通过 |
| 重复注册及 Runtime Python 升级/恢复 | PASS（隔离 Profile） | 使用官方 CLI 实测配置迁移并恢复真实 Runtime，之后 `Smoke=42` |

隔离 Host 验收入口：`scripts/probe_dsh_host.py`，测试插件 `scripts/dsh_host_probe/`。新版回执：`build/dsh-host-e2e-client-present/host-e2e-result.json` 与 `build/dsh-host-e2e-client-missing/host-e2e-result.json`，两项均为 PASS。后者执行 `--without-client --exercise-upgrade`，从目标 DSH 模板 Profile 缺失直接依赖开始，通过官方 `dsh plugin` 安装匹配版本 Client，再重复注册、模拟 Runtime 路径迁移与恢复，最终调用两个 MCP 并卸载受管 Bundle。卸载后复核官方 Client 依赖及其它第三方依赖、Profile 原补丁字节均保留（`official_client_preserved=true`、`third_party_profile_preserved=true`）；所有测试在 D: 工作树临时 DSH Home，未改正式 Web/TUI Profile；冻结 Runtime 另验证 `observe` 图像检查。

## 构建产物与状态

- **安装向导修复（2026-11-10）**：用户截图来自 `D:\Halcon MCP\dist\HALCON-MCP-0.1.0-Setup.exe`（2026-11-08 构建，22,675,682 bytes），当时安装包确实只有 Codex / Claude Code。开发工作树虽已有 DSH 选项，`CreateInputOptionPage(..., True, False)` 仍是 Inno Setup 单选 radio（`Exclusive=True`），而非规格要求的多选。已改为 `False, False`，显示 Codex / Claude Code / DeepSeek Harness 三个独立 checkbox，默认全部不选，DSH 对应真实 `dsh-sync`；去掉原先“仅 Manager 探测”的过期文案。`tests/test_packaging_installer.py` 新增三项、非互斥、默认值与勾选后注册的防回归断言；旧实现先 FAIL，修复后 PASS。
- **运行进程与最低版本预检（2026-11-10）**：在向导 Agent 选择页点击“下一步”时检查所选 Codex / Claude Code / DSH；PowerShell 5.1 的 `Win32_Process` 可识别 `codex.exe` 与 Node 托管的 `@deepseek-ai/dsh`（幻16实测退出掩码 `5`），同时排除其它无关 Node 进程。存在所选 Agent 进程时提示关闭并停留在当前页，不强制停止。勾选 DSH 后单独在原始用户环境检查 CLI 及 `dsh --version`，最低 0.2.0 系列；本机 `0.2.2-rc.1` 返回 0。Python `dsh-sync` 同步强制版本门禁，合成测试覆盖 `0.1.7` 拒绝与 `0.2.0-rc.2` 接入。
- **失败诊断**：此前另一台电脑 `agent-registration.txt` 只显示 DSH `exit=2`（原因为未记录、无法倒推）。新版本将失败详情写入安装根 `logs/dsh-sync-error.txt`，并摘录进 `agent-registration.txt`；保留所有已成功的 Codex / Claude Code 注册。
- 当前编译日志：`build/dsh-sandbox/release-agent-preflight.log`；对应完整回归日志：`build/dsh-sandbox/full-suite-agent-preflight.log`。
- 最新 Setup：`dist/HALCON-MCP-0.1.0-Setup.exe`（相对 D: 隔离工作树），23,120,790 bytes，SHA-256 `ca3373ae1be6eec201c52228195744e5ae0d6b7f30a97bd1af56ce7ee8a9d5ee`。
- 新版已复制到 `D:\Halcon MCP\dist\HALCON-MCP-0.1.0-DSH-Preflight-Setup.exe`，`cmp` 与 SHA-256 一致，避免混用旧安装包。先前的 `-DSH-Setup.exe` 当前在主项目目录不存在，没有替用户恢复/覆盖。
- 冻结工具再次完成隔离 DSH Host 端到端注册、调用和卸载：`build/dsh-host-e2e-agent-preflight/host-e2e-result.json` 返回 PASS（`Smoke=42`）。发行清单：`dist/release-manifest.json`。尚未执行真实 Setup.exe。
- 真实 Setup 首装、升级、卸载及新会话指导词验收需要另行授权。合成测试和 Host E2E 的 PASS 不替代真实安装的验证；按新版 Spec #42 分别记录 PASS/FAIL/UNVERIFIED。
