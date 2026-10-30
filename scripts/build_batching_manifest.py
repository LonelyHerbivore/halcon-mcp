#!/usr/bin/env python
"""生成/校验冻结的 12 分片算子清单（ADR-0007、Issue #18）。

清单的权威来源是**官方 Operator 索引的有效算子名**（与 `index update` 同一解析器：
`doc/html/reference/operators/*.html` 中带 HDevelop 签名的页面），排序后近似等量
切成 12 份。导航页、Class 页、toc_* 页没有签名，不会进入清单。

用法：
    # 重新生成清单（仅在 HALCON 版本或官方页面变化时执行）
    python scripts/build_batching_manifest.py --halcon-root <HALCON 安装根> --write

    # 只校验仓库里的清单与当前安装一致（不一致返回 1）
    python scripts/build_batching_manifest.py --halcon-root <HALCON 安装根> --check

    # 不读 HALCON，只做清单自洽校验（分片数、唯一性、排序、等量）
    python scripts/build_batching_manifest.py --check-only

    # 覆盖对账（Issue #31）：逐片统计已策编记录数与未记录算子
    python scripts/build_batching_manifest.py --coverage
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.discovery import discover  # noqa: E402
from halcon_mcp.knowledge.batching import (  # noqa: E402
    BATCHING_SCHEMA_VERSION,
    MANIFEST_NAME,
    SHARDS_DIRNAME,
    BatchingError,
    audit_coverage,
    batching_source_dir,
    read_manifest,
)
from halcon_mcp.readers.operators import OperatorParseError, parse_operator_html  # noqa: E402

SHARD_COUNT = 12


def collect_operator_names(halcon_root: Path) -> list[str]:
    """按官方帮助页解析出有效算子名（排序去重）。"""
    result = discover(explicit_root=halcon_root)
    if not result.ok or result.layout is None or result.layout.operators_dir is None:
        raise SystemExit(f"无法使用该 HALCON 安装: {halcon_root}: {'; '.join(result.errors)}")
    names: set[str] = set()
    skipped = 0
    for path in sorted(result.layout.operators_dir.glob("*.html")):
        try:
            doc = parse_operator_html(path.read_text(encoding="utf-8", errors="replace"), source=path)
        except (OperatorParseError, OSError):
            skipped += 1
            continue
        if doc.signature is None:
            skipped += 1
            continue
        names.add(doc.name)
    print(f"[info] operators={len(names)} skipped={skipped}", file=sys.stderr)
    return sorted(names)


def split_shards(names: list[str]) -> list[list[str]]:
    """近似等量切分：前 remainder 片各多一个，片间大小相差不超过 1。"""
    base, remainder = divmod(len(names), SHARD_COUNT)
    shards: list[list[str]] = []
    cursor = 0
    for index in range(SHARD_COUNT):
        size = base + (1 if index < remainder else 0)
        shards.append(names[cursor : cursor + size])
        cursor += size
    return shards


def render_manifest(names: list[str]) -> dict[str, object]:
    shards = split_shards(names)
    return {
        "schema_version": BATCHING_SCHEMA_VERSION,
        "halcon_version": "24.11",
        "source": (
            "官方 Operator Reference 有效算子名（doc/html/reference/operators/*.html 中"
            "带 HDevelop 签名的页面），按名称升序近似等量切分为 12 份"
        ),
        "generated_by": "scripts/build_batching_manifest.py",
        "operator_count": len(names),
        "shards": [
            {
                "id": f"shard-{index:02d}",
                "file": f"{SHARDS_DIRNAME}/shard-{index:02d}.jsonl",
                "count": len(operators),
                "operators": operators,
            }
            for index, operators in enumerate(shards, start=1)
        ],
    }


def write_manifest(source_dir: Path, manifest: dict[str, object]) -> None:
    source_dir.mkdir(parents=True, exist_ok=True)
    (source_dir / SHARDS_DIRNAME).mkdir(parents=True, exist_ok=True)
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    (source_dir / MANIFEST_NAME).write_text(text, encoding="utf-8")
    for shard in manifest["shards"]:  # type: ignore[index]
        target = source_dir / str(shard["file"])
        # 只新建，绝不覆盖已有研究内容：分片文件由各研究 Worker 独立维护。
        if not target.exists():
            target.write_text("", encoding="utf-8")


def _report(step: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {step}" + (f" — {detail}" if detail else ""))
    return ok


def _report_coverage(source_dir: Path) -> bool:
    """逐片覆盖对账（Issue #31）。

    只报告**研究覆盖**：已登记记录数与清单总数。未记录不等于「不支持批处理」，
    因此这里既不写状态字段也不把差额当失败——结构问题（重复名、越片、清单外
    名字）由 :func:`audit_coverage` 内部复用 :func:`load_batching` 直接抛错。
    """
    try:
        report = audit_coverage(source_dir)
    except BatchingError as exc:
        return _report("coverage-audit", False, str(exc))
    print(f"[info] 清单算子 {report.operator_count}，已策编 {report.recorded_count}，"
          f"未记录 {report.unrecorded_count}（未记录 ≠ 不支持批处理）")
    for item in report.shards:
        print(f"  {item.shard_id}  {item.recorded:3d}/{item.total:3d}  unrecorded={item.unrecorded:3d}")
    ok = _report(
        "coverage-shard-count",
        len(report.shards) == SHARD_COUNT,
        f"shards={len(report.shards)}",
    )
    ok &= _report(
        "coverage-no-orphan-records",
        report.recorded_count <= report.operator_count,
        f"recorded={report.recorded_count} <= manifest={report.operator_count}",
    )
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成/校验 12 分片算子清单")
    parser.add_argument("--halcon-root", type=Path, default=None, help="HALCON 24.11 安装根")
    parser.add_argument("--source-dir", type=Path, default=None, help="策编源根（默认仓库 knowledge/batching）")
    parser.add_argument("--write", action="store_true", help="把清单写入策编源根")
    parser.add_argument("--check", action="store_true", help="与当前 HALCON 安装比对")
    parser.add_argument("--check-only", action="store_true", help="只做清单自洽校验")
    parser.add_argument(
        "--coverage",
        action="store_true",
        help="逐片统计已策编记录数（覆盖对账，Issue #31；未记录 ≠ 不支持批处理）",
    )
    args = parser.parse_args(argv)
    source_dir = args.source_dir or batching_source_dir(PROJECT_ROOT)

    ok = True
    manifest = read_manifest(source_dir)
    ok &= _report(
        "manifest-self-consistent",
        manifest is not None,
        f"{source_dir / MANIFEST_NAME}",
    )
    if manifest is not None:
        names = [name for shard in manifest["shards"] for name in shard["operators"]]  # type: ignore[index]
        sizes = [len(shard["operators"]) for shard in manifest["shards"]]  # type: ignore[index]
        ok &= _report("shard-count-12", len(manifest["shards"]) == 12)  # type: ignore[arg-type]
        ok &= _report("no-duplicates", len(names) == len(set(names)), f"total={len(names)}")
        ok &= _report("sorted", names == sorted(names))
        ok &= _report("balanced", max(sizes) - min(sizes) <= 1, f"sizes={min(sizes)}..{max(sizes)}")
        ok &= _report(
            "shard-files-exist",
            all((source_dir / str(shard["file"])).is_file() for shard in manifest["shards"]),  # type: ignore[index]
        )
        ok &= _report(
            "operator-count-matches",
            manifest.get("operator_count") == len(names),
            f"declared={manifest.get('operator_count')} actual={len(names)}",
        )

    if args.coverage:
        ok &= _report_coverage(source_dir)
        return 0 if ok else 1

    if args.check_only:
        return 0 if ok else 1

    if not args.write and not args.check:
        parser.error("需要 --write / --check / --check-only / --coverage 之一")
    if args.halcon_root is None:
        parser.error("--write/--check 需要 --halcon-root")

    names = collect_operator_names(args.halcon_root)
    generated = render_manifest(names)
    if args.write:
        write_manifest(source_dir, generated)
        _report("manifest-written", True, str(source_dir / MANIFEST_NAME))
        return 0

    existing = [name for shard in (manifest or {}).get("shards", []) for name in shard["operators"]]  # type: ignore[union-attr]
    same = existing == names
    ok &= _report(
        "manifest-matches-install",
        same,
        f"manifest={len(existing)} install={len(names)}",
    )
    if not same:
        missing = sorted(set(names) - set(existing))[:10]
        extra = sorted(set(existing) - set(names))[:10]
        print(f"[info] 仅安装有: {missing}", file=sys.stderr)
        print(f"[info] 仅清单有: {extra}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
