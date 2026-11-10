"""Isolated DeepSeek Harness Web Host MCP acceptance test.

Runs the official DSH CLI with a temporary DSH_HOME under --output-dir.
Never modifies the user's normal DSH profile or runs Setup.exe.
Usage (Windows):
 python scripts/probe_dsh_host.py --exe build/pyinstaller/dist/halcon-mcp/halcon-mcp.exe \
   --knowledge-home F:/HALCON-MCP --runtime-python F:/HALCON-MCP/runtime/.venv/Scripts/python.exe
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from contextlib import suppress
from pathlib import Path
from typing import Any


def acceptance_ok(report: dict[str, Any]) -> bool:
    """The Host itself must discover and call both MCP servers."""
    return (
        report.get("status") == "passed"
        and report.get("knowledge", {}).get("ok") is True
        and report.get("knowledge", {}).get("isError") is False
        and report.get("knowledge", {}).get("name") == "threshold"
        and report.get("validate", {}).get("ok") is True
        and report.get("validate", {}).get("isError") is False
        and report.get("run", {}).get("ok") is True
        and report.get("run", {}).get("isError") is False
        and report.get("run", {}).get("value") == 42
    )


def _call(argv: list[str], env: dict[str, str], timeout: int = 120) -> str:
    completed = subprocess.run(
        argv, env=env, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, check=False,
    )
    if completed.returncode:
        raise RuntimeError(f"Command failed: {Path(argv[0]).name}; exit={completed.returncode}")
    return completed.stdout


def _stop_process_tree(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill.exe", "/T", "/F", "/PID", str(process.pid)],
            capture_output=True, timeout=20, check=False,
        )
    else:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def _create_smoke(exe: Path, target: Path, env: dict[str, str]) -> None:
    _call([str(exe), "hdev", "new", str(target)], env, timeout=20)
    tree = ET.parse(target)
    body = tree.find("./procedure[@name='main']/body")
    if body is None:
        raise RuntimeError("HDevelop generator did not create main.body")
    ET.SubElement(body, "l").text = "Smoke := 21 * 2"
    tree.write(target, encoding="utf-8", xml_declaration=True)


def _acceptance(
    exe: Path, knowledge_home: Path, runtime_python: Path, dsh: str,
    work: Path, max_wait_seconds: int,
) -> dict[str, Any]:
    home = work / "dsh-home"
    install = work / "install"
    shutil.copytree(exe.parent, install)
    if not (knowledge_home / "data" / "current.json").is_file():
        raise RuntimeError("Knowledge home missing data/current.json")
    shutil.copytree(knowledge_home / "data", install / "data", dirs_exist_ok=True)
    if not (knowledge_home / "config" / "config.toml").is_file():
        raise RuntimeError("Knowledge home missing config/config.toml")
    (install / "config").mkdir(parents=True, exist_ok=True)
    shutil.copy2(knowledge_home / "config" / "config.toml", install / "config" / "config.toml")
    target_exe = install / exe.name
    env = {
        **os.environ,
        "DSH_HOME": str(home),
        "npm_config_cache": str(work / "npm-cache"),
        "XDG_CACHE_HOME": str(work / "xdg-cache"),
        "PNPM_STORE_DIR": str(work / "pnpm-store"),
        "DSH_TELEMETRY_DISABLED": "1",
        "HALCON_DSH_PROBE_REPORT": str(work / "host-probe.json"),
        "HALCON_DSH_PROBE_HDEV": str(work / "smoke.hdev"),
    }
    profile = "halcon-acceptance"
    _call([dsh, "--profile", profile, "--from-default-profile", "web", "--dump-config"], env)
    _create_smoke(target_exe, Path(env["HALCON_DSH_PROBE_HDEV"]), env)
    registration = json.loads(_call([
        str(target_exe), "--home", str(install), "lifecycle", "dsh-sync",
        "--dsh-profile", profile, "--dsh-home", str(home),
        "--runtime-python", str(runtime_python), "--json",
    ], env))
    if registration.get("status") != "configured":
        raise RuntimeError(f"Registration incomplete: {registration.get('status')}")
    verifier = Path(__file__).resolve().parent / "dsh_host_probe"
    _call([dsh, "plugin", "--profile", profile, "add", str(verifier)], env)
    process: subprocess.Popen[bytes] | None = None
    report: dict[str, Any] = {"status": "timeout"}
    host_log = work / "host-stderr.log"
    try:
        with host_log.open("wb") as output:
            process = subprocess.Popen(
                [dsh, "--profile", profile, "--no-open", "--host", "127.0.0.1",
                 "--port", "0"],
                env=env, stdout=subprocess.DEVNULL, stderr=output,
                creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0),
            )
            deadline = time.monotonic() + max_wait_seconds
            while time.monotonic() < deadline:
                path = Path(env["HALCON_DSH_PROBE_REPORT"])
                if path.is_file():
                    with suppress(OSError, json.JSONDecodeError):
                        report = json.loads(path.read_text(encoding="utf-8"))
                    if report.get("status") in ("passed", "failed"):
                        break
                if process.poll() is not None:
                    report = {"status": "host_exited", "exit": process.returncode}
                    break
                time.sleep(0.4)
    finally:
        if process is not None:
            _stop_process_tree(process)

    # Exercise actual DSH CLI uninstall, independently from the temporary-profile deletion.
    cleanup = json.loads(_call([
        str(target_exe), "--home", str(install),
        "lifecycle", "dsh-remove", "--json",
    ], env))
    after = _call([dsh, "--profile", profile, "--dump-config"], env)
    cleanup_ok = (
        cleanup.get("status") == "removed"
        and "halcon-mcp-knowledge" not in after
        and "halcon-mcp-runtime" not in after
    )
    return {
        "host_tool_calls": report,
        "host_calls_passed": acceptance_ok(report),
        "registered": registration.get("status"),
        "registration_strategy": registration.get("strategy"),
        "uninstall": cleanup.get("status"),
        "uninstall_passed": cleanup_ok,
        "status": "PASS" if acceptance_ok(report) and cleanup_ok else "FAIL",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--knowledge-home", type=Path, required=True)
    parser.add_argument("--runtime-python", type=Path, required=True)
    parser.add_argument(
        "--output-dir", type=Path,
        default=Path(__file__).resolve().parent.parent / "build" / "dsh-host-e2e",
    )
    parser.add_argument("--timeout", type=int, default=90)
    args = parser.parse_args(argv)
    exe = args.exe.resolve()
    knowledge_home = args.knowledge_home.resolve()
    runtime = args.runtime_python.resolve()
    output = args.output_dir.resolve()
    dsh = shutil.which("dsh")
    if not dsh or not exe.is_file() or not runtime.is_file():
        parser.error("dsh, frozen HALCON MCP exe, and HALCON Runtime Python must exist")
    output.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any]
    try:
        with tempfile.TemporaryDirectory(dir=output, prefix="isolated-") as temporary:
            result = _acceptance(exe, knowledge_home, runtime, dsh, Path(temporary), args.timeout)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        result = {"status": "FAIL", "error": type(exc).__name__ + ": " + str(exc)}
    receipt = output / "host-e2e-result.json"
    receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "receipt": str(receipt)}, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
