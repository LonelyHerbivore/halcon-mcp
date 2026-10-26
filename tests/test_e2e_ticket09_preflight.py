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
