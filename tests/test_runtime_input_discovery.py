from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest

from halcon_mcp.runtime import contract
from halcon_mcp.runtime.controller import (
    RuntimeController,
    RuntimeWorkerConfig,
    _classify_cleanup_stderr,
    _hash_run_inputs,
    _stderr_since,
    _stderr_size,
)
from halcon_mcp.runtime.input_discovery import (
    MAX_DIR_INPUT_BYTES,
    MAX_DIR_INPUTS,
    discover_directories,
    expand_input_directories,
)
from halcon_mcp.runtime.tools import RuntimeToolContext, run_hdevelop
from halcon_mcp.server.runtime_mcp_server import create_server
from halcon_mcp.writers.hdevelop import render_program


def _script(tmp_path: Path, *statements: str) -> Path:
    path = tmp_path / f"inputs-{len(list(tmp_path.glob('inputs-*.hdev')))}.hdev"
    path.write_text(render_program(statements=statements), encoding="utf-8")
    return path


def test_extra_input_directory_is_sorted_nonrecursive_and_hash_checked(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    directory.mkdir()
    (directory / "b.png").write_bytes(b"b")
    (directory / "a.png").write_bytes(b"a")
    nested = directory / "nested"
    nested.mkdir()
    (nested / "hidden.png").write_bytes(b"nested")
    script = _script(tmp_path, "Count := 1")

    expanded = expand_input_directories((directory,), script.read_text(), tmp_path)
    assert [path.name for path in expanded.files] == ["a.png", "b.png"]
    assert all(item["source"] == "declared" for item in expanded.files.values())
    assert all(item["declared_via"] == "extra_input_dirs[0]" for item in expanded.files.values())
    assert not expanded.truncated

    before = contract.snapshot_hashes(
        expanded.files,
        declared_fields={str(path): meta["declared_via"] for path, meta in expanded.files.items()},
    )
    changed = directory / "a.png"
    changed.write_bytes(b"changed")
    request = contract.RunRequest(script=script, extra_input_dirs=(directory,))
    after = _hash_run_inputs(
        request, script.read_text(), tmp_path, {}, contract.STATUS_FAILED, before, expanded
    )
    assert after[0]["sha256_before"] == before[str(changed)]["sha256"]
    assert after[0]["sha256"] != after[0]["sha256_before"]
    assert after[0]["content_changed"] is True
    assert after[0]["relative_path"] == "a.png"
    assert after[0]["declared_via"] == "extra_input_dirs[0]"


def test_extra_input_directory_file_limit_and_byte_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tmp_path / "many"
    directory.mkdir()
    for index in range(MAX_DIR_INPUTS + 5):
        (directory / f"{index:03}.dat").write_bytes(b"x")
    (directory / "subdir").mkdir()
    (directory / "subdir" / "ignored.dat").write_bytes(b"x")
    script = _script(tmp_path, "Count := 0")

    capped = expand_input_directories((directory,), script.read_text(), tmp_path)
    assert len(capped.files) == MAX_DIR_INPUTS
    assert [path.name for path in capped.files][-1] == "199.dat"
    assert capped.truncated is True
    assert capped.directories[0]["truncated"] is True

    monkeypatch.setattr("halcon_mcp.runtime.input_discovery.MAX_DIR_INPUT_BYTES", 2)
    byte_capped = expand_input_directories((directory,), script.read_text(), tmp_path)
    assert len(byte_capped.files) == 2
    assert byte_capped.truncated is True
    assert byte_capped.directories[0]["bytes"] == 2
    assert MAX_DIR_INPUT_BYTES > 2


def test_runtime_mcp_schema_keeps_optional_parameter_and_string_result(tmp_path: Path) -> None:
    server = create_server(RuntimeToolContext(controller=None, runs_dir=tmp_path / "runs"))
    tools = anyio.run(server.list_tools)
    run_tool = next(tool for tool in tools if tool.name == "run_hdevelop")
    assert "extra_input_dirs" in run_tool.input_schema["properties"]
    assert "extra_input_dirs" not in run_tool.input_schema.get("required", [])
    assert run_tool.input_schema["required"] == ["path"]
    assert run_tool.output_schema["properties"]["result"]["type"] == "string"


def test_non_directory_is_structured_resolve_error(tmp_path: Path) -> None:
    file_path = tmp_path / "not-a-directory"
    file_path.write_text("x", encoding="utf-8")
    context = RuntimeToolContext(controller=object(), runs_dir=tmp_path / "runs")  # type: ignore[arg-type]
    result = run_hdevelop(context, str(tmp_path / "script.hdev"), extra_input_dirs=[str(file_path)])
    assert result["ok"] is False
    assert result["error"]["code"] == "input_not_dir"
    assert result["error"]["field"] == "extra_input_dirs[0]"
    assert result["error"]["phase"] == "resolve"


def test_static_directory_literals_and_single_assignment_and_dynamic_warnings(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "images"
    directory.mkdir()
    direct = _script(tmp_path, f"list_files ('{directory.as_posix()}', 'files', Files)")
    assigned = _script(
        tmp_path,
        f"Dir := '{directory.as_posix()}'",
        "list_image_files (Dir, 'default', [], Images)",
    )
    dynamic = _script(
        tmp_path,
        "Dir := RuntimeDir",
        "list_files (Dir, 'files', Files)",
        "read_image (Image, CurrentImage)",
    )
    direct_dirs, direct_images, direct_warnings = discover_directories(direct.read_text(), tmp_path)
    assigned_dirs, assigned_images, assigned_warnings = discover_directories(
        assigned.read_text(), tmp_path
    )
    dynamic_dirs, dynamic_images, dynamic_warnings = discover_directories(
        dynamic.read_text(), tmp_path
    )
    assigned_image = _script(
        tmp_path,
        f"ImagePath := '{(tmp_path / 'image.png').as_posix()}'",
        "read_image (Image, ImagePath)",
    )
    _, assigned_image_paths, assigned_image_warnings = discover_directories(
        assigned_image.read_text(), tmp_path
    )

    assert direct_dirs == [directory.resolve()]
    assert assigned_dirs == [directory.resolve()]
    assert direct_images == assigned_images == []
    assert direct_warnings == assigned_warnings == []
    assert assigned_image_paths == [(tmp_path / "image.png").resolve()]
    assert assigned_image_warnings == []
    assert dynamic_dirs == dynamic_images == []
    assert len(dynamic_warnings) == 2
    assert "'Dir'" in dynamic_warnings[0]
    assert "CurrentImage" in dynamic_warnings[1]
    assert (
        expand_input_directories((), dynamic.read_text(), tmp_path).untracked_warnings()
        == dynamic_warnings
    )
    declared_inputs = expand_input_directories((directory,), dynamic.read_text(), tmp_path)
    assert declared_inputs.untracked_warnings() == dynamic_warnings

    expanded = expand_input_directories((), direct.read_text(), tmp_path)
    assert expanded.directories[0]["source"] == "static"
    assert expanded.directories[0]["discovery"] == "list_files"
    assert expanded.directories[0]["best_effort"] is True


def test_run_receipt_reports_directory_truncation_and_untracked_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tmp_path / "many"
    directory.mkdir()
    for index in range(MAX_DIR_INPUTS + 1):
        (directory / f"{index:03}.dat").write_bytes(b"x")
    script = _script(tmp_path, "Count := 1")
    controller = RuntimeController(
        RuntimeWorkerConfig(runs_dir=tmp_path / "runs", work_dir=tmp_path / "work")
    )

    def dispatch(*_args: object, **_kwargs: object) -> dict[str, object]:
        return {
            "status": contract.STATUS_OK,
            "result": {"variables": {}, "iconic": {}, "halcon_version": "24.11.1.0"},
            "failure": None,
            "worker": {"pid": 123},
            "started_at": "started",
            "finished_at": "finished",
            "duration_ms": 0.0,
        }

    monkeypatch.setattr(controller, "_dispatch", dispatch)
    capped = controller.run(
        contract.RunRequest(script=script, extra_input_dirs=(directory,))
    )
    assert capped["status"] == contract.STATUS_OK
    assert capped["inputs_truncated"] is True
    assert "200" in capped["inputs_truncation_note"]
    assert len(capped["inputs"]) == MAX_DIR_INPUTS
    assert capped["input_directories"][0]["files_count"] == MAX_DIR_INPUTS

    dynamic_script = _script(
        tmp_path, "Dir := RuntimeDir", "list_files (Dir, 'files', Files)"
    )
    untracked = controller.run(contract.RunRequest(script=dynamic_script))
    assert untracked["status"] == contract.STATUS_OK
    assert untracked["ok"] is True
    assert untracked["inputs_untracked"] is True
    assert any("'Dir'" in warning for warning in untracked["input_warnings"])


def test_run_receipt_matches_dynamic_inputs_to_stable_declarations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty = tmp_path / "unrelated-empty"
    empty.mkdir()
    images = tmp_path / "images"
    images.mkdir()
    (images / "a.png").write_bytes(b"image-a")
    (images / "b.png").write_bytes(b"image-b")
    controller = RuntimeController(
        RuntimeWorkerConfig(runs_dir=tmp_path / "runs", work_dir=tmp_path / "work")
    )

    def dispatch(*_args: object, **_kwargs: object) -> dict[str, object]:
        return {
            "status": contract.STATUS_OK,
            "result": {"variables": {}, "iconic": {}, "halcon_version": "24.11.1.0"},
            "failure": None,
            "worker": {"pid": 123},
            "started_at": "started",
            "finished_at": "finished",
            "duration_ms": 0.0,
        }

    monkeypatch.setattr(controller, "_dispatch", dispatch)
    unresolved_list = _script(
        tmp_path,
        "Dir := RuntimeBase + RuntimeSubdir",
        "list_files (Dir, 'files', Files)",
    )
    unrelated = controller.run(
        contract.RunRequest(script=unresolved_list, extra_input_dirs=(empty,))
    )
    assert unrelated["status"] == contract.STATUS_OK
    assert unrelated["inputs_untracked"] is True
    assert any("list_files" in warning for warning in unrelated["input_warnings"])

    enumerated_read = _script(
        tmp_path,
        f"Dir := '{tmp_path.as_posix()}' + '/images'",
        "list_files (Dir, 'files', Files)",
        "for Index := 0 to |Files| - 1 by 1",
        "read_image (Image, Files[Index])",
        "endfor",
    )
    declared = controller.run(
        contract.RunRequest(script=enumerated_read, extra_input_dirs=(images,))
    )
    assert declared["status"] == contract.STATUS_OK
    assert "inputs_untracked" not in declared
    assert "input_warnings" not in declared
    assert [entry["source"] for entry in declared["inputs"]] == ["declared", "declared"]
    assert all(entry["sha256_before"] == entry["sha256"] for entry in declared["inputs"])

    image = tmp_path / "iconic.png"
    image.write_bytes(b"not-applied")
    iconic_read = _script(
        tmp_path,
        f"ImagePath := '{tmp_path.as_posix()}' + '/iconic.png'",
        "read_image (Image, ImagePath)",
    )
    explicitly_declared = controller.run(
        contract.RunRequest(script=iconic_read, extra_inputs=(image,))
    )
    extra_entry = explicitly_declared["inputs"][0]
    assert extra_entry["path"] == str(image.resolve())
    assert extra_entry["sha256_before"] == extra_entry["sha256"]
    assert not extra_entry.get("error")
    assert "inputs_untracked" not in explicitly_declared
    assert explicitly_declared["inputs"][0]["source"] == "declared"
    assert explicitly_declared["inputs"][0]["sha256_before"] == explicitly_declared["inputs"][0]["sha256"]

    un_applied = controller.run(
        contract.RunRequest(script=iconic_read, iconic_inputs={"Image": image})
    )
    assert un_applied["status"] == contract.STATUS_OK
    assert un_applied["inputs_untracked"] is True
    assert any("read_image" in warning for warning in un_applied["input_warnings"])
    assert all(entry["source"] != "iconic_input" for entry in un_applied["inputs"])


def test_stderr_increment_and_cleanup_classification(tmp_path: Path) -> None:
    path = tmp_path / "worker.stderr"
    path.write_text("previous diagnostic\n", encoding="utf-8")
    offset = _stderr_size(path)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(
            "Exception ignored in: <function HObjectBase.__del__ at 0x123>\n"
            "Traceback (most recent call last):\n"
            "HALCON error #4051: object already cleared\n"
            "subsequent stderr\n"
        )
    delta = _stderr_since(path, offset)
    remaining, warnings = _classify_cleanup_stderr(delta)
    assert "previous diagnostic" not in delta
    assert remaining == "subsequent stderr\r\n"
    assert len(warnings) == 1
    assert warnings[0]["code"] == 4051
    assert warnings[0]["phase"] == "cleanup"
    assert warnings[0]["count"] == 1
    assert "HALCON error #4051" in warnings[0]["message"]
    assert "subsequent stderr" not in warnings[0]["message"]
    non_cleanup = "HALCON error #4051 outside destructor\n"
    assert _classify_cleanup_stderr(non_cleanup) == (non_cleanup, [])


def test_dispatch_classifies_only_successful_cleanup_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    cleanup = (
        "Exception ignored in: <function HObjectBase.__del__ at 0x123>\n"
        "Traceback (most recent call last):\n"
        "HALCON error #4051: object already cleared\n"
    )

    def run(stderr_delta: str, job_status: str) -> dict[str, object]:
        run_dir = tmp_path / f"run-{len(list(tmp_path.glob('run-*')))}"
        run_dir.mkdir()
        stderr_path = run_dir / "worker.stderr"
        stderr_path.write_text("previous stderr\n", encoding="utf-8")
        proc = SimpleNamespace(
            pid=123,
            stdin=io.BytesIO(),
            stdout=io.BytesIO(),
            poll=lambda: None,
        )
        worker = SimpleNamespace(proc=proc, stderr_path=stderr_path, epoch="test")
        controller = RuntimeController(RuntimeWorkerConfig(runs_dir=run_dir / "runs"))
        monkeypatch.setattr(controller, "ensure_worker", lambda: worker)

        def complete(_proc: object, **_kwargs: object) -> str:
            with stderr_path.open("a", encoding="utf-8") as stream:
                stream.write(stderr_delta)
            (run_dir / "worker-result.json").write_text(
                json.dumps({"status": job_status, "result": {}, "failure": None}),
                encoding="utf-8",
            )
            return "WORKER_DONE test"

        monkeypatch.setattr(
            "halcon_mcp.runtime.controller._read_line_with_timeout", complete
        )
        return controller._dispatch(
            {"job_id": "test", "kind": "run"}, run_dir=run_dir, timeout_seconds=1
        )

    succeeded = run(cleanup, contract.STATUS_OK)
    assert succeeded["status"] == contract.STATUS_OK
    assert succeeded["worker"]["cleanup_warnings"][0]["code"] == 4051
    assert succeeded["worker"]["stderr_tail"] == ""
    assert "previous stderr" not in succeeded["worker"]["stderr_tail"]

    failed = run(cleanup + "Traceback (most recent call last):\nRuntimeError: run failure\n",
                 contract.STATUS_OK)
    assert failed["status"] == contract.STATUS_FAILED
    assert failed["failure"].kind == contract.KIND_UNKNOWN
    assert "cleanup_warnings" not in failed["worker"]
    assert "HALCON error #4051" in failed["worker"]["stderr_tail"]

    nonzero = run(cleanup, contract.STATUS_FAILED)
    assert nonzero["status"] == contract.STATUS_FAILED
    assert "cleanup_warnings" not in nonzero["worker"]
    assert "HALCON error #4051" in nonzero["worker"]["stderr_tail"]
