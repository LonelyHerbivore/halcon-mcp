"""验证发行包中的独立 HALCON Python Worker 与一次执行 observe 端到端链路。

示例：
    .venv/Scripts/python.exe scripts/probe_frozen_runtime.py

仅运行冻结目录中的 halcon-mcp.exe，MVTec 绑定来自用户指定解释器。
所有日志和测试脚本写入项目 tmp/frozen-runtime-release-probe。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sqlite3
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXE = PROJECT_ROOT / "build/pyinstaller/dist/halcon-mcp/halcon-mcp.exe"
DEFAULT_PYTHON = PROJECT_ROOT / ".venv-runtime/Scripts/python.exe"
DEFAULT_TEST = PROJECT_ROOT / "tmp/frozen-runtime-release-probe"
EXPECTED_RUNTIME_TOOL_NAMES = frozenset(
    {
        "build_golden",
        "capture_view",
        "compare_runs",
        "convert_hdevelop_source",
        "edit_hdevelop_code",
        "get_experiment_status",
        "get_run_variables",
        "inspect_runtime",
        "open_view",
        "read_hdevelop_code",
        "release_runtime_objects",
        "run_hdevelop",
        "sweep_parameters",
        "update_view",
        "validate_hdevelop",
    }
)


def _payload(result: object) -> dict[str, object]:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict) and isinstance(structured.get("result"), str):
        data = json.loads(structured["result"])
        if isinstance(data, dict):
            return data
    for block in getattr(result, "content", []):
        if getattr(block, "type", None) == "text":
            data = json.loads(block.text)
            if isinstance(data, dict):
                return data
    raise AssertionError("MCP 结果缺少有效 JSON payload")


def _write_script(path: Path, *, size: int = 5, syntax_error: bool = False) -> None:
    # 源码只负责用现有生成器构造固定案例；执行只走冻结 EXE 与外部 Runtime Python。
    from halcon_mcp.writers.hdevelop import (
        BodyItem,
        ProcedureSpec,
        render_procedure,
        render_program,
    )

    statements = (
        "gen_image_const (Image, 'byte', 128, 128)",
        "Broken :=" if syntax_error else f"gauss_filter (Image, Smoothed, {size})",
        "gen_circle (SelectedRegions, 64.0, 64.0, 20.0)",
        "count_obj (SelectedRegions, Count)",
        "area_center (SelectedRegions, Area, Row, Column)",
    )
    if path.suffix == ".hdvp":
        source = render_procedure(
            ProcedureSpec(
                name=path.stem,
                body=tuple(BodyItem("statement", line) for line in statements),
            )
        )
    else:
        source = render_program(statements=statements)
    path.write_text(source, encoding="utf-8")


def _write_mismatched_knowledge_index(path: Path) -> None:
    from halcon_mcp.knowledge.schema import create_schema

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        create_schema(conn)
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('halcon_version', '24.12.0')")
        conn.commit()
    finally:
        conn.close()


def _failure_receipt(result: dict[str, object], script: Path) -> dict[str, object]:
    """公开 MCP 错误必须与落盘的原始 Worker 错误及脚本指纹一致。"""
    assert result.get("ok") is False and result.get("status") == "failed", result
    assert result.get("exit_status") == 1, result
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    assert result["script_sha256"] == digest, result
    failure = result["failure"]
    run_dir = Path(result["run_dir"])
    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    worker = json.loads((run_dir / "worker-result.json").read_text(encoding="utf-8"))
    assert record["run_id"] == result["run_id"]
    assert worker["job_id"] == result["run_id"]
    for saved in (record, worker):
        for key in ("message", "error_code", "operator", "procedure", "body_line", "physical_line"):
            assert saved["failure"].get(key) == failure.get(key), (key, saved)
    assert record["script_sha256"] == digest
    return {"run_id": result["run_id"], "run_dir": str(run_dir), "failure": failure}


def _operator_failure(result: dict[str, object], script: Path) -> dict[str, object]:
    receipt = _failure_receipt(result, script)
    failure = receipt["failure"]
    assert failure["error_code"] == 3022, failure
    assert failure["kind"] == "operator_param", failure
    assert "Wrong size of filter for Gauss" in failure["message"], failure
    assert failure["operator"] == "gauss_filter", failure
    procedure = script.stem if script.suffix == ".hdvp" else "main"
    assert failure["procedure"] == procedure, failure
    source = script.read_text(encoding="utf-8")
    body = ET.fromstring(source).find(f"procedure[@name='{procedure}']/body")
    statement = "gauss_filter (Image, Smoothed, 2)"
    body_line = next(i for i, node in enumerate(body, 1) if node.text == statement)
    physical_line = next(i for i, line in enumerate(source.splitlines(), 1) if statement in line)
    assert failure["body_line"] == body_line, failure
    assert failure["physical_line"] == physical_line, failure
    assert failure["statement"] == statement, failure
    assert failure["errors"][0]["resolved"] is True, failure
    assert result["source_unchanged"] is True, result
    return receipt


async def probe(exe: Path, runtime_python: Path, workspace: Path) -> dict[str, object]:
    assert exe.is_file(), f"冻结 EXE 缺失: {exe}"
    assert runtime_python.is_file(), f"Runtime Python 缺失: {runtime_python}"
    from halcon_mcp.packaging import audit_staging

    problems = audit_staging(exe.parent, runtime_python=runtime_python)
    assert not problems, problems
    workspace.mkdir(parents=True, exist_ok=True)
    home = workspace / "home"
    bootstrap_receipt = home / "runtime" / "bootstrap-result.json"
    assert not bootstrap_receipt.exists(), (
        f"probe 必须在无 bootstrap receipt 时执行: {bootstrap_receipt}"
    )
    _write_mismatched_knowledge_index(home / "data" / "knowledge.db")
    script = workspace / "release-runtime-smoke.hdev"
    negative = workspace / "release-runtime-failure.hdev"
    procedure = workspace / "release_filter_failure.hdvp"
    syntax = workspace / "release-runtime-syntax.hdev"
    _write_script(script)
    _write_script(negative, size=2)
    _write_script(procedure, size=2)
    _write_script(syntax, syntax_error=True)
    env = dict(os.environ)
    for name in ("PYTHONPATH", "PYTHONHOME"):
        env.pop(name, None)  # 防止开发项目源码掩盖缺失的发行模块。
    env["PYTHONNOUSERSITE"] = "1"
    env["HALCON_MCP_RUNTIME_PYTHON"] = str(runtime_python)
    env["TEMP"] = env["TMP"] = str(PROJECT_ROOT / "tmp")
    env["PYTHONPYCACHEPREFIX"] = str(PROJECT_ROOT / ".cache/pycache")
    env["PYTHONIOENCODING"] = "utf-8"
    params = StdioServerParameters(
        command=str(exe),
        args=["--home", str(home), "runtime", "serve", "--allow-root", str(workspace)],
        env=env,
        cwd=str(workspace),
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = (await session.list_tools()).tools
        names = [tool.name for tool in tools]
        actual_names = set(names)
        assert actual_names == EXPECTED_RUNTIME_TOOL_NAMES, {
            "missing": sorted(EXPECTED_RUNTIME_TOOL_NAMES - actual_names),
            "extra": sorted(actual_names - EXPECTED_RUNTIME_TOOL_NAMES),
        }
        run_tool = next(t for t in tools if t.name == "run_hdevelop")
        assert "observe" in run_tool.input_schema["properties"]
        assert "observe" not in run_tool.input_schema.get("required", [])
        assert "extra_input_dirs" in run_tool.input_schema["properties"]
        assert "extra_input_dirs" not in run_tool.input_schema.get("required", [])
        assert run_tool.output_schema["properties"]["result"]["type"] == "string"

        validate = _payload(await session.call_tool("validate_hdevelop", {"path": str(script)}))
        assert validate.get("ok") is True, f"validate_hdevelop: {validate}"
        call = await session.call_tool(
            "run_hdevelop",
            {
                "path": str(script),
                "outputs": ["Count", "Area"],
                "observe": {
                    "image": "Image",
                    "regions": "SelectedRegions",
                    "metrics": ["count", "area", "center"],
                    "preview": True,
                    "viewport_width": 128,
                    "viewport_height": 128,
                },
            },
        )
        result = _payload(call)
        assert result.get("ok") is True, f"run_hdevelop: {result}"
        assert result.get("knowledge_available") is True, result
        assert result.get("knowledge_version") == "24.12.0", result
        assert result.get("knowledge_compatibility") == "UNVERIFIED", result
        assert result.get("observation", {}).get("status") == "ok", result.get("observation")
        assert result["variables"]["Count"]["items"] == [1], result.get("variables")
        assert result["observation"]["results"]["regions"]["count"] == 1
        assert any(getattr(block, "type", None) == "image" for block in call.content), [
            getattr(block, "type", None) for block in call.content
        ]
        display = result["observation"]["results"]["preview"]["display"]
        assert Path(display["path"]).is_file(), display
        assert display["width"] == 128 and display["height"] == 128

        negative_validate = _payload(
            await session.call_tool(
                "validate_hdevelop",
                {"path": str(negative)},
            )
        )
        assert negative_validate.get("ok") is True, negative_validate
        observation = {
            "image": "Image",
            "regions": "SelectedRegions",
            "preview": True,
            "metrics": ["count", "area", "center"],
        }
        negative_runs = []
        for mode, options in (
            ("plain", {}),
            ("capture", {"capture_iconic": ["Image", "Smoothed", "SelectedRegions"]}),
            ("observe", {"observe": observation}),
            ("capture_observe", {"capture_iconic": ["Image", "Smoothed"], "observe": observation}),
        ):
            failed = _payload(
                await session.call_tool(
                    "run_hdevelop",
                    {"path": str(negative), **options},
                )
            )
            negative_runs.append({"mode": mode, **_operator_failure(failed, negative)})

        procedure_validate = _payload(
            await session.call_tool(
                "validate_hdevelop",
                {"path": str(procedure)},
            )
        )
        assert procedure_validate.get("ok") is True, procedure_validate
        assert not bootstrap_receipt.exists(), (
            "Worker .hdvp validation unexpectedly required bootstrap receipt"
        )
        procedure_failed = _payload(
            await session.call_tool("run_hdevelop", {"path": str(procedure)})
        )
        procedure_receipt = _operator_failure(procedure_failed, procedure)
        syntax_failed = _payload(
            await session.call_tool("validate_hdevelop", {"path": str(syntax)})
        )
        syntax_receipt = _failure_receipt(syntax_failed, syntax)
        assert syntax_receipt["failure"]["kind"] == "program_syntax", syntax_receipt

        recovered = _payload(
            await session.call_tool(
                "run_hdevelop",
                {"path": str(script), "outputs": ["Count"]},
            )
        )
        assert recovered.get("ok") is True and recovered["variables"]["Count"]["items"] == [1], (
            recovered
        )
        assert "observation" not in recovered, recovered
        assert recovered["source_unchanged"] is True, recovered
        variables = _payload(
            await session.call_tool(
                "get_run_variables",
                {"run_id": recovered["run_id"], "names": ["Count"]},
            )
        )
        assert variables["variables"]["Count"]["items"] == [1], variables
        return {
            "exe": str(exe),
            "runtime_python": str(runtime_python),
            "tools": len(names),
            "validated": True,
            "run_id": result.get("run_id"),
            "execution_status": result.get("status"),
            "observation_status": result["observation"]["status"],
            "region_count": result["observation"]["results"]["regions"]["count"],
            "count": result["variables"]["Count"]["items"],
            "image_content": True,
            "preview_path": display["path"],
            "halcon_version": result["halcon_version"],
            "knowledge_available": result["knowledge_available"],
            "knowledge_version": result["knowledge_version"],
            "knowledge_compatibility": result["knowledge_compatibility"],
            "bootstrap_receipt_absent": not bootstrap_receipt.exists(),
            "exe_sha256": hashlib.sha256(exe.read_bytes()).hexdigest(),
            "worker_source_root": str(exe.parent / "_internal/worker_source"),
            "worker_import_audit": True,
            "server_cwd": str(workspace),
            "negative_validated": True,
            "negative_runs": negative_runs,
            "procedure_failure": procedure_receipt,
            "syntax_failure": syntax_receipt,
            "recovered_run_id": recovered["run_id"],
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--runtime-python", type=Path, default=DEFAULT_PYTHON)
    parser.add_argument("--workspace", type=Path, default=DEFAULT_TEST)
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    report = asyncio.run(probe(args.exe.resolve(), args.runtime_python.resolve(), workspace))
    text = json.dumps(report, ensure_ascii=False, indent=2)
    (workspace / "report.json").write_text(text + "\n", encoding="utf-8")
    print(text)
    print("FROZEN_RUNTIME_E2E: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
