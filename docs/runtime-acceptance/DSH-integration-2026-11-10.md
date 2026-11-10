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
| 定向测试、静态检查 | PASS | 81 passed；Ruff / mypy 通过 |
| 完整回归（排除旧 Windows 并发门禁自测） | PASS | 1198 passed、20 skipped |
| 冻结 Runtime Worker、PyInstaller/Inno 编译、许可审计 | PASS | 发行门禁通过 |
| 真实 Setup.exe 首装/重装/升级/卸载 | UNVERIFIED | 未在真实安装环境执行 |
| 新 DSH 会话加载指导词 | UNVERIFIED | 尚需宿主会话级验证 |
| 官方 Client 缺失时的安装/就绪路径 | UNVERIFIED | 由 #43 补验 |

隔离 Host 验收入口：`scripts/probe_dsh_host.py`，测试插件 `scripts/dsh_host_probe/`，回执 `build/dsh-host-e2e/host-e2e-result.json`。用 D: 工作树内临时 DSH Home 完成测试，未改动真实 Web/TUI Profile；冻结 Runtime 另验证 `observe` 图像检查。

## 构建产物与状态

- 最终日志：`build/dsh-sandbox/release-host-final.log`，完整回归日志：`build/dsh-sandbox/full-suite-host-final.log`。
- Setup 路径：`dist/HALCON-MCP-0.1.0-Setup.exe`（相对 D: 集成工作树），大小 23,115,328 bytes，SHA-256 `a624cdd22277362576211524c845667ac787ce603347528dbca89792a3c11729`。
- 发行清单：`dist/release-manifest.json`。尚未执行真实 Setup.exe。
- 真实 Setup 首装、升级、卸载及新会话指导词验收需要另行授权。合成测试和 Host E2E 的 PASS 不替代真实安装的验证；按新版 Spec #42 分别记录 PASS/FAIL/UNVERIFIED。
