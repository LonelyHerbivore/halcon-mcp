#!/usr/bin/env python
"""真实本机 HALCON 24.11 资源的端到端核对（开发机用，不随发布分发）。

与 tests/ 下的合成测试互补：这里读取**本机真实安装**，验证
1. 资源发现能识别 24.11.x 并定位 operators / examples / guides；
2. 增量建索引的规模与耗时；
3. threshold 等真实算子的签名、示例检索、示例按行读取、指南页码读取；
4. stdio MCP 协议的 7 工具往返与 stdout 纯净。

用法：
    python scripts/e2e_real_halcon.py [--halcon-root PATH] [--home DIR]

未安装 HALCON 24.11 时以退出码 0 打印 SKIP（不制造假绿：输出里明确写 SKIP）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.discovery import discover  # noqa: E402
from halcon_mcp.knowledge.build import build_index  # noqa: E402
from halcon_mcp.knowledge.query import KnowledgeBase  # noqa: E402


def _report(step: str, ok: bool, detail: str = "") -> bool:
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {step}" + (f" — {detail}" if detail else ""))
    return ok


def probe_resources(halcon_root: Path | None) -> tuple[bool, str]:
    result = discover(explicit_root=halcon_root)
    if not result.ok or result.layout is None:
        return False, "; ".join(result.errors) or "未发现 HALCON 24.11"
    layout = result.layout
    detail = (
        f"version={layout.version} operators={layout.operators_dir} "
        f"examples={layout.examples_dir} guides={len(layout.manual_indexes)}"
    )
    return True, detail


def probe_index(layout, home: Path) -> tuple[bool, str]:
    stats = build_index(layout, home / "data" / "knowledge.db")
    ok = stats.operators > 0 and stats.examples >= 0 and stats.guides >= 0
    detail = stats.summary()
    if stats.failed:
        detail += f" failed={stats.failed[:3]}"
    return ok, detail


def probe_publish(layout, home: Path) -> tuple[bool, str]:
    """M4：版本化发布 + 并发只读读者下再次更新 + 幂等。"""
    from halcon_mcp.knowledge.publish import index_status, resolve_db_path
    from halcon_mcp.knowledge.schema import connect_readonly

    entry = home / "data" / "knowledge.db"
    status = index_status(home / "data")
    if not status.get("pointer_exists") or not status.get("sha256_matches"):
        return False, f"指针缺失或哈希不一致: {status}"
    reader = connect_readonly(entry)
    try:
        before = reader.execute("SELECT count(*) FROM operators").fetchone()[0]
        # 读者持有时重复更新：内容没变应走幂等路径，且不破坏读者。
        second = build_index(layout, entry)
        still = reader.execute("SELECT count(*) FROM operators").fetchone()[0]
    finally:
        reader.close()
    versions = list((home / "data" / "versions").glob("knowledge-*.db"))
    detail = (
        f"db_file={resolve_db_path(entry).name} versions={len(versions)} "
        f"second_update_new_version={second.new_version} "
        f"reader_operators={before}->{still}"
    )
    ok = (
        still == before
        and before > 0
        and len(versions) == 1
        and second.new_version is False
    )
    return ok, detail


def probe_queries(home: Path) -> tuple[bool, str]:
    kb = KnowledgeBase(home / "data" / "knowledge.db")
    checks: list[str] = []
    try:
        op = kb.get_operator("threshold")
        checks.append(f"threshold.signature={op['signature'] if op else None}")
        if not op or "threshold(" not in str(op.get("signature")):
            return False, "threshold 签名缺失: " + "; ".join(checks)
        # 签名里的参数名必须都能在参数表里找到（24.11 的 `state is modified`
        # 写法曾导致整条参数被丢弃，响应自相矛盾）。
        mismatched = _signature_params_missing(kb)
        checks.append(f"signature_params_missing={len(mismatched)}")
        if mismatched:
            return False, f"签名参数未进参数表: {mismatched[:5]}"
        examples, total = kb.examples_for_operator("threshold", limit=3)
        checks.append(f"examples_for_threshold={total}")
        if not examples:
            return False, "没有找到引用 threshold 的官方示例"
        # query + operator 必须同时生效：不匹配的关键词应返回空，而不是重复算子结果。
        both, both_total = kb.examples_matching(
            "shape model", operator="create_shape_model", limit=3
        )
        checks.append(f"examples_both_filters={both_total}")
        if both_total == 0:
            return False, "query+operator 组合检索无结果"
        none_rows, none_total = kb.examples_matching(
            "zzz_no_such_term", operator="threshold", limit=3
        )
        if none_total != 0 or none_rows:
            return False, "query+operator 组合过滤未生效（关键词被忽略）"
        cn_hits, _ = kb.search("阈值", kind="operator", limit=5)
        checks.append(f"cn_query_hits={[hit.id for hit in cn_hits][:5]}")
        if not cn_hits:
            return False, "中文检索无命中"
        # 指南分页：total 必须是真实总量，不能恒等于本页条数。
        rows, guide_total = kb.guides_for_topic("matching", limit=1)
        checks.append(f"guide_total={guide_total} page={len(rows)}")
        if guide_total <= 1 or len(rows) != 1:
            return False, f"指南分页语义可疑: total={guide_total} page={len(rows)}"
        pdf = kb._rows(
            "SELECT id, page FROM guides WHERE format='PDF' AND page IS NOT NULL"
            " AND abs_path IS NOT NULL LIMIT 1"
        )
        checks.append(f"pdf_guide={pdf[0]['id']}@p{pdf[0]['page']}" if pdf else "pdf_guide=none")
        return True, "; ".join(checks)
    finally:
        kb.close()


def _signature_params_missing(kb: KnowledgeBase) -> list[str]:
    """返回「签名里有参数名、参数表里却没有」的算子名。"""
    mismatched: list[str] = []
    for row in kb._rows("SELECT name, signature, image_params, control_params FROM operators"):
        declared = set((row["image_params"] or "").split())
        declared |= set((row["control_params"] or "").split())
        if not declared:
            continue
        indexed = {
            param["name"]
            for param in kb._rows(
                "SELECT name FROM operator_params WHERE operator = ?", (row["name"],)
            )
        }
        if not declared <= indexed:
            mismatched.append(row["name"])
    return mismatched


async def _stdio_roundtrip(home: Path) -> tuple[bool, str]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "halcon_mcp.cli.main", "--home", str(home), "serve"],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        cwd=str(PROJECT_ROOT),
    )
    notes: list[str] = []
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = await session.list_tools()
        names = sorted(tool.name for tool in listed.tools)
        notes.append(f"tools={len(names)}")
        if len(names) != 7:
            return False, f"工具数不是 7: {names}"

        async def call(name: str, args: dict) -> dict:
            result = await session.call_tool(name, args)
            text = "".join(getattr(block, "text", "") for block in result.content)
            return json.loads(text)

        op = await call("get_operator", {"name": "threshold"})
        notes.append(f"op={op.get('status')}:{str(op.get('signature'))[:40]}")
        # 输出上限：最大的算子描述必须被截断，响应不能达到数百 KB。
        big = await call("get_operator", {"name": "get_data_code_2d_results"})
        big_bytes = len(json.dumps(big, ensure_ascii=False).encode("utf-8"))
        notes.append(f"big_op={big_bytes}B:trunc={big.get('description_truncated')}")
        if big_bytes > 50_000 or not big.get("description_truncated"):
            return False, f"get_operator 输出未受控: {big_bytes} bytes"
        # HTML 指南必须按章节读取，不能接受 section_or_page 后返回全文。
        html_guides = await call("get_guide_links", {"topic": "AccessImageData", "limit": 1})
        if not html_guides.get("results"):
            return False, "找不到 HTML 指南"
        html_id = html_guides["results"][0]["guide_id"]
        if html_guides["results"][0]["format"] == "HTML":
            section = await call(
                "read_guide_section", {"guide_id": html_id, "section_or_page": 2}
            )
            notes.append(
                f"html_section={section.get('section')}:{len(section.get('text', ''))}chars"
            )
            if not section.get("section") or section.get("section_count", 0) < 2:
                return False, f"HTML 指南章节选择未生效: {section.get('section')}"
        examples = await call("search_examples", {"operator": "threshold", "limit": 1})
        if not examples.get("results"):
            return False, "search_examples 无结果"
        eid = examples["results"][0]["example_id"]
        readback = await call("read_example", {"example_id": eid, "max_lines": 3})
        notes.append(f"read={eid}:{len(readback.get('lines', []))}lines")
        if not readback.get("lines"):
            return False, "read_example 未返回代码行"
        guides = await call("get_guide_links", {"topic": "calibration", "limit": 1})
        notes.append(
            f"guides={len(guides.get('results', []))}/{guides.get('total')}"
        )
        if not guides.get("has_more") or int(guides.get("total") or 0) <= 1:
            return False, f"get_guide_links 分页语义错误: {guides.get('total')}"
        usage = await call("halcon_usage_guide", {})
        notes.append(f"usage={len(usage.get('content', ''))}chars")
        search = await call("search_knowledge", {"query": "threshold", "limit": 3})
        notes.append(f"search={search.get('total')}")
        return True, "; ".join(notes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--halcon-root", type=Path, default=None)
    parser.add_argument("--home", type=Path, default=None, help="索引输出目录（默认临时目录）")
    parser.add_argument("--keep", action="store_true", help="保留临时索引目录")
    args = parser.parse_args(argv)

    ok, detail = probe_resources(args.halcon_root)
    _report("资源发现", ok, detail)
    if not ok:
        print("SKIP: 本机没有可用的 HALCON 24.11 安装，跳过端到端核对")
        return 0

    result = discover(explicit_root=args.halcon_root)
    assert result.layout is not None
    home = args.home or Path(tempfile.mkdtemp(prefix="halcon-e2e-", dir=PROJECT_ROOT / "tmp"))
    home.mkdir(parents=True, exist_ok=True)
    # 与 `halcon-mcp init` 一致：server 只从 config.toml 取资源根，
    # 少了它 read_example / read_guide_section 会因「根目录之外的路径」被拒绝。
    config_dir = home / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.toml").write_text(
        "[halcon]\n"
        f'root = "{result.layout.root.as_posix()}"\n'
        + (
            f'examples = "{result.layout.examples_dir.as_posix()}"\n'
            if result.layout.examples_dir is not None
            else ""
        ),
        encoding="utf-8",
    )
    try:
        index_ok, index_detail = probe_index(result.layout, home)
        _report("建索引", index_ok, index_detail)
        publish_ok, publish_detail = probe_publish(result.layout, home)
        _report("版本发布与并发更新", publish_ok, publish_detail)
        query_ok, query_detail = probe_queries(home)
        _report("知识查询", query_ok, query_detail)
        stdio_ok, stdio_detail = asyncio.run(_stdio_roundtrip(home))
        _report("stdio 七工具", stdio_ok, stdio_detail)
    finally:
        if not args.keep and args.home is None:
            shutil.rmtree(home, ignore_errors=True)

    all_ok = ok and index_ok and publish_ok and query_ok and stdio_ok
    print("REAL_HALCON_E2E:", "PASS" if all_ok else "FAIL")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
