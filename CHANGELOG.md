# 更新日志

本项目更新记录使用中文。版本遵循语义化版本号；以下测试状态均以仓库内验收报告为依据。

## [0.1.0] — 2026-10-23（开发预览）

### 核心功能
- 支持 HALCON 24.11.x 本机官方资源发现、HDevelop 算子签名解析和官方示例、指南检索。
- 提供 SQLite FTS5 离线索引与中文常用术语映射。
- 提供七个 stdio MCP 工具：`search_knowledge`、`get_operator`、`search_examples`、`read_example`、`get_guide_links`、`read_guide_section`、`halcon_usage_guide`。
- 支持索引版本化发布、增量/幂等更新、并发读取、完整性检查及失败恢复。

### Windows 安装
- 增加 Inno Setup 6 安装脚本、PyInstaller 冻结规格和安装后初始化命令。
- 支持用户选择安装根目录、手动选择 HALCON 安装位置；目标环境无需预装 Python。
- 安装结束仅展示 Codex、Claude Code 的手动接入命令，不自动修改客户端配置。
- 安装包在 GitHub Release 草稿中单独保存；`dist/`、`build/`、本地索引及 HALCON 原始商业资料均不纳入 Git。

### 本机验证
- Windows 开发机实测 HALCON 24.11.1.0：索引 2,387 个算子、1,002 个官方示例、1,599 个指南条目；七个 MCP 工具端到端调用通过。
- `bash scripts/check.sh`：252 项项目测试通过；Ruff、mypy、MCP SDK 与 CLI 检查通过。
- 冻结程序 `FROZEN_INSTALL_PROBE: PASS`；安装包与发行清单 SHA-256 核验一致。

### 尚未实测或明确限制
- **尚未实际运行 Setup.exe 安装/升级/卸载**，也未在无 Python 的清洁机器上做完整安装验收。
- 未验证 Codex CLI / Claude Code 实际配置接入及客户端 UI 调用。
- 安装包**未签名**；杀毒误报和首次启动性能未验证。
- Windows 多用户/SID/ACL 隔离测试已从产品验收计划移除；此类安全能力**未验证**，不得据此宣称跨账户安全。
- 软件不捆绑 HALCON 官方商业资料，用户需自行合法安装 HALCON 24.11.x。
- 真实资料中 1 个官方示例索引指向缺失文件，已在测试报告中记录。

详见 `README.md`、`docs/release-checklist.md` 及 `tmp/` 下本机验收报告（`tmp/` 不随 Git 发布）。
