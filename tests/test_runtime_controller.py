"""M9：Runtime 控制器测试（用假 Worker 验证超时/取消/崩溃/重启/清理，不需要 HALCON）。

设计：控制器只认 ``WORKER_MODULE`` 与 ``find_worker_python`` 两个接入点，这里把
它们替换成"假 Worker"（真的子进程，真的写结果文件，真的被 taskkill 杀死），因此
T9-2 的三件事——**超时/取消能杀进程、杀完能重启、不留残留子进程**——都是真实
进程级证据，而不是对 mock 的断言。

真实 HALCON 执行由 ``tests/test_runtime_halcon.py``（本机有绑定才跑）与
``scripts/e2e_m9_runtime.py`` 覆盖。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from halcon_mcp.runtime import contract, controller
from halcon_mcp.runtime.contract import (
    EXIT_CANCELLED,
    EXIT_TIMEOUT,
    KIND_TIMEOUT,
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_TIMEOUT,
    STATUS_WORKER_CRASHED,
    ContractError,
    RunRequest,
    SampleSpec,
    ValidateRequest,
)
from halcon_mcp.writers.hdevelop import render_program, write_source

FAKE_WORKER_SOURCE = '''
"""假 Worker：按 job["script"] 的文件名决定行为，协议与真 Worker 完全一致。"""
import json, os, subprocess, sys, time
from pathlib import Path

DONE = "WORKER_DONE"

def write(path, payload):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    request = json.loads(line)
    job = json.loads(Path(request["job_path"]).read_text(encoding="utf-8"))
    result_path = Path(request["result_path"])
    # Ticket #8：标记文件是「同一会话里新 Worker」的证据——取消/断连回收整棵树后，
    # 下一次调用必须拉起**新**进程。延迟一会再写，模拟真实 Worker 的启动耗时。
    if job.get("kind") == "run" and os.environ.get("FAKE_WORKER_SPAWN_MARK"):
        time.sleep(float(os.environ.get("FAKE_WORKER_SPAWN_DELAY", "1.0")))
        with open(os.environ["FAKE_WORKER_SPAWN_MARK"], "a", encoding="utf-8") as mark:
            mark.write(f"{os.getpid()}\\n")
    base = {"job_id": job["job_id"], "halcon_version": "24.11.1.0",
            "python_version": "fake", "pid": os.getpid(),
            "dev_calls": ["dev_open_window", "dev_close_window"],
            "dev_closed_windows": 1}
    if job.get("kind") == "view":
        # 视图作业没有 script：把 Worker 收到的 image_path 原样回传，供测试核对
        # 「控制器在派发前已把相对路径绝对化」。
        base.update(status="ok", ok=True, view_id="view_fake0001",
                    received_image_path=job.get("image_path"))
        write(result_path, base)
        print(DONE + " " + str(job["job_id"]), flush=True)
        continue
    name = Path(job["script"]).name
    if name.startswith("slow"):
        # 先把子进程 PID 落盘，供测试核对 taskkill /T 是否连子进程一起收掉。
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        Path(str(result_path) + ".child").write_text(str(child.pid), encoding="utf-8")
        time.sleep(300)
    elif name.startswith("crash"):
        os._exit(3)
    elif name.startswith("fail"):
        base.update(status="failed", failure={
            "kind": "program_syntax",
            "message": "there is an invalid program line: 4",
            "error_code": 4, "error_type": "HDevEngineError",
            "procedure": "main", "body_line": 4, "physical_line": 9,
            "statement": "B := )(", "process_alive": True,
        })
        write(result_path, base)
    elif name.startswith("broken"):
        write(result_path, {"job_id": job["job_id"], "status": "failed"})
        print("garbage line from worker", flush=True)
    elif name.startswith("swapiconic"):
        # 模拟「加载 A 之后、回执之前同一路径被换成 B」：回执里的路径仍是 A，
        # 但磁盘内容已经不是加载时的那一份。
        applied = {k: str(v) for k, v in (job.get("iconic_inputs") or {}).items()}
        for value in applied.values():
            Path(value).write_bytes(b"swapped-during-run")
        base.update(status="ok", duration_ms=1.5, applied_iconic_inputs=applied,
                    variables={}, iconic={})
        write(result_path, base)
    else:
        sample = job.get("sample") or {}
        limit = int(sample.get("limit", 16))
        base.update(
            status="ok",
            duration_ms=1.5,
            variables={
                "CoinCount": {
                    "length": 1, "element_types": ["int"], "contains_float": False,
                    "mode": "summary", "limit": limit, "returned": 1,
                    "items": [16], "truncated": False, "next_offset": None,
                }
            },
            iconic={},
        )
        write(result_path, base)
    print(DONE + " " + str(job["job_id"]), flush=True)
'''


def _pid_alive(pid: int) -> bool:
    """Windows 上用 tasklist 判断 PID 是否仍在（不依赖 psutil）。"""
    if pid <= 0:
        return False
    proc = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )
    return str(pid) in proc.stdout


@pytest.fixture()
def fake_env(workdir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把控制器接到假 Worker 上，并把 runs/work 目录放进 tmp。"""
    package = workdir / "fakeworker"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "fake_worker.py").write_text(FAKE_WORKER_SOURCE, encoding="utf-8")
    monkeypatch.syspath_prepend(str(workdir))
    monkeypatch.setattr(controller, "WORKER_MODULE", "fakeworker.fake_worker")
    monkeypatch.setattr(controller, "find_worker_python", lambda explicit=None: Path(sys.executable))
    # dll_env 会重写 PYTHONPATH；确保假 Worker 的父目录在其中。
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(workdir), str(Path.cwd() / "src")]))
    return workdir


def _config(workdir: Path) -> controller.RuntimeWorkerConfig:
    return controller.RuntimeWorkerConfig(
        home=workdir / "home",
        work_dir=workdir / "work",
    )


def _script(workdir: Path, name: str) -> Path:
    path = workdir / "scripts" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    write_source(path, render_program(statements=("A := 1",)), overwrite=True)
    return path


# ---------------------------------------------------------------------------
# 正常路径与失败路径
# ---------------------------------------------------------------------------


def test_run_returns_run_id_version_and_variables(fake_env: Path) -> None:
    workdir = fake_env
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(
            RunRequest(
                script=_script(workdir, "ok.hdev"),
                outputs=("CoinCount",),
                sample=SampleSpec(limit=4, mode="items"),
            )
        )
    assert result["status"] == STATUS_OK
    assert result["ok"] is True
    assert result["exit_status"] == 0
    assert result["run_id"].startswith("run_")
    assert result["halcon_version"] == "24.11.1.0"
    assert result["script_sha256"] == result["executed_script_sha256"]
    assert result["variables"]["CoinCount"]["items"] == [16]
    assert result["source_unchanged"] is True
    assert result["worker"]["pid"] > 0
    # 运行记录必须落盘，get_run_variables 才能不重跑就读到。
    record = json.loads((Path(result["run_dir"]) / "run.json").read_text(encoding="utf-8"))
    assert record["run_id"] == result["run_id"]


def test_failed_run_reports_error_location_and_keeps_variables(fake_env: Path) -> None:
    workdir = fake_env
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(RunRequest(script=_script(workdir, "fail.hdev")))
    assert result["status"] == STATUS_FAILED
    assert result["ok"] is False
    assert result["exit_status"] == 1
    failure = result["failure"]
    assert failure["kind"] == "program_syntax"
    assert failure["body_line"] == 4
    assert failure["physical_line"] == 9
    assert failure["process_alive"] is True


def test_worker_crash_is_distinguished_from_failure(fake_env: Path) -> None:
    workdir = fake_env
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(RunRequest(script=_script(workdir, "crash.hdev")))
    assert result["status"] == STATUS_WORKER_CRASHED
    assert result["exit_status"] == -1
    assert result["failure"]["kind"] == "unknown"
    # 崩溃后控制器已丢弃句柄，下一次运行会拉起新进程。
    assert result["worker"]["restarts"] >= 1


def test_worker_protocol_noise_is_reported_not_fatal(fake_env: Path) -> None:
    """Worker 往 stdout 打非协议内容时，结论仍以结果文件为准并留痕。"""
    workdir = fake_env
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(RunRequest(script=_script(workdir, "broken.hdev")))
        ctl.close()
    assert result["status"] == STATUS_FAILED
    # 崩溃/完成后读取 stdout 才能看到残留行；这里只要求字段存在且不抛异常。
    assert "stdout" in result["worker"]


# ---------------------------------------------------------------------------
# 超时 / 取消 / 重启 / 无残留
# ---------------------------------------------------------------------------


def test_timeout_kills_process_tree_and_reports_124(fake_env: Path) -> None:
    workdir = fake_env
    script = _script(workdir, "slow.hdev")
    ctl = controller.RuntimeController(_config(workdir))
    try:
        started = time.monotonic()
        result = ctl.run(RunRequest(script=script, timeout_seconds=2.0))
        elapsed = time.monotonic() - started
    finally:
        ctl.close()
    assert result["status"] == STATUS_TIMEOUT
    assert result["exit_status"] == EXIT_TIMEOUT
    assert result["failure"]["kind"] == KIND_TIMEOUT
    assert elapsed < 60, "超时必须真的打断 Worker，而不是等它自己结束"
    worker_pid = result["worker"]["pid"]
    assert not _pid_alive(worker_pid), "Worker 进程必须已被杀死"
    kill = result["worker"]["kill"]
    assert kill["returncode_after"] is not None


def test_timeout_also_kills_grandchildren(fake_env: Path) -> None:
    """T9-2：必须杀掉**整棵**进程树，否则 HALCON 拉起的子进程会残留。"""
    workdir = fake_env
    script = _script(workdir, "slow.hdev")
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(RunRequest(script=script, timeout_seconds=2.0))
    child_file = Path(str(Path(result["run_dir"]) / "worker-result.json") + ".child")
    assert child_file.is_file(), "假 Worker 应已把子进程 PID 落盘"
    child_pid = int(child_file.read_text(encoding="utf-8").strip())
    assert not _pid_alive(child_pid), "taskkill /T 必须连子进程一起结束"


def test_run_after_timeout_restarts_worker_and_succeeds(fake_env: Path) -> None:
    workdir = fake_env
    ctl = controller.RuntimeController(_config(workdir))
    try:
        timed_out = ctl.run(RunRequest(script=_script(workdir, "slow.hdev"), timeout_seconds=1.5))
        assert timed_out["status"] == STATUS_TIMEOUT
        first_pid = timed_out["worker"]["pid"]
        after = ctl.run(RunRequest(script=_script(workdir, "ok.hdev"), outputs=("CoinCount",)))
    finally:
        ctl.close()
    assert after["status"] == STATUS_OK
    assert after["worker"]["restarts"] >= 1
    assert after["worker"]["pid"] != first_pid, "超时后必须拉起新进程，而不是复用被杀的那个"


def test_cancel_is_distinguished_from_timeout(fake_env: Path) -> None:
    workdir = fake_env
    ctl = controller.RuntimeController(_config(workdir))
    cancel_event = threading.Event()
    threading.Timer(1.0, cancel_event.set).start()
    try:
        result = ctl.run(
            RunRequest(script=_script(workdir, "slow.hdev"), timeout_seconds=60),
            cancel_event=cancel_event,
        )
    finally:
        ctl.close()
    assert result["status"] == STATUS_CANCELLED
    assert result["exit_status"] == EXIT_CANCELLED
    assert result["worker"]["cancel"] is True
    assert not _pid_alive(result["worker"]["pid"])


def test_close_leaves_no_worker_process(fake_env: Path) -> None:
    workdir = fake_env
    ctl = controller.RuntimeController(_config(workdir))
    result = ctl.run(RunRequest(script=_script(workdir, "ok.hdev")))
    pid = result["worker"]["pid"]
    assert _pid_alive(pid)
    ctl.close()
    deadline = time.monotonic() + 10
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _pid_alive(pid), "close() 之后不得留下 Worker 进程"


def test_worker_is_reused_within_a_session(fake_env: Path) -> None:
    """同一会话内连续运行复用同一进程（HDevEngine 启动成本 1–3 s）。"""
    workdir = fake_env
    with controller.RuntimeController(_config(workdir)) as ctl:
        first = ctl.run(RunRequest(script=_script(workdir, "ok.hdev")))
        second = ctl.run(RunRequest(script=_script(workdir, "ok.hdev")))
    assert first["worker"]["pid"] == second["worker"]["pid"]
    assert second["worker"]["restarts"] == 0


# ---------------------------------------------------------------------------
# 源文件不变 / 隔离副本 / 常量改写
# ---------------------------------------------------------------------------


def test_constants_rewrite_uses_isolated_copy(fake_env: Path) -> None:
    workdir = fake_env
    source = workdir / "scripts" / "coins.hdev"
    source.parent.mkdir(parents=True, exist_ok=True)
    write_source(
        source,
        render_program(statements=("DynOffset := 5", "A := 1")),
        overwrite=True,
    )
    before = controller.file_sha256(source)
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(RunRequest(script=source, constants={"DynOffset": 12}))
    assert result["isolated_copy"] is True
    assert result["script_sha256"] == before
    assert result["source_unchanged"] is True
    assert controller.file_sha256(source) == before, "原始 .hdev 必须字节不变"
    assert result["constants_applied"]["DynOffset"]["new_literal"] == "12"
    executed = Path(result["executed_script"])
    assert executed != source
    assert "DynOffset := 12" in executed.read_text(encoding="utf-8")
    assert "DynOffset := 5" in source.read_text(encoding="utf-8")


def test_run_without_constants_executes_original_file(fake_env: Path) -> None:
    workdir = fake_env
    source = _script(workdir, "plain.hdev")
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(RunRequest(script=source))
    assert result["isolated_copy"] is False
    assert Path(result["executed_script"]) == source.resolve()


def test_run_reports_input_hashes(fake_env: Path) -> None:
    workdir = fake_env
    image = workdir / "scripts" / "img.png"
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"png-bytes")
    source = workdir / "scripts" / "reads.hdev"
    write_source(
        source,
        render_program(statements=("read_image (Image, 'img.png')",)),
        overwrite=True,
    )
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(RunRequest(script=source))
    entry = result["inputs"][0]
    assert entry["exists"] is True
    assert entry["sha256"] == controller.file_sha256(image)
    assert entry["bytes"] == len(b"png-bytes")


def test_input_hashes_are_sampled_before_execution(fake_env: Path) -> None:
    """输入指纹必须是执行**前**采样：执行后内容变了要能看出来。"""
    workdir = fake_env
    image = workdir / "scripts" / "swap.png"
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"before-bytes")
    before_sha = controller.file_sha256(image)
    source = workdir / "scripts" / "swapiconic.hdev"
    write_source(source, render_program(statements=("dev_update_off ()",)), overwrite=True)
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(
            RunRequest(
                script=source,
                iconic_inputs={"Image": image},
            )
        )
    entry = result["inputs"][0]
    assert entry["source"] == contract.INPUT_SOURCE_ICONIC
    assert entry["sha256_before"] == before_sha
    assert entry["sha256"] == controller.file_sha256(image)
    assert entry["sha256"] != before_sha, "假 Worker 已在执行期间替换内容"
    assert entry["content_changed"] is True


def test_missing_input_file_is_recorded_not_fatal(fake_env: Path) -> None:
    workdir = fake_env
    source = workdir / "scripts" / "reads_missing.hdev"
    write_source(
        source,
        render_program(statements=("read_image (Image, 'nope.png')",)),
        overwrite=True,
    )
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(RunRequest(script=source))
    # 输入哈希只做记录；是否真的失败由 HALCON 决定（假 Worker 永远成功）。
    assert result["inputs"][0]["exists"] is False
    assert result["status"] == STATUS_OK


# ---------------------------------------------------------------------------
# 请求拒绝（不启动 Worker）
# ---------------------------------------------------------------------------


def test_missing_script_is_rejected_before_spawning(fake_env: Path) -> None:
    workdir = fake_env
    with controller.RuntimeController(_config(workdir)) as ctl:
        with pytest.raises(ContractError, match="不存在或不可访问"):
            ctl.run(RunRequest(script=workdir / "nope.hdev"))
        assert ctl._worker is None  # noqa: SLF001 - 断言确实没拉起进程


def test_unsupported_suffix_is_rejected(fake_env: Path) -> None:
    workdir = fake_env
    txt = workdir / "notes.txt"
    txt.write_text("x", encoding="utf-8")
    with (
        controller.RuntimeController(_config(workdir)) as ctl,
        pytest.raises(ContractError, match="只接受"),
    ):
        ctl.run(RunRequest(script=txt))


def test_allowed_roots_boundary(fake_env: Path) -> None:
    workdir = fake_env
    allowed = workdir / "allowed"
    allowed.mkdir(parents=True, exist_ok=True)
    outside = workdir / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    script = outside / "s.hdev"
    write_source(script, render_program(statements=("A := 1",)), overwrite=True)
    config = controller.RuntimeWorkerConfig(
        home=workdir / "home",
        work_dir=workdir / "work",
        allowed_roots=(allowed,),
    )
    with (
        controller.RuntimeController(config) as ctl,
        pytest.raises(ContractError, match="授权工作目录"),
    ):
        ctl.run(RunRequest(script=script))


def test_view_resolves_relative_image_path_before_dispatch(
    fake_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M11 回归：CLI 传相对路径时，控制器必须先绝对化再授权检查与派发。

    曾经的现象：``relative_to`` 拿相对路径与绝对根比较恒失败 → 合法图像被判越界；
    即便绕过检查，Worker 的 CWD 是 ``work/``，相对路径照样会变成「文件不存在」。
    这里断言两件事：授权通过、Worker 收到的是绝对路径。
    """
    workdir = fake_env
    (workdir / "img").mkdir(parents=True, exist_ok=True)
    image = workdir / "img" / "a.png"
    image.write_bytes(b"not a real png")
    monkeypatch.chdir(workdir)
    config = controller.RuntimeWorkerConfig(
        home=workdir / "home",
        work_dir=workdir / "work",
        allowed_roots=(workdir,),
    )
    with controller.RuntimeController(config) as ctl:
        result = ctl.view("open", {"viewport_width": 64, "viewport_height": 64},
                          image_path=Path("img/a.png"))
    assert result["ok"] is True
    assert result["received_image_path"] == str(image.resolve())


def test_view_rejects_image_outside_allowed_roots(fake_env: Path) -> None:
    workdir = fake_env
    allowed = workdir / "allowed"
    allowed.mkdir(parents=True, exist_ok=True)
    outside = workdir / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    image = outside / "a.png"
    image.write_bytes(b"x")
    config = controller.RuntimeWorkerConfig(
        home=workdir / "home",
        work_dir=workdir / "work",
        allowed_roots=(allowed,),
    )
    with (
        controller.RuntimeController(config) as ctl,
        pytest.raises(ContractError, match="授权工作目录"),
    ):
        ctl.view("open", {}, image_path=image)


def test_validate_returns_procedures(fake_env: Path) -> None:
    workdir = fake_env
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.validate(ValidateRequest(script=_script(workdir, "ok.hdev")))
    assert result["status"] == STATUS_OK
    assert result["ok"] is True
    assert result["exit_status"] == 0
    assert result["script_sha256"] == controller.file_sha256(workdir / "scripts" / "ok.hdev")


# ---------------------------------------------------------------------------
# 运行记录读取（get_run_variables 的后端）
# ---------------------------------------------------------------------------


def test_load_run_rejects_traversal_and_unknown_ids(fake_env: Path) -> None:
    config = _config(fake_env)
    for bad in ("", "  ", "../etc", "a/b", "a\\b", "..", "missing-run"):
        with pytest.raises(ContractError):
            controller.load_run(config, bad)


def test_select_variables_resamples_from_record(fake_env: Path) -> None:
    workdir = fake_env
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(
            RunRequest(
                script=_script(workdir, "ok.hdev"),
                outputs=("CoinCount",),
                sample=SampleSpec(limit=8, mode="items"),
            )
        )
    record = controller.load_run(_config(workdir), result["run_id"])
    payload = controller.select_variables(record, ["CoinCount"], limit=4, offset=0, mode="items")
    assert payload["variables"]["CoinCount"]["items"] == [16]
    assert payload["missing"] == []
    assert payload["source"] == "run_record"


def test_select_variables_reports_missing_names(fake_env: Path) -> None:
    workdir = fake_env
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(RunRequest(script=_script(workdir, "ok.hdev"), outputs=("CoinCount",)))
    record = controller.load_run(_config(workdir), result["run_id"])
    payload = controller.select_variables(record, ["Nope"], limit=4, offset=0, mode="items")
    assert payload["variables"] == {}
    assert payload["missing"] == ["Nope"]
    assert "不在本 run" in payload["missing_note"]


def test_select_variables_marks_offsets_beyond_saved_items(fake_env: Path) -> None:
    """记录里只存了采样页；超出范围必须明确说不可补取，而不是回空数组装作成功。"""
    workdir = fake_env
    with controller.RuntimeController(_config(workdir)) as ctl:
        result = ctl.run(
            RunRequest(
                script=_script(workdir, "ok.hdev"),
                outputs=("CoinCount",),
                sample=SampleSpec(limit=1, mode="items"),
            )
        )
    record = controller.load_run(_config(workdir), result["run_id"])
    payload = controller.select_variables(record, ["CoinCount"], limit=4, offset=5, mode="items")
    entry = payload["variables"]["CoinCount"]
    assert entry["available_from_record"] is False
    assert "提高 sample.limit" in entry["note"]


# ---------------------------------------------------------------------------
# dll_env / 解释器发现
# ---------------------------------------------------------------------------


def test_dll_env_adds_package_root_and_halcon_bin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HALCONROOT", r"F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady")
    monkeypatch.delenv("HALCON_MCP_HALCON_BIN", raising=False)
    env = controller.dll_env({"PATH": ""})
    assert env["PYTHONIOENCODING"] == "utf-8"
    assert "src" in env["PYTHONPATH"]
    # HALCON bin 目录存在于本机时必须被前插到 PATH。
    if Path(controller.DEFAULT_HALCON_BIN).is_dir():
        assert str(controller.DEFAULT_HALCON_BIN) in env["PATH"]


def test_dll_env_does_not_duplicate_existing_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = str(controller.DEFAULT_HALCON_BIN)
    monkeypatch.delenv("HALCON_MCP_HALCON_BIN", raising=False)
    monkeypatch.delenv("HALCONROOT", raising=False)
    env = controller.dll_env({"PATH": bin_dir + os.pathsep + "C:/Windows"})
    assert env["PATH"].lower().count(bin_dir.lower()) == 1


def test_find_worker_python_prefers_explicit_argument(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fake_has_binding(python: Path) -> bool:
        calls.append(str(python))
        return True

    monkeypatch.setattr(controller, "_has_binding", fake_has_binding)
    monkeypatch.delenv("HALCON_MCP_RUNTIME_PYTHON", raising=False)
    found = controller.find_worker_python(Path(sys.executable))
    assert found == Path(sys.executable)
    assert calls == [str(sys.executable)]


def test_find_worker_python_raises_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(controller, "_has_binding", lambda python: False)
    monkeypatch.delenv("HALCON_MCP_RUNTIME_PYTHON", raising=False)
    with pytest.raises(controller.RuntimeUnavailable, match="mvtec-halcon"):
        controller.find_worker_python(None)
