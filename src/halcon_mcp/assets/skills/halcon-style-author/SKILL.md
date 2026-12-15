---
name: halcon-style-author
description: MANUAL-ONLY：仅用户显式请求提炼、列出或切换 HALCON 代码风格时使用，创建经逐条确认的 profile 并选用于项目。
disable-model-invocation: true
---

守卫：先核对本次用户是否显式请求提炼、列出或切换风格；无用户显式请求则立即中止，不写文件。仅用户显式调用或明确要求运行 halcon-style-develop 时才进入开发审查流程；本 skill 不自动链式调用 develop。请用户亲自调用本 skill 后再管理 profile。

# HALCON 风格管理

先确认入口、项目根目录；提炼还需用户给出参考路径和 profile 名。profile 名须匹配 `[A-Za-z0-9][A-Za-z0-9._-]*`，且没有 `..`、斜杠、反斜杠和盘符。全局库为 `~/.halcon-mcp/style/`；显式配置 `HALCON_MCP_STYLE_HOME` 时沿用该路径。

## 入口 1：提炼并确认

1. 对用户指定路径运行 `halcon-mcp style scan "<path>" --samples --format json`，保存原始 JSON、命令、退出码和输入文件 SHA。记录 checks 的规则来源/位置/置信度/级别、enforced_files、skipped_exempt 及全部覆盖缺口/跳过原因；退出码 1 为确定性 hard FAIL，2 为 UNVERIFIED，均保留可读证据。CLI 不可用时回退 Runtime `read_hdevelop_code`，记录实际覆盖及缺少扫描证据的原因。频次与启发式告警仅作证据，规则强度由用户确认。
2. 用 `read_hdevelop_code` 读取 Procedure 清单及关键正文，检查 `incomplete_semantic_view`，以每个 Procedure 内从 1 起的 `body_line` 定位。分页携带 `file_sha256`，文件变化后重读。受保护或不支持的文件直接跳过，列出 `password_required`、`unsupported_protection_layout`、`parse_error`、`semantic_warnings` 等实际原因；本流程无需密码，不抄受保护原文、不记密码。
3. 参照 [profile-layout.md](references/profile-layout.md) 起草 `HALCON_CODING_STANDARDS.md`。每条规则给出稳定编号、正交字段 `scope: universal | project-specific` 与 `severity: hard | advisory`、规则内容、脱敏文件/Procedure/body_line、频次及分母、置信度和理由。每条 hard 填满五要素验收卡：适用对象、满足条件、反例、所需证据、PASS·FAIL·UNVERIFIED 判定；拆成可判定原子项，模糊偏好作为 advisory。覆盖命名、结构、变量分组、单位、参数集中、原生批量能力、循环等价性、异常处理、显示/计算/保存分离；关联 style scan 原始证据、覆盖缺口与跳过原因。工程基线固定继承，用户风格单独提炼。
4. 展示草稿，让用户逐条确认、修改或删除；只将逐条获得确认的规则纳入生效规范。存在待确认条款时停在草稿阶段。示例使用脱敏等价最小示例，保留来源坐标，清除客户名、绝对路径和凭据。
5. 写入前检查全局 `<profile>/` 和项目 `halcon-mcp/` 是否存在；分别展示会覆盖的完整路径和文件清单并取得确认。已有目录通过备份保留原件。新 profile 必须包含并在主文档中索引 `templates_and_checklist.md`；无专用模板时，从已安装 default 复制当前版本的同名文件。确认后将完整 profile 写到全局库，并按参考文档生成 `metadata.json`；将模板纳入 `files`，以实际版本或该模板的 files SHA 记录 `template_source`（如 `default@6` 或 `default@<files SHA>`），校验全部文件的 SHA-256。
6. 运行 `halcon-mcp style use <profile> --dest "<项目根>"` 组合内置 engineering、inherits 依赖及选中 profile；依赖位于 `inherited/<slug>/`，主文档自动追加索引。目标已存在时沿用本次明确覆盖授权，再使用 `--force`，报告 `.bak` 路径；需要新授权或备份冲突时再请用户处理。核对组合后的全部 files 哈希、composition 中各来源快照，报告 profile/version、global_sha256 与实际目标。

## 入口 2：列出并选用

1. 运行 `halcon-mcp style list --format json`，展示 name、version、source_summary、updated_at、path、builtin 和 inherits。engineering 始终显示为 builtin 基线，取自包内统一资源；用户风格目录尚未创建时也可选用该基线，或从入口 1 建立用户 profile。已安装 default 通过同一 CLI 使用。
2. 等待用户选择 profile 和项目根，运行 `halcon-mcp style use <name> --dest "<项目根>"`。目标存在时展示准确覆盖清单并确认后才加 `--force`，保留并报告 CLI 的 `.bak` 备份，避免静默覆盖。
3. 核对完整目录及 `files` 的 SHA-256，报告 `profile`、`version`、`global_sha256`。将这三项写入项目主文档头前，记录拷贝后主文档的哈希，并同步项目 `metadata.json` 的 `files`；全局 profile 保持原样，`origin_sha256` 保留供安装升级使用。

完成时列出：生效规则、来源覆盖与跳过原因、全局及项目文件清单、profile 版本、SHA-256 和备份路径。其余项目规则保持原样。
