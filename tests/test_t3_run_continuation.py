from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import anyio

from halcon_mcp.runtime import contract
from halcon_mcp.runtime.inspector import ObjectStore, capture_run, read_captured_variables
from halcon_mcp.runtime.tools import RuntimeToolContext, get_run_variables
from halcon_mcp.runtime.worker import (
    _read_control_vars,
    _read_lightweight_vars,
    _retain_truncated_output,
)
from halcon_mcp.server.runtime_mcp_server import create_server


class _LiveController:
    def __init__(self, store: ObjectStore) -> None:
        self.store = store
        self.read_count = 0
        self.run_count = 1
        self.worker_epoch = store.epoch

    def read_variables(
        self, run_id: str, names: list[str], *, limit: int, offset: int, mode: str,
    ) -> dict[str, Any]:
        self.read_count += 1
        return read_captured_variables(
            self.store,
            {
                "run_id": run_id,
                "expected_epoch": self.worker_epoch,
                "names": names,
                "limit": limit,
                "offset": offset,
                "mode": mode,
            },
        )


def _saved_run(
    runs_dir: Path,
    run_id: str,
    *,
    capture_policy: str = contract.CAPTURE_POLICY_LIGHTWEIGHT,
    capture_skipped: dict[str, Any] | None = None,
    skipped: dict[str, Any] | None = None,
) -> None:
    values = list(range(804))
    record = {
        "run_id": run_id,
        "status": "ok",
        "exit_status": 0,
        "request": {"capture_policy": capture_policy},
        "capture_skipped": capture_skipped or {},
        "skipped": skipped or {},
        "variables": {
            "RegionDetails": contract.describe_value(
                values, limit=500, offset=0, mode="items"
            ),
            "Stats": contract.describe_value(
                list(range(16)), limit=500, offset=0, mode="items"
            ),
        },
    }
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(json.dumps(record), encoding="utf-8")


def _captured_store(values: list[int], *, epoch: str = "epoch-1") -> ObjectStore:
    store = ObjectStore(epoch=epoch)
    capture_run(
        None,
        store,
        run_id="run-1",
        iconic_getter=None,
        iconic_names=(),
        control_values={"RegionDetails": values},
    )
    return store


def test_01_l1_region_details_804_to_500_resumes_without_reexecution(tmp_path: Path) -> None:
    values = list(range(804))
    calls = 0

    def reader(name: str) -> list[int]:
        nonlocal calls
        calls += 1
        assert name == "RegionDetails"
        return values

    continuation: dict[str, Any] = {
        "started": time.monotonic(),
        "budget_seconds": 1.0,
        "disabled": False,
    }
    variables, errors = _read_control_vars(
        reader,
        ["RegionDetails"],
        {"limit": 500, "offset": 0, "mode": "items"},
        after_failure=False,
        continuation=continuation,
    )
    assert errors == {}
    assert calls == 1
    assert variables["RegionDetails"]["items"] == values[:500]
    contract.add_variable_resume(
        variables["RegionDetails"], "run-1", "RegionDetails", requires_live_worker=True
    )
    assert variables["RegionDetails"]["resume"]["next_request"] == {
        "tool": "get_run_variables",
        "arguments": {
            "run_id": "run-1",
            "names": ["RegionDetails"],
            "offset": 500,
            "limit": 500,
            "mode": "items",
        },
    }

    store = _captured_store(continuation["values"]["RegionDetails"])
    runs_dir = tmp_path / "runs"
    _saved_run(runs_dir, "run-1")
    controller = _LiveController(store)
    context = RuntimeToolContext(controller=controller, runs_dir=runs_dir)  # type: ignore[arg-type]

    first = get_run_variables(
        context, "run-1", names=["RegionDetails"], limit=500, offset=0, mode="items"
    )
    assert first["source"] == "run_record"
    assert first["variables"]["RegionDetails"]["items"] == values[:500]
    assert first["variables"]["RegionDetails"]["resume"]["next_request"]["arguments"]["offset"] == 500
    assert controller.read_count == 0

    tail = get_run_variables(
        context, "run-1", names=["RegionDetails"], limit=500, offset=500, mode="items"
    )
    assert tail["source"] == "runtime_capture"
    assert tail["variables"]["RegionDetails"]["items"] == values[500:]
    assert first["variables"]["RegionDetails"]["items"] + tail["variables"]["RegionDetails"]["items"] == values
    assert controller.read_count == 1
    assert controller.run_count == 1

    stats = get_run_variables(
        context, "run-1", names=["Stats"], limit=500, offset=0, mode="items"
    )
    assert stats["source"] == "run_record"
    assert stats["variables"]["Stats"]["items"] == list(range(16))
    assert controller.read_count == 1
    assert controller.run_count == 1


def test_capture_budget_skips_oversized_tuple_and_none_policy() -> None:
    too_many = list(range(contract.LIGHTWEIGHT_MAX_TOTAL_ITEMS + 1))
    capture: dict[str, Any] = {
        "started": time.monotonic(), "budget_seconds": 1.0, "disabled": False,
    }
    _retain_truncated_output("Huge", too_many, capture)
    assert "Huge" not in capture.get("values", {})
    assert capture["skipped"]["Huge"]["reason"] == "total_item_budget_exceeded"

    disabled: dict[str, Any] = {
        "started": time.monotonic(), "budget_seconds": 1.0, "disabled": True,
    }
    _retain_truncated_output("Huge", list(range(804)), disabled)
    assert "Huge" not in disabled.get("values", {})
    assert disabled["skipped"]["Huge"]["reason"] == "capture_disabled"


def test_truncated_output_and_lightweight_values_have_independent_budgets() -> None:
    output_capture: dict[str, Any] = {
        "started": time.monotonic(), "budget_seconds": 1.0, "disabled": False,
    }
    _retain_truncated_output("RegionDetails", list(range(4000)), output_capture)
    assert len(output_capture["values"]["RegionDetails"]) == 4000

    lightweight = _read_lightweight_vars(
        lambda _name: [1],
        [f"Value{index:03}" for index in range(100)],
        [],
        timeout_seconds=5,
    )
    assert lightweight["budget"]["used_items"] == 100
    assert (
        len(output_capture["values"]["RegionDetails"])
        + lightweight["budget"]["used_items"]
        > contract.LIGHTWEIGHT_MAX_TOTAL_ITEMS
    )


def test_skipped_or_disabled_capture_never_advertises_a_resume_page(tmp_path: Path) -> None:
    for run_id, capture_policy, capture_skipped, skipped, reason in (
        (
            "oversized",
            contract.CAPTURE_POLICY_LIGHTWEIGHT,
            {"RegionDetails": {"reason": "total_item_budget_exceeded"}},
            {},
            "total_item_budget_exceeded",
        ),
        (
            "lightweight-skipped",
            contract.CAPTURE_POLICY_LIGHTWEIGHT,
            {},
            {"RegionDetails": {"reason": "total_budget_exceeded"}},
            "lightweight_capture_skipped",
        ),
        (
            "disabled",
            contract.CAPTURE_POLICY_NONE,
            {"RegionDetails": {"reason": "capture_disabled"}},
            {},
            "capture_disabled",
        ),
    ):
        runs_dir = tmp_path / run_id
        _saved_run(
            runs_dir,
            run_id,
            capture_policy=capture_policy,
            capture_skipped=capture_skipped,
            skipped=skipped,
        )
        context = RuntimeToolContext(
            controller=_LiveController(ObjectStore(epoch="epoch-1")),
            runs_dir=runs_dir,
        )  # type: ignore[arg-type]

        first_page = get_run_variables(
            context, run_id, names=["RegionDetails"], limit=500, offset=0, mode="items"
        )
        variable = first_page["variables"]["RegionDetails"]
        assert "resume" not in variable
        assert variable["capture_skipped"]["reason"] == reason

        if capture_policy == contract.CAPTURE_POLICY_NONE:
            complete = get_run_variables(
                context, run_id, names=["Stats"], limit=500, offset=0, mode="items"
            )["variables"]["Stats"]
            assert complete["items"] == list(range(16))
            assert complete["length"] == 16
            assert "capture_skipped" not in complete
            assert "note" not in complete

        expired = get_run_variables(
            context, run_id, names=["RegionDetails"], limit=500, offset=500, mode="items"
        )
        assert expired["error"]["kind"] == "run_expired"
        assert expired["available_from_record"] is False


def test_released_or_restarted_capture_returns_run_expired_without_rerun() -> None:
    store = _captured_store(list(range(804)))
    store.release("run-1")
    result = read_captured_variables(
        store,
        {
            "run_id": "run-1", "expected_epoch": store.epoch, "names": ["RegionDetails"],
            "limit": 500, "offset": 500, "mode": "items",
        },
    )
    assert result["error"]["kind"] == "run_expired"
    assert result["available_from_record"] is False

    after_restart = read_captured_variables(
        store,
        {
            "run_id": "run-1", "expected_epoch": "previous-epoch", "names": ["RegionDetails"],
            "limit": 500, "offset": 500, "mode": "items",
        },
    )
    assert after_restart["error"]["kind"] == "run_expired"
    assert after_restart["available_from_record"] is False


def test_live_worker_restart_falls_back_to_run_expired_without_rerun(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    _saved_run(runs_dir, "run-1")
    store = _captured_store(list(range(804)))
    controller = _LiveController(store)
    controller.worker_epoch = "restarted-worker"
    context = RuntimeToolContext(controller=controller, runs_dir=runs_dir)  # type: ignore[arg-type]

    result = get_run_variables(
        context, "run-1", names=["RegionDetails"], limit=500, offset=500, mode="items"
    )
    assert result["error"]["kind"] == "run_expired"
    assert result["available_from_record"] is False
    assert controller.read_count == 1
    assert controller.run_count == 1


def test_missing_run_record_is_structured_expired(tmp_path: Path) -> None:
    controller = _LiveController(ObjectStore(epoch="epoch-1"))
    context = RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")  # type: ignore[arg-type]
    result = get_run_variables(context, "missing-run", names=["Stats"])
    assert result["error"]["code"] == "run_expired"
    assert result["available_from_record"] is False
    assert controller.read_count == 0
    assert controller.run_count == 1


def test_t3_mcp_contract_keeps_tools_arguments_and_string_result(tmp_path: Path) -> None:
    server = create_server(RuntimeToolContext(controller=None, runs_dir=tmp_path / "runs"))
    tools = anyio.run(server.list_tools)
    assert len(tools) == 15
    run_tool = next(tool for tool in tools if tool.name == "run_hdevelop")
    variables_tool = next(tool for tool in tools if tool.name == "get_run_variables")
    assert run_tool.input_schema["required"] == ["path"]
    assert run_tool.output_schema["properties"]["result"]["type"] == "string"
    assert variables_tool.input_schema["required"] == ["run_id"]
    assert "resume.next_request" in run_tool.description
    assert "runtime_capture" in variables_tool.description
    assert "run_expired" in variables_tool.description
    assert "独立池" in run_tool.description
    assert "两池合计可超过单池上限" in run_tool.description
