---
name: halcon-style-author
description: MANUAL-ONLY：仅用户显式请求提炼、列出或切换 HALCON 代码风格时使用，创建经逐条确认的 profile 并选用于项目。
disable-model-invocation: true
---

守卫：先核对本次用户是否显式请求提炼、列出或切换风格；无用户显式请求则立即中止，不写文件。仅用户显式调用或明确要求运行 halcon-style-develop 时才进入开发审查流程；本 skill 不自动链式调用 develop。请用户亲自调用本 skill 后再管理 profile。

# HALCON 风格管理

先确认入口、项目根目录；提炼还需用户给出参考路径和 profile 名。profile 名须匹配 `[A-Za-z0-9][A-Za-z0-9._-]*`，且没有 `..`、斜杠、反斜杠和盘符。全局库为 `~/.halcon-mcp/style/`；显式配置 `HALCON_MCP_STYLE_HOME` 时沿用该路径。

## 入口 1：提炼并确认

仅在用户显式调用本技能并选择提炼，或明确要求提炼时进入。列出或切换现有规范直接走入口 2。开始前先核对工具输出是否会写入日志，不能避免时只处理用户提供的脱敏副本。

1. **排版与注释习惯取证**。对指定路径运行 `halcon-mcp style scan "<path>" --samples --format json`。仅在内存中核对原始 JSON、命令、退出码、输入 SHA、schema 3 和 `r02.mode=samples`。按 `enforced_files[].procedures[].typography` 保留各写法的分布、other 和完整分母，包括偏离默认值的样本。核对 checks 的来源、位置、置信度、级别，单列 skipped_exempt、skipped 和覆盖缺口。退出码 1 核实 hard FAIL 或命令错误，2 记 UNVERIFIED，3 修复调用或资产后重试。CLI 不可用时用下一步回读并注明缺少统计证据。
2. **独立回读**。用 `read_hdevelop_code` 读取 Procedure 清单与正文，以扫描 SHA 作为 `expected_sha256`，分页沿用 `file_sha256`。按过程内从 1 起的 `body_line` 核对相邻层缩进、调用、逗号和赋值间距。人工标出阶段边界，统计阶段空行频率与注释语言、格式、密度、位置。文件变化后重新扫描和回读。检查 `incomplete_semantic_view`，跳过受保护或不支持的文件，按实际记录 `password_required`、`unsupported_protection_layout`、`parse_error`、`semantic_warnings` 等原因，不取密码或受保护原文。
3. **逐项提案**。按 [profile-layout.md](references/profile-layout.md) 在会话内起草 `HALCON_CODING_STANDARDS.md`，单列“排版与注释”。每个原子项给出编号、scope、severity、脱敏证据、各写法的出现数/分母、置信度及理由、确认状态与五要素验收卡。不一致时展示完整分布并请求用户逐项选定，禁止按多数或 default 猜测。另行提炼命名、结构、变量分组、单位、参数集中、原生批量能力、循环等价性、异常处理、显示/计算/保存分离。保留 engineering 基线。
4. **分开确认**。让用户逐条确认、修改、删除或明确搁置。决定未完成时停在草稿。搁置项标“未确认”或“样本不足”，仅作缺口。只将已确认且可解释的参数写入 `r02.json` 的 `confirmed`，不自动继承 default R02。再独立询问是否允许留存示例。优先选 3–5 段，每段 5–20 行，总预算 ≤300 行。移除客户名、绝对路径、凭据和业务标识，把脱敏相对路径、Procedure、body_line、来源说明和正文一起逐段展示，逐段批准后才可保存。未获批内容不进入文件、索引、日志或回执。只留 0–5 段，零段记录原因，省略 `examples.md`、索引和对应哈希，继续应用已确认规则。
5. **组装并校验**。分别核对全局 `<profile>/` 和项目 `halcon-mcp/`，展示目标路径与覆盖清单并取得授权，备份原件。按参考文档从干净目录组装，校验主文档索引、`origin_sha256` 及 `metadata.json.files`。无专用模板时，从已安装 default 复制 `templates_and_checklist.md`，记录实际 `template_source`（如 `default@6`）。已确认的个人规则优先于模板。用 `halcon-mcp style list --format json` 核实全局条目，校验失败立即停止。
6. **应用并复核**。运行 `halcon-mcp style use <profile> --dest "<项目根>" --json`。仅在已明确授权覆盖时加 `--force`，保留并报告 `.bak`，备份冲突时停止。按下方完成核对回读项目规范，再用 `halcon-mcp style scan "<项目根>" --format json`（不加 `--samples`）核对文件覆盖、`r02.mode=project`、逐项参数、来源、版本、适用范围与实际检查结果。未覆盖或缺少可判定样本的项记 UNVERIFIED。阶段和注释用途人工复核。这里仅验证规则应用，不启动 develop。

## 入口 2：列出并选用

1. 运行 `halcon-mcp style list --format json`，展示 name、version、source_summary、updated_at、path、builtin 和 inherits。engineering 始终显示为 builtin 基线，取自包内统一资源；用户风格目录尚未创建时也可选用该基线，或从入口 1 建立用户 profile。已安装 default 通过同一 CLI 使用。
2. 等待用户选择 profile 和项目根，运行 `halcon-mcp style use <name> --dest "<项目根>"`。目标存在时展示准确覆盖清单并确认后才加 `--force`，保留并报告 CLI 的 `.bak` 备份，避免静默覆盖。
3. 只执行下方的完成核对。尊重旧规范原有字段，不补提炼、不补示例、不自动扫描。

## 完成核对与回执

回读组合后的主文档、索引和清单，核对 `composition`、`inherited/<slug>/` 与全部文件 SHA-256。按参考文档记录项目头并重算项目清单，保留全局原件。核对模板、个人参数、获批示例与全局副本逐字节一致。缺失、多出或哈希不符时停止并报告。

汇报 profile、version、global_sha256、template_source、生效排版规则及未决项、覆盖与跳过原因、获批数量（零段附原因）、全局与项目实际文件及各自 SHA-256、目标与备份路径。只报告已授权的脱敏信息，区分应用、扫描和人工复核结果。
