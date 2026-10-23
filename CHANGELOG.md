# 更新日志

本项目更新记录使用中文。版本遵循语义化版本号；以下测试状态均以仓库内验收报告为依据。

## [Unreleased] — M7：合法 .hdev 模板与生成规范（2026-10-24）

### 新增
- Python 原生 HDevelop XML 生成器 `halcon_mcp.writers.hdevelop`：主程序与 procedure
  两种骨架，语句进 `<l>`、注释进 `<c>`（自动补 `*`），XML 转义，重复生成逐字节一致。
- 静态结构校验 `halcon_mcp.writers.validate`：给出 `physical_line`（文件行）与
  `body_line`（procedure body 展平行）双定位，可区分纯文本假 `.hdev`、坏 XML、
  注释缺 `*`、缺 `main` 等问题。
- CLI `halcon-mcp hdev new|check`：一条命令产出可加载脚本并打印真实验证命令。
- `halcon_usage_guide(topic="generating")`：XML 模板、实测规则、`hrun.exe -b -P`
  验证命令，以及「未真实运行不得称 PASS」的强制说明。
- `read_example` 新增 `source_format` / `code_view` / `raw_xml_note`，明确展开的代码行
  ≠ 磁盘上的原始 XML 文件。
- `scripts/e2e_m7_hdev.py`：真实 HALCON 严格加载验证；无 HALCON 时打印 SKIP。

### 本机验证
- HALCON 24.11.1.0 + `hrun.exe -b -P`：生成的最小脚本、含中文/尖括号/`&` 的脚本、
  生成的 `.hdvp`（被 `import` 调用）均退出码 0；纯文本假 `.hdev` 退出码非 0 且报
  `not a valid XML file`；重复生成 SHA-256 一致（`M7_REAL_HALCON: PASS`）。
- 全量测试 312 项通过；ruff / mypy 干净；七个 MCP 工具契约与 stdio 往返无退化。

### 边界
- 旧知识 MCP 仍为七个只读工具，不执行 `.hdev`；本阶段不新增 Runtime MCP。
- `hdev check` 只验证 XML/结构，不判定算子调用与算法结果；HDevEngine、对象检查、
  Viewport 属 M8+，尚未实现。
- `scripts/e2e_m7_hdev.py` 的「无 HALCON → SKIP」分支未在物理无 HALCON 机器上实测，
  标注 **UNVERIFIED**。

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
