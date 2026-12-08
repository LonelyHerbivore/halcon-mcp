#!/usr/bin/env python
"""M9 / T9-1..T9-4：用本机真实 HALCON 端到端验证 Runtime 执行服务（实测基线：24.11.1.0）。

必须在装了官方绑定的 Runtime 环境里跑::

    .venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py --workdir tmp/m9

每一步显式打印 PASS / FAIL / SKIP / UNVERIFIED，并写 JSON 证据；缺 HALCON 时
记 SKIP 并以退出码 0 结束（不伪造 PASS），本脚本自身断言失败时退出码 1。

覆盖：

- T9-1 正常与非法脚本（格式/语法/缺图片/缺变量/空 Tuple 可区分）+ 源文件哈希未变；
- T9-2 超时、取消、Worker 被杀后重启、无残留子进程；
- T9-3 DynOffset=12 → 5 枚、DynOffset=5 → 16 枚，返回面积与中心坐标；
- T9-4 Runtime MCP 的 initialize → tools/list → tools/call 与 stdout 纯协议。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.runtime import contract  # noqa: E402
from halcon_mcp.runtime.controller import (  # noqa: E402
    RuntimeController,
    RuntimeWorkerConfig,
    dll_env,
    find_worker_python,
)
from halcon_mcp.versioning import read_install_version  # noqa: E402
from halcon_mcp.writers.hdevelop import (  # noqa: E402
    BodyItem,
    Parameter,
    ProcedureSpec,
    render_procedure,
    render_program,
    write_source,
)

DEFAULT_SCRIPT = PROJECT_ROOT / "halcon test" / "detect_coins.hdev"
DEFAULT_IMAGE = PROJECT_ROOT / "halcon test" / "test img.png"
EXPECTED_FINAL_COUNT = 16
EXPECTED_INITIAL_COUNT = 5
EXPECTED_AREA_RANGE = (1592, 1740)

_results: list[dict[str, Any]] = []


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def record(name: str, ok: bool, detail: str, **evidence: Any) -> bool:
    status = "PASS" if ok else "FAIL"
    _results.append({"name": name, "status": status, "detail": detail, "evidence": evidence})
    print(f"[{status}] {name} — {detail}")
    return ok


def skip(name: str, detail: str) -> None:
    _results.append({"name": name, "status": "SKIP", "detail": detail, "evidence": {}})
    print(f"[SKIP] {name} — {detail}")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pid_alive(pid: int) -> bool:
    proc = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return str(pid) in proc.stdout


# ---------------------------------------------------------------------------
# 资产
# ---------------------------------------------------------------------------


def _write_assets(workdir: Path) -> dict[str, Path]:
    assets = workdir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    plain = assets / "plain_text.hdev"
    plain.write_text("read_image (Image, 'x')\n", encoding="utf-8")
    syntax = assets / "syntax_error.hdev"
    syntax.write_text(
        render_program(statements=("A := 1", "B := )("), comments=("c1", "c2")),
        encoding="utf-8",
        newline="\n",
    )
    missing_image = assets / "missing_image.hdev"
    missing_image.write_text(
        render_program(statements=("read_image (Image, 'no_such_file.png')",)),
        encoding="utf-8",
        newline="\n",
    )
    empty_tuple = assets / "empty_tuple.hdev"
    empty_tuple.write_text(
        render_program(statements=("Values := []", "A := 1")),
        encoding="utf-8",
        newline="\n",
    )
    slow = assets / "slow.hdev"
    slow.write_text(
        render_program(
            statements=(
                "Accum := 0",
                "for i := 1 to 100000000 by 1",
                "Accum := Accum + i",
                "endfor",
            ),
            comments=("超时/取消基线：长循环，不会自行结束",),
        ),
        encoding="utf-8",
        newline="\n",
    )
    library = assets / "m9_coin_stats.hdvp"
    write_source(library, render_procedure(_coin_procedure()), overwrite=True)
    return {
        "plain": plain,
        "syntax": syntax,
        "missing_image": missing_image,
        "empty_tuple": empty_tuple,
        "slow": slow,
        "library": library,
    }


def _coin_procedure() -> ProcedureSpec:
    return ProcedureSpec(
        name="m9_coin_stats",
        parameters=(
            Parameter("Image", "iconic", "in"),
            Parameter("MinArea", "ctrl", "in"),
            Parameter("Offset", "ctrl", "in"),
            Parameter("Coins", "iconic", "out"),
            Parameter("Count", "ctrl", "out"),
            Parameter("Areas", "ctrl", "out"),
        ),
        body=(
            BodyItem("comment", "M9：Image 输入 + 控制输入 -> Region/数值输出"),
            BodyItem("statement", "mean_image (Image, MeanImage, 51, 51)"),
            BodyItem(
                "statement", "dyn_threshold (Image, MeanImage, RegionDyn, Offset, 'dark')"
            ),
            BodyItem("statement", "closing_circle (RegionDyn, RegionClosed, 2.0)"),
            BodyItem("statement", "fill_up (RegionClosed, RegionFilled)"),
            BodyItem("statement", "opening_circle (RegionFilled, RegionOpened, 1.0)"),
            BodyItem("statement", "connection (RegionOpened, ConnectedRegions)"),
            BodyItem(
                "statement",
                "select_shape (ConnectedRegions, Coins, 'area', 'and', MinArea, 1800)",
            ),
            BodyItem("statement", "count_obj (Coins, Count)"),
            BodyItem("statement", "area_center (Coins, Areas, Rows, Cols)"),
            BodyItem("statement", "return ()"),
        ),
    )


# ---------------------------------------------------------------------------
# 各项验证
# ---------------------------------------------------------------------------


def check_environment() -> bool:
    try:
        python = find_worker_python(None)
        halcon_bin = Path(dll_env().get("HALCON_MCP_HALCON_BIN", ""))
        if not halcon_bin.is_dir():
            raise FileNotFoundError("未找到 HALCON Runtime bin 目录")
    except Exception as exc:
        skip("T9-0 Runtime 解释器", str(exc))
        return False
    print(f"[info] worker python = {python}")
    return record("T9-0 Runtime 解释器", True, f"已找到装了绑定的解释器: {python}")


def check_t9_1(
    ctl: RuntimeController, assets: dict[str, Path], workdir: Path
) -> None:
    before_script = _sha(DEFAULT_SCRIPT)
    before_image = _sha(DEFAULT_IMAGE)

    validate = ctl.validate(contract.ValidateRequest(script=DEFAULT_SCRIPT))
    record(
        "T9-1a 合法脚本加载",
        validate["status"] == contract.STATUS_OK,
        f"status={validate['status']} halcon={validate['halcon_version']} 耗时={validate['duration_ms']}ms",
        procedures=validate.get("procedures"),
    )

    plain = ctl.validate(contract.ValidateRequest(script=assets["plain"]))
    record(
        "T9-1b 非 XML 脚本",
        plain["status"] == contract.STATUS_FAILED
        and plain["failure"]["kind"] == contract.KIND_PROGRAM_FORMAT,
        f"kind={plain['failure']['kind']} code={plain['failure']['error_code']}",
        failure=plain["failure"],
    )

    syntax = ctl.validate(contract.ValidateRequest(script=assets["syntax"]))
    location = syntax.get("failure") or {}
    record(
        "T9-1c 语法错误定位",
        syntax["status"] == contract.STATUS_FAILED
        and location.get("kind") == contract.KIND_PROGRAM_SYNTAX
        and location.get("body_line") == 4
        and location.get("physical_line", 0) > 0,
        f"kind={location.get('kind')} body_line={location.get('body_line')} "
        f"physical_line={location.get('physical_line')}",
        failure=location,
    )

    missing = ctl.run(contract.RunRequest(script=assets["missing_image"], outputs=("Image",)))
    record(
        "T9-1d 缺输入图片",
        missing["status"] == contract.STATUS_FAILED
        and missing["failure"]["kind"] == contract.KIND_INPUT_MISSING,
        f"kind={missing['failure']['kind']} code={missing['failure']['error_code']}",
        failure=missing["failure"],
    )

    unknown = ctl.run(
        contract.RunRequest(script=DEFAULT_SCRIPT, outputs=("CoinCount", "NotAVariable"))
    )
    record(
        "T9-1e 缺变量可区分",
        unknown["status"] == contract.STATUS_OK
        and unknown["variables"]["CoinCount"]["items"] == [EXPECTED_FINAL_COUNT]
        and "NotAVariable" in unknown.get("variable_errors", {}),
        f"CoinCount={unknown['variables']['CoinCount']['items']} "
        f"errors={list(unknown.get('variable_errors', {}))}",
        variable_errors=unknown.get("variable_errors"),
    )

    empty = ctl.run(contract.RunRequest(script=assets["empty_tuple"], outputs=("Values",)))
    empty_entry = empty["variables"].get("Values", {})
    record(
        "T9-1f 空 Tuple",
        empty["status"] == contract.STATUS_OK
        and empty_entry.get("length") == 0
        and "空 Tuple" in (empty_entry.get("note") or ""),
        f"length={empty_entry.get('length')} note={empty_entry.get('note')}",
        variables=empty["variables"],
    )

    record(
        "T9-1g 源文件哈希未变",
        _sha(DEFAULT_SCRIPT) == before_script and _sha(DEFAULT_IMAGE) == before_image,
        f"hdev={_sha(DEFAULT_SCRIPT)[:12]} png={_sha(DEFAULT_IMAGE)[:12]}",
        script_sha256=before_script,
        image_sha256=before_image,
    )


def check_t9_2(ctl: RuntimeController, assets: dict[str, Path]) -> None:
    started = time.monotonic()
    timed_out = ctl.run(
        contract.RunRequest(script=assets["slow"], timeout_seconds=3.0, outputs=("Accum",))
    )
    elapsed = time.monotonic() - started
    killed_pid = timed_out["worker"].get("pid", -1)
    record(
        "T9-2a 超时被杀",
        timed_out["status"] == contract.STATUS_TIMEOUT
        and timed_out["exit_status"] == contract.EXIT_TIMEOUT
        and elapsed < 60
        and not _pid_alive(killed_pid),
        f"status={timed_out['status']} exit={timed_out['exit_status']} "
        f"耗时={elapsed:.2f}s killed_pid={killed_pid} alive={_pid_alive(killed_pid)}",
        failure=timed_out["failure"],
        kill=timed_out["worker"].get("kill"),
    )

    after = ctl.run(
        contract.RunRequest(script=DEFAULT_SCRIPT, outputs=("CoinCount",))
    )
    record(
        "T9-2b 超时后重启成功",
        after["status"] == contract.STATUS_OK
        and after["variables"]["CoinCount"]["items"] == [EXPECTED_FINAL_COUNT]
        and after["worker"].get("pid") != killed_pid,
        f"status={after['status']} restarts={after['worker'].get('restarts')} "
        f"new_pid={after['worker'].get('pid')}",
        worker=after["worker"],
    )

    import threading

    cancel_event = threading.Event()
    threading.Timer(1.5, cancel_event.set).start()
    cancelled = ctl.run(
        contract.RunRequest(script=assets["slow"], timeout_seconds=120),
        cancel_event=cancel_event,
    )
    cancelled_pid = cancelled["worker"].get("pid", -1)
    record(
        "T9-2c 取消可区分于超时",
        cancelled["status"] == contract.STATUS_CANCELLED
        and cancelled["exit_status"] == contract.EXIT_CANCELLED
        and not _pid_alive(cancelled_pid),
        f"status={cancelled['status']} exit={cancelled['exit_status']} "
        f"pid_alive={_pid_alive(cancelled_pid)}",
        cancel=cancelled["worker"].get("cancel"),
    )

    final = ctl.run(contract.RunRequest(script=DEFAULT_SCRIPT, outputs=("CoinCount",)))
    record(
        "T9-2d 取消后再次重启成功",
        final["status"] == contract.STATUS_OK
        and final["variables"]["CoinCount"]["items"] == [EXPECTED_FINAL_COUNT],
        f"status={final['status']} restarts={final['worker'].get('restarts')}",
    )


def check_t9_3(ctl: RuntimeController) -> None:
    runs: dict[int, dict[str, Any]] = {}
    for offset in (12, 5):
        runs[offset] = ctl.run(
            contract.RunRequest(
                script=DEFAULT_SCRIPT,
                constants={"DynOffset": offset},
                outputs=("CoinCount", "Area", "Row", "Column", "DynOffset"),
                sample=contract.SampleSpec(limit=32, mode="items"),
            )
        )
    initial = runs[12]
    final = runs[5]
    initial_count = initial["variables"].get("CoinCount", {}).get("items")
    final_count = final["variables"].get("CoinCount", {}).get("items")
    areas = final["variables"].get("Area", {}).get("items") or []
    rows = final["variables"].get("Row", {}).get("items") or []
    columns = final["variables"].get("Column", {}).get("items") or []

    record(
        "T9-3a DynOffset=12 → 5 枚",
        initial["status"] == contract.STATUS_OK
        and initial_count == [EXPECTED_INITIAL_COUNT]
        and initial["constants_applied"]["DynOffset"]["new_literal"] == "12",
        f"count={initial_count} applied={initial.get('constants_applied')}",
        variables={"CoinCount": initial_count},
    )
    record(
        "T9-3b DynOffset=5 → 16 枚",
        final["status"] == contract.STATUS_OK and final_count == [EXPECTED_FINAL_COUNT],
        f"count={final_count}",
        variables={"CoinCount": final_count},
    )
    record(
        "T9-3c 面积与中心坐标",
        len(areas) == EXPECTED_FINAL_COUNT
        and len(rows) == EXPECTED_FINAL_COUNT
        and len(columns) == EXPECTED_FINAL_COUNT
        and min(areas) == EXPECTED_AREA_RANGE[0]
        and max(areas) == EXPECTED_AREA_RANGE[1],
        f"area=[{min(areas) if areas else None}, {max(areas) if areas else None}] "
        f"n={len(rows)} 首中心=({rows[0]:.2f}, {columns[0]:.2f})"
        if rows and columns
        else f"area={areas}",
        areas=areas,
        rows=rows,
        columns=columns,
    )
    record(
        "T9-3d 常量改写在隔离副本",
        initial["isolated_copy"] is True
        and initial["source_unchanged"] is True
        and initial["script_sha256"] != initial["executed_script_sha256"],
        f"isolated={initial['isolated_copy']} src={initial['script_sha256'][:12]} "
        f"exec={initial['executed_script_sha256'][:12]}",
        source_unchanged=initial["source_unchanged"],
    )


def _mcp_server_python() -> Path:
    """Runtime MCP 进程用的解释器：必须是**装了 mcp SDK** 的那个。

    ``.venv-runtime`` 只有 ``mvtec-halcon``（执行用），没有 ``mcp``；因此服务进程
    与 Worker 进程是两个不同解释器——这正是「执行与协议分离」的落点。
    """
    candidates = [
        PROJECT_ROOT / ".venv" / "Scripts" / "python.exe",
        Path(sys.executable),
    ]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        proc = subprocess.run(
            [str(candidate), "-c", "import mcp"],
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0:
            return candidate
    raise RuntimeError("找不到装了 mcp SDK 的解释器（先运行 scripts/bootstrap.sh）")


def check_t9_4(ctl: RuntimeController, workdir: Path) -> None:
    """Runtime MCP：真子进程 initialize → tools/list → tools/call，stdout 纯协议。"""
    runs_dir = workdir / "mcp-runs"
    try:
        server_python = _mcp_server_python()
    except RuntimeError as exc:
        skip("T9-4 Runtime MCP 协议", str(exc))
        return
    print(f"[info] runtime mcp python = {server_python}")
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "e2e-m9", "version": "0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "run_hdevelop",
                "arguments": {
                    "path": str(DEFAULT_SCRIPT),
                    "constants": {"DynOffset": 5},
                    "outputs": ["CoinCount"],
                    "mode": "items",
                },
            },
        },
    ]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(
        [
            str(server_python),
            "-m",
            "halcon_mcp.cli.main",
            "--home",
            str(workdir / "mcp-home"),
            "runtime",
            "serve",
            "--runs-dir",
            str(runs_dir),
            "--allow-root",
            str(PROJECT_ROOT),
            "--runtime-python",
            str(find_worker_python(None)),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(PROJECT_ROOT),
        env=env,
    )
    replies: dict[int, Any] = {}
    raw_lines: list[str] = []
    try:
        assert proc.stdin is not None and proc.stdout is not None
        for message in requests:
            proc.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
            proc.stdin.flush()
            request_id = message.get("id")
            if request_id is None:
                continue
            line = proc.stdout.readline().decode("utf-8", "replace")
            raw_lines.append(line)
            replies[int(str(request_id))] = json.loads(line)
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        stderr = proc.stderr.read() if proc.stderr is not None else b""
        proc.wait(timeout=180)

    tools = sorted(tool["name"] for tool in replies[2]["result"]["tools"])
    # M10 起 Runtime MCP 多了 inspect_runtime / release_runtime_objects；T9-4 断言的是
    # 「M9 三工具仍在且可用」，不锁死总数（否则每个后续阶段都要改这份 M9 证据脚本）。
    m9_tools = {"get_run_variables", "run_hdevelop", "validate_hdevelop"}
    record(
        "T9-4a Runtime MCP 三工具（M10 起为五工具，M9 三工具必须仍在）",
        m9_tools <= set(tools),
        f"tools={tools} server={replies[1]['result']['serverInfo']['name']}",
        tools=tools,
        m9_tools=sorted(m9_tools),
    )
    payload = json.loads(replies[3]["result"]["content"][0]["text"])
    record(
        "T9-4b tools/call 真实执行",
        payload.get("status") == contract.STATUS_OK
        and payload["variables"]["CoinCount"]["items"] == [EXPECTED_FINAL_COUNT],
        f"status={payload.get('status')} CoinCount={payload.get('variables',{}).get('CoinCount',{}).get('items')}",
        run_id=payload.get("run_id"),
    )
    pure = all(line.strip().startswith("{") for line in raw_lines if line.strip())
    record(
        "T9-4c stdout 纯协议",
        pure and b"halcon-runtime" in stderr,
        f"stdout_lines={len(raw_lines)} stderr_has_diag={b'halcon-runtime' in stderr}",
    )


def check_procedure_path(ctl: RuntimeController, assets: dict[str, Path]) -> None:
    """Procedure 输入参数优先：.hdvp + Image/控制输入 → 数值输出。"""
    results = {}
    for offset in (12, 5):
        results[offset] = ctl.run(
            contract.RunRequest(
                script=assets["library"],
                parameters={"MinArea": 900, "Offset": offset},
                iconic_inputs={"Image": DEFAULT_IMAGE},
                outputs=("Count", "Areas"),
                sample=contract.SampleSpec(limit=32, mode="items"),
            )
        )
    initial = results[12]["variables"].get("Count", {}).get("items")
    final = results[5]["variables"].get("Count", {}).get("items")
    record(
        "T9-3e Procedure 输入参数生效",
        initial == [EXPECTED_INITIAL_COUNT] and final == [EXPECTED_FINAL_COUNT],
        f"Offset12={initial} Offset5={final}",
        mode=results[5]["mode"],
    )


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="M9 Runtime 端到端验证（真实 HALCON）")
    parser.add_argument("--workdir", type=Path, default=PROJECT_ROOT / "tmp" / "m9-e2e")
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    args.workdir = args.workdir.resolve()
    args.workdir.mkdir(parents=True, exist_ok=True)
    print(f"[info] workdir = {args.workdir}")

    if not check_environment():
        payload = {"results": _results, "workdir": str(args.workdir)}
        if args.json:
            args.json.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        print("[info] 缺少可用的 Runtime 环境，全部记 SKIP（不判 PASS）")
        return 0

    assets = _write_assets(args.workdir)
    halcon_bin = Path(dll_env().get("HALCON_MCP_HALCON_BIN", ""))
    halcon_version = str(read_install_version(halcon_bin.parent.parent))
    config = RuntimeWorkerConfig(
        home=args.workdir / "home", work_dir=args.workdir / "work",
        halcon_bin=halcon_bin,
    )
    ctl = RuntimeController(config)
    try:
        check_t9_1(ctl, assets, args.workdir)
        check_t9_2(ctl, assets)
        check_t9_3(ctl)
        check_procedure_path(ctl, assets)
    finally:
        ctl.close()
    check_t9_4(ctl, args.workdir)

    payload = {
        "workdir": str(args.workdir),
        "worker_python": str(find_worker_python(None)),
        "halcon_version": halcon_version,
        "results": _results,
        "pass_count": sum(1 for item in _results if item["status"] == "PASS"),
        "fail_count": sum(1 for item in _results if item["status"] == "FAIL"),
        "skip_count": sum(1 for item in _results if item["status"] == "SKIP"),
    }
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(
        f"\n[summary] PASS {payload['pass_count']} / FAIL {payload['fail_count']} "
        f"/ SKIP {payload['skip_count']}"
    )
    return 0 if payload["fail_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
