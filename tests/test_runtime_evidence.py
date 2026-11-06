"""Ticket #10：证据保留与磁盘不足处理（ADR-0006 T10）。

测试策略：核心验收走**公开边界**（Runtime MCP 工具、CLI 子命令），纯逻辑部分
（空间阈值与清理计划）直接测公开函数。故障注入只用**可控输入**：
空间不足用「阈值大于实际余量」制造，写入故障用显式测试开关制造，
不填盘、不删他人证据、不改 ACL。
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import sys
import time
from pathlib import Path

import pytest

from halcon_mcp.runtime import evidence

MIB = 1024 * 1024
# 不存在的 PID：Windows 上 OpenProcess 返回 ERROR_INVALID_PARAMETER(87) → dead。
_DEAD_PID = 0x7FFF_FFFE


# ---------------------------------------------------------------------------
# 1. 空间阈值策略（公开 policy 接口）
# ---------------------------------------------------------------------------


def test_space_check_reports_shortfall_with_both_numbers(tmp_path: Path) -> None:
    """余量低于阈值时必须给出结构化拒绝，并同时披露实际余量与阈值。"""
    policy = evidence.EvidencePolicy(min_free_bytes=10**15)

    error = evidence.check_space(tmp_path, policy)

    assert error is not None
    assert error["ok"] is False
    assert error["kind"] == "disk_space_insufficient"
    assert error["min_free_bytes"] == 10**15
    assert 0 <= error["free_bytes"] < 10**15
    assert error["path"] == str(tmp_path)
    assert error["recovery"]


def test_space_check_passes_when_threshold_is_met(tmp_path: Path) -> None:
    assert evidence.check_space(tmp_path, evidence.EvidencePolicy(min_free_bytes=1)) is None


def test_policy_defaults_to_256_mib() -> None:
    assert evidence.EvidencePolicy().min_free_bytes == 256 * MIB


def test_policy_reads_threshold_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", str(123456789))
    assert evidence.policy_from_env().min_free_bytes == 123456789


def test_policy_ignores_invalid_env_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "not-a-number")
    policy = evidence.policy_from_env()
    assert policy.min_free_bytes == 256 * MIB
    assert "HALCON_MCP_MIN_FREE_BYTES" in (policy.note or "")


# ---------------------------------------------------------------------------
# 2. 所有权记录：写入中 / 已结束 / 无法判定
# ---------------------------------------------------------------------------


def test_active_record_is_protected_from_cleanup(tmp_path: Path) -> None:
    record = tmp_path / "run_active"
    record.mkdir()
    evidence.mark_active(record, run_id="run_active")

    plan = evidence.plan_cleanup(record)

    assert plan["ok"] is True
    assert plan["entries"][0]["state"] == "refused"
    assert plan["entries"][0]["reason"] == "owner_active"
    assert plan["entries"][0]["deletable"] is False
    assert record.is_dir()


def test_settled_record_is_cleanable(tmp_path: Path) -> None:
    record = _settled_record(tmp_path, "run_done")

    plan = evidence.plan_cleanup(record)

    assert plan["entries"][0]["state"] == "cleanable"
    assert plan["entries"][0]["deletable"] is True
    assert plan["entries"][0]["files"] == 2, "sweep.json + candidate_01.png；owner.json 不算证据材料"
    assert [item["path"] for item in plan["entries"][0]["manifest"]] == [
        "images/candidate_01.png",
        "sweep.json",
    ]
    assert plan["total_bytes"] > 0


def test_missing_owner_file_is_refused_conservatively(tmp_path: Path) -> None:
    legacy = tmp_path / "run_legacy"
    legacy.mkdir()
    (legacy / "run.json").write_text("{}", encoding="utf-8")

    plan = evidence.plan_cleanup(legacy)

    assert plan["entries"][0]["deletable"] is False
    assert plan["entries"][0]["reason"] == "owner_unknown"


def test_unreadable_owner_file_is_refused(tmp_path: Path) -> None:
    broken = tmp_path / "run_broken"
    broken.mkdir()
    (broken / evidence.OWNER_FILE).write_text("{not json", encoding="utf-8")

    plan = evidence.plan_cleanup(broken)

    assert plan["entries"][0]["deletable"] is False
    assert plan["entries"][0]["reason"] == "owner_unknown"


def test_active_owner_of_dead_process_still_requires_explicit_force(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = tmp_path / "run_stale"
    record.mkdir()
    evidence.mark_active(record, run_id="run_stale")
    monkeypatch.setattr(evidence, "pid_state", lambda pid: "dead")

    conservative = evidence.plan_cleanup(record)
    assert conservative["entries"][0]["deletable"] is False
    assert conservative["entries"][0]["reason"] == "owner_stale"

    forced = evidence.plan_cleanup(record, force_stale=True)
    assert forced["entries"][0]["deletable"] is True
    assert forced["entries"][0]["reason"] == "owner_stale_forced"


def test_unknown_pid_state_is_refused_even_with_force(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = tmp_path / "run_unknown"
    record.mkdir()
    evidence.mark_active(record, run_id="run_unknown")
    monkeypatch.setattr(evidence, "pid_state", lambda pid: "unknown")

    plan = evidence.plan_cleanup(record, force_stale=True)

    assert plan["entries"][0]["deletable"] is False
    assert plan["entries"][0]["reason"] == "owner_unknown"


# ---------------------------------------------------------------------------
# 3. 清理执行：确认绑定范围 + 删除前重验
# ---------------------------------------------------------------------------


def _settled_record(root: Path, name: str) -> Path:
    """已结束、写入者与 Worker 都已退出的记录（可清理的正常终态）。

    夹具里写入者仍存活（测试进程本身），所以把写入者 PID 指向一个不存在的
    PID：这样测到的是「settled + 双身份都退出」这条路径，而不是写入者保护。
    """
    record = root / name
    (record / "images").mkdir(parents=True)
    (record / "sweep.json").write_text('{"ok": true}', encoding="utf-8")
    (record / "images" / "candidate_01.png").write_bytes(b"png-bytes")
    evidence.mark_active(record, run_id=name)
    owner = evidence.read_owner(record) or {}
    owner["pid"] = _DEAD_PID
    (record / evidence.OWNER_FILE).write_text(json.dumps(owner), encoding="utf-8")
    evidence.mark_settled(record)
    return record


def test_cleanup_requires_matching_fingerprint(tmp_path: Path) -> None:
    record = _settled_record(tmp_path, "sweep_a")
    preview = evidence.plan_cleanup(record)

    rejected = evidence.execute_cleanup(
        record, expected_fingerprint="deadbeef", allowed_roots=(tmp_path,)
    )
    assert rejected["ok"] is False
    assert rejected["error"]["kind"] == "cleanup_scope_changed"
    assert record.is_dir()

    applied = evidence.execute_cleanup(
        record, expected_fingerprint=preview["fingerprint"], allowed_roots=(tmp_path,)
    )
    assert applied["ok"] is True
    assert applied["removed"] == [str(record)]
    assert not record.exists()


def test_cleanup_refuses_when_material_added_after_preview(tmp_path: Path) -> None:
    record = _settled_record(tmp_path, "sweep_b")
    preview = evidence.plan_cleanup(record)
    (record / "images" / "candidate_02.png").write_bytes(b"late-arrival")

    result = evidence.execute_cleanup(
        record, expected_fingerprint=preview["fingerprint"], allowed_roots=(tmp_path,)
    )

    assert result["ok"] is False
    assert result["error"]["kind"] == "cleanup_scope_changed"
    assert (record / "sweep.json").is_file()
    assert (record / "images" / "candidate_02.png").is_file()


def test_cleanup_skips_refused_entries_and_reports_them(tmp_path: Path) -> None:
    done = _settled_record(tmp_path, "sweep_done")
    active = tmp_path / "sweep_active"
    active.mkdir()
    evidence.mark_active(active, run_id="sweep_active")

    preview = evidence.plan_cleanup([done, active])
    result = evidence.execute_cleanup(
        [done, active], expected_fingerprint=preview["fingerprint"], allowed_roots=(tmp_path,)
    )

    assert result["ok"] is True
    assert result["removed"] == [str(done)]
    assert [item["reason"] for item in result["skipped"]] == ["owner_active"]
    assert active.is_dir()


def test_cleanup_rejects_allowed_root_itself(tmp_path: Path) -> None:
    root = tmp_path / "runs_root"
    root.mkdir()
    evidence.mark_active(root, run_id="root")
    evidence.mark_settled(root)

    preview = evidence.plan_cleanup(root)
    result = evidence.execute_cleanup(
        root, expected_fingerprint=preview["fingerprint"], allowed_roots=(root,)
    )

    assert result["ok"] is False
    assert result["error"]["kind"] == "cleanup_target_rejected"
    assert root.is_dir()


def test_cleanup_rejects_target_outside_allowed_root(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    outside.mkdir()
    record = _settled_record(outside, "sweep_outside")
    allowed.mkdir()

    preview = evidence.plan_cleanup(record)
    result = evidence.execute_cleanup(
        record,
        expected_fingerprint=preview["fingerprint"],
        allowed_roots=(allowed,),
    )

    assert result["ok"] is False
    assert result["error"]["kind"] == "cleanup_target_rejected"
    assert record.is_dir()


def test_cleanup_rejects_reparse_point_target(tmp_path: Path) -> None:
    real = _settled_record(tmp_path, "sweep_real")
    link = tmp_path / "sweep_link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover
        pytest.skip("本机无法创建目录符号链接")
    if not evidence.is_reparse_point(link):  # pragma: no cover
        pytest.skip("链接未被识别为重解析点")

    preview = evidence.plan_cleanup(link)
    result = evidence.execute_cleanup(
        link, expected_fingerprint=preview["fingerprint"], allowed_roots=(tmp_path,)
    )

    assert result["ok"] is False
    assert result["error"]["kind"] == "cleanup_target_rejected"
    assert real.is_dir()


def test_cleanup_revalidates_owner_before_deleting(tmp_path: Path) -> None:
    """预览后被新实验接管：指纹与所有权在确认时都变了，旧确认被拒绝且不删。"""
    record = _settled_record(tmp_path, "sweep_race")
    preview = evidence.plan_cleanup(record)
    evidence.mark_active(record, run_id="sweep_race")
    assert evidence.plan_cleanup(record)["fingerprint"] != preview["fingerprint"], (
        "持有者身份入指纹：接管后旧确认不能复用"
    )

    result = evidence.execute_cleanup(
        record, expected_fingerprint=preview["fingerprint"], allowed_roots=(tmp_path,)
    )

    assert result["ok"] is False
    assert result["error"]["kind"] == "cleanup_scope_changed"
    assert (record / "sweep.json").is_file()


def test_cleanup_rechecks_owner_after_matching_preview(tmp_path: Path) -> None:
    """指纹一致时删除前仍逐条重验所有权：预览后重新标记 active 即拒绝。"""
    record = _settled_record(tmp_path, "sweep_recheck")
    preview = evidence.plan_cleanup(record)
    original = evidence.owner_verdict
    calls: list[str] = []

    def flaky(owner, *, force_stale):
        verdict = original(owner, force_stale=force_stale)
        calls.append(verdict[1])
        # 第二次判定（删除前）模拟「预览后又被标记为 active」。
        return ("refused", "owner_active") if len(calls) == 2 else verdict

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(evidence, "owner_verdict", flaky)
        result = evidence.execute_cleanup(
            record, expected_fingerprint=preview["fingerprint"], allowed_roots=(tmp_path,)
        )

    assert result["ok"] is True
    assert result["removed"] == []
    assert [item["reason"] for item in result["skipped"]] == ["owner_active"]
    assert (record / "sweep.json").is_file()


# ---------------------------------------------------------------------------
# 4. 公开边界：空间不足时拒绝新增实验，既有证据保持可读
# ---------------------------------------------------------------------------


def _coin_plan() -> dict[float, dict[str, object]]:
    return {5.0: {"status": "ok", "count": 16, "areas": [1500] * 16}}


def test_sweep_refuses_new_experiment_when_space_is_low(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from halcon_mcp.runtime import tools as runtime_tools
    from tests.test_runtime_experiment import _FakeController

    evidence_root = workdir / "evidence"
    ctx = runtime_tools.RuntimeToolContext(
        controller=_FakeController(_coin_plan()), runs_dir=workdir / "runs"
    )
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", str(10**15))

    payload = runtime_tools.sweep_parameters(
        ctx,
        str(workdir / "coin.hdev"),
        {"DynOffset": {"values": [5]}},
        evidence_dir=str(evidence_root),
        include_overlay=False,
    )

    assert payload["ok"] is False
    assert payload["error"]["code"] == "disk_space_insufficient"
    assert payload["error"]["kind"] == "disk_space_insufficient"
    assert payload["error"]["recovery"]
    assert not evidence_root.exists(), "拒绝新增实验时不得留下空证据目录"


def test_sweep_runs_when_threshold_is_explicitly_lowered(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from halcon_mcp.runtime import tools as runtime_tools
    from tests.test_runtime_experiment import _FakeController

    ctx = runtime_tools.RuntimeToolContext(
        controller=_FakeController(_coin_plan()), runs_dir=workdir / "runs"
    )
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "1")

    payload = runtime_tools.sweep_parameters(
        ctx,
        str(workdir / "coin.hdev"),
        {"DynOffset": {"values": [5]}},
        evidence_dir=str(workdir / "evidence"),
        include_overlay=False,
    )

    assert payload["ok"] is True
    assert payload["candidates_run"] == 1


def test_existing_evidence_stays_readable_after_space_refusal(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from halcon_mcp.runtime import tools as runtime_tools
    from tests.test_runtime_experiment import _FakeController

    evidence_root = workdir / "evidence"
    old = evidence_root / "sweep_old"
    old.mkdir(parents=True)
    (old / "sweep.json").write_text('{"ok": true, "sweep_id": "sweep_old"}', encoding="utf-8")
    evidence.mark_active(old, run_id="sweep_old")
    evidence.mark_settled(old)
    before = (old / "sweep.json").read_bytes()

    ctx = runtime_tools.RuntimeToolContext(
        controller=_FakeController(_coin_plan()), runs_dir=workdir / "runs"
    )
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", str(10**15))
    refused = runtime_tools.sweep_parameters(
        ctx,
        str(workdir / "coin.hdev"),
        {"DynOffset": {"values": [5]}},
        evidence_dir=str(evidence_root),
        include_overlay=False,
    )

    assert refused["ok"] is False
    assert (old / "sweep.json").read_bytes() == before


# ---------------------------------------------------------------------------
# 5. 写入故障：准确披露部分写入 / 缺失材料 / 恢复方式
# ---------------------------------------------------------------------------


def test_evidence_write_failure_discloses_written_and_missing(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from halcon_mcp.runtime import sweep as sweep_mod
    from tests.test_runtime_experiment import _FakeController

    def _fail(evidence_dir: Path, payload: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sweep_mod, "_write_evidence", _fail)
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "1")

    result = sweep_mod.run_sweep(
        _FakeController(_coin_plan()),
        sweep_mod.SweepRequest(
            script=workdir / "coin.hdev",
            grid={"DynOffset": {"values": [5]}},
            evidence_dir=workdir / "evidence",
            include_overlay=False,
        ),
    )

    assert result["ok"] is False
    assert result["error"]["kind"] == "evidence_write_failed"
    write = result["evidence_write"]
    assert write["written"] == []
    assert any(path.endswith("sweep.json") for path in write["missing"])
    assert any(path.endswith("sweep.csv") for path in write["missing"])
    assert write["partial"] is False
    assert write["recovery"]
    assert result["candidates_run"] == 1
    assert result["entries"][0]["status"] == "ok"


def test_evidence_write_failure_keeps_already_written_files(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from halcon_mcp.runtime import sweep as sweep_mod
    from tests.test_runtime_experiment import _FakeController

    original = sweep_mod._write_evidence

    def _partial(evidence_dir: Path, payload: object) -> None:
        original(evidence_dir, payload)
        (Path(evidence_dir) / "sweep.json").unlink()
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sweep_mod, "_write_evidence", _partial)
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "1")

    result = sweep_mod.run_sweep(
        _FakeController(_coin_plan()),
        sweep_mod.SweepRequest(
            script=workdir / "coin.hdev",
            grid={"DynOffset": {"values": [5]}},
            evidence_dir=workdir / "evidence",
            include_overlay=False,
        ),
    )

    write = result["evidence_write"]
    assert result["ok"] is False
    assert any(path.endswith("sweep.csv") for path in write["written"])
    assert any(path.endswith("sweep.json") for path in write["missing"])


def test_evidence_write_failure_midway_discloses_truncated_file(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """写一半就失败：截断文件列进 truncated，不冒充已写出也不混进 missing。"""
    from halcon_mcp.runtime import sweep as sweep_mod
    from tests.test_runtime_experiment import _FakeController

    def _half_written(evidence_dir: Path, payload: object) -> None:
        # 模拟 write_text 写到大半时磁盘写满：目标文件留下半截内容。
        (Path(evidence_dir) / "sweep.json").write_text('{"schema_ver', encoding="utf-8")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sweep_mod, "_write_evidence", _half_written)
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "1")

    result = sweep_mod.run_sweep(
        _FakeController(_coin_plan()),
        sweep_mod.SweepRequest(
            script=workdir / "coin.hdev",
            grid={"DynOffset": {"values": [5]}},
            evidence_dir=workdir / "evidence",
            include_overlay=False,
        ),
    )

    write = result["evidence_write"]
    assert result["ok"] is False
    assert result["error"]["kind"] == "evidence_write_failed"
    assert any(path.endswith("sweep.json") for path in write["truncated"])
    assert any(path.endswith("sweep.csv") for path in write["missing"])
    assert write["written"] == []
    assert write["partial"] is True
    assert result["candidates_run"] == 1, "已取得的候选结果必须保留"


def test_sweep_reports_recovery_when_evidence_directory_cannot_be_written(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """证据目录建不出来：实验照常跑完，回执说明未写成与恢复方式，候选不丢。"""
    from halcon_mcp.runtime import sweep as sweep_mod
    from tests.test_runtime_experiment import _FakeController

    def _no_dir(evidence_dir: Path, payload: object) -> None:
        raise NotADirectoryError(20, "Not a directory", str(evidence_dir))

    monkeypatch.setattr(sweep_mod, "_write_evidence", _no_dir)
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "1")

    result = sweep_mod.run_sweep(
        _FakeController(_coin_plan()),
        sweep_mod.SweepRequest(
            script=workdir / "coin.hdev",
            grid={"DynOffset": {"values": [5]}},
            evidence_dir=workdir / "evidence",
            include_overlay=False,
        ),
    )

    assert result["ok"] is False
    assert result["error"]["kind"] == "evidence_write_failed"
    assert result["error"]["recovery"]
    assert result["candidates_run"] == 1


def test_successful_sweep_reports_complete_evidence(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from halcon_mcp.runtime import sweep as sweep_mod
    from tests.test_runtime_experiment import _FakeController

    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "1")
    result = sweep_mod.run_sweep(
        _FakeController(_coin_plan()),
        sweep_mod.SweepRequest(
            script=workdir / "coin.hdev",
            grid={"DynOffset": {"values": [5]}},
            evidence_dir=workdir / "evidence",
            include_overlay=False,
        ),
    )

    assert result["ok"] is True
    write = result["evidence_write"]
    assert write["complete"] is True
    assert write["missing"] == []
    assert len(write["written"]) == 2


def test_sweep_marks_evidence_settled_on_completion(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from halcon_mcp.runtime import sweep as sweep_mod
    from tests.test_runtime_experiment import _FakeController

    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "1")
    result = sweep_mod.run_sweep(
        _FakeController(_coin_plan()),
        sweep_mod.SweepRequest(
            script=workdir / "coin.hdev",
            grid={"DynOffset": {"values": [5]}},
            evidence_dir=workdir / "evidence",
            include_overlay=False,
        ),
    )

    owner = evidence.read_owner(Path(result["evidence"]["dir"]))
    assert owner is not None
    assert owner["state"] == evidence.OWNER_SETTLED


# ---------------------------------------------------------------------------
# 6. 公开 MCP 工具边界：阈值参数、OSError 不穿透、工具集不变
# ---------------------------------------------------------------------------


def _mcp_call(server: object, tool: str, arguments: dict[str, object]) -> dict[str, object]:
    from tests.test_runtime_tools import _mcp_call as call

    return call(server, tool, arguments)


def test_sweep_tool_rejects_on_shortfall_via_environment_threshold(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """公开 MCP 不新增阈值参数（协调者裁决）：阈值只走环境变量，被拒时既不留目录。"""
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server
    from tests.test_runtime_experiment import _FakeController

    ctx = runtime_tools.RuntimeToolContext(
        controller=_FakeController(_coin_plan()), runs_dir=workdir / "runs"
    )
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", str(10**15))
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(workdir / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "evidence_dir": str(workdir / "evidence"),
            "include_overlay": False,
        },
    )

    assert payload["ok"] is False
    assert payload["error"]["code"] == "disk_space_insufficient"
    assert not (workdir / "evidence").exists()
    # 恢复建议必须点出**这个入口**实际能用的调整方式：MCP 侧没有阈值参数，
    # 只能改环境变量；把 CLI 的 --min-free-bytes 说成通用做法会误导调用方。
    recovery = payload["error"]["recovery"]
    assert "HALCON_MCP_MIN_FREE_BYTES" in recovery
    assert "只作用于 runtime evidence status" in recovery

    # 公开 MCP 契约没有新增阈值参数：只能通过环境变量调整。
    schemas = {
        tool.name: tool.input_schema
        for tool in asyncio.run(create_server(ctx).list_tools())
    }
    assert "min_free_bytes" not in schemas["sweep_parameters"]["properties"]


def test_sweep_tool_survives_disk_write_error(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """写入中途 ENOSPC：回执必须是 ``evidence_write_failed``，且已取得的候选结果保留。

    阈值**显式**压到实际余量之下（环境变量入口，MCP 侧唯一可用入口），否则这条
    用例会被空间拒绝挡在前面，测到的是另一条路径而不是写入失败。
    """
    from halcon_mcp.runtime import sweep as sweep_mod
    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.server.runtime_mcp_server import create_server
    from tests.test_runtime_experiment import _FakeController

    script = workdir / "coin.hdev"
    script.write_text("* fake source for write-failure path\n", encoding="utf-8")
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "0")

    def _boom(evidence_dir: Path, payload: object) -> None:
        raise OSError(28, "No space left on device")

    original = sweep_mod._write_evidence
    sweep_mod._write_evidence = _boom  # type: ignore[assignment]
    try:
        ctx = runtime_tools.RuntimeToolContext(
            controller=_FakeController(_coin_plan()), runs_dir=workdir / "runs"
        )
        payload = _mcp_call(
            create_server(ctx),
            "sweep_parameters",
            {
                "script": str(script),
                "grid": {"DynOffset": {"values": [5]}},
                "evidence_dir": str(workdir / "evidence"),
                "include_overlay": False,
            },
        )
    finally:
        sweep_mod._write_evidence = original  # type: ignore[assignment]

    assert payload["ok"] is False
    assert payload["error"]["kind"] == "evidence_write_failed"
    assert payload["evidence_write"]["missing"]
    # 故障只影响落盘：已跑完的候选结果仍在回执里，用户不会白跑一轮。
    assert payload["candidates_run"] >= 1
    assert payload["entries"], "写入失败不应丢弃已取得的候选结果"


def _shapes_plan() -> dict[float, dict[str, object]]:
    """带真实 Region 几何的候选计划：让叠加图这条派生材料真正走生成路径。"""
    from tests.test_runtime_experiment import _coin_field, _plan_from_shapes

    return _plan_from_shapes({5.0: _coin_field()})


def test_derived_artifact_failure_is_summarized_at_top_level(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """叠加图写不进证据目录：顶层汇总要能看出缺了什么，判定结果不受影响。"""
    from halcon_mcp.runtime import sweep as sweep_mod
    from halcon_mcp.runtime import tools as runtime_tools
    from tests.test_runtime_experiment import _FakeController

    script = workdir / "coin.hdev"
    script.write_text("* fake source\n", encoding="utf-8")
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "0")

    # 让 Controller 的 overlay 产物指向一个**真实存在**的文件：只有源文件
    # 存在，真实的 shutil.copyfile 才会被调用，随后注入 ENOSPC。
    rendered = workdir / "rendered" / "overlay.png"
    rendered.parent.mkdir(parents=True, exist_ok=True)
    rendered.write_bytes(b"png")

    class _RenderedOverlayController(_FakeController):
        """run_dir 落在 workdir 内并真实建目录；overlay 返回项目内真实 PNG。"""

        def run(self, request: object, *, cancel_event: object = None) -> dict[str, object]:
            result = super().run(request, cancel_event=cancel_event)
            run_dir = workdir / "runs" / str(result["run_id"])
            run_dir.mkdir(parents=True, exist_ok=True)
            result["run_dir"] = str(run_dir)
            return result

        def experiment(self, action: str, payload: dict[str, object], **kw: object) -> dict[str, object]:
            if action == "overlay":
                return {"ok": True, "path": str(rendered), "bytes": 3}
            return super().experiment(action, payload, **kw)  # type: ignore[arg-type]

    # 基线：同一控制器、同一输入、**不注入**拷贝失败。
    baseline = runtime_tools.sweep_parameters(
        runtime_tools.RuntimeToolContext(
            controller=_RenderedOverlayController(_shapes_plan()),
            runs_dir=workdir / "runs_base",
        ),
        str(script),
        {"DynOffset": {"values": [5]}},
        evidence_dir=str(workdir / "evidence_base"),
        include_overlay=True,
    )

    def _no_copy(src: object, dst: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sweep_mod.shutil, "copyfile", _no_copy)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_RenderedOverlayController(_shapes_plan()), runs_dir=workdir / "runs"
    )
    payload = runtime_tools.sweep_parameters(
        ctx,
        str(script),
        {"DynOffset": {"values": [5]}},
        evidence_dir=str(workdir / "evidence"),
        include_overlay=True,
    )

    # 判定语义固定为「无 Golden → not_evaluated / exploration」，不是任意非空。
    entry = payload["entries"][0]
    assert entry["verdict"] == "not_evaluated"
    assert entry["selection_basis"] == "exploration"
    assert payload["status"] == "ok"
    # 与基线对比：写失败只影响派生材料，不改变测量值与判定。
    # 先确认双方都拿到了**真实测量**，否则「同为空/同为零」的等值对比毫无意义。
    base_entry = baseline["entries"][0]
    for side, item in (("注入分支", entry), ("基线", base_entry)):
        assert item["count"] == 16, f"{side} 应测到 16 个对象"
        for metric in ("area_mean", "area_min", "area_max"):
            assert item[metric] is not None, f"{side} 的 {metric} 不应为空"
            assert item[metric] > 0, f"{side} 的 {metric} 应为真实正数"
    for field in ("count", "area_mean", "area_min", "area_max", "verdict", "selection_basis"):
        assert entry[field] == base_entry[field], f"{field} 不应受写盘失败影响"

    # 基线（未注入）所有派生材料都落地：缺失确实是这次 copyfile 失败造成的。
    base_status = baseline["evidence"]["artifacts_status"]
    assert base_status["complete"] is True, base_status
    assert "run_fake_001:shapes.json" in base_status["written"]
    assert "run_fake_001:overlay.png" in base_status["written"]

    status = payload["evidence"]["artifacts_status"]
    assert status["complete"] is False
    missing = [item for item in status["missing"] if item["artifact"] == "overlay.png"]
    assert missing, "顶层应汇总缺失的叠加图"
    assert "No space left on device" in str(missing[0]["error"])
    assert missing[0]["missing"].endswith(str(Path("images") / "candidate_01.png"))
    assert str(workdir / "evidence") in missing[0]["missing"]
    assert status["recovery"]
    # 逐候选的原错误仍在，汇总是补充而不是替换。
    assert payload["entries"][0]["overlay"]["error"]


def test_truncated_shapes_is_summarized_at_top_level(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """shapes.json 写到一半失败：几何仍参与判定，顶层汇总把它记为 truncated。"""
    from halcon_mcp.runtime import tools as runtime_tools
    from tests.test_runtime_experiment import _FakeController

    script = workdir / "coin.hdev"
    script.write_text("* fake source\n", encoding="utf-8")
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "0")

    class _RealRunDirController(_FakeController):
        def run(self, request: object, *, cancel_event: object = None) -> dict[str, object]:
            result = super().run(request, cancel_event=cancel_event)
            run_dir = workdir / "runs" / str(result["run_id"])
            run_dir.mkdir(parents=True, exist_ok=True)
            result["run_dir"] = str(run_dir)
            return result

    real_write_text = Path.write_text

    def _boom(self: Path, *a: object, **kw: object) -> int:  # type: ignore[override]
        if self.name == "shapes.json":
            raise OSError(28, "No space left on device")
        return real_write_text(self, *a, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "write_text", _boom)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_RealRunDirController(_shapes_plan()), runs_dir=workdir / "runs"
    )
    payload = runtime_tools.sweep_parameters(
        ctx,
        str(script),
        {"DynOffset": {"values": [5]}},
        evidence_dir=str(workdir / "evidence"),
        include_overlay=False,
    )

    entry = payload["entries"][0]
    # 几何来自 Worker，仍参与判定；只是没能落盘。
    assert entry["shapes_count"] == 16
    assert entry["shapes_path"] == ""
    assert entry["shapes_save_error"]
    assert entry["count"] == 16
    status = payload["evidence"]["artifacts_status"]
    assert status["complete"] is False
    assert [item["artifact"] for item in status["truncated"]] == ["shapes.json"]
    assert "shapes.json 未能写出" in str(status["truncated"][0]["error"])


def test_artifacts_status_counts_written_and_truncated() -> None:
    """汇总函数按 shapes.json / overlay 的实际落盘结果分桶。"""
    from halcon_mcp.runtime.sweep import _artifacts_status

    entries = [
        {"run_id": "r1", "status": "ok", "shapes_path": "a/shapes.json",
         "shapes_count": 16, "overlay": {"path": "a/c0.png"}},
        {"run_id": "r2", "status": "ok", "shapes_count": 16,
         "shapes_save_error": "形状已取到，但 shapes.json 未能写出",
         "overlay": {"error": "OSError: 28", "missing": "b/c1.png",
                     "note": "叠加图未能写入证据目录"}},
    ]
    status = _artifacts_status(entries, include_overlay=True)

    assert status["complete"] is False
    assert "r1:shapes.json" in status["written"]
    assert "r1:overlay.png" in status["written"]
    assert [item["run_id"] for item in status["truncated"]] == ["r2"]
    assert [item["artifact"] for item in status["missing"]] == ["overlay.png"]
    assert status["recovery"]

    clean = _artifacts_status(
        [{"run_id": "r1", "status": "ok", "shapes_path": "a", "overlay": {"path": "a/c.png"}}],
        include_overlay=True,
    )
    assert clean["complete"] is True
    assert clean["recovery"] is None


def test_runtime_tool_set_is_unchanged_by_ticket_10() -> None:
    from tests.test_runtime_tools import RUNTIME_TOOLS

    # Ticket #8 的 get_experiment_status 已进清单；#10 自身不得再新增工具。
    # #40/#41 追加只读读取与显式编辑工具，因此这里锁定 14 而不是 12。
    assert len(RUNTIME_TOOLS) == 14
    assert "get_experiment_status" in RUNTIME_TOOLS
    assert "evidence" not in " ".join(RUNTIME_TOOLS)
    assert "cleanup" not in " ".join(RUNTIME_TOOLS)


# ---------------------------------------------------------------------------
# 7. CLI 管理入口：预览 → 确认两步，Knowledge 七工具不动
# ---------------------------------------------------------------------------


def _cli(*argv: str) -> tuple[int, str, str]:
    from halcon_mcp.cli.main import main

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def test_cli_evidence_list_shows_owner_state(workdir: Path) -> None:
    root = workdir / "evidence"
    _settled_record(root, "sweep_ok")
    active = root / "sweep_live"
    active.mkdir()
    evidence.mark_active(active, run_id="sweep_live")

    code, out, _ = _cli("runtime", "evidence", "list", "--dir", str(root), "--json")

    assert code == 0
    payload = json.loads(out)
    states = {entry["name"]: entry["state"] for entry in payload["entries"]}
    assert states == {"sweep_ok": "cleanable", "sweep_live": "refused"}


def test_cli_evidence_clean_without_yes_only_previews(workdir: Path) -> None:
    root = workdir / "evidence"
    record = _settled_record(root, "sweep_ok")

    code, out, err = _cli("runtime", "evidence", "clean", "--dir", str(root))

    assert code == 0
    assert record.is_dir(), "预览不得删除"
    assert "fingerprint" in out + err
    assert (record / "sweep.json").is_file()


def test_cli_evidence_clean_with_yes_and_fingerprint_deletes(workdir: Path) -> None:
    root = workdir / "evidence"
    record = _settled_record(root, "sweep_ok")
    preview = evidence.plan_cleanup(record)

    code, out, _ = _cli(
        "runtime",
        "evidence",
        "clean",
        "--dir",
        str(root),
        "--target",
        record.name,
        "--fingerprint",
        preview["fingerprint"],
        "--yes",
        "--json",
    )

    assert code == 0
    assert not record.exists()
    payload = json.loads(out)
    assert payload["removed"] == [str(record)]


def test_cli_evidence_clean_rejects_stale_fingerprint(workdir: Path) -> None:
    root = workdir / "evidence"
    record = _settled_record(root, "sweep_ok")

    code, _, err = _cli(
        "runtime",
        "evidence",
        "clean",
        "--dir",
        str(root),
        "--target",
        record.name,
        "--fingerprint",
        "0" * 64,
        "--yes",
    )

    assert code == 1
    assert "cleanup_scope_changed" in err
    assert record.is_dir()


def test_cli_evidence_clean_refuses_target_outside_dir(workdir: Path) -> None:
    root = workdir / "evidence"
    root.mkdir()
    outside = _settled_record(workdir, "outside_record")

    for bad in ("..\\outside_record", str(outside), "a/b"):
        code, _, err = _cli(
            "runtime", "evidence", "clean", "--dir", str(root), "--target", bad, "--yes"
        )
        assert code == 2, bad
        assert "target" in err.lower() or "非法" in err, bad
    assert outside.is_dir()


def test_cli_evidence_status_reports_disk_state(workdir: Path) -> None:
    code, out, _ = _cli("runtime", "evidence", "status", "--dir", str(workdir), "--json")

    assert code == 0
    payload = json.loads(out)
    assert payload["min_free_bytes"] > 0
    assert payload["free_bytes"] >= 0
    assert isinstance(payload["sufficient"], bool)


def test_cli_evidence_status_error_block_has_no_duplicate_ok(workdir: Path) -> None:
    """不足时 ``error`` 与其余回执同形：code/kind/…，``ok`` 只在外层出现。"""
    code, out, _ = _cli(
        "runtime", "evidence", "status", "--dir", str(workdir),
        "--min-free-bytes", str(10**15), "--json",
    )

    assert code == 1
    payload = json.loads(out)
    assert payload["ok"] is False
    assert payload["error"]["kind"] == "disk_space_insufficient"
    assert "ok" not in payload["error"]


# ---------------------------------------------------------------------------
# 8. 单次运行边界：空间不足拒绝、运行记录带所有权
# ---------------------------------------------------------------------------


def test_run_refuses_when_space_is_low(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from halcon_mcp.runtime import tools as runtime_tools
    from tests.test_runtime_tools import _FakeController

    runs_dir = workdir / "runs"
    ctx = runtime_tools.RuntimeToolContext(controller=_FakeController(), runs_dir=runs_dir)
    script = workdir / "a.hdev"
    script.write_text("<hdevelop/>", encoding="utf-8")
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", str(10**15))

    payload = runtime_tools.run_hdevelop(ctx, str(script))

    assert payload["ok"] is False
    assert payload["error"]["code"] == "disk_space_insufficient"
    assert not runs_dir.exists() or not any(runs_dir.iterdir())


def test_run_marks_owner_settled_after_completion(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """运行走完即结束所有权：写入者仍存活时保持 active 保护，退出后可清理。"""
    from halcon_mcp.runtime import controller as controller_mod
    from halcon_mcp.writers.hdevelop import render_program, write_source

    _install_fake_worker(workdir, monkeypatch)
    config = controller_mod.RuntimeWorkerConfig(
        home=workdir / "home",
        work_dir=workdir / "work",
        runs_dir=workdir / "runs",
    )
    script = workdir / "scripts" / "ok.hdev"
    script.parent.mkdir(parents=True, exist_ok=True)
    write_source(script, render_program(statements=("A := 1",)), overwrite=True)

    with controller_mod.RuntimeController(config) as ctl:
        result = ctl.run(controller_mod.RunRequest(script=script))
        run_dir = Path(str(result["run_dir"]))
        during = evidence.read_owner(run_dir)
        assert during is not None
        # 运行已走完，但写入者（控制器）仍开着 → 保持 active，清理侧据此拒绝。
        assert during["state"] == evidence.OWNER_ACTIVE
        reason = evidence.plan_cleanup(run_dir)["entries"][0]["reason"]
        # Worker 存活优先报引用保护；只有写入者存活时报 active——两者都拒绝。
        assert reason in ("owner_active", "owner_worker_alive"), reason

    owner = evidence.read_owner(run_dir)
    assert owner is not None
    assert owner["run_id"] == result["run_id"]
    assert owner["pid"] == os.getpid()
    assert owner["worker_pid"] == result["worker"]["pid"]


# ---------------------------------------------------------------------------
# 9. 候选间检查：中途空间耗尽时停止调度，已完成候选照常留存
# ---------------------------------------------------------------------------


def test_sweep_stops_scheduling_when_space_runs_out_between_candidates(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from halcon_mcp.runtime import sweep as sweep_mod
    from tests.test_runtime_experiment import _FakeController

    plan = {
        3.0: {"status": "ok", "count": 16, "areas": [1500] * 16},
        4.0: {"status": "ok", "count": 16, "areas": [1500] * 16},
        5.0: {"status": "ok", "count": 16, "areas": [1500] * 16},
    }
    calls = {"count": 0}
    real_check = evidence.check_space

    def _check(path: Path, policy: evidence.EvidencePolicy) -> dict[str, object] | None:
        calls["count"] += 1
        if calls["count"] >= 3:
            return {
                "ok": False,
                "code": evidence.ERROR_DISK_SPACE,
                "kind": evidence.ERROR_DISK_SPACE,
                "message": "模拟中途空间不足",
                "free_bytes": 0,
                "min_free_bytes": policy.min_free_bytes,
                "recovery": "释放空间后重跑",
            }
        return real_check(path, policy)

    monkeypatch.setattr(evidence, "check_space", _check)

    result = sweep_mod.run_sweep(
        _FakeController(plan),
        sweep_mod.SweepRequest(
            script=workdir / "coin.hdev",
            grid={"DynOffset": {"values": [3, 4, 5]}},
            stop_on_pass=False,
            evidence_dir=workdir / "evidence",
            include_overlay=False,
        ),
    )

    assert result["ok"] is True, "已取得的候选必须保住，不因中途空间不足整批失败"
    assert result["candidates_run"] == 1
    assert result["stopped_early"] is True
    assert result["stop_reason"].startswith("disk_space_insufficient")
    assert [item["status"] for item in result["candidates_not_run"]] == [
        "not_run",
        "not_run",
    ]
    assert result["entries"][0]["status"] == "ok"
    assert (Path(result["evidence"]["dir"]) / "sweep.json").is_file()
    assert result["space"]["stopped_for_space"] is True
    assert result["space"]["detail"]["kind"] == evidence.ERROR_DISK_SPACE
    assert result["budget"]["min_free_bytes"] > 0


# ---------------------------------------------------------------------------
# 10. Worker 仍存活时的引用保护（协调者核验追加）
# ---------------------------------------------------------------------------


def _wait_dead(pid: int, timeout: float = 15.0) -> None:
    """等 PID 真正消失（关闭 Worker 是异步的收尸）。"""
    deadline = time.monotonic() + timeout
    while evidence.pid_state(pid) != "dead":
        if time.monotonic() > deadline:
            pytest.fail(f"等待 PID {pid} 退出超时")
        time.sleep(0.1)


def _exited_pid() -> int:
    """起一个立即结束的子进程，返回它真实的 PID（调用后探测为 ``dead``）。"""
    import subprocess

    # Windows 上必须用独立进程对象：复用本解释器会返回已缓存的 PID。
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    pid = process.pid
    process.wait()
    _wait_dead(pid)
    return pid


def _install_fake_worker(workdir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """把控制器接到假 Worker（不依赖真实 HALCON 绑定），与 test_runtime_controller 同法。"""
    from halcon_mcp.runtime import controller as controller_mod
    from tests.test_runtime_controller import FAKE_WORKER_SOURCE

    package = workdir / "fakeworker"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "fake_worker.py").write_text(FAKE_WORKER_SOURCE, encoding="utf-8")
    monkeypatch.syspath_prepend(str(workdir))
    monkeypatch.setattr(controller_mod, "WORKER_MODULE", "fakeworker.fake_worker")
    monkeypatch.setattr(
        controller_mod, "find_worker_python", lambda explicit=None: Path(sys.executable)
    )
    # dll_env 会重写 PYTHONPATH；确保假 Worker 的父目录在其中。
    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join([str(workdir), str(Path(__file__).resolve().parents[1] / "src")]),
    )


def _settled_with_worker(root: Path, name: str, pid: int) -> Path:
    record = _settled_record(root, name)
    evidence.mark_settled(record, worker_pid=pid)
    return record


def test_settled_record_with_live_worker_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """写入已结束但 Worker 仍存活：对象引用与读取都依赖它，必须拒绝清理。"""
    record = _settled_with_worker(tmp_path, "run_live", pid=4242)
    monkeypatch.setattr(
        evidence, "pid_state", lambda pid: "alive" if pid == 4242 else "dead"
    )

    plan = evidence.plan_cleanup(record)

    assert plan["entries"][0]["deletable"] is False
    assert plan["entries"][0]["reason"] == "owner_worker_alive"


def test_settled_record_with_dead_worker_is_cleanable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _settled_with_worker(tmp_path, "run_dead", pid=4242)
    monkeypatch.setattr(evidence, "pid_state", lambda pid: "dead")

    plan = evidence.plan_cleanup(record)

    assert plan["entries"][0]["deletable"] is True
    assert plan["entries"][0]["reason"] == "owner_settled"


def test_settled_record_with_unknown_worker_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Worker PID 探测失败按未知处理：不因「没看到活进程」就删。"""
    record = _settled_with_worker(tmp_path, "run_unknown_worker", pid=4242)
    monkeypatch.setattr(evidence, "pid_state", lambda pid: "unknown")

    plan = evidence.plan_cleanup(record, force_stale=True)

    assert plan["entries"][0]["deletable"] is False
    assert plan["entries"][0]["reason"] == "owner_unknown"


def test_cleanup_revalidates_live_worker_before_deleting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """预览后 Worker 仍存活（期间被重新拉起）：确认时重验并拒绝。"""
    record = _settled_with_worker(tmp_path, "run_reraise", pid=4242)
    # 写入者已退出、Worker 已退出 → 预览可清理；随后 Worker 被重新拉起。
    monkeypatch.setattr(
        evidence,
        "pid_state",
        lambda pid: "dead" if pid in (4242, _DEAD_PID) else "alive",
    )
    preview = evidence.plan_cleanup(record)
    assert preview["entries"][0]["deletable"] is True

    # 确认前 Worker 被重新拉起：真实存活（本测试进程 PID），写入者仍是已死的
    # _DEAD_PID——确认阶段不许替身，测的是真实探测到的 Worker 存活。
    resurrect = evidence.read_owner(record) or {}
    resurrect["worker_pid"] = os.getpid()
    (record / evidence.OWNER_FILE).write_text(json.dumps(resurrect), encoding="utf-8")
    result = evidence.execute_cleanup(
        record, expected_fingerprint=preview["fingerprint"], allowed_roots=(tmp_path,)
    )

    # 确认时重算范围指纹：Worker 身份变了 → 旧确认失效，不删。
    assert result["ok"] is False
    assert result["error"]["kind"] == "cleanup_scope_changed"
    assert record.is_dir()

    # 用新预览（Worker 存活）确认：可删集合为空，Worker 保护如实报出。
    fresh = evidence.plan_cleanup(record)
    assert fresh["entries"][0]["deletable"] is False
    result = evidence.execute_cleanup(
        record, expected_fingerprint=fresh["fingerprint"], allowed_roots=(tmp_path,)
    )
    assert result["ok"] is True
    assert result["removed"] == []
    assert [item["reason"] for item in result["skipped"]] == ["owner_worker_alive"]
    assert record.is_dir()


def test_run_receipt_discloses_run_json_write_failure(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """run.json 中途写失败：运行结果仍在回执里，并披露写成/缺失与恢复方式。"""
    from halcon_mcp.runtime import controller as controller_mod
    from halcon_mcp.writers.hdevelop import render_program, write_source

    _install_fake_worker(workdir, monkeypatch)
    config = controller_mod.RuntimeWorkerConfig(
        home=workdir / "home",
        work_dir=workdir / "work",
        runs_dir=workdir / "runs",
    )
    script = workdir / "scripts" / "ok.hdev"
    script.parent.mkdir(parents=True, exist_ok=True)
    write_source(script, render_program(statements=("A := 1",)), overwrite=True)

    def _full(path: Path, payload: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(controller_mod, "_write_json", _full)
    with controller_mod.RuntimeController(config) as ctl:
        result = ctl.run(controller_mod.RunRequest(script=script))

    assert result["status"] == "ok", "执行本身成功，结果不能因写盘失败丢掉"
    assert result["ok"] is False
    error = result["error"]
    assert error["kind"] == "evidence_write_failed"
    assert any(path.endswith("run.json") for path in error["missing"])
    assert error["recovery"]
    assert Path(str(result["run_dir"])) / "job.json" in [
        Path(path) for path in error["written"]
    ]


def test_run_receipt_discloses_owner_file_write_failure(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """owner.json 写失败不阻断运行，但必须在回执里说明「清理侧会保守拒绝」。"""
    from halcon_mcp.runtime import controller as controller_mod
    from halcon_mcp.writers.hdevelop import render_program, write_source

    _install_fake_worker(workdir, monkeypatch)
    monkeypatch.setattr(
        evidence,
        "mark_active",
        lambda directory, **kwargs: {"written": False, "error": "PermissionError: locked"},
    )
    config = controller_mod.RuntimeWorkerConfig(
        home=workdir / "home",
        work_dir=workdir / "work",
        runs_dir=workdir / "runs",
    )
    script = workdir / "scripts" / "ok.hdev"
    script.parent.mkdir(parents=True, exist_ok=True)
    write_source(script, render_program(statements=("A := 1",)), overwrite=True)

    with controller_mod.RuntimeController(config) as ctl:
        result = ctl.run(controller_mod.RunRequest(script=script))

    assert result["status"] == "ok"
    assert result["owner"]["written"] is False
    assert (Path(str(result["run_dir"])) / "run.json").is_file()
    plan = evidence.plan_cleanup(Path(str(result["run_dir"])))
    assert plan["entries"][0]["reason"] in ("owner_unknown", "owner_active")


def test_owner_write_failure_does_not_leak_into_next_run(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一次 owner.json 写失败只影响那一次运行；随后正常运行的回执不得再报写入失败。

    实例级状态若跨运行残留，调用方会以为第二次的所有权标记也没写成功，
    从而误判该记录无法清理——按记录自身的写入结果披露才是真实情况。
    """
    from halcon_mcp.runtime import controller as controller_mod
    from halcon_mcp.writers.hdevelop import render_program, write_source

    _install_fake_worker(workdir, monkeypatch)
    from halcon_mcp.runtime import evidence as evidence_mod

    real_mark_active = evidence_mod.mark_active
    calls: list[str] = []

    def _flaky(directory: Path, **kwargs: object) -> dict[str, object]:
        calls.append(str(directory))
        if len(calls) == 1:
            return {"written": False, "error": "PermissionError: locked"}
        return real_mark_active(directory, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(evidence_mod, "mark_active", _flaky)
    config = controller_mod.RuntimeWorkerConfig(
        home=workdir / "home",
        work_dir=workdir / "work",
        runs_dir=workdir / "runs",
    )
    script = workdir / "scripts" / "ok.hdev"
    script.parent.mkdir(parents=True, exist_ok=True)
    write_source(script, render_program(statements=("A := 1",)), overwrite=True)

    with controller_mod.RuntimeController(config) as ctl:
        first = ctl.run(controller_mod.RunRequest(script=script))
        second = ctl.run(controller_mod.RunRequest(script=script))

    assert first["owner"]["written"] is False
    assert "owner" not in second, "第二次的 owner.json 已写成功，不得继承上一次的失败披露"
    assert (Path(str(second["run_dir"])) / "owner.json").is_file()


def test_run_records_worker_pid_in_owner_file(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真实 Controller 在所有权记录里写下 Worker PID，供清理侧核对存活。"""
    from halcon_mcp.runtime import controller as controller_mod
    from halcon_mcp.writers.hdevelop import render_program, write_source

    _install_fake_worker(workdir, monkeypatch)
    config = controller_mod.RuntimeWorkerConfig(
        home=workdir / "home",
        work_dir=workdir / "work",
        runs_dir=workdir / "runs",
    )
    script = workdir / "scripts" / "ok.hdev"
    script.parent.mkdir(parents=True, exist_ok=True)
    write_source(script, render_program(statements=("A := 1",)), overwrite=True)

    with controller_mod.RuntimeController(config) as ctl:
        result = ctl.run(controller_mod.RunRequest(script=script))
        run_dir = Path(str(result["run_dir"]))
        owner = evidence.read_owner(run_dir)
        assert owner is not None
        assert owner.get("worker_pid") == result["worker"]["pid"]
        # 控制器仍 open：写入者仍持有该目录 → 预览必须拒绝（即便运行已走完）。
        plan = evidence.plan_cleanup(run_dir)
        # 写入结束但 Worker 仍存活：对象引用还在，必须保护（active 已先挡住）。
        assert plan["entries"][0]["deletable"] is False
        assert plan["entries"][0]["reason"] in ("owner_active", "owner_worker_alive")
        assert plan["entries"][0]["owner"]["writer"] == "alive"
        assert owner["state"] == evidence.OWNER_ACTIVE, "写入者存活时不得写成 settled"

    # close 之后 Worker 进程消失；写入者就是本测试进程（仍存活），
    # 所以写入者保护依然成立——这正是「同一次会话仍在用证据就不能删」。
    _wait_dead(int(owner.get("worker_pid") or 0))
    reason = evidence.plan_cleanup(run_dir)["entries"][0]["reason"]
    assert reason in ("owner_active", "owner_writer_alive"), reason

    # 服务进程退出后，普通记录走「active 死亡残留 + 显式 force-stale」：
    # 默认预览仍拒绝，只有显式 force-stale 才放行（报告中如实披露这一点）。
    final = evidence.read_owner(run_dir) or {}
    final["pid"] = _DEAD_PID
    (run_dir / evidence.OWNER_FILE).write_text(json.dumps(final), encoding="utf-8")
    plan = evidence.plan_cleanup(run_dir)
    assert plan["entries"][0]["deletable"] is False
    assert plan["entries"][0]["reason"] == "owner_stale"
    forced = evidence.plan_cleanup(run_dir, force_stale=True)
    assert forced["entries"][0]["deletable"] is True
    assert forced["entries"][0]["reason"] == "owner_stale_forced"


def test_settled_record_with_live_writer_is_refused(tmp_path: Path) -> None:
    """运行已结束但写入者进程仍存活：同一次会话可能继续追加/读取，必须保护。"""
    record = _settled_with_worker(tmp_path, "run_writer_live", pid=4242)
    owner = evidence.read_owner(record) or {}
    owner["pid"] = os.getpid()  # 真实存活：本测试进程
    (record / evidence.OWNER_FILE).write_text(json.dumps(owner), encoding="utf-8")

    plan = evidence.plan_cleanup(record)
    assert plan["entries"][0]["deletable"] is False
    assert plan["entries"][0]["reason"] == "owner_writer_alive"

    # force_stale 只解 active 的已证明死亡，不解存活写入者
    forced = evidence.plan_cleanup(record, force_stale=True)
    assert forced["entries"][0]["deletable"] is False
    assert forced["entries"][0]["reason"] == "owner_writer_alive"


def test_settled_record_without_writer_pid_is_refused(tmp_path: Path) -> None:
    """老记录缺写入者身份：无法证明它已退出 → 保守拒绝。"""
    record = _settled_with_worker(tmp_path, "run_no_writer", pid=4242)
    owner = evidence.read_owner(record) or {}
    owner.pop("pid", None)
    (record / evidence.OWNER_FILE).write_text(json.dumps(owner), encoding="utf-8")

    plan = evidence.plan_cleanup(record, force_stale=True)
    assert plan["entries"][0]["deletable"] is False
    assert plan["entries"][0]["reason"] == "owner_unknown"


def test_cli_refuses_cleanup_while_writer_is_live(workdir: Path) -> None:
    """公开 CLI 纵向：写入者仍存活时预览与确认都拒绝，证据保持可读。"""
    root = workdir / "evidence"
    record = _settled_with_worker(root, "sweep_writer", pid=_DEAD_PID)
    owner = evidence.read_owner(record) or {}
    owner["pid"] = os.getpid()
    (record / evidence.OWNER_FILE).write_text(json.dumps(owner), encoding="utf-8")

    code, out, _ = _cli("runtime", "evidence", "clean", "--dir", str(root), "--json")
    assert code == 0
    preview = json.loads(out)
    assert preview["entries"][0]["reason"] == "owner_writer_alive"
    assert preview["cleanable_count"] == 0

    code, _, err = _cli(
        "runtime",
        "evidence",
        "clean",
        "--dir",
        str(root),
        "--target",
        record.name,
        "--fingerprint",
        preview["fingerprint"],
        "--yes",
    )
    assert code == 1
    assert "owner_writer_alive" in err
    assert record.is_dir()


def test_fingerprint_binds_to_file_list_not_just_size(tmp_path: Path) -> None:
    """同尺寸替换 / 改名 / 删一个再添一个：指纹必须变化，确认被拒绝。"""
    record = _settled_record(tmp_path, "sweep_fp")
    before = evidence.plan_cleanup(record)["fingerprint"]

    target = record / "images" / "candidate_01.png"
    target.write_bytes(b"PNG-bytes")  # 同尺寸、不同内容
    assert evidence.plan_cleanup(record)["fingerprint"] != before

    evidence.mark_settled(record)
    target.write_bytes(b"png-bytes")
    same = evidence.plan_cleanup(record)["fingerprint"]
    assert same == before

    (record / "images" / "candidate_01.png").rename(record / "images" / "candidate_02.png")
    assert evidence.plan_cleanup(record)["fingerprint"] != before

    (record / "images" / "candidate_02.png").rename(record / "images" / "candidate_01.png")
    (record / "sweep.json").rename(record / "other.json")
    (record / "other.json").rename(record / "sweep.json")
    (record / "images" / "candidate_01.png").write_bytes(b"png-bytes")
    assert evidence.plan_cleanup(record)["fingerprint"] == before


def test_cli_rejects_confirm_after_same_size_swap(workdir: Path) -> None:
    """公开 CLI 回归：预览后同尺寸替换材料，--yes 必须拒绝。"""
    root = workdir / "evidence"
    record = _settled_record(root, "sweep_swap")
    preview = evidence.plan_cleanup(record)

    (record / "images" / "candidate_01.png").write_bytes(b"PNG-BYTES")

    code, _, err = _cli(
        "runtime",
        "evidence",
        "clean",
        "--dir",
        str(root),
        "--target",
        record.name,
        "--fingerprint",
        preview["fingerprint"],
        "--yes",
    )
    assert code == 1
    assert "cleanup_scope_changed" in err
    assert record.is_dir()


def test_cli_rejects_confirm_after_large_middle_swap(workdir: Path) -> None:
    """公开 CLI 回归：>2 MiB 文件在中段同尺寸改写，旧确认必须被拒绝（全文件摘要）。"""
    root = workdir / "evidence"
    record = _settled_record(root, "sweep_big")
    image = record / "images" / "candidate_01.png"
    size = 3 * 1024 * 1024
    image.write_bytes(b"A" * size)
    preview = evidence.plan_cleanup(record)

    middle = size // 2
    with image.open("r+b") as handle:
        handle.seek(middle)
        handle.write(b"B" * 16)
    assert image.stat().st_size == size, "同尺寸改写"

    code, _, err = _cli(
        "runtime",
        "evidence",
        "clean",
        "--dir",
        str(root),
        "--target",
        record.name,
        "--fingerprint",
        preview["fingerprint"],
        "--yes",
    )
    assert code == 1
    assert "cleanup_scope_changed" in err
    assert record.is_dir()
    assert image.stat().st_size == size


def test_cleanup_without_allowed_root_is_refused(tmp_path: Path) -> None:
    """缺省允许根不放行：删除必须显式给出允许根（保守设计）。"""
    record = _settled_record(tmp_path, "sweep_no_root")
    preview = evidence.plan_cleanup(record)

    result = evidence.execute_cleanup(record, expected_fingerprint=preview["fingerprint"])

    assert result["ok"] is False
    assert result["error"]["code"] == "cleanup_target_rejected"
    assert "允许根" in result["error"]["message"]
    assert record.is_dir()


def test_cleanup_refuses_reparse_root(tmp_path: Path) -> None:
    root = tmp_path / "evidence"
    record = _settled_record(root, "sweep_link_root")
    preview = evidence.plan_cleanup(record)

    def fake_reparse(path: Path) -> bool:
        return Path(path) == root

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(evidence, "is_reparse_point", fake_reparse)
        result = evidence.execute_cleanup(
            record,
            expected_fingerprint=preview["fingerprint"],
            allowed_roots=(root,),
        )

    assert result["ok"] is False
    assert "重解析点" in result["error"]["message"]
    assert record.is_dir()


def test_cli_rejects_reparse_evidence_root(workdir: Path) -> None:
    root = workdir / "evidence_link"
    real = workdir / "evidence_real"
    _settled_record(real, "sweep_in_real")
    root.mkdir()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            evidence, "is_reparse_point", lambda path: Path(path) == root.resolve()
        )
        code, _, err = _cli("runtime", "evidence", "list", "--dir", str(root))

    assert code == 2
    assert "重解析点" in err


def test_cli_refuses_cleanup_while_worker_is_live(workdir: Path) -> None:
    """公开 CLI：Worker 仍存活时 --yes 也拒绝（保持证据可读），退出码非 0。"""
    root = workdir / "evidence"
    # 用本测试进程自己的 PID 当 Worker：真实存活探测，不替身 pid_state。
    record = _settled_with_worker(root, "sweep_live", pid=__import__("os").getpid())
    preview = evidence.plan_cleanup(record)
    assert preview["entries"][0]["reason"] == "owner_worker_alive"

    code, _, err = _cli(
        "runtime",
        "evidence",
        "clean",
        "--dir",
        str(root),
        "--target",
        record.name,
        "--fingerprint",
        preview["fingerprint"],
        "--yes",
    )

    assert code == 1, "全部候选被拒绝即失败退出"
    assert "owner_worker_alive" in err
    assert record.is_dir()


def test_cli_cleans_after_worker_exits(workdir: Path) -> None:
    """纵向：Worker 退出（引用随之失效）后，同一预览/确认链可以正常清理。"""
    root = workdir / "evidence"
    # 用已退出的子进程 PID：真实探测得到 dead；4242 这类小 PID 在本机会被
    # OpenProcess 判成 ERROR_ACCESS_DENIED → unknown（保守拒绝），不适合当「已退出」样本。
    worker_pid = _exited_pid()
    record = _settled_with_worker(root, "sweep_done", pid=worker_pid)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(evidence, "pid_state", lambda pid: "alive")
        code, out, _ = _cli("runtime", "evidence", "clean", "--dir", str(root), "--json")
        assert code == 0, "无 --yes 的预览始终成功"
        assert json.loads(out)["cleanable_count"] == 0
        assert record.is_dir()

    # Worker 已退出：真实探测（刚结束的子进程）→ 可清理
    preview = evidence.plan_cleanup(record)
    assert preview["entries"][0]["reason"] == "owner_settled"
    code, _, _ = _cli(
        "runtime",
        "evidence",
        "clean",
        "--dir",
        str(root),
        "--target",
        record.name,
        "--fingerprint",
        preview["fingerprint"],
        "--yes",
    )
    assert code == 0
    assert not record.exists()



def test_cli_clean_json_explains_nothing_removed(workdir: Path) -> None:
    """JSON 回执在「一条都没删」时给出结构化原因，失败退出码配得上可读的说明。"""
    root = workdir / "evidence"
    record = _settled_with_worker(root, "sweep_live", pid=os.getpid())
    preview = evidence.plan_cleanup(record)

    code, out, _ = _cli(
        "runtime",
        "evidence",
        "clean",
        "--dir",
        str(root),
        "--target",
        record.name,
        "--fingerprint",
        preview["fingerprint"],
        "--yes",
        "--json",
    )

    payload = json.loads(out)
    assert code == 1
    assert payload["removed_count"] == 0
    assert payload["error"]["kind"] == "cleanup_nothing_removed"
    assert payload["error"]["reasons"] == ["owner_worker_alive"]
    assert record.is_dir()
