"""#52：公共 Runtime 源码工具的临时产物清理回归。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from halcon_mcp.runtime import tools, worker


class Controller:
    def validate(self, request: Any) -> dict[str, Any]:
        return {"ok": True}


def invoke(
    root: Path, mode: str, controller: Any = None, *, name: str = "program.hdev", **kwargs: Any,
) -> dict[str, Any]:
    path = root / name
    ctx = tools.RuntimeToolContext(controller=controller, runs_dir=root / "runs")
    if mode == "create":
        return tools.edit_hdevelop_code(ctx, str(path), mode=mode, code="Value := 1", **kwargs)
    return tools.edit_hdevelop_code(
        ctx, str(path), hashlib.sha256(path.read_bytes()).hexdigest(),
        [{"procedure": "main", "operation": "replace", "start_line": 1,
          "expected_text": "Value := 1", "new_text": "Value := 9"}], **kwargs,
    )


@pytest.mark.parametrize("mode", ["create", "edit"])
def test_committed_success_reports_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    if mode == "edit":
        assert invoke(tmp_path, "create")["ok"]

    def denied(path: Any, *args: Any, **kwargs: Any) -> None:
        raise PermissionError(13, "PROBE_cleanup_denied", str(path))

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", denied)
        result = invoke(tmp_path, mode, Controller())
    assert result["ok"] is True
    assert result["committed"] is True
    assert result["file_sha256"] == hashlib.sha256((tmp_path / "program.hdev").read_bytes()).hexdigest()
    cleanup = result["cleanup"]
    assert cleanup["status"] == "failed"
    failure = cleanup["failures"][0]
    assert Path(failure["path"]).parent == tmp_path
    assert failure["error"]["errno"] == 13
    assert "PROBE_cleanup_denied" in failure["error"]["message"]
    shutil.rmtree(failure["path"])


@pytest.mark.parametrize("suffix", [".hdev", ".hdvp"])
@pytest.mark.parametrize("load_fails", [False, True])
def test_worker_validate_restores_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str, load_fails: bool,
) -> None:
    original = Path.cwd()
    candidate = tmp_path / ("program" + suffix)
    candidate.write_text("<hdevelop/>", encoding="utf-8")

    def load(*args: Any) -> Any:
        os.chdir(tmp_path)
        if load_fails:
            raise RuntimeError("PROBE_load_failure")
        return SimpleNamespace(get_local_procedure_names=lambda: [])

    fake = SimpleNamespace(
        HDevProgram=load,
        HDevEngine=lambda: SimpleNamespace(set_procedure_path=lambda path: None),
        HDevProcedure=SimpleNamespace(load_external=load),
    )
    monkeypatch.setattr(worker, "_halcon", lambda: fake)
    try:
        result = worker.execute_job({"kind": "validate", "script": str(candidate)})
        assert Path.cwd() == original
        assert result["status"] == ("failed" if load_fails else "ok")
        if load_fails:
            assert "PROBE_load_failure" in result["failure"]["message"]
    finally:
        os.chdir(original)


@pytest.mark.parametrize("load_fails", [False, True])
def test_worker_cwd_restore_failure_keeps_load_diagnostic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, load_fails: bool,
) -> None:
    candidate = tmp_path / "program.hdev"
    candidate.write_text("<hdevelop/>", encoding="utf-8")

    def load(*args: Any) -> Any:
        if load_fails:
            raise RuntimeError("PROBE_primary_load_error")
        return SimpleNamespace(get_local_procedure_names=lambda: [])

    def denied(path: Any) -> None:
        raise PermissionError(13, "PROBE_restore_denied", str(path))

    monkeypatch.setattr(worker, "_halcon", lambda: SimpleNamespace(HDevProgram=load))
    monkeypatch.setattr(os, "chdir", denied)
    result = worker.execute_job({"kind": "validate", "script": str(candidate)})
    assert result["status"] == "failed"
    assert result["cwd_restore"]["error"]["errno"] == 13
    assert result["cwd_restore"]["path"] == str(Path.cwd())
    if load_fails:
        assert "PROBE_primary_load_error" in result["failure"]["message"]
    else:
        assert result["failure"]["kind"] == "cwd_restore_failed"


@pytest.mark.parametrize("mode", ["create", "edit"])
@pytest.mark.parametrize("stage", ["prepare", "load", "validator", "publish", "race", "timeout", "cancelled"])
@pytest.mark.parametrize("cleanup_denied", [False, True])
def test_failed_operation_cleans_only_owned_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    mode: str, stage: str, cleanup_denied: bool,
) -> None:
    target = tmp_path / "program.hdev"
    if mode == "edit":
        assert invoke(tmp_path, "create")["ok"]
    before = target.read_bytes() if target.exists() else None
    foreign = tmp_path / ".hdevelop-create-other-operation"
    foreign.mkdir()
    (foreign / "keep.txt").write_text("owned by another call", encoding="utf-8")
    write_bytes = Path.write_bytes

    def fail_prepare(path: Path, data: bytes) -> int:
        if path.parent.name.startswith(".hdevelop-edit-"):
            raise PermissionError(13, "PROBE_prepare", str(path))
        return write_bytes(path, data)

    class FailingController:
        def validate(self, request: Any) -> dict[str, Any]:
            if stage == "validator":
                raise RuntimeError("PROBE_validator")
            if stage == "load":
                return {"ok": False, "failure": {"kind": "PROBE_load"}}
            if stage in ("timeout", "cancelled"):
                assert Path(request.script).is_file()
                return {"ok": False, "status": stage,
                        "failure": {"kind": stage, "message": f"PROBE_{stage}"}}
            if stage == "race":
                target.write_bytes(b"concurrent writer")
            return {"ok": True}

    def denied(path: Any, *args: Any, **kwargs: Any) -> None:
        raise PermissionError(13, "PROBE_denied", str(path))

    with monkeypatch.context() as patch:
        if stage == "prepare":
            if mode == "edit":
                patch.setattr(Path, "write_bytes", fail_prepare)
            else:
                patch.setattr(os, "fsync", denied)
        elif stage == "publish":
            patch.setattr(os, "link" if mode == "create" else "replace", denied)
        if cleanup_denied:
            patch.setattr(shutil, "rmtree", denied)
        result = invoke(tmp_path, mode, FailingController())
    assert result["ok"] is False
    expected = {"prepare": "validation_failed" if mode == "edit" else "write_failed",
                "load": "validation_failed", "validator": "validation_failed",
                "publish": "write_failed", "race": "file_changed" if mode == "edit" else "target_exists",
                "timeout": "validation_failed", "cancelled": "validation_failed"}
    assert result["error"]["code"] == expected[stage]
    if stage in ("timeout", "cancelled"):
        assert result["validation"]["failure"] == {"kind": stage, "message": f"PROBE_{stage}"}
    if stage == "race":
        assert target.read_bytes() == b"concurrent writer"
    else:
        assert (target.read_bytes() if target.exists() else None) == before
    assert (foreign / "keep.txt").read_text(encoding="utf-8") == "owned by another call"
    if cleanup_denied:
        assert result["committed"] is False
        assert result["cleanup"]["status"] == "failed"
        for failure in result["cleanup"]["failures"]:
            assert failure["error"]["errno"] == 13
            assert Path(failure["path"]) != foreign
            shutil.rmtree(failure["path"])
    assert sorted(p.name for p in tmp_path.glob(".hdevelop-*")) == [foreign.name]


@pytest.mark.parametrize("mode", ["create", "edit"])
@pytest.mark.parametrize("persistent", [False, True])
def test_windows_sharing_errors_have_bounded_cleanup_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, persistent: bool,
) -> None:
    if mode == "edit":
        assert invoke(tmp_path, "create")["ok"]
    remove = shutil.rmtree
    attempts = 0

    def locked(path: Any, *args: Any, **kwargs: Any) -> None:
        nonlocal attempts
        attempts += 1
        if persistent or attempts == 1:
            error = PermissionError(13, "PROBE_sharing_violation", str(path))
            error.winerror = 32
            raise error
        remove(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", locked)
        result = invoke(tmp_path, mode, Controller())
    assert result["ok"] is True
    assert attempts == (3 if persistent else 2)
    if persistent:
        failure = result["cleanup"]["failures"][0]
        assert failure["attempts"] == 3
        assert failure["error"]["winerror"] == 32
        assert result["committed"] is True
        remove(failure["path"])
    else:
        assert "cleanup" not in result
        if mode == "edit":
            assert "committed" not in result
    assert list(tmp_path.glob(".hdevelop-*")) == []


@pytest.mark.parametrize("mode", ["create", "edit"])
def test_interleaved_operations_retain_other_live_candidate(tmp_path: Path, mode: str) -> None:
    if mode == "edit":
        assert invoke(tmp_path, "create")["ok"]

    class InterleavedController:
        def validate(self, request: Any) -> dict[str, Any]:
            candidate = Path(request.script)
            assert candidate.exists()
            assert invoke(tmp_path, "create", Controller(), name="inner.hdev")["ok"]
            assert candidate.exists()
            return {"ok": True}

    assert invoke(tmp_path, mode, InterleavedController())["ok"]
    assert list(tmp_path.rglob(".hdevelop-*")) == []


def test_edit_without_validator_reports_temp_file_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert invoke(tmp_path, "create")["ok"]
    before = (tmp_path / "program.hdev").read_bytes()

    def denied(path: Any, *args: Any, **kwargs: Any) -> None:
        raise PermissionError(13, "PROBE_unlink_denied", str(path))

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", denied)
        patch.setattr(Path, "unlink", denied)
        result = invoke(tmp_path, "edit")
    assert result["error"]["code"] == "write_failed"
    assert result["committed"] is False
    assert (tmp_path / "program.hdev").read_bytes() == before
    failure = result["cleanup"]["failures"][0]
    assert failure["error"]["errno"] == 13
    path = Path(failure["path"])
    assert path.parent == tmp_path
    path.unlink()


def test_failed_create_removes_only_empty_parents_it_created(tmp_path: Path) -> None:
    existing = tmp_path / "existing"
    existing.mkdir()
    nested = existing / "owned" / "child"

    class RejectedController:
        def validate(self, request: Any) -> dict[str, Any]:
            return {"ok": False}

    result = invoke(nested, "create", RejectedController())
    assert result["error"]["code"] == "validation_failed"
    assert existing.is_dir()
    assert list(existing.iterdir()) == []


@pytest.mark.parametrize("mode", ["create", "edit"])
def test_source_validation_retains_primary_and_cwd_restore_failures(tmp_path: Path, mode: str) -> None:
    if mode == "edit":
        assert invoke(tmp_path, "create")["ok"]
    failure = {"kind": "program_syntax", "message": "PROBE_primary_load_error"}
    restore = {"status": "failed", "path": str(tmp_path),
               "error": {"type": "PermissionError", "errno": 13, "winerror": 5}}

    class RestoreFailedController:
        def validate(self, request: Any) -> dict[str, Any]:
            return {"ok": False, "failure": failure, "cwd_restore": restore}

    result = invoke(tmp_path, mode, RestoreFailedController())
    assert result["error"]["code"] == "validation_failed"
    assert result["validation"]["failure"] == failure
    assert result["validation"]["cwd_restore"] == restore


@pytest.mark.parametrize("mode", ["create", "edit"])
@pytest.mark.parametrize("cleanup_denied", [False, True])
def test_propagated_cancellation_cleans_owned_candidate_and_retains_cleanup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, cleanup_denied: bool,
) -> None:
    target = tmp_path / "program.hdev"
    if mode == "edit":
        assert invoke(tmp_path, "create")["ok"]
    before = target.read_bytes() if target.exists() else None
    foreign = tmp_path / ".hdevelop-edit-other-operation"
    foreign.mkdir()
    (foreign / "keep.txt").write_bytes(b"foreign")
    candidate_paths: list[Path] = []
    cancelled = asyncio.CancelledError("PROBE_cancelled")

    class CancelledController:
        def validate(self, request: Any) -> dict[str, Any]:
            candidate = Path(request.script)
            assert candidate.is_file()
            candidate_paths.append(candidate.parent)
            raise cancelled

    def denied(path: Any, *args: Any, **kwargs: Any) -> None:
        raise PermissionError(13, "PROBE_cleanup_denied", str(path))

    with monkeypatch.context() as patch:
        if cleanup_denied:
            patch.setattr(shutil, "rmtree", denied)
        with pytest.raises(asyncio.CancelledError, match="PROBE_cancelled") as raised:
            invoke(tmp_path, mode, CancelledController())
    assert raised.value is cancelled
    assert (target.read_bytes() if target.exists() else None) == before
    assert (foreign / "keep.txt").read_bytes() == b"foreign"
    assert len(candidate_paths) == 1
    candidate = candidate_paths[0]
    if cleanup_denied:
        note = next(note for note in cancelled.__notes__ if note.startswith("cleanup: "))
        diagnostic = json.loads(note.removeprefix("cleanup: "))
        assert diagnostic["status"] == "failed"
        failure = diagnostic["failures"][0]
        assert Path(failure["path"]) == candidate
        assert failure["error"]["errno"] == 13
        assert "PROBE_cleanup_denied" in failure["error"]["message"]
        shutil.rmtree(candidate)
    else:
        assert not candidate.exists()
    assert sorted(p.name for p in tmp_path.glob(".hdevelop-*")) == [foreign.name]
