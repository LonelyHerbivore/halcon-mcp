#!/usr/bin/env python
"""Ticket #13（M14）：Claude Code 会话采集与导出就绪的无算法演练工具。

本脚本**不执行任何硬币算法**，也不调用 HALCON。它只处理两类已经取得的
可核验材料：

1. Claude Code 原始事件——``claude -p --output-format stream-json --verbose``
   输出的行式 JSON（一行一个事件）；
2. Orca 编排侧标识——``orca status / worker-show / terminal list`` 的 JSON 回执。

据此生成一次演练或一次正式会话的证据包：

- **原始事件完整性**：事件行数、类型分布、``tool_use`` 与 ``tool_result`` 的
  一一配对（含失败回执）；
- **可读会话**：按原始事件顺序生成 Markdown，每段回指原始事件行号；
- **调用分类**：知识 / 运行时 / 文件 / Shell / 编排元操作，以及失败次数与
  失败后的重试次数；
- **来源与配置**：客户端版本、启动配置模型、实际返回模型三个字段分开记录，
  并保留各自的来源事件；
- **用量**：token 与耗时只取客户端 ``result`` 事件的原始字段，缺失标 UNVERIFIED；
- **指纹**：原始日志、可读会话、初始提示词、证据 JSON 的 SHA-256；
- **脱敏**：分享副本按固定模式替换密钥类文本，并回报替换处数；
- **Orca 关联**：Run / Task / Dispatch / 终端 / 会话标识与重启检查点字段。

用法::

    python scripts/ticket13_session_capture.py collect \\
        --rehearsal-dir tmp/ticket-13/rehearsal \\
        --initial-prompt docs/runtime-acceptance/ticket-13-initial-prompt.md \\
        --out docs/runtime-acceptance/ticket-13-capture-evidence.json \\
        --transcript docs/runtime-acceptance/ticket-13-transcript.md

    python scripts/ticket13_session_capture.py orca-link \\
        --dispatch ctx_f74474c467a3 \\
        --out docs/runtime-acceptance/ticket-13-orca-linkage.json

退出码：任一检查项 FAIL 时为 1，否则为 0。UNVERIFIED 不改变退出码，但会
出现在摘要里，不得当作通过。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Windows 控制台默认代码页（cp950/cp936）会让中文 print 抛 UnicodeEncodeError，
# 把「编码问题」伪装成「检查失败」。与 scripts/env.sh 的做法一致，固定成 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

_results: list[dict[str, str]] = []


def record(name: str, status: str, detail: str) -> None:
    """记录一项检查结论；status 取 PASS / FAIL / UNVERIFIED。"""
    _results.append({"name": name, "status": status, "detail": detail})
    print(f"[{status}] {name} — {detail}")


# ---------------------------------------------------------------- 脱敏

# 只匹配「形状明确」的凭据，避免把普通中文/路径误伤。每条都保留可读前缀，
# 便于审阅者确认被替换的位置。
_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "sk-[REDACTED]"),
    (
        re.compile(
            r"(?i)((?:anthropic_)?(?:auth_?token|api_?key|access_?token|secret|password)"
            r'"\s*:\s*")[^"]+"'
        ),
        r"\1[REDACTED]\"",
    ),
    (
        re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{12,}"),
        r"\1 [REDACTED]",
    ),
    (
        re.compile(r"(?i)\b(token|secret|password)=([^\s,;&\"']{6,})"),
        r"\1=[REDACTED]",
    ),
)


def redact(text: str) -> tuple[str, int]:
    """替换凭据类文本，返回（脱敏后文本, 替换处数）。"""
    total = 0
    for pattern, replacement in _REDACTION_PATTERNS:
        text, count = pattern.subn(replacement, text)
        total += count
    return text, total


# ---------------------------------------------------------------- 事件解析


def load_events(path: Path, label: str = "") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """读入行式 JSON 事件；坏行跳过并如实计数。

    每个事件补一个 ``_source`` = ``<文件名>#<该文件内行号>``。多次演练合并后
    全局行号无法定位回原始文件，证据里的「来源」必须能直接打开对应日志。

    返回 ``(events, stats)``。``stats`` 里同时给出物理行数、解析成功数与丢弃数，
    丢弃的行保留前若干条样本（客户端诊断行如 ``[claude-code:unrecognized_model]``
    不是 JSON，但正是模型来源的关键线索，必须让审阅者看得到，不能静默吞掉）。
    """
    events: list[dict[str, Any]] = []
    name = label or path.name
    physical_lines = 0
    dropped: list[str] = []
    for line_no, line in enumerate(
        path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
    ):
        line = line.strip()
        if not line:
            continue
        physical_lines += 1
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            dropped.append(f"{name}#{line_no}: {line[:200]}")
            continue
        if isinstance(obj, dict):
            obj["_source"] = f"{name}#{line_no}"
            events.append(obj)
        else:
            dropped.append(f"{name}#{line_no}: 非对象 JSON ({type(obj).__name__})")
    stats = {
        "file": name,
        "physical_lines": physical_lines,
        "parsed_events": len(events),
        "dropped_lines": len(dropped),
        "dropped_samples": dropped,
    }
    return events, stats


def event_kind(event: dict[str, Any]) -> str:
    """把事件压成 ``type/subtype`` 便于分类统计。"""
    kind = str(event.get("type") or "unknown")
    subtype = event.get("subtype")
    return f"{kind}/{subtype}" if subtype else kind


def _content_blocks(event: dict[str, Any]) -> list[dict[str, Any]]:
    message = event.get("message")
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


def _tool_result_error(block: dict[str, Any]) -> tuple[bool, str | None]:
    """判定一条 tool_result 是否失败，并尽量取到错误码。

    两类都要算失败，否则统计会漏掉真实故障：

    - **协议层**：``is_error=true``（权限拒绝、工具不存在、参数校验失败）；
    - **业务层**：MCP 服务正常返回，但载荷里 ``ok=false`` 且带 ``error.code``
      （例如 ``runtime_disabled``）。这类在 Claude Code 里 ``is_error`` 为空，
      只看 is_error 会把「HALCON 根本没法用」误记成成功调用。
    """
    if block.get("is_error"):
        return True, "protocol_error"
    content = block.get("content")
    text = ""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = " ".join(item.get("text", "") for item in content if isinstance(item, dict))
    if not text:
        return False, None
    # MCP 工具回执常把服务端 JSON 再套一层字符串，于是内层引号变成 \"（文本里是
    # 反斜杠 + 引号）。只认未转义引号会漏掉全部业务层失败——自检用例已复现过，
    # 因此这里允许引号前有一个可选反斜杠。
    if re.search(r'\\?"ok\\?"\s*:\s*false', text):
        match = re.search(r'\\?"code\\?"\s*:\s*\\?"([a-z0-9_]+)\\?"', text)
        return True, match.group(1) if match else "ok_false"
    return False, None


def collect_tool_calls(events: list[dict[str, Any]]) -> tuple[list[dict], list[dict]]:
    """分离出 tool_use 与 tool_result，二者都带原始行号。"""
    uses: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    for event in events:
        source = event.get("_source") or "?"
        for block in _content_blocks(event):
            kind = block.get("type")
            if kind == "tool_use":
                uses.append(
                    {
                        "source": source,
                        "id": block.get("id"),
                        "name": block.get("name"),
                        "input": block.get("input"),
                    }
                )
            elif kind == "tool_result":
                failed, code = _tool_result_error(block)
                results.append(
                    {
                        "source": source,
                        "tool_use_id": block.get("tool_use_id"),
                        "is_error": failed,
                        "error_code": code,
                        "preview": json.dumps(block.get("content"), ensure_ascii=False)[:400],
                    }
                )
    return uses, results


# 分类只按工具名前缀判定，不做语义猜测。
_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("knowledge", ("mcp__halcon__",)),
    ("runtime", ("mcp__halcon-runtime__",)),
    ("file", ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep")),
    ("shell", ("Bash", "PowerShell", "mcp__fastctx__run", "mcp__fastctx__run_background")),
    (
        "orchestration-meta",
        (
            "ToolSearch",
            "Skill",
            "Task",
            "SendMessage",
            "ListAgents",
            "ReportFindings",
            "Workflow",
            "ScheduleWakeup",
            "TaskStop",
        ),
    ),
)


def categorize(tool_name: str) -> str:
    for category, prefixes in _CATEGORY_RULES:
        if tool_name.startswith(prefixes):
            return category
    return "other"


def _session_of(source: str) -> str:
    """从 ``_source`` 取会话归属（去掉 ``#行号`` 后缀）。

    5 份演练日志是 5 个**互不相干**的 Claude Code 会话，重试判定必须在会话内
    成立。跨会话累积会把「另一个会话里的失败」当成「本会话的重试」，实测曾把
    真实的 4 次重试算成 7 次。
    """
    return str(source or "?").split("#")[0]


def call_statistics(uses: list[dict], results: list[dict]) -> dict[str, Any]:
    """调用次数、分类、失败与失败后重试（重试严格按会话分组统计）。"""
    by_category: Counter[str] = Counter(categorize(str(use["name"])) for use in uses)
    by_tool: Counter[str] = Counter(str(use["name"]) for use in uses)
    error_ids = {result["tool_use_id"] for result in results if result["is_error"]}

    # 「失败后重试」：**同一次会话内**，某个工具在出现过失败回执之后又被调用。
    # 合并多份日志时若不分会话，跨会话的失败会污染后续会话的首次调用。
    retries: list[str] = []
    retries_by_session: dict[str, list[str]] = {}
    failed_so_far: dict[str, set[str]] = {}
    for use in uses:
        session = _session_of(str(use.get("source") or "?"))
        name = str(use["name"])
        seen = failed_so_far.setdefault(session, set())
        if name in seen:
            retries.append(name)
            retries_by_session.setdefault(session, []).append(name)
        if use["id"] in error_ids:
            seen.add(name)

    error_codes = Counter(str(result["error_code"]) for result in results if result["is_error"])
    return {
        "total_calls": len(uses),
        "by_category": dict(sorted(by_category.items())),
        "by_tool": dict(sorted(by_tool.items())),
        "failed_results": len(error_ids),
        "error_codes": dict(sorted(error_codes.items())),
        "retry_calls_after_failure": retries,
        "retries_by_session": {k: sorted(v) for k, v in sorted(retries_by_session.items())},
    }


def pairing_check(uses: list[dict], results: list[dict]) -> tuple[bool, str]:
    """每个 tool_use 必须有且仅有一个 tool_result；孤儿回执同样算不完整。"""
    use_ids = [use["id"] for use in uses if use["id"]]
    result_ids = [result["tool_use_id"] for result in results if result["tool_use_id"]]
    missing = [i for i in use_ids if i not in set(result_ids)]
    orphan = [i for i in result_ids if i not in set(use_ids)]
    duplicated = [i for i, n in Counter(result_ids).items() if n > 1]
    ok = not missing and not orphan and not duplicated
    detail = (
        f"tool_use={len(use_ids)} tool_result={len(result_ids)} "
        f"missing={len(missing)} orphan={len(orphan)} duplicated={len(duplicated)}"
    )
    return ok, detail


# ---------------------------------------------------------------- 来源与用量


def extract_provenance(
    events: list[dict[str, Any]], dropped_samples: list[str] | None = None
) -> dict[str, Any]:
    """客户端版本、启动配置模型、实际返回模型——三个字段分开，各带来源行。

    另外收集客户端「未识别模型」诊断行里的模型标识。这些行不是 JSON，会被
    ``load_events`` 跳过，但它们记录了 auto 权限模式下的另一个模型标识，是
    模型口径结论的必要证据，因此从 ``dropped_samples`` 里再捞一次。
    """
    provenance: dict[str, Any] = {
        "client_version": None,
        "client_version_source": None,
        "configured_model": None,
        "configured_model_source": None,
        "response_model": None,
        "response_model_source": None,
        "canonical_model": None,
        "canonical_model_source": None,
        "permission_mode": None,
        "cwd": None,
        "session_id": None,
        "mcp_servers": [],
        "tool_count": None,
        "unrecognized_models": [],
    }
    for event in events:
        source = event.get("_source") or "?"
        if event.get("type") == "system" and event.get("subtype") == "init":
            provenance["client_version"] = event.get("claude_code_version")
            provenance["client_version_source"] = f"{source} system/init"
            provenance["configured_model"] = event.get("model")
            provenance["configured_model_source"] = f"{source} system/init.model"
            provenance["permission_mode"] = event.get("permissionMode")
            provenance["cwd"] = event.get("cwd")
            provenance["session_id"] = event.get("session_id")
            provenance["mcp_servers"] = event.get("mcp_servers") or []
            tools = event.get("tools")
            provenance["tool_count"] = len(tools) if isinstance(tools, list) else None
        if event.get("type") == "assistant" and provenance["response_model"] is None:
            message = event.get("message")
            if isinstance(message, dict) and message.get("model"):
                provenance["response_model"] = message.get("model")
                provenance["response_model_source"] = f"{source} assistant.message.model"
        if event.get("type") == "result":
            usage = event.get("modelUsage")
            if isinstance(usage, dict) and usage:
                key = next(iter(usage))
                provenance["canonical_model"] = key
                provenance["canonical_model_source"] = f"{source} result.modelUsage key"

    # 客户端「未识别模型」诊断行：格式
    #   [claude-code:unrecognized_model] {"model":"X","query_source":"Y"}
    # 不是 JSON 事件，但 X 可能是只在 auto 模式下出现的另一个标识，必须披露。
    seen_models: dict[tuple[str, str], dict[str, Any]] = {}
    for sample in dropped_samples or []:
        match = re.search(
            r"unrecognized_model\]\s*\{\"model\":\"([^\"]+)\",\"query_source\":\"([^\"]+)\"",
            sample,
        )
        if not match:
            continue
        model, query_source = match.group(1), match.group(2)
        key = (model, query_source)
        if key in seen_models:
            seen_models[key]["count"] += 1
            continue
        seen_models[key] = {
            "model": model,
            "query_source": query_source,
            "count": 1,
            "source": sample.split(":")[0],
        }
    provenance["unrecognized_models"] = list(seen_models.values())
    return provenance


def extract_usage(events: list[dict[str, Any]]) -> dict[str, Any]:
    """token、费用与耗时只取 result 事件原始字段，不推算、不补造。"""
    usage: dict[str, Any] = {
        "result_events": 0,
        "total_cost_usd": None,
        "cost_basis": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_read_input_tokens": None,
        "cache_creation_input_tokens": None,
        "duration_ms": None,
        "duration_api_ms": None,
        "num_turns": None,
        "source": None,
        "measured": False,
    }
    totals = {"input": 0, "output": 0, "cache_read": 0, "cache_creation": 0}
    cost = 0.0
    duration = 0
    api_duration = 0
    turns = 0
    sources: list[str] = []
    for event in events:
        if event.get("type") != "result":
            continue
        sources.append(f"{event.get('_source') or '?'} result")
        usage["result_events"] += 1
        usage["source"] = ", ".join(sources)
        raw = event.get("usage")
        if isinstance(raw, dict):
            totals["input"] += int(raw.get("input_tokens") or 0)
            totals["output"] += int(raw.get("output_tokens") or 0)
            totals["cache_read"] += int(raw.get("cache_read_input_tokens") or 0)
            totals["cache_creation"] += int(raw.get("cache_creation_input_tokens") or 0)
        if event.get("total_cost_usd") is not None:
            cost += float(event["total_cost_usd"])
            usage["measured"] = True
        duration += int(event.get("duration_ms") or 0)
        api_duration += int(event.get("duration_api_ms") or 0)
        turns += int(event.get("num_turns") or 0)
        model_usage = event.get("modelUsage")
        if isinstance(model_usage, dict):
            for entry in model_usage.values():
                if isinstance(entry, dict) and entry.get("costBasis"):
                    usage["cost_basis"] = entry["costBasis"]
    if usage["result_events"]:
        usage["input_tokens"] = totals["input"]
        usage["output_tokens"] = totals["output"]
        usage["cache_read_input_tokens"] = totals["cache_read"]
        usage["cache_creation_input_tokens"] = totals["cache_creation"]
        usage["total_cost_usd"] = round(cost, 6)
        usage["duration_ms"] = duration
        usage["duration_api_ms"] = api_duration
        usage["num_turns"] = turns
    return usage


# ---------------------------------------------------------------- 中性提示词检查

# 中性提示词只描述任务目标与交付要求；出现下列线索即视为可能泄露算法/答案。
_ALGORITHM_HINTS = (
    "阈值",
    "threshold",
    "DynOffset",
    "形态学",
    "opening_circle",
    "gen_cross_contour_xld",
    "16 枚",
    "16枚",
    "golden",
    "Golden",
    "detect_coins",
)


_PROMPT_BODY_START = "## 提示词正文"
_PROMPT_BODY_END = "\n---\n"


def extract_prompt_body(prompt_text: str) -> str:
    """只取真正投给开发会话的正文，跳过归档文档里的验收侧说明。

    归档文件是「提示词 + 验收侧保留材料」合订本；若整篇拿去查中性，
    验收侧表格里的 Golden/数量字样会把中性检查判成 FAIL，属于误报。
    """
    if _PROMPT_BODY_START not in prompt_text:
        return prompt_text
    body = prompt_text.split(_PROMPT_BODY_START, 1)[1]
    # 跳过标题行本身，正文从下一行开始。
    body = body.split("\n", 1)[1] if "\n" in body else body
    if _PROMPT_BODY_END in body:
        body = body.split(_PROMPT_BODY_END, 1)[0]
    return body


def prompt_neutrality(prompt_text: str) -> tuple[bool, str]:
    body = extract_prompt_body(prompt_text)
    hits = [hint for hint in _ALGORITHM_HINTS if hint in body]
    if hits:
        return False, "命中算法/答案线索: " + ", ".join(hits)
    return (
        True,
        f"正文 {len(body)} 字符，未命中任何算法/答案线索（检查 {len(_ALGORITHM_HINTS)} 个词）",
    )


# ---------------------------------------------------------------- 可读会话


def build_transcript(events: list[dict[str, Any]]) -> str:
    """按原始顺序生成 Markdown；每段回指原始事件行号，便于对照原文。"""
    lines: list[str] = [
        "# 会话可读记录（由 scripts/ticket13_session_capture.py 生成）",
        "",
        "> 本文件按原始事件顺序整理，节选指向 `原始事件行号`；原始日志原样保留。",
        "",
    ]
    for event in events:
        kind = event_kind(event)
        if kind.startswith("system/thinking_tokens"):
            continue
        if kind in {"system/hook_started", "system/hook_response"}:
            continue
        where = event.get("_source") or "?"
        if event.get("type") == "user":
            for block in _content_blocks(event):
                if block.get("type") == "tool_result":
                    failed, code = _tool_result_error(block)
                    flag = f"（失败回执 {code}）" if failed else ""
                    preview = json.dumps(block.get("content"), ensure_ascii=False)
                    lines.append(
                        f"- `{where}` **tool_result**{flag} "
                        f"`{block.get('tool_use_id')}`: {preview[:300]}"
                    )
                elif block.get("type") == "text":
                    lines.append(f"- `{where}` **user**: {block.get('text', '')[:500]}")
        elif event.get("type") == "assistant":
            for block in _content_blocks(event):
                block_type = block.get("type")
                if block_type == "text":
                    lines.append(f"- `{where}` **assistant**: {block.get('text', '')[:500]}")
                elif block_type == "tool_use":
                    payload = json.dumps(block.get("input"), ensure_ascii=False)
                    lines.append(
                        f"- `{where}` **tool_use** `{block.get('name')}` "
                        f"`{block.get('id')}`: {payload[:300]}"
                    )
        elif event.get("type") == "result":
            lines.append(
                f"- `{where}` **result**: subtype={event.get('subtype')} "
                f"turns={event.get('num_turns')} cost_usd={event.get('total_cost_usd')}"
            )
        elif kind == "system/init":
            lines.append(
                f"- `{where}` **init**: client={event.get('claude_code_version')} "
                f"model={event.get('model')} permissionMode={event.get('permissionMode')}"
            )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 指纹


def rel_path(path: Path) -> str:
    """统一成仓库相对路径（正斜杠）；工作树外的路径原样返回绝对路径。

    命令行传入的常是相对路径，直接 ``relative_to`` 会抛 ValueError；
    这里先 resolve 再判定，保证证据里的路径可直接定位。
    """
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(PROJECT_ROOT)).replace("\\", "/")
    except ValueError:
        return str(resolved).replace("\\", "/")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest_for(paths: list[Path]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for path in paths:
        if not path.is_file():
            continue
        entries.append(
            {
                "path": rel_path(path),
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )
    return entries


# ---------------------------------------------------------------- Orca 关联


def run_orca(args: list[str]) -> dict[str, Any]:
    """调用 Orca CLI 并返回解析后的 JSON；失败时返回结构化错误，不伪造。"""
    try:
        completed = subprocess.run(
            ["orca", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if completed.returncode != 0:
        return {
            "ok": False,
            "error": f"exit {completed.returncode}",
            "stderr": (completed.stderr or "")[:400],
        }
    try:
        return {"ok": True, "payload": json.loads(completed.stdout)}
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"json: {exc}"}


def _git_head(worktree: Path | None) -> str | None:
    """取工作树 HEAD SHA；取不到返回 None，不伪造。"""
    if worktree is None:
        return None
    try:
        completed = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return (completed.stdout or "").strip() or None


def _latest_claude_session(worktree: Path | None) -> dict[str, Any] | None:
    """找该工作树对应的 Claude Code 会话记录（``~/.claude/projects/<转义 cwd>``）。

    Claude Code 把 cwd 里的非字母数字字符换成 ``-`` 作为目录名。取最新一份
    ``.jsonl`` 的 session id 与事件行数，作为「终端 ↔ 会话标识」的可核验关联。
    """
    if worktree is None:
        return None
    escaped = re.sub(r"[^A-Za-z0-9]", "-", str(worktree.resolve()))
    session_dir = Path.home() / ".claude" / "projects" / escaped
    if not session_dir.is_dir():
        return None
    candidates = sorted(session_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        return None
    newest = candidates[0]
    lines = 0
    for line in newest.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip():
            lines += 1
    return {
        "claude_session_id": newest.stem,
        "session_file": str(newest).replace("\\", "/"),
        "last_raw_event_line": lines,
    }


def build_orca_linkage(dispatch_id: str) -> dict[str, Any]:
    """采集 Run/Task/Dispatch/终端/会话关联与重启检查点所需字段。"""
    linkage: dict[str, Any] = {
        "dispatch_id": dispatch_id,
        "status": run_orca(["status", "--json"]),
        "worker": run_orca(["orchestration", "worker-show", "--dispatch", dispatch_id, "--json"]),
        "terminals": run_orca(["terminal", "list", "--json"]),
        "restart_checkpoint": {
            "fields_required": [
                "run_id",
                "task_id",
                "dispatch_id",
                "terminal_handle",
                "terminal_incarnation_id",
                "worktree_path",
                "branch",
                "head_sha",
                "claude_session_id",
                "last_raw_event_line",
                "active_seconds",
                "env_wait_seconds",
                "approval_wait_seconds",
            ],
            "resume_rule": (
                "恢复时先核对 Run/Task/Dispatch 三者一致且 Dispatch 未 settlement；"
                "用同一 terminal_handle 重读原始事件行号，不重新派发新 Dispatch。"
            ),
        },
        # 检查点必须是「已采集的值」，只列字段名等于没采集。取不到的显式写 null
        # 并在 report 里注明来源缺口，避免「有名无值」被误读成已采集。
        "checkpoint_values": {},
    }
    worker = linkage["worker"]
    if worker.get("ok"):
        result = worker["payload"].get("result") or {}
        dispatch = result.get("dispatch") or {}
        projection = result.get("projection") or {}
        resource = (projection.get("resource") or {}) if isinstance(projection, dict) else {}
        linkage["resolved"] = {
            "run_id": dispatch.get("runId"),
            "task_id": dispatch.get("taskId"),
            "dispatch_id": dispatch.get("id"),
            "dispatch_status": dispatch.get("status"),
            "terminal_handle": dispatch.get("assigneeHandle"),
            "terminal_pane_key": dispatch.get("assigneePaneKey"),
            "process_incarnation": dispatch.get("processIncarnation"),
            "worktree_id": (result.get("worker") or {}).get("worktreeId"),
            "provider": projection.get("provider"),
            "host": projection.get("host"),
            "resource_id": resource.get("id"),
        }
    else:
        linkage["resolved"] = None
    return linkage


# ---------------------------------------------------------------- 子命令


def cmd_collect(args: argparse.Namespace) -> int:
    rehearsal_dir = args.rehearsal_dir
    # 递归收集：一次演练常按 run-NN/ 分目录存放。probe/ 是可行性探针，
    # 不属于演练材料，排除以免把「试跑」混进证据。
    raw_files = sorted(
        path
        for path in rehearsal_dir.rglob("*.jsonl")
        if "probe" not in path.relative_to(rehearsal_dir).parts
    )
    if not raw_files:
        record("原始事件存在", "FAIL", f"{rehearsal_dir} 下没有 *.jsonl")
        return 1
    record(
        "原始事件存在",
        "PASS",
        f"{len(raw_files)} 个原始日志: {[str(p.relative_to(rehearsal_dir)) for p in raw_files]}",
    )

    combined: list[dict[str, Any]] = []
    per_file: list[dict[str, Any]] = []
    dropped_samples: list[str] = []
    total_physical = 0
    total_dropped = 0
    for raw in raw_files:
        label = str(raw.relative_to(rehearsal_dir)).replace("\\", "/")
        events, file_stats = load_events(raw, label)
        total_physical += file_stats["physical_lines"]
        total_dropped += file_stats["dropped_lines"]
        dropped_samples.extend(file_stats["dropped_samples"])
        per_file.append(
            {
                "file": label,
                "events": len(events),
                "physical_lines": file_stats["physical_lines"],
                "dropped_lines": file_stats["dropped_lines"],
                "bytes": raw.stat().st_size,
                "sha256": sha256_file(raw),
            }
        )
        combined.extend(events)

    # 事件连续性：物理行必须等于「解析成功 + 如实丢弃」，且丢弃行要列样本。
    # 不把诊断行硬塞进事件流，但绝不允许静默消失。
    continuity_ok = total_physical == len(combined) + total_dropped
    record(
        "原始事件完整性（物理行 = 解析 + 丢弃）",
        "PASS" if continuity_ok else "FAIL",
        f"physical={total_physical} parsed={len(combined)} dropped={total_dropped}"
        + ("" if continuity_ok else " ← 行数不守恒"),
    )

    kinds = Counter(event_kind(event) for event in combined)
    record(
        "事件类型分布",
        "PASS",
        f"events={len(combined)} kinds={len(kinds)} top={kinds.most_common(5)}",
    )

    uses, results = collect_tool_calls(combined)
    ok, detail = pairing_check(uses, results)
    record("tool_use ↔ tool_result 配对", "PASS" if ok else "FAIL", detail)

    stats = call_statistics(uses, results)
    record(
        "调用分类",
        "PASS" if stats["total_calls"] else "FAIL",
        f"total={stats['total_calls']} categories={stats['by_category']} "
        f"failed={stats['failed_results']} retries={len(stats['retry_calls_after_failure'])} "
        f"retries_by_session={ {k: len(v) for k, v in stats['retries_by_session'].items()} }",
    )
    record(
        "失败与重试留存",
        "PASS" if stats["failed_results"] else "UNVERIFIED",
        (
            f"失败回执 {stats['failed_results']} 次，失败后重试 "
            f"{len(stats['retry_calls_after_failure'])} 次"
            if stats["failed_results"]
            else "本次演练没有失败回执；失败路径由 raw-01（权限拒绝）单独覆盖"
        ),
    )

    provenance = extract_provenance(combined, dropped_samples)
    version_ok = bool(provenance["client_version"] and provenance["configured_model"])
    record(
        "客户端与模型来源",
        "PASS" if version_ok else "UNVERIFIED",
        f"client={provenance['client_version']} configured={provenance['configured_model']} "
        f"response={provenance['response_model']} canonical={provenance['canonical_model']} "
        f"unrecognized={[m['model'] + '/' + m['query_source'] for m in provenance['unrecognized_models']]}",
    )

    usage = extract_usage(combined)
    record(
        "token / 费用 / 耗时",
        "PASS" if usage["measured"] else "UNVERIFIED",
        f"cost_usd={usage['total_cost_usd']} basis={usage['cost_basis']} "
        f"tokens_in={usage['input_tokens']} tokens_out={usage['output_tokens']} "
        f"duration_ms={usage['duration_ms']} turns={usage['num_turns']} source={usage['source']}",
    )

    timing = timing_split(combined, uses, results)
    record(
        "有效开发 / 环境等待分离计时",
        timing["status"],
        f"total={timing['total_duration_ms']}ms active={timing['active_development_ms']}ms "
        f"env_wait={timing['env_or_approval_wait_ms']}ms "
        f"timed_pairs={timing['timed_failure_pairs']} "
        f"terminal_pairs={timing['terminal_failure_pairs']} "
        f"untimed={timing['untimed_failures']}",
    )

    neutrality: dict[str, Any] = {"checked": False}
    if args.initial_prompt is not None:
        if args.initial_prompt.is_file():
            prompt_text = args.initial_prompt.read_text(encoding="utf-8")
            neutral, why = prompt_neutrality(prompt_text)
            neutrality = {
                "checked": True,
                "path": rel_path(args.initial_prompt),
                "sha256": sha256_file(args.initial_prompt),
                "neutral": neutral,
                "detail": why,
            }
            record("初始提示词单独归档且中性", "PASS" if neutral else "FAIL", why)
        else:
            record("初始提示词单独归档且中性", "FAIL", f"文件不存在: {args.initial_prompt}")

    transcript_text = build_transcript(combined)
    redacted_transcript, transcript_hits = redact(transcript_text)
    if args.transcript is not None:
        args.transcript.parent.mkdir(parents=True, exist_ok=True)
        args.transcript.write_text(redacted_transcript, encoding="utf-8")

    evidence = {
        "ticket": "13",
        "milestone": "M14",
        "purpose": "session capture & export readiness rehearsal (no coin algorithm)",
        "raw_files": per_file,
        "event_integrity": {
            "physical_lines": total_physical,
            "parsed_events": len(combined),
            "dropped_lines": total_dropped,
            "conserved": continuity_ok,
            "dropped_samples": dropped_samples,
        },
        "event_kinds": dict(kinds.most_common()),
        "calls": stats,
        "provenance": provenance,
        "usage": usage,
        "timing": timing,
        "initial_prompt": neutrality,
        "redaction": {
            "patterns": len(_REDACTION_PATTERNS),
            "replacements_in_transcript": transcript_hits,
            "residual_secret_like": bool(re.search(r"sk-[A-Za-z0-9_\-]{8,}", redacted_transcript)),
            "review_notes": (
                "凭据类形状（sk-/api_key/Bearer/token=）自动替换并自检；"
                "本机绝对路径与用户名不做自动替换（替换会破坏原始记录可定位性），"
                "分享前需由用户明确确认 C:\\Users\\<user>\\… 类路径是否保留。"
            ),
        },
        "results": _results,
    }

    fingerprint_paths = [*raw_files]
    if args.transcript is not None:
        fingerprint_paths.append(args.transcript)
    if args.initial_prompt is not None and args.initial_prompt.is_file():
        fingerprint_paths.append(args.initial_prompt)
    evidence["artifacts"] = manifest_for(fingerprint_paths)

    record(
        "产物 SHA-256 清单",
        "PASS" if evidence["artifacts"] else "FAIL",
        f"{len(evidence['artifacts'])} 个产物已计算指纹",
    )
    record(
        "分享副本脱敏",
        "FAIL" if evidence["redaction"]["residual_secret_like"] else "PASS",
        f"替换 {transcript_hits} 处，残留可疑密钥={evidence['redaction']['residual_secret_like']}",
    )

    # 摘要必须在最后两项检查登记之后再算：早算会把「产物指纹」和「分享脱敏」
    # 漏出统计，导致打印的 PASS 数小于实际检查项数（已复现 9 vs 11）。
    summary = {
        status: sum(1 for item in _results if item["status"] == status)
        for status in ("PASS", "FAIL", "UNVERIFIED")
    }
    evidence["summary"] = summary
    evidence["checks_total"] = len(_results)

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"[info] 证据已写入 {args.out}")

    print("[info] summary " + json.dumps(summary, ensure_ascii=False))
    return 0 if summary.get("FAIL", 0) == 0 else 1


# 脱敏自检用例：正向必须被替换，反向必须原样保留。反向用例里刻意放了
# `ask-matt`（技能名）与 `sk-short`（不足 8 位），用来证明规则不会误伤普通文本。
_REDACTION_SELFCHECK: tuple[tuple[str, bool], ...] = (
    ("ANTHROPIC_AUTH_TOKEN=sk-ZG8dfB8HfAGA8U9yD", True),
    ('{"api_key": "abc123secret"}', True),
    ("Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6", True),
    ("token=abcdef123456", True),
    ("这是普通中文说明，不含凭据", False),
    ("路径 D:/Halcon MCP/tmp/x.hdev 与技能 ask-matt、sk-short 不应被误伤", False),
)


# ---------------------------------------------------------------- 计时分离

# 判定「环境/授权等待」的失败码。只有这些才从有效开发时间里扣掉；算法失败
# 属于开发过程本身，留在有效时间里。
_ENV_WAIT_CODES = frozenset(
    {
        "runtime_disabled",
        "protocol_error",
        "connection_error",
        "mcp_unavailable",
        "permission_denied",
    }
)

# 一次工具往返的耗时无法从事件流直接取得（stream-json 只给整轮 duration）。
# 这里用「失败回执到下一次工具调用之间」的时间戳差值做上界估计，并明确标注
# 这是估算；真实秒级归因需要客户端提供逐事件时间，属 UNVERIFIED。
_TS_KEYS = ("timestamp",)


def _event_timestamp(event: dict[str, Any]) -> float | None:
    for key in _TS_KEYS:
        raw = event.get(key)
        if not isinstance(raw, str):
            continue
        try:
            from datetime import datetime

            return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
    return None


def timing_split(events: list[dict[str, Any]], uses: list[dict], results: list[dict]) -> dict:
    """把总时长拆成有效开发、环境/授权等待，并列出人工介入登记位。

    有效开发 = 客户端 result 事件汇报的 duration_ms 总和 - 环境等待估算。
    环境等待 = 失败回执（失败码属于环境类）到下一条 tool_use 之间的时间差，
    只在同一会话内有时间戳时计算；缺时间戳时标 UNVERIFIED 而不是记 0。
    """
    total_ms = 0
    for event in events:
        if event.get("type") == "result":
            total_ms += int(event.get("duration_ms") or 0)

    # 按文件分组：不同演练是不同会话，跨文件求时间差没有意义。
    by_source_file: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        source = str(event.get("_source") or "?")
        by_source_file.setdefault(source.split("#")[0], []).append(event)

    env_wait_ms = 0
    timed_pairs = 0
    terminal_pairs = 0
    untimed_failures = 0
    unattributed: list[str] = []
    for _file, file_events in by_source_file.items():
        stamps: list[tuple[float | None, dict[str, Any]]] = [
            (_event_timestamp(event), event) for event in file_events
        ]
        for index, (stamp, event) in enumerate(stamps):
            for block in _content_blocks(event):
                if block.get("type") != "tool_result":
                    continue
                failed, code = _tool_result_error(block)
                if not failed or code not in _ENV_WAIT_CODES:
                    continue
                if stamp is None:
                    untimed_failures += 1
                    unattributed.append(f"{event.get('_source')} {code}: 无时间戳")
                    continue
                # 优先找该失败回执之后的第一条 tool_use，作为「恢复动作」时刻。
                recovered = False
                for later_stamp, later_event in stamps[index + 1 :]:
                    if later_stamp is None:
                        continue
                    if any(b.get("type") == "tool_use" for b in _content_blocks(later_event)):
                        env_wait_ms += max(0, int((later_stamp - stamp) * 1000))
                        timed_pairs += 1
                        recovered = True
                        break
                if recovered:
                    continue
                # 没有后续 tool_use 时，退化为「失败回执 → 本会话最后一条带时间戳事件」：
                # 会话被环境故障直接终结，这段等待同样是环境等待，不能算进有效开发。
                # 注意 result 事件本身不带 timestamp，不能用它当终点。
                tail_stamp = next(
                    (
                        later_stamp
                        for later_stamp, _later_event in reversed(stamps[index + 1 :])
                        if later_stamp is not None
                    ),
                    None,
                )
                if tail_stamp is not None:
                    env_wait_ms += max(0, int((tail_stamp - stamp) * 1000))
                    terminal_pairs += 1
                else:
                    untimed_failures += 1
                    unattributed.append(f"{event.get('_source')} {code}: 无后续时间戳")

    active_ms = max(0, total_ms - env_wait_ms)
    return {
        "total_duration_ms": total_ms,
        "active_development_ms": active_ms,
        "env_or_approval_wait_ms": env_wait_ms,
        # 授权等待单独计时位。演练中没有任何「停下来等用户授权」的时间段：
        # raw-01 的权限拒绝是客户端 dontAsk 模式下的工具拒绝（已按 protocol_error
        # 计入 env_wait），用户事后切 auto 模式发生在该会话结束之后，未占用会话时长。
        # 因此这里如实记 0 并保留口径说明，供正式开发替换为实测值。
        "approval_wait_ms": 0,
        "approval_wait_basis": (
            "演练无独立授权等待段；raw-01 权限拒绝属客户端 dontAsk 模式工具拒绝，"
            "已计入 env_wait。正式开发由协调者逐条登记。"
        ),
        "timed_failure_pairs": timed_pairs,
        "terminal_failure_pairs": terminal_pairs,
        "untimed_failures": untimed_failures,
        "unattributed_failures": unattributed,
        "basis": (
            "总时长取自客户端 result.duration_ms；等待取失败回执到下一条 tool_use 的"
            "时间戳差，无后续 tool_use 时取到本会话 result 的时间戳差，均属上界估算"
        ),
        "status": (
            "PASS" if (timed_pairs or terminal_pairs) and not untimed_failures else "UNVERIFIED"
        ),
        "human_intervention_log": {
            "required_fields": [
                "timestamp_with_tz",
                "actor",
                "kind（算法提示/参数提示/人工改代码/额外材料访问）",
                "content",
                "observed_effect",
                "session_source_ref",
            ],
            "note": (
                "正式开发时由协调者逐条登记；#13 演练无人工算法介入，"
                "权限模式切换（dontAsk→auto）仅记录为环境操作"
            ),
        },
    }


def cmd_selfcheck(args: argparse.Namespace) -> int:
    """验证脱敏规则与错误识别规则本身，避免「0 处替换」被误读成规则失效。"""
    failures: list[str] = []
    for text, should_hit in _REDACTION_SELFCHECK:
        redacted, count = redact(text)
        hit = count > 0
        if hit != should_hit:
            failures.append(f"{text!r}: 期望命中={should_hit} 实际={hit}")
        if should_hit and "sk-ZG8dfB8HfAGA8U9yD" in redacted:
            failures.append(f"{text!r}: 明文密钥仍残留")
    record(
        "脱敏规则自检",
        "PASS" if not failures else "FAIL",
        f"{len(_REDACTION_SELFCHECK)} 条用例"
        + ("" if not failures else "；失败: " + "; ".join(failures)),
    )

    # 业务层失败（ok=false）必须被认成失败，否则 runtime_disabled 会被统计成成功。
    fake_ok = {"is_error": None, "content": '{"result":"{\\n  \\"ok\\": true}"}'}
    fake_bad = {
        "is_error": None,
        "content": '{"result":"{\\n  \\"ok\\": false,\\n  \\"error\\": {\\n    \\"code\\": \\"runtime_disabled\\"}"}',
    }
    fake_perm = {"is_error": True, "content": "Permission denied"}
    cases = (
        ("ok=true 不算失败", _tool_result_error(fake_ok), False, None),
        ("ok=false 算失败", _tool_result_error(fake_bad), True, "runtime_disabled"),
        ("is_error=true 算失败", _tool_result_error(fake_perm), True, "protocol_error"),
    )
    for label, (failed, code), expect_failed, expect_code in cases:
        if failed != expect_failed or code != expect_code:
            failures.append(f"{label}: 得到 ({failed}, {code})")
    record(
        "错误识别自检",
        "PASS" if not failures else "FAIL",
        f"{len(cases)} 条用例" + ("" if not failures else "；失败: " + "; ".join(failures)),
    )

    summary = {
        status: sum(1 for item in _results if item["status"] == status)
        for status in ("PASS", "FAIL", "UNVERIFIED")
    }
    print("[info] summary " + json.dumps(summary, ensure_ascii=False))
    return 0 if summary.get("FAIL", 0) == 0 else 1


def cmd_orca_link(args: argparse.Namespace) -> int:
    linkage = build_orca_linkage(args.dispatch)
    resolved = linkage.get("resolved")
    if resolved and resolved.get("run_id") and resolved.get("task_id"):
        record(
            "Run/Task/Dispatch 关联",
            "PASS",
            f"run={resolved['run_id']} task={resolved['task_id']} "
            f"dispatch={resolved['dispatch_id']} status={resolved['dispatch_status']}",
        )
    else:
        record("Run/Task/Dispatch 关联", "FAIL", "worker-show 未返回完整关联字段")

    # 终端 incarnation 以 terminal list 为准：worker-show 只给 processIncarnation，
    # 终端重启会换 incarnation，用旧值当关联键会把恢复点锚在失效进程上。
    terminals = linkage["terminals"]
    if terminals.get("ok") and resolved:
        rows = (terminals["payload"].get("result") or {}).get("terminals") or []
        match = [row for row in rows if row.get("handle") == resolved.get("terminal_handle")]
        if match:
            row = match[0]
            resolved["terminal_incarnation_id"] = row.get("incarnationId")
            resolved["terminal_pty_id"] = row.get("ptyId")
            resolved["worktree_path"] = row.get("worktreePath")
            resolved["branch"] = row.get("branch")
            resolved["agent_identity"] = row.get("agentIdentity")
            record(
                "终端与工作树绑定",
                "PASS",
                f"incarnation={row.get('incarnationId')} branch={row.get('branch')}",
            )
        else:
            record("终端与工作树绑定", "UNVERIFIED", "terminal list 未包含该句柄")
    else:
        record("终端与工作树绑定", "UNVERIFIED", f"terminal list 失败: {terminals.get('error')}")

    if resolved and resolved.get("terminal_handle") and resolved.get("terminal_incarnation_id"):
        record(
            "终端标识",
            "PASS",
            f"handle={resolved['terminal_handle']} incarnation={resolved['terminal_incarnation_id']}",
        )
    elif resolved and resolved.get("terminal_handle"):
        record(
            "终端标识",
            "UNVERIFIED",
            f"handle={resolved['terminal_handle']}，未取得 incarnation",
        )
    else:
        record("终端标识", "FAIL", "缺少终端句柄")

    # 检查点实际取值：字段名清单只说明「需要什么」，这里落「取到了什么」。
    # head_sha / claude_session_id / last_raw_event_line 由本子命令直接采集；
    # 计时三项从 collect 产出的 capture-evidence 读取，避免两处口径不一致。
    worktree = (
        Path(resolved["worktree_path"]) if resolved and resolved.get("worktree_path") else None
    )
    session_info = _latest_claude_session(worktree)
    timing_values: dict[str, Any] = {
        "active_seconds": None,
        "env_wait_seconds": None,
        "approval_wait_seconds": None,
    }
    timing_source = None
    if args.evidence is not None and args.evidence.is_file():
        try:
            evidence_doc = json.loads(args.evidence.read_text(encoding="utf-8"))
            timing_doc = evidence_doc.get("timing") or {}
            if timing_doc.get("active_development_ms") is not None:
                timing_values["active_seconds"] = round(
                    timing_doc["active_development_ms"] / 1000, 3
                )
            if timing_doc.get("env_or_approval_wait_ms") is not None:
                timing_values["env_wait_seconds"] = round(
                    timing_doc["env_or_approval_wait_ms"] / 1000, 3
                )
            # 授权等待单独计时：演练无独立授权等待，有则如实取，没有保持 null。
            if timing_doc.get("approval_wait_ms") is not None:
                timing_values["approval_wait_seconds"] = round(
                    timing_doc["approval_wait_ms"] / 1000, 3
                )
            timing_source = str(args.evidence).replace("\\", "/")
        except (OSError, json.JSONDecodeError, TypeError):
            timing_source = None

    checkpoint = {
        "run_id": (resolved or {}).get("run_id"),
        "task_id": (resolved or {}).get("task_id"),
        "dispatch_id": (resolved or {}).get("dispatch_id"),
        "terminal_handle": (resolved or {}).get("terminal_handle"),
        "terminal_incarnation_id": (resolved or {}).get("terminal_incarnation_id"),
        "worktree_path": (resolved or {}).get("worktree_path"),
        "branch": (resolved or {}).get("branch"),
        "head_sha": _git_head(worktree),
        "claude_session_id": (session_info or {}).get("claude_session_id"),
        "last_raw_event_line": (session_info or {}).get("last_raw_event_line"),
        **timing_values,
    }
    linkage["checkpoint_values"] = checkpoint
    linkage["checkpoint_timing_source"] = timing_source
    linkage["checkpoint_gaps"] = {
        key: gap
        for key, gap in {
            "active_seconds": (
                None
                if checkpoint["active_seconds"] is not None
                else "需 --evidence 指向 collect 产物"
            ),
            "env_wait_seconds": (
                None
                if checkpoint["env_wait_seconds"] is not None
                else "需 --evidence 指向 collect 产物"
            ),
            "approval_wait_seconds": (
                None
                if checkpoint["approval_wait_seconds"] is not None
                else "演练无独立授权等待；正式开发由协调者逐条登记"
            ),
        }.items()
        if gap is not None
    }
    collected = [k for k, v in checkpoint.items() if v is not None]
    missing = [k for k, v in checkpoint.items() if v is None]
    record(
        "重启检查点实际取值",
        "PASS" if not missing else "UNVERIFIED",
        f"已采集 {len(collected)}/{len(checkpoint)} 项"
        + ("" if not missing else f"；缺 {missing}（{linkage['checkpoint_gaps']}）"),
    )

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(linkage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"[info] 关联证据已写入 {args.out}")

    summary = {
        status: sum(1 for item in _results if item["status"] == status)
        for status in ("PASS", "FAIL", "UNVERIFIED")
    }
    print("[info] summary " + json.dumps(summary, ensure_ascii=False))
    return 0 if summary.get("FAIL", 0) == 0 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    collect = sub.add_parser("collect", help="从原始事件导出可读会话、分类统计与指纹")
    collect.add_argument("--rehearsal-dir", type=Path, required=True)
    collect.add_argument("--initial-prompt", type=Path, default=None)
    collect.add_argument("--transcript", type=Path, default=None)
    collect.add_argument("--out", type=Path, default=None)
    collect.set_defaults(func=cmd_collect)

    link = sub.add_parser("orca-link", help="采集 Orca Run/Task/Dispatch/终端/会话关联")
    link.add_argument("--dispatch", required=True)
    link.add_argument("--evidence", type=Path, default=None)
    link.add_argument("--out", type=Path, default=None)
    link.set_defaults(func=cmd_orca_link)

    sub.add_parser("selfcheck", help="验证脱敏与错误识别规则本身").set_defaults(func=cmd_selfcheck)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
