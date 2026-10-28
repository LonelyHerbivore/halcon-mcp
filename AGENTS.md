# AGENTS.md — HALCON Knowledge MCP

本文件是 D:\Halcon MCP 项目的 AI 开发强制约束。开发前先阅读 README.md、docs/decisions.md 以及与任务相关的 docs 文档。

## 项目目标
构建面向其他 HALCON 开发者的 **独立、本地、通用** HALCON Knowledge MCP v1：为 Agent 按需提供 HALCON 24.11 官方算子签名（仅 HDevelop）、官方 HDevelop 示例和官方技术指南/链接。MCP 通过 stdio 通信，Python 实现，Windows Setup.exe 发布。

## 已冻结决策（不可擅自改动）
- v1 **仅支持 HALCON 24.11.x + HDevelop**，不提供 C#、Python、C++ 算子签名。
- 仅索引 MVTec 官方算子、官方范例、官方技术指南；不扫描用户自有项目、不纳入第三方教程。
- 本地优先，官方在线链接按需补充；不使用 Embedding / 向量数据库。SQLite FTS5 及结构化索引即可。
- MCP 提供明确的工具描述、Server Instructions，以及可通过 Tool 读取的 AI 使用指南；不得仅依赖客户端转发 MCP Resources 或 Prompts。
- 不做 HALCON 程序执行、调试、图像推理、代码修改等功能（v1 范围外）。
- stdio 通信；严禁日志/安装输出污染标准输出（stdout 仅 MCP 协议消息，日志走 stderr/受控文件）。
- 发行 Windows Setup.exe，使用本机 F:\Inno Setup 6\ISCC.exe（构建器可配置，不写死在公开产物内）。
- 安装时发现 HALCON 版本、官方资源位置，缺失时询问用户指定；用户自行选择安装根目录。
- 所有文件都在**同一安装根目录的子目录**中；知识索引只读、由管理员更新；程序不做 Windows 多用户/SID/ACL 的自动化验证（用户决策 2026-10-23，见 docs/decisions.md）。
- 绝不自动检测、注册或修改 Codex / Claude Code / WebCodex 配置；README/终端仅提供手动接入示例。
- 程序安装包不得夹带 MVTec 商业组件、受限官方文档或授权数据。用户本机合法安装资料仅建立符合授权的索引；版权边界见 docs/knowledge-sources.md。

## 本机开发范围
- 唯一默认项目根目录：D:\Halcon MCP；源码、脚本、测试产物、构建、日志统一使用该目录下的子目录。
- HALCON 24.11 本机参考实例：F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady；只能作为开发机检查结果，不能写死为其他用户的安装位置。
- 不向 C 盘放任何项目文件、缓存、测试结果；无关目录只读，禁止修改用户现有 HALCON 安装内容。
- 未经用户明确要求，不运行 Setup、不安装软件、不更改系统环境变量/ACL、不注册 Agent 客户端。
- 优先使用 Git Bash / POSIX Bash，避免将 PowerShell 当作默认后台。

## 工程实现原则
1. 分离 cli、mcp server、discover、index、reader、packaging；主程序与安装器不得紧耦合。
2. 源目录只读；索引增量更新、可恢复且幂等。工具输出带官方来源路径/URL、版本和截断信息。
3. 精确算子名称查询高于模糊匹配；不得凭检索结果推断 HALCON 签名。
4. 文件查询需限制在确认的官方资源根目录；拒绝路径穿越、符号链接逃逸；限制查询大小、页数、超时。
5. 本地索引含版本信息；不混入不兼容的新版本内容；网页链接可能不可访问，退化成离线查询。
6. 文件/路径安全以**程序自身可保证**的范围为准：官方资源根边界、拒绝路径穿越与重解析点、只读源目录、请求大小/页数/超时上限、stdio 输出纯净。**不做** Windows 多用户 / SID / ACL 的自动化测试或验收门禁（用户决策 2026-10-23）；任何未经真实验证的安全能力必须标注 **UNVERIFIED**，不得因删除这些测试就宣称其已安全。
7. 管理员索引更新不能影响现有读取者：离线构建新索引 → `integrity_check` → 发布到 `versions/` 新文件 → 原子切换 `current.json` 指针。Windows 不允许替换正被只读连接打开的文件，因此**禁止**直接 `os.replace` 覆盖数据库；切换失败必须回滚并明确报告，不能损坏现有索引。
8. Python 依赖版本锁定、格式化/静态检查、单元与集成测试、安装/卸载/升级回归测试。
9. 任何实现不得扩大用户确认的 v1 功能范围；有架构冲突时先指出风险并记录文档，再选择保守方案。

## 当前开发优先级（2026-10-24 更新）
- **M1–M6 已完成**：资源发现、算子签名解析、SQLite FTS5 索引、官方示例/指南读取、七个 MCP 工具、索引版本化发布与并发更新恢复，以及 Setup.exe 安装/升级/卸载与安装后自动初始化。
- **M7 已完成**：Python 原生 HDevelop XML 生成器（`src/halcon_mcp/writers/`）、CLI `hdev new|check`、`halcon_usage_guide(topic="generating")` 生成指南与 `read_example` 的原始 XML/展开代码区分。详见 `docs/runtime-acceptance/M7-development.md`。
- **M8 已完成**：Python HDevEngine 可行性探针（T8-1..T8-4、G8），见 `docs/runtime-acceptance/M8-development.md`。
- **M9 已完成**：真实脚本执行与结果采集（`validate_hdevelop` / `run_hdevelop` /
  `get_run_variables`、Worker 子进程、超时/取消/重启/清理、隔离副本常量改写）。
  执行能力以**独立可选 Runtime MCP**（`halcon-mcp runtime serve`）形式出现，与只读
  知识 MCP 进程/权限分离；契约见 `docs/runtime-mcp-interface.md`，报告见
  `docs/runtime-acceptance/M9-development.md`。
- **M10 / M10.1 已完成**：统一对象检查（`inspect_runtime`：HTuple/Image/Region/XLD）与
  Region×Image 灰度/颜色统计（mean/stddev/variance/min/max/range/valid_pixel_count，
  可选 percentiles/histogram/entropy），以及 `release_runtime_objects`。Runtime MCP
  现为五工具；引用只在 Worker 进程内有效。报告见
  `docs/runtime-acceptance/M10-development.md`。
- **M11 已完成**：Agent Viewport 的独立复验确认 viewport 功能面通过；Runtime
  相关测试、真实 HALCON E2E 与 stdio 纯协议验证均有现场证据。门禁中的 `.venv`
  packaging extra 差异与预存测试问题单独记录，不改变 M11 功能判定。
- **M12、M13 已由项目负责人于 2026-10-28 正式宣布 PASS**：M12 的参数实验/
  Golden 机制与 M13 的知识查询批量化、procedure 来源核验按现有验收证据结案。
  M12 的 Golden 人工审核、M13 的真实 Agent token/费用测量仍作为后续风险记录，
  不影响本次项目状态判定。下一步进入 **M14（Session Readiness）**。

## Orca使用策略
承担 Orca 协调、派单、监督或交接职责时，先读 `docs/agents/orchestration.md`。
Issue #17 的固定算子分片票执行双角色门禁：每票一个 Claude Code Worker 实施、
一个独立 Claude Code Reviewer 审查；#18 集成完成后最多并行 6 个分片票。
Reviewer 发现问题时可直接在其独立审查工作树修复，并负责派生 subagent
进行二次复核；可重复“修复 → subagent 复核”直到明确 `review_passed`。
只有协调者核验 Reviewer 或其复核链明确 `review_passed` 后，才可关闭对应票。

## M7 生成规范（强制）
- HALCON 24.11 的 `.hdev` / `.hdvp` 是 UTF-8 XML：语句进 `<l>`、注释进 `<c>`（**非空注释文本必须以 `*` 开头**；空 / 纯空白 `<c>` 实测可加载，无需补星号），文本按 XML 规则转义。
- **禁止**把纯文本 HDevelop 语句改名为 `.hdev`；也不得为这种写法提供旁路。生成一律走 `halcon_mcp.writers.hdevelop` 或 CLI。
- 执行入口是名为 `main` 的 procedure；`.hdvp` 只能被 `import` / `-p` 引用，**不能直接当脚本执行**，验证必须用 driver（import + 真实调用一次，只 import 不解析库内 body）。
- 外部调用名取库文件**主文件名（stem）**，不是文件内 `<procedure name>`；二者应保持一致。
- 结构检查（`halcon-mcp hdev check`）**不等于**验证：它不判定算子调用合法性，也不判定算法正确性。没有 `hrun.exe -b -P` 退出码 0 与变量输出，就不得在任何文档/报告/提交说明里写「已通过 / PASS」，只能写「未在 HALCON 运行过」；HALCON 不可用时标 SKIP/UNVERIFIED。
- 旧七工具契约、只读边界与 stdio 纯净性不得因生成能力退化。

## M9 执行规范（强制）
- 执行只经 `halcon-mcp runtime serve|run|validate|variables` 或
  `halcon_mcp.runtime`；旧知识 MCP（`serve`）绝不导入 `halcon`、绝不执行 `.hdev`。
- Worker 必须注册 `HDevOperatorBase` 实现并覆盖基类声明的全部 17 个 `dev_*`；
  `dev_close_window` 必须真正 `close_window` 并置空（M8 N1：只记录会按窗口滞留内存）。
- `execute()` 失败后**禁止**读 iconic（会触发原生访问违例）；失败路径只读控制变量。
- 路径一律 `resolve()` 成绝对路径再执行：HALCON 会改变进程 CWD（M8 D1 / N2），
  相对路径失败必须归因为 `cwd_dependent_path`，不得混同 `program_missing`。
- 改常量只能在隔离目录的临时 XML 副本里改；执行前后都要核对用户原文件 SHA-256。
- 超时/取消必须结束**整棵** Worker 进程树，并保证下一次运行能拉起新进程。
- 未真实执行过的脚本不得声称通过；HALCON 不可用时标 SKIP/UNVERIFIED。
- 保留的安全范围仅限：路径边界（官方源根内）、拒绝路径穿越/重解析点、只读官方源目录、查询大小/页数与超时上限、stdio stdout 纯协议、结构化错误与准确的状态披露。
- **永久移除**：Windows 多用户 / SID / ACL 的自动化测试与一切相关阻塞门禁（用户决策，2026-10-23）。不再有 G0 双账户门禁。相应安全能力一律标注 **UNVERIFIED**，不得宣称已验证。
- 任何涉及真实账户、系统 ACL、安装器或提权的操作仍需事先授权；开发 Agent 不得借范围调整扩大权限范围，也不得运行 Setup.exe 或修改 HALCON 安装内容。

## M10 对象检查规范（强制）
- 对象引用**只在 Worker 进程内存**里有效：`run_hdevelop` 必须由调用方用
  `capture_iconic` / `capture_control` 显式声明要留什么，不允许默认全留（占内存）。
  失效原因必须区分 `released` / `evicted` / `worker_restarted`，不得笼统报「失败」。
- 请求不适用的指标时**返回 `allowed_metrics`**，不得编造结果；不得为单个属性新增 MCP 工具。
- `intensity` / `min_max_gray` / `gray_histo` / `entropy_gray` 都忽略 Image Domain：
  `domain_policy=intersection` 必须由本模块显式 `intersection(Region, get_domain(Image))`。
- `stddev` 是 HALCON 的 Deviation（总体标准差，除以 N），`variance = stddev²`，N=1 时为 0。
- 多通道图像必须显式 `channel` 或 `'all'`，**禁止**默认把 RGB 混成灰度。
- `gray_histo` 对 real/uint2/int2/int4 是 256 档量化结果，必须标 `quantized`；
  `entropy_gray` 类型不支持时必须按对象返回结构化错误，不得整批失败。
- 空 Region / 无有效像素：指标为 `null` + 说明，不得把 HALCON 的 `0.0` 当真实均值。
- 任何分页/字节/时间预算裁剪都必须写进 `budget`（`bytes_truncated` / `trimmed` /
  `dropped_for_budget`），不得静默截断。

## 开发步骤与交付
- 实施顺序：M0 基础 → M1 资源发现 → M2 索引/Reader → M3 七工具 → **M4 索引发布与恢复（已完成）** → **M5 Setup（已完成）** → M6 回归发布。
- 每次修改应明确改动文件路径、验证结果、已知风险；不要声称未运行的测试已通过。
- 接口行为与验收见 docs/mcp-interface.md、docs/acceptance.md；安装行为见 docs/installer-security.md。

### Issue tracker

Issues and specs use GitHub Issues in LonelyHerbivore/halcon-mcp.
Before ticket operations, read `docs/agents/issue-tracker.md`.

### Domain docs

Single-context layout: root `GLOSSARY.md` and `docs/adr/`.
Before domain exploration, read `docs/agents/domain.md`.
