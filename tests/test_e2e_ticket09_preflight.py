"""Ticket #9 e2e 脚本的轻量回归（不需要 HALCON、不启动任何真实执行）。

覆盖两类「会让真实槽被浪费」的缺陷：

1. 传给 ``find_worker_python`` 的类型必须符合契约（``Path | None``），
   传 ``str`` 会在内部 ``is_file()`` 处抛 AttributeError；
2. E9-0 的异常分类必须精确——环境缺失记 SKIP 且退出 0，**脚本自身编程错误**
   必须记 FAIL 并非零退出，否则真实失败会伪装成「跳过」。

前两个用例用「假解释器文件 + 失败桩」在 E9-0 就返回，不会启动服务；第三个用例
直接测分类逻辑，因此全程不派任何子进程。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "e2e_ticket09_deadline.py"


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location("e2e_ticket09", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def e2e() -> Any:
    return _load_module()


def test_runtime_python_argument_reaches_find_worker_python_as_a_path(
    e2e: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """传进去的必须是 ``Path``，不是 ``str``（契约是 ``Path | None``）。"""
    from halcon_mcp.runtime import controller as controller_mod

    seen: list[Any] = []

    def fake_find(explicit: Any = None) -> Path:
        seen.append(explicit)
        assert isinstance(explicit, Path), f"契约要求 Path，实际收到 {type(explicit).__name__}"
        # 抛「环境缺失」让脚本在 E9-0 就结束：本用例只验类型，不启动服务。
        raise controller_mod.RuntimeUnavailable("测试桩：仅验证参数类型")

    monkeypatch.setattr(controller_mod, "find_worker_python", fake_find)
    runtime_python = tmp_path / "python.exe"
    runtime_python.write_bytes(b"")

    exit_code = e2e.main([
        "--workdir", str(tmp_path / "wd"),
        "--runtime-python", str(runtime_python),
    ])

    assert seen and isinstance(seen[0], Path)
    assert exit_code == 0


def test_programming_error_in_preflight_is_reported_as_failure_not_skip(
    e2e: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """脚本自身的编程错误必须 FAIL + 非零退出，不能伪装成 SKIP。"""
    from halcon_mcp.runtime import controller as controller_mod

    def boom(explicit: Any = None) -> Path:
        raise AttributeError("'str' object has no attribute 'is_file'")

    monkeypatch.setattr(controller_mod, "find_worker_python", boom)
    runtime_python = tmp_path / "python.exe"
    runtime_python.write_bytes(b"")
    workdir = tmp_path / "wd"

    exit_code = e2e.main([
        "--workdir", str(workdir),
        "--runtime-python", str(runtime_python),
    ])

    assert exit_code == 1
    payload = json.loads((workdir / "evidence.json").read_text(encoding="utf-8"))
    entry = payload["results"][0]
    assert entry["status"] == "FAIL", entry
    assert "AttributeError" in entry["detail"]


def test_missing_binding_is_reported_as_skip_with_zero_exit(
    e2e: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真正的环境缺失（RuntimeUnavailable）仍记 SKIP 并返回 0。"""
    from halcon_mcp.runtime import controller as controller_mod

    def unavailable(explicit: Any = None) -> Path:
        raise controller_mod.RuntimeUnavailable("没有可用的 halcon 绑定")

    monkeypatch.setattr(controller_mod, "find_worker_python", unavailable)
    runtime_python = tmp_path / "python.exe"
    runtime_python.write_bytes(b"")
    workdir = tmp_path / "wd"

    exit_code = e2e.main([
        "--workdir", str(workdir),
        "--runtime-python", str(runtime_python),
    ])

    assert exit_code == 0
    payload = json.loads((workdir / "evidence.json").read_text(encoding="utf-8"))
    assert payload["results"][0]["status"] == "SKIP"


def test_serve_command_passes_every_allow_root(e2e: Any, tmp_path: Path) -> None:
    """``--allow-root`` 是 append 语义：两个根必须各传一次，一个都不能丢。

    丢掉 workdir 根会让隔离慢副本被服务以 ``invalid_request`` 拒绝（真实槽已
    因此浪费过一次），丢掉原件根会让只读输入越界。
    """
    materials = tmp_path / "materials"
    workdir = tmp_path / "wd"
    command = e2e.serve_command(
        python=Path("python.exe"),
        allow_roots=(materials, workdir),
        runs_dir=tmp_path / "runs",
        runtime_python=Path("runtime-python.exe"),
    )

    roots = [command[i + 1] for i, token in enumerate(command) if token == "--allow-root"]
    assert roots == [str(materials), str(workdir)]
    assert command.count("--allow-root") == 2


def test_authorized_inputs_check_rejects_paths_outside_the_roots(
    e2e: Any, tmp_path: Path
) -> None:
    """启动前的静态核对必须拦住越界路径（不启动任何进程）。"""
    materials = tmp_path / "materials"
    workdir = tmp_path / "wd"
    outside = tmp_path / "outside"
    for directory in (materials, workdir, outside):
        directory.mkdir()
    inside_script = materials / "a.hdev"
    inside_script.write_text("x", encoding="utf-8")
    outside_script = outside / "b.hdev"
    outside_script.write_text("x", encoding="utf-8")

    e2e.assert_inputs_authorized(
        allow_roots=(materials, workdir),
        scripts=(inside_script,),
        images=(),
    )

    with pytest.raises(AssertionError) as excinfo:
        e2e.assert_inputs_authorized(
            allow_roots=(materials, workdir),
            scripts=(inside_script, outside_script),
            images=(),
        )
    assert "不在授权根内" in str(excinfo.value)


# -- 身份采样与配对范围 -------------------------------------------------------


def test_sampling_keeps_a_child_that_exited_before_the_snapshot(
    e2e: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """采样必须在派发前就开始：后代退出后再快照，仍要能证明它曾在这棵树里。

    真实槽 1051Z 就是栽在这里——sweep 返回后才拍一次快照，被截止的 Worker 早已
    被产品侧收掉，于是「快照里没有它」被误当成「树没退出」。
    """
    import time as _time

    server = 1000
    worker = 2000
    child = 3000
    alive = {
        server: {"pid": server, "creation_time": "t0", "parent_pid": 1},
        worker: {"pid": worker, "creation_time": "t1", "parent_pid": server},
        child: {"pid": child, "creation_time": "t2", "parent_pid": worker},
    }
    # 由测试显式翻转状态：采样线程跑起来后 Worker 子树才「退出」。
    state = {"trimmed": False}

    def fake_table() -> dict[int, Any]:
        return {server: alive[server]} if state["trimmed"] else dict(alive)

    monkeypatch.setattr(e2e, "_process_table", fake_table)
    guard = e2e.ProcessGuard(sample_interval=0.01)
    guard.watch(server, role="runtime-server")
    guard.start_sampling()

    def wait_samples(target: int) -> None:
        for _ in range(500):
            if guard.samples >= target:
                return
            _time.sleep(0.01)

    try:
        wait_samples(1)
        assert worker in guard.observed, "存活期间必须被采到"
        state["trimmed"] = True
        wait_samples(guard.samples + 2)
    finally:
        assert guard.stop_sampling() is True

    tree = guard.observed_tree()
    assert worker in tree, "已退出的 Worker 必须留在累计快照里"
    assert child in tree, "已退出的后代必须留在累计快照里"
    assert tree[child]["parent_pid"] == worker
    # 翻转之后整表里已经没有它们了：累计快照不能因此丢掉。
    assert e2e._subtree_pids(tree, {worker}) == [worker, child]


def test_subtree_scope_excludes_the_runtime_server(e2e: Any) -> None:
    """断言范围只含被截止 Worker 及其后代：服务此时本就该活着。"""
    server, worker, child, other = 10, 20, 30, 40
    tree = {
        server: {"parent_pid": 1, "creation_time": "t0", "role": "runtime-server"},
        worker: {"parent_pid": server, "creation_time": "t1"},
        child: {"parent_pid": worker, "creation_time": "t2"},
        other: {"parent_pid": server, "creation_time": "t3"},
    }

    assert e2e._subtree_pids(tree, {worker}) == [worker, child]
    excluded = sorted(pid for pid in tree if pid not in set(e2e._subtree_pids(tree, {worker})))
    assert excluded == [server, other]


def test_win32_sampler_reports_real_parent_and_creation_time(e2e: Any) -> None:
    """采样器必须给出真实父 PID 与创建时间（身份复核与 PID 复用判定都靠它）。"""
    import os

    table = e2e._process_table()

    assert os.getpid() in table, "采样表必须包含本进程"
    own = table[os.getpid()]
    assert own["parent_pid"] == os.getppid()
    assert own["creation_time"].isdigit(), own


def test_sampling_interval_is_actually_honoured(e2e: Any) -> None:
    """采样周期要真的落到 200ms 量级：单次采样成本必须远小于周期。

    ``Get-CimInstance`` 实测约 296ms/次，会把「200ms 采样」变成「连续占用 CPU」。
    """
    import time

    started = time.monotonic()
    e2e._process_table()
    cost = time.monotonic() - started

    assert cost < 0.1, f"单次整表采样耗时 {cost * 1000:.0f}ms，采样周期会被拖垮"


# -- 用真实回执离线回放（不启动 HALCON、不启动服务） -------------------------

REAL_RUN = (
    Path(__file__).resolve().parent.parent
    / "tmp" / "local-loop" / "ticket-09" / "e2e-20261026T1122Z"
)


def _real_sweep_receipt(marker: str) -> dict[str, Any] | None:
    """从 1122Z 的原始 JSON-RPC 行里取出指定证据目录的 sweep 回执。"""
    path = REAL_RUN / "raw-rpc-lines.jsonl"
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if item.get("direction") != "server_to_client":
            continue
        payload = json.loads(item["line"])
        content = ((payload.get("result") or {}).get("content") or [{}])[0]
        text = content.get("text") or ""
        if not text.strip().startswith("{"):
            continue
        try:
            body = json.loads(text)
        except json.JSONDecodeError:
            continue
        evidence_dir = str((body.get("evidence") or {}).get("dir") or "")
        if marker in evidence_dir:
            return body
    return None


@pytest.mark.skipif(not REAL_RUN.is_dir(), reason="1122Z 真实证据不在本机")
def test_reason_distinction_reads_the_real_receipt_not_a_rebuilt_summary(
    e2e: Any,
) -> None:
    """E9-7 必须能从**真实回执**里读到 expired=false。

    1122Z 就栽在这里：main 用手工重建的摘要字典传给 E9-7，摘要键名
    ``deadline_expired`` 与回执键名 ``deadline.expired`` 不同，读出来是 None，
    于是「单次超时先到」被判失败——产品数据其实是对的。
    """
    by_timeout = _real_sweep_receipt("e9-order-timeout")
    deadline_body = _real_sweep_receipt("e9-deadline-mid")
    assert by_timeout is not None and deadline_body is not None

    saved = list(e2e._results)
    try:
        e2e._results.clear()
        e2e.step_reason_distinction(
            client=None, deadline_result=deadline_body, timeout_result=by_timeout
        )
        recorded = list(e2e._results)
    finally:
        e2e._results[:] = saved

    assert recorded and recorded[-1]["status"] == "PASS", recorded
    detail = recorded[-1]["detail"]
    assert detail["per_run_timeout"]["entry_status"] == "timeout"
    assert detail["per_run_timeout"]["deadline_expired"] is False
    assert detail["total_deadline"]["trigger"] == "deadline_mid_candidate"


@pytest.mark.skipif(not REAL_RUN.is_dir(), reason="1122Z 真实证据不在本机")
def test_evidence_preview_counts_are_ints_not_file_lists(e2e: Any) -> None:
    """E9-8 的字段转换：``entries[].files`` 是文件数（int），清单在 ``manifest``。"""
    from halcon_mcp.runtime import evidence as evidence_mod

    sweep_dir = next(
        (REAL_RUN / "e9-deadline-mid").glob("sweep_*"), None
    )
    assert sweep_dir is not None and sweep_dir.is_dir()

    fingerprint = e2e._dir_fingerprint(evidence_mod, sweep_dir)

    assert isinstance(fingerprint["file_count"], int)
    assert fingerprint["file_count"] > 0
    assert isinstance(fingerprint["total_bytes"], int)
    assert fingerprint["manifest_files"] == fingerprint["file_count"]
    assert fingerprint["fingerprint"]


def test_pairing_fails_loudly_when_outer_evidence_is_missing(
    e2e: Any, tmp_path: Path
) -> None:
    """三方配对缺外层证据必须明确失败，不能静默记成「无结论」。"""
    workdir = tmp_path / "wd"
    workdir.mkdir()
    (workdir / "guard-tree.json").write_text(
        json.dumps({
            "pids": {"20": {"role": None, "parent_pid": 10, "creation_time": "t1"}},
            "cut_worker_subtree": [20],
        }),
        encoding="utf-8",
    )

    payload = e2e.pair_with_outer(workdir, workdir)

    assert payload["ok"] is False
    assert any("pid-exit.json" in item for item in payload["missing"]), payload["missing"]


def test_pairing_requires_the_cut_worker_subtree_marker(
    e2e: Any, tmp_path: Path
) -> None:
    """守卫快照没标注被截止子树时，配对无法限定范围，必须失败。"""
    workdir = tmp_path / "wd"
    workdir.mkdir()
    (workdir / "guard-tree.json").write_text(
        json.dumps({"pids": {"20": {"role": None, "parent_pid": 10, "creation_time": "t1"}}}),
        encoding="utf-8",
    )
    (workdir / "pid-exit.json").write_text(
        json.dumps({
            "final_states": [{"pid": 20, "final_state": "exited"}],
            "evidence_insufficient": False,
            "timed_out": False,
        }),
        encoding="utf-8",
    )

    payload = e2e.pair_with_outer(workdir, workdir)

    assert payload["ok"] is False
    assert any("cut_worker_subtree" in item for item in payload["missing"]), payload["missing"]


# -- 双轴审查增量：采样生命周期与 BFS 盲区 --------------------------------


def test_sampling_can_be_restarted_after_stop(e2e: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """stop 之后再次 start 必须真的重新采样（停止信号要复位）。"""
    import time as _time

    table = {1000: {"pid": 1000, "creation_time": "t0", "parent_pid": 1}}
    monkeypatch.setattr(e2e, "_process_table", lambda: dict(table))

    guard = e2e.ProcessGuard(sample_interval=0.01)
    guard.watch(1000, role="runtime-server")
    guard.start_sampling()
    for _ in range(500):
        if guard.samples >= 1:
            break
        _time.sleep(0.01)
    assert guard.stop_sampling() is True
    first_round = guard.samples
    assert first_round >= 1

    guard.start_sampling()
    for _ in range(500):
        if guard.samples > first_round:
            break
        _time.sleep(0.01)
    assert guard.stop_sampling() is True

    assert guard.samples > first_round, "stop 之后重新 start 必须真的继续采样"


def test_sampling_finds_a_child_whose_parent_already_exited(
    e2e: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """父先退出、子还活着时，子仍必须被采到（taskkill /T 的回收窗口正是这样）。

    原实现只从「本轮仍在进程表里」的已观测节点向下扩展，父一死就再也走不到子，
    被截止的 Worker 子树会被漏采成「只有一个根」。
    """
    worker, child = 2000, 3000
    previous = {worker: {"pid": worker, "creation_time": "t1", "parent_pid": 1000}}
    # 本轮进程表：Worker 已退出，只剩它的子进程。
    table = {child: {"pid": child, "creation_time": "t2", "parent_pid": worker}}

    observed = e2e._observe_tree([], table, previous)

    assert child in observed, f"父已退出时子进程仍要被采到: {observed}"
    assert observed[child]["parent_pid"] == worker
    assert e2e._subtree_pids(observed, {worker}) == [worker, child]
