# Profile 文档与元数据

## 主文档

主文件固定为 `HALCON_CODING_STANDARDS.md`，包含概述、来源覆盖、全部 hard 规则摘要、最终交付文件、规则正文或拆分索引。每条规则记录：

| 编号 | scope | severity | 规则 | 文件 | Procedure | body_line | 频次 | 置信度 | 用户确认 |
|---|---|---|---|---|---|---|---|---|---|
| R01 | project-specific | advisory | 待提炼 | 脱敏相对路径 | 过程名 | 起止行 | 出现数/采样数 | 高/中/低及理由 | 待确认 |

`scope: universal | project-specific` 描述适用范围，`severity: hard | advisory` 描述门禁级别，两者独立。每条 hard 必须为可判定原子项，并填五要素验收卡：

- 适用对象：明确文件角色、语句/输出及触发条件。
- 满足条件：可逐项核对的行为与允许的有据例外。
- 反例：至少一个具体相关失败输入或代码模式。
- 所需证据：源码坐标、官方语义、实际运行/正反例结果和快照。
- PASS·FAIL·UNVERIFIED：分别写明符合、违例、缺证的判据；不适用时附理由记 PASS。

每条规则关联原始 `style scan` JSON 路径、命令/退出码、扫描 schema、输入 SHA、checks、enforced_files、skipped_exempt 及未读 skipped；汇总覆盖缺口与跳过原因。频次的分母使用实际已读样本，受保护/跳过文件单列。

主文档达到 400–500 行时按实际长章节拆分，硬上限 1000 行。拆出正文放 `standards/`，主文档保留上述必备项及“相对路径 / 适用场景 / 一行说明”索引；仅按需要建立文件。

单条规则示例 5–20 行，主文档示例总预算 ≤300 行，超出移到 `examples.md` 并索引。示例保留脱敏相对文件、Procedure、body_line，采用等价最小代码，移除客户名、绝对路径、凭据。受保护源码只记录脱敏结构；原文引用需要另行显式授权，本 skill 默认跳过。

## 最终交付文件

以“角色 + glob + 豁免”描述文件清单；从参考项目提炼角色，保持通用表达，避免固定业务文件名。基准清单可读取已安装 default 的同名章节；这里保留项目实际确认范围。列出入口、算法库、接口、探针等角色，明确新增、改名、缺失时由维护者确认更新范围。开发 skill 直接按此识别 final。

## 模板与清单

新 profile 必须包含 `templates_and_checklist.md`，并在主文档中索引。无专用模板时，从已安装 default 复制当前版本的同名文件；`metadata.json` 的 `template_source` 记录实际来源及版本或模板文件哈希。从 default 复制时，填写 `default@<实际 version>`（当前为 `default@5`）或 `default@<default 的 files 中该模板的 SHA-256>`。

## metadata.json

```json
{
  "schema_version": 2,
  "name": "<profile>",
  "version": "1",
  "inherits": ["engineering"],
  "forbidden_operators": [],
  "updated_at": "<带时区的 ISO-8601 时间>",
  "halcon_version": "24.11",
  "source_summary": "<脱敏来源摘要和覆盖范围>",
  "template_source": "default@5",
  "skill_version": "2",
  "origin_sha256": "<全局主文档原始字节的 SHA-256>",
  "files": {
    "HALCON_CODING_STANDARDS.md": "<SHA-256>",
    "templates_and_checklist.md": "<SHA-256>"
  }
}
```

`files` 收录主文档、`templates_and_checklist.md`、全部拆分文档与示例，每个值均为原始字节的 64 位十六进制 SHA-256；根 `metadata.json` 排除，避免自引用。路径相对 profile 根，统一 `/`，拒绝空段、`.`、`..`、绝对路径、盘符和链接。`origin_sha256` 保留全局原件哈希供安装升级判断，组合后的文件校验使用 `files`。

`inherits` 为 profile slug 列表，递归解析并检测循环；同名依赖去重。所有非 engineering profile 均隐式继承包内 engineering，本层由包资源提供，global 同名目录保持旁路。用户 profile 的 `inherited/` 目录保留给组合器。各依赖复制到 `inherited/<slug>/`，主文档追加链接；组合根 metadata 升为 schema 2，含完整 inherits、各来源 name/version/main_sha256 的 composition、合并后的 forbidden_operators 与全部目标文件哈希（含依赖 metadata）。多层规范共同适用，hard 冲突需先解决。

`forbidden_operators` 是当前 profile 明确禁止的算子名列表，继承时取并集。`style scan` 自动读取最近祖先项目的 `halcon-mcp/metadata.json` 并校验 files；`--forbid-operator <name>` 可重复追加。未配置时为空，不猜测用户的禁用清单。目录豁免以最近项目 metadata 或 Git 根为基准，直接扫描深层文件与从项目根扫描保持一致。

E02 自动 hard 检查仅应用于显式 `assert (...)` 引用与同 Procedure 注释 `* @halcon:acceptance Check` 声明的验收变量；仅名称类似验收变量的候选给 advisory。扫描涵盖恒真赋值比较式及恒真/计数自洽 `if/elseif` 分支给验收标志赋值，支持常量赋值和计数算子的非负证据。提炼时核实声明所对应的实际验收用途，reviewer 仍覆盖未声明但实际用于验收的条件。

## schema 1 → 2 迁移

- schema 1 仍可读取，无 inherits 时视为无用户依赖，`style use` 自动补入 engineering 并生成 schema 2 项目目录；全局旧 profile 保持原样。
- 现有项目先保留原目录，再使用 `style use <name> --dest <项目根> --force`，沿用已明确覆盖授权并保留 `.bak`；已有备份冲突按 CLI 回执处理。核对新增继承索引、composition 及所有 files 哈希，再重新审查全部适用 hard。
- 作者新建/更新全局 profile 时采用 schema 2，保留原来源和 version 递增，并填写五要素卡；hard 缺证条款留 UNVERIFIED。
- scan JSON 同步升为 schema 2：旧 files 字段拆为 enforced_files 与 skipped_exempt；skipped 仅列受约束但未读文件，新增 checks / scan_verdict / policy_source / forbidden_operators。退出码 0 表示确定性检查通过，1 表示 hard FAIL 或命令错误，2 表示覆盖 UNVERIFIED；扫描结果仍是有限模式证据。

入口 1 与入口 2 均在完整复制并校验后，将 `profile`、`version`、`global_sha256` 写入项目主文档头；`global_sha256` 记录全局原始主文档哈希。若头部发生变化，同步项目元数据的主文档哈希；全局目录及其元数据保持原样。
