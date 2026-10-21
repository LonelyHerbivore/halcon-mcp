# HALCON Knowledge MCP v1 — 已确认决策（冻结基线）

最后确认日期：2026-10-21。用户明确选择的方案优先于一般工程建议。

| 维度 | 决定 |
| --- | --- |
| 核心用途 | 为 AI 提供 HALCON 官方知识，而非代码执行 |
| 形态 | 通用独立本地 MCP，面向其他用户发行 |
| 技术栈 | Python MCP Server，SQLite FTS5 |
| 支持 HALCON | 24.11.x |
| 算法接口语言 | 仅 HDevelop |
| 知识范围 | MVTec 官方 Operators、HDevelop 示例、官方技术指南 |
| 资料检索 | 本地优先；官方在线链接/查询按需补充 |
| Embedding | 明确不需要 |
| MCP 传输 | stdio |
| Agent 指导 | 服务使用说明 + Tool descriptions + 可查使用指南 |
| 客户端集成 | 不自动检测、不自动修改；只提供 README/终端命令 |
| 发行 | Windows Setup.exe，Inno Setup 6 |
| 安装位置 | 用户自由选取单一根目录，所有文件归其子目录 |
| 安装范围 | 所有 Windows 用户，管理员执行安装 |
| 知识库 | 所有用户共享同一份只读索引，管理员更新 |
| 运行数据 | 不同 Windows 账户隔离日志/缓存 |
| 第一版禁止 | HDevelop 执行器、自动调试、个人项目扫描、WebCodex 专属适配 |

## 已做的环境观察（仅开发机，不作为通用路径）
- `D:\Halcon MCP`：可访问；作为开发根目录。
- `F:\Inno Setup 6\ISCC.exe`：存在。
- `F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`：当前 HALCONROOT。
- 已观察到 Operator HTML、本地 help、PDF 文档、官方 HDevelop examples；安装器仍必须在每台用户电脑上重新检测。

## 决策带来的实施约束
- “所有文件同一根目录”与“普通用户不得修改程序或索引”同时成立，需细粒度 ACL；不得把共享根目录开放给 Everyone 修改。
- 共享索引管理员更新；使用中不能破坏当前只读会话。
- 文档准确性必须与 HALCON 24.11 本机实际资源匹配。在线更新只作补充，不可覆盖本机版本事实。
- 若安装位置位于受 Windows 保护的系统目录，权限检查必须明确告知而非静默失败。

## 非阻塞实现假设（可以在测试中调整）
- Python 冻结/打包工具可在实现阶段通过实际兼容性试验选择；不把构建工具偶然选择固化为产品要求。
- Index schema、具体 Tool 参数可在 docs/mcp-interface.md 的契约下细化，但不可背离上述产品边界。
