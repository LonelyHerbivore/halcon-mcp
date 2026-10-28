#!/usr/bin/env python
"""Issue #22 真实端到端核对：分片 04 策编源 → 索引 → 真实 stdio get_operator。

与 tests/ 下的合成树测试互补：这里读**本机真实 HALCON 24.11 安装**与仓库里的
`knowledge/batching`，走一遍管理员实际会执行的链路：

1. 分片 04 的数据契约（范围/排序/唯一/官方来源/无状态字段/案例成对）；
2. 真实 `discover` + `build_index`（含策编 JSONL 导入）与幂等；
3. **真实 stdio 子进程** MCP 会话：`get_operator` 的 compact / full / batch 回执。

未安装 HALCON 24.11 时以退出码 0 打印 SKIP（不制造假绿）。

用法：
    python scripts/e2e_issue22_shard04.py [--halcon-root PATH] [--home DIR]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.discovery import discover  # noqa: E402
from halcon_mcp.knowledge.batching import batching_source_dir, load_batching  # noqa: E402
from halcon_mcp.knowledge.build import build_index  # noqa: E402
from halcon_mcp.knowledge.publish import read_pointer  # noqa: E402
from halcon_mcp.readers.html import (  # noqa: E402
    normalize_space,
    parse_html,
    section_id_map,
    section_text,
)

SHARD_ID = "shard-04"
SHARD_INDEX = 3
SEVEN_TOOLS = [
    "get_guide_links",
    "get_operator",
    "halcon_usage_guide",
    "read_example",
    "read_guide_section",
    "search_examples",
    "search_knowledge",
]
# `source_section` 允许出现的章节名（页面 `<h2 id=...>`）与 Description 内的 `<h3>` 小节。
SECTION_IDS = {
    "Description": "sec_description",
    "Parameters": "sec_parameters",
    "Attention": "sec_attention",
    "Execution Information": "sec_execution",
    "Example (HDevelop)": "sec_example_hdevelop",
    "Result": "sec_result",
    "Complexity": "sec_complexity",
}
PARALLEL_TEXT = {
    "tuple_level": "Automatically parallelized on tuple level",
    "internal_data_level": "Automatically parallelized on internal data level",
    "not_parallelized": "Processed without parallelization",
}


def _report(step: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {step}" + (f" — {detail}" if detail else ""), flush=True)
    return ok


def shard_rows() -> list[dict[str, object]]:
    """本分片 JSONL 的原始记录（不含 `#` 注释行）。"""
    path = batching_source_dir(PROJECT_ROOT) / "shards" / f"{SHARD_ID}.jsonl"
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]


def check_shard_contract() -> tuple[bool, str]:
    """分片数据契约：范围、排序、唯一、官方来源、无状态字段、案例成对。"""
    manifest = json.loads(
        (batching_source_dir(PROJECT_ROOT) / "halcon-24.11.manifest.json").read_text(
            encoding="utf-8"
        )
    )
    allowed = set(manifest["shards"][SHARD_INDEX]["operators"])
    rows = shard_rows()
    names = [str(row["operator"]) for row in rows]
    problems: list[str] = []
    if names != sorted(names):
        problems.append("记录未按算子名升序")
    if len(names) != len(set(names)):
        problems.append("分片内重复登记")
    outside = sorted(set(names) - allowed)
    if outside:
        problems.append(f"越片登记 {outside[:5]}")
    for row in rows:
        name = row["operator"]
        if row.get("halcon_version") != "24.11":
            problems.append(f"{name}: 版本不是 24.11")
        if row.get("source_url") != f"https://www.mvtec.com/doc/halcon/2411/en/{name}.html":
            problems.append(f"{name}: source_url 不是本算子官方页")
        if {"status", "review_status", "verified", "unsupported", "unknown"} & set(row):
            problems.append(f"{name}: 出现逐算子状态字段")
        if "example" in row and not str(row.get("example_source", "")).startswith(
            "https://www.mvtec.com/"
        ):
            problems.append(f"{name}: example 缺少官方来源")
        if "example_source" in row and "example" not in row:
            problems.append(f"{name}: 有 example_source 却无 example")
    if problems:
        return False, "; ".join(problems[:8])
    return True, f"records={len(rows)}/{len(allowed)} sorted+unique+in-scope"


def check_against_official_pages(halcon_root: Path) -> tuple[bool, str]:
    """逐条把记录对回本机官方页面：章节真实存在、并行取值逐字一致、案例原文可查。

    只读本机安装的帮助页，不执行任何 HALCON 算子。
    """
    operators_dir = halcon_root / "doc" / "html" / "reference" / "operators"
    problems: list[str] = []
    sections_checked = 0
    examples_checked = 0
    for row in shard_rows():
        name = str(row["operator"])
        page = operators_dir / f"{name}.html"
        if not page.is_file():
            problems.append(f"{name}: 本机缺少官方页面")
            continue
        html = page.read_text(encoding="utf-8", errors="replace")
        node = parse_html(html)
        ids = section_id_map(node)
        for part in str(row["source_section"]).split("/"):
            part = part.strip()
            if part not in SECTION_IDS:
                if f"<h3>{part}</h3>" in html:
                    sections_checked += 1
                else:
                    problems.append(f"{name}: 未知章节名 {part!r}")
                continue
            sid = SECTION_IDS[part]
            if sid not in ids or not normalize_space(section_text(node, ids[sid])):
                problems.append(f"{name}: 章节 {part} 缺失或为空")
                continue
            sections_checked += 1
        exec_text = (
            normalize_space(section_text(node, ids["sec_execution"]))
            if "sec_execution" in ids
            else ""
        )
        want = row.get("parallel")
        if want:
            if PARALLEL_TEXT[str(want)] not in exec_text:
                problems.append(f"{name}: parallel={want} 与官方 Execution Information 不符")
            others = [k for k, v in PARALLEL_TEXT.items() if k != want and v in exec_text]
            for other in others:
                marker = {
                    "internal_data_level": "internal data level",
                    "tuple_level": "tuple level",
                }[other]
                if marker not in str(row.get("limits", "")):
                    problems.append(f"{name}: 官方还含 {other}，但 limits 未注明")
        if row.get("example"):
            example_text = (
                normalize_space(section_text(node, ids["sec_example_hdevelop"]))
                if "sec_example_hdevelop" in ids
                else ""
            )
            flat = re.sub(r"\s+", " ", example_text.replace("\\", " "))
            target = re.sub(r"\s+", " ", str(row["example"]).replace("\\", " ")).strip()
            if target not in flat:
                problems.append(f"{name}: example 未在官方示例中找到")
            else:
                examples_checked += 1
    if problems:
        return False, "; ".join(problems[:8])
    return True, (
        f"records={len(shard_rows())} sections={sections_checked} examples={examples_checked}"
    )


def _write_config(home: Path, halcon_root: Path) -> None:
    (home / "config").mkdir(parents=True, exist_ok=True)
    (home / "config" / "config.toml").write_text(
        f'[halcon]\nroot = "{halcon_root.as_posix()}"\n', encoding="utf-8"
    )


async def _stdio_calls(home: Path) -> dict[str, object]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "halcon_mcp.cli.main", "--home", str(home), "serve"],
        env={
            **os.environ,
            "PYTHONIOENCODING": "utf-8",
            # 本 worktree 的 src 优先于站点包里的 editable 安装。
            "PYTHONPATH": str(PROJECT_ROOT / "src"),
        },
        cwd=str(PROJECT_ROOT),
    )
    captured: dict[str, object] = {}
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        captured["tools"] = sorted(tool.name for tool in (await session.list_tools()).tools)

        async def call(name: str, args: dict[str, object]) -> dict[str, object]:
            result = await session.call_tool(name, args)
            return json.loads("".join(getattr(block, "text", "") for block in result.content))

        captured["compact_broadcast"] = await call(
            "get_operator", {"name": "distance_pp", "detail": "compact"}
        )
        captured["full_broadcast"] = await call("get_operator", {"name": "distance_pp"})
        captured["compact_control_tuple"] = await call(
            "get_operator", {"name": "disp_circle", "detail": "compact"}
        )
        captured["compact_iconic"] = await call(
            "get_operator", {"name": "elliptic_axis", "detail": "compact"}
        )
        captured["no_batching"] = await call(
            "get_operator", {"name": "dev_set_system", "detail": "compact"}
        )
        captured["batch"] = await call(
            "get_operator",
            {"batch": ["distance_pp", "disp_circle", "dev_set_system"], "detail": "compact"},
        )
    return captured


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #22 分片 04 真实 e2e")
    parser.add_argument("--halcon-root", type=Path, default=None)
    parser.add_argument("--home", type=Path, default=None)
    args = parser.parse_args(argv)

    halcon_root = args.halcon_root or Path(
        os.environ.get("HALCONROOT", "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady")
    )
    discovery = discover(explicit_root=halcon_root)
    if not discovery.ok or discovery.layout is None:
        print(f"SKIP: 本机没有可用的 HALCON 24.11 安装 ({halcon_root})")
        for problem in discovery.errors:
            print(f"  {problem}")
        return 0

    source = batching_source_dir(PROJECT_ROOT)
    records = load_batching(source)
    ok = _report("curated-source-loads", bool(records), f"records={len(records)}")
    contract_ok, contract_detail = check_shard_contract()
    ok &= _report("shard-04-data-contract", contract_ok, contract_detail)
    doc_ok, doc_detail = check_against_official_pages(halcon_root)
    ok &= _report("shard-04-matches-official-pages", doc_ok, doc_detail)

    home = (args.home or (PROJECT_ROOT / "tmp" / "issue22-e2e-home")).resolve()
    _write_config(home, halcon_root)
    db = home / "data" / "knowledge.db"
    stats = build_index(discovery.layout, db, batching_root=source)
    ok &= _report(
        "index-imports-shard04",
        stats.batching == len(records) and not stats.batching_unmatched,
        f"batching={stats.batching} unmatched={stats.batching_unmatched[:5]} "
        f"operators={stats.operators}",
    )
    again = build_index(discovery.layout, db, batching_root=source)
    ok &= _report(
        "index-update-idempotent", again.new_version is False, f"new_version={again.new_version}"
    )
    pointer = read_pointer(db.parent)
    ok &= _report(
        "current-json-published",
        pointer is not None,
        f"db_file={pointer.db_file if pointer else None}",
    )

    try:
        captured = asyncio.run(_stdio_calls(home))
    except Exception as exc:  # 真实 stdio 失败必须如实报 FAIL，不吞掉
        ok &= _report("stdio-session", False, repr(exc))
        captured = {}

    if captured:
        ok &= _report(
            "stdio-seven-tools",
            captured["tools"] == SEVEN_TOOLS,
            f"tools={len(captured['tools'])}",  # type: ignore[arg-type]
        )
        compact = captured["compact_broadcast"]["batching"]  # type: ignore[index]
        ok &= _report(
            "compact-broadcast-with-example",
            compact.get("mode") == "control_tuple_broadcast" and "example" in compact,
            json.dumps(compact, ensure_ascii=False),
        )
        full = captured["full_broadcast"]["batching"]  # type: ignore[index]
        ok &= _report(
            "full-broadcast-rules",
            all(
                key in full
                for key in ("input_rule", "output_rule", "parallel", "source_url", "source_section")
            ),
            json.dumps(
                {key: full.get(key) for key in ("parallel", "source_url")}, ensure_ascii=False
            ),
        )
        control = captured["compact_control_tuple"]["batching"]  # type: ignore[index]
        ok &= _report(
            "compact-control-tuple-no-example",
            set(control) == {"mode", "benefit"},
            json.dumps(control, ensure_ascii=False),
        )
        iconic = captured["compact_iconic"]["batching"]  # type: ignore[index]
        ok &= _report(
            "compact-iconic-array-with-example",
            iconic.get("mode") == "iconic_object_array" and "example" in iconic,
            json.dumps(iconic, ensure_ascii=False),
        )
        plain = captured["no_batching"]
        ok &= _report(
            "operator-without-curated-entry-omits-batching",
            plain.get("status") == "ok" and "batching" not in plain,  # type: ignore[union-attr]
            f"signature={plain.get('signature')}",  # type: ignore[union-attr]
        )
        batch = captured["batch"]
        modes = [row.get("batching", {}).get("mode") for row in batch.get("results", [])]  # type: ignore[union-attr]
        ok &= _report(
            "batch-keeps-order-and-batching",
            batch.get("returned") == 3  # type: ignore[union-attr]
            and modes[0]
            and modes[1]
            and modes[2] is None,
            f"modes={modes}",
        )

    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
