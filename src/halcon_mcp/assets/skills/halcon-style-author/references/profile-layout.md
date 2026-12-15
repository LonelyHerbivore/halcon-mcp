# Profile 文档与元数据

## 主文档

主文件固定为 `HALCON_CODING_STANDARDS.md`。必填章节为概述、来源覆盖、全部 hard 规则摘要、排版与注释、最终交付文件、规则正文或拆分索引。另记获批示例数量与模板索引。规则表使用以下字段。

| 编号 | scope | severity | 规则 | 文件 | Procedure | body_line | 频次 | 置信度 | 用户确认 |
|---|---|---|---|---|---|---|---|---|---|
| R01 | project-specific | advisory | 待提炼 | 脱敏相对路径 | 过程名 | 起止行 | 出现数/采样数 | 高/中/低及理由 | 待确认 |

`scope: universal | project-specific` 描述适用范围，`severity: hard | advisory` 描述门禁级别，两者独立。每条 hard 必须为可判定原子项，并填五要素验收卡：

- 适用对象：明确文件角色、语句/输出及触发条件。
- 满足条件：可逐项核对的行为与允许的有据例外。
- 反例：至少一个具体相关失败输入或代码模式。
- 所需证据：源码坐标、官方语义、实际运行/正反例结果和快照。
- PASS·FAIL·UNVERIFIED：分别写明符合、违例、缺证的判据；不适用时附理由记 PASS。

用会话内的原始 `style scan` JSON 和回读快照核实命令、退出码、扫描 schema、输入 SHA、checks、enforced_files、skipped_exempt、skipped。原始 JSON 可能含绝对路径、Procedure、变量前缀与诊断。不要重定向到文件、记录原文日志或把原始 JSON 塞进 profile。工具输出会被持久化时先用用户提供的脱敏副本，无法安全处理时暂停该部分。持久化证据只写获准的脱敏统计、覆盖与缺口，未经批准的坐标、摘要、文件哈希也不得引用。可用无来源信息的汇总编号关联规则。受保护、豁免、未读样本单列，不作分母。

主文档达到 400–500 行时按实际长章节拆分，硬上限 1000 行。拆出正文放 `standards/`，主文档保留上述必备项及“相对路径 / 适用场景 / 一行说明”索引；仅按需要建立文件。

## 排版与注释（必填）

在每个 Procedure 内先统计，再按同一口径累加出现数与分母。逐项列出所有写法及频次、证据范围、置信度和理由、采用值或缺口。保留 `other`，必要时回读还原长尾。遇到混用时，向用户展示分布及例外，询问采用哪种、是否分范围或暂不启用。不得将 `passed=null` 解释为零次通过。

| 原子项 | 取证方式与分母 |
| --- | --- |
| 缩进宽度、Tab | `typography.indent` 是前导宽度/非空物理行。回读可配对块，逐个比较直接块体与起始行，按宽度差/可靠层级样本计，另列含 Tab 行/非空物理行。顶格行的众数不能代表层宽，配对不明、续行及 Tab 列宽不明单列。 |
| 调用间距 | `call.distribution` 各值/`call.total`，核对语句首算子、过程和控制关键字，排除表达式内嵌函数。 |
| 逗号、赋值间距 | 分别按 `comma`、`assign` 的左右联合分布和各自 total 统计，拆出前后两侧各自的分布与分母。回读排除字符串和注释正文。无法拆分的 other 仍保留在总数中。 |
| 阶段空行频率 | 先按处理目的人工划分阶段，再统计相邻阶段间隔 0 行、1 行、≥2 行的次数/可判定边界数。核对 blank_lines，不把任意空行视为阶段边界。 |
| 注释语言、格式 | 回读正文按中文、英文、混合、其他或不明分别计数，分母为 comments。格式按 `comment.distribution` 中星号后间距、缺星号等次数/`comment.total` 计。 |
| 注释密度、位置 | 分过程与总体列 comments/statement_lines，另列有阶段前目的注释的阶段数/可判定阶段数。按回读统计阶段前、阶段内、其他位置各占正文注释数，人工确认注释用途。 |

置信度衡量样本能否支持该提案。多过程充分覆盖、分布集中且回读吻合可标高。覆盖局部或有可解释差异标中。稀少、混杂或缺回读标低。逐项写理由。分母为零时写“0/0，样本不足，置信度不可评估”，不算百分比。示例留存数量与统计分母独立。

例如两个过程内可确定的 8 个块体中，2 空格有 6/8，4 空格有 2/8。记“中，跨过程混用”，请用户选择层宽并另行确认 Tab。若只确认层宽 2，正文只将该项列为已确认，写入 `confirmed` 的也只有 `indent_width: 2`。不得推断禁用 Tab。

每个已确认排版与注释原子项附上前述五要素验收卡，注明适用范围和 hard / advisory。逐项记录“已确认 / 未确认 / 样本不足”，后两种只列在缺口，不列为生效规则。确认参数前说明扫描器的实际判定范围和强度。缩进及间距参数会触发 hard 检查，用户仅想作为建议或限定于局部场景时只写人工复核卡。已确认的阶段空行、注释语言、密度、位置和目的也写入人工复核卡，不扩展参数键或换算成阈值。两个提示阈值仅在单独确认后写入，仍属 advisory。没有已确认且适合自动检查的参数时省略 `r02.json`、索引和哈希。

## 个人示例（可选）

1. 先征询是否允许留存。优先选 3–5 段能代表已确认规则、覆盖不同阶段或结构的片段。每段为同一 Procedure 连续 5–20 行，计入空行和注释，所有个人示例总预算 ≤300 行，最多 5 段。不得拼凑、重复充数或把模板示例当成个人代码。
2. 仅在内存中脱敏。清除客户名、绝对路径、凭据、可识别业务标识和内部地址，逐项检查注释、字符串、参数值、变量名、文件和过程名。使用中性别名，保持缩进、空行、间距及行对应关系。无法安全脱敏就舍弃。源文件、候选清单和未获批片段不复制到草稿文件、缓存、命令行、日志、回执或备份。
3. 每段展示最终正文、脱敏相对路径、Procedure、1 起算的 body_line 起止范围和脱敏来源说明。单独询问是否批准整段及其来源。改动任一字段须重新批准，部分同意或无回复均不保存该段。规则确认不能代替逐段批准。
4. 仅用最终获批集合从空目录组装，不能先写后删。获批 1–2 段也只保存实际数量。有获批段时仅创建一个 `examples.md`，逐段写入获批坐标、说明和代码块，主文档添加 `[个人示例](examples.md)`、数量与适用场景，清单加入实际文件 SHA-256。零段时写“获批 0 段”与概括原因（样本不足、拒绝留存或无片段获批），省略示例文件、索引、清单项及回执中的该文件哈希。仍可确认、应用和验证规则。

可选用随技能提供的 [内存排版函数](../scripts/approved_examples.py)。在 Python 中用 `runpy.run_path(脚本路径)["render_examples"]` 取函数，以会话内已脱敏数据调用 `index, assets = render_examples(decisions, zero_reason=原因)`。不将原始候选写进脚本、输入文件或命令参数。每段仅提供以下字段。

- `approved` 仅在用户对最终正文与来源一起批准后置为布尔 true，`redacted` 仅在人工完成脱敏复核后置为布尔 true。未批准项直接丢弃。
- `path` 用 `sample-01.hdev` 等中性别名（也支持 hdvp、hdpl），`procedure` 用 `main` 或 `proc_01` 等别名，`start_line`、`end_line` 为闭区间，`note` 为单行来源说明，`lines` 为逐行字符串数组。
- 将返回的段落放入主文档，按相对路径原样写出返回的字节并计算清单哈希。非零时省略 `zero_reason`。函数只检查显式标志、范围和部分明显漏项，不替代人工脱敏或真实用户批准。校验失败时重新核对并请求批准，不回显输入。

## 最终交付文件

以“角色 + glob + 豁免”描述文件清单；从参考项目提炼角色，保持通用表达，避免固定业务文件名。基准清单可读取已安装 default 的同名章节；这里保留项目实际确认范围。列出入口、算法库、接口、探针等角色，明确新增、改名、缺失时由维护者确认更新范围。开发 skill 直接按此识别 final。

## 模板与清单

新 profile 必须包含 `templates_and_checklist.md`，并在主文档中索引。无专用模板时，先用 `style list --format json` 核实已安装 default 及其清单，再原样复制该模板并比对文件 SHA-256。缺失或校验失败时停止并报告。`metadata.json.template_source` 填写 `default@<实际 version>`（当前为 `default@6`）或 `default@<default 的 files 中该模板的 SHA-256>`。复制模板不构成继承，不复制 default 的 `r02.json`。默认只继承 engineering。另有用户明确指定的继承时核对会补入的每一项，个人已确认项优先，模板和示例没有判定权。

## metadata.json

```json
{
  "schema_version": 2,
  "name": "<profile>",
  "version": "1",
  "inherits": ["engineering"],
  "forbidden_operators": [],
  "updated_at": "<带时区的 ISO-8601 时间>",
  "halcon_version": "auto",
  "source_summary": "<脱敏来源摘要和覆盖范围>",
  "template_source": "default@6",
  "skill_version": "2",
  "origin_sha256": "<全局主文档原始字节的 SHA-256>",
  "files": {
    "HALCON_CODING_STANDARDS.md": "<SHA-256>",
    "r02.json": "<仅有已确认参数时加入实际 SHA-256>",
    "examples.md": "<仅有获批示例时加入实际 SHA-256>",
    "templates_and_checklist.md": "<SHA-256>"
  }
}
```

`files` 收录主文档、`templates_and_checklist.md`、全部拆分文档与示例，每个值均为原始字节的 64 位十六进制 SHA-256；根 `metadata.json` 排除，避免自引用。路径相对 profile 根，统一 `/`，拒绝空段、`.`、`..`、绝对路径、盘符和链接。`origin_sha256` 保留全局原件哈希供安装升级判断，组合后的文件校验使用 `files`。

`inherits` 为 profile slug 列表，递归解析并检测循环；同名依赖去重。所有非 engineering profile 均隐式继承包内 engineering，本层由包资源提供，global 同名目录保持旁路。用户 profile 的 `inherited/` 目录保留给组合器。各依赖复制到 `inherited/<slug>/`，主文档追加链接；组合根 metadata 升为 schema 2，含完整 inherits、各来源 name/version/main_sha256 的 composition、合并后的 forbidden_operators 与全部目标文件哈希（含依赖 metadata）。多层规范共同适用，hard 冲突需先解决。

`forbidden_operators` 是当前 profile 明确禁止的算子名列表，继承时取并集。`--forbid-operator <name>` 可重复追加。未配置时为空。`style scan` 从每个文件向上查找最近项目的 `halcon-mcp/metadata.json` 并校验 files，遇到 Git 根或仅有 `halcon-mcp/HALCON_CODING_STANDARDS.md` 的项目即停止。目录豁免以该边界为准。常规扫描和 `--samples` 均先读 `enforced_files[]` 或 `skipped_exempt[]` 条目的 `r02`、`policy_source` 和 `forbidden_operators`，缺少这些字段时使用扫描入口的顶层同名字段。CSV 每行的 `r02` 对应该文件，表格另列子项目文件的 `r02[相对路径]`。

E02 自动 hard 检查仅应用于显式 `assert (...)` 引用与同 Procedure 注释 `* @halcon:acceptance Check` 声明的验收变量；仅名称类似验收变量的候选给 advisory。扫描涵盖恒真赋值比较式及恒真/计数自洽 `if/elseif` 分支给验收标志赋值，支持常量赋值和计数算子的非负证据。提炼时核实声明所对应的实际验收用途，reviewer 仍覆盖未声明但实际用于验收的条件。

## R02 参数与 schema 3 扫描报告

新规范将正文中用户已确认的排版参数保存在 profile 根目录 `r02.json`，在主文档索引并将原始文件 SHA-256 加入 `metadata.json.files`。例如仅确认每层两空格和不使用 Tab 时可写入以下内容。

```json
{"schema_version":1,"confirmed":{"indent_width":2,"allow_tabs":false}}
```

| confirmed 键 | 类型与范围 | default v6 | 判定范围 |
| --- | --- | --- | --- |
| indent_width | 正整数 | 4 | 非空语句、有正文注释的缩进宽度，以及可配对块中的层级、分支、结束行 |
| allow_tabs | 布尔值 | false | 行首缩进。允许 Tab 时不推测其列宽 |
| call_space | 非负整数 | 1 | 语句首调用或控制关键字与左括号间的空格数 |
| comma_before / comma_after | 各为非负整数 | 0 / 1 | 相邻参数或元素分隔逗号两侧的空格数 |
| assign_before / assign_after | 各为非负整数 | 1 / 1 | 语句内赋值符两侧的空格数 |
| comment_space | 非负整数 | 1 | 正文注释须带星号，值为星号后空格数 |
| layout_threshold | 正整数 | 10 | 同一过程连续语句达到该值，每段提示一次 |
| comment_threshold | 正整数 | 10 | 过程语句总数达到该值且无正文注释时提示一次 |

省略未确认项。没有已确认参数时可省略整个文件和对应清单项。声明了文件却未通过哈希或结构校验、重复键、未知键、错误类型、超出取值范围均属资产损坏。default v6 要求全表参数一致。扫描仅使用已校验的项目副本，`r02.rules.<键>` 含 `rule_id/source/profile/version/scope/value/hard/reason`。项目自己的值优先，显式 `inherits` 指向的项目快照逐项补充。组合器将直接继承关系保存为 `direct_inherits`，并在 `inherits` 保留完整依赖列表。并列来源冲突时保留 `candidates`、`value=null` 和 `reason=conflict`。模板来源和示例没有判定权。

没有项目规范（`no_profile`）、缺少声明（`undeclared`）、旧独立规范仅声明继承而没有本地快照（`missing_parent`），均复核对应项。来源须有非空名称和版本，版本接受非空字符串或非负整数。标识不完整的来源（`missing_name` 或 `missing_version`）只供复核，子规范明确覆盖的参数仍按自身声明判定。对 default v5 仅识别原版格式章节中明确的四空格缩进、语句首算子左括号间距与算子参数逗号后间距。一般自然语言不自动转为硬规则。组合项目校验根清单、`inherits`、`composition` 和各级快照声明的依赖。丢失根清单、缺少直接或间接继承的快照、依赖清单不一致都属于资产损坏，常规扫描与 `--samples` 均返回 3。

仅在提炼参考样本时运行 `halcon-mcp style scan "<path>" --samples --format json`。常规扫描为 `r02.mode=project`，显式取证为 `samples`。所有可读且未豁免的过程均参与，偏离规范的样本也保留。仍按 `skipped_exempt`、`skipped`、`--max-files` 核对覆盖。示例中一个三行块体的起止行顶格，中间一行两空格，`enforced_files[].procedures[].typography.indent` 为

```json
{"distribution":{"0":2,"2":1},"other":0,"total":3,"evaluated":0,"passed":null}
```

每项 `distribution` 最多十个高频值，并列按首次出现排序。`other` 为其余次数，`total` 为完整分母。缩进（`indent`）按非空物理行统计前导空格数，`call` 按语句首调用或控制关键字统计，`comment` 按正文注释统计星号后间距，缺星号为 `missing_star`。`comma` 与 `assign` 按每个分隔符或赋值符统计，键如 `"0,1"` 表示左零右一。含 Tab 的间距记 `tab`，其他非普通空格记 `other`。仅对可判定的观测计算 `evaluated` 和 `passed`，无可判定值或样本模式时 `passed=null`。退回人工复核时保留原始分布。

每个 `<c>` 节点文本去两端空白后为空或单个星号，计入 `blank_lines`，否则计入 `comments`，两项之和为 `comment_lines`。每个 `<l>` 单独计入 `statement_lines`。紧凑和完整输出均保留计数及分布，`--no-compact` 另含变量列表。`--format table` 输出表格和诊断，`--format csv` 每过程一行，集合列为 JSON，跳过或豁免文件单列。

## schema 1 → 2 迁移

- schema 1 仍可读取，无 inherits 时视为无用户依赖，`style use` 自动补入 engineering 并生成 schema 2 项目目录；全局旧 profile 保持原样。
- 现有项目先保留原目录，再使用 `style use <name> --dest <项目根> --force`，沿用已明确覆盖授权并保留 `.bak`；已有备份冲突按 CLI 回执处理。核对新增继承索引、composition 及所有 files 哈希，再重新审查全部适用 hard。
- 作者新建/更新全局 profile 时采用 schema 2，保留原来源和 version 递增，并填写五要素卡；hard 缺证条款留 UNVERIFIED。
- profile 元数据与扫描报告分别版本化。scan JSON schema 3 保留 schema 2 的 enforced_files、skipped_exempt、skipped、checks、scan_verdict、policy_source 与 forbidden_operators。退出码 0 表示已检查范围无硬失败，1 表示 hard FAIL 或命令错误，2 表示覆盖 UNVERIFIED，3 表示编码、资产校验或调用错误。REVIEW 不触发退出码 1。

入口 1 与入口 2 均在完整复制并校验后，将 `profile`、`version`、`global_sha256` 写入项目主文档头。取组合清单中选中来源的 `main_sha256` 对照全局原始主文档哈希。若头部发生变化，同步项目元数据的主文档哈希，保留 `origin_sha256` 和 `composition`，全局目录及其元数据保持原样。回读并重新校验实际文件集合、逐文件哈希、示例索引和数量。入口 1 再查常规扫描的 `r02.rules` 及实际文件的 `typography`、checks，确认个人值生效。仅扫描退出码 0 不足以证明每项都有覆盖。

完成回执分别列出全局和项目中实际生成文件的 SHA-256（含最终 metadata 本身的独立摘要）、模板来源、已确认排版与注释规则、未确认及样本不足项、实际获批段数及零段原因、备份和扫描结果。`style use --json` 提供目标、备份与回退信息，其余从核验后的文件及扫描结果汇总。未获批内容和来源不得进入回执。
