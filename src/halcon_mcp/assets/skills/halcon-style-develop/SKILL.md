---
name: halcon-style-develop
description: MANUAL-ONLY：仅用户显式调用或要求运行时，按项目规范开发和验收 HALCON HDevelop .hdev、.hdpl、.hdvp，执行完整 Pre-review 与独立只读审查。
disable-model-invocation: true
---

守卫：先核对本次用户是否显式调用或明确要求运行 halcon-style-develop；无用户显式请求则立即中止，不得自行进入审查门流程，按用户当前需求处理。

# 按项目规范交付 HALCON 代码

只有用户显式调用或明确要求运行本 Skill 时，才执行以下完整 Pre-review 与独立只读审查流程，包括探针/实验代码晋级交付的情况。风格 profile 的提炼或切换由用户显式调用 halcon-style-author。

## 读取与实现

1. 确认项目根，读取 `<项目根>/halcon-mcp/HALCON_CODING_STANDARDS.md`、`metadata.json` 及继承/拆分索引，校验全部 `files` SHA。项目规范不存在时，先运行 `halcon-mcp style use default --dest <项目根>` 使用已安装的默认规范（不生成、不改写规则），再读取校验；命令失败或用户指定了其他 profile 时，暂停并询问用户。项目风格事实源与内置 engineering E01–E03 共同生效；旧项目需通过 `style use` 组合基线（迁移见 author 的 profile-layout）。
   - 个人规范先读“排版与注释”和验收卡，核对 `r02.json` 已确认参数及显式继承来源。已确认的个人规则优先于模板。未确认、样本不足或旧规范缺失的项不按 default 补齐。仅按索引读取获批的 `examples.md`，零段时无需该文件。模板和示例仅供参考。按阶段人工核对空行、注释语言、密度、位置和目的，记录正文坐标。
2. 按“最终交付文件”的角色、glob 与豁免展开最终清单，直接使用已确认范围；报告新增、改名、缺失并由维护者确认差异。保存全部输入、输出契约和 hard 原子项清单，逐项标明适用性及所需证据。
3. 按规范实现。已有文件先 `read_hdevelop_code`，按 Procedure 内的 `body_line` 与 `file_sha256` 定位。按需查官方签名和示例。R06 循环保留须有候选算子语义比较及差分实验，单句注释仅作线索。
   - 混排插入和替换均显式用 `kind="auto"` 按新文本逐行识别。省略 `kind` 时 `insert` 默认自动识别，`replace` 继承同类选区类型并拒绝混选。显式 `statement` 和 `comment` 仍严格检查新文本。
   - 例如原 `main` 共三行，第 1 行是保留的赋值，第 2、3 行是占位注释和初始结果。以下 `edits` 均按同一原始快照定位。

     ```json
     [
       {"procedure":"main","operation":"insert","start_line":1,"kind":"auto","new_lines":["* 记录计算上限","Base := 2",""]},
       {"procedure":"main","operation":"replace","start_line":2,"end_line":3,"kind":"auto","expected_text":"* 占位\nResult := -1","new_text":"* 仅累计正区间的整数\nResult := 0\nif (Base > 0)\n    for I := 1 to Base by 1\n        Result := Result + I\n    endfor\nendif"}
     ]
     ```

   - 先用 `dry_run=true` 核对 `diff` 所有增删行和 `edits_applied`。`auto` 不补回遗漏的注释和空行。确认后只改 `dry_run=false`，仍传原 `expected_sha256`。遇到 `file_changed` 就重读并重新规划。
   - 提交后把 `new_file_sha256` 作为 `expected_sha256` 调 `read_hdevelop_code`，按实际新行号核对类型、中文、缩进、行尾空格、空行与相邻行。发现偏差则停止交付并报告。按下方预检流程验证正文并显式运行同一版本。
4. 建立 `evidence/review_session.json`：稳定的 `review_session`、任务目标、标准版本/hash、全部代码 SHA、累计轮数、当前预算与历史预算、历史 FAIL/UNVERIFIED 和证据路径。恢复、换 Worker、换 Task 时先读账本并延续同一 session，目标与同一交付链保持关联。

## 豁免与晋级

- 豁免只认可两种情况：用户明确说明该文件为探针/实验，或文件位于项目约定的 probe/experiments 路径、带项目探针标记。
- 豁免只免风格规则；代码正确性、异常处理、资源释放照常要求。
- 在用户显式调用本 Skill 的工作流内，以下情况需重新检查：探针转正式、代码被复制进交付目录、文件被最终入口调用、用户要求定稿。
- 豁免范围与理由写入交付报告。

## 首轮证据自检

首轮审查前读取项目规范索引中的 `templates_and_checklist.md`，按末尾 5 条清单核对（若 profile 缺少该文件，按下列内联 5 条清单核对并记录 `template_missing` 缺口，不做跨目录寻址）：①标准与代码 SHA；②body 三层 coverage；③style scan 的 enforced/skipped；④run exit/script_sha/outputs 与每个断言的正反例；⑤计时边界与分母。将证据及缺口写入既有审查记录；缺项沿用 UNVERIFIED 规则处理。

## Pre-review 确定性预检门

每次代码或标准变化后，先完成下列三项，全部满足才启动 reviewer 并消耗 LLM 轮次；预检失败保留日志并修复，本身占用 0 轮。

1. 对最终保存 SHA 调用 `validate_hdevelop(validation_level="body", expected_sha256=...)`；核对指定 Procedure 与可达依赖 coverage。结构检查或库 import 检查的 UNVERIFIED 按原样记录。
2. `halcon-mcp style scan "<项目根>" --format json`，保存完整 JSON、命令与退出码。核对 `enforced_files[]` 覆盖最终清单、`skipped_exempt[]` 豁免理由和 `skipped[]` 缺口。schema 3 的 `r02.mode` 应为 `project`，`--samples` 仅供提炼取证。核对 `r02.rules` 中的项目参数和来源，按过程查看 `typography`，分段、注释密度及无法判定项逐条复核。适用 hard 检查须全部通过且受约束范围完整。退出码 1 为确定性 FAIL，2 为覆盖 UNVERIFIED，3 为编码或调用错误。扫描 PASS 继续人工核对全部 hard 卡。资源配对及 A-IMAGE 告警逐条复核，图像语义以输出契约为准。
3. 显式 `run_hdevelop` 执行准确版本，库使用精确 import 的 `.hdev` driver。对产物进行非退化抽检：存在性、数量/维度、空对象、全零/全常量图、几何范围、通道/颜色等按输出契约选择；每个验收断言验证至少一个相关失败场景被拒绝，保存正反例实际结果。记录与先前基线的关键输出对比。

预检完整通过只证明进入审查的资格；execution_status、accuracy_status 与规则结论分别记录。

## 独立只读审查门：每个预算最多 3 轮

轮次按 `review_session` 累计，换 Worker / 换 Task 保留累计值。默认首预算为累计第 1–3 轮；每次实际创建 reviewer 前先持久化分配的累计轮号和预算归属，创建失败也保留该尝试及 `REVIEW_DEGRADED`。达到预算终点仍 FAIL/UNVERIFIED 时暂停交付并报告阻塞。

预算重开次数不设硬上限。重开前核对现有明确批准或取得批准，账本追加 `approval_source`（批准人/协调者及可核对消息/记录）、`reason`、`parent_budget`（ID 与原累计范围）、`new_budget`（ID 与新累计范围）；授权来源与范围均可复核。新预算从下一累计轮号起，每预算最多 3 轮；历史 FAIL、原始记录及其对应 SHA 始终保留。

每轮创建全新独立只读 reviewer，提供：

- 项目规范及全部继承/拆分文档、版本/hash；
- 完整最终文件清单、Procedure 与每个文件的 `code_sha256`；
- 确定性预检原始证据、输入/输出契约、断言正反例及标签审核状态；
- 前轮原始问题与修复证据，要求逐条闭环；全部适用 hard 原子项须输出 PASS / FAIL / UNVERIFIED、`file:Procedure:body_line`、证据和修复建议，并列出 reviewed_files。

开发对话和作者的合规结论留在开发上下文。reviewer 仅读取；HDevelop 源码用 `read_hdevelop_code`，保持所有文件原样。每轮作者将 reviewer 原始回复完整落盘到 `evidence/review_round_<n>.md`（n 为累计轮号，首次创建，已有记录保持原样），其中必须包含：

- review_session、预算 ID、累计轮号、标准版本/hash、完整代码 SHA 与 reviewed_files；
- reviewer 实际身份（agent/session/模型等可获取字段）及只读约束；
- 逐条 hard 原子项结论、完整来源坐标、证据与适用性理由；
- 前轮逐项闭环、预检证据路径及原始 reviewer 回复；创建失败则保留实际失败回执。

保存报告后核对全部 hard 项覆盖、完整代码 SHA 与当前保存版本一致，再更新账本。FAIL 修复后先重过全部预检，再消耗下一累计轮次；任何代码/标准修改均使相关旧审查失效，历史记录继续保留。REVIEW_DEGRADED 可附同会话自查，独立审查证据保持 UNVERIFIED；恢复独立审查后再根据实际记录更新。

## 门禁合成

分别填写 `style_verdict`、`execution_status`、`accuracy_status`、`evidence_status`，取值为 PASS / FAIL / UNVERIFIED。style 覆盖用户 profile 与工程基线的全部适用 hard 原子项，逐项合成时 FAIL 优先于 UNVERIFIED，全部通过才为 PASS；advisory 单独列出。

- 任一适用 hard 原子项 FAIL ⇒ `gate_verdict = FAIL`；执行断言失败或证据矛盾同样 FAIL。
- 必选项存在 UNVERIFIED ⇒ `gate_verdict = UNVERIFIED`。必选项包括完整风格覆盖、准确版本正文验证/执行、独立审查和证据可复算；任务承诺算法精度时，独立审核 Golden 与空间匹配也属必选项。
- 必选项全部 PASS ⇒ `gate_verdict = PASS`；仅剩 advisory 或已经明确批准为范围外的风险时可写 `PASS with risks`。独立 Golden 缺失时 accuracy_status 如实 UNVERIFIED，只有精度已明确在本次范围外才可不阻塞。
- `framework_effectiveness` 独立列为 VERIFIED / PARTIAL / UNVERIFIED，并附框架正反例拒绝证据；单次交付 gate PASS 仅支持该交付结论。

仅 gate 为 PASS 或符合上述条件的 PASS with risks、最终 SHA 与被审版本一致时交付。FAIL 与必选 UNVERIFIED 保持阻塞。

## 交付报告

报告至少含：

- 项目规范路径、profile / version、全部标准与继承文件 hash；
- reviewed_files、每个最终文件的 code_sha256、enforced_files、skipped_exempt 和未读缺口；
- review_session、累计轮次/预算、重开批准来源、review_outcome、independent_review、REVIEW_DEGRADED 与每轮原始报告路径；
- style_verdict / execution_status / accuracy_status / evidence_status，gate_verdict 与 framework_effectiveness 分栏及逐项依据；
- validate_hdevelop 的 coverage、run_hdevelop 最终版本结果、非退化抽检、关键输出基线对比与每个验收断言正反例；
- 每项数字的定义、分母、输入集合及 SHA、标签来源和审核状态、阈值/配置差异、计时边界（预热、IO、开始/结束点）；无分母或非计时项写明原因/不适用；
- `rule_self_consistency_acceptance_rate`（规则自洽接受率）与 `golden_accuracy`（独立 Golden 精度）分开命名，空间匹配和独立审核 Golden 缺失时 golden_accuracy / accuracy_status 为 UNVERIFIED；
- 豁免范围、advisory 处置及明确范围外风险。
