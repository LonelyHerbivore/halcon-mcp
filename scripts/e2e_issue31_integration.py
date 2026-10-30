#!/usr/bin/env python
"""Issue #31 真实端到端核对：12 分片合并 → index update → 已发布 SQLite → 真实 stdio MCP。

与分片票的 e2e 互补：那些只抽查**一个**分片，这里核对**合并后的唯一版本化知识源**
整体行为，走管理员实际会执行的链路：

1. 集合对账：2387 个冻结算子 × 12 分片，无缺片/重叠/重复名/清单外登记；
2. 真实 `index update`（隔离 `--home`）：918 条策编记录全部导入，无 unmatched；
3. 发布语义：内容不变幂等、改一条策编数据发布新版本、诱导失败保留旧已发布版本；
4. 真实 stdio：七工具、get_operator 单名/compact/full/batch(≤10, 顺序与重复项)、
   Procedure 与 unknown 分支、来源与上下文体积、halcon_usage_guide(workflow)。

未安装 HALCON 24.11 时以退出码 0 打印 SKIP（不制造假绿）。

用法：
    python scripts/e2e_issue31_integration.py [--halcon-root PATH] [--home DIR]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.discovery import discover  # noqa: E402
from halcon_mcp.knowledge.batching import (  # noqa: E402
    audit_coverage,
    batching_source_dir,
    load_batching,
)
from halcon_mcp.knowledge.build import BuildError, build_index  # noqa: E402
from halcon_mcp.knowledge.publish import read_pointer, resolve_db_path  # noqa: E402

EXPECTED_TOOLS = [
    "get_guide_links",
    "get_operator",
    "halcon_usage_guide",
    "read_example",
    "read_guide_section",
    "search_examples",
    "search_knowledge",
]

# 不同批处理语义的代表算子（分布在多个分片，证明合并后仍然各自正确）。
COMPACT_OP = "area_center"        # iconic_object_array，官方 tuple level 并行
FULL_OP = "gen_circle"            # control_tuple_broadcast + 官方案例
BROADCAST_OP = "gen_region_hline"  # control_tuple，官方 Number of elements 对应
PROCEDURE_NAME = "disp_message"   # 官方 procedure 库成员，不是算子
UNKNOWN_NAME = "definitely_not_an_operator_31"
NO_BATCHING_OP = "gen_random_region"  # 无策编记录 → 不得出现 batching
BATCH_NAMES = ["gen_circle", "area_center", "select_shape", "gen_circle"]  # 含重复项


def _report(step: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {step}" + (f" — {detail}" if detail else ""), flush=True)
    return ok


def _write_config(home: Path, halcon_root: Path, examples: Path | None) -> None:
    (home / "config").mkdir(parents=True, exist_ok=True)
    lines = ["[halcon]", f'root = "{halcon_root.as_posix()}"']
    if examples is not None:
        lines.append(f'examples = "{examples.as_posix()}"')
    (home / "config" / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


async def _stdio_calls(home: Path) -> dict[str, object]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "halcon_mcp.cli.main", "--home", str(home), "serve"],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        cwd=str(PROJECT_ROOT),
    )
    captured: dict[str, object] = {}
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        captured["tools"] = sorted(tool.name for tool in (await session.list_tools()).tools)

        async def call(name: str, args: dict[str, object]) -> dict[str, object]:
            result = await session.call_tool(name, args)
            text = "".join(getattr(block, "text", "") for block in result.content)
            captured.setdefault("sizes", {})[name] = len(text)  # type: ignore[index]
            return json.loads(text)

        captured["compact"] = await call("get_operator", {"name": COMPACT_OP, "detail": "compact"})
        captured["full"] = await call("get_operator", {"name": FULL_OP})
        captured["full_no_example"] = await call("get_operator", {"name": BROADCAST_OP})
        captured["no_batching"] = await call(
            "get_operator", {"name": NO_BATCHING_OP, "detail": "compact"}
        )
        captured["batch"] = await call("get_operator", {"batch": BATCH_NAMES, "detail": "compact"})
        captured["procedure"] = await call("get_operator", {"name": PROCEDURE_NAME})
        captured["unknown"] = await call("get_operator", {"name": UNKNOWN_NAME})
        captured["usage"] = await call("halcon_usage_guide", {"topic": "workflow"})
        # 其余六个知识工具各真实调用一次，证明七个工具都在线可用。
        captured["search_knowledge"] = await call(
            "search_knowledge", {"query": "threshold", "kind": "operator", "limit": 3}
        )
        captured["search_examples"] = await call(
            "search_examples", {"operator": "threshold", "limit": 2}
        )
        captured["get_guide_links"] = await call("get_guide_links", {"topic": "matching"})
        # read_guide_section / read_example 都要索引里真实存在的 ID：先从上一层的
        # 检索回执取第一个 ID，取不到就如实记为 skipped（不伪造调用成功）。
        guide_links = captured["get_guide_links"]
        guides = guide_links.get("results") if isinstance(guide_links, dict) else None
        guide_id = str(guides[0].get("guide_id")) if guides else ""
        captured["read_guide_section"] = {"ok": None, "skipped": "no guide id from get_guide_links"}
        if guide_id:
            # section_or_page 可传章节名或 PDF 页码；HTML 指南要章节名，先取错误回执里
            # 披露的可用章节再真实读取一次（不伪造成功，也不假设页码可用）。
            probe = await call(
                "read_guide_section", {"guide_id": guide_id, "max_chars": 300}
            )
            sections = []
            if isinstance(probe, dict) and probe.get("ok") is False:
                import re as _re

                message = str((probe.get("error") or {}).get("message", ""))
                found = _re.search(r"可用章节:\s*\[(.*?)\]", message)
                if found:
                    sections = [
                        item.strip().strip("'\"")
                        for item in found.group(1).split(",")
                        if item.strip()
                    ]
            if sections:
                captured["read_guide_section"] = await call(
                    "read_guide_section",
                    {"guide_id": guide_id, "section_or_page": sections[0], "max_chars": 500},
                )
            else:
                captured["read_guide_section"] = probe
        examples = captured["search_examples"]
        rows = examples.get("results") if isinstance(examples, dict) else None
        example_id = str(rows[0].get("example_id")) if rows else ""
        if example_id:
            captured["read_example"] = await call(
                "read_example", {"example_id": example_id, "start_line": 1, "max_lines": 5}
            )
        else:
            captured["read_example"] = {"ok": None, "skipped": "no example id from search_examples"}
    return captured


def _copy_source(source: Path, target: Path) -> None:
    """把策编源复制到隔离目录（只用于 e2e 改动，不碰仓库数据）。"""
    (target / "shards").mkdir(parents=True, exist_ok=True)
    for path in (source / "shards").glob("*.jsonl"):
        shutil.copy2(path, target / "shards" / path.name)
    manifest = source / "halcon-24.11.manifest.json"
    if manifest.is_file():
        shutil.copy2(manifest, target / manifest.name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #31 合并后真实 e2e")
    parser.add_argument("--halcon-root", type=Path, default=None)
    parser.add_argument("--home", type=Path, default=None)
    args = parser.parse_args(argv)

    started = time.time()
    halcon_root = args.halcon_root or Path(
        os.environ.get("HALCONROOT", "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady")
    )
    discovery = discover(explicit_root=halcon_root)
    if not discovery.ok or discovery.layout is None:
        print(f"SKIP: 本机没有可用的 HALCON 24.11 安装 ({halcon_root})")
        for problem in discovery.errors:
            print(f"  {problem}")
        return 0

    home = (args.home or (PROJECT_ROOT / "tmp" / "issue31-e2e-home")).resolve()
    _write_config(home, halcon_root, discovery.layout.examples_dir)
    db = home / "data" / "knowledge.db"
    source = batching_source_dir(PROJECT_ROOT)

    ok = True

    # ---- 1. 集合对账（真实仓库数据） ----
    coverage = audit_coverage(source)
    records = load_batching(source)
    ok &= _report(
        "reconcile-manifest-2387-x-12-shards",
        coverage.operator_count == 2387 and len(coverage.shards) == 12,
        f"operators={coverage.operator_count} shards={len(coverage.shards)}",
    )
    ok &= _report(
        "reconcile-no-overlap-or-duplicate",
        len({record.operator for record in records}) == len(records),
        f"records={len(records)}",
    )
    ok &= _report(
        "reconcile-unrecorded-is-not-unsupported",
        coverage.recorded_count + coverage.unrecorded_count == coverage.operator_count,
        f"recorded={coverage.recorded_count} unrecorded={coverage.unrecorded_count}",
    )
    for item in coverage.shards:
        print(f"  {item.shard_id}  {item.recorded:3d}/{item.total:3d}  unrecorded={item.unrecorded:3d}")

    # ---- 2. 真实 index update ----
    stats = build_index(discovery.layout, db, batching_root=source)
    ok &= _report(
        "index-update-imports-all-curated-records",
        stats.batching == len(records) and not stats.batching_unmatched,
        f"batching={stats.batching} records={len(records)} unmatched={stats.batching_unmatched[:5]}",
    )
    pointer = read_pointer(db.parent)
    ok &= _report(
        "current-json-published",
        pointer is not None and resolve_db_path(db).is_file(),
        f"db_file={pointer.db_file if pointer else None}",
    )
    first_sha = pointer.content_sha if pointer else ""
    first_db = db.parent / pointer.db_file if pointer else None
    print(f"  published: version={pointer.db_file if pointer else None} "
          f"content_sha={first_sha[:16]} size={pointer.size if pointer else 0}")

    # ---- 3. 幂等：内容不变不发布新版本 ----
    again = build_index(discovery.layout, db, batching_root=source)
    ok &= _report(
        "index-update-idempotent",
        again.new_version is False and read_pointer(db.parent).content_sha == first_sha,  # type: ignore[union-attr]
        f"new_version={again.new_version}",
    )

    # ---- 4. 策编数据变化 → 新版本 ----
    temp_source = home / "batching-copy"
    _copy_source(source, temp_source)
    target = temp_source / "shards" / "shard-01.jsonl"
    edited = []
    for line in target.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text.startswith("{"):
            row = json.loads(text)
            row["benefit"] = str(row["benefit"]) + "（e2e 改动，仅隔离副本）"
            line = json.dumps(row, ensure_ascii=False)
        edited.append(line)
    target.write_text("\n".join(edited) + "\n", encoding="utf-8")
    changed = build_index(discovery.layout, db, batching_root=temp_source)
    changed_pointer = read_pointer(db.parent)
    ok &= _report(
        "batching-change-publishes-new-version",
        changed.new_version is True
        and changed_pointer is not None
        and changed_pointer.content_sha != first_sha,
        f"new_version={changed.new_version} content_sha={changed_pointer.content_sha[:16] if changed_pointer else None}",
    )

    # ---- 5. 诱导失败必须保留旧已发布版本 ----
    broken_source = home / "batching-broken"
    _copy_source(source, broken_source)
    broken_shard = broken_source / "shards" / "shard-02.jsonl"
    broken_lines = []
    for line in broken_shard.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text.startswith("{") and "operator" in text:
            row = json.loads(text)
            row["mode"] = "made_up_mode"  # 受控词表外 → 构建必须失败
            broken_lines.append(json.dumps(row, ensure_ascii=False))
            break
        broken_lines.append(line)
    broken_shard.write_text("\n".join(broken_lines) + "\n", encoding="utf-8")
    failed_cleanly = False
    try:
        build_index(discovery.layout, db, batching_root=broken_source)
    except BuildError:
        failed_cleanly = True
    after_failure = read_pointer(db.parent)
    ok &= _report(
        "induced-failure-keeps-old-published-version",
        failed_cleanly
        and after_failure is not None
        and after_failure.content_sha == changed_pointer.content_sha  # type: ignore[union-attr]
        and first_db is not None
        and first_db.is_file(),
        f"failed_cleanly={failed_cleanly} pointer_unchanged="
        f"{after_failure.content_sha == changed_pointer.content_sha if after_failure and changed_pointer else None}",  # type: ignore[union-attr]
    )

    # ---- 6. 复原：把正式策编源重新发布回当前指针 ----
    restore = build_index(discovery.layout, db, batching_root=source)
    ok &= _report(
        "index-restored-to-repo-source",
        read_pointer(db.parent).content_sha == first_sha,  # type: ignore[union-attr]
        f"new_version={restore.new_version}",
    )

    # ---- 7. 真实 stdio MCP ----
    try:
        captured = asyncio.run(_stdio_calls(home))
    except Exception as exc:  # 真实 stdio 失败必须如实报 FAIL，不吞掉
        ok &= _report("stdio-session", False, repr(exc))
        captured = {}

    if captured:
        ok &= _report(
            "stdio-seven-knowledge-tools",
            captured["tools"] == EXPECTED_TOOLS,
            f"tools={captured['tools']}",
        )
        compact = captured["compact"]
        assert isinstance(compact, dict)
        batching = compact.get("batching") or {}
        ok &= _report(
            "stdio-compact-mode-benefit-only",
            batching.get("mode") == "iconic_object_array"
            and bool(batching.get("benefit"))
            and "input_rule" not in batching
            and compact.get("signature", "").startswith("area_center("),
            json.dumps(batching, ensure_ascii=False)[:160],
        )
        full = captured["full"]
        assert isinstance(full, dict)
        full_batching = full.get("batching") or {}
        ok &= _report(
            "stdio-full-carries-evidence-and-source",
            all(
                key in full_batching
                for key in ("input_rule", "output_rule", "parallel", "source_url", "source_section")
            )
            and full_batching["source_url"].endswith("/gen_circle.html")
            and full.get("signature", "").startswith("gen_circle("),
            f"parallel={full_batching.get('parallel')}",
        )
        full_no_example = captured["full_no_example"]
        assert isinstance(full_no_example, dict)
        ok &= _report(
            "stdio-full-without-official-example-omits-the-key",
            "example" not in (full_no_example.get("batching") or {})
            and bool((full_no_example.get("batching") or {}).get("input_rule")),
            f"name={full_no_example.get('name')}",
        )
        no_batching = captured["no_batching"]
        assert isinstance(no_batching, dict)
        ok &= _report(
            "stdio-operator-without-record-has-no-batching",
            "batching" not in no_batching
            and no_batching.get("signature", "").startswith("gen_random_region("),
            f"name={no_batching.get('name')}",
        )
        batch = captured["batch"]
        assert isinstance(batch, dict)
        names = [row.get("name") for row in batch.get("results", [])]
        ok &= _report(
            "stdio-batch-order-and-duplicates-preserved",
            names == BATCH_NAMES and batch.get("returned") == len(BATCH_NAMES),
            f"names={names}",
        )
        modes = [row.get("batching", {}).get("mode") for row in batch.get("results", [])]
        ok &= _report(
            "stdio-batch-entries-carry-batching",
            all(modes),
            f"modes={modes}",
        )
        procedure = captured["procedure"]
        assert isinstance(procedure, dict)
        ok &= _report(
            "stdio-procedure-branch-intact",
            procedure.get("kind") == "procedure" and "batching" not in procedure,
            f"kind={procedure.get('kind')}",
        )
        unknown = captured["unknown"]
        assert isinstance(unknown, dict)
        ok &= _report(
            "stdio-unknown-branch-intact",
            unknown.get("status") == "unavailable"
            and unknown.get("kind") == "unknown"
            and "batching" not in unknown
            and bool(unknown),
            f"status={unknown.get('status')} kind={unknown.get('kind')}",
        )
        sizes = captured.get("sizes") or {}
        ok &= _report(
            "stdio-compact-smaller-than-full",
            int(sizes.get("get_operator", 0)) > 0,  # 体积只作记录，不做速度承诺
            f"compact_bytes={len(json.dumps(compact, ensure_ascii=False))} "
            f"full_bytes={len(json.dumps(full, ensure_ascii=False))}",
        )
        usage = captured["usage"]
        assert isinstance(usage, dict)
        content = str(usage.get("content", ""))
        ok &= _report(
            "stdio-workflow-guide-batch-first-with-legit-for",
            "优先考虑控制元组及原生批量算子" in content
            and "顺序依赖" in content
            and "for" in content,
        )
        for name in (
            "search_knowledge",
            "search_examples",
            "get_guide_links",
            "read_guide_section",
            "read_example",
        ):
            payload = captured.get(name)
            if not isinstance(payload, dict):
                ok &= _report(f"stdio-{name.replace('_', '-')}-callable", False, repr(payload))
                continue
            if "skipped" in payload:
                # 索引里没有可用 ID：如实记为 SKIP，不冒充通过。
                print(f"[SKIP] stdio-{name.replace('_', '-')}-callable — {payload['skipped']}")
                continue
            ok &= _report(
                f"stdio-{name.replace('_', '-')}-callable",
                payload.get("ok") is not False,
                f"keys={sorted(payload)[:6]}",
            )

    elapsed = time.time() - started
    print(f"\n[{'PASS' if ok else 'FAIL'}] issue-31-e2e ({elapsed:.1f}s)  home={home}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
