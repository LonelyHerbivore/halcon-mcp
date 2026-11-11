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
import sys
from pathlib import Path
from types import SimpleNamespace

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


@pytest.mark.parametrize(
    ("missing", "expected_kind"),
    [
        (ModuleNotFoundError("No module named 'halcon'"), "package_missing"),
        (ModuleNotFoundError("官方绑定", name="halcon"), "package_missing"),
        (
            ModuleNotFoundError("No module named 'halcon_mcp.readers'"),
            "internal_dependency_missing",
        ),
        (
            ModuleNotFoundError("内部模块", name="halcon_mcp.runtime.inspector"),
            "internal_dependency_missing",
        ),
        (ModuleNotFoundError("No module named 'halcon_mcp'"), "internal_dependency_missing"),
        (ModuleNotFoundError("No module named 'my_halcon_helper'"), "unknown"),
        (ModuleNotFoundError("No module named 'halcon_mcp_extra'"), "unknown"),
        (ModuleNotFoundError("diagnostic mentions halcon"), "unknown"),
        (ModuleNotFoundError("No module named 'halcon'", name="other_dependency"), "unknown"),
    ],
)
def test_execute_job_handles_missing_binding_as_structured_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    missing: ModuleNotFoundError, expected_kind: str,
) -> None:
    script = tmp_path / "a.hdev"
    script.write_text("<hdevelop />", encoding="utf-8")

    def boom() -> object:
        raise missing

    monkeypatch.setattr(worker, "_halcon", boom)
    payload = worker.execute_job({"job_id": "j2", "script": str(script)})
    assert payload["status"] == "failed"
    assert payload["failure"]["kind"] == expected_kind
    from halcon_mcp.runtime.probes import classify_failure

    kind, detail = classify_failure(missing)
    assert kind == expected_kind
    if expected_kind != "package_missing":
        assert "mvtec-halcon" not in detail


def _halcon_failure_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, entry: str = "run",
    code: object = 3022, message: str | None = None,
) -> tuple[dict[str, object], list[str]]:
    """在官方绑定边界注入已知 HDevEngine 原错，走真实 Worker 作业分发。"""
    class HDevEngineError(Exception):
        error_code = code

    if message is None:
        message = (
            "HALCON error #3022: HALCON operator error  "
            "in procedure: 'main' line: 2, gauss_filter: \nWrong size of filter for Gauss"
        )
    events: list[str] = []

    class Call:
        def execute(self) -> None:
            events.append("execute")
            raise HDevEngineError(message)

        def get_control_var_by_name(self, _name: str) -> list[int]:
            events.append("control")
            return [7]

        def get_iconic_var_by_name(self, _name: str) -> object:
            events.append("iconic")
            raise AssertionError("失败后读取 iconic")

        get_output_iconic_param_by_name = get_iconic_var_by_name

    def load(_path: str) -> SimpleNamespace:
        if entry == "validate":
            raise HDevEngineError(message)
        return SimpleNamespace()

    fake = SimpleNamespace(
        get_system_s=lambda _name: "24.11.1.0",
        HDevEngine=lambda: SimpleNamespace(
            set_hdev_operator_impl=lambda _impl: None,
            unset_hdev_operator_impl=lambda: None,
            set_procedure_path=lambda _path: None,
        ),
        HDevProgram=load,
        HDevProgramCall=lambda _program: Call(),
        HDevProcedure=SimpleNamespace(load_external=load),
        HDevProcedureCall=lambda _procedure: Call(),
    )
    monkeypatch.setitem(sys.modules, "halcon", fake)
    monkeypatch.setitem(
        sys.modules, "halcon.hdev_operator", SimpleNamespace(HDevOperatorBase=object)
    )
    suffix = ".hdvp" if entry == "procedure" else ".hdev"
    script = tmp_path / f"main{suffix}"
    script.write_text(
        '<hdevelop>\n<procedure name="main">\n<body>\n'
        '<c>* 计入 body_line</c>\n<l>gauss_filter (Image, Smoothed, 2)</l>\n'
        '</body>\n</procedure>\n</hdevelop>\n',
        encoding="utf-8",
    )
    return {"job_id": "primary-error", "kind": entry, "script": str(script)}, events


@pytest.mark.parametrize("entry", ["run", "procedure", "validate"])
@pytest.mark.parametrize("capture", [False, True])
def test_execute_job_keeps_halcon_failure_when_source_dependency_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str, capture: bool
) -> None:
    job, events = _halcon_failure_job(tmp_path, monkeypatch, entry=entry)
    if capture:
        job.update(iconic=["Image"], capture={"iconic": ["Image"]}, observe={"image": "Image"})
    monkeypatch.setitem(sys.modules, "halcon_mcp.readers.source", None)
    payload = worker.execute_job(job)
    failure = payload["failure"]
    assert failure["error_type"] == "HDevEngineError"
    assert failure["kind"] == "operator_param"
    assert failure["error_code"] == 3022
    assert "Wrong size of filter for Gauss" in failure["message"]
    assert failure["operator"] == "gauss_filter"
    assert (failure["procedure"], failure["body_line"]) == ("main", 2)
    assert failure["physical_line"] is None
    assert failure["errors"][0]["resolved"] is False
    assert failure["errors"][0]["note"] == (
        "源码位置诊断失败，无法把 body_line 映射到物理行；原因见 errors_meta.diagnostics"
    )
    assert failure["errors_meta"]["diagnostic_status"] == "degraded"
    assert events == ([] if entry == "validate" else ["execute"])
    json.dumps(payload, allow_nan=False)


@pytest.mark.parametrize("code", [None, object(), True])
def test_execute_job_preserves_confirmed_numeric_code_from_halcon_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: object
) -> None:
    job, _events = _halcon_failure_job(tmp_path, monkeypatch, code=code)
    failure = worker.execute_job(job)["failure"]
    assert failure["error_code"] == 3022
    assert failure["kind"] == "operator_param"
    assert failure["error_type"] == "HDevEngineError"
    assert failure["physical_line"] == 5
    assert "text_limits" not in failure["errors_meta"]
    assert failure["message"].endswith("Wrong size of filter for Gauss")
    json.dumps(failure, allow_nan=False)


@pytest.mark.parametrize("code", [3022, 9999])
def test_execute_job_bounds_primary_text_after_extracting_original_location(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    from halcon_mcp.runtime.contract import RuntimeFailure

    message = (
        f"HALCON error #{code}: " + "错误详情" * 5000
        + " in procedure: 'main' line: 2, gauss_filter: Wrong size of filter for Gauss"
    )
    job, _events = _halcon_failure_job(tmp_path, monkeypatch, code=code, message=message)
    failure = worker.execute_job(job)["failure"]
    assert failure["message"] == message[:4000]
    assert len(failure["detail"]) <= 4000
    assert failure["error_code"] == code
    assert failure["error_type"] == "HDevEngineError"
    assert failure["operator"] == "gauss_filter"
    assert (failure["procedure"], failure["body_line"], failure["physical_line"]) == ("main", 2, 5)
    limits = failure["errors_meta"]["text_limits"]
    assert limits["message"] == {
        "truncated": True, "original_chars": len(message), "kept_chars": 4000, "limit": 4000,
    }
    if code == 9999:
        assert limits["detail"]["original_chars"] > 4000
    restored = RuntimeFailure.from_dict(json.loads(json.dumps(failure, allow_nan=False)))
    assert restored.errors_meta["text_limits"] == limits


def test_execute_job_bounds_traceback_and_reports_truncation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "early_failure.hdev"
    script.write_text("<hdevelop />", encoding="utf-8")

    def boom() -> object:
        raise RuntimeError("worker setup failure: " + "x" * 10000)

    monkeypatch.setattr(worker, "_halcon", boom)
    failure = worker.execute_job({"script": str(script)})["failure"]
    assert failure["error_type"] == "RuntimeError"
    assert len(failure["message"]) == 4000
    assert len(failure["traceback"]) == 2000
    assert failure["traceback"].endswith("x" * 100 + "\n")
    limit = failure["errors_meta"]["text_limits"]["traceback"]
    assert limit["truncated"] is True
    assert limit["original_chars"] > 10000
    assert limit["kept_chars"] == limit["limit"] == 2000
    json.dumps(failure, allow_nan=False)


@pytest.mark.parametrize(
    ("diagnostic", "stage"),
    [
        ("classify_runtime_error", "classification"),
        ("parse_operator_name", "operator_name"),
        ("map_error_locations", "source_mapping"),
    ],
)
def test_execute_job_retains_primary_error_when_diagnostic_helper_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, diagnostic: str, stage: str
) -> None:
    job, events = _halcon_failure_job(tmp_path, monkeypatch)

    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("diagnostic failed " + "x" * 5000)

    monkeypatch.setattr(worker, diagnostic, broken)
    failure = worker.execute_job(job)["failure"]
    assert failure["error_type"] == "HDevEngineError"
    assert failure["error_code"] == 3022
    assert "Wrong size of filter for Gauss" in failure["message"]
    assert (failure["procedure"], failure["body_line"]) == ("main", 2)
    if diagnostic != "parse_operator_name":
        assert failure["operator"] == "gauss_filter"
    meta = failure["errors_meta"]
    assert meta["diagnostic_status"] == "degraded"
    secondary = meta["diagnostics"][0]
    assert secondary["stage"] == stage
    assert secondary["error_type"] == "RuntimeError"
    assert len(secondary["message"]) <= 500
    assert secondary["message_truncated"] is True
    assert events == ["execute"]
    json.dumps(failure, allow_nan=False)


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
