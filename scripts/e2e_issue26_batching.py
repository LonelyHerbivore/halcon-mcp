#!/usr/bin/env python
"""Issue #26 真实端到端核对：shard-08 策编记录 → index update → SQLite → 真实 stdio get_operator。

只抽查本片代表性算子，走 #18 建立的同一条链路（真实 HALCON 24.11 安装 +
仓库 knowledge/batching + 真实 stdio 子进程），不新增产品代码路径。

未安装 HALCON 24.11 时以退出码 0 打印 SKIP（不制造假绿）。

用法：
    python scripts/e2e_issue26_batching.py [--halcon-root PATH] [--home DIR]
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

WITH_EXAMPLE = "mean_image"
ORDER_RULE = "min_image"
BROADCAST = "projection_pl"
CONTROL_TUPLE = "pose_to_quat"
NO_BATCHING = "measure_pos"
REPRESENTATIVE = (WITH_EXAMPLE, ORDER_RULE, BROADCAST)
SHARD_ID = "shard-08"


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

    # 子进程必须导入**本 worktree** 的源码：若运行它的 venv 是以别处 src 做 editable
    # 安装，会加载到旧 schema，stdio 侧就会拒绝打开本次新库。PYTHONPATH 优先于
    # site-packages 的 .pth，因此这里显式指向本仓库 src。
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "halcon_mcp.cli.main", "--home", str(home), "serve"],
        env={
            **os.environ,
            "PYTHONIOENCODING": "utf-8",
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

        captured["compact"] = await call("get_operator", {"name": WITH_EXAMPLE, "detail": "compact"})
        captured["full_order"] = await call("get_operator", {"name": ORDER_RULE})
        captured["full_broadcast"] = await call("get_operator", {"name": BROADCAST})
        captured["full_control"] = await call("get_operator", {"name": CONTROL_TUPLE})
        captured["no_batching"] = await call("get_operator", {"name": NO_BATCHING, "detail": "compact"})
        captured["batch"] = await call(
            "get_operator", {"batch": list(REPRESENTATIVE), "detail": "compact"}
        )
    return captured


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #26 shard-08 真实 e2e")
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

    home = args.home or (PROJECT_ROOT / "tmp" / "issue26-e2e-home")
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
    ok &= _report("shard-08-records-load", bool(shard_ops), f"records={len(shard_ops)}")
    ok &= _report(
        "shard-08-representatives-present",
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
            and batching.get("example", "").startswith("mean_image(")
            and compact.get("signature", "").startswith("mean_image("),
            json.dumps(batching, ensure_ascii=False),
        )
        full_order = captured["full_order"]
        assert isinstance(full_order, dict)
        order_batching = full_order.get("batching") or {}
        ok &= _report(
            "stdio-full-official-pairwise-order",
            all(
                key in order_batching
                for key in ("input_rule", "output_rule", "parallel", "source_url", "source_section")
            )
            and "every i-th image from Image1 is compared to the i-th image from Image2"
            in order_batching.get("output_rule", "")
            and order_batching.get("parallel") == "tuple_level",
            json.dumps(order_batching, ensure_ascii=False),
        )
        full_broadcast = captured["full_broadcast"]
        assert isinstance(full_broadcast, dict)
        broadcast_batching = full_broadcast.get("batching") or {}
        ok &= _report(
            "stdio-full-broadcast-evidence",
            broadcast_batching.get("mode") == "control_tuple_broadcast"
            and "parameter broadcasting" in broadcast_batching.get("input_rule", "")
            and broadcast_batching.get("parallel") == "internal_data_level"
            and broadcast_batching.get("source_url", "").endswith("projection_pl.html"),
            json.dumps(broadcast_batching, ensure_ascii=False),
        )
        full_control = captured["full_control"]
        assert isinstance(full_control, dict)
        control_batching = full_control.get("batching") or {}
        ok &= _report(
            "stdio-full-control-tuple-batch",
            control_batching.get("mode") == "control_tuple"
            and "a quaternion is returned for each of them" in control_batching.get("output_rule", "")
            # 该页没有 HDevelop 案例，full 必须整条省略 example 与 example_source。
            and "example" not in control_batching
            and "example_source" not in control_batching,
            json.dumps(control_batching, ensure_ascii=False),
        )
        no_batching = captured["no_batching"]
        assert isinstance(no_batching, dict)
        ok &= _report(
            "stdio-no-record-keeps-signature",
            "batching" not in no_batching
            and no_batching.get("signature", "").startswith("measure_pos("),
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
    print(f"\n[{'PASS' if ok else 'FAIL'}] issue-26-e2e ({elapsed:.1f}s)  home={home}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
