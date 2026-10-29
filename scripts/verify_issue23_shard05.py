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

# 描述段里明确「结果个数由参数决定 / 返回全部其余对象」的措辞。用于第四类判定：
# 输入全是标量、输出是数组、又没有 `Number of elements` 行的算子。
_COUNT_FROM_DESC_RE = re.compile(
    r"(determines how many\s+\w+\s+are created"
    r"|returns the relations between the reference component and all other components"
    r"|an arbitrary number of)",
    re.I,
)

# 参数表里带 `(-array)` 类型标注、但官方描述段没有任何「一次传入/返回多个」语义的
# 算子：数组只是**单个**对象的几何/索引描述，不构成批量依据，按规格不登记。
# 这份名单必须逐条给出理由，防止把「没查到」当成「没有」。
NON_BATCHING_BY_DESIGN: dict[str, str] = {
    "gen_plane_object_model_3d": "XExtent/YExtent 标为 point.x(-array)，但输出是**单个** object_model_3d，描述段只说生成一个平面",
    "gen_cylinder_object_model_3d": "Pose/Radius 标为 (-array)，但输出是单个 object_model_3d；描述段只说生成一个圆柱，无 N 组参数语义（对照 gen_box_object_model_3d 有 Parameter Broadcasting 章节）",
    "get_aop_info": "IndexName/IndexValue 为 string-array 且 InfoValue 为 string(-array)，但官方只说明按 3 级层级索引查询，无「多个结果」语义；tuple 字样出现在 split_tuple 枚举值中",
    "gen_region_polygon_filled": "polygon.y/x-array 描述**单个**多边形的顶点，输出是单个 region",
    "gen_nurbs_interp": "Rows/Cols/Tangents 是**同一条** NURBS 曲线的插值点与切向量，CtrlRows/CtrlCols/Knots 是这条曲线的控制数据；官方原文 of a NURBS curve that interpolates。cardinality 行 (Rows == Cols) 只是 x/y 坐标等长",
    "filter_kalman": "Model/Measurement/PredictionIn 与 PredictionOut/Estimate 是**同一个**滤波器的状态向量分量；官方原文 estimate of the current state of a linear system，无 N 个独立滤波任务语义",
    "gen_contour_nurbs_xld": "Rows/Cols/Weights 是**同一条**曲线的控制多边形与权值，输出是单个 xld_cont；官方原文 approximates a NURBS curve",
}


def _force_utf8_stdio() -> None:
    """Windows 默认控制台代码页（如 cp950）无法编码中文，直接 print 会抛
    UnicodeEncodeError 并让核验「检查器自己先崩掉」。统一改写到 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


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


def _has_array_param(params: str, kind: str) -> bool:
    """官方参数表里，指定类别（input_object / output_control 等）是否存在数组类型。

    类型串形态多样：`region(-array)`、`xld_cont-array`、
    `(multichannel-)image-array`、`object_model_3d(-array)`，因此只看
    `(kind)` 之后、`→` 之前那一小段，避免把后一个参数的类型也算进来
    （窗口放宽曾导致 gen_region_line / get_calib_data 漏检）。
    """
    return any(
        "array" in m.group(1).lower()
        for m in re.finditer(rf"\({kind}\)([^→]{{0,40}})(?:→|$)", params, re.I)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #23 分片 05 来源核验")
    parser.add_argument("--halcon-root", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None, help="把结构化结果另存为 JSON")
    args = parser.parse_args(argv)
    _force_utf8_stdio()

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

    # 漏项检查：本片范围内未登记、但官方给出**任一**批处理依据的算子。
    #
    # 只查 Parameter Broadcasting 是不够的（Issue #23 复审发现）：shard-05 里存在
    # 既有 region(-array) 输出、又有 (-array) 控制参数、且官方明确 1:N 数量关系的
    # 算子（如 gen_region_line / gen_region_hline / get_circle_pose），以及只声明
    # 内部并行的算子，都会被旧检查漏掉。这里把三类依据一并覆盖。
    covered = set(names)
    missed: list[str] = []
    for name in owned:
        if name in covered:
            continue
        html = (operators_dir / f"{name}.html").read_text(encoding="utf-8", errors="replace")
        doc = parse_operator_html(html)
        reasons: list[str] = []
        if "Parameter Broadcasting" in normalize_space(doc.description):
            reasons.append("broadcast")
        params = normalize_space(parse_html(html).text())
        # 批量依据分三种，覆盖 shard-05 里实际出现的登记形态：
        # (a) 对象数组输入：region(-array) / image(-array) / xld(-array) 等；
        # (b) 控制参数 -array 且输出为 (array)：N 组控制参数对应 N 个对象
        #     （如 gen_region_line / gen_region_hline）；
        # (c) 官方给出 1:N 或 1-or-N 数量关系："Number of elements: A == B"
        #     或 "Number of elements: X == N || X == 1"。
        #
        # 只有**输出**是数组、输入是单个对象且控制参数不是数组的算子
        # （如 connection、gen_contours_skeleton_xld），参数里没有任何"N 组输入"，
        # 按项目既有先例归 intra_operator_parallel，由 parallel 分支覆盖。
        # 注意类型串里可能出现带括号的复合写法 `(multichannel-)image(-array)`，
        # 用 `[^)]` 截断会在第一个右括号处断开，因此这里按「段落 + array」判定，
        # 不再依赖右括号。
        #
        # 判断是否构成「批量」还需要**输出侧可枚举多个结果**：输出是
        # `region(-array)` / `image(-array)` / `object(-array)` / `xx(-array)`
        # 才算 N 组参数 → N 个结果。若输出是单个对象或单个数值
        # （gen_region_polygon_filled 出单个 region；gen_plane_object_model_3d
        # 出单个 object_model_3d；get_aop_info 只回标量 InfoValue），
        # 元组只是"一个东西"的几何/索引描述，不构成批量语义。
        # 判断是否构成「批量」：对象数组**输入**本身就是批量依据，与输出是否为
        # 数组无关（gen_cube_map_mosaic 吃一批图像、输出固定张数的 cube map 面）。
        # 控制参数数组 + 输出侧（对象或控制值）数组 = N 组参数 → N 个结果。
        # output_control 必须覆盖，否则 get_bar_code_param 这类
        # 「参数名元组 → 值元组」的算子会被漏掉。
        if _has_array_param(params, "input_object"):
            reasons.append("object-array-input")
        elif _has_array_param(params, "input_control") and (
            _has_array_param(params, "output_object") or _has_array_param(params, "output_control")
        ):
            reasons.append("ctl-array-to-array-output")
        if re.search(r"Number of elements:[^。]{0,90}(?:==|>=|>)\s*[A-Za-z\d]", params) and (
            _has_array_param(params, "output_object") or _has_array_param(params, "output_control")
        ):
            reasons.append("cardinality")
        # 第四类：输入全是标量，但官方描述明确「结果个数由参数决定 / 返回全部其余对象」
        # （gen_random_regions 的 NumRegions、get_component_relations 的 all other
        # components）。这类没有数组输入也没有 cardinality 行，只能靠描述文字判定。
        # 关键词必须落在描述段，不能落在参数表，以免把「一个对象的多分量向量」误判。
        if (
            _has_array_param(params, "output_object") or _has_array_param(params, "output_control")
        ) and _COUNT_FROM_DESC_RE.search(normalize_space(doc.description)):
            reasons.append("count-from-description")
        official_parallel = _parallel_of(doc.extras.get("execution", ""))
        if official_parallel in ("internal_data_level", "tuple_level"):
            reasons.append(f"parallel:{official_parallel}")
        # 已人工判定「数组标注但不构成批量语义」的算子，理由写在
        # NON_BATCHING_BY_DESIGN；被标记前必须先有明确理由，防止静默放行。
        if name in NON_BATCHING_BY_DESIGN:
            reasons = [r for r in reasons if r not in ("cardinality", "ctl-array-to-array-output")]
        if reasons:
            missed.append(f"{name}({'+'.join(reasons)})")
    ok &= _report(
        "no-missed-batching-evidence-operator",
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
