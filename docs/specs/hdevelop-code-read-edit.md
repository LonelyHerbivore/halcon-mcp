# HALCON MCP：HDevelop 代码读取与精准编辑（to-spec）

- 状态：Ready for Agent（仅规格，待开发）
- 日期：2026-11-05
- 目标版本：HALCON 24.11.x、Windows、本地 Runtime MCP
- 关联：M7 HDevelop 生成/结构校验、M9 Runtime、Issue #38 错误定位、ADR-0001（知识/运行隔离）、ADR-0008（实验工作台草案）
- 约定工具名：`read_hdevelop_code`、`edit_hdevelop_code`

## Problem Statement

HALCON 开发者在 HDevelop 中看到简洁的算子、控制流、注释和 Procedure；Agent 用通用文件工具读取 `.hdev/.hdvp` 时却直接得到大量底层文件标记、结构和不同的物理行号。它需要额外转换代码、消耗上下文，并在调试或修改时重新寻找目标位置。多 Procedure 情况尤其容易混淆。

现有项目已经有 HDevelop 读取器、XML 生成器、结构检查器及 Runtime 的 Procedure 错误位置映射，但读写和校验尚未使用一致的位置模型：旧读取器/静态检查器曾采用跨 Procedure 的连续编号；#38 Runtime 错误定位采用 Procedure 内独立编号。直接以现有 XML 生成器重写用户文件还可能改变无关格式、注释、接口或文档。

用户期望：Agent 读到与 HDevelop 编辑器接近的纯 HDevelop 代码；可以按 Procedure 和代码位置精确修改；底层文件结构、行号转换和保真处理都由 MCP 完成；改完的程序仍能在 HALCON 中打开并验证。

## Solution

在现有可选的 Runtime MCP 上新增两个工具：

- `read_hdevelop_code`：读取真实 `.hdev/.hdvp` 文件，输出纯 HDevelop 代码视图、Procedure 列表与接口参数、准确的代码位置、文件版本及分页信息。默认响应不出现原始 XML 标签、属性、片段或 XML 物理行号。
- `edit_hdevelop_code`：按 Procedure + 代码行区间及预期旧代码实施批量插入、替换、删除；先校验文件版本与目标内容，只修改对应的底层代码节点，保留其余原文件字节；返回 HDevelop 风格的 diff、校验结论与新版本标识。

两者与 `validate_hdevelop`、`run_hdevelop` 复用一个内部源码位置/语义模型，使 Agent 读取、编辑和诊断同一文件时使用一致的位置标识。内部允许维护底层物理位置以完成无损修改；客户端新工具只获得代码视图。现有 Runtime 错误回执保留向后兼容字段。

这项能力是“编辑用户明确指定的程序文件”的新入口；既有 `run_hdevelop` 的隔离副本与用户原文件只读承诺继续有效。Knowledge MCP 七个工具、官方知识源和独立 Worker 执行架构保持不变。

## User Stories

1. As a HALCON developer, I want Agent to read HDevelop code without XML markup, so that it focuses on algorithm logic.
2. As an Agent, I want to see the available Procedures before choosing one, so that I understand the program structure.
3. As an Agent, I want the Procedure's iconic/control input and output parameters, so that I can understand and call it correctly.
4. As an Agent, I want code comments, blank comment lines and indentation retained, so that the view remains readable and faithful.
5. As an Agent, I want disabled lines and other behavior-relevant HDevelop state represented accurately, so that I do not accidentally change execution semantics.
6. As an Agent, I want unsupported or unrepresentable semantic features reported, so that I can avoid acting on an incomplete view.
7. As an Agent, I want each line to identify its Procedure and consistent code line index, so that I can target changes precisely.
8. As an Agent, I want error locations from Runtime to resolve to the same code view, so that debugging does not require searching physical file lines.
9. As an Agent, I want a complete response for small files and bounded, resumable pages for large files, so that context is used efficiently.
10. As an Agent, I want to know whether a response is partial and which file version it represents, so that I do not mistake an excerpt for the full source.
11. As an Agent, I want to edit specific statements or comments by Procedure and line range, so that I can work directly in HDevelop terms.
12. As an Agent, I want to submit several independent changes in one operation, so that multi-line edits do not require repetitive tool calls.
13. As an Agent, I want the expected previous source and file hash checked before writing, so that stale edits cannot silently overwrite newer code.
14. As a HALCON developer, I want code outside the selected edit range to remain byte-identical, so that my existing metadata, formatting and settings are preserved.
15. As an Agent, I want a dry-run HDevelop diff and clear post-write diff, so that I can verify exactly what changed.
16. As an Agent, I want a load/structure validation result with explicit scope, so that I can distinguish a valid source file from an algorithm that was successfully executed.
17. As a HALCON developer, I want failed or unsupported edits to leave the original file unchanged, so that my project stays recoverable.
18. As a HALCON developer, I want edits restricted to explicitly authorized program locations, so that an MCP call cannot change official HALCON resources or unrelated paths.
19. As a HALCON developer, I want the source version actually validated or executed to be identifiable, so that I can correlate evidence with the edited file.
20. As an Agent, I want to use the same functionality through a simple CLI entry for reading, so that terminal-driven workflows can avoid raw XML as well.
21. As a maintainer, I want the former readers, static checks and Runtime failure mapping to share the position rules, so that fixes do not create different line-number conventions.
22. As a maintainer, I want the existing Knowledge and Runtime interfaces to remain compatible, so that a new code tool does not disrupt current users.
23. As an acceptance reviewer, I want to observe a fresh Agent read-edit-validate cycle on a real HALCON file, so that tool usefulness is demonstrated at the user-facing seam.

## Implementation Decisions

1. **Scope and placement.** Add the two named tools to the existing Runtime MCP; keep Knowledge MCP read-only with seven tools. Pure code reading and static parsing must work without starting a HDevEngine Worker. Editing is a separate, explicit file-write action and is restricted by the Runtime's authorized work roots. Never modify official HALCON installation/example sources through this tool.
2. **Single semantic and location source.** Factor common HDevelop document parsing and position resolution from the existing readers, validators and Runtime error mapper. One Procedure owns its own 1-based body-line index, including comments and relevant blank nodes; do not flatten multiple Procedures into one public line space. Existing legacy fields retain their documented meanings and are adapted rather than silently redefined.
3. **Honest editor-line semantics.** `body_line` is the public stable code-view index, scoped by `procedure`. Use real HALCON 24.11 examples to compare this index with editor-visible line numbers. Only claim exact HDevelop editor alignment for verified cases; when they diverge, return an unambiguous code-view index and have Runtime map diagnostics internally. Do not guess a location when the Procedure or position is ambiguous.
4. **No XML in new tool results.** Return readable code, Procedure names/parameter signatures, concise non-XML metadata, `file_sha256` and pagination markers. Never expose XML fragments, tags, physical-line mappings or raw structural dumps in these two tools. Format/parsing failures use concise code-oriented diagnostics. The internal parser may track physical offsets; existing Runtime `failure.physical_line` remains for backward compatibility.
5. **Semantic completeness before editability.** Preserve statements, control flow, comments (including empty comments), ordering, indentation and Procedure interface. For disabled statements, special code lines, documentation and other discovered semantic states, use fixture-backed rendering; when a behavior-affecting state cannot be represented reliably, mark that view incomplete and reject edits requiring that interpretation. Unaffected opaque metadata is retained byte-for-byte internally.
6. **Read contract.** Input: `path`, optional `procedure`, `start_line`, `limit` and optional literal code search. Return Procedures and parameter signatures plus the requested source view. Small files may be returned in full; large responses have `total_lines`, `returned`, `truncated`, `next_line` and `file_sha256`. Pagination follows the same file version, otherwise returns a change/conflict result.
7. **Edit contract.** Input: `path`, required `expected_sha256`, `edits[]`, optional `dry_run`. Each edit identifies a Procedure, an operation (`insert`/`replace`/`delete`), a 1-based code position or inclusive range, expected old text where applicable, and new text/lines. Specify insert before/after behavior; multi-edit positions always refer to the original snapshot; reject overlapping or ambiguous edits instead of guessing.
8. **Surgical preservation.** Apply changes to the exact underlying code spans/nodes, using safe escaping and honoring existing encoding/newline conventions. Do not serialize the entire document simply to replace one statement. Unselected byte ranges remain byte-identical, including Procedure metadata and comments. Read/no-op produces no file changes.
9. **Optimistic concurrency and commit.** Recheck full-file SHA and expected old contents immediately before write. Prepare a validated temporary candidate, then replace the intended file only after checks pass; on failure leave the original intact and report the reason. Handle Windows replacement failures without claiming success. Concurrent edits in an unsaved HDevelop editor buffer are outside disk visibility: docs and tool description must tell the Agent to operate on saved files.
10. **Validation truthfulness.** Before commit require format and structural checks. Where HALCON is available, attempt non-executing HDevEngine/HDevelop load/parse validation on the candidate, with a precise `validation_level` and PASS/FAIL/UNVERIFIED result. For external Procedures, loading/import alone may not parse their body; explicitly report this limitation. Running algorithmic code is a separate opt-in `run_hdevelop` operation. Missing HALCON or incomplete validation must never be reported as full validation success.
11. **Consistent diagnostic provenance.** Read/edit return source hash; `validate_hdevelop`/`run_hdevelop` retain actual executed-file origin and hash. In isolated-copy runs, report source-version attribution only when verified. Resolve Runtime `body_line` to the code-view location via the shared mapping while preserving legacy responses.
12. **Support first, expand later.** Initial supported formats are real HALCON 24.11 `.hdev` and `.hdvp`. Support local Procedures and explicit imports as read-only information. Full external Procedure dependency resolution, `.hdpl`, Procedure/interface refactoring and IDE integration are later work. Unknown file shapes should fail safely instead of being rewritten.
13. **Agent discoverability.** Give tools short, action-oriented descriptions and add usage guidance to the managed global HALCON instruction section: prefer `read_hdevelop_code` and `edit_hdevelop_code` for existing HDevelop programs; use the new read-only CLI `hdev show` where terminal access is more convenient. Keep fallback developer diagnostics but avoid routine raw-file reading. Update guidance via the existing managed-block mechanism, preserving user text outside that block.
14. **Boundedness and compatibility.** Respect existing authorized-path, size, time, stdio and structured-error conventions. Keep legacy `hdev new|check`, `read_example`, Runtime failure fields, Worker lifecycle, `observe` and all Knowledge tools compatible. No new database or installation process is required merely for code parsing; installer distribution of the updated Runtime/tool guidance follows the normal release path.

## Testing Decisions

**Primary acceptance seam:** a real MCP stdio client calls `read_hdevelop_code` → `edit_hdevelop_code` → `read_hdevelop_code` → existing `validate_hdevelop`; optional `run_hdevelop` is used only for test fixtures with safe execution. The assertions inspect returned HDevelop code, source hashes, on-disk byte differences and HALCON's actual load behavior rather than private parser internals.

1. **Real-source read fidelity.** Real HALCON 24.11 `.hdev/.hdvp` files with multiple Procedures, parameter interfaces, comments, blank comments, Unicode, escaping, imports, control flow and formatting produce complete and correctly ordered code views with no XML output.
2. **Semantic-state fixtures.** Sample disabled lines, special lines and metadata as saved by HDevelop itself; verify faithful rendering/preservation or explicit `incomplete_semantic_view` and safe edit refusal.
3. **Line-number agreement.** Compare Procedure-specific code indices against the actual HDevelop editor, and against #38 Runtime multi-error and named runtime-error fixtures. Cross-Procedure aliases, unlocated errors and changes in commented lines never target a different statement.
4. **Read pagination/identity.** Large program pages resume without omissions or duplicates; truncated outputs are flagged; file modification between pages returns a version conflict.
5. **Surgical edit.** Single and batched insert/replace/delete preserve all unselected bytes (including interface/docs/whitespace) and produce expected HDevelop diffs. Zero-change dry-run leaves SHA and file untouched.
6. **Conflict and failure atomicity.** Mismatched hash, changed expected text, duplicate ambiguous target, overlapping edits, malformed input, read-only file and inaccessible target all fail without changing the original.
7. **Validation separation.** A structurally valid but syntactically invalid HDevelop statement is detected at the highest available non-executing validation seam; invalid `.hdvp` bodies are never claimed fully validated solely from import. Running remains explicitly separate.
8. **Safety boundary.** Authorized work-root read/write is exercised with in-root and out-of-root paths, traversal and reparse-point cases. Do not add Windows multi-user/SID/ACL test gates.
9. **Compatibility regression.** Existing M7 file creation/checking, #38 error location and M9/M10 Runtime tests retain their prior public behavior; Knowledge MCP remains seven-tool/only-official-knowledge.
10. **Fresh-Agent end to end.** In a clean Claude Code/Codex session, read a real multi-Procedure file, edit two locations, validate, reopen in HDevelop and inspect result. Record tool usage, raw-XML fallback count, errors/retries and context size; compare with the existing file-tool baseline. No fabricated token or efficiency gains.

Prefer reuse of existing reader/validator, real HALCON and stdio acceptance fixtures. Unit-test abnormal formats and byte-span mapping only where the public seam cannot isolate the cause.

## Out of Scope

- Full HDevelop IDE, unsaved editor-buffer synchronization, breakpoints, step debugging and GUI automation.
- Cross-file renaming, Procedure interface migrations, automatic import dependency resolution, complete `.hdpl` editing.
- Arbitrary XML rewriting, entire-document reformatting, broad automatic code refactoring or unsolicited source modification.
- New experiment/workbench state management, Golden assessment, algorithm quality optimization and GPU/CUDA work.
- Automatic execution of edited user scripts; it remains an explicit Runtime operation.
- New multi-user Windows ACL/SID test gates, installer execution, automatic release or Agent registration in this spec task.

## Further Notes

- The local source baseline must be checked at implementation start: the active worktree can differ from the latest #38 branch/main. Existing flattened-number conventions cannot be copied into the new public API.
- Existing M9 decisions guarantee original-file immutability during `run_hdevelop`. New writes must flow exclusively through the separately invoked `edit_hdevelop_code` tool and must not relax this guarantee.
- This spec is intentionally limited to the two code-facing tools and their shared model. Work begins after scheduling; publishing a `ready-for-agent` issue is not implementation approval or evidence that tests have passed.
