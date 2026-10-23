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
| 安装范围 | 管理员执行安装；多用户隔离的自动化验证**已永久移除**（2026-10-23） |
| 知识库 | 只读索引，管理员更新 |
| 运行数据 | 用户目录按约定分开，但**不做** SID/ACL 自动化验收（见下方 2026-10-23 决策） |
| 第一版禁止 | HDevelop 执行器、自动调试、个人项目扫描、WebCodex 专属适配 |

## 已做的环境观察（仅开发机，不作为通用路径）
- `D:\Halcon MCP`：可访问；作为开发根目录。
- `F:\Inno Setup 6\ISCC.exe`：存在。
- `F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`：当前 HALCONROOT。
- 已观察到 Operator HTML、本地 help、PDF 文档、官方 HDevelop examples；安装器仍必须在每台用户电脑上重新检测。

## 决策带来的实施约束
- 共享索引由管理员更新；更新时**不能破坏**正在进行的只读会话（见 M4 的版本指针发布）。
- 文档准确性必须与 HALCON 24.11 本机实际资源匹配。在线更新只作补充，不可覆盖本机版本事实。
- 安装位置权限属部署环境责任；程序遇到不可写/不可读时给明确错误而非静默失败，但不自行修改系统 ACL。

## 2026-10-23 决策变更：永久移除 Windows 多用户 / SID / ACL 验收

**用户决策（本条覆盖上一条优先级调整中「G0 仍是发布前必须完成项」的部分）**：

1. 永久移除 Windows 多用户 / SID / ACL 测试，以及所有相关的**阻塞门禁**（含原 G0 双账户门禁）。这些内容不再出现在计划、实现或验收矩阵中。
2. 相应代码与测试已删除：`security/acl.py`、`security/probe.py`、`security/cross_user.py`、`scripts/g0_cross_user.py`、`tests/test_g0_cross_user.py`、`tests/test_security_probe.py`、`tests/test_probe_path_safety.py`、`tests/test_sqlite_readonly_acl.py`、`docs/g0-cross-user-verification.md`，以及 `scripts/check.sh` 的 `acl-probe` 步骤。
3. v1 的安全范围收缩为用户可接受的最小集合：基本文件/路径安全（官方源根边界、拒绝路径穿越与重解析点）、官方源目录只读、stdio stdout 纯协议、请求大小/页数/超时上限、准确的状态披露与结构化错误。
4. **未经真实验证的安全能力必须明确标注 UNVERIFIED**。删除测试不等于获得安全证明；不得在任何文档、README 或提交说明中声称多用户隔离、ACL 保护或跨用户隐私「已验证/已通过」。
5. 该决策不改变其余冻结范围（HALCON 24.11.x / HDevelop、MVTec 官方资料、SQLite FTS5、stdio、单安装根、手动接入）。安装器仍可按管理员安装发布，但安装后的权限模型属于部署环境责任，不在本项目自动化验收内。

## 2026-10-23 优先级调整（历史记录，部分被上条覆盖）

用户曾要求优先获得可用的 HALCON MCP 查询能力，允许在 G0 证据完成前推进 M1–M3。该调整的阶段阻断含义已被上条决策取代；其中「保持基本路径安全、只读资源边界、stdio 输出纯净、请求限额和状态披露」仍然有效。

## 非阻塞实现假设（可以在测试中调整）
- Python 冻结/打包工具可在实现阶段通过实际兼容性试验选择；不把构建工具偶然选择固化为产品要求。
- Index schema、具体 Tool 参数可在 docs/mcp-interface.md 的契约下细化，但不可背离上述产品边界。
