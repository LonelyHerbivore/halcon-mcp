"""Managed HALCON MCP guidance blocks for per-user Agent instruction files.

Only the marker-delimited block is owned by HALCON MCP. All other text remains
under the user's control. This module does not run client registration commands.
"""

from __future__ import annotations

import codecs
import os
import re
import stat
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

BEGIN = "<!-- halcon-mcp:begin -->"
END = "<!-- halcon-mcp:end -->"

GUIDANCE_TEXT = """## HALCON Development
For HALCON/HDevelop image-processing tasks, prefer the `halcon` and `halcon-runtime` MCP tools when available. Use native HALCON operators and HDevelop for algorithm development, testing, and debugging.
These preferences apply to HALCON vision algorithms. For general software development, installers, MCP server implementation, and other tasks, use the tools and languages appropriate to those tasks.
### Solution discovery
For open-ended or complex localization, matching, measurement, calibration, registration, defect detection, or unexplained robustness failures, first identify the goal, constraints, and image variations. Before choosing an algorithm, prefer `get_guide_links` or `search_knowledge(kind="guide")` to discover official solutions; read a few relevant pages with `read_guide_section` and inspect official examples with `search_examples` / `read_example` as needed.
For simple thresholding, morphology, or tasks with specified operators or a clear edit, go directly to operators and examples. Guide discovery uses the guide-specific tools; `kind="all"` keeps its operator/example/guide ordering.
If no relevant guide is found or a page is unreadable, record the actual result and continue with examples, operators, and experiments. Preserve HALCON version, source, and page references. Treat guide hits as candidate evidence; choose a small set of testable approaches and verify actual detection quality with Runtime. After repeated same-cause failures, reconsider the approach using new official evidence.
### Operator knowledge
Prefer `get_operator`, `search_examples`, and `halcon_usage_guide` over guessing HALCON operator signatures, parameters, or behavior.
Batch related `get_operator` queries (up to 10 names). Start with `detail="compact"` and request `detail="full"` when needed.
Prefer native batch operators, iconic object arrays, and tuple operations over equivalent per-object loops when their semantics match. Batch support does not imply internal parallel execution.
### Existing HDevelop source
For saved `.hdev` / `.hdvp` / `.hdpl`, use the Runtime MCP `read_hdevelop_code` first (`procedure`, `start_line`, `limit`, `search`); `halcon-mcp hdev show` is a read-only terminal alternative. Prefer this code view over raw XML.
Use 1-based Procedure-local `body_line` positions, not XML physical lines. Carry `file_sha256` as `expected_sha256` for pagination and edits; on `file_changed`, reread first. Check `incomplete_semantic_view` and its warnings before editing.
For saved-file changes, use the Runtime MCP `edit_hdevelop_code(mode="edit")` (the default) with `path`, `expected_sha256`, and `edits[]`. Line edits specify `procedure`, `operation=insert|replace|delete`, and `start_line` (optional `end_line`); use `position=before|after` for insertion and `expected_text` for replacement/deletion. Existing native `.hdpl` libraries also support `create_procedure`, `update_procedure`, and `delete_procedure`; update can replace the complete body, ordered parameters, visibility, or documentation. Batch independent changes against the same original snapshot; retain other Procedures unchanged.
先调用 `dry_run=true`，检查 `diff` 与 `edits_applied`，再以 `dry_run=false` 提交同一编辑；`file_changed` 时重新读取并规划。
编辑失败优先依据单次错误对象修正：`expected_text_mismatch` 的 `error.actual_text` 是目标节点文本，`error.context` 给出前后各三行及 `body_line/kind/text`；Procedure 级正文由 `actual_text` 完整覆盖，`context=[]` 去重。确认目标后用 `actual_text` 修正 `expected_text`；行号偏移时先核对 `error.closest_match.status="unique"` 的行区间与 `text` 再修正位置和期望文本。`ambiguous/unavailable` 时结合实际文本和上下文确认目标。`invalid_edit` 的 `error.lines` 逐行给出 `body_line/kind/text`，按相同类型分段 replace；replace 可用 `kind="auto"` 沿用同类节点类型，混合区间返回逐行诊断，insert 使用显式 `statement/comment`。修正后再次 dry-run，再提交同一 SHA。
Dry-run performs structural checks only (`validation.status=UNVERIFIED`); a commit can perform non-executing HDevEngine load validation. Reread using `new_file_sha256`, then call `validate_hdevelop(path=..., procedure=..., validation_level="body", expected_sha256=...)` on the final saved version. `structure` checks source structure; library `load` checks the import declaration; `body` parses the selected Procedure and reachable dependencies without execution. Inspect `coverage` for each layer. Explicitly `run_hdevelop` and verify output assertions; call library Procedures through a `.hdev` driver with an exact import.
Operate on saved files under authorized work roots; copy official HALCON examples before modifying them. Unsaved HDevelop editor changes are outside this disk view. Reserve raw XML inspection/writing for targeted diagnostics or unavailable MCP tools, preserving unaffected source bytes.
### 受保护 HDevelop 源码
`password_required` 出现时，直接向用户询问本次密码，并说明密码可能出现在对话、终端记录及本机进程列表；工具回执省略密码，产品不额外保存密码。
取得授权后调用 Runtime `convert_hdevelop_source(action="unprotect", path=..., expected_sha256=..., protection_scope=[...], work_dir=..., password=...)`。work_dir 使用用户授权的现有目录；protection_scope 列出原件全部受保护 Procedure。仅开放 #58 实测的整 .hdev、单 .hdvp、全保护同密码 .hdpl，部分/混合/多密码布局按回执拒绝。
转换返回普通临时 candidate_path 与 candidate_sha256；独立于 HDevelop GUI，按既有 read/edit/validate 流程在候选上先预览再编辑。原件先保持原样。
复保前取得实际调用验证的明确授权，再调用同一工具 action="reprotect"，带原件 SHA、candidate_path/candidate_sha256、授权正文 procedures 和 verification_check；全库统一密码保护的 `.hdpl` 还可通过 `added_procedures`、`renamed_procedures`、`interface_procedures` 显式授权 Procedure 新增、改名或接口调整。库还须提供 verification_code（纯 HDevelop 验证正文），由工具添加确切候选 import 后执行并检查 verification_check 为真；.hdev 直接执行 main 并核对其输出断言。Private 正文经可达的 Public 入口验证。
静态可解析的同盘源码依赖保留相对布局并核对版本；既有编辑/验证快照也随明文工作目录回收。工具严格保留未授权 Procedure 及文件元数据，官方复保（含新增/改名过程）后以原密码重开并独立实际调用，明文清理成功后才在 Windows 本地文件事务内核对 SHA 并原子提交；文件系统事务能力缺失时返回 capability_unavailable。失败按结构化回执修正；取消或结束时调用 action="discard" 清理 candidate_path，无需密码。所有转换都使用本次参数，无凭据会话或 GUI 常驻依赖。
### New HDevelop programs
Prefer Runtime MCP `edit_hdevelop_code(mode="create")` for native HDevelop files. `.hdev` accepts `code` with fixed `main`; `.hdvp` accepts `code`, a `procedure` matching the file stem, and optional `parameters`; `.hdpl` accepts only a non-empty `procedures` list, with unique legal non-`main` names, non-empty `code`, and optional `parameters`, `visibility="public"|"private"`, and `documentation` (a string or the existing `fields`/`parameters` structure). `.hdpl` names are independent of the file stem and contain a native empty `<library />` marker. For all formats, provide one complete statement per physical line, retaining comments, blank lines and indentation; create mode omits `expected_sha256` and `edits`.
Use `dry_run=true` to inspect `preview`, `predicted_sha256` and validation scope, then submit the same create request with `dry_run=false`. Creation is exclusive: on `target_exists`, read the existing file and use the saved-source edit workflow above. Create rejects unknown fields and source over 4 MiB; `procedures` is only valid for `.hdpl`.
After creation, use `read_hdevelop_code`, carry the committed `file_sha256` into subsequent edits, then call `validate_hdevelop`. Execute only with explicit `run_hdevelop` and verify actual outputs. Structural checks report `UNVERIFIED`; `.hdvp` import-only validation leaves its body unverified until a real call.
When source-creation MCP is unavailable, use `halcon-mcp hdev new` as the fallback; see `halcon_usage_guide(topic="generating")` for examples.
### HDevelop experiments
When comparing parameters or processing alternatives, share common preprocessing and intermediate objects.
- Compute unchanged upstream operations once.
- Apply candidate parameters to the same source objects.
- Keep separately named Region, Image, or XLD results when visual comparison is needed.
- Collect candidate metrics in compact control tuples.
- Prefer one HDevelop experiment over multiple scripts with duplicated preprocessing.
For example, compute `connection` once, then apply several `select_shape` operations to the same connected regions. Use separate scripts for independent algorithms, changed upstream processing, or failure isolation.
Use parameter loops when appropriate. Preserve successful candidates and their parameters instead of repeatedly rebuilding the same experiment.
### Execution and inspection
Prefer `halcon-runtime` tools for HDevelop execution and object inspection.
Use `run_hdevelop` with `outputs` for required control values and `capture_iconic` / `capture_control` for objects that need subsequent inspection.
Use `observe` to obtain statistics and previews during the same execution. Use `inspect_runtime` with the returned `run_id` to inspect other captured objects without rerunning the script.
Use `open_view`, `update_view`, and `capture_view` for detailed visual inspection. Reuse existing views when practical.
Captured references belong to their originating run and remain subject to Runtime lifetime rules. Avoid assuming that objects captured by one run can be passed directly into another run.
Use `sweep_parameters` for independent parameter executions when appropriate. Prefer shared in-script experiments when expensive intermediate results can be reused.
Request only the metrics and previews needed. Follow returned truncation and pagination information when additional data is required.
### Debugging and auxiliary tools
Use actual HALCON error codes, operators, statements, and source locations when available. Correct the identified problem before rerunning.
Prefer native HALCON operators over reimplementing image-processing algorithms in Python, NumPy, OpenCV, or custom scripts.
Python and shell tools remain appropriate for file operations, logging, automation, test orchestration, and other auxiliary tasks.
Keep temporary experiments organized inside the task workspace. Avoid duplicate scripts and redundant intermediate files.
If a required MCP tool is unavailable, report the limitation and continue with available tools when appropriate.
### Final verification
After the final HDevelop source modification, validate and execute that exact version.
Verify all required input images, detection counts, object geometry, contours, centers, and visual outputs as applicable.
Distinguish execution success, observation success, and verified algorithm correctness.
For cross-file failures, inspect every `failure.errors[]` entry and its `source_file/source_sha256/procedure/body_line/resolved`; retain unresolved reasons and reread changed sources. After two same-cause failures, gather new evidence before retrying.
Algorithm accuracy requires an independent reviewed Golden and spatial matching; otherwise report `UNVERIFIED`. Record tool traces with passwords redacted, and keep credentials out of source files, logs, and reports.
Before closing a session, discard outstanding plaintext candidates with `convert_hdevelop_source(action="discard")`, release captured references with `release_runtime_objects`, then close the MCP stdio connection so the service recycles its Worker.
Report actual results, unresolved failures, and relevant artifact paths.
## HALCON 代码风格
- 最终交付的 HALCON 代码先调用 halcon-style-develop：读项目规范、按规范实现、经独立只读 subagent 审查通过。
- 探针/实验代码不受该规范约束。
- 提炼或切换代码风格只能由用户显式调用 halcon-style-author，不要自行触发。
- 项目规范不存在时先问用户，不要自行生成。
"""
BEGIN_LINE = re.compile(r"^[ \t]*" + re.escape(BEGIN) + r"[ \t]*\r?$", re.MULTILINE)
END_LINE = re.compile(r"^[ \t]*" + re.escape(END) + r"[ \t]*(?=\r?$)", re.MULTILINE)


class GuidanceConflict(ValueError):
    """Malformed markers, unsafe path, or concurrent file modification."""


@dataclass(frozen=True)
class GuidanceResult:
    path: Path
    status: Literal["created", "updated", "unchanged", "removed", "missing"]


def guidance_path(client: str, *, env: Mapping[str, str] | None = None) -> Path:
    """Resolve the original user's real Agent configuration directory."""
    if client not in ("codex", "claude", "dsh", "antigravity"):
        raise ValueError(f"unsupported agent: {client}")
    values = os.environ if env is None else env
    profile = values.get("USERPROFILE")
    home = Path(profile) if profile else Path.home()
    if client == "codex":
        root = Path(values.get("CODEX_HOME") or home / ".codex")
        name = "AGENTS.md"
    elif client == "dsh":
        root = Path(values.get("DSH_HOME") or home / ".dsh")
        name = "AGENTS.md"
    elif client == "antigravity":
        root = home / ".gemini"
        name = "AGENTS.md"
    else:
        root = Path(values.get("CLAUDE_CONFIG_DIR") or home / ".claude")
        name = "CLAUDE.md"
    if not root.is_absolute():
        raise GuidanceConflict(f"Agent configuration directory must be absolute: {root}")
    return root / name


def _decode(raw: bytes) -> tuple[str, str, bytes]:
    for bom, codec in (
        (codecs.BOM_UTF8, "utf-8"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ):
        if raw.startswith(bom):
            return raw[len(bom) :].decode(codec), codec, bom
    try:
        return raw.decode("utf-8"), "utf-8", b""
    except UnicodeDecodeError:
        try:
            return raw.decode("gb18030"), "gb18030", b""
        except UnicodeDecodeError as exc:
            raise GuidanceConflict("Unsupported instruction-file encoding") from exc


def _bounds(text: str) -> tuple[int, int] | None:
    begin_count, end_count = text.count(BEGIN), text.count(END)
    if begin_count == end_count == 0:
        return None
    starts, ends = list(BEGIN_LINE.finditer(text)), list(END_LINE.finditer(text))
    if begin_count != 1 or end_count != 1 or len(starts) != 1 or len(ends) != 1:
        raise GuidanceConflict("HALCON MCP markers are missing, malformed, or duplicated")
    start, end = starts[0].start(), ends[0].end()
    if starts[0].end() >= ends[0].start():
        raise GuidanceConflict("HALCON MCP marker order is invalid")
    return start, end


def update_guidance(path: Path, action: Literal["install", "remove"] = "install") -> GuidanceResult:
    """Replace only our managed block, atomically and idempotently."""
    if action not in ("install", "remove"):
        raise ValueError(f"unknown action: {action}")
    if path.is_symlink() or path.parent.is_symlink():
        raise GuidanceConflict(f"Refusing to update a symlink: {path}")
    exists = path.exists()
    if exists and not path.is_file():
        raise GuidanceConflict(f"Target is not a regular file: {path}")
    if not exists and action == "remove":
        return GuidanceResult(path, "missing")

    original = path.read_bytes() if exists else b""
    text, codec, bom = _decode(original)
    newline = "\r\n" if "\r\n" in text else ("\r" if "\r" in text and "\n" not in text else "\n")
    bounds = _bounds(text)

    if action == "remove":
        if bounds is None:
            return GuidanceResult(path, "missing")
        start, end = bounds
        if text[end:].startswith(newline):
            end += len(newline)
        prefix, suffix = text[:start], text[end:]
        if prefix.endswith(newline):
            prefix = prefix[:-len(newline)]
        updated = prefix + suffix
        outcome: Literal["created", "updated", "unchanged", "removed", "missing"] = "removed"
    else:
        block = BEGIN + newline + GUIDANCE_TEXT.rstrip().replace("\n", newline) + newline + END
        if bounds is None:
            separator = "" if not text or text.endswith(("\r", "\n")) else newline
            separator += newline if text else ""
            updated = text + separator + block + newline
            outcome = "created" if not exists else "updated"
        else:
            start, end = bounds
            updated = text[:start] + block + text[end:]
            outcome = "updated"

    rendered = bom + updated.encode(codec)
    if rendered == original:
        return GuidanceResult(path, "unchanged")
    if not exists:
        path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.halcon-mcp-", dir=path.parent)
    try:
        if exists:
            os.chmod(temp_name, stat.S_IMODE(path.stat().st_mode))
        with os.fdopen(fd, "wb") as stream:
            stream.write(rendered)
            stream.flush()
            os.fsync(stream.fileno())
        if exists:
            if not path.exists() or path.read_bytes() != original:
                raise GuidanceConflict("Instruction file changed concurrently")
        elif path.exists():
            raise GuidanceConflict("Instruction file appeared during update")
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    return GuidanceResult(path, outcome)
