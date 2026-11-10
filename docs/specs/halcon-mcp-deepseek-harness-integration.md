# HALCON MCP — DeepSeek Harness 官方 MCP Client 全局接入

> 状态：2026-11-10 需求修订（替代原“Manager 必需”的 #42 版本）；实现分支 `integration/deepseek-harness-42`。目标：Windows Setup.exe 将 Knowledge MCP 与 Runtime MCP 接入 DeepSeek Harness（DSH）。本规格以**已发布、已实测的官方 `@deepseek-ai/dsh-mcp-client`**为必要组件；MCP Manager 仅为未来可选的图形管理能力，**不作为安装、验收或关闭工单的前置条件**。

## 背景与已验证依据

- 幻16 DSH `0.2.2-rc.1` 的 Web 和 TUI Profile 均配置了官方 `@deepseek-ai/dsh-mcp-client`；现有 FastCtx 通过此插件的 stdio 配置接入，无需 Manager。
- `@deepseek-ai/dsh-mcp-manager@0.2.2-rc.1` 在已检查的包源中返回 404，且当前 DSH CLI 无可用的独立 Manager Settings 写入命令。无需等待 Manager 才能实现 MCP 接入。
- 本项目已通过官方 `dsh plugin --profile <profile> add <本地 Bundle>` 挂载两个官方 MCP Client 实例。隔离 DSH Web Host 内的 `get_operator('threshold')`、`validate_hdevelop`、`run_hdevelop` 实际调用均成功（`Smoke=42`），且官方 CLI 卸载验收成功。详见 `docs/runtime-acceptance/DSH-integration-2026-11-10.md`。
- 用户明确决定采用此正式接入方案。原 Spec 中所有“必须先安装/激活 Manager”“必须使用 Settings 保存”的条款由本修订取代；历史设计及调查证据保留在验收文档和 Git 历史。

## 目标与用户体验

1. Setup.exe 的 DSH 选项下提供四个独立可多选的 Profile：`web`、`desktop`、`headless`、`dsh-tui`。唯一已初始化的 Profile 自动勾选；多个已初始化 Profile 要求用户明确选择；未初始化 Profile 不自动创建。未选中 DSH 或静默安装时不修改 DSH。
2. 在开始复制文件前检查已勾选的 Codex / Claude Code / DeepSeek Harness 是否仍在运行（含 Node.js 承载的 DSH）；检测到运行进程时阻止下一步并提示退出后重试。勾选 DSH 时提前校验 `dsh --version`，**最低要求 DSH 0.2.0 系列**（含已发布的 0.2.0-rc.*）。随后检测目标 `DSH_HOME`、Profile 及**官方 MCP Client 就绪状态**；已安装则复用，缺失时通过目标版本支持的官方插件流程安装，异常显示具体原因。
3. 官方 Client 为连接组件；各 Profile 使用独立的受管 Bundle：`web` 为兼容既有安装保持 `dsh/halcon-mcp-bundle`，其它 Profile 使用 `dsh/halcon-mcp-<Profile>-bundle`。使用官方 DSH CLI 分别挂载/移除，Bundle 内按官方 Client 格式添加两个 stdio 实例：
   - `halcon`：本安装根 `halcon-mcp.exe serve`。
   - `halcon-runtime`：本安装根 `halcon-mcp.exe runtime serve`；环境包含已验证的 `HALCON_MCP_RUNTIME_PYTHON`。
4. 先验证注册，再将共用的 HALCON Development 指导词写入实际 `$DSH_HOME/AGENTS.md` 的成对 `halcon-mcp` 标记区块。升级覆盖旧完整区块，保留区块外文本、编码/BOM、换行和权限；损坏标记拒绝修改。
5. 原用户其它 MCP、Bundle、凭据及 Profile 原样保留。**禁止重写用户 Profile 的整份 `cordis.patch.yml` 或覆盖现有 Server 列表**。外来同名服务及非本安装根归属的 Bundle 必须拒绝接管。
6. 安装、重装、升级、卸载、失败重试均有阶段回执和可复核证据；`dsh-sync` 失败时在安装根 `logs/dsh-sync-error.txt` 写入具体错误，并摘录到 `agent-registration.txt`，以便区分 CLI 缺失、Profile 缺失、版本错误、冲突或插件安装失败。只卸载本安装根记录且可验证的自有 Bundle 与指导词，不卸载 DSH 应用及官方 Client。
7. 四种受支持 Profile 统一按 DSH Home + Profile 保存独立的归属、Bundle 哈希、升级与卸载状态；卸载整个安装根时依次移除自有 Profile，只有最后一个同 Home 的受管 Profile 删除成功后，才移除共享 `AGENTS.md` 标记区块。`desktop` 必须使用桌面版内置的官方 `dsh.cmd`（不使用 npm CLI 的 `--dump-config`），注册后校验 Profile 包清单与 Bundle 链接；实际桌面 Host 工具调用另行验收。`headless`、`dsh-tui` 必须已存在对应 Profile。
8. HALCON Knowledge/Runtime 隔离、stdio 纯协议、官方资料授权及 Codex/Claude Code 接入继续保持。

## 设计与所有权决定

1. **组件顺序**：官方 `dsh-mcp-client` 就绪 → 官方 `dsh plugin` CLI 注册 HALCON Bundle → 检查组成配置 → 管理全局指导词 → 验证并写回执。检查 Manager 可作为诊断信息，但不能阻断 Client 路线。
2. **官方 Client 缺失**：通过官方支持的安装/激活流程解决；本项目不提供自制/第三方客户端替代。若已安装的官方 Client 可用，不重装。卸载 HALCON 时保留官方 Client，即便其最初由安装流程添加。
3. **受管 Bundle**：每个目标 Profile 独立生成 `package.json`、`cordis.patch.yml` 并调用官方 DSH CLI `plugin add/remove`。不直接编辑目标用户 Profile 的 YAML 或 JSON；CLI 成功后核验链接和组成配置；Desktop 不支持 CLI `--dump-config`，须核验包清单与链接并等待桌面端重新启动后实测。静态校验只证明已配置。
4. **归属与变更**：记录安装根、目标 DSH Home/Profile、原始用户上下文、指导词路径、生成 Bundle 文件哈希及启动参数/Runtime 路径；升级前核验归属与文件内容。用户改写受管 Bundle、外来同名、Profile 替换均安全拒绝。重试不得删除新出现的外来 Bundle。
5. **安装和升级**：原根升级可替换自己管理的 Bundle 并更新 Runtime Python 路径；重复执行幂等；插件添加失败时仅在能够证明清理安全时回滚。卸载失败保留可恢复的归属记录与必要源文件。
6. **部分失败**：Runtime Python 未就绪时 Knowledge 仍可接入，回执标记 `bootstrap_missing`；全局指导词失败不撤销已成功的 MCP 注册；工具探测 `host_reload_required` 不宣称运行中 Host 已成功调用。
7. **用户和路径**：遵守现有安装器的原始用户上下文门禁，自定义 `DSH_HOME`、中文/空格路径，禁止因管理员提权写到错误用户；不新增多用户 SID/ACL 门禁或系统变量。
8. **与旧设计关系**：`dsh-probe` 的 Manager 只读探测保留为兼容性诊断；其结果不代表正式 Client 路线失败。未来有稳定 Manager 接口时可作为可选接入路径，须另立规格。

## 验收条件（#43 → #44 → #45）

### #43：官方 Client 就绪与 Knowledge 纵向接入

- [x] 在 DSH `0.2.2-rc.1` 隔离 Profile 中核验版本、Home、Profile、官方 Client 依赖与实际包版本；缺失时按宿主版本通过官方 CLI 精确安装，失败安全报错，版本冲突拒绝覆盖。
- [x] 独立 DSH 选项、当前版本官方 CLI Bundle 注册及对外来同名的安全拒绝已实现。
- [x] 在隔离 Web Host 中实际发现、调用 `mcp__halcon__get_operator`，成功返回 `threshold`。
- [x] 合成测试覆盖 Client 缺失、包损坏、版本冲突、安装失败回执、已有同名 Server 预检；隔离真实 Host 在缺失 Client 路径下实际调用双 MCP 成功。
- [x] 源码与冻结安装向导完成所选 Agent 的运行进程检测，PowerShell 实测识别 `codex.exe` 和 Node.js 托管的 DSH；DSH 版本预检 `0.2.2-rc.1` 通过，`0.1.x` 拒绝；失败时生成独立错误回执。
- [ ] 真实 Setup.exe 在另一台目标电脑上的进程检测、最低版本、客户端缺失安装、原始用户身份、Profile 及失败回执仍待授权验收。

### #44：Runtime + 全局指导词

- [x] 通过同一 Bundle 注册 `halcon` 和 `halcon-runtime`，Runtime Python 明确传入，并用官方 CLI 校验组成配置。
- [x] 版本化 `AGENTS.md` 标记区块、幂等更新及非托管文字保护已有自动化测试。
- [x] 隔离 DSH Host 实际调用 `validate_hdevelop` 与 `run_hdevelop`，输出 `Smoke=42`。
- [x] 在隔离 DSH Profile 中验证 `$DSH_HOME/AGENTS.md` 标记指导词和官方 `dsh-agent-instructions` 插件均已挂载。
- [ ] 从**新建 DSH 会话**核对指导词实际进入模型上下文，以及真实安装器执行后的双 MCP 状态与用户身份。

### #45：安装、升级、卸载与发行验收

- [x] 合成 Profile 覆盖重复注册、外来同名、受管 Bundle 修改拒绝、卸载恢复；官方 CLI 实测重复注册、Runtime Python 路径迁移/恢复和自动卸载通过。
- [x] 冻结发行、真实 HALCON Worker、Inno Setup 编译通过；2026-11-10 自动化回归 `1205 passed, 20 skipped`（旧并发门禁自测另行处理）。
- [ ] 真实 Setup.exe **首次安装 → 双工具调用 → 重装 → 升级 → 卸载**；确认其它 MCP 和官方 Client 均保留、指导词正确清理，失败路径有回执。实际现场执行需单独授权。
- [ ] 完成最终代码审查及跨客户端回归，按真实证据分别标记 PASS/FAIL/UNVERIFIED；未完成不关闭对应 Issue。

## 明确不做

- 不要求安装 `@deepseek-ai/dsh-mcp-manager`，不以 Manager/Settings 可用性阻断官方 MCP Client。
- 不安装自制或第三方 MCP Client，不全量覆写用户 Profile，不删除外来同名 MCP。
- 不自动升级 DSH 软件、不修改 HALCON 安装及版权资料、不新增系统服务/变量。
- 未经授权不运行真实 Setup.exe、不改实际 Web/TUI Profile、不重启用户正在运行的 DSH。

## 交付顺序

#43 完成官方 Client 预检/缺失处理 → #44 完成双服务与指导词真实会话验证 → #45 完成安装器真实生命周期与发行验收。已通过的隔离 Host E2E 作为回归门禁复用。三票验收结束后再关闭总规格 #42。
