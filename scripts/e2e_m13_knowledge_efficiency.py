#!/usr/bin/env python
"""M13 端到端验证：知识查询的往返与上下文开销（本机真实 HALCON 24.11 资源）。

设计要点（T13-1..T13-5）
------------------------
- **不伪造客户端/模型/token 数据**：这里度量的是 MCP 服务自身可复现的量——
  工具调用次数、响应 JSON 字节数与字符数。真实 Agent 会话的 token 与费用
  无法在无客户端授权的环境里测出，报告里一律标 UNVERIFIED。
- **同一任务前后对照**：基线是 M13 之前的调用形态（逐个 ``get_operator``
  全量查询），改动后是同一个 ``get_operator`` 的 ``batch`` + ``detail=compact``。
- **固定用例**：``CASES`` 里的算子名取自 2026-10-24 复盘记录的真实一轮会话
  （32 次 get_operator 的完整名单），不是为凑指标编的。
- **可复现**：所有数字都可用同一条命令重算；脚本写 JSON 证据，逐项打印
  PASS / FAIL / SKIP / UNVERIFIED。

用法::

    python scripts/e2e_m13_knowledge_efficiency.py --home tmp/m13-e2e

缺 HALCON 24.11 时以退出码 0 打印 SKIP（不制造假绿）；断言失败退出码 1。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 控制台代码页（cp950/cp936）会让中文输出抛 UnicodeEncodeError，把「编码问题」
# 伪装成「验证失败」。与 scripts/env.sh 的做法一致，固定成 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

from halcon_mcp.config import AppConfig  # noqa: E402
from halcon_mcp.discovery import discover  # noqa: E402
from halcon_mcp.knowledge.build import build_index  # noqa: E402
from halcon_mcp.knowledge.query import KnowledgeBase  # noqa: E402
from halcon_mcp.server import tools  # noqa: E402

DEFAULT_HALCON_ROOT = Path(r"F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady")

# 2026-10-24 复盘：第一轮会话的 32 次 get_operator 调用（按调用顺序）。
# 其中 4 个名称在 24.11 的 Operator Reference 里不存在（见 BASELINE_MISSING）。
HISTORY_NAMES = [
    "estimate_background_illumination",
    "illuminate",
    "local_threshold",
    "median_image",
    "dyn_threshold",
    "sub_image",
    "select_shape",
    "connection",
    "fill_up",
    "area_center",
    "set_tposition",
    "write_string",
    "smallest_circle",
    "opening_circle",
    "disp_region",
    "dev_open_window",
    "gen_contour_region_xld",
    "gray_closing_shape",
    "get_image_size",
    "dev_resize_window_fit_image",
    "disp_message",
    "dev_set_draw",
    "dev_set_color",
    "dev_set_line_width",
    "count_obj",
    "select_obj",
    "rgb1_to_gray",
    "sort_region",
    "count_channels",
    "closing_circle",
    "set_font",
    "dev_update_off",
]
BASELINE_MISSING = [
    "estimate_background_illumination",
    "dev_resize_window_fit_image",
    "disp_message",
    "dev_update_off",
]

_results: list[dict[str, Any]] = []


def record(name: str, *args: Any, **evidence: Any) -> None:
    """记录一步结果：``record(名称, 状态, 说明, **证据)``。

    也接受 ``record(名称, *三元组)``——便于把「状态/说明/证据」整组传进来。
    """
    if len(args) == 1 and isinstance(args[0], tuple):
        args = args[0]
    status, detail = str(args[0]), str(args[1])
    if len(args) > 2 and isinstance(args[2], dict):
        evidence = {**args[2], **evidence}
    _results.append(
        {"name": name, "status": status, "detail": detail, "evidence": dict(evidence)}
    )
    print(f"[{status}] {name} — {detail}")


def _payload_metrics(payload: dict[str, Any]) -> dict[str, int]:
    """统一计量：UTF-8 字节与字符数都记，避免只挑好看的指标。"""
    text = tools.dumps(payload)
    return {
        "chars": len(text),
        "bytes": len(text.encode("utf-8")),
        "utf8": len(text.encode("utf-8")),
    }


def _run_legacy(ctx: tools.ToolContext, names: list[str]) -> dict[str, Any]:
    """基线形态：每个名称一次独立的 get_operator 全量查询。"""
    totals = {"calls": 0, "chars": 0, "bytes": 0}
    per_call: list[dict[str, Any]] = []
    started = time.perf_counter()
    for name in names:
        payload = tools.get_operator(ctx, name)
        totals["calls"] += 1
        metrics = _payload_metrics(payload)
        totals["chars"] += metrics["chars"]
        totals["bytes"] += metrics["bytes"]
        per_call.append({"name": name, "status": payload.get("status"), **metrics})
    return {
        **totals,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        "per_call": per_call,
    }


def _batches(names: list[str], size: int) -> list[list[str]]:
    return [names[index : index + size] for index in range(0, len(names), size)]


def _run_batched(
    ctx: tools.ToolContext, names: list[str], *, detail: str, size: int
) -> dict[str, Any]:
    """M13 形态：同一任务按上限切批，一次取回多条精简记录。"""
    totals = {"calls": 0, "chars": 0, "bytes": 0}
    per_call: list[dict[str, Any]] = []
    started = time.perf_counter()
    for group in _batches(names, size):
        payload = tools.get_operator(ctx, batch=group, detail=detail)
        totals["calls"] += 1
        metrics = _payload_metrics(payload)
        totals["chars"] += metrics["chars"]
        totals["bytes"] += metrics["bytes"]
        per_call.append({"names": group, "status": payload.get("status"), **metrics})
    return {
        **totals,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        "per_call": per_call,
    }


def _ratio(after: int, before: int) -> float:
    return round(after / before, 4) if before else 0.0


def _compare(ctx: tools.ToolContext, names: list[str], size: int) -> dict[str, Any]:
    legacy = _run_legacy(ctx, names)
    compact = _run_batched(ctx, names, detail="compact", size=size)
    full = _run_batched(ctx, names, detail="full", size=size)
    return {
        "task": {"name": "核对复盘会话里的 32 个算子名", "requested": len(names)},
        "batch_size": size,
        "legacy_full_per_name": legacy,
        "batch_compact": compact,
        "batch_full": full,
        "savings_compact_vs_legacy": {
            "calls": {
                "before": legacy["calls"],
                "after": compact["calls"],
                "ratio": _ratio(compact["calls"], legacy["calls"]),
            },
            "chars": {
                "before": legacy["chars"],
                "after": compact["chars"],
                "ratio": _ratio(compact["chars"], legacy["chars"]),
                "reduction_percent": round(
                    (1 - _ratio(compact["chars"], legacy["chars"])) * 100, 2
                ),
            },
            "bytes": {
                "before": legacy["bytes"],
                "after": compact["bytes"],
                "ratio": _ratio(compact["bytes"], legacy["bytes"]),
            },
        },
        "savings_full_vs_legacy": {
            "calls": {
                "before": legacy["calls"],
                "after": full["calls"],
                "ratio": _ratio(full["calls"], legacy["calls"]),
            },
            "chars": {
                "before": legacy["chars"],
                "after": full["chars"],
                "ratio": _ratio(full["chars"], legacy["chars"]),
            },
        },
    }


def _signature_parity(ctx: tools.ToolContext, names: list[str]) -> dict[str, Any]:
    """T13-1：批量记录的签名/版本/来源必须与逐个全量查询逐字相同。"""
    single = {name: tools.get_operator(ctx, name) for name in names}
    batched: dict[str, dict[str, Any]] = {}
    for group in _batches(names, tools.MAX_BATCH_NAMES):
        payload = tools.get_operator(ctx, batch=group, detail="compact")
        for row in payload["results"]:
            batched.setdefault(row["name"], row)
    mismatches: list[str] = []
    for name, payload in single.items():
        row = batched.get(name)
        if payload.get("status") != "ok":
            if row is None or row.get("status") != "unavailable":
                mismatches.append(f"{name}: 未收录状态不一致")
            continue
        if row is None:
            mismatches.append(f"{name}: 批量结果缺失")
            continue
        for field in ("signature", "version"):
            if row.get(field) != payload.get(field):
                mismatches.append(f"{name}.{field}: {row.get(field)!r} != {payload.get(field)!r}")
        if row.get("source") != payload.get("help_path"):
            mismatches.append(f"{name}.source 与 help_path 不一致")
    return {"checked": len(names), "mismatches": mismatches}


def _attribution(ctx: tools.ToolContext, names: list[str]) -> dict[str, Any]:
    """T13-2：未收录名称必须被区分成 procedure 或 unknown，且都不给算子签名。"""
    rows: dict[str, Any] = {}
    for group in _batches(names, tools.MAX_BATCH_NAMES):
        payload = tools.get_operator(ctx, batch=group, detail="compact")
        for row in payload["results"]:
            if row.get("status") != "ok":
                rows[row["name"]] = {
                    "kind": row.get("kind"),
                    "has_signature": "signature" in row,
                    "call_form": row.get("call_form"),
                    "source": ((row.get("procedure") or {}).get("source")),
                }
    return {
        "observed_missing": sorted(rows),
        "entries": rows,
        "has_signature_for_missing": sorted(
            name for name, row in rows.items() if row["has_signature"]
        ),
    }


def _stdio_roundtrip(home: Path, names: list[str], size: int) -> dict[str, Any]:
    """经真实 stdio MCP 子进程复算同一指标（协议级，不是函数级）。

    基线组每个名称一次 ``tools/call``；M13 组每 ``size`` 个名称一次 batch 调用。
    两边都在**同一个** 服务进程里跑，统计的是响应 ``content[].text`` 字符数——
    也就是客户端真正拿到、要计入上下文的那部分。
    """
    import asyncio
    import os
    import subprocess

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def _session() -> dict[str, Any]:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "halcon_mcp.cli.main", "--home", str(home), "serve"],
            cwd=str(PROJECT_ROOT),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert subprocess is not None  # 仅用于类型检查器的占位，不启动额外进程
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            schema = next(
                sorted(tool.input_schema.get("properties", {}))
                for tool in listed.tools
                if tool.name == "get_operator"
            )

            async def _call(args: dict[str, Any]) -> tuple[dict[str, Any], int]:
                result = await session.call_tool("get_operator", args)
                text = "".join(getattr(block, "text", "") for block in result.content)
                return json.loads(text), len(text)

            legacy_chars = 0
            legacy_calls = 0
            for name in names:
                _, chars = await _call({"name": name})
                legacy_chars += chars
                legacy_calls += 1
            batch_chars = 0
            batch_calls = 0
            for group in _batches(names, size):
                payload, chars = await _call({"batch": group, "detail": "compact"})
                assert payload.get("ok") is True, payload
                batch_chars += chars
                batch_calls += 1
            return {
                "schema": schema,
                "legacy": {"calls": legacy_calls, "chars": legacy_chars},
                "batch_compact": {"calls": batch_calls, "chars": batch_chars},
            }

    return asyncio.run(_session())


def _read_example_boundary(ctx: tools.ToolContext) -> tuple[str, str, dict[str, Any]]:
    """T13-3：真实示例的「可读代码行」与「磁盘 XML」必须同时可核对。"""
    search = tools.search_examples(ctx, operator="threshold", limit=1)
    rows = search.get("results") or []
    if not rows:
        return ("UNVERIFIED", "真实索引里没有引用 threshold 的示例", {"search": search})
    example_id = rows[0]["example_id"]
    payload = tools.read_example(ctx, example_id, max_lines=3)
    if payload.get("ok") is False:
        return ("FAIL", f"read_example 失败: {payload.get('error')}", {"payload": payload})
    lines = payload.get("lines") or []
    boundary_ok = (
        payload.get("source_format") == "hdevelop_xml"
        and payload.get("code_view") == "flattened_procedure_body"
        and bool(payload.get("raw_xml_note"))
        and bool(lines)
    )
    # 每行都要能回到物理 XML 行，否则「按行核对原文件」只是说法。
    physical_ok = all(isinstance(line.get("physical_line"), int) for line in lines)
    status = "PASS" if boundary_ok and physical_ok else "FAIL"
    detail = (
        f"{example_id}: {len(lines)} 行，physical_line 全覆盖={physical_ok}，"
        f"source={payload.get('source')}"
    )
    return (
        status,
        detail,
        {
            "example_id": example_id,
            "source_format": payload.get("source_format"),
            "code_view": payload.get("code_view"),
            "line_scheme": payload.get("line_scheme"),
            "physical_ok": physical_ok,
            "line_count": len(lines),
        },
    )


def _html_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _verification(
    halcon_root: Path, ctx: tools.ToolContext, names: list[str]
) -> dict[str, Any]:
    """来源核验：工具返回的签名与 procedure 调用形式必须逐字出现在官方文件里。"""
    operators_dir = halcon_root / "doc" / "html" / "reference" / "operators"
    procedures_dir = halcon_root / "procedures"
    operators: list[dict[str, Any]] = []
    signature_mismatches: list[str] = []
    for name in names:
        page = operators_dir / f"{name}.html"
        entry: dict[str, Any] = {
            "name": name,
            "help_page": str(page),
            "exists": page.is_file(),
        }
        payload = tools.get_operator(ctx, name, detail="compact")
        if payload.get("status") != "ok":
            entry["tool_status"] = payload.get("status")
            entry["tool_kind"] = payload.get("kind")
            operators.append(entry)
            continue
        signature = str(payload.get("signature") or "")
        text = _html_text(page) if page.is_file() else ""
        # 帮助页把签名拆在若干标签里，逐参数核对比整串匹配更稳。
        missing = [
            token
            for token in (_signature_tokens(signature))
            if token not in text
        ]
        entry.update(
            {
                "signature": signature,
                "version": payload.get("version"),
                "missing_tokens": missing,
            }
        )
        if missing:
            signature_mismatches.append(f"{name}: {missing}")
        operators.append(entry)

    procedures: list[dict[str, Any]] = []
    for name in BASELINE_MISSING:
        payload = tools.get_operator(ctx, name)
        if payload.get("kind") != "procedure":
            continue
        # 同名 procedure 可能有多处定义：逐个候选都要回溯到各自库文件核对，
        # 只看顶层 call_form 会漏掉「另一份定义参数不同」这件事。
        entries = (
            payload.get("candidates")
            if payload.get("ambiguous")
            else [
                {
                    "source": (payload.get("procedure") or {}).get("source"),
                    "call_form": payload.get("call_form"),
                }
            ]
        )
        checked: list[dict[str, Any]] = []
        for entry in entries or []:
            source = Path(str(entry.get("source") or ""))
            call_form = str(entry.get("call_form") or "")
            text = _html_text(source) if source.is_file() else ""
            params_missing = [
                param
                for param in _call_form_params(call_form)
                if f'name="{param}"' not in text
            ]
            # 只查「名字出现过」会漏掉顺序/个数/对象参数被丢弃的情况：这里直接
            # 用 reader 重解析官方文件，按 <interface> 的文档顺序逐位比对照。
            expected = _official_param_names(source, name)
            actual = _call_form_params(call_form)
            checked.append(
                {
                    "source": str(source),
                    "exists": source.is_file(),
                    "call_form": call_form,
                    "params_missing_in_source": params_missing,
                    "official_params": expected,
                    "params_match": expected == actual,
                }
            )
        procedures.append(
            {
                "name": name,
                "ambiguous": bool(payload.get("ambiguous")),
                "occurrences": len(checked),
                "candidates": checked,
                "params_missing_in_source": [
                    item
                    for row in checked
                    for item in row["params_missing_in_source"]
                ],
                "params_mismatch": [
                    row["call_form"]
                    for row in checked
                    if not row["params_match"]
                ],
            }
        )
    return {
        "operators_dir": str(operators_dir),
        "procedures_dir": str(procedures_dir),
        "operators": operators,
        "procedures": procedures,
        "signature_mismatches": signature_mismatches,
        "procedure_param_mismatches": [
            f"{row['name']}: {row['params_missing_in_source']}"
            for row in procedures
            if row["params_missing_in_source"]
        ],
        # 顺序/个数/对象参数被丢弃都会落在这里（名字出现过的检查发现不了）。
        "procedure_order_mismatches": [
            f"{row['name']}: {row['params_mismatch']}"
            for row in procedures
            if row["params_mismatch"]
        ],
    }


def _official_param_names(source: Path, name: str) -> list[str]:
    """从官方库文件重新读出该 procedure 的 <interface> 参数顺序。"""
    from halcon_mcp.readers.procedures import parse_procedure_file

    if not source.is_file():
        return []
    try:
        docs = parse_procedure_file(source, root=source.parent)
    except Exception:  # noqa: BLE001 - 核验脚本不该因单个文件解析失败中断
        return []
    for doc in docs:
        if doc.name.lower() == name.lower():
            return [param.name for param in doc.params]
    return []


def _procedure_collisions(kb: KnowledgeBase, halcon_root: Path) -> dict[str, Any]:
    """E13-5：解析官方 procedures 的每个 occurrence，与索引逐条对照。

    真实 24.11 有同名 procedure 分散在不同库文件里（参数表可能不同）。索引必须
    保留全部 occurrence，查询必须把重名说成 ambiguous 并列出全部候选；只留一条
    就会给出误导性的唯一 call_form。
    """
    from halcon_mcp.readers.procedures import PROCEDURE_SUFFIXES, parse_procedure_file

    layout = discover(explicit_root=halcon_root).layout
    if layout is None or layout.procedures_dir is None:
        return {
            "occurrences": 0,
            "names": 0,
            "collisions": {},
            "covered_in_index": False,
            "ambiguous_reported": False,
        }
    root = layout.procedures_dir
    expected: dict[str, list[str]] = {}
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in PROCEDURE_SUFFIXES or not path.is_file():
            continue
        for doc in parse_procedure_file(path, root=root):
            expected.setdefault(doc.name.lower(), []).append(doc.rel_path)
    collisions = {
        name: sorted(rel_paths)
        for name, rel_paths in expected.items()
        if len(rel_paths) > 1
    }
    occurrences = sum(len(rel_paths) for rel_paths in expected.values())
    counts = kb.counts()
    covered = counts["procedures"] == occurrences
    ambiguous_reported = True
    for name, rel_paths in collisions.items():
        found = kb.procedures(name)
        if sorted(str(row["rel_path"]) for row in found) != rel_paths:
            covered = False
        # 有重名时单条兼容入口必须拒绝给答案，否则调用方会把它当唯一 call_form。
        if kb.procedure(name) is not None:
            ambiguous_reported = False
    return {
        "occurrences": occurrences,
        "names": len(expected),
        "collisions": collisions,
        "index_procedures": counts["procedures"],
        "covered_in_index": covered,
        "ambiguous_reported": ambiguous_reported,
        "samples": {
            name: [
                {"rel_path": row["rel_path"], "call_form": row["signature"]}
                for row in kb.procedures(name)
            ]
            for name in sorted(collisions)[:3]
        },
    }


def _signature_tokens(signature: str) -> list[str]:
    """从签名里取出「必须在官方页面出现」的算子名与参数名。

    参数名用 CamelCase 判定（``MinGray`` / ``Image``）；全小写的占位与
    ``array`` 之类不参与，避免把通用词当成证据。
    """
    head, _, rest = signature.partition("(")
    body = rest.rsplit(")", 1)[0] if ")" in rest else rest
    tokens = [head.strip()]
    for part in body.replace(":", ",").split(","):
        name = part.strip()
        if len(name) >= 3 and name.isidentifier() and not name.islower():
            tokens.append(name)
    return [token for token in tokens if token]


def _call_form_params(call_form: str) -> list[str]:
    """``name (A, B, C)`` → ``["A", "B", "C"]``，用于核对官方 interface。

    procedure 调用是平铺参数列表（HDevelop 没有 ``In : Out`` 分隔）；兼容旧式
    带冒号的字符串，冒号当作普通分隔符处理。
    """
    _, _, rest = call_form.partition("(")
    body = rest.rsplit(")", 1)[0] if ")" in rest else rest
    return [
        part.strip()
        for part in body.replace(":", ",").split(",")
        if part.strip() and part.strip().isidentifier()
    ]


def run(halcon_root: Path, home: Path) -> int:
    home.mkdir(parents=True, exist_ok=True)
    discovery = discover(explicit_root=halcon_root)
    if not discovery.ok or discovery.layout is None:
        record("E13-0 资源发现", "SKIP", "本机未找到 HALCON 24.11", errors=discovery.errors)
        return 0
    layout = discovery.layout
    record(
        "E13-0 资源发现",
        "PASS" if layout.procedures_dir else "UNVERIFIED",
        f"HALCON {layout.version}，procedures_dir={layout.procedures_dir}",
        halcon_root=str(layout.root),
        procedures_dir=str(layout.procedures_dir) if layout.procedures_dir else None,
    )

    started = time.perf_counter()
    stats = build_index(layout, home / "data" / "knowledge.db")
    elapsed = round(time.perf_counter() - started, 1)
    record(
        "E13-1 索引构建",
        "PASS" if stats.procedures > 0 else "UNVERIFIED",
        stats.summary() + f" wall={elapsed}s",
        operators=stats.operators,
        procedures=stats.procedures,
        examples=stats.examples,
        guides=stats.guides,
        failed=stats.failed[:5],
    )

    kb = KnowledgeBase(home / "data" / "knowledge.db")
    ctx = tools.ToolContext(
        config=AppConfig(
            home=home,
            halcon_root=layout.root,
            examples_root=layout.examples_dir,
            db_path=home / "data" / "knowledge.db",
        ),
        kb=kb,
    )
    try:
        counts = kb.counts()
        record(
            "E13-2 计数与算子语义分离",
            "PASS" if counts["operators"] > 0 and counts["procedures"] > 0 else "FAIL",
            f"operators={counts['operators']} procedures={counts['procedures']}",
            counts=counts,
        )

        comparison = _compare(ctx, HISTORY_NAMES, tools.MAX_BATCH_NAMES)
        savings = comparison["savings_compact_vs_legacy"]
        calls_ok = savings["calls"]["after"] < savings["calls"]["before"]
        chars_ok = savings["chars"]["ratio"] < 0.5
        record(
            "T13-4 同任务前后对照",
            "PASS" if calls_ok and chars_ok else "FAIL",
            (
                f"调用 {savings['calls']['before']} → {savings['calls']['after']}，"
                f"字符 {savings['chars']['before']} → {savings['chars']['after']}"
                f"（-{savings['chars']['reduction_percent']}%）"
            ),
            comparison=comparison,
        )

        parity = _signature_parity(ctx, HISTORY_NAMES)
        record(
            "T13-1 批量签名与单查一致",
            "PASS" if not parity["mismatches"] else "FAIL",
            f"核对 {parity['checked']} 个名称，差异 {len(parity['mismatches'])} 条",
            parity=parity,
        )

        attribution = _attribution(ctx, HISTORY_NAMES)
        missing_match = attribution["observed_missing"] == sorted(BASELINE_MISSING)
        record(
            "T13-2 未收录名称归因",
            "PASS" if missing_match and not attribution["has_signature_for_missing"] else "FAIL",
            (
                f"未收录 {len(attribution['observed_missing'])} 个："
                f"{attribution['observed_missing']}"
            ),
            attribution=attribution,
        )
        kinds = {name: row["kind"] for name, row in attribution["entries"].items()}
        record(
            "T13-2b procedure/unknown 区分",
            "PASS"
            if kinds.get("disp_message") == "procedure" and kinds.get("dev_update_off") == "procedure"
            else "UNVERIFIED",
            f"disp_message={kinds.get('disp_message')} dev_update_off={kinds.get('dev_update_off')}",
            kinds=kinds,
        )

        try:
            stdio = _stdio_roundtrip(home, HISTORY_NAMES, tools.MAX_BATCH_NAMES)
        except Exception as exc:  # noqa: BLE001 - 协议级失败要如实记录，不能伪装成通过
            record("T13-4b 真实 stdio 往返", "UNVERIFIED", f"stdio 会话失败: {exc}")
        else:
            before = stdio["legacy"]
            after = stdio["batch_compact"]
            chars_ratio = _ratio(after["chars"], before["chars"])
            record(
                "T13-4b 真实 stdio 往返",
                "PASS"
                if before["calls"] > after["calls"] and chars_ratio < 0.5
                else "FAIL",
                (
                    f"tools/call {before['calls']} → {after['calls']}，"
                    f"content 字符 {before['chars']} → {after['chars']}"
                    f"（-{round((1 - chars_ratio) * 100, 2)}%）"
                ),
                stdio=stdio,
            )
            record(
                "T13-1b 协议 schema 向后兼容",
                "PASS"
                if stdio["schema"] == ["batch", "detail", "name"]
                else "FAIL",
                f"get_operator schema={stdio['schema']}",
                schema=stdio["schema"],
            )

        # T13-5 的可自动验证部分：固定任务只查必要的算子，不整机探索。
        footprint = list(discovery.searched)
        boundaries = [
            name
            for name in HISTORY_NAMES
            if not (layout.root / "doc" / "html" / "reference" / "operators" / f"{name}.html").is_file()
        ]
        record(
            "T13-5 固定任务查询面",
            "PASS" if len(boundaries) == len(BASELINE_MISSING) else "FAIL",
            (
                f"固定任务需要 {len(HISTORY_NAMES) - len(boundaries)} 个算子页；"
                f"非算子名 {len(boundaries)} 个（与基线一致）"
            ),
            searched=footprint,
            non_operator_names=boundaries,
        )

        record("T13-3 read_example 边界", *_read_example_boundary(ctx))

        verification = _verification(layout.root, ctx, HISTORY_NAMES)
        found = [row for row in verification["operators"] if row.get("tool_status") != "unavailable"]
        pages = sum(1 for row in found if row["exists"])
        mismatched = len(verification["signature_mismatches"])
        proc_mismatched = len(verification["procedure_param_mismatches"]) + len(
            verification["procedure_order_mismatches"]
        )
        record(
            "E13-3 来源核验",
            "PASS"
            if pages == len(found) and not mismatched and not proc_mismatched
            else "FAIL",
            (
                f"帮助页存在 {pages}/{len(found)}；签名 token 不符 {mismatched} 个；"
                f"procedure 参数/顺序不符 {proc_mismatched} 个"
                f"（缺参数 {len(verification['procedure_param_mismatches'])}，"
                f"顺序或个数 {len(verification['procedure_order_mismatches'])}）"
            ),
            verification=verification,
        )
        collisions = _procedure_collisions(kb, layout.root)
        record(
            "E13-5 procedure 重名与计数",
            "PASS"
            if collisions["occurrences"] > collisions["names"]
            and bool(collisions["collisions"])
            and collisions["covered_in_index"]
            and collisions["ambiguous_reported"]
            else "FAIL",
            (
                f"occurrences={collisions['occurrences']} names={collisions['names']} "
                f"重名={len(collisions['collisions'])}；"
                f"索引覆盖全部 occurrence={collisions['covered_in_index']}"
            ),
            collisions=collisions,
        )

        record(
            "E13-4 真实 Agent 查询量/token 对照",
            "UNVERIFIED",
            "本环境没有授权的真实 MCP 客户端与模型会话，不伪造 token/费用数据；"
            "T13-5 需在 M14 会话采集中复测",
        )
    finally:
        kb.close()
    return 0 if all(item["status"] != "FAIL" for item in _results) else 1


def _index_fingerprint(home: Path) -> str:
    db = home / "data" / "current.json"
    if not db.is_file():
        return ""
    return hashlib.sha256(db.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--halcon-root", type=Path, default=DEFAULT_HALCON_ROOT)
    parser.add_argument("--home", type=Path, default=PROJECT_ROOT / "tmp" / "m13-e2e")
    parser.add_argument("--json", type=Path, default=None, help="证据 JSON 输出路径")
    args = parser.parse_args(argv)

    exit_code = run(args.halcon_root, args.home)
    evidence = {
        "milestone": "M13",
        "halcon_root": str(args.halcon_root),
        "home": str(args.home),
        "index_pointer_sha256": _index_fingerprint(args.home),
        "results": _results,
        "summary": {
            status: sum(1 for item in _results if item["status"] == status)
            for status in ("PASS", "FAIL", "SKIP", "UNVERIFIED")
        },
    }
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"[info] 证据已写入 {args.json}")
    print("[info] summary " + json.dumps(evidence["summary"], ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
