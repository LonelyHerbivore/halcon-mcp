# HALCON Knowledge MCP

面向 HALCON 开发者的本地知识型 MCP 服务，帮助 AI 按需查阅 MVTec HALCON 24.11 的 HDevelop 算子、官方范例、官方技术指南。

> **项目状态：设计基线已定稿；实现尚未开始。当前命令/接口为规划，不代表已有可执行文件。**

## v1 范围
- Windows x64，HALCON 24.11.x，HDevelop
- 本地 stdio MCP Server；官方知识本地优先，MVTec 官方在线来源补充
- 官方算子 + 官方 HDevelop 示例 + 官方技术指南
- SQLite FTS5，无 Embedding，不运行 HDevelop 代码
- Setup.exe 机器级安装；全部安装内容在用户选定的一个根目录中；多用户只读共享索引，管理员更新

## 安装预期流程（待实现）
1. 运行 Setup.exe（需要管理员权限），选择安装根目录。
2. 初始化向导检查 HALCON 24.11.x 及官方文档、示例、指南目录；找不到时允许手动选择。
3. 索引官方资料并验证本地查询。
4. 完成后终端/README 给出接入 Codex CLI、Claude Code 的手动命令示例。安装器**绝不**自动修改任何客户端配置。

规划 CLI：`halcon-mcp.exe init`、`doctor`、`index update`、`serve`。

## 手动接入示例（规划；以发布版本说明为准）
假设安装于 `D:\Tools\HALCON-MCP`：

```bash
codex mcp add halcon -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" serve
claude mcp add --transport stdio --scope user halcon -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" serve
```

可执行文件实际路径由安装器输出，命令需在对应客户端版本核验。WebCodex 集成不在 v1 范围。

## 开发与资料
- 开发机工作目录：`D:\Halcon MCP`
- Inno Setup：`F:\Inno Setup 6\ISCC.exe`
- 开发阶段、里程碑与验收门禁：[`docs/implementation-plan.md`](docs/implementation-plan.md)。
- 开发约束和架构细节详见 `AGENTS.md` 和 `docs/`。
- 原始 HALCON 文档、示例等属于 MVTec 官方资源，不预装或重新分发。
