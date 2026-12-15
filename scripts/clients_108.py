"""一次运行一个客户端。仅向合成副本投递 #104 原文，临时证据由维护者脱敏复核。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from acceptance_108 import PROMPT, ROOT, SOURCE, fixture, fresh_run, prepare

from halcon_mcp.guidance import guidance_path, update_guidance

RUNTIME = ("read_hdevelop_code", "edit_hdevelop_code", "validate_hdevelop", "run_hdevelop")


def environment(work: Path) -> dict[str, str]:
    # 不向客户端传递父会话标识、凭据、用户配置位置。系统变量仅供启动 CLI 和 HALCON。
    keep = ("PATH", "PATHEXT", "COMSPEC", "SYSTEMROOT", "WINDIR", "PROGRAMFILES",
            "PROGRAMFILES(X86)", "PROGRAMDATA", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
            "HALCONROOT", "HALCONARCH", "HALCON_MCP_RUNTIME_PYTHON")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    home = work / "home"
    temp = work / "temp"
    for folder in (home, temp, home / ".codex", home / ".claude", home / ".gemini" / "config"):
        folder.mkdir(exist_ok=True, parents=True)
    env.update(
        HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "roaming"),
        LOCALAPPDATA=str(home / "local"), XDG_CONFIG_HOME=str(home / "config"),
        XDG_CACHE_HOME=str(home / "cache"), XDG_DATA_HOME=str(home / "data"),
        CODEX_HOME=str(home / ".codex"), CLAUDE_CONFIG_DIR=str(home / ".claude"),
        TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp), GIT_CEILING_DIRECTORIES=str(work),
        PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONPATH=str(ROOT / "src"),
        HALCON_MCP_HOME=str(work / "mcp"), HALCON_MCP_STYLE_HOME=str(work / "library"),
        DISABLE_AUTOUPDATER="1", DISABLE_TELEMETRY="1",
    )
    return env


def relay(work: Path, name: str) -> int:
    """只记录协议方法和合成文件四种调用的白名单字段，忽略其他参数与回执。"""
    args = ["serve"] if name == "halcon" else [
        "runtime", "serve", "--allow-root", str(work / "project"),
        "--runtime-python", os.environ["HALCON_MCP_RUNTIME_PYTHON"],
    ]
    command = [sys.executable, "-m", "halcon_mcp.cli.main", "--home", str(work / "mcp"), *args]
    pending = {}

    def responses(proc: subprocess.Popen[bytes]) -> None:
        assert proc.stdout is not None
        with (work / f"{name}.jsonl").open("a", encoding="utf-8") as trace:
            for raw in proc.stdout:
                message = json.loads(raw)
                request = pending.pop(message.get("id"), None)
                if request:
                    result = message.get("result", {}).get("structuredContent", {}).get("result")
                    fields = ("ok", "file_sha256", "new_file_sha256", "code", "lines", "diff",
                              "diff_summary", "edits_applied", "body_verified", "script_sha256",
                              "executed_script_sha256", "halcon_version", "variables")
                    receipt = json.loads(result) if result else {}
                    item = {"request": request, "result": {k: receipt[k] for k in fields if k in receipt}}
                    print(json.dumps(item, ensure_ascii=False), file=trace, flush=True)
                sys.stdout.buffer.write(raw)
                sys.stdout.buffer.flush()

    with (work / f"{name}.events").open("a", encoding="utf-8") as log:
        print("start", file=log, flush=True)
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              env=environment(work)) as proc:
            forward = threading.Thread(target=responses, args=(proc,))
            forward.start()
            assert proc.stdin is not None
            for line in sys.stdin.buffer:
                message = json.loads(line)
                method = message.get("method")
                if method == "tools/call":
                    tool = message["params"]["name"]
                    print(method, tool, file=log, flush=True)
                    if tool in RUNTIME:
                        params = message["params"]["arguments"]
                        if Path(params["path"]).resolve() != work / "project" / SOURCE:
                            raise ValueError("验收仅允许访问指定的合成源码")
                        fields = ("edits", "mode", "dry_run", "detail", "procedure", "expected_sha256",
                                  "validation_level", "outputs", "format")
                        pending[message["id"]] = {"tool": tool, "path": SOURCE,
                                                  **{k: params[k] for k in fields if k in params}}
                elif method in ("initialize", "tools/list"):
                    print(method, file=log, flush=True)
                proc.stdin.write(line)
                proc.stdin.flush()
            proc.stdin.close()
            forward.join()
            return proc.wait()


def configure(client: str, work: Path, env: dict[str, str]) -> list[str]:
    key = "antigravity" if client == "agy" else client
    update_guidance(guidance_path(key, env=env))
    servers = {
        name: {"command": sys.executable,
               "args": ["-B", str(Path(__file__).resolve()), "--relay", name, work.name],
               "env": {k: env[k] for k in ("PYTHONPATH", "PYTHONUTF8", "HALCON_MCP_RUNTIME_PYTHON")}}
        for name in ("halcon", "halcon-runtime")
    }
    if client == "codex":
        config = Path(env["CODEX_HOME"]) / "config.toml"
        with config.open("x", encoding="utf-8") as out:
            print('project_root_markers = ["halcon-mcp"]', file=out)
            for name, item in servers.items():
                print(f"[mcp_servers.{name}]", file=out)
                for field in ("command", "args"):
                    print(f"{field} = {json.dumps(item[field])}", file=out)
                print(f"[mcp_servers.{name}.env]", file=out)
                for key, value in item["env"].items():
                    print(f"{key} = {json.dumps(value)}", file=out)
        return ["exec", "--ephemeral", "--json", "--skip-git-repo-check"]

    config = (work / "mcp.json" if client == "claude"
              else Path(env["HOME"]) / ".gemini/config/mcp_config.json")
    config.write_text(fixture.json_text({"mcpServers": servers}), encoding="utf-8")
    if client == "claude":
        return ["--strict-mcp-config", "--mcp-config", str(config), "--no-session-persistence",
                "--verbose", "--output-format", "stream-json", "--print"]
    return ["--log-file", str(work / "agy.log"), "--output-format", "stream-json", "--print"]


def launch(client: str, *, allow_mcp: bool = False) -> int:
    work = fresh_run(client)
    print(work, flush=True)
    env = environment(work)
    project = work / "project"
    snapshot = prepare(work)
    flags = configure(client, work, env)
    if allow_mcp:
        settings = work / "permissions.json"
        allow = [f"mcp(halcon-runtime/{name})" for name in RUNTIME]
        allow.extend(["mcp(halcon/get_operator)", "mcp(halcon/halcon_usage_guide)"])
        settings.write_text(fixture.json_text({"permissions": {"allow": allow}}), encoding="utf-8")
        flags[:0] = ["--settings", str(settings)]
    executable = shutil.which(client)
    if executable is None:
        raise FileNotFoundError(client)
    if client == "agy":
        # 部分 Windows 版本会为当前可执行文件启动后台更新。复跑只启动工作树内的临时副本。
        binary = work / "bin" / Path(executable).name
        binary.parent.mkdir()
        shutil.copy2(executable, binary)
        executable = str(binary)
        env["PATH"] = str(binary.parent) + os.pathsep + env["PATH"]
    version = subprocess.run([executable, "--version"], cwd=project, env=env, capture_output=True,
                             check=True, timeout=30).stdout.decode("utf-8").strip()
    # 保留单轮隔离事件供人工核查。报告中只节选经脱敏的必要字段。
    with (work / "stdout.jsonl").open("xb") as out, (work / "stderr.log").open("xb") as err:
        result = subprocess.run([executable, *flags, PROMPT], env=env, cwd=project, timeout=300,
                                stdin=subprocess.DEVNULL, stdout=out, stderr=err, check=False)
    receipt = {
        "client": client, "version": version, "snapshot": snapshot, "exit": result.returncode,
        "allow_mcp": allow_mcp,
        "source_after": fixture.sha((project / SOURCE).read_bytes()),
        "mcp": {name: (work / f"{name}.events").read_text(encoding="utf-8").splitlines()
                if (work / f"{name}.events").exists() else [] for name in ("halcon", "halcon-runtime")},
    }
    (work / "receipt.json").write_text(fixture.json_text(receipt), encoding="utf-8")
    print(fixture.json_text(receipt))
    return result.returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--relay", choices=["halcon", "halcon-runtime"])
    parser.add_argument("--allow-mcp", action="store_true", help="仅 AGY 本次会话授权六个 MCP 方法")
    parser.add_argument("target")
    args = parser.parse_args()
    if args.relay:
        work = (ROOT / "tmp" / args.target).resolve()
        if work.parent != ROOT / "tmp" or not work.name.startswith("108-"):
            parser.error("只允许使用本次生成的隔离目录")
        sys.exit(relay(work, args.relay))
    if args.target not in ("claude", "codex", "agy"):
        parser.error("请选择 claude、codex 或 agy")
    if args.allow_mcp and args.target != "agy":
        parser.error("--allow-mcp 只适用于 agy")
    sys.exit(launch(args.target, allow_mcp=args.allow_mcp))
