# Spec: HALCON-MCP HDevelop 多 Procedure 工程开发与受保护源码授权编辑

- 状态：Ready for Agent（规格，不代表已实现）
- 日期：2026-11-22
- 适用：HALCON 24.11.x、Windows、本地 Runtime MCP
- 范围：.hdev / .hdpl / .hdvp；多 Procedure 编辑、密码解锁、指定 Procedure 验证、跨文件错误定位
- 关联：ADR-0001、既有 HDevelop 读写规格、Runtime 错误定位规格、M7/M9、Issue #38/#39/#40/#41/#47/#48
- 用户证据：Claude Code 实际尝试维护 WeiHuaAOI.hdpl；AlgVar 返回 invalid program lines 3–8，而错误映射返回 procedure_not_found；独立 ProbeLib.hdvp 能加载，不能据此推断 .hdpl 已通过。
- 交付性质：本 Issue 只发布规格；开发由后续工单实施、Reviewer 独立验收。

## Problem Statement

HALCON 开发 Agent 已能通过 Runtime MCP 读取、精准编辑和验证独立的 .hdev / .hdvp，但面对真实算法函数库时存在断点：不能直接对 .hdpl 中的指定 Procedure 新增、更新、删除和管理接口；验证常依赖脚本入口或仅根据 Procedure 名称加载，无法证明运行的是期望的库及新版本；HALCON 返回外部函数的 invalid program lines 时，工具只查当前脚本，回传 procedure_not_found 和空语句。Agent 因而改用通用文件工具直接写底层格式，在较大的库中反复猜错。

另外，HDevelop 允许保护主程序、整库或单独 Procedure。受保护内容可能以非明文格式保存，现有源码编辑工具无法直接读取。用户决定采取简化的授权方式：Agent 在会话中直接向用户询问密码，通过官方 hdevelop.exe 命令行转换成独立、临时的未保护副本，编辑验证后再次加保护并保存；不依赖 GUI 持续打开。密码会进入 Agent 上下文及进程命令行，用户知悉并接受这一具体暴露范围。
成功定义：Agent 能在用户授权范围内定位并编辑 .hdpl 的指定 Procedure，安全处理 .hdev/.hdpl/.hdvp 的锁定内容；候选经过真实 HALCON 校验后才提交，错误能映射到真正的源文件和语句；从未把“加载成功”“程序执行成功”“算法正确”混为一谈。

## Solution

延伸已有 Runtime MCP 的 HDevelop 源码模型和编辑器，而非建设第二套编辑系统。Agent 先通过 read_hdevelop_code 获取函数清单、接口、保护状态与文件身份；对锁定项直接询问用户密码，并优先验证使用官方 hdevelop.exe 的 -unprotect:<密码> 与 -convert 在受控目录生成独立未保护副本。再经 edit_hdevelop_code 修改指定 Procedure，以 validate_hdevelop 核验目标及依赖；用官方 -protect:<密码> 与 -convert 重新生成受保护候选，验证原保护范围和可重新打开后才提交。run_hdevelop 仍须显式请求；所有转换不得直接覆盖原件。无需本机弹窗、GUI 常驻、unlock_session_id 或新建解锁会话管理工具。
跨文件诊断从调用入口建立源文件、Procedure、显式 import、依赖解析与哈希的关联；当引擎提供可靠错误 Procedure 和位置时映射回真实文件行号与原语句，并保持原始错误字段及 unresolved 状态。转换生成的未保护副本在完成、取消或失败后清理；不依赖 HDevelop GUI 是否继续运行。

**重要交付门槛：** 先用本机 HALCON 24.11 验证 .hdev/.hdvp/.hdpl 对官方 -unprotect/-protect 配合 -convert 的真实支持范围，以及单/多密码、分 Procedure 保护能否保留。用户已接受密码出现在 Agent 对话和进程命令行的可见性；不得再把“密码不能进入 Agent 上下文或命令行”作为实现门槛。不能验证原保护能够恢复的场景仍应拒绝覆盖原文件。
## User Stories

1. As a HALCON 开发者, I want Agent 列出 .hdpl 的全部 Procedure, so that 我无需打开原始文件才能掌握函数库结构。
2. As an Agent, I want 按文件与 Procedure 定位代码, so that 我不会把同名函数混淆。
3. As an Agent, I want 读取接口的 iconic/control 输入输出、顺序及其他已知元数据, so that 能正确调用函数。
4. As an Agent, I want 在已有 .hdpl 中新增一个合法 Procedure, so that 我能扩展算法库。
5. As an Agent, I want 删除或替换指定 Procedure, so that 不必整库重新生成。
6. As an Agent, I want 对指定 Procedure 插入、替换、删除代码行, so that 我能实施小范围调试。
7. As a HALCON 开发者, I want 维护 Procedure 可见性、参数接口和文档, so that 现有调用者契约可控。
8. As a HALCON 开发者, I want 保留未选中函数及未知元数据, so that 修改不会破坏旧项目。
9. As an Agent, I want 区分 .hdev/.hdvp/.hdpl 与受保护文件的可读状态, so that 我能选对编辑路径。
10. As a HALCON 开发者, I want Agent 直接询问文件密码并使用我提供的密码调用官方 hdevelop.exe, so that 不必额外设计本机密码弹窗或令牌服务。
11. As an Agent, I want 使用 -unprotect 与 -convert 得到可独立读取的临时文件, so that 用户关闭 HDevelop GUI 后仍能编辑。
12. As a HALCON 开发者, I want 在官方转换支持的范围内处理整库或不同 Procedure 的密码, so that 可以编辑授权范围且不损坏其他受保护函数。
13. As a HALCON 开发者, I want 错误密码得到明确提示且原件不变, so that 不会意外损坏源码。
14. As an Agent, I want 直接使用临时未保护副本和现有源码编辑工具, so that 不依赖 unlock_session_id 或额外会话生命周期管理。
15. As a HALCON 开发者, I want 转换和编辑过程独立于 GUI 是否继续运行, so that 我可以正常关闭 HDevelop。16. As a HALCON 开发者, I want 编辑后的文件仍保留原密码保护和原可见性, so that 不会泄露商业算法。
17. As an Agent, I want 标识无法恢复原保护的场景, so that 我不会把明文候选提交到正式目录。
18. As an Agent, I want 使用文件快照哈希和旧内容断言编辑, so that 并发修改被识别。
19. As a HALCON 开发者, I want 先审查 diff 再提交, so that 我知道有哪些 Procedure 被改变。
20. As an Agent, I want 对指定文件内指定 Procedure 发起非执行验证, so that 不会错误加载同名库的函数。
21. As an Agent, I want 分开获得结构、实际加载、依赖解析和执行层级的结果, so that 我不会夸大验证范围。
22. As an Agent, I want 识别 import 相对路径、作用域及同名优先级, so that 校验和运行使用同一个依赖集。
23. As an Agent, I want 修改后验证新版本而非缓存旧版本, so that 每次成功回执都有可信的源码身份。
24. As an Agent, I want 错误指向外部文件中的 Procedure 和具体语句, so that 能迅速修正 AlgVar 一类错误。
25. As an Agent, I want 收到一组多行 invalid program lines 的完整而有限额的列表, so that 不会遗漏并发语法错误。
26. As an Agent, I want 对无法唯一归属的错误收到 unresolved 和候选来源, so that 不会误改另一文件。
27. As a HALCON 开发者, I want 验证失败时原文件不变, so that 能无损重试。
28. As a HALCON 开发者, I want 工具支持本机 HALCON 24.11 的真实受保护格式, so that 不依赖模拟 XML 获得虚假 PASS。
29. As a HALCON 开发者, I want 清楚了解密码会进入 Agent 上下文和进程命令行, so that 可以接受这项简化设计的实际暴露范围，并避免把密码额外写入项目源码、Git 和交付报告。
30. As an Agent 开发者, I want 保持已有 MCP 接口可用, so that 既有 .hdev/.hdvp 工作流不回归。
31. As a 验收者, I want 从真实 Agent → hdevelop 命令行转换 → edit_hdevelop_code → validate_hdevelop → 重新保护及重新打开完成闭环, so that 可以验证用户实际获得的能力。32. As a 验收者, I want 重现 WeiHuaAOI / AlgVar 的错误定位场景, so that 这次暴露的问题得到可复现的解决。

## Implementation Decisions

1. **现有边界不变。** 保留 Knowledge MCP 七工具只读、独立 Runtime MCP、stdio 协议纯净、Worker 子进程、现有取消与超时机制。知识索引不纳入用户私有工程。
2. **文件类型。** Runtime 源码读写覆盖 .hdev、.hdvp、.hdpl；通过 HALCON 24.11 真实文件确定格式及结构差异。文件有保护状态时不假设其全部内容仍可当普通 XML 解析。
3. **共同语义模型。** 同一源模型提供文件身份、Procedure 列表、接口、可见性、正文节点、保护状态与定位映射。公有 body_line 为 Procedure 内 1-based 编号；现有 legacy 字段语义保留。
4. **编辑入口复用。** 扩展 read_hdevelop_code 与 edit_hdevelop_code 的现有参数；支持精确 Procedure create/update/delete、代码行范围编辑、接口和可见性管理，不为每个操作增加单独 MCP 工具。
5. **接口完整性。** 维护 iconic input/output 与 control input/output 顺序、参数名、可支持的维度、文档及可见性。修改接口需重新验证调用点；不自动重写整个项目的调用者。
6. **不可解析状态。** 受保护、特殊代码节点、未识别属性、未知编码等无法被可靠投影时，返回 locked 或 incomplete_semantic_view；仅允许对可靠理解的目标操作。
7. **密码与解锁入口。** 不新增 unlock_hdevelop_source、close_unlock_session、密码弹窗、临时 Token、会话过期管理或本机凭据服务。Agent 在需要处理受保护文件时直接向用户询问密码；密码作为本次操作参数传给官方 hdevelop.exe，后续只使用临时未保护副本调用既有 read/edit/validate 工具。
8. **凭据暴露边界。** 用户明确接受密码出现在 Agent 对话上下文、Orca/终端调用轨迹与本机进程命令行的可能性；不得宣称上述途径无密码或绝对保密。不得主动把密码额外写进代码、Git、普通工作报告和长期保存的独立密码文件，工具回执不重复回显密码。需要用户提供密码时询问一次，不自行猜测或破解。
9. **官方转换优先。** 首选 hdevelop.exe 的 -unprotect:<密码> -convert 在受控临时目录生成未保护候选，再以 -protect:<密码> -convert 生成受保护候选；-unlock 仅用于 GUI 编辑，不作为无 GUI 依赖的文件编辑方案。具体 CLI 语法、退出码、文件格式支持和保护策略必须由 #58 在 HALCON 24.11 实测核验，失败返回 conversion_failed/capability_unavailable 而非直接重写受保护二进制。
10. **保护粒度。** 识别整个程序/整库、单 Procedure、混合及多密码场景。多密码或混合保护能否使用一次或多次官方转换保持原策略必须实测；无法维持每个 Procedure 原密码和范围时该模式明确不支持，不得强行用同一密码重保护整库。
11. **重保护提交门槛。** 编辑只在临时未保护副本进行；只有正确恢复原有保护范围、按原密码重新打开验证并完成目标验证，才允许原子替换原件。若无法重保护，拒绝提交，保留原件和明确失败证据。12. **保真语义。** 普通未保护源文件采用字节级定点编辑，未选中部分字节不变；受保护源重新保存可能导致整体二进制变化，验收改为未修改 Procedure 的语义、接口、文档、可见性和密码策略不变，不虚称全文件逐字节相同。
13. **事务提交。** 对原始文件做 SHA256 快照、预期旧内容和目标身份检查；在隔离候选环境完成结构、HALCON 加载与保护恢复核验后才原子提交；失败、超时、取消或并发更改一律保留原件。Windows 文件占用明确报错。
14. **依赖解析。** 维护入口文件到显式 import、Procedure、目标库的有向关联。遵守 import 作用域、相对路径、路径优先级及同名定义解析规则，不以名称搜索结果替代源文件绑定。
15. **验证目标锁定。** validate_hdevelop 扩展为显式声明目标库、Procedure 与校验层级，回执包含实际目标文件及依赖的 SHA256。候选位于隔离工作区时必须保留对依赖文件相对位置的语义，不能仅把单文件复制到随机子目录。
16. **缓存隔离。** 每个候选验证使用能证明重新加载的独立 Worker/独立 HDevEngine 上下文或实测可靠的强制重载策略；不能以旧缓存作为新文件验证成功证据。
17. **验证分层。** 分别返回 XML/格式结构、目标 Procedure 及依赖加载/解析、实际执行、算法精度的状态。仅 import 或 load 的成功不得冒充正文已通过；需要无副作用调用才能触发解析时，必须另经显式受控执行授权。
18. **异常定位。** 复用现有 failure.errors[]、多行错误解析和 physical_line 映射，新增 source_file、source_sha256、procedure、body_line、statement、resolved/reason、candidate_sources；仍保留原始 HDevEngine message。
19. **不可靠错误不猜。** 无法确认外部文件、同名冲突、受保护时 HALCON 隐藏 operator、候选变更导致位置漂移、文件解析失败等情况均不输出编造的语句，返回可操作的 unresolved 分类。
20. **受保护诊断。** 只有在用户提供密码、官方转换成功且确实解析到相应源码时才回传敏感语句；否则仅保留 HALCON 可公开的错误元信息。
21. **默认限额。** 保持文件字节、分页、超时、诊断数组、Worker 生命周期的既有约束；临时未保护文件、转换超时及清理均设置明确上限，无需独立解锁令牌生命周期。
22. **本机临时位置。** 所有未保护副本及诊断产物放入用户授权的 D 盘工程或安装根受控子目录，不在 C 盘创建项目临时产物，不修改 HALCON 安装目录。完成、失败、取消均清理临时明文文件。
23. **Agent 引导。** Runtime Tool 描述和安装管理的全局 HALCON 指导新增“检测锁定 → 直接询问用户密码 → hdevelop.exe 转换临时副本 → 精准编辑 → 验证 → 恢复原保护 → 提交/清理”；沿用标记区块管理，不覆盖用户其他内容。明示命令行/上下文可能暴露密码。
24. **失败回执。** 统一 password_required、wrong_password、conversion_failed、unsupported_protection_layout、reprotect_failed、dependency_missing、dependency_ambiguous、stale_source、validation_failed 与原始 HALCON 错误；删除 unlock_expired、interaction_required 等不再需要的独立凭据会话语义。
25. **技术可行性优先。** 首个开发检查点在本机 HALCON 24.11 生成实际保护样本，验证 -unprotect/-protect/-convert、单/多密码恢复及重新打开矩阵；不再要求存在无命令行密码的安全输入方式。证据不足场景标 FAIL/UNVERIFIED，不扩大承诺。
## Testing Decisions

**首选验收缝隙：真实 Agent 从用户获取密码，调用官方 hdevelop.exe 将受保护文件转换为临时未保护副本，使用现有 MCP stdio 读/编辑/验证工具，再转换恢复原保护并由 HALCON 24.11 独立重新打开。** 辅助 Parser/映射单测只覆盖主缝隙难以隔离的边界。参考 M7、M9、Issue #38/#39/#40/#41/#47/#48 的真实 Worker 与原文件哈希验收。
1. 以 HALCON 24.11 自行生成 .hdpl：含多 Procedure、接口、Public/Private、文档、注释、中文、特殊符号，读取视图不漏项。
2. 新建一个 Procedure，并在 Main 中正常通过 import 调用；校验实际解析与正确执行的区别。
3. 精确替换单个 Procedure 的若干行；普通库其余节点与元数据字节级保真，函数数目/接口不变。
4. 对新增、删除、替换和接口调整分别验证旧调用者兼容或得到准确的签名错误。
5. 多次编辑同一库并触发 stale_source、重叠补丁、名称冲突、只读/文件占用；验证原件未变。
6. 自动生成受保护 .hdev 主程序、整个 .hdpl、单个 .hdvp、同一 .hdpl 混合锁定及多密码 Procedure 样本。
7. 逐一实测官方 -unprotect/-convert 解锁副本、修改、-protect/-convert 重新保护和重新打开；区分 -unlock GUI 会话与独立转换文件的行为，记录可行/不可行范围。
8. 密码错误、用户拒绝提供密码、缺少授权或格式不支持均不修改原件，明确返回失败原因。
9. 使用专用测试密码核实 Agent/进程命令行中确实可能出现密码并记录为已接受限制；不把密码额外写入 Git、产品源码、公开测试报告或长期独立密码文件。
10. 修改未保护候选后使用原密码重新保护，再以相同密码重新打开；其他锁定 Procedure 的保护状态、接口及行为保持原状。
11. 无法重保护、部分密码不可用、原保护范围不明确时拒绝提交，不生成正式明文库。12. 创建两个有同名 Procedure 的 .hdpl，验证指定文件身份不能被搜索路径优先级误导。
13. 使用相对 import、显式 import、缺失库、嵌套库与私有 Procedure 调用，检查依赖解析及相关回执。
14. 同一个 Procedure 修改前后重复验证，证明加载的是新候选 SHA，Worker 旧缓存不得误 PASS。
15. 从 .hdev 调用 .hdpl 中故意包含无效 3–8 行的 AlgVar，返回外部库文件、Procedure、全部可定位的语句。
16. 对多错误行、注释、控制流、XML 转义、同名 Procedure 与无法确认来源，核对物理行、body_line 和 unresolved 的准确性。
17. 受保护 Procedure 发生执行异常时，未授权不返回隐藏源码，授权后只返回权限范围内可证实的位置。
18. 校验失败、转换进程超时、取消与 Worker 崩溃均保留原件并清理临时未保护副本；不依赖 GUI 解锁状态或持久 unlock_session。19. 实际读取并编辑一个含多 Procedure 的典型 AOI 测试库（用自行制作的非客户私有夹具复现 AlgVar 问题），验证系统成功解决历史失败模式。
20. 回归原有 .hdev/.hdvp 创建与读写、原有 Runtime 结果与错误字段、Knowledge 七工具、stdout 纯协议、旧用户安装客户端接入。
21. 独立 Reviewer 从原始 MCP 调用、文件快照、HDevEngine 回执与重新打开结果证明每个 PASS；无真实 HALCON 的测试仅可覆盖静态解析，不可冒充真实加载。

## Out of Scope

- 完整 HDevelop IDE、未保存缓冲区同步、可视化断点调试、GUI 自动化替代正式编辑入口。
- 未经用户提供密码时暴力破解、推导密码、直接绕过保护或从二进制中逆向提取受限源码。
- 一次性跨库批量重命名和所有调用者自动接口迁移。
- 完整工程构建系统、外部 CAD/模型资源管理、Golden 精度判断与算法正确性保证。
- 新的知识数据库、第三方 HALCON 资源打包、跨 HALCON 主版本的兼容承诺。
- Windows 多用户/SID/ACL 测试门禁（遵守既有冻结决策）。
- 本规格阶段的业务源码实现、安装包构建、Agent 安装或正式算法工程修改。

## Further Notes

- 本规格扩展了旧 HDevelop 读写规格当时明确排除的 .hdpl、多文件依赖及保护状态；保留其已有精确行号、并发哈希、无损编辑及验证分层约束。
- 官方 HDevelop User's Guide 描述：受密码保护的 Procedure 保存后可能使用二进制格式；可按 Procedure 或整程序/整库加锁；命令行提供 protect/unprotect/unlock。本次选定由 Agent 直接询问用户密码并优先使用 -unprotect/-protect 搭配 -convert；其对复杂 .hdpl 与多密码的准确支持仍由 #58 实测确定。官方参考：https://www.mvtec.com/fileadmin/Redaktion/mvtec.com/products/halcon/documentation/manuals/hdevelop_users_guide.pdf- HALCON 24.11 dev_get_exception_data 的 operator 在受保护 Procedure 中可能返回 --protected--；不能把其当作真实算子名称。官方参考：https://www.mvtec.com/doc/halcon/2411/en/dev_get_exception_data.html
- HALCON 24.11 import 允许直接引用 Procedure Library 或目录，但路径存在性、解析优先级和作用域要由工具核验；不得只做字符串扫描。参考：https://www.mvtec.com/doc/halcon/2411/en/import.html
- 安装版 Runtime 与本机开发分支可能不一致。实施前应先选择最新 main、工作树和安装包基线核对，不得从旧集成分支复制过时工具假设。
- 现有项目本地工作区有用户未提交更改；本规格作为新增文件独立保存，不覆盖这些文件。
- 后续 /to-tickets 已发布 #58～#63；#58 的前置门槛现为“官方命令行转换与原保护恢复 PoC”，不再要求密码绕开 Agent 上下文或进程命令行。#62 使用同一方案实现编辑闭环，其余 Issue 的依赖顺序不变。