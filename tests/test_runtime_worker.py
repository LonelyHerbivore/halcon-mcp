"""M9：Worker 子进程的纯逻辑与协议测试（不需要真实 HALCON）。

两条来自 M8 验收的必修项在这里守住，避免「只有本机装上 HALCON 才发现」：

- **N1**：``dev_close_window`` 必须真的调用 ``halcon.close_window`` 并置空句柄，
  不能像 M8 探针那样只记录（实测 800×800 每窗约 5 MB 且不随引用释放）；
- **D2**：``dev_*`` 必须覆盖绑定基类声明的全部 17 个方法，漏一个会被 HALCON
  包成 ``#5``，整份程序在那一行失败。

其余为作业协议：结果原子落盘、失败不抛、坏作业也能给出结构化结论。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from halcon_mcp.runtime import worker


class _FakeHandle:
    def __init__(self, name: str) -> None:
        self.name = name
        self.closed = False


class _FakeHalcon:
    """最小的 halcon 替身：只实现 SilentDevOperators 用到的三个入口。"""

    def __init__(self) -> None:
        self.opened: list[_FakeHandle] = []
        self.closed: list[_FakeHandle] = []
        self.close_errors: list[BaseException] = []

    def open_window(self, *_args: object) -> _FakeHandle:
        handle = _FakeHandle(f"win{len(self.opened) + 1}")
        self.opened.append(handle)
        return handle

    def close_window(self, handle: _FakeHandle) -> None:
        if self.close_errors:
            raise self.close_errors.pop(0)
        handle.closed = True
        self.closed.append(handle)


@pytest.fixture()
def fake_halcon(monkeypatch: pytest.MonkeyPatch) -> _FakeHalcon:
    fake = _FakeHalcon()
    monkeypatch.setattr(worker, "_halcon", lambda: fake)
    return fake


# ---------------------------------------------------------------------------
# N1：dev_close_window 必须真关
# ---------------------------------------------------------------------------


def test_dev_close_window_really_closes_and_clears(fake_halcon: _FakeHalcon) -> None:
    recorder = worker.SilentDevOperators()
    handle = recorder.dev_open_window([0], [0], [800], [800], ["black"])
    assert handle is fake_halcon.opened[0]
    recorder.dev_close_window()
    assert fake_halcon.closed == [handle], "必须真的调用 halcon.close_window"
    assert handle.closed is True
    assert recorder._window is None
    assert recorder._closed_windows == 1
    # 重复关闭是 no-op，不重复调用 close_window。
    recorder.dev_close_window()
    assert len(fake_halcon.closed) == 1


def test_dev_open_window_closes_previous_window(fake_halcon: _FakeHalcon) -> None:
    """同一 recorder 连续 open 而不 close 时也要回收，避免线性累积。"""
    recorder = worker.SilentDevOperators()
    recorder.dev_open_window([0], [0], [64], [64], ["black"])
    recorder.dev_open_window([0], [0], [64], [64], ["black"])
    assert len(fake_halcon.opened) == 2
    assert fake_halcon.opened[0].closed is True
    assert fake_halcon.opened[1].closed is False
    assert recorder._closed_windows == 1


def test_close_releases_residual_window(fake_halcon: _FakeHalcon) -> None:
    recorder = worker.SilentDevOperators()
    handle = recorder.dev_open_window([0], [0], [32], [32], ["black"])
    recorder.close()
    assert handle.closed is True
    recorder.close()  # 幂等
    assert len(fake_halcon.closed) == 1


def test_close_survives_halcon_errors(fake_halcon: _FakeHalcon) -> None:
    """关闭失败不能让作业结果变成崩溃：窗口泄漏是次要问题，结论才是主要问题。"""
    fake_halcon.close_errors.append(RuntimeError("boom"))
    recorder = worker.SilentDevOperators()
    recorder.dev_open_window([0], [0], [16], [16], ["black"])
    recorder.dev_close_window()
    assert recorder._window is None


def test_dev_operators_record_calls(fake_halcon: _FakeHalcon) -> None:
    recorder = worker.SilentDevOperators()
    recorder.dev_clear_window()
    recorder.dev_set_color(["green"])
    recorder.dev_display(object())
    recorder.dev_set_part([0], [0], [10], [10])
    assert recorder.calls == ["dev_clear_window", "dev_set_color", "dev_display", "dev_set_part"]


# ---------------------------------------------------------------------------
# D2：17 个 dev_* 全覆盖
# ---------------------------------------------------------------------------


def test_dev_operator_names_cover_implementation() -> None:
    missing = [
        name
        for name in worker.DEV_OPERATOR_NAMES
        if not callable(getattr(worker.SilentDevOperators, name, None))
    ]
    assert missing == []


def test_dev_operator_names_are_unique_and_complete() -> None:
    assert len(worker.DEV_OPERATOR_NAMES) == 17
    assert len(set(worker.DEV_OPERATOR_NAMES)) == 17
    assert "dev_clear_window" in worker.DEV_OPERATOR_NAMES
    assert "dev_close_window" in worker.DEV_OPERATOR_NAMES


def test_dev_impl_rejects_incomplete_recorder(fake_halcon: _FakeHalcon) -> None:
    """漏实现必须在构造时暴露，而不是等 HALCON 包成 #5。"""
    pytest.importorskip("halcon")
    with pytest.raises(TypeError, match="缺少 dev_"):
        worker._dev_impl(object())  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 作业协议
# ---------------------------------------------------------------------------


def test_execute_job_reports_unreadable_script_without_raising(tmp_path: Path) -> None:
    payload = worker.execute_job({"job_id": "j", "script": str(tmp_path / "nope.hdev")})
    assert payload["job_id"] == "j"
    assert payload["status"] == "failed"
    assert payload["failure"]["kind"] in {"unknown", "invalid_request"}


def test_execute_job_handles_missing_binding_as_structured_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "a.hdev"
    script.write_text("<hdevelop />", encoding="utf-8")

    def boom() -> object:
        raise ModuleNotFoundError("No module named 'halcon'")

    monkeypatch.setattr(worker, "_halcon", boom)
    payload = worker.execute_job({"job_id": "j2", "script": str(script)})
    assert payload["status"] == "failed"
    assert payload["failure"]["kind"] == "package_missing"


def test_serve_writes_result_and_done_marker(tmp_path: Path) -> None:
    job_path = tmp_path / "job.json"
    result_path = tmp_path / "result.json"
    job_path.write_text(
        json.dumps({"job_id": "job-1", "script": str(tmp_path / "nope.hdev")}),
        encoding="utf-8",
    )
    request = json.dumps(
        {"job_id": "job-1", "job_path": str(job_path), "result_path": str(result_path)}
    )
    stdout = io.StringIO()
    rc = worker.serve(io.StringIO(request + "\n"), stdout)
    assert rc == 0
    assert stdout.getvalue().strip() == f"{worker.DONE_MARKER} job-1"
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    assert payload["job_id"] == "job-1"
    assert payload["status"] == "failed"


def test_serve_ignores_blank_lines_and_bad_json(tmp_path: Path) -> None:
    stdout = io.StringIO()
    rc = worker.serve(io.StringIO("\n   \nnot-json\n"), stdout)
    assert rc == 0
    assert stdout.getvalue() == ""


def test_serve_reports_unreadable_job_file(tmp_path: Path) -> None:
    """作业文件读不到时也要落一份结果，父进程不能只看到「无结果」。"""
    result_path = tmp_path / "r.json"
    request = json.dumps(
        {"job_id": "j3", "job_path": str(tmp_path / "nope.json"), "result_path": str(result_path)}
    )
    worker.serve(io.StringIO(request + "\n"), io.StringIO())
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    assert payload["status"] == "failed"
    assert payload["failure"]["kind"] == "invalid_request"


def test_write_result_is_atomic_and_utf8(tmp_path: Path) -> None:
    target = tmp_path / "out.json"
    worker._write_result(target, {"note": "中文", "value": 1})
    assert json.loads(target.read_text(encoding="utf-8"))["note"] == "中文"
    assert not target.with_suffix(".json.tmp").exists()


def test_parse_helpers_match_halcon_messages() -> None:
    from halcon_mcp.runtime.contract import parse_error_location, parse_operator_name

    assert parse_error_location(
        "HALCON error #5200: HALCON operator error  in procedure: 'main' line: 5, read_image:"
    ) == ("main", 5)
    assert parse_operator_name(
        "HALCON error #5200: ... in procedure: 'main' line: 5, read_image:"
    ) == "read_image"


def test_failure_from_exception_keeps_named_error_legacy_fields() -> None:
    """#38 P0 回归：Worker 真实失败链路不得丢掉具名运行错误的定位字段。

    这条走 ``_failure_from_exception``（即 run/validate 失败时真正调用的路径），
    不是只测解析函数。
    """
    from halcon_mcp.runtime import worker

    script = (
        '<?xml version="1.0"?>\n<hdevelop>\n  <procedure name="main">\n'
        "    <body>\n      <l>A := 1</l>\n"
        "      <l>read_image (Im, 'x.png')</l>\n    </body>\n"
        "  </procedure>\n</hdevelop>\n"
    )
    message = (
        "HALCON error #1201: HALCON operator error  "
        "in procedure: 'main' line: 2, read_image: \nWrong type of control parameter 1"
    )

    class _FakeError(Exception):
        pass

    failure = worker._failure_from_exception(
        _FakeError(message),
        script_text=script,
        relative_path_used=False,
        cwd_before=".",
        location_source={},
    )
    assert failure["procedure"] == "main"
    assert failure["body_line"] == 2
    assert failure["physical_line"] is not None
    assert failure["statement"] == "read_image (Im, 'x.png')"
    assert len(failure["errors"]) == 1
    assert failure["errors"][0]["resolved"] is True
