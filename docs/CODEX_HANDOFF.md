# HALCON Knowledge MCP v1 — Codex 协调者 Handoff

> 交接日期：2026-10-22（Asia/Taipei）
> 目标：让 Codex 接替 ChatGPT 的「Orca 项目协调者」角色，继续组织现有 Agent 开发、独立复审和 M0/G0 安全门禁。
> 项目根：D:/Halcon MCP（Windows 上等价于 D:\Halcon MCP）。
> 本文件的状态是快照；接手后**先检查真实 Git 与 Orca 状态，绝不能直接照快照重复派单**。

## 1. 接手时先阅读的文件

1. AGENTS.md（强制约束）；README.md、docs/decisions.md（冻结决策）。
2. docs/implementation-plan.md、docs/acceptance.md、docs/installer-security.md（阶段与安全门禁）。
3. docs/architecture.md、docs/mcp-interface.md、docs/knowledge-sources.md、docs/agent-workflow.md（实现契约）。
4. docs/g0-cross-user-verification.md、docs/m0-report.md、docs/m0-remediation.md（M0 现状和人工验证指南）。
5. tmp/m0-g0-cross-user-review-round9.md、tmp/m0-g0-cross-user-review-round10.md；等第十一轮独立验收报告出来后优先使用新报告。

不要默认旧任务已经完成、默认最近的 FAIL 仍未修复，或仅凭测试全绿放行跨用户安全。

## 2. 已冻结的产品范围，不得擅自改变

本产品是**给其他 HALCON 开发者使用的、通用的本地 MCP**，不是某个私有视觉项目的专用接口。

- v1 只支持 HALCON 24.11.x、HDevelop 版本的官方算子签名；不做 C#/C++/Python 签名。
- 索引来源仅限 MVTec 官方算子、官方 HDevelop 示例和官方技术指南；不扫描用户工程、不纳入第三方教程，不未经许可重分发受限 MVTec 文档/组件。
- Python + MCP SDK，stdio 传输；SQLite FTS5 与结构化索引，本地优先，不使用 Embedding、向量数据库或模型服务。
- stdout **只传 MCP 协议**，所有日志走 stderr/受控文件；工具输出应显示 HALCON 版本、来源、截断与分页。
- 七个计划公开工具：search_knowledge、get_operator、search_examples、read_example、get_guide_links、read_guide_section、halcon_usage_guide；详见 docs/mcp-interface.md。
- v1 只做知识检索与受控只读读取：不执行 HDevelop，不调试/修改用户代码，不提供图像推理。
- 安装介质 Windows Setup.exe；本机 Inno Setup 编译器 F:/Inno Setup 6/ISCC.exe。用户自主选择单一安装根（含 app/runtime/config/data/users 子目录）；共享程序与知识库所有用户只读，管理员更新，每用户私有运行数据用 SID 隔离。
- 绝不自动注册、检测、修改 Claude Code / Codex / WebCodex 客户端配置；仅给用户 README/终端手动接入指引。

## 3. 本机路径、构建与约束

- 唯一开发根：D:/Halcon MCP。测试、缓存、构建、日志都要留在其内部。
- HALCON 官方资料的本机参考目录：F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady，**只能读**，不写死进公众安装器。
- 优先 Git Bash/POSIX Bash，不用 PowerShell 后台。进入工作树先执行 source scripts/env.sh 将 TEMP/TMP/TMPDIR/uv/pycache 等指向项目。
- 当前 Python 环境：.venv/Scripts/python.exe。门禁：bash scripts/check.sh（uv锁和依赖、ruff、mypy、pytest、12项ACL探针、MCP stdio、CLI），独立审核再跑严格pytest与安全负例。
- 未经明确批准：**不创建 Windows 用户、不 runas/提权、不修改系统/真实安装根 ACL、不安装软件、不修改系统环境变量、不写 C 盘或 F 盘 HALCON、不改用户 Agent 配置、不推 Git 远端**。
- 只在项目 tmp/m0-probe 中对标记、白名单校验通过的自建合成沙箱执行 ACL 试验/清理；禁止对其他用户目录、项目外目录递归 icacls 或删除。
- Claude Code 的 run_in_background，以及 FastCtx run_background，可能在 C 盘产生 job 日志，尽量不使用；不得擅自删不属于项目的未知文件。

## 4. 里程碑与证据状态

实施计划要求顺序：M0 → M1 → M2 → M3 → M4 → M5 → M6，**M0 的 G0 是阻断门禁**（docs/implementation-plan.md）。

- M0：工程底座、安全路径/权限、FTS5只读、stdio 与并发/依赖锁的探针已经多轮通过。
- 最近一次**正式独立安全审查 PASS**：第十轮 task_bec3b930d64b，对应 Git 46515f7，报告 tmp/m0-g0-cross-user-review-round10.md；全量pytest **197 passed**，G0专项 **106 passed**，check.sh **ALL CHECKS PASSED**。
- **最新快照**：第十一轮开发 task_f38fd3d33581 已完成并本地提交 bc1c865（2026-10-22 11:59:47 +0800）；代码工作树已无开发中改动，本交接文件由旧协调者单独提交，因此最终 HEAD 可能是文档提交，应以 git log 确认为准。第十一轮独立复验尚未执行，因此这轮不算已验收。
- **G0 = UNVERIFIED**：至今没有两个不同的、真实 Windows 标准用户分别登录实测共享区只读和私有区跨用户拒绝；模拟身份和单用户ACL PASS 不等于 G0 PASS。
- M0 因 G0 未全部放行，M1 官方资源发现尚未启动；后续 M2 索引/Reader、M3 七Tool服务、M4多用户与恢复、M5 Setup.exe、M6发布回归均不得冒称已经交付。

**核心判断：在无真实双账户证据或用户明确改变验收门禁前，绝不能自行启动 M1。**


## 5. Orca 运行态交接：这些 ID 是精确引用，不是重新派单许可

- Orca 项目 / 工作树：D:/Halcon MCP。
- **原 Run ID**：run_95aa66aa1d2d。应优先继续同一个 Run，保留已有任务、审查与消息，不创建重名 Run。
- **原协调终端**：term_381d2734-bbee-4eaa-8763-a9336c0b5400（仅供历史检索；新 Codex 不应冒用旧协调身份）。
- **目前开发 Agent（Claude Code）**：term_41399018-47ef-4e0e-be1d-384bc9850b70。
- **目前独立验收 Agent（Claude Code）**：term_dbf06fe7-6b45-4fe6-9a42-dd910a67e5fd。
- **第十一轮开发 Task**：task_f38fd3d33581；dispatch ctx_e3e4964924db。最新状态 completed/succeeded，Git commit bc1c865；不得再次派发。
- **第十一轮独立验收 Task**：task_43ed4f223947。开发完成后已转成 ready。Codex 应先查是否已被派发，再启动既有 Task，不另建。
- **当前开发 HEAD**：bc1c865（第十一轮）。最近独立 PASS 版本 46515f7（第十轮），更早 fce7995（第九轮）。
- **已完成的第十轮独立安全验收**：task_bec3b930d64b = succeeded。第八/九轮审查 FAIL 是旧版本结果，其缺陷已在第九/十轮提交中修复并重新验证。

第十一轮开发声称已修复、但**待独立验收确认**的四项小范围加固（来源：第十轮审查报告 §2）：

1. 不硬编码英文 Administrators；按 well-known SID S-1-5-32-544 解析本机本地化组名，查询失败不可判定而非信任。
2. 不信任 USERNAME 环境变量；用户账户名/域来源于 Windows 身份与 SID 查询，处理域用户/间接管理员组，身份矛盾时 fail closed。
3. IdentityInfo.is_standard_user 对 elevated/token_in_administrators 自行防御不一致输入。
4. GetFileInformationByHandleEx 失败应为未确定，不能返回 AccessAttempt(ok=True) 的错误语义。

**第十一轮开发 Agent 已提交 bc1c865，代码工作树干净**。此前已通知它不要把本交接文件并入第十一轮代码提交。

## 6. G0 多用户权限模型：必须保持的安全不变量

G0 的用户价值不是简单功能测试，而是证明：共享 exe/config/SQLite 只读、不同 Windows 普通用户互相不能读取或写入各自 users/<SID> 的日志/缓存。

开发期工具 scripts/g0_cross_user.py，核心 src/halcon_mcp/security/cross_user.py；四阶段 prepare / as-user（A、B分别）/ evaluate / cleanup；具体命令与凭据边界见 docs/g0-cross-user-verification.md。该工具不应随正式 Setup 发布。

反复出现过且目前已有修复/回归的陷阱：

- users 根只有 (WD,AD,X) 无 ListDirectory，已知 SID 直接访问，不能依赖遍历 users 找对端。
- Windows AccessDenied 只把真实错误码 5 当作拒绝；不存在路径、共享冲突、异常和无法判定都不等于拒绝。
- 单用户可以伪造另一个 SID 目录、DACL deny 和 peer JSON；必须核验实际目录 owner/SID、真实账户身份与两份独立会话证据，不能仅凭转写 JSON 或普通 SHA256 输出 VERIFIED。
- junction/symlink/reparse 路径不能跟随或写穿；跨用户写权限探针已改用 CreateFileW + FILE_FLAG_OPEN_REPARSE_POINT 的**零写盘访问权**检查，降低 TOCTOU 风险。
- 真实标准用户的 TokenElevationTypeDefault（无 TokenLinkedToken）应被正确识别；UAC 过滤后的管理员账号绝不能被当成普通用户；身份/组未知时 fail closed。
- manifest 必须包含全部预期共享文件且完整性证据不能只靠可由目录 owner 重算的哈希；安全能力边界描述应从当前实际 owner 获取。

**严肃的架构限制：普通用户 A 在默认模式准备沙箱，就拥有该沙箱根目录。Windows 文件所有者拥有更改 DACL 的途径，当前普通 IO 写拒绝不能证明其无法改权限后修改共享 exe/db。** 现有 admin-owned 模式被明确降级成 ACL 形态演练，结果恒为 UNVERIFIED，也不能当作正式 G0 验收。这是正式安装单根目录/管理员所有权模型与开发期工具间需要实测覆盖的边界。

两个真实普通账户完成默认模式测试后，即使工具输出 VERIFIED，也必须**限定其证明范围**，不可默默宣布完整安装后的抗 DACL 篡改已证实。正式管理员安装根的权限语义仍需独立取证，必要时要求用户批准安全的、项目内或安装测试根内的管理员准备与两账户验证。不可用「放宽门禁」或换目录架构解决这个问题。

用户至今**没有授权**自动创建任何 Windows 测试账号、运行 runas、提权或修改系统 ACL。只可把受控步骤和所需授权告知用户；如已有两个真实标准账户则让其各自登录按文档执行，不索要口令。

## 7. Codex 在新终端中的 Orca 操作提示

启动 Codex 时，应让它能访问当前本地工作树和 Orca CLI；先确认新 Codex 的**真实终端 handle**，不要默认历史协调者 handle 可以直接代表自己。建议从 Git Bash 运行：

    cd "/d/Halcon MCP"
    source scripts/env.sh
    git status --short
    git log -3 --oneline
    orca orchestration task-list --run run_95aa66aa1d2d --json
    orca orchestration worker-show --dispatch ctx_e3e4964924db --json
    orca orchestration worker-read --dispatch ctx_e3e4964924db --limit 10 --json

如在 Orca 管理下启动新 Codex，需要把**新的协调者**绑定回原 Run 时先查看 run-current/run-show，并尝试（以新终端自己的 handle 为准）：

    orca orchestration run-use --id run_95aa66aa1d2d --from <NEW_CODEX_TERMINAL_HANDLE> --json

若绑定失败，先检查身份、旧协调归属及具体错误，不要 reset Run、清空任务历史、绕过权限或者直接冒用旧协调终端的 handle。

下一步只能按任务状态转移：

1. 先确认 task_f38fd3d33581 继续为 completed/succeeded，Git 包含 bc1c865；若出现其它新任务或工作树改动，以实时状态为准。
2. 第十一轮开发已提交，task_43ed4f223947 已 ready。发任务前再次确认没有其它协调者或 ChatGPT 自动巡检派发相同 Task。
3. 若 reviewer 终端 connected/writable、未发生已证实的自动上下文压缩，派发**既有 Task ID**，别新建同名 Task：

       orca orchestration worker-start --task task_43ed4f223947 \
         --terminal term_dbf06fe7-6b45-4fe6-9a42-dd910a67e5fd \
         --worktree "path:D:/Halcon MCP" \
         --run run_95aa66aa1d2d \
         --from <NEW_CODEX_TERMINAL_HANDLE> --json

4. 终端已关闭或不可写：使用 --agent claude 新开同角色 reviewer；若 worker-start 曾失败，先 worker-show 再用 --retry-of 原失败 dispatch，不要另建重复 Task。
5. Agent 自动压缩过至少一次上下文时才安排新继任者，并交接 Git HEAD、任务、报告、约束；「73% left」「82% left」不是压缩事件证据。
6. reviewer FAIL：读报告/复现阻断，按最小范围交给开发 Agent 修复，之后**独立复验**；同一工作树禁止两个写代码 Agent 并发。
7. reviewer PASS：停止无止境的小修复，进入真实两个 Windows 标准账户 G0 证据收集。**未经证据/用户明确决策，仍不得启动 M1。**
8. 读取 coordinator 收件箱可以用 orca orchestration check --terminal <NEW_CODEX_TERMINAL_HANDLE> --run run_95aa66aa1d2d --peek --json。收到 worker_done 先核任务状态、报告和 Git 再按 delivery ID ack。Heartbeat/口头说完成不是提交/验收证据。

若 Orca 本地 CLI 未在 Codex 终端里可用，先处理 Orca 连接/授权入口，不要假设 Codex 已自动获得当前 ChatGPT WebCodex 连接权限。


## 8. ChatGPT 定时任务：双重指挥风险

交接前曾启用、**现已由旧协调者暂停**的 ChatGPT 定时任务：**HALCON MCP Orca 自动推进**，每小时一次，可自行检查任务并对 Orca 派发后续工作。

**2026-10-22 12:04（台北时间）旧协调者已调用 ChatGPT 任务管理停用该自动化，返回 is_enabled=false。Codex 正式接管前仍应再次核实未被恢复。** 否则 ChatGPT 自动任务和 Codex 可能同时向同一个 Orca Run 派单，造成重复任务和写入冲突。

本次交接**已执行停用动作**；但此状态以后可能改变，不能只靠本文件长期断言。普通 Codex/Orca CLI 不等于 ChatGPT 自动化管理接口，不要假装已经关闭。另有不相关的 GitHub 工单每日跟踪任务，勿误关。

## 9. 新 Codex 第一条工作指令（可原样使用）

你现在接替我在 HALCON Knowledge MCP 项目中的**主协调者**角色，而不是从零重写或同时充当开发、审查两个角色。项目位于 D:/Halcon MCP。首先完整阅读 AGENTS.md 与 docs/CODEX_HANDOFF.md，再读取其中列出的冻结决策、实施计划、G0 报告。

接管前先用 Git Bash/source scripts/env.sh 检查 Git 和 Orca。交接快照：开发 task_f38fd3d33581 已 succeeded，commit bc1c865；复验 task_43ed4f223947 已 ready。启动前核实没有其它协调者/定时任务已派该审查；不要重复派单。验收失败则最小整改并重新独立复审。

遵守已冻结的 HALCON 24.11/HDevelop/官方资料/stdio/单安装根/手动接入/Windows ACL 限制。所有文件/缓存仅在 D:/Halcon MCP；未授权不能操作系统账户、提权、系统 ACL、真实安装根、C 盘、F 盘 HALCON 或远端。Orca agent 已压缩上下文的判断必须有明确证据，不能按剩余比例猜测。

第十轮安全复验虽然 PASS，但真实两个 Windows 标准用户的跨用户 ACL 尚未实测，G0 = UNVERIFIED；M0 不得最终放行，M1 不得启动。第十一轮安全审查完成后，优先向用户说明真正缺失的双账户实测和必要授权，不进行无限非阻断代码迭代。旧协调者已暂停 ChatGPT 的 Orca 每小时自动任务，正式接管时仍应复查，防止双重指挥。

## 10. 接棒核验清单

- [ ] 确认新 Codex 的 Orca 终端身份及对原 Run 的实际读取/派单权限。
- [ ] 确认 ChatGPT 的 HALCON MCP 自动巡检已经在正式交接时停用。
- [ ] 确认最新 Git HEAD 至少包含 bc1c865、代码工作树无异常改动；不可覆盖其他 Agent 的新工作。
- [ ] 确认第十一轮开发 task_f38fd3d33581 已成功，commit bc1c865。
- [ ] 不重复创建第十一轮独立审查：现有 task_43ed4f223947。
- [ ] 执行并审核 scripts/check.sh、严格pytest、独立安全负例和审查报告。
- [ ] G0 若无两真实普通账户会话，继续记为 UNVERIFIED，不进入 M1。
- [ ] 真权限测试需要用户明确许可；绝不擅自创建/改账户或真实 ACL。
- [ ] 对用户汇报：Task/dispatch、commit、实际测试、阻断/风险、下一步。

**交接后优先级**：第十一轮开发 bc1c865 已完成 → 派发 ready 的既有复验 task_43ed4f223947 → 真实双标准用户 G0 计划/授权 → 管理员安装根与默认A-owner沙箱证明边界 → 门禁正式放行 → M1。

