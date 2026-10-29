#!/usr/bin/env python
"""Issue #29 真实端到端核对：shard-11 策编记录 → index update → SQLite → 真实 stdio get_operator。

只抽查本片代表性算子，走 #18 建立的同一条链路（真实 HALCON 24.11 安装 +
仓库 knowledge/batching + 真实 stdio 子进程），不新增产品代码路径。

未安装 HALCON 24.11 时以退出码 0 打印 SKIP（不制造假绿）。

用法：
    python scripts/e2e_issue29_batching.py [--halcon-root PATH] [--home DIR]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.discovery import discover  # noqa: E402
from halcon_mcp.knowledge.batching import batching_source_dir, load_batching  # noqa: E402
from halcon_mcp.knowledge.build import build_index  # noqa: E402
from halcon_mcp.knowledge.publish import read_pointer, resolve_db_path  # noqa: E402

WITH_EXAMPLE = "smallest_circle"
WITHOUT_EXAMPLE = "tuple_add"
BROADCAST = "test_region_points"
TUPLE_CARDINALITY = "skeleton"
ICONIC_ARRAY = "sub_image"
NO_BATCHING = "solve_matrix"
REPRESENTATIVE = (WITH_EXAMPLE, BROADCAST, ICONIC_ARRAY)
SHARD_ID = "shard-11"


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
    )
    captured: dict[str, object] = {}
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()

        async def call(tool: str, args: dict[str, object]) -> dict[str, object]:
            result = await session.call_tool(tool, args)
            content = getattr(result, "content", None) or []
            for item in content:
                text = getattr(item, "text", None)
                if text:
                    return json.loads(text)
            return {}

        captured["tools"] = sorted(tool.name for tool in (await session.list_tools()).tools)
        captured["compact"] = await call("get_operator", {"name": WITH_EXAMPLE, "detail": "compact"})
        captured["full"] = await call("get_operator", {"name": BROADCAST})
        captured["full_no_example"] = await call("get_operator", {"name": WITHOUT_EXAMPLE})
        captured["iconic"] = await call("get_operator", {"name": ICONIC_ARRAY})
        captured["cardinality"] = await call("get_operator", {"name": TUPLE_CARDINALITY})
        captured["no_batching"] = await call("get_operator", {"name": NO_BATCHING, "detail": "compact"})
        captured["batch"] = await call(
            "get_operator", {"batch": list(REPRESENTATIVE), "detail": "compact"}
        )
    return captured


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #29 shard-11 真实 e2e")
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
        return 0

    home = args.home or (PROJECT_ROOT / "tmp" / "issue29-e2e-home")
    home = home.resolve()
    _write_config(home, halcon_root, discovery.layout.examples_dir)
    db = home / "data" / "knowledge.db"
    source = batching_source_dir(PROJECT_ROOT)

    ok = True
    shard_path = source / "shards" / f"{SHARD_ID}.jsonl"
    shard_ops = [
        json.loads(line)["operator"]
        for line in shard_path.read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("{")
    ]
    ok &= _report("shard-11-records-load", bool(shard_ops), f"records={len(shard_ops)}")
    ok &= _report(
        "shard-11-representatives-present",
        set(REPRESENTATIVE) <= set(shard_ops),
        f"representatives={list(REPRESENTATIVE)}",
    )

    all_records = load_batching(source)
    stats = build_index(discovery.layout, db, batching_root=source)
    ok &= _report(
        "index-imports-batching",
        stats.batching == len(all_records) and not stats.batching_unmatched,
        f"batching={stats.batching} records={len(all_records)} "
        f"unmatched={stats.batching_unmatched} operators={stats.operators}",
    )
    pointer = read_pointer(db.parent)
    ok &= _report(
        "current-published",
        pointer is not None and resolve_db_path(db).is_file(),
        f"db={pointer.db_file if pointer else None}",
    )

    again = build_index(discovery.layout, db, batching_root=source)
    ok &= _report("index-idempotent", again.new_version is False, f"new_version={again.new_version}")

    try:
        captured = asyncio.run(_stdio_calls(home))
    except Exception as exc:  # 真实 stdio 失败必须如实报 FAIL
        ok &= _report("stdio-session", False, repr(exc))
        captured = {}

    if captured:
        ok &= _report(
            "stdio-seven-tools-preserved",
            captured["tools"]
            == [
                "get_guide_links",
                "get_operator",
                "halcon_usage_guide",
                "read_example",
                "read_guide_section",
                "search_examples",
                "search_knowledge",
            ],
            f"tools={len(captured['tools'])}",
        )
        compact = captured["compact"]
        assert isinstance(compact, dict)
        batching = compact.get("batching") or {}
        ok &= _report(
            "stdio-compact-with-example",
            batching.get("mode") == "iconic_object_array"
            and batching.get("example", "").startswith("smallest_circle(")
            and compact.get("signature", "").startswith("smallest_circle("),
            json.dumps(batching, ensure_ascii=False),
        )
        full = captured["full"]
        assert isinstance(full, dict)
        full_batching = full.get("batching") or {}
        ok &= _report(
            "stdio-full-broadcast-evidence",
            all(
                key in full_batching
                for key in ("input_rule", "output_rule", "parallel", "source_url", "source_section")
            )
            and full_batching.get("mode") == "control_tuple_broadcast"
            and "broadcasting" in full_batching.get("input_rule", "").lower(),
            json.dumps(full_batching, ensure_ascii=False),
        )
        full_no_example = captured["full_no_example"]
        assert isinstance(full_no_example, dict)
        no_example_batching = full_no_example.get("batching") or {}
        ok &= _report(
            "stdio-full-omits-absent-example",
            bool(no_example_batching)
            and all(
                key in no_example_batching
                for key in ("input_rule", "output_rule", "source_url", "source_section")
            )
            and "example" not in no_example_batching
            and "example_source" not in no_example_batching,
            json.dumps(no_example_batching, ensure_ascii=False),
        )
        iconic = captured["iconic"]
        assert isinstance(iconic, dict)
        iconic_batching = iconic.get("batching") or {}
        ok &= _report(
            "stdio-iconic-array-and-tuple-parallel",
            iconic_batching.get("mode") == "iconic_object_array"
            and iconic_batching.get("parallel") == "tuple_level"
            and "one call" in iconic_batching.get("input_rule", ""),
            json.dumps(iconic_batching, ensure_ascii=False),
        )
        cardinality = captured["cardinality"]
        assert isinstance(cardinality, dict)
        cardinality_batching = cardinality.get("batching") or {}
        ok &= _report(
            "stdio-tuple-cardinality-relation",
            "Skeleton == Region" in cardinality_batching.get("output_rule", ""),
            json.dumps(cardinality_batching, ensure_ascii=False),
        )
        no_batching = captured["no_batching"]
        assert isinstance(no_batching, dict)
        ok &= _report(
            "stdio-no-record-keeps-signature",
            "batching" not in no_batching
            and no_batching.get("signature", "").startswith("solve_matrix("),
            no_batching.get("signature", ""),
        )
        batch = captured["batch"]
        assert isinstance(batch, dict)
        modes = [row.get("batching", {}).get("mode") for row in batch.get("results", [])]
        ok &= _report(
            "stdio-batch-order-preserved",
            batch.get("returned") == len(REPRESENTATIVE) and all(modes),
            f"modes={modes}",
        )

    elapsed = time.time() - started
    print(f"\n[{'PASS' if ok else 'FAIL'}] issue-29-e2e ({elapsed:.1f}s)  home={home}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
