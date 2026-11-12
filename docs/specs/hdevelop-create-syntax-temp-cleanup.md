# HALCON Runtime MCP：HDevelop 合法语法与临时目录清理（to-spec）

- 状态：Ready for Agent（仅规格；未实施）
- GitHub 规格工单：#50（ready-for-agent）
- 日期：2026-11-12
- 目标环境：Windows、HALCON 24.11.x、独立 Runtime MCP
- 代码基线：`main` / `599d8d1`（已实现 Windows 当前用户权限默认访问）
- 关联：#47（创建纯 HDevelop 源码规格）、#48（创建能力实现）、#49（Agent 使用指导）、#39～#41（源码读写）、ADR-0001（Knowledge/Runtime 分离）
- 交付阶段：规格与工单已发布；启动开发由后续实施指令触发。Developer 完成实现后可自行启用独立 teammate 执行 Review/Test；构建安装包依后续任务安排。

## Problem Statement

HALCON 开发者希望 Agent 通过现有 `edit_hdevelop_code(mode="create")` 直接提交纯 HDevelop 语句，创建原生 `.hdev/.hdvp`，并继续用 `read_hdevelop_code`、精准编辑、加载验证和执行形成完整闭环。

最新 Claude Code 曲线还原验收已经证明：默认继承 Windows 当前用户权限后，`create → read → edit → validate → run` 可以直接通过 Runtime MCP 完成，Agent 无需再手工拼 HDevelop XML。然而会话同时暴露两个问题：

1. **合法语法误判（已复现）。** 创建器根据物理行尾字符粗略推测语句是否完整，将合法的 Tuple 长度表达式 `NumRuns := |RunRow|` 错误拒绝为 `invalid_source`。Agent 被迫改用等价算子，增加不必要的调试和 API 调用。该行为属于生成器自身的误拒绝，而非 HALCON 的语法错误。
2. **临时目录残留（现场有证据，根因未确认）。** 真实 Agent 会话发现空的 `.hdevelop-create-*`、`.hdevelop-edit-*` 目录，最后由 Agent 通过 Bash 手工删除。当前创建与编辑流程都在 `finally` 中尝试递归删除自己的临时目录，但静默忽略删除错误。独立的普通创建/编辑模拟测试未复现残留；尚不能归因于具体 Windows 文件句柄或 HDevEngine 行为。

这些缺陷使 MCP 仍需 Agent 额外处理源码语法和文件清理，违背“由 MCP 负责原生文件生成及生命周期管理”的目标。

## Solution

在现有 **14 个 Runtime MCP 工具** 和原有 `edit_hdevelop_code` 接口内完成两项小范围修复：

- **A｜合法 HDevelop 语句兼容。** 修正创建模式的粗略行尾判定，明确允许合法 Tuple 长度表达式及其组合用法。继续检查未闭合引号、括号和明显不完整的语句；真实 HDevelop 语法合法性由现有结构验证和可用时的 HDevEngine 非执行加载验证判定。不要自行实现完整 HDevelop 解析器。
- **B｜临时产物清理可验证。** 先在真实 Windows/HDevEngine 路径定位目录残留条件，再修复实际生命周期或文件占用原因；所有由单次创建/编辑操作产生的临时文件与目录均应在正常及失败路径结束时释放。清理失败不得静默宣称“已清理”；报告清理状态和可诊断错误，并准确区分“目标文件已成功提交”与“清理附带失败”。

保持现有 `dry_run`、目标存在拒绝覆盖、原子提交、SHA256 乐观并发、原有文件字节保真、官方知识服务只读、Worker 隔离以及 Windows 当前用户权限默认访问语义。

## User Stories

1. 作为 Agent，我希望创建器接受 `|Tuple|` 长度表达式，以便直接使用合法 HDevelop 语法，而无需寻找替代算子。
2. 作为 Agent，我希望 Tuple 长度表达式可以出现在赋值、比较、算术及带括号的语句中，以便写自然的 HDevelop 程序。
3. 作为 HALCON 开发者，我希望中文注释、空白行、引号、转义字符、缩进及 XML 特殊字符在创建后正确保留，以便 HDevelop 打开后与提交的纯代码一致。
4. 作为 HALCON 开发者，我希望明显不完整的语句、未闭合括号和引号继续被拒绝，以便避免创建无法使用的源码。
5. 作为 Agent，我希望创建器返回准确的源代码行号和错误类型，以便定位真正需要修改的语句。
6. 作为 Agent，我希望 `dry_run=true` 可以验证合法代码并返回候选 SHA256，同时不创建目录或文件，以便先审查再提交。
7. 作为 Agent，我希望同一份代码在 dry-run 与正式创建阶段遵循相同的合法性判断，以便预览结论可预测。
8. 作为 HALCON 开发者，我希望新建 `.hdev` 和 `.hdvp` 继续使用同一入口，以便不增加新 MCP 工具。
9. 作为 HALCON 开发者，我希望创建已有文件时始终得到 `target_exists`，以便原始文件不会被覆盖。
10. 作为 HALCON 开发者，我希望编辑已保存代码继续检查完整文件 SHA256 和预期文本，以便并发变更不会被静默覆盖。
11. 作为 Agent，我希望在创建、编辑成功后不留下临时目录，以便工程目录保持整洁。
12. 作为 Agent，我希望语法校验失败、候选加载失败、写入失败时也清理本次操作的临时文件，以便失败试验不会积累垃圾。
13. 作为 HALCON 开发者，我希望 Windows 文件暂时被占用时清理机制表现可预测，以便不需要手工处理偶发空目录。
14. 作为验收者，我希望清理失败有可读回执，以便区分清理故障和 HDevelop 源码错误。
15. 作为验收者，我希望创建已经成功但清理失败时仍能确认目标路径及已提交 SHA256，以便不误以为创建回滚。
16. 作为 HALCON 开发者，我希望清理仅触及本次调用创建的临时路径，以便并发 Agent 和已有用户文件不会受影响。
17. 作为维护者，我希望临时目录清理失败的复现测试可注入指定的文件占用或删除错误，以便回归不依赖偶然碰撞。
18. 作为维护者，我希望真实 HALCON Worker 完成一轮创建和编辑后零残留，以便验证 Windows 实际环境而非仅模拟成功。
19. 作为 Agent，我希望新的行为在不传 `--allow-root` 的全局 Runtime MCP 注册下正常使用，以便继续继承当前 Windows 用户的文件权限。
20. 作为旧客户端用户，我希望 `edit` 默认模式、工具 JSON Schema 和既有成功响应不被破坏，以便无须修改客户端。
21. 作为维护者，我希望 Knowledge MCP 仍维持七工具只读、Runtime MCP 仍为十四工具，以便不扩大协议及安装集成范围。
22. 作为验收 Reviewer，我希望看到一次真实 MCP `create → read → edit → validate → run` 及文件清理证据，以便独立核实功能结果和残留情况。

## Implementation Decisions

1. **最小修复原则。** 只处理创建模式合法语句误拒绝、创建/编辑临时产物生命周期。保留现有公共工具名称和调用参数；不增加新的服务、目录守护进程或清理 API。
2. **区分结构筛查与 HALCON 语法。** 创建器的物理行检查仅用于识别明确的源代码结构缺陷，不能把所有出现在行尾的运算符都认定为续行。Tuple 长度围栏是合法表达式的一部分；对难以可靠判断的 HDevelop 语法交由非执行加载验证，不虚构“源码已执行”结论。
3. **语法兼容边界。** 修正 `|Tuple|` 及同类合法场景，保持不支持真正跨物理行续行的既有说明。不得通过移除所有校验来让无效输入悄然通过。
4. **共享生成逻辑。** `.hdev` 与 `.hdvp` 复用既有原生 XML 生成/结构检查代码，避免两套转换规则。非空注释、Procedure 名称和 `.hdvp` 接口规则保持。
5. **清理先定因、后修复。** 用真实 HDevEngine 校验器确认是否存在句柄持有、路径重命名、清理顺序或 Windows 共享冲突。普通模拟测试无残留是已验证事实，不能仅凭 `ignore_errors` 推断根因。
6. **清理所有权。** 只跟踪和删除当前操作明确创建的候选临时文件、临时目录；不进行目录全局扫描，不触碰其他 Agent 的并发产物。必要重试必须有界且针对可恢复的 Windows 文件占用错误。
7. **清理失败的回执。** 不再静默吞掉无法删除的临时目录。正常成功路径不增加无关回执字段；若确实清理失败，附带精确的 `cleanup` 状态、受影响路径和操作系统错误。若目标文件已原子发布，保留 `ok=true/committed=true` 的事实并附警告；若提交未发生，保留原始错误及清理附注，不伪装成提交成功。
8. **现有提交语义不变。** 创建时独占发布且拒绝覆盖现有目标；编辑时保留原文件非目标字节、重检 SHA256、原子替换。校验失败不能污染目标，dry-run 不应产生临时磁盘产物。
9. **运行服务边界不变。** 继续保持 Knowledge/Runtime 独立、Runtime Worker 子进程隔离、可取消执行、stdout 纯 JSON-RPC、日志到 stderr。没有新的权限模式；默认遵循 Windows 当前用户文件访问权限。
10. **真实证据优先。** 所有修复结论需要引用真实调用响应、实际文件内容与 SHA256、临时目录清单。无法复现的清理假设保留为待验证，不凭推测宣布已根治。
11. **Developer 自主 Review/Test。** Developer 完成实现并形成代码检查点后，可以自行启动一名职责独立的 Claude Code teammate，统一执行 Review 与 Test，不再因 Review 阶段而等待用户逐次下令。同类任务在同一有效团队/会话内优先复用既有 Review/Test teammate，避免重复启动和重复加载上下文；若上下文失效或独立性不成立，再重建 teammate。该 teammate 不参与其所审查代码的实现，须返回可核对的测试输出、问题清单及明确 PASS/FAIL；修复交回 Developer，必要时交同一 teammate 复审。

## Testing Decisions

**主要验收入口：** 真实 Runtime MCP stdio 客户端按 `create(dry-run) → create → read → edit → validate → run` 完成文件生命周期；额外检查磁盘上没有本次操作的临时目录。尽量复用现有测试夹具和 HDevEngine 实测链路。

1. **合法 Tuple 表达式。** 使用 `NumRuns := |RunRow|`、含嵌套括号的长度表达式、中文注释和 XML 特殊字符生成 `.hdev`；dry-run/正式创建一致，实际 HDevEngine 加载、执行并返回预期 Tuple 长度。
2. **合法/非法边界。** 未闭合引号、括号及明确未完成的赋值应返回定位到代码行的 `invalid_source`，且不生成目标文件；若某语法无法静态判定，由 HDevEngine 返回真实错误。
3. **Procedure 兼容。** `.hdvp` 的合法名称和参数接口仍可创建、读取；仅加载时保留 `body_verified=false` 的正确表述。
4. **原子性与并发。** 重复创建返回 `target_exists`；变更后的 SHA256 编辑返回 `file_changed`；提交失败时原始文件及 SHA256 不变。
5. **临时目录成功路径。** 在真实 Windows/HDevEngine 环境中，创建和编辑各完成一轮验证，检查本次生成的 `.hdevelop-create-*` 与 `.hdevelop-edit-*` 残留均为零；测试目录位于项目 D 盘下。无需连续 50 轮真实 HALCON 测试。
6. **失败路径清理。** 覆盖候选构造失败、非执行加载失败、独占创建竞态、原子替换失败和取消/超时边界；每个结果如实披露目标是否提交，未提交时保持原文件不变。
7. **清理故障注入。** 模拟被占用/访问拒绝等删除异常，确认返回非静默 `cleanup` 诊断，并且不覆盖原先主要错误或虚构回滚。
8. **并发隔离。** 两个调用在同一目录使用不同候选，不互删对方临时目录、不改变对方目标文件。
9. **权限默认值回归。** 不传 `--allow-root` 时可在当前 Windows 用户可访问的 D 盘工作目录执行上述链路；不改变既有用户权限语义。
10. **协议与静态门禁。** Knowledge MCP 七工具、Runtime MCP 十四工具，既有 JSON Schema、成功回执、错误位置、`read/edit/create` 回归及 Ruff/Mypy 通过；编译安装包及发布在后续实施阶段。
11. **审查证据。** Developer 提供复现脚本、前后对比、Windows 残留目录实际检查和自动化测试结果；独立 Reviewer 核对原子提交、错误回执以及清理所有权后明确 PASS/FAIL。
12. **统一 Review/Test teammate。** 验收由 Developer 自主启动的独立 teammate 负责；优先复用同一 teammate 覆盖相同类型的 Review 和 Test，验证结果与具体源码 SHA 对齐。不得由 Developer 自评替代独立审核。

## Out of Scope

- 完整 HDevelop 语法解析器、所有运算符的静态合法性推断及任意跨物理行续行支持。
- 全盘垃圾清理、定时清理、系统权限/ACL 改动、额外授权目录机制及修改当前 Windows 用户权限模型。
- 新增 MCP 工具、改变 Runtime Worker 并发架构、修改 Knowledge 索引和官方资料读写边界。
- 改进硬币、齿轮、曲线算法的识别精度、重新执行完整真实业务算法任务。
- 本轮 `to-spec` 中直接实施功能、创建开发 tickets、运行安装器、改变已有客户端注册、推送新的产品代码或发布新安装包。

## Further Notes

- 已验证：使用目前基线源码，`NumRuns := |RunRow|` 的创建 dry-run 返回 `invalid_source`，指向第二行；普通创建与编辑在模拟 validator 下均成功并且未发现残留。
- 会话现场记录：出现两个 `.hdevelop-create-*` 与一个 `.hdevelop-edit-*` 空目录；暂未有足够证据确定是句柄占用还是其他清理时序问题。
- 用户已确认：Windows 当前用户权限是 Runtime MCP 的默认文件权限模型；本规格不重新引入强制白名单。
- `to-tickets` 阶段建议拆为两个开发项：A 合法语法兼容及回归、B Windows 清理根因及回归；两项可在共同基线独立实现，集成后统一 Runtime MCP 端到端验收和 Reviewer。
- 规格的 `Ready for Agent` 标签仅表示可以进入后续工单拆分，不表示开发或验收已完成。
