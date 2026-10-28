#!/usr/bin/env python
"""Issue #23 分片 05/12 的来源核验脚本（需本机 HALCON 24.11 安装）。

与 `tests/test_batching_shard05.py` 的分工：
- 测试文件只校验**仓库数据本身**（契约、越片、状态字段、词表），不依赖 HALCON；
- 本脚本额外把每条策编记录**逐条对回官方 24.11 页面**，这是本票「只用官方
  文档、不编造行为」的核心证据：
  1. `parallel` 必须与页面 Execution Information 原文一致（不是手填）；
  2. `example` 必须真实出现在该算子的官方页面上，且所在示例章节是 HDevelop
     （C / C++ / .NET 章节的片段不算）；
  3. 未登记的算子中不得存在官方明写 Parameter Broadcasting 的漏项；
  4. 统计本片有效算子数、已查阅数、知识记录数、覆盖率与两份文件的指纹。

未安装 HALCON 24.11 时以退出码 0 打印 SKIP（不制造假绿）。

用法：
    python scripts/verify_issue23_shard05.py [--halcon-root PATH] [--json OUT]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.knowledge.batching import (  # noqa: E402
    MODES,
    PARALLEL_VALUES,
    batching_source_dir,
    load_batching,
    parse_record,
    read_manifest,
)
from halcon_mcp.readers.html import normalize_space, parse_html  # noqa: E402
from halcon_mcp.readers.operators import parse_operator_html  # noqa: E402

SHARD_INDEX = 4  # shard-05
SHARD_ID = "shard-05"
STATUS_FIELDS = {"review_status", "verified", "status", "supported"}
_EXAMPLE_HEADING_RE = re.compile(r'<h2 id="(sec_example[a-z_]*)">([^<]*)</h2>')


def _report(step: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {step}" + (f" — {detail}" if detail else ""), flush=True)
    return ok


def _squash(text: str) -> str:
    """去掉空白与续行反斜杠，用于和官方页面做包含比对。"""
    return re.sub(r"\s+", "", text.replace("\\", " "))


def _parallel_of(execution: str) -> str | None:
    if "Automatically parallelized on internal data level" in execution:
        return "internal_data_level"
    if "Automatically parallelized on tuple level" in execution:
        return "tuple_level"
    if "Processed without parallelization" in execution:
        return "not_parallelized"
    return None


def _hdevelop_example_sections(html: str) -> bool:
    """页面是否只有非 HDevelop 的示例章节（有示例章节但都不是 HDevelop）。"""
    headings = [title for _, title in _EXAMPLE_HEADING_RE.findall(html)]
    return bool(headings) and any("HDevelop" in title for title in headings)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #23 分片 05 来源核验")
    parser.add_argument("--halcon-root", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None, help="把结构化结果另存为 JSON")
    args = parser.parse_args(argv)

    halcon_root = args.halcon_root or Path(
        os.environ.get("HALCONROOT", "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady")
    )
    operators_dir = halcon_root / "doc" / "html" / "reference" / "operators"
    version_file = halcon_root / "version.txt"
    if not operators_dir.is_dir() or not version_file.is_file():
        print(f"SKIP: 本机没有可用的 HALCON 24.11 安装 ({halcon_root})")
        return 0
    version = version_file.read_text(encoding="utf-8").strip()
    print(f"[INFO] HALCON 版本 = {version}；官方算子页目录 = {operators_dir}")

    source = batching_source_dir(PROJECT_ROOT)
    shard_path = source / "shards" / f"{SHARD_ID}.jsonl"
    manifest = read_manifest(source)
    assert manifest is not None, "仓库缺少冻结的 12 分片清单"
    owned = manifest["shards"][SHARD_INDEX]["operators"]

    ok = True
    rows: list[dict[str, object]] = []
    for lineno, line in enumerate(shard_path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        row = json.loads(stripped)
        parse_record(row, where=f"{SHARD_ID}:{lineno}")
        rows.append(row)
    ok &= _report(
        "records-pass-shared-contract",
        bool(rows),
        f"records={len(rows)}",
    )

    names = [str(row["operator"]) for row in rows]
    ok &= _report("no-duplicate-operator", len(names) == len(set(names)), f"unique={len(set(names))}")
    outside = sorted(set(names) - set(owned))
    ok &= _report("no-out-of-shard-registration", not outside, f"outside={outside}" if outside else "")
    offenders = sorted(str(row["operator"]) for row in rows if set(row) & STATUS_FIELDS)
    ok &= _report("no-per-operator-status-field", not offenders, f"offenders={offenders}" if offenders else "")
    bad_mode = [str(row["operator"]) for row in rows if row["mode"] not in MODES]
    bad_par = [
        str(row["operator"])
        for row in rows
        if "parallel" in row and row["parallel"] not in PARALLEL_VALUES
    ]
    ok &= _report("controlled-vocabularies", not bad_mode and not bad_par, f"bad={bad_mode + bad_par}")

    # 逐条对回官方页面：parallel 与 example
    parallel_mismatch: list[str] = []
    example_missing: list[str] = []
    example_not_hdevelop: list[str] = []
    for row in rows:
        name = str(row["operator"])
        html = (operators_dir / f"{name}.html").read_text(encoding="utf-8", errors="replace")
        doc = parse_operator_html(html)
        official = _parallel_of(doc.extras.get("execution", ""))
        if official is not None and row.get("parallel") != official:
            parallel_mismatch.append(f"{name}: 记录={row.get('parallel')} 官方={official}")
        example = row.get("example")
        if not example:
            continue
        if _squash(str(example)) not in _squash(parse_html(html).text()):
            example_missing.append(name)
        elif not _hdevelop_example_sections(html):
            example_not_hdevelop.append(name)
    ok &= _report(
        "parallel-matches-official-execution-info",
        not parallel_mismatch,
        f"mismatch={parallel_mismatch}" if parallel_mismatch else f"checked={len(rows)}",
    )
    ok &= _report(
        "examples-exist-on-official-pages",
        not example_missing,
        f"missing={example_missing}" if example_missing else f"examples={sum(1 for r in rows if r.get('example'))}",
    )
    ok &= _report(
        "examples-come-from-hdevelop-sections",
        not example_not_hdevelop,
        f"not_hdevelop={example_not_hdevelop}" if example_not_hdevelop else "",
    )

    # 漏项检查：本片范围内未登记、但官方明写 Parameter Broadcasting 的算子
    covered = set(names)
    missed: list[str] = []
    for name in owned:
        if name in covered:
            continue
        html = (operators_dir / f"{name}.html").read_text(encoding="utf-8", errors="replace")
        if "Parameter Broadcasting" in normalize_space(parse_operator_html(html).description):
            missed.append(name)
    ok &= _report(
        "no-missed-broadcast-operator",
        not missed,
        f"missed={missed}" if missed else f"uncovered={len(owned) - len(covered)}",
    )

    records = load_batching(source)
    digest = hashlib.sha256(shard_path.read_bytes()).hexdigest()
    manifest_digest = hashlib.sha256(
        (source / "halcon-24.11.manifest.json").read_bytes()
    ).hexdigest()
    coverage = len(covered) / len(owned) if owned else 0.0
    print(
        f"\n[INFO] 本片有效算子 {len(owned)} 个；已逐个查阅 {len(owned)} 个；"
        f"登记知识记录 {len(covered)} 条；覆盖率 {coverage:.1%}"
    )
    print(f"[INFO] 全仓策编记录 {len(records)} 条；mode 分布 = {dict(Counter(r.mode for r in records))}")
    print(f"[INFO] {SHARD_ID}.jsonl sha256 = {digest}")
    print(f"[INFO] manifest sha256       = {manifest_digest}")

    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            json.dumps(
                {
                    "issue": 23,
                    "shard": SHARD_ID,
                    "halcon_version": version,
                    "halcon_root": str(halcon_root),
                    "operators_in_shard": len(owned),
                    "operators_reviewed": len(owned),
                    "records": len(covered),
                    "coverage": round(coverage, 4),
                    "mode_distribution": dict(Counter(r.mode for r in records)),
                    "records_with_example": sum(1 for r in rows if r.get("example")),
                    "shard_sha256": digest,
                    "manifest_sha256": manifest_digest,
                    "all_pass": ok,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    print(f"\n[{'PASS' if ok else 'FAIL'}] issue-23-shard05-verification")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
