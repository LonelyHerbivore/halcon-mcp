#!/usr/bin/env python
"""Issue #18 真实端到端核对：JSONL → index update → SQLite → 真实 stdio get_operator。

与 tests/ 下的合成树测试互补：这里读**本机真实 HALCON 24.11 安装**与仓库里的
策编 `knowledge/batching`，走一遍管理员实际会执行的链路：

1. 真实 `discover` + `build_index`（含策编 JSONL 导入）；
2. 真实 `current.json` 指针发布与 `index verify` 语义（integrity / 计数）；
3. **真实 stdio 子进程** MCP 会话：`get_operator(detail=compact|full)` 与
   `halcon_usage_guide(topic="workflow")` 的线上回执；
4. 幂等：再跑一次 `index update` 不新增版本；改一条策编记录后必须新增版本。

未安装 HALCON 24.11 时以退出码 0 打印 SKIP（不制造假绿）。

用法：
    python scripts/e2e_issue18_batching.py [--halcon-root PATH] [--home DIR]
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

REPRESENTATIVE = ("gen_circle", "area_center", "select_shape", "connection")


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
        init = await session.initialize()
        captured["server"] = init.server_info.name
        captured["tools"] = sorted(tool.name for tool in (await session.list_tools()).tools)

        async def call(name: str, args: dict[str, object]) -> dict[str, object]:
            result = await session.call_tool(name, args)
            return json.loads("".join(getattr(block, "text", "") for block in result.content))

        captured["compact"] = await call(
            "get_operator", {"name": "gen_circle", "detail": "compact"}
        )
        captured["full"] = await call("get_operator", {"name": "gen_circle"})
        captured["batch"] = await call(
            "get_operator", {"batch": list(REPRESENTATIVE), "detail": "compact"}
        )
        # 负例：本分片内确实没有官方批量依据的算子（gen_random_region 的官方页面
        # 既无 Parameter Broadcasting，也没有任何 (-array) 参数）。不能用
        # gen_rectangle2 —— 它属于 shard-05 且官方明确支持参数广播（Issue #23）。
        captured["no_batching"] = await call(
            "get_operator", {"name": "gen_random_region", "detail": "compact"}
        )
        captured["usage"] = await call("halcon_usage_guide", {"topic": "workflow"})
    return captured


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #18 真实 e2e")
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

    home = args.home or (PROJECT_ROOT / "tmp" / "issue18-e2e-home")
    home = home.resolve()
    examples = discovery.layout.examples_dir
    _write_config(home, halcon_root, examples)
    db = home / "data" / "knowledge.db"
    source = batching_source_dir(PROJECT_ROOT)

    ok = True
    records = load_batching(source)
    ok &= _report("curated-source-loads", bool(records), f"records={len(records)}")

    stats = build_index(discovery.layout, db, batching_root=source)
    ok &= _report(
        "index-update-imports-batching",
        stats.batching >= len(REPRESENTATIVE),
        f"batching={stats.batching} unmatched={len(stats.batching_unmatched)} operators={stats.operators}",
    )
    pointer = read_pointer(db.parent)
    ok &= _report(
        "current-json-published",
        pointer is not None and resolve_db_path(db).is_file(),
        f"db_file={pointer.db_file if pointer else None} sha256={pointer.sha256[:12] if pointer else None}",
    )
    first_sha = pointer.content_sha if pointer else ""

    # 幂等：内容未变再跑一次不新增版本。
    again = build_index(discovery.layout, db, batching_root=source)
    ok &= _report("index-update-idempotent", again.new_version is False, f"new_version={again.new_version}")

    # 策编内容变化必须触发新版本（真实改写临时源副本，不碰仓库数据）。
    temp_source = home / "batching-copy"
    temp_source.mkdir(parents=True, exist_ok=True)
    (temp_source / "shards").mkdir(exist_ok=True)
    for path in (source / "shards").glob("*.jsonl"):
        (temp_source / "shards" / path.name).write_text(
            path.read_text(encoding="utf-8"), encoding="utf-8"
        )
    manifest = source / "halcon-24.11.manifest.json"
    if manifest.is_file():
        (temp_source / manifest.name).write_text(
            manifest.read_text(encoding="utf-8"), encoding="utf-8"
        )
    target = temp_source / "shards" / "shard-01.jsonl"
    lines = target.read_text(encoding="utf-8").splitlines()
    edited = []
    for line in lines:
        if line.startswith("{"):
            row = json.loads(line)
            row["benefit"] = str(row["benefit"]) + "（e2e 改动，仅临时副本）"
            line = json.dumps(row, ensure_ascii=False)
        edited.append(line)
    target.write_text("\n".join(edited) + "\n", encoding="utf-8")
    changed = build_index(discovery.layout, db, batching_root=temp_source)
    new_pointer = read_pointer(db.parent)
    ok &= _report(
        "batching-change-publishes-new-version",
        changed.new_version is True and new_pointer is not None and new_pointer.content_sha != first_sha,
        f"new_version={changed.new_version}",
    )
    # 复原：把正式策编源重新发布回当前指针，避免把 e2e 改动留在本地索引里。
    restore = build_index(discovery.layout, db, batching_root=source)
    ok &= _report("index-restored-to-repo-source", restore.new_version is True)

    try:
        captured = asyncio.run(_stdio_calls(home))
    except Exception as exc:  # 真实 stdio 失败必须如实报 FAIL，不吞掉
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
            "stdio-compact-batching",
            batching.get("mode") == "control_tuple_broadcast"
            and "example" in batching
            and compact.get("signature", "").startswith("gen_circle("),
            json.dumps(batching, ensure_ascii=False),
        )
        full = captured["full"]
        assert isinstance(full, dict)
        full_batching = full.get("batching") or {}
        ok &= _report(
            "stdio-full-batching-evidence",
            all(
                key in full_batching
                for key in ("input_rule", "output_rule", "parallel", "source_url", "source_section")
            ),
            json.dumps(
                {key: full_batching.get(key) for key in ("parallel", "source_url")},
                ensure_ascii=False,
            ),
        )
        batch = captured["batch"]
        assert isinstance(batch, dict)
        modes = [row.get("batching", {}).get("mode") for row in batch.get("results", [])]
        ok &= _report(
            "stdio-batch-carries-batching-in-request-order",
            batch.get("returned") == len(REPRESENTATIVE) and all(modes),
            f"modes={modes}",
        )
        no_batching = captured["no_batching"]
        assert isinstance(no_batching, dict)
        ok &= _report(
            "stdio-no-curated-entry-omits-batching",
            "batching" not in no_batching and no_batching.get("signature", "").startswith("gen_"),
            f"name={no_batching.get('name')}",
        )
        usage = captured["usage"]
        assert isinstance(usage, dict)
        ok &= _report(
            "stdio-workflow-guide-batch-first-sentence",
            "优先考虑控制元组及原生批量算子" in str(usage.get("content", "")),
        )

    elapsed = time.time() - started
    print(f"\n[{'PASS' if ok else 'FAIL'}] issue-18-e2e ({elapsed:.1f}s)  home={home}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
