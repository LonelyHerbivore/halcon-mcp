"""Ticket #10 真实 HALCON：证据目录 / 所有权落盘 / 既有证据可读（T10 回归）。

运行方式与 tests/test_runtime_*_halcon.py 一致：HALCON DLL 目录需要在 PATH 上。

本文件刻意**不用** importorskip，也**不**在进程内加载 HALCON 绑定：父进程加载绑定
在「先建过 Worker 再关闭」之后会触发原生访问违例（本票实测）。真实 HALCON 的
调用全部发生在独立 Worker 子进程里，父进程只断言落盘证据。
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import pytest

from halcon_mcp.runtime import evidence
from halcon_mcp.runtime.controller import RuntimeUnavailable, find_worker_python

MIB = 1024 * 1024


# ---------------------------------------------------------------------------
# T10：真实 HALCON 的 sweep 证据目录 / 所有权落盘 / 既有证据可读
# ---------------------------------------------------------------------------


def _coin_assets() -> tuple[Path, Path]:
    """硬币夹具：本工作树内的隔离副本；缺失时跳过（原图仅在主根只读）。"""
    project_root = Path(__file__).resolve().parent.parent
    script = project_root / "halcon test" / "detect_coins.hdev"
    image = project_root / "halcon test" / "test img.png"
    if not script.is_file() or not image.is_file():
        pytest.skip("缺少硬币夹具（halcon test/ 未复制到工作树）")
    return script, image


def _runtime_python() -> Path:
    """装了官方绑定的 Runtime 解释器：环境变量优先，其次工作树内、再次项目共用环境。"""
    explicit = os.environ.get("HALCON_MCP_RUNTIME_PYTHON")
    if explicit:
        return Path(explicit)
    project_root = Path(__file__).resolve().parent.parent
    # 工作树里通常没有 .venv-runtime（那是主根的项目环境，只读共用）；按发现顺序回退。
    candidates = [project_root / ".venv-runtime" / "Scripts" / "python.exe"]
    for ancestor in project_root.parents:
        candidates.append(ancestor / ".venv-runtime" / "Scripts" / "python.exe")
    with contextlib.suppress(RuntimeUnavailable):
        candidates.append(find_worker_python(None))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    pytest.fail("缺少 Runtime 解释器：请设置 HALCON_MCP_RUNTIME_PYTHON")


def test_real_halcon_sweep_writes_owned_settled_evidence(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真实 HALCON 跑一次最小 sweep：证据目录带 settled 所有权，可被清理预览识别。"""
    from halcon_mcp.runtime import controller as controller_mod
    from halcon_mcp.runtime import sweep as sweep_mod

    script, image = _coin_assets()
    monkeypatch.setenv("HALCON_MCP_MIN_FREE_BYTES", "1")
    runtime_python = _runtime_python()
    evidence_root = workdir / "evidence"
    config = controller_mod.RuntimeWorkerConfig(
        python=runtime_python,
        home=workdir / "home",
        work_dir=workdir / "work",
        runs_dir=workdir / "runs",
    )
    with controller_mod.RuntimeController(config) as ctl:
        result = sweep_mod.run_sweep(
            ctl,
            sweep_mod.SweepRequest(
                script=script,
                grid={"DynOffset": {"values": [5]}},
                input_paths=(image,),
                image_path=image,
                evidence_dir=evidence_root,
                include_overlay=False,
            ),
        )

    assert result["ok"] is True, result.get("error")
    assert result["candidates_run"] == 1
    evidence_dir = Path(result["evidence"]["dir"])
    owner = evidence.read_owner(evidence_dir)
    assert owner is not None and owner["state"] == evidence.OWNER_SETTLED
    # 控制器在 with 块里已关闭：同一进程（本测试）仍在，写入者保护依然成立。
    plan = evidence.plan_cleanup(evidence_dir)
    assert plan["entries"][0]["deletable"] is False
    assert plan["entries"][0]["reason"] in ("owner_writer_alive", "owner_active")
    # 真实 HALCON 证据也在 run 目录里带所有权标记，可一并被识别。
    run_owner = evidence.read_owner(Path(result["entries"][0]["run_dir"]))
    assert run_owner is not None and run_owner["state"] == evidence.OWNER_ACTIVE, (
        "同一会话仍在用该 run 证据 → 保持持有者保护，等进程退出后可清理"
    )
    # 真实 Worker 的 PID 也落了盘：清理侧据此核对对象引用是否仍存活。
    assert int(run_owner.get("worker_pid") or 0) > 0
    assert int(owner.get("worker_pid") or 0) > 0
