# HALCON MCP 统一安装根与 Agent 全局注册

## Problem Statement

用户安装 HALCON Knowledge MCP 与 HALCON Runtime MCP 后，发现两者的安装路径和接入方式不一致，容易形成重复安装、路径漂移和客户端配置混乱。当前发行包虽然由同一个可执行文件提供 `serve` 与 `runtime serve` 两个入口，但安装向导没有让用户选择 Agent，也没有把两个入口作为一组全局 MCP 注册。

## Solution

安装包使用一个用户选择的安装根，Knowledge MCP 与 Runtime MCP 共用该根和同一个 `halcon-mcp.exe`。安装向导增加 Agent 多选，让用户选择要注册的客户端。对每个选中的 Agent 注册两个全局 MCP：

- `halcon`：启动 Knowledge MCP
- `halcon-runtime`：启动 Runtime MCP

未选中的 Agent 保持原配置不变。安装器将注册结果和可重试命令保存到安装根，注册失败不破坏程序文件安装，并在结果中明确披露。

## User Stories

1. 作为 HALCON 开发者，我希望 Knowledge MCP 与 Runtime MCP 位于同一安装根，以便升级、迁移和排查时只需管理一个目录。
2. 作为 HALCON 开发者，我希望两个 MCP 共用同一个发行版可执行文件，以便避免重复分发和路径漂移。
3. 作为安装用户，我希望在安装向导中选择要配置的 Agent，以便只修改我实际使用的客户端。
4. 作为安装用户，我希望选择 Codex 后自动获得全局 `halcon` MCP，以便所有项目都能使用 Knowledge MCP。
5. 作为安装用户，我希望选择 Codex 后自动获得全局 `halcon-runtime` MCP，以便按需使用 Runtime MCP。
6. 作为安装用户，我希望选择 Claude Code 后自动获得全局 `halcon` MCP，以便所有 Claude Code 项目都能使用知识查询。
7. 作为安装用户，我希望选择 Claude Code 后自动获得全局 `halcon-runtime` MCP，以便所有 Claude Code 项目都能使用运行服务。
8. 作为安装用户，我希望不选择某个 Agent 时其配置保持不变，以便安装过程不产生无关副作用。
9. 作为安装用户，我希望安装器以当前登录用户上下文写入用户级客户端配置，以便注册结果属于实际使用 Agent 的账户。
10. 作为安装用户，我希望客户端命令不可用时安装仍能完成，以便先使用程序，再按回执手动补注册。
11. 作为安装用户，我希望看到每个注册动作的成功或失败状态，以便知道哪些 Agent 已完成接入。
12. 作为安装用户，我希望安装根保存完整接入命令，以便复核或重新执行。
13. 作为升级用户，我希望既有安装根、配置、索引和运行记录继续保留，以便升级不丢失本地知识数据。
14. 作为升级用户，我希望升级后的客户端命令指向当前安装根，以便不会继续启动旧版本可执行文件。
15. 作为卸载用户，我希望卸载时明确披露客户端注册仍可能存在，以便我可以按需清理客户端条目。
16. 作为维护者，我希望 Knowledge MCP 的七工具契约保持不变，以便现有只读客户端继续工作。
17. 作为维护者，我希望 Runtime MCP 继续通过独立的 `runtime serve` 入口启动，以便保留显式执行边界。
18. 作为维护者，我希望安装器不会把 HALCON 官方资料、商业组件或运行库打入安装包，以便保持许可证边界。
19. 作为维护者，我希望静默安装不使用默认勾选项隐式修改客户端配置，以便无人值守安装保持可预测。
20. 作为验收者，我希望在隔离测试账户中验证两个 Agent 的全局配置和两个 MCP 的启动，以便区分静态证明与真实客户端证据。

## Implementation Decisions

- 保留 ADR-0001 的 Knowledge/Runtime 分离：两个 MCP 继续是两个客户端条目，但共享安装根和发行版可执行文件。
- 安装器向导提供 Agent 多选。初始支持 Codex 与 Claude Code；其他 Agent 需要新增适配器后再加入选项。
- 每个选中的 Agent 都注册 `halcon` 与 `halcon-runtime` 两个条目。
- Knowledge MCP 的启动参数为 `serve`；Runtime MCP 的启动参数为 `runtime serve`。
- Codex 使用其默认用户级 MCP 注册命令；Claude Code 使用用户范围注册命令。
- 注册命令在原始用户上下文执行，避免管理员安装进程把用户级配置写入错误账户。
- 注册命令失败只影响对应客户端接入状态，不回滚已安装程序、配置或索引。
- 安装根保存完整命令、选择结果和注册状态，作为安装回执。
- CLI 的 `setup` 只负责发现 HALCON、写配置、建索引、自检并输出命令；客户端自动注册属于 Setup.exe 的向导流程。
- 升级继续沿用稳定 AppId 和既有数据保留策略；程序命令必须指向当前安装根。
- 静默安装跳过 Agent 注册，避免在没有用户选择的情况下修改客户端配置。
- 不引入统一合并服务；Runtime 的执行权限和 Worker 生命周期继续与 Knowledge MCP 分离。
- 不改变 HALCON 源目录只读边界、索引发布机制、stdio 纯协议约束和现有安全范围。

## Testing Decisions

- 测试以外部可观察行为为主，不绑定 Inno Pascal 的内部实现细节。
- 安装器静态测试核对：单一安装根、两个 MCP 命令、Agent 选择函数、原始用户上下文标志、静默安装跳过注册。
- Python 命令契约测试核对四条命令、服务名、启动参数和同一可执行文件路径。
- 初始化测试核对 JSON 与 stderr 输出包含 Knowledge/Runtime 两组命令，且 stdout 在非 JSON 模式保持纯净。
- CLI 回归测试复用现有 `tests/test_cli.py`、MCP stdio 和工具契约测试，确认七工具与 Runtime 入口未退化。
- 安装器编译测试使用现有 Inno Setup 构建流程；不把“成功编译”当成真实客户端接入通过。
- 隔离账户安装验收运行真实 Setup.exe，分别选择 Codex、Claude Code、两者和空选择，检查客户端列举结果与两个 MCP 的启动。
- 失败场景覆盖缺少客户端命令、注册命令非零退出、静默安装、升级到已有安装根和卸载后的残留配置披露。
- 真实客户端写入、清洁机安装/升级/卸载、签名和杀软行为在取得环境与授权前标记 `UNVERIFIED`。

## Out of Scope

- 新增第三方 Agent 适配器。
- 合并 Knowledge MCP 与 Runtime MCP 为一个服务或一个 MCP 名称。
- 修改 HALCON 安装内容、系统环境变量、Windows ACL 或多用户隔离策略。
- 自动删除用户已有的同名 MCP 配置；冲突处理只做明确报告和可复核命令。
- 在没有用户选择的静默安装中猜测 Agent 并写入配置。
- 运行 Setup.exe、修改真实客户端配置或执行清洁机验收，除非用户单独授权。
- WebCodex、远程 HTTP MCP 和客户端 UI 集成。

## Further Notes

- 当前代码已有初版实现：安装根统一、Agent 多选、四条接入命令和静态/单元回归已完成。
- 规格发布后仍需做双轴代码审查，并在授权测试环境完成真实客户端注册验证。
- Codex 与 Claude Code 的“全局”语义以各自客户端当前 CLI 文档为准；版本差异必须在安装日志中披露。
- 当前项目的 M12 Golden 人工审核和 M14 会话准备仍按既有计划独立推进。
