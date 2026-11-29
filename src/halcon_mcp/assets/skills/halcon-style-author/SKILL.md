---
name: halcon-style-author
description: MANUAL-ONLY：仅用户显式请求提炼、列出或切换 HALCON 代码风格时使用，创建经逐条确认的 profile 并选用于项目。
disable-model-invocation: true
---

守卫：先核对本次用户是否显式请求提炼、列出或切换风格；无用户显式请求则立即中止，不写文件。自动开发任务只使用 halcon-style-develop；请用户亲自调用本 skill 后再管理 profile。

# HALCON 风格管理

先确认入口、项目根目录；提炼还需用户给出参考路径和 profile 名。profile 名须匹配 `[A-Za-z0-9][A-Za-z0-9._-]*`，且没有 `..`、斜杠、反斜杠和盘符。全局库为 `~/.halcon-mcp/style/`；显式配置 `HALCON_MCP_STYLE_HOME` 时沿用该路径。

## 入口 1：提炼并确认

1. 对用户指定路径运行 `halcon-mcp style scan "<path>" --format json`，取得文件、Procedure、循环等客观指标。退出码 2 时列出 skipped 及原因，保留其余可读证据；CLI 不可用时回退 Runtime `read_hdevelop_code`，自行记录已读取范围。启发式频次只作证据，规则强度由用户确认。
2. 用 `read_hdevelop_code` 读取 Procedure 清单及关键正文，检查 `incomplete_semantic_view`，以每个 Procedure 内从 1 起的 `body_line` 定位。分页携带 `file_sha256`，文件变化后重读。受保护或不支持的文件直接跳过，列出 `password_required`、`unsupported_protection_layout`、`parse_error`、`semantic_warnings` 等实际原因；本流程无需密码，不抄受保护原文、不记密码。
3. 参照 [profile-layout.md](references/profile-layout.md) 起草 `HALCON_CODING_STANDARDS.md`。每条规则给出稳定编号、`hard` / `advisory` / `project-specific`、规则内容、`文件`（脱敏相对路径）、`Procedure`、`body_line`、频次（含分母）、置信度及理由。证据覆盖命名、结构、变量分组、单位、参数集中、原生算子与批量能力、循环语义、异常处理和显示/计算/保存分离。已跳过文件保持在覆盖缺口清单中。
4. 展示草稿，让用户逐条确认、修改或删除；只将逐条获得确认的规则纳入生效规范。存在待确认条款时停在草稿阶段。示例使用脱敏等价最小示例，保留来源坐标，清除客户名、绝对路径和凭据。
5. 写入前检查全局 `<profile>/` 和项目 `halcon-mcp/` 是否存在；分别展示会覆盖的完整路径和文件清单并取得确认。已有目录通过备份保留原件。确认后将完整 profile 写到全局库，并按参考文档生成 `metadata.json`；至少校验主文档及全部拆分文件的 SHA-256。
6. 运行 `halcon-mcp style use <profile> --dest "<项目根>"` 将完整目录复制到项目。目标已存在时先取得覆盖确认，再使用 `--force`，报告 `.bak` 备份路径；备份已存在则先请用户处理。复制后核对所有 `files` 哈希，报告 profile、version、源主文档 SHA-256（`global_sha256`）与实际目标。

## 入口 2：列出并选用

1. 运行 `halcon-mcp style list --format json`，展示 name、version、source_summary、updated_at 和 path。目录尚未创建或无 profile 时，提示用户从入口 1 建立 profile；已安装的 default 也通过同一 CLI 使用，规则正文直接读取全局 profile，保持内置资源单一来源。
2. 等待用户选择 profile 和项目根，运行 `halcon-mcp style use <name> --dest "<项目根>"`。目标存在时展示准确覆盖清单并确认后才加 `--force`，保留并报告 CLI 的 `.bak` 备份，避免静默覆盖。
3. 核对完整目录及 `files` 的 SHA-256，报告 `profile`、`version`、`global_sha256`。将这三项写入项目主文档头前，记录拷贝后主文档的哈希，并同步项目 `metadata.json` 的 `files`；全局 profile 保持原样，`origin_sha256` 保留供安装升级使用。

完成时列出：生效规则、来源覆盖与跳过原因、全局及项目文件清单、profile 版本、SHA-256 和备份路径。其余项目规则保持原样。
