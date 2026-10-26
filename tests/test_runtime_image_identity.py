"""Ticket #3：图像身份映射与 Golden 证据链（纯逻辑层）。

覆盖 ADR-0005 决策 1/4 在本次票据里补齐的部分：

- **单图/多图显式映射**：多图输入时不再「拿第一张哈希冒充」，而是要求调用方
  用 ``image_path`` 显式指定哪一张是 Golden 的来源原图；
- **同路径内容替换**：Golden 声明 ``source_image_path`` 时，磁盘当前内容与
  声明的 ``source_image_sha256`` 不符 → 结构化错误，而不是继续评价；
- **异图明确冲突**：相同几何配不同来源原图 → ``identity.status=conflict``
  并带 ``code/field/expected/actual`` 的结构化错误，不再是只有一句 reason。

真实 HALCON 部分在 ``tests/test_runtime_experiment_halcon.py`` 与
``tmp/local-loop/ticket-03/`` 的 stdio 验收脚本里。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime import contract as runtime_contract
from halcon_mcp.runtime import experiment_contract as ec
from halcon_mcp.runtime import sweep as sweep_mod


def _disk_runs(row: float, column: float, radius: float = 10.0) -> list[list[int]]:
    runs: list[list[int]] = []
    r_int = int(radius)
    for dr in range(-r_int, r_int + 1):
        limit = int((radius**2 - dr**2) ** 0.5)
        center_row = int(round(row)) + dr
        runs.append([center_row, int(round(column)) - limit, int(round(column)) + limit])
    return runs


def _field(count: int = 16) -> list[ec.Shape]:
    """4x4 的圆盘阵列，作为固定的 Golden / 预测几何。"""
    shapes: list[ec.Shape] = []
    index = 1
    for row in range(4):
        for column in range(4):
            shapes.append(
                ec.shape_from_runs(index, _disk_runs(60 + row * 40, 60 + column * 40))
            )
            index += 1
    return shapes[:count]


SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64


def _canonical_annotation_json(shapes: list[ec.Shape]) -> str:
    """独立实现的「实际标注」规范化文本（对齐 ADR-0005 决策 3 的字段口径）。

    刻意不调用 ``ec.annotation_fingerprint``：期望值要来自独立来源，否则被测
    算法出错时断言会同义反复地通过。
    """
    canonical = [
        {
            "index": shape.index,
            "area": shape.area,
            "row": round(shape.row, 6),
            "column": round(shape.column, 6),
            "bbox": list(shape.bbox),
            "runs": [list(run) for run in shape.runs] if shape.runs is not None else None,
            "reduced": shape.reduced,
        }
        for shape in sorted(shapes, key=lambda item: item.index)
    ]
    return json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _formal_golden(**overrides: Any) -> ec.Golden:
    shapes = tuple(_field())
    payload: dict[str, Any] = {
        "shapes": shapes,
        "source_image_sha256": SHA_A,
        "verified": True,
        "purpose": ec.GOLDEN_PURPOSE_FORMAL,
        "review": ec.GoldenReview(
            reviewer="林爷",
            reviewed_at="2026-10-24T19:30:00-07:00",
            method="逐枚对照原图",
            annotation_sha256=ec.annotation_fingerprint(shapes),
            record="tmp/local-loop/ticket-03/review.json",
        ),
    }
    payload.update(overrides)
    return ec.Golden(**payload)


def _input(path: str, sha: str) -> dict[str, Any]:
    """旧版输入项：没有 ``source``，来源不可考（行为上等价于 best_effort 候选）。"""
    return {"path": path, "exists": True, "sha256": sha, "bytes": 1024}


def _bound(path: str, sha: str) -> dict[str, Any]:
    """执行绑定证据：Worker 回执确认已加载，且执行前后指纹稳定。"""
    return {
        **_input(path, sha),
        "source": runtime_contract.INPUT_SOURCE_ICONIC,
        "sha256_before": sha,
    }


def _static(path: str, sha: str) -> dict[str, Any]:
    """脚本字面量发现项：best_effort 候选，不构成执行绑定。"""
    return {**_input(path, sha), "source": runtime_contract.INPUT_SOURCE_STATIC}


def _metrics(inputs: list[dict[str, Any]], sha: str = "") -> ec.RunMetrics:
    return ec.RunMetrics(
        status="ok",
        count=16,
        shapes=tuple(_field()),
        image_sha256=sha,
        input_images=tuple(inputs),
    )


# ---------------------------------------------------------------------------
# 1. 单图 / 多图显式映射
# ---------------------------------------------------------------------------


def test_declared_image_path_selects_the_golden_source_among_multiple_inputs() -> None:
    """多图输入：调用方显式给 image_path 时，必须映射到那一张，而不是第一张。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(
            _bound("c:/data/other.png", SHA_B),
            _bound("c:/data/source.png", SHA_A),
        ),
        source_image_path="c:/data/source.png",
    )
    assert identity.status == ec.IDENTITY_MATCHED
    assert identity.actual_sha256 == SHA_A
    assert identity.actual_path == "c:/data/source.png"
    assert identity.expected_sha256 == SHA_A


def test_multiple_inputs_without_declared_path_stay_unverified() -> None:
    """未声明 image_path 且输入多于一张：unverified，并列出候选供调用方补映射。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(_bound("a.png", SHA_A), _bound("b.png", SHA_B)),
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == "ambiguous_inputs"
    assert {item["path"] for item in identity.candidates} == {"a.png", "b.png"}
    assert identity.actual_sha256 == ""


def test_single_bound_input_without_declared_path_is_matched() -> None:
    """单图脚本：唯一被加载的图标输入即可作为身份依据。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(_bound("only.png", SHA_A),),
    )
    assert identity.status == ec.IDENTITY_MATCHED
    assert identity.actual_sha256 == SHA_A


def test_golden_declared_source_path_acts_as_explicit_mapping() -> None:
    """Golden 自己写了 source_image_path 时也是一次显式映射，不必再传参数。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(source_image_path="c:/data/source.png"),
        input_images=(
            _bound("c:/data/other.png", SHA_B),
            _bound("c:/data/source.png", SHA_A),
        ),
    )
    assert identity.status == ec.IDENTITY_MATCHED
    assert identity.actual_path == "c:/data/source.png"
    assert identity.expected_path == "c:/data/source.png"


def test_explicit_argument_overrides_golden_declared_path() -> None:
    """调用方显式指定优先于 Golden 自带路径（否则无法纠正写错的文件）。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(source_image_path="c:/data/stale.png"),
        input_images=(
            _bound("c:/data/stale.png", SHA_B),
            _bound("c:/data/actual.png", SHA_A),
        ),
        source_image_path="c:/data/actual.png",
    )
    assert identity.status == ec.IDENTITY_MATCHED
    assert identity.actual_path == "c:/data/actual.png"


def test_declared_path_not_present_in_run_inputs_is_unverified() -> None:
    """显式声明的原图没出现在本次运行的 inputs[] 里：不能凭空认定同图。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(_static("a.png", SHA_B),),
        source_image_path="c:/data/source.png",
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == "declared_input_not_observed"
    assert identity.actual_sha256 == ""
    assert identity.candidates


# ---------------------------------------------------------------------------
# 2. 异图：明确冲突回执
# ---------------------------------------------------------------------------


def test_conflicting_source_image_returns_structured_identity_error() -> None:
    """同几何、不同来源原图：必须给出可机读的身份冲突，而不只是一句话。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(_bound("other.png", SHA_B),),
    )
    assert identity.status == ec.IDENTITY_CONFLICT
    assert identity.error is not None
    error = identity.error
    assert error["code"] == error["kind"] == "image_identity_conflict"
    assert error["field"] == "source_image_sha256"
    assert error["expected"] == SHA_A
    assert error["actual"] == SHA_B
    assert error["actual_path"] == "other.png"
    assert identity.expected_sha256 == SHA_A
    assert identity.actual_sha256 == SHA_B


def test_verdict_exposes_identity_block_on_conflict() -> None:
    """判定层：冲突时降级为 unverified，但 identity 块必须完整披露。"""
    verdict = ec.evaluate_against_golden(
        _metrics([_bound("other.png", SHA_B)]), _formal_golden()
    )
    assert verdict.verdict == ec.VERDICT_NOT_EVALUATED
    assert verdict.acceptance == ec.ACCEPTANCE_UNVERIFIED
    assert verdict.image_identity == ec.IDENTITY_CONFLICT
    payload = verdict.as_dict()
    identity = payload["identity"]
    assert identity["status"] == ec.IDENTITY_CONFLICT
    assert identity["error"]["code"] == "image_identity_conflict"
    # 几何结果不能被身份冲突抹掉（否则调用方无从判断是「没比较」还是「比较了但身份不符」）
    assert payload["geometry"]["counts"]["matched"] == 16


def test_verdict_identity_matched_keeps_precision() -> None:
    """同图条件继续按 #2 的审核与几何规则评价：precision 不变。"""
    verdict = ec.evaluate_against_golden(
        _metrics([_bound("source.png", SHA_A)]), _formal_golden()
    )
    assert verdict.acceptance == ec.ACCEPTANCE_PRECISION
    assert verdict.identity is not None
    assert verdict.identity.status == ec.IDENTITY_MATCHED


# ---------------------------------------------------------------------------
# 3. 声明指纹与实际内容冲突 / 同路径内容替换
# ---------------------------------------------------------------------------


def _write_image(path: Path, payload: bytes) -> str:
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def test_golden_source_content_replacement_is_rejected(tmp_path: Path) -> None:
    """Golden 声明了 source_image_path，但磁盘内容已被替换 → 结构化错误。"""
    image = tmp_path / "test img.png"
    _write_image(image, b"original-bytes")
    golden = _formal_golden(
        source_image_path=str(image),
        source_image_sha256=SHA_A,  # 声明的指纹与实际内容不符
    )
    with pytest.raises(ec.ExperimentError) as excinfo:
        ec.verify_golden_source_image(golden)
    error = excinfo.value
    assert error.kind == "golden_source_replaced"
    assert error.field == "source_image_sha256"
    assert error.expected == SHA_A
    assert error.actual == hashlib.sha256(b"original-bytes").hexdigest()


def test_golden_source_content_match_passes_verification(tmp_path: Path) -> None:
    """声明指纹与磁盘内容一致时通过，并回报实际校验到的指纹。"""
    image = tmp_path / "test img.png"
    actual = _write_image(image, b"original-bytes")
    golden = _formal_golden(
        source_image_path=str(image), source_image_sha256=actual
    )
    report = ec.verify_golden_source_image(golden)
    assert report["ok"] is True
    assert report["declared_sha256"] == actual
    assert report["actual_sha256"] == actual
    assert report["path"] == str(image)


def test_golden_source_path_missing_does_not_claim_verification(tmp_path: Path) -> None:
    """声明了路径但文件不在了：不报冲突，但也绝不能说「已核对」。"""
    golden = _formal_golden(
        source_image_path=str(tmp_path / "gone.png"), source_image_sha256=SHA_A
    )
    report = ec.verify_golden_source_image(golden)
    assert report["ok"] is False
    assert report["status"] == "missing"
    assert report["declared_sha256"] == SHA_A
    assert report["actual_sha256"] == ""


def test_golden_without_declared_path_is_not_verified_silently(tmp_path: Path) -> None:
    """没有 source_image_path 时只核对不了磁盘内容，明确标 not_declared。"""
    report = ec.verify_golden_source_image(_formal_golden())
    assert report["ok"] is False
    assert report["status"] == "not_declared"


def test_golden_source_path_roundtrips_through_schema(tmp_path: Path) -> None:
    """新增 source_image_path 必须能落盘再读回，旧 v1/v2 文件仍可读。"""
    golden = _formal_golden(source_image_path="c:/data/source.png")
    saved = ec.save_golden(golden, tmp_path / "golden.json")
    assert saved["sha256"]
    restored = ec.load_golden(tmp_path / "golden.json")
    assert restored.source_image_path == "c:/data/source.png"
    assert restored.source_image_sha256 == SHA_A

    legacy = json.loads((tmp_path / "golden.json").read_text(encoding="utf-8"))
    legacy["schema_version"] = 2
    legacy.pop("source_image_path")
    (tmp_path / "legacy.json").write_text(json.dumps(legacy), encoding="utf-8")
    old = ec.load_golden(tmp_path / "legacy.json")
    assert old.source_image_path == ""
    assert old.source_image_sha256 == SHA_A


# ---------------------------------------------------------------------------
# 4. sweep / compare 一致核验与证据链
# ---------------------------------------------------------------------------


class _IdentityController:
    """按输入图返回固定几何；inputs[] 由测试指定，模拟真实 run 的输入指纹。"""

    def __init__(
        self,
        shapes: list[ec.Shape],
        inputs: list[dict[str, Any]],
        *,
        runs_dir: Path | None = None,
    ) -> None:
        self.shapes = shapes
        self.inputs = inputs
        # 真实 Controller 的 run_dir 一定落在 runs 目录下；给空串会让 sweep 把
        # shapes.json 写到进程 CWD（测试污染仓库根目录）。
        self.runs_dir = runs_dir
        self.run_requests: list[Any] = []

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self.run_requests.append(request)
        index = len(self.run_requests)
        run_id = f"run_identity_{index:03d}"
        run_dir = ""
        if self.runs_dir is not None:
            path = Path(self.runs_dir) / run_id
            path.mkdir(parents=True, exist_ok=True)
            run_dir = str(path)
        return {
            "run_id": run_id,
            "status": "ok",
            "exit_status": 0,
            "ok": True,
            "duration_ms": 5.0,
            "halcon_version": "24.11.1.0",
            "script": str(request.script),
            "script_sha256": SHA_C,
            "executed_script_sha256": SHA_C,
            "constants_applied": {},
            "constants_skipped": {},
            "inputs": list(self.inputs),
            "object_refs": {"iconic": list(request.capture_iconic)},
            "variables": {
                "CoinCount": {"items": [len(self.shapes)], "length": 1},
                "Area": {"items": [s.area for s in self.shapes], "length": len(self.shapes)},
                "Row": {"items": [s.row for s in self.shapes], "length": len(self.shapes)},
                "Column": {
                    "items": [s.column for s in self.shapes],
                    "length": len(self.shapes),
                },
            },
            "source_unchanged": True,
            "run_dir": run_dir,
        }

    def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
        if action == "shapes":
            return {
                "ok": True,
                "count": len(self.shapes),
                "shapes": [shape.as_dict(include_runs=True) for shape in self.shapes],
            }
        if action == "golden":
            # build_golden 走的就是这条 Worker 作业；用固定几何 + 真实文件指纹回应。
            image = Path(str(payload.get("image_path") or ""))
            return {
                "ok": True,
                "image_path": str(image),
                "image_sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
                "image_width": 300,
                "image_height": 300,
                "count": len(self.shapes),
                "shapes": [shape.as_dict(include_runs=True) for shape in self.shapes],
                "method": ec.GOLDEN_METHOD,
                "pipeline": ec.GOLDEN_PIPELINE_NOTE,
                "note": "fake",
            }
        return {"ok": False, "error": {"kind": "unavailable", "message": action}}


def test_sweep_records_identity_for_each_entry(tmp_path: Path) -> None:
    """sweep 每个候选都要带 identity 块，顶层给出统一汇总。"""
    shapes = _field()
    controller = _IdentityController(
        shapes, [_bound("source.png", SHA_A)], runs_dir=tmp_path / "runs"
    )
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden=_formal_golden(),
            image_path=Path("source.png"),
            evidence_dir=tmp_path,
            include_overlay=False,
        ),
    )
    entry = result["entries"][0]
    assert entry["identity"]["status"] == ec.IDENTITY_MATCHED
    assert entry["identity"]["actual_sha256"] == SHA_A
    assert result["identity"]["status"] == ec.IDENTITY_MATCHED
    assert result["identity"]["checked_entries"] == 1
    assert result["entries"][0]["acceptance"] == ec.ACCEPTANCE_PRECISION


def test_sweep_reports_conflict_in_summary_and_on_disk(tmp_path: Path) -> None:
    """异图时 sweep 回执与落盘证据都要有明确冲突，且整批不升级为 precision。"""
    shapes = _field()
    controller = _IdentityController(
        shapes, [_bound("other.png", SHA_B)], runs_dir=tmp_path / "runs"
    )
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden=_formal_golden(),
            evidence_dir=tmp_path,
            include_overlay=False,
        ),
    )
    assert result["identity"]["status"] == ec.IDENTITY_CONFLICT
    assert result["identity"]["errors"][0]["code"] == "image_identity_conflict"
    assert result["selection"]["acceptance"] == ec.ACCEPTANCE_UNVERIFIED
    stored = json.loads(
        (Path(result["evidence"]["dir"]) / "sweep.json").read_text(encoding="utf-8")
    )
    assert stored["identity"]["status"] == ec.IDENTITY_CONFLICT
    assert stored["entries"][0]["identity"]["status"] == ec.IDENTITY_CONFLICT


def test_sweep_evidence_separates_originals_display_and_derived(tmp_path: Path) -> None:
    """AC4：证据里必须区分原图 / 显示图 / 派生材料。"""
    shapes = _field()
    controller = _IdentityController(
        shapes, [_bound("source.png", SHA_A)], runs_dir=tmp_path / "runs"
    )
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden=_formal_golden(),
            image_path=Path("source.png"),
            evidence_dir=tmp_path,
            include_overlay=False,
        ),
    )
    artifacts = result["artifacts"]
    originals = {item["role"]: item for item in artifacts["originals"]}
    assert originals["source_image"]["path"].endswith("source.png")
    assert originals["source_image"]["sha256"] == SHA_A
    assert originals["script"]["path"].endswith("coin.hdev")
    assert artifacts["display"] == []
    derived_roles = {item["role"] for item in artifacts["derived"]}
    assert {"sweep_json", "sweep_csv"} <= derived_roles


def test_compare_runs_uses_the_same_identity_rules(tmp_path: Path) -> None:
    """compare 与 sweep 一致核验身份，并保留运行标识与原图指纹。"""
    runs_dir = tmp_path / "runs"
    shapes = _field()
    for run_id, sha in (("run_a", SHA_A), ("run_b", SHA_A)):
        run_dir = runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "run.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": "ok",
                    "exit_status": 0,
                    "script_sha256": SHA_C,
                    "source_unchanged": True,
                    "inputs": [_bound("source.png", sha)],
                    "variables": {
                        "CoinCount": {"items": [16], "length": 1},
                        "Area": {"items": [s.area for s in shapes], "length": 16},
                        "Row": {"items": [s.row for s in shapes], "length": 16},
                        "Column": {"items": [s.column for s in shapes], "length": 16},
                    },
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "shapes.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "count": 16,
                    "shapes": [s.as_dict(include_runs=True) for s in shapes],
                }
            ),
            encoding="utf-8",
        )
    result = sweep_mod.compare_runs(
        _IdentityController(shapes, []),
        sweep_mod.CompareRequest(
            run_ids=("run_a", "run_b"),
            golden=_formal_golden(),
            image_path=Path("source.png"),
        ),
        runs_dir=runs_dir,
    )
    assert result["identity"]["status"] == ec.IDENTITY_MATCHED
    verdicts = {entry["label"]: entry for entry in result["verdicts"]}
    assert verdicts["run1"]["identity"]["status"] == ec.IDENTITY_MATCHED
    assert verdicts["run1"]["run_id"] == "run_a"
    assert result["runs"][0]["image_sha256"] == SHA_A


def test_compare_runs_reports_identity_conflict(tmp_path: Path) -> None:
    """compare 的异图同样给明确冲突，不因为「只比较两个 run」而跳过核验。"""
    runs_dir = tmp_path / "runs"
    shapes = _field()
    for run_id, sha in (("run_a", SHA_B), ("run_b", SHA_B)):
        run_dir = runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "run.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": "ok",
                    "exit_status": 0,
                    "script_sha256": SHA_C,
                    "source_unchanged": True,
                    "inputs": [_bound("other.png", sha)],
                    "variables": {
                        "CoinCount": {"items": [16], "length": 1},
                        "Area": {"items": [s.area for s in shapes], "length": 16},
                        "Row": {"items": [s.row for s in shapes], "length": 16},
                        "Column": {"items": [s.column for s in shapes], "length": 16},
                    },
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "shapes.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "count": 16,
                    "shapes": [s.as_dict(include_runs=True) for s in shapes],
                }
            ),
            encoding="utf-8",
        )
    result = sweep_mod.compare_runs(
        _IdentityController(shapes, []),
        sweep_mod.CompareRequest(run_ids=("run_a", "run_b"), golden=_formal_golden()),
        runs_dir=runs_dir,
    )
    assert result["identity"]["status"] == ec.IDENTITY_CONFLICT
    assert result["summary"]["acceptance"] == ec.ACCEPTANCE_UNVERIFIED
    assert result["identity"]["errors"][0]["field"] == "source_image_sha256"


# ---------------------------------------------------------------------------
# 5. Golden 证据定位（AC3：审核记录与证据定位）
# ---------------------------------------------------------------------------


def test_sweep_golden_evidence_includes_annotation_and_review_locator(
    tmp_path: Path,
) -> None:
    """Golden 证据块要能回指：文件路径、文件指纹、实际标注指纹、审核记录。"""
    golden_path = tmp_path / "formal.json"
    ec.save_golden(_formal_golden(), golden_path)
    shapes = _field()
    controller = _IdentityController(
        shapes, [_bound("source.png", SHA_A)], runs_dir=tmp_path / "runs"
    )
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden_path=golden_path,
            image_path=Path("source.png"),
            evidence_dir=tmp_path / "evidence",
            include_overlay=False,
        ),
    )
    source = result["golden_source"]
    assert source["path"] == str(golden_path.resolve())
    assert source["sha256"]
    evidence = result["golden_evidence"]
    # 独立算出的期望值：按「几何事实 → 规范化 JSON → SHA-256」手算一次，
    # 不复用被测函数 annotation_fingerprint，否则算法错了也照样通过。
    expected = hashlib.sha256(_canonical_annotation_json(shapes).encode("utf-8")).hexdigest()
    assert evidence["annotation_sha256"] == expected
    assert evidence["review_annotation_sha256"] == expected
    assert evidence["review_record"] == "tmp/local-loop/ticket-03/review.json"
    assert evidence["source_image_path"] is None
    assert evidence["source_image_sha256"] == SHA_A
    assert evidence["golden_file"] == str(golden_path.resolve())
    assert evidence["golden_file_sha256"] == source["sha256"]


# ---------------------------------------------------------------------------
# 6. 公开入口（Runtime MCP / CLI 同一实现）
# ---------------------------------------------------------------------------


def _mcp_call(server: Any, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    import asyncio

    result = asyncio.run(server.call_tool(tool, arguments))
    return json.loads("".join(block.text for block in result.content))


def test_mcp_sweep_accepts_image_path_and_reports_conflict(tmp_path: Path) -> None:
    """公开 MCP：``image_path`` 必须能传进来，冲突走同一套回执。"""
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _field()
    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(
            shapes, [_bound("other.png", SHA_B)], runs_dir=tmp_path / "runs"
        ),
        runs_dir=tmp_path / "runs",
    )
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": _formal_golden().as_dict(include_runs=True),
            "image_path": "other.png",
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is False
    assert payload["error"]["code"] == "image_identity_conflict"
    assert payload["error"]["kind"] == "image_identity_conflict"
    assert payload["identity"]["status"] == ec.IDENTITY_CONFLICT
    assert payload["identity"]["errors"][0]["code"] == "image_identity_conflict"
    entry_identity = payload["entries"][0]["identity"]
    assert entry_identity["status"] == ec.IDENTITY_CONFLICT
    # 冲突由 error 表达，reason_kind 只用于「未验证」的补救原因
    assert entry_identity.get("reason_kind") is None
    assert entry_identity["error"]["field"] == "source_image_sha256"
    assert payload["selection"]["acceptance"] == ec.ACCEPTANCE_UNVERIFIED


def test_mcp_sweep_downgrades_declared_only_input_to_unverified(tmp_path: Path) -> None:
    """公开 MCP：清单里只有 declared 证据时不得给出 precision（P1 声明 A 实际执行 B）。"""
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server

    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(
            _field(),
            [_tagged("a.png", SHA_A, runtime_contract.INPUT_SOURCE_DECLARED)],
            runs_dir=tmp_path / "runs",
        ),
        runs_dir=tmp_path / "runs",
    )
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": _formal_golden().as_dict(include_runs=True),
            "image_path": "a.png",
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True
    assert payload["identity"]["status"] == ec.IDENTITY_UNVERIFIED
    entry = payload["entries"][0]
    assert entry["identity"]["status"] == ec.IDENTITY_UNVERIFIED
    assert entry["identity"]["reason_kind"] == ec.IDENTITY_REASON_DECLARED_NOT_BOUND
    assert entry["input_images"][0]["source"] == runtime_contract.INPUT_SOURCE_DECLARED
    assert payload["selection"]["acceptance"] == ec.ACCEPTANCE_UNVERIFIED


def test_mcp_sweep_schema_exposes_image_path(tmp_path: Path) -> None:
    """公开工具的 input schema 必须能表达「哪张图是 Golden 来源原图」。"""
    import asyncio

    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server

    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(_field(), []), runs_dir=tmp_path / "runs"
    )
    schemas = {
        tool.name: tool.input_schema
        for tool in asyncio.run(create_server(ctx).list_tools())
    }
    assert "image_path" in schemas["sweep_parameters"]["properties"]
    assert "image_path" in schemas["compare_runs"]["properties"]


def test_mcp_sweep_rejects_ambiguous_multi_input_with_reason(tmp_path: Path) -> None:
    """多图未映射时公开回执必须给出 ambiguous_inputs 与候选清单。"""
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _field()
    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(
            shapes,
            [_bound("a.png", SHA_A), _bound("b.png", SHA_B)],
            runs_dir=tmp_path / "runs",
        ),
        runs_dir=tmp_path / "runs",
    )
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": _formal_golden().as_dict(include_runs=True),
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    identity = payload["entries"][0]["identity"]
    assert identity["status"] == ec.IDENTITY_UNVERIFIED
    assert identity["reason_kind"] == ec.IDENTITY_REASON_AMBIGUOUS
    assert len(identity["candidates"]) == 2
    assert payload["selection"]["acceptance"] == ec.ACCEPTANCE_UNVERIFIED


def test_mcp_sweep_rejects_replaced_golden_source_image(tmp_path: Path) -> None:
    """同路径内容替换：公开入口必须结构化拒绝，不能照常评价。"""
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server

    image = tmp_path / "test img.png"
    image.write_bytes(b"replaced-content")
    golden = _formal_golden(
        source_image_path=str(image), source_image_sha256=SHA_A
    )
    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(_field(), [_bound(str(image), SHA_A)]),
        runs_dir=tmp_path / "runs",
    )
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": golden.as_dict(include_runs=True),
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is False
    error = payload["error"]
    assert error["code"] == error["kind"] == ec.ERROR_GOLDEN_SOURCE_REPLACED
    assert error["field"] == "source_image_sha256"
    assert error["expected"] == SHA_A
    assert not (tmp_path / "sweep").exists()


def test_build_golden_records_source_image_path(tmp_path: Path) -> None:
    """build_golden 写出的 Golden 必须带 source_image_path，供后续替换检测。"""
    from halcon_mcp.runtime import tools as runtime_tools

    image = tmp_path / "test img.png"
    image.write_bytes(b"image-bytes")
    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(_field(), []), runs_dir=tmp_path / "runs"
    )
    payload = runtime_tools.build_golden(
        ctx, str(image), output_path=str(tmp_path / "golden.json")
    )
    assert payload["ok"] is True
    stored = json.loads((tmp_path / "golden.json").read_text(encoding="utf-8"))
    assert stored["source_image_path"] == str(image)
    assert stored["source_image_sha256"] == hashlib.sha256(b"image-bytes").hexdigest()


def test_cli_sweep_passes_image_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI ``--image`` 与 MCP 走同一实现（不复制逻辑）。"""
    from halcon_mcp.cli import main as cli_main
    from halcon_mcp.runtime import tools as runtime_tools

    captured: dict[str, Any] = {}

    def spy(ctx, script, grid, **kwargs):
        captured.update(kwargs)
        return {"ok": True, "sweep_id": "s", "entries": [], "selection": {}, "summary": {}}

    monkeypatch.setattr(runtime_tools, "sweep_parameters", spy)
    parser = cli_main.build_parser()
    args = parser.parse_args(
        [
            "runtime", "sweep", str(tmp_path / "coin.hdev"),
            "--grid", 'DynOffset={"values":[5]}',
            "--image", str(tmp_path / "source.png"),
        ]
    )
    cli_main._cmd_runtime_experiment(object(), args)
    assert captured["image_path"] == str(tmp_path / "source.png")


# ---------------------------------------------------------------------------
# 7. 输入来源分级（P1：声明 A、实际执行 B）
# ---------------------------------------------------------------------------


def _tagged(path: str, sha: str, source: str) -> dict[str, Any]:
    return {**_input(path, sha), "source": source}


def test_declared_only_input_cannot_yield_matched() -> None:
    """调用方声明 ≠ 脚本真的读过：仅 declared 证据必须降为 unverified。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(_tagged("c:/data/a.png", SHA_A, runtime_contract.INPUT_SOURCE_DECLARED),),
        source_image_path="c:/data/a.png",
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == ec.IDENTITY_REASON_DECLARED_NOT_BOUND
    assert identity.actual_sha256 == ""
    assert identity.actual_path == ""
    # 声明的指纹仍要如实披露，便于调用方补绑定
    assert identity.expected_sha256 == SHA_A


def test_static_literal_input_cannot_yield_matched() -> None:
    """静态字面量只是 best_effort 候选：可能在 if(false) 里，不能证明执行读过它。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(_static("a.png", SHA_A),),
        source_image_path="a.png",
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == ec.IDENTITY_REASON_INPUT_NOT_BOUND
    assert identity.actual_path == ""


def test_iconic_input_counts_as_binding_evidence() -> None:
    """Procedure 图标输入（Worker 回执 applied_iconic_inputs）才算执行绑定。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(_bound("a.png", SHA_A),),
    )
    assert identity.status == ec.IDENTITY_MATCHED
    assert identity.actual_path == "a.png"


def test_static_pointing_elsewhere_stays_unverified_not_conflict() -> None:
    """声明 A、静态发现只见到 B：没有执行绑定，不得升级成冲突。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(
            _static("c:/data/b.png", SHA_B),
            _tagged("c:/data/a.png", SHA_A, runtime_contract.INPUT_SOURCE_DECLARED),
        ),
        source_image_path="c:/data/a.png",
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.error is None
    # 声明的 A 只有 declared 证据 → 报 declared_not_bound；B 作为候选如实披露
    assert identity.reason_kind == ec.IDENTITY_REASON_DECLARED_NOT_BOUND
    assert {item["path"] for item in identity.candidates} == {"c:/data/b.png", "c:/data/a.png"}


def test_bound_input_elsewhere_is_conflict() -> None:
    """声明 A、实际加载的是 B：这才是可判定的明确冲突。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(
            _bound("c:/data/b.png", SHA_B),
            _tagged("c:/data/a.png", SHA_A, runtime_contract.INPUT_SOURCE_DECLARED),
        ),
        source_image_path="c:/data/a.png",
    )
    assert identity.status == ec.IDENTITY_CONFLICT
    error = identity.error or {}
    assert error["code"] == ec.ERROR_IMAGE_IDENTITY_CONFLICT
    assert error["field"] == "source_image_path"
    assert error["expected"] == "c:/data/a.png"
    assert error["actual"] == "c:/data/b.png"
    assert identity.actual_sha256 == SHA_B


def test_declared_only_mismatch_is_not_reported_as_conflict() -> None:
    """只有声明项时无法证明实际读了别的图，不得升级成冲突（保持 unverified）。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(_tagged("c:/data/a.png", SHA_B, runtime_contract.INPUT_SOURCE_DECLARED),),
        source_image_path="c:/data/a.png",
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == ec.IDENTITY_REASON_DECLARED_NOT_BOUND
    assert identity.error is None


def test_legacy_inputs_without_source_are_downgraded_to_unverified() -> None:
    """旧 run.json 没有 source：字段仍可读，但没有执行绑定证据 → UNVERIFIED。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(_input("legacy.png", SHA_A),),
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == ec.IDENTITY_REASON_INPUT_NOT_BOUND
    assert identity.expected_sha256 == SHA_A
    assert identity.actual_sha256 == ""


def test_legacy_summary_only_sha_is_downgraded_to_unverified() -> None:
    """仅 image_sha256 的旧汇总视图：保留可读性，同样收敛为 UNVERIFIED。"""
    metrics = ec.RunMetrics(
        status="ok", count=16, shapes=tuple(_field()), image_sha256=SHA_A
    )
    verdict = ec.evaluate_against_golden(metrics, _formal_golden())
    assert verdict.image_identity == ec.IDENTITY_UNVERIFIED
    assert verdict.acceptance == ec.ACCEPTANCE_UNVERIFIED
    assert verdict.identity is not None
    assert verdict.identity.reason_kind == ec.IDENTITY_REASON_INPUT_NOT_BOUND


def test_verdict_downgrades_declared_only_binding_to_unverified() -> None:
    """判定层必须跟着降级：declared-only 不得产出 precision。"""
    verdict = ec.evaluate_against_golden(
        _metrics([_tagged("a.png", SHA_A, runtime_contract.INPUT_SOURCE_DECLARED)]),
        _formal_golden(),
        source_image_path="a.png",
    )
    assert verdict.acceptance == ec.ACCEPTANCE_UNVERIFIED
    assert verdict.image_identity == ec.IDENTITY_UNVERIFIED
    assert verdict.identity is not None
    assert verdict.identity.reason_kind == ec.IDENTITY_REASON_DECLARED_NOT_BOUND


def test_content_changed_during_run_downgrades_to_unverified() -> None:
    """执行期间同路径内容被换掉：事后指纹不能代表执行时加载的那份。"""
    changed = {
        **_bound("c:/data/a.png", SHA_B),  # 事后读到 B
        "sha256_before": SHA_A,  # 执行前是 A
        "content_changed": True,
    }
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(changed,),
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == ec.IDENTITY_REASON_CONTENT_CHANGED
    assert identity.actual_sha256 == ""


def test_content_changed_keeps_both_fingerprints_in_candidates() -> None:
    """两份指纹都要留下，否则复查时无法判断差异来自哪一端。"""
    changed = {
        **_bound("c:/data/a.png", SHA_B),
        "sha256_before": SHA_A,
        "content_changed": True,
    }
    identity = ec.resolve_image_identity(
        golden=_formal_golden(), input_images=(changed,)
    )
    entry = identity.candidates[0]
    assert entry["sha256"] == SHA_B
    assert entry["sha256_before"] == SHA_A
    assert entry["content_changed"] is True


def test_stable_fingerprint_keeps_binding_evidence() -> None:
    """执行前后指纹一致时绑定证据不受影响（正常路径不能被时序检查误伤）。"""
    identity = ec.resolve_image_identity(
        golden=_formal_golden(), input_images=(_bound("c:/data/a.png", SHA_A),)
    )
    assert identity.status == ec.IDENTITY_MATCHED
    assert identity.actual_sha256 == SHA_A


def test_iconic_without_before_fingerprint_is_stability_unproven() -> None:
    """中间版本落过 source=iconic_input 但只有事后哈希：可读，但不得 matched。"""
    legacy_iconic = {
        **_input("c:/data/a.png", SHA_A),
        "source": runtime_contract.INPUT_SOURCE_ICONIC,
    }
    identity = ec.resolve_image_identity(
        golden=_formal_golden(), input_images=(legacy_iconic,)
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == ec.IDENTITY_REASON_STABILITY_UNPROVEN
    assert identity.actual_sha256 == ""


def test_iconic_with_null_before_fingerprint_is_stability_unproven() -> None:
    """显式 null 的前指纹同样是「没证据」，不能当成稳定。"""
    null_before = {
        **_input("c:/data/a.png", SHA_A),
        "source": runtime_contract.INPUT_SOURCE_ICONIC,
        "sha256_before": None,
        "content_changed": False,
    }
    identity = ec.resolve_image_identity(
        golden=_formal_golden(), input_images=(null_before,)
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == ec.IDENTITY_REASON_STABILITY_UNPROVEN


def test_iconic_with_mismatched_before_fingerprint_is_unverified() -> None:
    """前后指纹不一致（且未标 content_changed）同样不构成稳定证据。"""
    drifting = {
        **_input("c:/data/a.png", SHA_B),
        "source": runtime_contract.INPUT_SOURCE_ICONIC,
        "sha256_before": SHA_A,
    }
    identity = ec.resolve_image_identity(
        golden=_formal_golden(), input_images=(drifting,)
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    # 有图标输入记录 → 走「稳定性未证」而不是普通缺绑定
    assert identity.reason_kind == ec.IDENTITY_REASON_STABILITY_UNPROVEN


def test_hash_inputs_tags_sources_and_prefers_strongest_evidence(tmp_path: Path) -> None:
    """同一路径被声明又被字面量发现时合并成一条，取最强证据（static）。"""
    from halcon_mcp.runtime import contract

    image = tmp_path / "same.png"
    image.write_bytes(b"same-bytes")
    entries = contract.hash_inputs(
        [
            (image, contract.INPUT_SOURCE_DECLARED),
            (image, contract.INPUT_SOURCE_STATIC),
        ]
    )
    assert len(entries) == 1
    assert entries[0]["source"] == contract.INPUT_SOURCE_STATIC
    assert entries[0]["sha256"] == contract.file_sha256(image)


def test_hash_inputs_keeps_per_file_source(tmp_path: Path) -> None:
    """不同文件各自保留来源；声明项不会因为排在前面就顶替静态项。"""
    from halcon_mcp.runtime import contract

    declared = tmp_path / "declared.png"
    declared.write_bytes(b"declared")
    literal = tmp_path / "literal.png"
    literal.write_bytes(b"literal")
    entries = contract.hash_inputs(
        [
            (declared, contract.INPUT_SOURCE_DECLARED),
            (literal, contract.INPUT_SOURCE_STATIC),
        ]
    )
    by_name = {Path(item["path"]).name: item["source"] for item in entries}
    assert by_name == {"declared.png": "declared", "literal.png": "static"}



def test_unrelated_declared_input_changed_does_not_poison_stable_binding() -> None:
    """只有**本次要判定的候选**在运行期变化才降级；无关 declared 输入变化不牵连。"""
    stable = _bound("c:/data/source.png", SHA_A)
    collateral = {
        **_input("c:/data/sidecar.txt", SHA_C),
        "source": runtime_contract.INPUT_SOURCE_DECLARED,
        "sha256_before": SHA_B,
        "content_changed": True,
    }
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(stable, collateral),
        source_image_path="c:/data/source.png",
    )
    assert identity.status == ec.IDENTITY_MATCHED
    assert identity.actual_sha256 == SHA_A
    assert identity.error is None


def test_compare_runs_reports_conflict_as_explicit_error(tmp_path: Path) -> None:
    """compare 的冲突同样要 ok=false + 结构化 error，且保留 verdicts 与证据。"""
    runs_dir = tmp_path / "runs"
    shapes = _field()
    for run_id in ("run_a", "run_b"):
        run_dir = runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "run.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": "ok",
                    "exit_status": 0,
                    "script_sha256": SHA_C,
                    "source_unchanged": True,
                    "inputs": [_bound("other.png", SHA_B)],
                    "variables": {
                        "CoinCount": {"items": [16], "length": 1},
                        "Area": {"items": [s.area for s in shapes], "length": 16},
                        "Row": {"items": [s.row for s in shapes], "length": 16},
                        "Column": {"items": [s.column for s in shapes], "length": 16},
                    },
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "shapes.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "count": 16,
                    "shapes": [s.as_dict(include_runs=True) for s in shapes],
                }
            ),
            encoding="utf-8",
        )
    result = sweep_mod.compare_runs(
        _IdentityController(shapes, []),
        sweep_mod.CompareRequest(run_ids=("run_a", "run_b"), golden=_formal_golden()),
        runs_dir=runs_dir,
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "image_identity_conflict"
    # 拒绝但不丢历史：verdicts / identity 仍在
    assert len(result["verdicts"]) == 2
    assert result["identity"]["status"] == ec.IDENTITY_CONFLICT


def test_compare_runs_ships_artifacts_split(tmp_path: Path) -> None:
    """AC4：compare 落盘证据同样区分原图 / 显示图 / 派生材料。"""
    runs_dir = tmp_path / "runs"
    shapes = _field()
    for run_id in ("run_a", "run_b"):
        run_dir = runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "run.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": "ok",
                    "exit_status": 0,
                    "script_sha256": SHA_C,
                    "source_unchanged": True,
                    "inputs": [_bound("source.png", SHA_A)],
                    "variables": {
                        "CoinCount": {"items": [16], "length": 1},
                        "Area": {"items": [s.area for s in shapes], "length": 16},
                        "Row": {"items": [s.row for s in shapes], "length": 16},
                        "Column": {"items": [s.column for s in shapes], "length": 16},
                    },
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "shapes.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "count": 16,
                    "shapes": [s.as_dict(include_runs=True) for s in shapes],
                }
            ),
            encoding="utf-8",
        )
    evidence_dir = tmp_path / "compare-evidence"
    result = sweep_mod.compare_runs(
        _IdentityController(shapes, []),
        sweep_mod.CompareRequest(
            run_ids=("run_a", "run_b"),
            golden=_formal_golden(),
            image_path=tmp_path / "source.png",
            evidence_dir=evidence_dir,
        ),
        runs_dir=runs_dir,
    )
    artifacts = result["artifacts"]
    assert artifacts["display"] == []
    roles = {item["role"] for item in artifacts["originals"]}
    assert "source_image" in roles
    run_inputs = [item for item in artifacts["originals"] if item["role"] == "run_input"]
    assert run_inputs and run_inputs[0]["sha256"] == SHA_A
    assert run_inputs[0]["source"] == runtime_contract.INPUT_SOURCE_ICONIC
    derived_roles = {item["role"] for item in artifacts["derived"]}
    assert "compare_json" in derived_roles
    stored = json.loads(Path(result["evidence"]["path"]).read_text(encoding="utf-8"))
    assert stored["artifacts"]["originals"] == artifacts["originals"]


def test_evidence_source_image_matches_resolved_run_input_path(tmp_path: Path) -> None:
    """证据里的 ``source_image`` 必须认得出「同一文件的另一种写法」。

    真实运行时 ``input_images[].path`` 是 Worker ``resolve()`` 过的绝对路径，
    而 ``image_path`` 参数只做 ``expanduser()``；两者字符串不同却是同一个文件。
    匹配不上就会退化成 ``sha256=None`` + ``source=declared``，把已读取的原图
    误标成「只是声明」。
    """
    source = tmp_path / "source.png"
    source.write_bytes(b"image-bytes")
    absolute = str(source.resolve())
    shapes = _field()
    controller = _IdentityController(
        shapes, [_bound(absolute, SHA_A)], runs_dir=tmp_path / "runs"
    )
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden=_formal_golden(),
            # 故意用未 resolve 的形态传进来
            image_path=Path(str(source)),
            evidence_dir=tmp_path / "evidence",
            include_overlay=False,
        ),
    )
    originals = {item["role"]: item for item in result["artifacts"]["originals"]}
    # 磁盘上有这个文件，指纹按磁盘取（与运行记录里的观测项同值）
    assert originals["source_image"]["sha256"] == hashlib.sha256(b"image-bytes").hexdigest()
    assert originals["source_image"]["sha256_source"] == "disk"
    # 来源跟随运行记录（图标输入），而不是被降级成 declared
    assert originals["source_image"]["source"] == runtime_contract.INPUT_SOURCE_ICONIC
    # 同一路径不得在 originals 里出现两次
    paths = [item["path"] for item in result["artifacts"]["originals"]]
    assert len(paths) == len({str(Path(p).resolve()) for p in paths})


def test_mcp_sweep_matched_same_image_reaches_precision(tmp_path: Path) -> None:
    """公开 MCP 的正向路径：同图 + 绑定证据 → matched，且可给出 precision。

    其余公开用例覆盖 conflict / declared / ambiguous / replaced，这里补上
    「同图确实能通过」的一条，避免整套测试只证明「什么都过不了」。
    """
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server

    image = tmp_path / "source.png"
    image.write_bytes(b"image-bytes")
    actual = hashlib.sha256(b"image-bytes").hexdigest()
    shapes = _field()
    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(
            shapes, [_bound(str(image.resolve()), actual)], runs_dir=tmp_path / "runs"
        ),
        runs_dir=tmp_path / "runs",
    )
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": _formal_golden(source_image_sha256=actual).as_dict(
                include_runs=True
            ),
            "image_path": str(image),
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True
    assert payload["identity"]["status"] == ec.IDENTITY_MATCHED
    assert payload["identity"]["conflict_entries"] == 0
    entry = payload["entries"][0]
    assert entry["identity"]["status"] == ec.IDENTITY_MATCHED
    assert entry["identity"]["actual_sha256"] == actual
    assert entry["acceptance"] == ec.ACCEPTANCE_PRECISION
    assert payload["selection"]["acceptance"] == ec.ACCEPTANCE_PRECISION


def test_two_iconic_inputs_where_one_is_unstable_stays_unverified() -> None:
    """A 稳定 + B 也是 iconic 但执行期间被改写：无映射时必须 UNVERIFIED。

    ``binding`` 只收「稳定」的项，若据此判断「只有一个绑定输入」就会把 A 当成
    唯一输入并 matched，而实际这次执行有两条图标输入、其中一条读的是哪份内容
    无法事后断定——这正是多图歧义，不能被稳定性过滤悄悄抹掉。
    """
    stable_a = _bound("c:/data/a.png", SHA_A)
    unstable_b = {
        **_bound("c:/data/b.png", SHA_B),
        "sha256_before": SHA_C,
        "content_changed": True,
    }
    identity = ec.resolve_image_identity(
        golden=_formal_golden(), input_images=(stable_a, unstable_b)
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.actual_sha256 == ""
    assert identity.reason_kind in {
        ec.IDENTITY_REASON_AMBIGUOUS,
        ec.IDENTITY_REASON_CONTENT_CHANGED,
        ec.IDENTITY_REASON_STABILITY_UNPROVEN,
    }


def test_two_iconic_inputs_where_one_lacks_before_fingerprint_stays_unverified() -> None:
    """A 稳定 + B 是 iconic 但缺执行前指纹：同样不得判成单图 matched。"""
    stable_a = _bound("c:/data/a.png", SHA_A)
    no_before_b = {
        **_input("c:/data/b.png", SHA_B),
        "source": runtime_contract.INPUT_SOURCE_ICONIC,
    }
    identity = ec.resolve_image_identity(
        golden=_formal_golden(), input_images=(stable_a, no_before_b)
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == ec.IDENTITY_REASON_STABILITY_UNPROVEN


def test_explicit_mapping_to_stable_input_matches_despite_unstable_other() -> None:
    """显式映射到稳定的 A 时允许 matched；B 的不稳定只如实披露，不牵连结论。"""
    stable_a = _bound("c:/data/a.png", SHA_A)
    unstable_b = {
        **_bound("c:/data/b.png", SHA_B),
        "sha256_before": SHA_C,
        "content_changed": True,
    }
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(stable_a, unstable_b),
        source_image_path="c:/data/a.png",
    )
    assert identity.status == ec.IDENTITY_MATCHED
    assert identity.actual_sha256 == SHA_A


def test_explicit_mapping_to_unstable_iconic_reports_stability_not_absence() -> None:
    """显式映射到 B，而 B 是 iconic 但缺前指纹：披露稳定性未证，不说 B 没加载。"""
    stable_a = _bound("c:/data/a.png", SHA_A)
    no_before_b = {
        **_input("c:/data/b.png", SHA_A),
        "source": runtime_contract.INPUT_SOURCE_ICONIC,
    }
    identity = ec.resolve_image_identity(
        golden=_formal_golden(),
        input_images=(stable_a, no_before_b),
        source_image_path="c:/data/b.png",
    )
    assert identity.status == ec.IDENTITY_UNVERIFIED
    assert identity.reason_kind == ec.IDENTITY_REASON_STABILITY_UNPROVEN
    # 绝不能报成「声明的图没被执行」——B 确实被加载了，只是稳定性没证据
    assert identity.error is None


def test_compare_artifacts_point_to_the_file_actually_written(tmp_path: Path) -> None:
    """derived 里的 compare 路径必须是真正写出来的那份，且与回执一致。"""
    runs_dir = tmp_path / "runs"
    shapes = _field()
    for run_id in ("run_a", "run_b"):
        run_dir = runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "run.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": "ok",
                    "exit_status": 0,
                    "script_sha256": SHA_C,
                    "source_unchanged": True,
                    "inputs": [_bound("source.png", SHA_A)],
                    "variables": {
                        "CoinCount": {"items": [16], "length": 1},
                        "Area": {"items": [s.area for s in shapes], "length": 16},
                        "Row": {"items": [s.row for s in shapes], "length": 16},
                        "Column": {"items": [s.column for s in shapes], "length": 16},
                    },
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "shapes.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "count": 16,
                    "shapes": [s.as_dict(include_runs=True) for s in shapes],
                }
            ),
            encoding="utf-8",
        )
    result = sweep_mod.compare_runs(
        _IdentityController(shapes, []),
        sweep_mod.CompareRequest(
            run_ids=("run_a", "run_b"),
            golden=_formal_golden(),
            image_path=tmp_path / "source.png",
            evidence_dir=tmp_path / "evidence",
        ),
        runs_dir=runs_dir,
    )
    derived = {item["role"]: item for item in result["artifacts"]["derived"]}
    written = result["evidence"]["path"]
    assert derived["compare_json"]["path"] == written
    assert Path(written).is_file()
    # 外部摘要字段（evidence.sha256）是本服务既有惯例：写盘后回传文件 SHA-256。
    assert result["evidence"]["sha256"] == hashlib.sha256(
        Path(written).read_bytes()
    ).hexdigest()
    # artifacts 里的文件项指向「正在写的这份文件」，它不能包含自身摘要：
    # 该字段保持 null，磁盘与内存因此逐字段相同。
    assert derived["compare_json"]["sha256"] is None
    stored = json.loads(Path(written).read_text(encoding="utf-8"))
    assert stored["artifacts"] == result["artifacts"]
    # 磁盘与内存逐字段一致；唯一例外是「写盘后才存在」的外部摘要字段。
    assert {
        key: value for key, value in stored["evidence"].items() if key != "sha256"
    } == {key: value for key, value in result["evidence"].items() if key != "sha256"}
    assert "sha256" not in stored["evidence"]
    assert result["evidence"]["sha256"]
    # shapes.json 确实来自磁盘，登记路径必须存在
    assert Path(derived["shapes_json"]["path"]).is_file()
    assert derived["shapes_json"]["sha256"] == hashlib.sha256(
        Path(derived["shapes_json"]["path"]).read_bytes()
    ).hexdigest()


def test_compare_artifacts_omit_derived_when_nothing_is_written(tmp_path: Path) -> None:
    """没有 evidence_dir 时不产出 compare 文件，derived 里也不能凭空出现路径。"""
    runs_dir = tmp_path / "runs"
    shapes = _field()
    for run_id in ("run_a", "run_b"):
        run_dir = runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "run.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": "ok",
                    "exit_status": 0,
                    "script_sha256": SHA_C,
                    "source_unchanged": True,
                    "inputs": [_bound("source.png", SHA_A)],
                    "variables": {
                        "CoinCount": {"items": [16], "length": 1},
                        "Area": {"items": [s.area for s in shapes], "length": 16},
                        "Row": {"items": [s.row for s in shapes], "length": 16},
                        "Column": {"items": [s.column for s in shapes], "length": 16},
                    },
                }
            ),
            encoding="utf-8",
        )
    result = sweep_mod.compare_runs(
        _IdentityController(shapes, []),
        sweep_mod.CompareRequest(
            run_ids=("run_a", "run_b"),
            golden=_formal_golden(),
            image_path=tmp_path / "source.png",
        ),
        runs_dir=runs_dir,
    )
    roles = {item["role"] for item in result["artifacts"]["derived"]}
    assert "compare_json" not in roles
    assert "shapes_json" not in roles
    assert "evidence" not in result


def test_evidence_source_image_backfills_when_also_declared(tmp_path: Path) -> None:
    """image_path 同时出现在 input_paths 时，去重分支也要回填真实来源与指纹。"""
    source = tmp_path / "source.png"
    source.write_bytes(b"image-bytes")
    actual = hashlib.sha256(b"image-bytes").hexdigest()
    shapes = _field()
    controller = _IdentityController(
        shapes, [_bound(str(source.resolve()), actual)], runs_dir=tmp_path / "runs"
    )
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden=_formal_golden(source_image_sha256=actual),
            image_path=source,
            input_paths=(source,),
            evidence_dir=tmp_path / "evidence",
            include_overlay=False,
        ),
    )
    source_entries = [
        item for item in result["artifacts"]["originals"] if item["role"] == "source_image"
    ]
    assert len(source_entries) == 1
    entry = source_entries[0]
    assert entry["sha256"] == actual
    assert entry["sha256_source"] == "disk"
    # 运行确实读过它，就不能只留 declared
    assert entry["source"] == runtime_contract.INPUT_SOURCE_ICONIC


def _write_compare_runs(runs_dir: Path, shapes: list[ec.Shape], inputs: list[dict[str, Any]]) -> tuple[str, str]:
    """在磁盘上造两个可比较的 run（run.json + shapes.json）。"""
    ids: list[str] = []
    for run_id in ("run_a", "run_b"):
        run_dir = runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "run.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": "ok",
                    "exit_status": 0,
                    "script_sha256": SHA_C,
                    "source_unchanged": True,
                    "inputs": inputs,
                    "variables": {
                        "CoinCount": {"items": [16], "length": 1},
                        "Area": {"items": [s.area for s in shapes], "length": 16},
                        "Row": {"items": [s.row for s in shapes], "length": 16},
                        "Column": {"items": [s.column for s in shapes], "length": 16},
                    },
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "shapes.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "count": 16,
                    "shapes": [s.as_dict(include_runs=True) for s in shapes],
                }
            ),
            encoding="utf-8",
        )
        ids.append(run_id)
    return ids[0], ids[1]


def test_mcp_compare_source_image_keeps_run_evidence(tmp_path: Path) -> None:
    """公开 MCP：显式 image_path 命中同路径 run 输入时，必须保留执行来源与指纹。

    该路径已被 run 实际读取（``source=iconic_input``），若证据清单写死
    ``declared``/``disk``，就把「已读取的原图」降级成「只是声明」。
    """
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server

    image = tmp_path / "source.png"
    image.write_bytes(b"image-bytes")
    actual = hashlib.sha256(b"image-bytes").hexdigest()
    shapes = _field()
    runs_dir = tmp_path / "runs"
    run_a, run_b = _write_compare_runs(
        runs_dir, shapes, [_bound(str(image.resolve()), actual)]
    )
    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(shapes, []), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": [run_a, run_b],
            "golden": _formal_golden(source_image_sha256=actual).as_dict(
                include_runs=True
            ),
            "image_path": str(image),
            "evidence_dir": str(tmp_path / "evidence"),
        },
    )
    assert payload["ok"] is True
    originals = {
        item["role"]: item for item in payload["artifacts"]["originals"]
    }
    source = originals["source_image"]
    assert source["source"] == runtime_contract.INPUT_SOURCE_ICONIC
    assert source["sha256"] == actual
    # 同路径不得再以 run_input 重复出现
    assert not [
        item
        for item in payload["artifacts"]["originals"]
        if item["role"] == "run_input"
        and Path(str(item["path"])).resolve() == image.resolve()
    ]
    # 落盘与回执的 artifacts 一致（排除写盘后才有的外部摘要字段）
    stored = json.loads(
        Path(payload["evidence"]["path"]).read_text(encoding="utf-8")
    )
    assert stored["artifacts"] == payload["artifacts"]


def test_mcp_compare_source_image_discloses_when_run_never_read_it(tmp_path: Path) -> None:
    """run 没有读过该路径时，来源必须如实标成 declared，不冒充执行证据。"""
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server

    image = tmp_path / "source.png"
    image.write_bytes(b"image-bytes")
    actual = hashlib.sha256(b"image-bytes").hexdigest()
    shapes = _field()
    runs_dir = tmp_path / "runs"
    run_a, run_b = _write_compare_runs(
        runs_dir, shapes, [_bound(str(tmp_path / "other.png"), SHA_B)]
    )
    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(shapes, []), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": [run_a, run_b],
            "golden": _formal_golden(source_image_sha256=actual).as_dict(
                include_runs=True
            ),
            "image_path": str(image),
            "evidence_dir": str(tmp_path / "evidence"),
        },
    )
    source = next(
        item
        for item in payload["artifacts"]["originals"]
        if item["role"] == "source_image"
    )
    assert source["source"] == runtime_contract.INPUT_SOURCE_DECLARED
    assert source["sha256"] == actual
    assert source["sha256_source"] == "disk"


def test_mcp_sweep_source_image_backfills_when_also_declared(tmp_path: Path) -> None:
    """公开 MCP：sweep 的 image_path 同时出现在 input_paths 时，去重分支要回填。

    与 ``test_evidence_source_image_backfills_when_also_declared`` 同一行为，但走
    ``sweep_parameters`` handler（预先约定的公开接口），并核对落盘与回执一致。
    """
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server

    source = tmp_path / "source.png"
    source.write_bytes(b"image-bytes")
    actual = hashlib.sha256(b"image-bytes").hexdigest()
    shapes = _field()
    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(
            shapes, [_bound(str(source.resolve()), actual)], runs_dir=tmp_path / "runs"
        ),
        runs_dir=tmp_path / "runs",
    )
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": _formal_golden(source_image_sha256=actual).as_dict(
                include_runs=True
            ),
            "image_path": str(source),
            "input_paths": [str(source)],
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True
    source_entries = [
        item
        for item in payload["artifacts"]["originals"]
        if item["role"] == "source_image"
    ]
    assert len(source_entries) == 1
    entry = source_entries[0]
    assert entry["sha256"] == actual
    assert entry["sha256_source"] == "disk"
    assert entry["source"] == runtime_contract.INPUT_SOURCE_ICONIC
    stored = json.loads(
        (Path(payload["evidence"]["dir"]) / "sweep.json").read_text(encoding="utf-8")
    )
    assert stored["artifacts"] == payload["artifacts"]


def _mcp_compare_payload(
    tmp_path: Path, inputs: list[dict[str, Any]], *, image_path: str | None = None
) -> dict[str, Any]:
    """用公开 ``compare_runs`` handler 跑一次两 run 比较。"""
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _field()
    runs_dir = tmp_path / "runs"
    run_a, run_b = _write_compare_runs(runs_dir, shapes, inputs)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_IdentityController(shapes, []), runs_dir=runs_dir
    )
    arguments: dict[str, Any] = {
        "run_ids": [run_a, run_b],
        "golden": _formal_golden().as_dict(include_runs=True),
    }
    if image_path is not None:
        arguments["image_path"] = image_path
    return _mcp_call(create_server(ctx), "compare_runs", arguments)


def _multi_iconic_inputs(b_state: str) -> list[dict[str, Any]]:
    """A 稳定绑定 + B 也是 iconic，但稳定性状态由 ``b_state`` 决定。"""
    stable_a = _bound(str(Path("a.png").resolve()), SHA_A)
    if b_state == "changed":
        unstable_b = {
            **_bound(str(Path("b.png").resolve()), SHA_B),
            "sha256_before": SHA_C,
            "content_changed": True,
        }
    elif b_state == "missing_before":
        unstable_b = {
            **_input(str(Path("b.png").resolve()), SHA_B),
            "source": runtime_contract.INPUT_SOURCE_ICONIC,
        }
    elif b_state == "null_before":
        unstable_b = {
            **_input(str(Path("b.png").resolve()), SHA_B),
            "source": runtime_contract.INPUT_SOURCE_ICONIC,
            "sha256_before": None,
        }
    else:  # wrong_before
        unstable_b = {
            **_input(str(Path("b.png").resolve()), SHA_B),
            "source": runtime_contract.INPUT_SOURCE_ICONIC,
            "sha256_before": SHA_C,
        }
    return [stable_a, unstable_b]


@pytest.mark.parametrize("b_state", ["changed", "missing_before", "null_before", "wrong_before"])
def test_mcp_compare_two_iconic_without_mapping_stays_unverified(
    tmp_path: Path, b_state: str
) -> None:
    """公开 MCP 多图回归：A 稳定 + B 不稳定，无映射必须 UNVERIFIED。

    这四条覆盖 B 的四种不稳定形态；任一形态都不能被稳定性过滤掉后当成单图 matched。
    """
    payload = _mcp_compare_payload(tmp_path, _multi_iconic_inputs(b_state))
    assert payload["identity"]["status"] == ec.IDENTITY_UNVERIFIED, payload.get("error")
    for verdict in payload["verdicts"]:
        assert verdict["identity"]["status"] == ec.IDENTITY_UNVERIFIED
        assert verdict["identity"]["actual_sha256"] == ""
        assert verdict["identity"]["reason_kind"] in {
            ec.IDENTITY_REASON_AMBIGUOUS,
            ec.IDENTITY_REASON_CONTENT_CHANGED,
            ec.IDENTITY_REASON_STABILITY_UNPROVEN,
        }


def test_mcp_compare_two_iconic_mapped_to_stable_a_matches(tmp_path: Path) -> None:
    """公开 MCP 多图回归：显式映射到稳定的 A 允许 matched。"""
    payload = _mcp_compare_payload(
        tmp_path,
        _multi_iconic_inputs("changed"),
        image_path=str(Path("a.png").resolve()),
    )
    assert payload["ok"] is True
    assert payload["identity"]["status"] == ec.IDENTITY_MATCHED
    for verdict in payload["verdicts"]:
        assert verdict["identity"]["status"] == ec.IDENTITY_MATCHED
        assert verdict["identity"]["actual_sha256"] == SHA_A


def test_mcp_compare_two_iconic_mapped_to_unstable_b_stays_unverified(
    tmp_path: Path,
) -> None:
    """公开 MCP 多图回归：显式映射到不稳定的 B 是 UNVERIFIED，不误报 conflict。"""
    payload = _mcp_compare_payload(
        tmp_path,
        _multi_iconic_inputs("missing_before"),
        image_path=str(Path("b.png").resolve()),
    )
    assert payload["ok"] is True
    assert payload["identity"]["status"] == ec.IDENTITY_UNVERIFIED
    for verdict in payload["verdicts"]:
        identity = verdict["identity"]
        assert identity["status"] == ec.IDENTITY_UNVERIFIED
        assert identity["reason_kind"] == ec.IDENTITY_REASON_STABILITY_UNPROVEN
        assert identity.get("error") is None


def test_mcp_compare_unrelated_declared_change_does_not_break_mapping(
    tmp_path: Path,
) -> None:
    """公开 MCP 回归：无关 declared 输入在运行期变化，不影响已映射的稳定绑定。"""
    stable_a = _bound(str(Path("a.png").resolve()), SHA_A)
    collateral = {
        **_input(str(Path("sidecar.txt").resolve()), SHA_C),
        "source": runtime_contract.INPUT_SOURCE_DECLARED,
        "sha256_before": SHA_B,
        "content_changed": True,
    }
    payload = _mcp_compare_payload(
        tmp_path,
        [stable_a, collateral],
        image_path=str(Path("a.png").resolve()),
    )
    assert payload["ok"] is True
    assert payload["identity"]["status"] == ec.IDENTITY_MATCHED
