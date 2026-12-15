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

# Use a self-contained example unrelated to the client acceptance task. Both edits
# refer to the original three lines, so the unchanged first line tests anchoring.
EDIT_EXAMPLE = r"""
```hdevelop
* Count samples before computing a mean
Values := [2, 4]
tuple_length (Values, Count)

* Return zero for an empty sample
Mean := 0
if (Count > 0)
    tuple_mean (Values, Mean)
endif
```

Original `main` (body_line 1-3)
```hdevelop
tuple_length (Values, Count)
* TODO
Mean := -1
```

`edit_hdevelop_code` (substitute the actual path and file_sha256)
```json
{"path":"D:/work/mean.hdev","expected_sha256":"<file_sha256>","dry_run":true,"edits":[
  {"procedure":"main","operation":"insert","start_line":1,"position":"before","kind":"auto",
   "new_lines":["* Count samples before computing a mean","Values := [2, 4]"]},
  {"procedure":"main","operation":"replace","start_line":2,"end_line":3,"kind":"auto",
   "expected_text":"* TODO\nMean := -1",
   "new_lines":["","* Return zero for an empty sample","Mean := 0","if (Count > 0)","    tuple_mean (Values, Mean)","endif"]}
]}
```
"""

PROJECT_STYLE = (
    "First read `halcon-mcp/HALCON_CODING_STANDARDS.md` at the project root if present. "
    "Follow its confirmed indentation, spacing, stage breaks and purpose comments. "
    "Project rules take precedence over examples. Without explicit skill invocation, "
    "do not start a style scan, profile extraction or independent review."
)

EDIT_GUIDE_ZH = (
    "编辑或新建前先读取项目已有的 halcon-mcp/HALCON_CODING_STANDARDS.md，"
    "按已确认的缩进、间距、阶段空行与目的注释约定实现。项目规则优先于示例。"
    "halcon-style-develop 和 halcon-style-author 仅由用户显式调用，日常不启动风格扫描、提炼或独立审查。\n"
    "已有文件先用 read_hdevelop_code 读原文，将 file_sha256 作为 expected_sha256。edits[] 都按同一原始快照内从 1 起的 "
    "Procedure body_line 定位，不重叠，不在同一位置重复插入。insert 用 position=before|after，"
    "replace/delete 核对 expected_text。省略 kind 时 insert 默认 auto，replace 继承同类选区类型并拒绝混选。"
    '混选或转换类型的 replace 要按新文本逐行识别，须显式用 kind="auto"。与 create 一样，空白行和'
    "忽略前导空白后以 * 开头的行是注释，其余为语句，保留原文。显式 statement/comment 严格校验新文本。"
    "用 statement 或 auto 将混合选区覆盖为纯语句会删除未写回的注释和空行。\n"
    "遇到 expected_text_mismatch，核对 error 的 procedure、start_line/end_line、expected_text、"
    "error.actual_text、error.context（前后各三行，Procedure 正文去重为 context=[]）和 error.closest_match。"
    "只有 unique 才提供候选行区间、text 和 similarity，ambiguous/unavailable 时按原因和上下文确认。"
    "诊断在预览、提交和 compact/full 中一致。选区类型冲突时 invalid_edit 的 "
    "error.lines 逐行给出 body_line/kind/text，可按类型分段。修正后重新预览，file_changed 时重读并重新规划。\n"
    "先 dry_run=true 核对完整 diff 的增删行与 edits_applied，新建检查 preview 与 predicted_sha256。"
    "预览仅结构检查（validation.status=UNVERIFIED）。同一输入只改 dry_run=false 提交，"
    "编辑仍传原 expected_sha256 原子替换，新建省略 expected_sha256 和 edits 并独占创建。"
    '默认 detail="compact" 提交可仅给 diff_summary，保留哈希、validation 和编辑的 edits_applied，'
    'detail="full" 给完整回执。编辑不隐式执行或回读。\n'
    "用提交的 new_file_sha256（新建用 file_sha256）作为 expected_sha256 调 read_hdevelop_code，"
    "按新行号核对类型、文本、缩进、注释、空行及相邻未改动行。发现偏差停止交付并报告。"
    '同一 SHA 调 validate_hdevelop(validation_level="body", expected_sha256=...) 做非执行正文解析，'
    "再显式 run_hdevelop 核对执行 SHA 和实际输出断言。库用精确 import 的 .hdev 驱动调用。\n"
    "分阶段参考与同一原始快照的混排请求（替换实际路径与 SHA）\n"
    + EDIT_EXAMPLE
)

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
""" + PROJECT_STYLE + """
For saved `.hdev` / `.hdvp` / `.hdpl`, use the Runtime MCP `read_hdevelop_code` first (`procedure`, `start_line`, `limit`, `search`); `halcon-mcp hdev show` is a read-only terminal alternative. Prefer this code view over raw XML.
Use 1-based Procedure-local `body_line` positions, not XML physical lines. Carry `file_sha256` as `expected_sha256` for pagination and edits; on `file_changed`, reread first. Check `incomplete_semantic_view` and its warnings before editing.
For saved-file changes, use the Runtime MCP `edit_hdevelop_code(mode="edit")` (the default) with `path`, `expected_sha256`, and `edits[]`. Line edits specify `procedure`, `operation=insert|replace|delete`, and `start_line` (optional `end_line`); use `position=before|after` for insertion and `expected_text` for replacement/deletion. Existing native `.hdpl` libraries also support `create_procedure`, `update_procedure`, and `delete_procedure`; update can replace the complete body, ordered parameters, visibility, or documentation. Batch independent changes against the same original snapshot; retain other Procedures unchanged.
Do not overlap ranges or insert twice at one position. Omitting `kind` defaults to auto for insert. For replace it inherits a uniform selection's type and rejects mixed selections. For mixed selections or type changes, explicitly use `kind="auto"` to classify each new line as in create. Blank lines and lines starting with * after indentation become comments. Explicit `statement/comment` still validate the new text. With `statement` or `auto`, replacing a mixed selection with statements alone removes the selected comments and blank lines.
Use this staged example as a reference for edits and new programs. Adapt it to confirmed project rules.
""" + EDIT_EXAMPLE + """
Call `dry_run=true` first, check the full `diff` for unintended deletions and inspect `edits_applied`. Submit the same edit with the original SHA and `dry_run=false`. On `file_changed`, reread and re-plan. Default `detail="compact"` commits can return only `diff_summary` with hashes, validation and edit count. Use `detail="full"` for the complete receipt. Editing never implicitly rereads or executes the program.
For `expected_text_mismatch`, `error.actual_text` is the target node text and `error.context` gives three lines before and after with `body_line/kind/text`. A Procedure-level body is fully covered by `actual_text` with a deduplicated `context=[]`. After confirming the target, correct `expected_text` with `actual_text`. On a line-offset mismatch, check the `error.closest_match.status="unique"` line range and `text` before fixing the position and expected text. When `ambiguous/unavailable`, confirm the target from the actual text and context. For `invalid_edit` caused by a selection type conflict, `error.lines` lists `body_line/kind/text` per line. Split replacements by type or use explicit `auto` for intentional conversions. After fixing, dry-run again, then submit the same SHA.
Dry-run performs structural checks only (`validation.status=UNVERIFIED`). A commit can perform non-executing HDevEngine load validation. Pass the committed `new_file_sha256` as `expected_sha256` to `read_hdevelop_code`. Check types, exact text, indentation, comments, blank lines and neighbors at the new line numbers. Stop and report any discrepancy. Call `validate_hdevelop(path=..., procedure=..., validation_level="body", expected_sha256=...)` on the same version. `structure` checks source structure. Library `load` checks the import declaration. `body` parses the selected Procedure and reachable dependencies without execution. Inspect `coverage` for each layer. Explicitly `run_hdevelop` and verify the executed SHA and output assertions. Call library Procedures through a `.hdev` driver with an exact import.
Operate on saved files under authorized work roots; copy official HALCON examples before modifying them. Unsaved HDevelop editor changes are outside this disk view. Reserve raw XML inspection/writing for targeted diagnostics or unavailable MCP tools, preserving unaffected source bytes.
### Protected HDevelop source
When `password_required` appears, ask the user for the password for this session and explain that the password may appear in the conversation, terminal history and the local process list; the tool receipt omits the password and the product does not store it separately.
After authorization, call Runtime `convert_hdevelop_source(action="unprotect", path=..., expected_sha256=..., protection_scope=[...], work_dir=..., password=...)`. Use an existing work_dir authorized by the user; protection_scope lists every protected Procedure in the original file. Only whole-file single-password `.hdev`, single `.hdvp`, and fully protected same-password `.hdpl` layouts verified in #58 are supported; partial, mixed or multi-password layouts are rejected per the receipt.
The conversion returns a plain temporary candidate_path and candidate_sha256, independent of the HDevelop GUI; preview first and then edit the candidate with the existing read/edit/validate flow. Keep the original file unchanged.
Before re-protection, obtain explicit authorization for real call verification, then call the same tool with action="reprotect", the original SHA, candidate_path/candidate_sha256, the authorized body procedures and verification_check; for a fully password-protected `.hdpl`, `added_procedures`, `renamed_procedures` and `interface_procedures` can explicitly authorize Procedure additions, renames or interface changes. The library must also provide verification_code (plain HDevelop verification body); the tool adds the exact candidate import, executes it and checks that verification_check is true; a .hdev executes main directly and checks its output assertions. Private bodies are verified through reachable Public entries.
Statically resolvable same-disk source dependencies keep their relative layout and version checks; existing edit/validation snapshots are recycled with the plaintext work directory. The tool strictly preserves unauthorized Procedures and file metadata; after official re-protection (including added or renamed procedures) it reopens with the original password and performs independent real calls, and only after plaintext cleanup succeeds does it verify the SHA and commit atomically inside a Windows local file transaction; when file-system transaction support is missing it returns capability_unavailable. Correct failures from structured receipts; on cancel or completion call action="discard" to clean candidate_path without a password. Every conversion uses the parameters of this call, with no credential session or persistent GUI dependency.
### New HDevelop programs
""" + PROJECT_STYLE + """
Prefer Runtime MCP `edit_hdevelop_code(mode="create")` for native HDevelop files. `.hdev` accepts `code` with fixed `main`; `.hdvp` accepts `code`, a `procedure` matching the file stem, and optional `parameters`; `.hdpl` accepts only a non-empty `procedures` list, with unique legal non-`main` names, non-empty `code`, and optional `parameters`, `visibility="public"|"private"`, and `documentation` (a string or the existing `fields`/`parameters` structure). `.hdpl` names are independent of the file stem and contain a native empty `<library />` marker. For all formats, provide one complete statement per physical line, retaining comments, blank lines and indentation; create mode omits `expected_sha256` and `edits`.
Use `dry_run=true` to inspect `preview`, `predicted_sha256` and validation scope, then submit the same create request with `dry_run=false`. Creation is exclusive: on `target_exists`, read the existing file and use the saved-source edit workflow above. Create rejects unknown fields and source over 4 MiB; `procedures` is only valid for `.hdpl`.
After creation call `read_hdevelop_code` with `expected_sha256` set to the committed `file_sha256`. Check actual line numbers, types, text, indentation, comments and blank lines. Stop and report discrepancies. Call `validate_hdevelop(validation_level="body", expected_sha256=...)` on that SHA, then explicitly `run_hdevelop` and check the executed SHA and outputs. Structural checks report `UNVERIFIED`. Call library Procedures through a driver with an exact import.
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
Use `observe` to obtain statistics and previews during the same execution. For multiple images or per-iteration results, aggregate iconic objects in HDevelop first (for example, `concat_obj`), then explicitly request `observe={image: 'Images', aggregation: 'mosaic', max_items: 6}`. Mosaic is bounded to 9 items and a 1024x1024 pixel budget; its final PNG is losslessly encoded and checked by full-pixel HALCON readback. Resampling, channel changes, overlays, and non-native display mappings are reported separately and do not claim source-pixel losslessness. Mosaic does not automatically capture overwritten loop iterations. Use `inspect_runtime` with the returned `run_id` for details, and `open_view` / `capture_view` to inspect a focused ROI without writing and rereading image files.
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
## HALCON Coding Style
- `halcon-style-develop` and `halcon-style-author` are manual-only skills: use either one only when the user explicitly invokes or requests it. Never auto-load them or start the style workflow on your own.
- When the user has not invoked `halcon-style-develop`, continue the requested HALCON work under applicable repository instructions. If `<project-root>/halcon-mcp/HALCON_CODING_STANDARDS.md` already exists, follow its confirmed conventions while editing deliverable `.hdev`/`.hdpl`/`.hdvp` files, without running `halcon-mcp style use`, creating `halcon-mcp/`, or launching an independent review subagent.
- When the user has not invoked `halcon-style-develop`, do not run its style scan or start an independent reviewer, and report that style acceptance was not performed. If the work is about to be delivered, you may briefly remind the user that they can invoke the skill for the full pre-review and independent review workflow.
- When the user explicitly invokes `halcon-style-develop` (including when promoting probe or experiment code to production), read `<project-root>/halcon-mcp/HALCON_CODING_STANDARDS.md`; if it is missing, run `halcon-mcp style use default --dest <project-root>` and pause to ask the user if that fails or another profile is named. Follow the skill's full pre-review and independent read-only review workflow before delivery.
- Extract or switch standards only through `halcon-style-author`, and only when the user explicitly requests it; never generate, replace, or infer standards on your own.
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
