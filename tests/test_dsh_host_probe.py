"""Output of the real DSH Host's tool registry and invocation seam."""

from scripts.probe_dsh_host import acceptance_ok


def test_dsh_host_probe_requires_real_successful_tool_calls() -> None:
    expected = {
        "status": "passed",
        "knowledge": {"ok": True, "name": "threshold", "isError": False},
        "validate": {"ok": True, "isError": False},
        "run": {"ok": True, "value": 42, "isError": False},
    }
    assert acceptance_ok(expected)
    assert not acceptance_ok({**expected, "status": "waiting"})
    assert not acceptance_ok({**expected, "run": {"ok": True, "value": 43}})
    assert not acceptance_ok({**expected, "validate": {"ok": False}})
    assert not acceptance_ok({**expected, "validate": {"ok": True, "isError": True}})
    assert not acceptance_ok({**expected, "knowledge": {"ok": True, "name": "other"}})
    assert not acceptance_ok({"status": "passed"})
