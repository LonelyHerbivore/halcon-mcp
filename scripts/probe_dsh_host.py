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
        operation = " ".join(argv[1:5]) if Path(argv[0]).name.lower().startswith("dsh") else "halcon-mcp"
        raise RuntimeError(f"Command failed: {Path(argv[0]).name} {operation}; exit={completed.returncode}")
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
    work: Path, max_wait_seconds: int, without_client: bool = False,
    exercise_upgrade: bool = False,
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
    profile_dir = home / "profiles" / profile
    baseline_dependencies = json.loads((profile_dir / "package.json").read_text(
        encoding="utf-8"
    ))["dependencies"]
    baseline_patch = (profile_dir / "cordis.patch.yml").read_bytes()
    if without_client:
        package = home / "profiles" / profile / "package.json"
        manifest = json.loads(package.read_text(encoding="utf-8"))
        if "@deepseek-ai/dsh-mcp-client" in manifest["dependencies"]:
            _call([dsh, "plugin", "--profile", profile, "remove", "@deepseek-ai/dsh-mcp-client"], env)
            manifest = json.loads(package.read_text(encoding="utf-8"))
        if "@deepseek-ai/dsh-mcp-client" in manifest["dependencies"]:
            raise RuntimeError("Isolated test profile retained the official client")
    _create_smoke(target_exe, Path(env["HALCON_DSH_PROBE_HDEV"]), env)
    registration = json.loads(_call([
        str(target_exe), "--home", str(install), "lifecycle", "dsh-sync",
        "--dsh-profile", profile, "--dsh-home", str(home),
        "--runtime-python", str(runtime_python), "--json",
    ], env))
    if registration.get("status") != "configured":
        raise RuntimeError(f"Registration incomplete: {registration.get('status')}")
    if registration.get("client") not in (("installed",) if without_client else ("reused", "installed")):
        raise RuntimeError("Official MCP Client was not verified before bundle registration")
    if exercise_upgrade:
        again = json.loads(_call([
            str(target_exe), "--home", str(install), "lifecycle", "dsh-sync",
            "--dsh-profile", profile, "--dsh-home", str(home),
            "--runtime-python", str(runtime_python), "--json",
        ], env))
        if again.get("status") != "configured" or again.get("client") != "reused":
            raise RuntimeError("Repeat installation was not idempotent")
        upgraded_python = work / "updated-runtime-python.exe"
        upgraded_python.write_bytes(b"config-only test path; never executed")
        upgraded = json.loads(_call([
            str(target_exe), "--home", str(install), "lifecycle", "dsh-sync",
            "--dsh-profile", profile, "--dsh-home", str(home),
            "--runtime-python", str(upgraded_python), "--json",
        ], env))
        patch = (install / "dsh" / "halcon-mcp-bundle" / "cordis.patch.yml").read_text(
            encoding="utf-8"
        )
        if upgraded.get("status") != "configured" or json.dumps(str(upgraded_python)) not in patch:
            raise RuntimeError("Runtime Python upgrade was not persisted")
        restored = json.loads(_call([
            str(target_exe), "--home", str(install), "lifecycle", "dsh-sync",
            "--dsh-profile", profile, "--dsh-home", str(home),
            "--runtime-python", str(runtime_python), "--json",
        ], env))
        if restored.get("status") != "configured":
            raise RuntimeError("Runtime Python restoration failed")
    config = _call([dsh, "--profile", profile, "--dump-config"], env)
    guidance = (home / "AGENTS.md").read_text(encoding="utf-8-sig")
    guidance_ready = (
        "@deepseek-ai/dsh-agent-instructions" in config
        and "<!-- halcon-mcp:begin -->" in guidance
        and "<!-- halcon-mcp:end -->" in guidance
        and "## HALCON Development" in guidance
    )
    if not guidance_ready:
        raise RuntimeError("DSH Host instruction plugin or global HALCON guidance is missing")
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
    after_dependencies = json.loads((profile_dir / "package.json").read_text(
        encoding="utf-8"
    ))["dependencies"]
    client_preserved = after_dependencies.get("@deepseek-ai/dsh-mcp-client") == registration.get(
        "client_version"
    )
    third_party_preserved = all(
        after_dependencies.get(name) == version for name, version in baseline_dependencies.items()
        if name != "@deepseek-ai/dsh-mcp-client"
    ) and (profile_dir / "cordis.patch.yml").read_bytes() == baseline_patch
    cleanup_ok = (
        client_preserved and third_party_preserved
        and cleanup.get("status") == "removed"
        and "halcon-mcp-knowledge" not in after
        and "halcon-mcp-runtime" not in after
    )
    return {
        "host_tool_calls": report,
        "guidance_preconditions_passed": guidance_ready,
        "host_calls_passed": acceptance_ok(report),
        "registered": registration.get("status"),
        "client": registration.get("client"),
        "client_version": registration.get("client_version"),
        "client_install_mode": (
            "isolated_missing" if without_client
            else "preinstalled" if registration.get("client") == "reused"
            else "template_auto_installed"
        ),
        "upgrade_test_passed": exercise_upgrade,
        "registration_strategy": registration.get("strategy"),
        "uninstall": cleanup.get("status"),
        "official_client_preserved": client_preserved,
        "third_party_profile_preserved": third_party_preserved,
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
    parser.add_argument("--without-client", action="store_true",
                        help="Remove official MCP Client only from the isolated profile before testing")
    parser.add_argument("--exercise-upgrade", action="store_true",
                        help="Exercise repeat install and Runtime Python path migration in the sandbox")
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
            result = _acceptance(
                exe, knowledge_home, runtime, dsh, Path(temporary), args.timeout,
                without_client=args.without_client,
                exercise_upgrade=args.exercise_upgrade,
            )
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        result = {"status": "FAIL", "error": type(exc).__name__ + ": " + str(exc)}
    receipt = output / "host-e2e-result.json"
    receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "receipt": str(receipt)}, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
