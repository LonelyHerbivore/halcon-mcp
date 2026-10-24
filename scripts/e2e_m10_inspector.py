#!/usr/bin/env python
"""M10 / M10.1 端到端验证：统一对象检查与 Region×Image 灰度/颜色统计。

必须在装了官方绑定的 Runtime 环境里跑::

    .venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py --workdir tmp/m10

每一步显式打印 PASS / FAIL / SKIP / UNVERIFIED，并写 JSON 证据；缺 HALCON 时
记 SKIP 并以退出码 0 结束（不伪造 PASS），断言失败时退出码 1。

覆盖：

- D1（M9 验收 P2）：Runtime MCP / CLI 的 ``iconic_inputs`` 与 Procedure 图像输入；
- D2（M9 验收 P2）：``runtime serve`` 通过 try/finally 关闭 RuntimeController；
- T10-1 硬币 Region 16 个、面积 1592–1740、中心与 HALCON 输出一致；
- T10-2 Image / Region / XLD / HTuple 的合法属性与 ``allowed_metrics``；
- T10-3 1 万元素 Tuple、上千对象的摘要/分页/字节预算；
- T10-4 生命周期：释放、Worker 崩溃、重启、跨 run 引用、内存不无限增长；
- T10-5 byte / uint2 / real 原始像素逐点一致；
- T10-6 已知样本统计与独立 Python 真值逐项核对（含方差/标准差定义）；
- T10-7 Image / 通道切换、缺失 image_ref、非法通道；
- T10-8 Domain 交集、region_only、空结果；
- T10-9 位深、量化直方图、entropy 类型限制；
- T10-10 1000+ Region 批量统计的分页/字节/时间预算；
- T10-11（r3）`points` / `contours` 的续页游标可达性（`point_offset` vs `offset`）；
- T10-12（r3）`max_bytes` 极小值必须显式拒绝，且边界值仍不超预算。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.runtime import contract  # noqa: E402
from halcon_mcp.runtime import tools as runtime_tools  # noqa: E402
from halcon_mcp.runtime.controller import (  # noqa: E402
    RuntimeController,
    RuntimeWorkerConfig,
    find_worker_python,
)
from halcon_mcp.writers.hdevelop import (  # noqa: E402
    BodyItem,
    Parameter,
    ProcedureSpec,
    render_procedure,
    render_program,
)

DEFAULT_SCRIPT = PROJECT_ROOT / "halcon test" / "detect_coins.hdev"
DEFAULT_IMAGE = PROJECT_ROOT / "halcon test" / "test img.png"
EXPECTED_COUNT = 16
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


def _worker_processes() -> list[str]:
    proc = subprocess.run(
        ["wmic", "process", "where", "name='python.exe'", "get", "ProcessId,CommandLine", "/format:csv"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return [line for line in proc.stdout.splitlines() if "halcon_mcp.runtime.worker" in line]


# ---------------------------------------------------------------------------
# 资产
# ---------------------------------------------------------------------------


def _procedure_asset(workdir: Path) -> Path:
    """带 Image 输入参数的 .hdvp（D1 的 Procedure 图像输入能力）。"""
    assets = workdir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    spec = ProcedureSpec(
        name="m10_proc_stat",
        parameters=(
            Parameter("Image", "iconic", "in"),
            Parameter("Offset", "ctrl", "in"),
            Parameter("Coins", "iconic", "out"),
            Parameter("Count", "ctrl", "out"),
            Parameter("Areas", "ctrl", "out"),
        ),
        body=(
            BodyItem("comment", "M10/D1：Image 输入 -> Region + 数值输出"),
            BodyItem("statement", "mean_image (Image, MeanImage, 51, 51)"),
            BodyItem("statement", "dyn_threshold (Image, MeanImage, RegionDyn, Offset, 'dark')"),
            BodyItem("statement", "closing_circle (RegionDyn, RegionClosed, 2.0)"),
            BodyItem("statement", "fill_up (RegionClosed, RegionFilled)"),
            BodyItem("statement", "opening_circle (RegionFilled, RegionOpened, 1.0)"),
            BodyItem("statement", "connection (RegionOpened, ConnectedRegions)"),
            BodyItem(
                "statement", "select_shape (ConnectedRegions, Coins, 'area', 'and', 900, 1800)"
            ),
            BodyItem("statement", "count_obj (Coins, Count)"),
            BodyItem("statement", "area_center (Coins, Areas, Rows, Cols)"),
            BodyItem("statement", "return ()"),
        ),
    )
    path = assets / "m10_proc_stat.hdvp"
    path.write_text(render_procedure(spec), encoding="utf-8", newline="\n")
    return path


def _script(workdir: Path, name: str, statements: tuple[str, ...]) -> Path:
    workdir.mkdir(parents=True, exist_ok=True)
    path = workdir / name
    path.write_text(render_program(statements=statements), encoding="utf-8", newline="\n")
    return path


# ---------------------------------------------------------------------------
# D1 / D2（M9 验收 P2 的回归）
# ---------------------------------------------------------------------------


def check_d1(
    ctl: RuntimeController, ctx: runtime_tools.RuntimeToolContext, workdir: Path
) -> None:
    library = _procedure_asset(workdir)
    result = runtime_tools.run_hdevelop(
        ctx,
        str(library),
        iconic_inputs={"Image": str(DEFAULT_IMAGE)},
        parameters={"Offset": 5},
        outputs=["Count", "Areas"],
        limit=32,
        mode="items",
        capture_iconic=["Coins", "Image"],
    )
    ok = (
        result.get("ok") is True
        and result.get("mode") == "procedure"
        and result.get("variables", {}).get("Count", {}).get("items") == [EXPECTED_COUNT]
        and result.get("applied_iconic_inputs", {}).get("Image") == str(DEFAULT_IMAGE)
    )
    record(
        "D1a MCP/工具层 iconic_inputs 传入 Procedure 图像输入",
        ok,
        f"status={result.get('status')} Count={result.get('variables', {}).get('Count', {}).get('items')}",
        applied_iconic_inputs=result.get("applied_iconic_inputs"),
        failure=result.get("failure"),
    )

    # CLI 等价入口（--iconic NAME=PATH）
    cli = subprocess.run(
        [
            str(PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"),
            "-m",
            "halcon_mcp.cli.main",
            "runtime",
            "run",
            str(library),
            "--iconic",
            f"Image={DEFAULT_IMAGE}",
            "--param",
            "Offset=5",
            "--output",
            "Count",
            "--runtime-python",
            str(find_worker_python(None)),
            "--runs-dir",
            str(workdir / "cli-runs"),
            "--json",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(PROJECT_ROOT),
        check=False,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    try:
        payload = json.loads(cli.stdout)
    except json.JSONDecodeError:
        payload = {}
    record(
        "D1b CLI --iconic 支持 Procedure 图像输入",
        cli.returncode == 0
        and payload.get("ok") is True
        and payload.get("variables", {}).get("Count", {}).get("items") == [EXPECTED_COUNT],
        f"rc={cli.returncode} Count={payload.get('variables', {}).get('Count', {}).get('items')}",
        stderr_tail=cli.stderr[-400:],
    )

    # Procedure 输入图像也能被 inspect（Region×Image 统计需要 image_ref）
    stats = runtime_tools.inspect_runtime(
        ctx,
        str(result.get("run_id")),
        region_ref="Coins",
        image_ref="Image",
        metrics=["mean", "valid_pixel_count"],
        limit=3,
    )
    record(
        "D1c Procedure 的输入 Image 可作为 image_ref 参与统计",
        stats.get("ok") is True and len(stats.get("items") or []) == 3,
        f"mean={[entry.get('metrics', {}).get('mean') for entry in (stats.get('items') or [])]}",
        error=stats.get("error"),
    )
    ctl.release_objects(str(result.get("run_id")))
    del ctl


def check_d2(workdir: Path) -> None:
    """``runtime serve`` 正常退出时必须关掉 Worker（M9 验收 D2）。"""
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "HALCON_MCP_RUNTIME_PYTHON": str(find_worker_python(None)),
    }
    proc = subprocess.Popen(
        [
            str(PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"),
            "-m",
            "halcon_mcp.cli.main",
            "--home",
            str(workdir / "d2-home"),
            "runtime",
            "serve",
            "--runs-dir",
            str(workdir / "d2-runs"),
            "--runtime-python",
            str(find_worker_python(None)),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(PROJECT_ROOT),
        env=env,
    )
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "e2e-m10", "version": "0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "run_hdevelop",
                "arguments": {
                    "path": str(DEFAULT_SCRIPT),
                    "outputs": ["CoinCount"],
                    "capture_iconic": ["SelectedRegions"],
                },
            },
        },
    ]
    replies: dict[int, Any] = {}
    stdout_lines: list[str] = []
    assert proc.stdin is not None and proc.stdout is not None
    for message in requests:
        proc.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
        proc.stdin.flush()
        if message.get("id") is None:
            continue
        line = proc.stdout.readline()
        stdout_lines.append(line.decode("utf-8", "replace").strip())
        replies[int(str(message["id"]))] = json.loads(line)
    before = len(_worker_processes())
    proc.stdin.close()
    proc.wait(timeout=120)
    time.sleep(2.0)
    after = len(_worker_processes())
    stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    record(
        "D2 runtime serve 正常退出后 Worker 进程树已回收",
        before >= 1 and after == 0 and proc.returncode == 0,
        f"退出前 Worker 进程 {before} 个 → 退出 2s 后 {after} 个；rc={proc.returncode}",
        close_error="关闭 Runtime 失败" in stderr,
    )
    payload = json.loads(replies[2]["result"]["content"][0]["text"])
    record(
        "D2b 同一次服务会话里 MCP run 与对象引用可用",
        payload.get("ok") is True and "SelectedRegions" in (payload.get("object_refs") or {}).get("iconic", []),
        f"ok={payload.get('ok')} refs={(payload.get('object_refs') or {}).get('iconic')}",
        stdout_all_json=all(line.startswith("{") for line in stdout_lines),
    )


# ---------------------------------------------------------------------------
# T10 各项
# ---------------------------------------------------------------------------


def check_t10_1(
    ctx: runtime_tools.RuntimeToolContext, run: dict
) -> None:
    run_id = run["run_id"]
    payload = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="SelectedRegions", metrics=["count", "area", "center"],
        detail="items", limit=32,
    )
    areas = [entry["area"] for entry in payload.get("objects") or []]
    rows = [entry["center"][0] for entry in payload.get("objects") or []]
    columns = [entry["center"][1] for entry in payload.get("objects") or []]
    expected_areas = run["variables"]["Area"]["items"]
    expected_rows = run["variables"]["Row"]["items"]
    expected_columns = run["variables"]["Column"]["items"]
    ok = (
        payload.get("count") == EXPECTED_COUNT
        and min(areas) == EXPECTED_AREA_RANGE[0]
        and max(areas) == EXPECTED_AREA_RANGE[1]
        and areas == expected_areas
        and rows == expected_rows
        and columns == expected_columns
    )
    record(
        "T10-1 硬币 Region 16 个、面积 1592–1740、中心与 HALCON 逐项一致",
        ok,
        f"count={payload.get('count')} area={min(areas)}–{max(areas)} "
        f"center_equal={rows == expected_rows and columns == expected_columns}",
        first_three_areas=areas[:3],
        first_center=[rows[0], columns[0]] if rows else None,
    )


def check_t10_2(ctx: runtime_tools.RuntimeToolContext, run: dict, workdir: Path) -> None:
    run_id = run["run_id"]
    image = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="Image", metrics=["size", "type", "channels", "domain"]
    )
    region = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="SelectedRegions", metrics=["circularity", "bbox"], limit=2
    )
    mixed = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="SelectedRegions", metrics=["size", "area"], limit=1
    )
    tuple_payload = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="Area", detail="items", limit=3
    )
    record(
        "T10-2 Image 属性（宽高/通道/type/domain）正确",
        image.get("ok") is True
        and image.get("width") == 300
        and image.get("height") == 300
        and image.get("channels") == 1
        and image.get("type") == "byte"
        and image.get("domain", {}).get("is_full_domain") is True,
        f"size={image.get('width')}x{image.get('height')} type={image.get('type')} "
        f"ch={image.get('channels')} domain={image.get('domain', {}).get('area')}",
    )
    record(
        "T10-2 Region 合法指标正确、不适用指标返回 allowed_metrics",
        region.get("ok") is True
        and len(region.get("objects") or []) == 2
        and mixed.get("unsupported_metrics") == ["size"]
        and "area" in (region.get("allowed_metrics") or []),
        f"allowed={region.get('allowed_metrics')} unsupported={mixed.get('unsupported_metrics')}",
    )
    # XLD：另建脚本（硬币脚本没有 XLD 输出）
    xld_script = _script(
        workdir,
        "e2e_m10_xld.hdev",
        (
            "gen_contour_polygon_xld (C1, [10.5,20.25,30.0], [5.5,15.75,25.0])",
            "gen_contour_polygon_xld (C2, [100.25,110.5], [200.75,210.125])",
            "concat_obj (C1, C2, Contours)",
        ),
    )
    xld_run = runtime_tools.run_hdevelop(
        ctx, str(xld_script), capture_iconic=["Contours"]
    )
    xld = runtime_tools.inspect_runtime(
        ctx,
        xld_run["run_id"],
        object_ref="Contours",
        metrics=["count", "length", "bbox", "contours"],
        detail="items",
        limit=10,
    )
    points = (xld.get("contours") or {}).get("items") or []
    objects = xld.get("objects") or []
    record(
        "T10-2 XLD 条数/长度/亚像素坐标/bbox 正确",
        xld.get("ok") is True
        and xld.get("count") == 2
        and len(points) == 5
        and all(isinstance(item["row"], float) for item in points)
        and abs((objects[0] if objects else {}).get("length", 0) - 27.58623440651072) < 1e-9
        and (objects[0] if objects else {}).get("bbox") == [10.5, 5.5, 30.0, 25.0],
        f"count={xld.get('count')} points={len(points)} lengths="
        f"{[round(entry.get('length', 0), 4) for entry in objects]}",
    )
    record(
        "T10-2 HTuple 摘要/分页正确",
        tuple_payload.get("object_type") == "tuple"
        and tuple_payload.get("length") == EXPECTED_COUNT
        and (tuple_payload.get("items") or {}).get("items") == run["variables"]["Area"]["items"][:3],
        f"length={tuple_payload.get('length')} items={(tuple_payload.get('items') or {}).get('items')}",
    )
    runtime_tools.release_runtime_objects(ctx, xld_run["run_id"])


def check_t10_3(ctx: runtime_tools.RuntimeToolContext, workdir: Path) -> None:
    script = _script(
        workdir,
        "e2e_m10_bulk.hdev",
        (
            "Big := [1:10000]",
            "gen_rectangle1 (Many, [0:999], 0, [10:1009], 10)",
        ),
    )
    run = runtime_tools.run_hdevelop(
        ctx,
        str(script),
        outputs=["Big"],
        limit=4,
        capture_iconic=["Many"],
        capture_control=["Big"],
    )
    run_id = run["run_id"]
    big = runtime_tools.inspect_runtime(ctx, run_id, object_ref="Big", limit=5)
    page = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="Many", metrics=["area"], detail="items", limit=3, offset=10
    )
    budgeted = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="Many",
        metrics=["area", "center", "circularity", "bbox"], detail="items",
        limit=1000, max_bytes=32768,
    )
    record(
        "T10-3 1 万元素 Tuple 只回摘要页（limit=5, truncated, next_offset=5）",
        big.get("length") == 10000
        and (big.get("items") or {}).get("returned") == 5
        and (big.get("items") or {}).get("truncated") is True
        and (big.get("items") or {}).get("next_offset") == 5,
        f"length={big.get('length')} returned={(big.get('items') or {}).get('returned')} "
        f"next={(big.get('items') or {}).get('next_offset')}",
    )
    record(
        "T10-3 1000 个 Region 按对象索引分页",
        page.get("count") == 1000
        and [entry["index"] for entry in page.get("objects") or []] == [11, 12, 13]
        and page.get("next_offset") == 13,
        f"count={page.get('count')} indices={[entry['index'] for entry in page.get('objects') or []]}",
    )
    budgeted_objects = budgeted.get("objects") or []
    record(
        "T10-3 字节上限生效且显式标注（max_bytes=32768）",
        budgeted.get("budget", {}).get("bytes_truncated") is True
        and 0 < len(budgeted_objects) < 1000
        and budgeted.get("budget", {}).get("max_bytes") == 32768,
        f"objects={len(budgeted_objects)} budget={budgeted.get('budget')}",
    )
    wire_bytes = len(runtime_tools.dumps_tool(budgeted).encode("utf-8"))
    record(
        "T10-3 线上 UTF-8 字节数（ensure_ascii=False + indent=2）不超 max_bytes",
        wire_bytes <= 32768 and wire_bytes == contract.payload_bytes(budgeted),
        f"wire={wire_bytes} payload_bytes={contract.payload_bytes(budgeted)} 预算=32768",
    )
    record(
        "T10-3 裁剪后分页元数据自洽（returned/truncated/next_offset）",
        budgeted.get("returned") == len(budgeted_objects)
        and budgeted.get("truncated") is True
        and budgeted.get("next_offset") == len(budgeted_objects),
        f"returned={budgeted.get('returned')} len={len(budgeted_objects)} "
        f"next={budgeted.get('next_offset')}",
    )
    # 按 next_offset 连续翻页必须覆盖全部 1000 个对象（T10-3 / T10-10 的静默丢对象回归）。
    seen_objects: list[int] = []
    cursor = 0
    for _ in range(100):
        page = runtime_tools.inspect_runtime(
            ctx, run_id, object_ref="Many",
            metrics=["area", "center", "circularity", "bbox"], detail="items",
            limit=200, offset=cursor, max_bytes=32768,
        )
        entries = page.get("objects") or []
        seen_objects.extend(entry["index"] for entry in entries)
        assert page.get("returned") == len(entries)
        assert len(runtime_tools.dumps_tool(page).encode("utf-8")) <= 32768
        next_cursor = page.get("next_offset")
        if next_cursor is None:
            break
        cursor = next_cursor
    record(
        "T10-3 按 next_offset 续页覆盖 1000/1000 个对象，无重复无丢失",
        sorted(seen_objects) == list(range(1, 1001)),
        f"collected={len(seen_objects)} unique={len(set(seen_objects))}",
    )
    runtime_tools.release_runtime_objects(ctx, run_id)


def check_t10_4(ctx: runtime_tools.RuntimeToolContext, workdir: Path, ctl: RuntimeController) -> None:
    script = _script(workdir, "e2e_m10_lifecycle.hdev", ("gen_rectangle1 (Box, 0, 0, 9, 9)",))
    first = runtime_tools.run_hdevelop(ctx, str(script), capture_iconic=["Box"])
    second = runtime_tools.run_hdevelop(ctx, str(script), capture_iconic=["Box"])
    cross = runtime_tools.inspect_runtime(
        ctx, first["run_id"], object_ref="run_other_0000:Box"
    )
    released = runtime_tools.release_runtime_objects(ctx, first["run_id"])
    after_release = runtime_tools.inspect_runtime(ctx, first["run_id"], object_ref="Box")
    record(
        "T10-4 跨 run 引用被拒（cross_run_reference）",
        cross.get("ok") is False and cross.get("error", {}).get("kind") == "cross_run_reference",
        f"kind={cross.get('error', {}).get('kind')}",
    )
    record(
        "T10-4 显式释放后引用 expired(released)",
        released.get("ok") is True
        and after_release.get("ok") is False
        and after_release.get("status") == "expired"
        and after_release.get("reason") == "released",
        f"status={after_release.get('status')} reason={after_release.get('reason')}",
    )

    # Worker 崩溃（外部强杀）→ 下一个 run 自动重启 → 旧引用 worker_restarted
    pid = ctl.ensure_worker().proc.pid
    ctl._kill()  # noqa: SLF001 - 端到端脚本需要模拟崩溃
    record(
        "T10-4 Worker 被杀后进程消失",
        not _pid_alive(pid),
        f"pid={pid} alive={_pid_alive(pid)}",
    )
    third = runtime_tools.run_hdevelop(ctx, str(script), capture_iconic=["Box"])
    restarted = runtime_tools.inspect_runtime(ctx, second["run_id"], object_ref="Box")
    record(
        "T10-4 Worker 重启后旧引用 expired(worker_restarted)，新 run 可用",
        third.get("ok") is True
        and restarted.get("ok") is False
        and restarted.get("reason") == "worker_restarted"
        and runtime_tools.inspect_runtime(
            ctx, third["run_id"], object_ref="Box"
        ).get("ok")
        is True,
        f"new_run_ok={third.get('ok')} old_reason={restarted.get('reason')}",
    )

    # 内存不随运行次数无限增长：连续 40 次执行 + 释放，比较 Worker 工作集。
    leaf = _leaf_worker_pid(ctl)
    before = _working_set_kb(leaf)
    for _ in range(40):
        run = runtime_tools.run_hdevelop(ctx, str(script), capture_iconic=["Box"])
        runtime_tools.release_runtime_objects(ctx, run["run_id"])
    after = _working_set_kb(_leaf_worker_pid(ctl))
    growth = after - before
    record(
        "T10-4 40 次运行 + 释放后 Worker 内存不无限增长",
        growth < 64 * 1024,
        f"leaf pid={leaf} working_set {before} KB → {after} KB（+{growth} KB）",
        growth_kb=growth,
    )


def _leaf_worker_pid(ctl: RuntimeController) -> int:
    """真实加载 HALCON 的是孙进程；shim 的内存恒定，必须看叶子进程。"""
    worker = ctl.ensure_worker()
    proc = subprocess.run(
        [
            "wmic",
            "process",
            "where",
            f"ParentProcessId={worker.proc.pid}",
            "get",
            "ProcessId",
            "/format:csv",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    children = [
        int(line.split(",")[-1])
        for line in proc.stdout.splitlines()
        if line.strip() and line.split(",")[-1].strip().isdigit()
    ]
    if not children:
        return worker.proc.pid
    pid = children[0]
    while True:
        grand = subprocess.run(
            [
                "wmic",
                "process",
                "where",
                f"ParentProcessId={pid}",
                "get",
                "ProcessId",
                "/format:csv",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        next_children = [
            int(line.split(",")[-1])
            for line in grand.stdout.splitlines()
            if line.strip() and line.split(",")[-1].strip().isdigit()
        ]
        if not next_children:
            return pid
        pid = next_children[0]


def _working_set_kb(pid: int) -> int:
    proc = subprocess.run(
        ["wmic", "process", "where", f"ProcessId={pid}", "get", "WorkingSetSize", "/format:csv"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    values = [
        int(line.split(",")[-1])
        for line in proc.stdout.splitlines()
        if line.strip() and line.split(",")[-1].strip().isdigit()
    ]
    return values[0] // 1024 if values else 0


def check_t10_5(ctx: runtime_tools.RuntimeToolContext, workdir: Path) -> None:
    import halcon as ha

    script = _script(
        workdir,
        "e2e_m10_types.hdev",
        (
            f"read_image (ByteImg, '{DEFAULT_IMAGE.as_posix()}')",
            "gen_image_const (Uint2Img, 'uint2', 8, 8)",
            "set_grayval (Uint2Img, [0,1,2,3], [0,1,2,3], [0, 1000, 32768, 65535])",
            "gen_image_const (RealImg, 'real', 8, 8)",
            "set_grayval (RealImg, [0,1,2,3], [0,1,2,3], [0.5, -3.25, 1.25, 7.75])",
        ),
    )
    run = runtime_tools.run_hdevelop(
        ctx, str(script), capture_iconic=["ByteImg", "Uint2Img", "RealImg"]
    )
    run_id = run["run_id"]
    reference = ha.read_image(str(DEFAULT_IMAGE))
    cases = {
        "ByteImg": (((10, 20), (100, 200), (299, 299)), list(ha.get_grayval(reference, [10, 100, 299], [20, 200, 299]))),
        "Uint2Img": (((0, 0), (1, 1), (2, 2), (3, 3)), [0, 1000, 32768, 65535]),
        "RealImg": (((0, 0), (1, 1), (2, 2), (3, 3)), [0.5, -3.25, 1.25, 7.75]),
    }
    for name, (coordinates, wanted) in cases.items():
        payload = runtime_tools.inspect_runtime(
            ctx,
            run_id,
            object_ref=name,
            metrics=["pixels"],
            detail="items",
            pixels=[list(pair) for pair in coordinates],
        )
        values = [entry.get("value") for entry in (payload.get("pixels") or {}).get("items") or []]
        record(
            f"T10-5 {name} 逐点取值与 HALCON 原始数值一致",
            payload.get("ok") is True and values == wanted,
            f"values={values}",
            expected=wanted,
        )
    out_of_range = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="ByteImg", metrics=["pixels"], detail="items", pixels=[[300, 0]]
    )
    entry = ((out_of_range.get("pixels") or {}).get("items") or [{}])[0]
    record(
        "T10-5 越界坐标给出结构化错误（pixel_out_of_range）",
        entry.get("error", {}).get("kind") == "pixel_out_of_range",
        f"error={entry.get('error')}",
    )
    runtime_tools.release_runtime_objects(ctx, run_id)


def check_t10_6(ctx: runtime_tools.RuntimeToolContext, run: dict) -> None:
    import halcon as ha

    payload = runtime_tools.inspect_runtime(
        ctx,
        run["run_id"],
        region_ref="SelectedRegions",
        image_ref="Image",
        metrics=["mean", "stddev", "variance", "min", "max", "range", "valid_pixel_count"],
        detail="items",
        limit=3,
    )
    image = ha.read_image(str(DEFAULT_IMAGE))
    rows_of_results: list[dict[str, Any]] = []
    all_ok = payload.get("ok") is True and payload.get("variance_definition") == contract.VARIANCE_NOTE
    for index, entry in enumerate(payload.get("items") or [], start=1):
        coordinates: list[tuple[int, int]] = []
        offset = 0
        while True:
            page = runtime_tools.inspect_runtime(
                ctx,
                run["run_id"],
                object_ref="SelectedRegions",
                metrics=["points"],
                detail="items",
                object_indices=[index],
                limit=contract.MAX_INSPECT_LIMIT,
                offset=offset,
            )
            points = page.get("points") or {}
            coordinates.extend((item["row"], item["column"]) for item in points.get("items") or [])
            if not points.get("truncated"):
                break
            offset = points.get("offset", 0) + points.get("returned", 0)
        values = ha.get_grayval(
            image, [row for row, _ in coordinates], [column for _, column in coordinates]
        )
        mean = sum(values) / len(values)
        variance = sum((value - mean) ** 2 for value in values) / len(values)
        checks = {
            "mean": abs(entry["metrics"]["mean"] - mean) < 1e-9,
            "stddev": abs(entry["metrics"]["stddev"] - math.sqrt(variance)) < 1e-9,
            "variance": abs(entry["metrics"]["variance"] - variance) < 1e-9,
            "min": entry["metrics"]["min"] == float(min(values)),
            "max": entry["metrics"]["max"] == float(max(values)),
            "range": entry["metrics"]["range"] == float(max(values) - min(values)),
            "count": entry["valid_pixel_count"] == len(values) == entry["sample_count"],
        }
        all_ok = all_ok and all(checks.values())
        rows_of_results.append(
            {
                "index": index,
                "checks": checks,
                "halcon_mean": entry["metrics"]["mean"],
                "python_mean": mean,
                "halcon_variance": entry["metrics"]["variance"],
                "python_variance": variance,
                "sample_count": entry["sample_count"],
            }
        )
    record(
        "T10-6 前 3 个 Region 的 mean/stddev/variance/min/max/range 与独立 Python 真值一致",
        all_ok,
        f"variance=总体方差（HALCON Deviation²）；容差 1e-9；共核对 {len(rows_of_results)} 个 Region",
        comparisons=rows_of_results,
        variance_definition=payload.get("variance_definition"),
    )


def _wire(payload: dict[str, Any]) -> int:
    return len(runtime_tools.dumps_tool(payload).encode("utf-8"))


def check_t10_11(ctx: runtime_tools.RuntimeToolContext, workdir: Path) -> None:
    """M10 r3：点集续页游标可达 + max_bytes 极小值边界。"""
    script = _script(
        workdir,
        "e2e_m10_points_cursor.hdev",
        (
            "gen_rectangle1 (BigPoints, 0, 0, 199, 199)",
            "gen_contour_polygon_xld (Curve, [0:399] * 0.5, [0:399] * 0.5)",
            "gen_rectangle1 (ManySmall, [0:99] / 10 * 30, [0:99] % 10 * 30, "
            "[0:99] / 10 * 30 + 10, [0:99] % 10 * 30 + 10)",
        ),
    )
    run = runtime_tools.run_hdevelop(
        ctx, str(script), capture_iconic=["BigPoints", "Curve", "ManySmall"]
    )
    run_id = run["run_id"]

    # --- points：按对象分页，点集用 point_offset 续页 ---
    seen: list[tuple[int, int]] = []
    cursor = 0
    pages = 0
    resumable = True
    for _ in range(2000):
        page = runtime_tools.inspect_runtime(
            ctx, run_id, object_ref="BigPoints", metrics=["points"], detail="items",
            limit=contract.MAX_INSPECT_LIMIT, point_offset=cursor, max_bytes=8192,
        )
        container = page.get("points") or {}
        items = container.get("items") or []
        seen.extend((entry["row"], entry["column"]) for entry in items)
        pages += 1
        assert _wire(page) <= 8192
        assert container.get("returned") == len(items)
        if not container.get("truncated"):
            break
        next_cursor = container.get("next_offset")
        assert next_cursor is not None and next_cursor > cursor, (next_cursor, cursor)
        resumable = resumable and container.get("resume") == contract.RESUME_POINT_OFFSET
        cursor = next_cursor
    record(
        "T10-11 points 按 point_offset 续页覆盖单对象 40000 点，无重复无丢失",
        len(seen) == 40000 and len(set(seen)) == 40000 and resumable,
        f"pages={pages} collected={len(seen)} unique={len(set(seen))} "
        f"每页 resume=point_offset={resumable}",
    )

    # --- points：多对象场景不得整批跳过对象 ---
    by_object: dict[int, int] = {}
    cursor = 0
    multi_pages = 0
    for _ in range(4000):
        page = runtime_tools.inspect_runtime(
            ctx, run_id, object_ref="ManySmall", metrics=["points"], detail="items",
            limit=contract.MAX_INSPECT_LIMIT, point_offset=cursor, max_bytes=8192,
        )
        container = page.get("points") or {}
        for item in container.get("items") or []:
            by_object[item["object_index"]] = by_object.get(item["object_index"], 0) + 1
        multi_pages += 1
        if not container.get("truncated"):
            break
        next_cursor = container.get("next_offset")
        assert next_cursor is not None and next_cursor > cursor
        cursor = next_cursor
    record(
        "T10-11 points 多对象续页覆盖 100/100 个对象（不静默跳过整批）",
        sorted(by_object) == list(range(1, 101))
        and all(count == 121 for count in by_object.values()),
        f"pages={multi_pages} objects={len(by_object)} "
        f"counts={sorted(set(by_object.values()))}",
    )

    # --- contours：同一机制覆盖 XLD 点集 ---
    collected: dict[int, list[tuple[float, float]]] = {}
    cursor = 0
    contour_pages = 0
    for _ in range(200):
        page = runtime_tools.inspect_runtime(
            ctx, run_id, object_ref="Curve", metrics=["contours"], detail="items",
            limit=contract.MAX_INSPECT_LIMIT, point_offset=cursor, max_bytes=8192,
        )
        container = page.get("contours") or {}
        for item in container.get("items") or []:
            collected.setdefault(item["object_index"], []).append(
                (item["row"], item["column"])
            )
        contour_pages += 1
        assert _wire(page) <= 8192
        if not container.get("truncated"):
            break
        next_cursor = container.get("next_offset")
        assert next_cursor is not None and next_cursor > cursor
        cursor = next_cursor
    expected = ((page.get("objects") or [{}])[0].get("point_count"),)
    record(
        "T10-11 contours 按 point_offset 续页覆盖全部 400 点",
        [len(rest) for rest in collected.values()] == [400],
        f"pages={contour_pages} per_object={[len(v) for v in collected.values()]} "
        f"point_count={expected[0]}",
    )

    # --- 误把点偏移传给顶层 offset：必须给出显式说明，而不是静默空页 ---
    misuse = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="BigPoints", metrics=["points"], detail="items",
        limit=contract.MAX_INSPECT_LIMIT, offset=100, max_bytes=8192,
    )
    record(
        "T10-11 把点偏移误传给顶层 offset 时给出 offset_note（不静默返回空）",
        misuse.get("ok") is True
        and "offset_note" in misuse
        and (misuse.get("points") or {}).get("items") in (None, []),
        f"offset_note={str(misuse.get('offset_note'))[:80]}",
    )

    # --- max_bytes 极小值：拒绝而不是返回越界伪成功 ---
    rejected = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="BigPoints", metrics=["points"], detail="items",
        limit=10, max_bytes=1,
    )
    boundary = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="BigPoints", metrics=["points"], detail="items",
        limit=10, max_bytes=contract.MIN_INSPECT_BYTES,
    )
    record(
        "T10-12 max_bytes 低于下界时显式拒绝（invalid_request），不发越界响应",
        rejected.get("ok") is False
        and rejected.get("error", {}).get("code") == "invalid_request"
        and _wire(rejected) <= 512,
        f"wire={_wire(rejected)} code={rejected.get('error', {}).get('code')} "
        f"min={contract.MIN_INSPECT_BYTES}",
    )
    record(
        "T10-12 max_bytes 等于下界时线上字节仍不超预算",
        boundary.get("ok") is True and _wire(boundary) <= contract.MIN_INSPECT_BYTES,
        f"wire={_wire(boundary)} budget={contract.MIN_INSPECT_BYTES} "
        f"oversized={(boundary.get('budget') or {}).get('oversized')}",
    )
    runtime_tools.release_runtime_objects(ctx, run_id)


def check_t10_7(ctx: runtime_tools.RuntimeToolContext, workdir: Path) -> None:
    script = _script(
        workdir,
        "e2e_m10_channels.hdev",
        (
            "gen_image_const (C1, 'byte', 4, 4)",
            "gen_image_const (C2, 'byte', 4, 4)",
            "gen_image_const (C3, 'byte', 4, 4)",
            "set_grayval (C1, [0,1],[0,1],[10,20])",
            "set_grayval (C2, [0,1],[0,1],[100,110])",
            "set_grayval (C3, [0,1],[0,1],[200,210])",
            "compose3 (C1, C2, C3, Rgb)",
            "gen_rectangle1 (Box, 0, 0, 3, 3)",
        ),
    )
    run = runtime_tools.run_hdevelop(ctx, str(script), capture_iconic=["Rgb", "Box"])
    run_id = run["run_id"]
    no_channel = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Box", image_ref="Rgb", metrics=["mean"]
    )
    all_channels = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Box", image_ref="Rgb", channel="all", metrics=["mean"]
    )
    means = {
        entry["channel"]: entry["metrics"]["mean"] for entry in all_channels.get("items") or []
    }
    bad = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Box", image_ref="Rgb", channel=9, metrics=["mean"]
    )
    missing_image = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="Box", metrics=["area"]
    )
    record(
        "T10-7 多通道必须显式指定 channel（否则 channel_required）",
        no_channel.get("ok") is False
        and no_channel.get("error", {}).get("kind") == "channel_required",
        f"kind={no_channel.get('error', {}).get('kind')}",
    )
    record(
        "T10-7 channel=all 逐通道结果正确且互不相同",
        means.get(1) == 1.875 and means.get(2) == 13.125 and means.get(3) == 25.625,
        f"means={means}",
    )
    record(
        "T10-7 非法通道明确报错（invalid_channel）",
        bad.get("ok") is False and bad.get("error", {}).get("kind") == "invalid_channel",
        f"kind={bad.get('error', {}).get('kind')}",
    )
    record(
        "T10-7 Region 检查不要求 image_ref（只有灰度统计要求）",
        missing_image.get("ok") is True and missing_image.get("object_type") == "region",
        f"ok={missing_image.get('ok')} type={missing_image.get('object_type')}",
    )
    runtime_tools.release_runtime_objects(ctx, run_id)


def check_t10_8(ctx: runtime_tools.RuntimeToolContext, workdir: Path) -> None:
    script = _script(
        workdir,
        "e2e_m10_domain.hdev",
        (
            f"read_image (Image, '{DEFAULT_IMAGE.as_posix()}')",
            "rectangle1_domain (Image, ImgDom, 20, 20, 79, 79)",
            "gen_rectangle1 (Box, 0, 0, 99, 99)",
            "gen_empty_region (Empty)",
        ),
    )
    run = runtime_tools.run_hdevelop(
        ctx, str(script), capture_iconic=["Image", "ImgDom", "Box", "Empty"]
    )
    run_id = run["run_id"]
    inter = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Box", image_ref="ImgDom",
        metrics=["mean", "valid_pixel_count"], limit=1,
    )
    region_only = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Box", image_ref="ImgDom",
        domain_policy="region_only", metrics=["valid_pixel_count"], limit=1,
    )
    empty = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Empty", image_ref="Image",
        metrics=["mean", "valid_pixel_count"],
    )
    inter_entry = (inter.get("items") or [{}])[0]
    region_only_entry = (region_only.get("items") or [{}])[0]
    empty_entry = (empty.get("items") or [{}])[0]
    record(
        "T10-8 domain_policy=intersection：sample_count 精确等于 Region∩Domain",
        inter_entry.get("region_area") == 10000
        and inter_entry.get("sample_count") == 3600
        and inter_entry.get("valid_pixel_count") == 3600,
        f"region_area={inter_entry.get('region_area')} sample={inter_entry.get('sample_count')}",
    )
    record(
        "T10-8 domain_policy=region_only：按 Region 本身统计并显式声明",
        region_only_entry.get("sample_count") == 10000
        and region_only_entry.get("domain_policy") == "region_only",
        f"sample={region_only_entry.get('sample_count')} policy={region_only_entry.get('domain_policy')}",
    )
    record(
        "T10-8 空 Region 降级为 null + 说明（不把 HALCON 的 0.0 当均值）",
        empty_entry.get("sample_count") == 0
        and empty_entry.get("metrics", {}).get("mean") is None
        and "没有有效像素" in (empty_entry.get("note") or ""),
        f"sample={empty_entry.get('sample_count')} mean={empty_entry.get('metrics', {}).get('mean')}",
    )
    runtime_tools.release_runtime_objects(ctx, run_id)


def check_t10_9(ctx: runtime_tools.RuntimeToolContext, workdir: Path) -> None:
    script = _script(
        workdir,
        "e2e_m10_depth.hdev",
        (
            "gen_image_const (U16, 'uint2', 4, 4)",
            "set_grayval (U16, [0,1,2,3], [0,1,2,3], [0, 1000, 32768, 65535])",
            "gen_image_const (RealImg, 'real', 4, 4)",
            "set_grayval (RealImg, [0,1,2,3], [0,1,2,3], [0.0, 0.5, 1.0, 2.0])",
            "gen_rectangle1 (Box, 0, 0, 3, 3)",
        ),
    )
    run = runtime_tools.run_hdevelop(ctx, str(script), capture_iconic=["U16", "RealImg", "Box"])
    run_id = run["run_id"]
    stats = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Box", image_ref="U16",
        metrics=["mean", "stddev", "variance", "min", "max", "histogram", "entropy"], limit=1,
    )
    entry = (stats.get("items") or [{}])[0]
    expected = [0, 1000, 32768, 65535] + [0] * 12
    mean = sum(expected) / 16
    variance = sum((value - mean) ** 2 for value in expected) / 16
    histogram = entry.get("metrics", {}).get("histogram") or {}
    entropy = entry.get("metrics", {}).get("entropy") or {}
    record(
        "T10-9 uint2 原始均值/方差/极值精确",
        abs(entry.get("metrics", {}).get("mean", -1) - mean) < 1e-9
        and abs(entry.get("metrics", {}).get("variance", -1) - variance) < 1e-6
        and entry.get("metrics", {}).get("min") == 0.0
        and entry.get("metrics", {}).get("max") == 65535.0,
        f"mean={entry.get('metrics', {}).get('mean')} variance={entry.get('metrics', {}).get('variance')} "
        f"min/max={entry.get('metrics', {}).get('min')}/{entry.get('metrics', {}).get('max')}",
    )
    record(
        "T10-9 非 byte 直方图标明 256 档量化",
        histogram.get("quantized") is True
        and histogram.get("bins") == 256
        and "量化" in (histogram.get("quantization_note") or ""),
        f"quantized={histogram.get('quantized')} bins={histogram.get('bins')}",
    )
    record(
        "T10-9 entropy_gray 对 uint2 明确说明不支持（#9001）",
        entropy.get("error", {}).get("error_code") == 9001
        and "uint2" in (entropy.get("error", {}).get("message") or ""),
        f"entropy_error={entropy.get('error', {}).get('error_code')}",
    )
    real_stats = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Box", image_ref="RealImg",
        metrics=["mean", "min", "max", "histogram"], limit=1,
    )
    real_entry = (real_stats.get("items") or [{}])[0]
    real_values = [0.0, 0.5, 1.0, 2.0] + [0.0] * 12
    record(
        "T10-9 real 类型统计精确（含负值/小数）并标注量化直方图",
        abs(real_entry.get("metrics", {}).get("mean", -1) - sum(real_values) / 16) < 1e-12
        and real_entry.get("metrics", {}).get("min") == 0.0
        and real_entry.get("metrics", {}).get("max") == 2.0
        and (real_entry.get("metrics", {}).get("histogram") or {}).get("quantized") is True,
        f"mean={real_entry.get('metrics', {}).get('mean')} "
        f"histo_quantized={(real_entry.get('metrics', {}).get('histogram') or {}).get('quantized')}",
    )
    runtime_tools.release_runtime_objects(ctx, run_id)


def check_t10_10(ctx: runtime_tools.RuntimeToolContext, workdir: Path) -> None:
    script = _script(
        workdir,
        "e2e_m10_batch.hdev",
        (
            f"read_image (Image, '{DEFAULT_IMAGE.as_posix()}')",
            "gen_rectangle1 (Many, [0:999] / 10, [0:999] % 10 * 20, "
            "[0:999] / 10 + 8, [0:999] % 10 * 20 + 18)",
        ),
    )
    run = runtime_tools.run_hdevelop(ctx, str(script), capture_iconic=["Image", "Many"])
    run_id = run["run_id"]
    started = time.perf_counter()
    page = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Many", image_ref="Image",
        metrics=["mean", "stddev", "variance", "min", "max", "range", "valid_pixel_count"],
        limit=1000, max_bytes=32768,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000
    page_items = page.get("items") or []
    record(
        "T10-10 1000 Region 单次请求受字节预算裁剪并标注",
        page.get("ok") is True
        and page.get("region_count") == 1000
        and page.get("budget", {}).get("bytes_truncated") is True
        and 0 < len(page_items) < 1000
        and len(runtime_tools.dumps_tool(page).encode("utf-8")) <= 32768,
        f"returned={len(page_items)} wire={len(runtime_tools.dumps_tool(page).encode('utf-8'))} "
        f"budget={page.get('budget')} 耗时={elapsed_ms:.1f}ms",
        elapsed_ms=round(elapsed_ms, 2),
    )
    record(
        "T10-10 裁剪后 returned/truncated/next_offset/object_indices 与实际 items 一致",
        page.get("returned") == len(page_items)
        and page.get("truncated") is True
        and page.get("next_offset") == len(page_items)
        and page.get("object_indices") == [entry["region_index"] for entry in page_items],
        f"returned={page.get('returned')} len={len(page_items)} "
        f"next={page.get('next_offset')} idx={len(page.get('object_indices') or [])}",
    )
    # 独立翻页场景：从 0 开始按 next_offset 连续取，必须覆盖 1000 个对象。
    collected: list[int] = []
    cursor = 0
    pages_used = 0
    for _ in range(200):
        chunk = runtime_tools.inspect_runtime(
            ctx, run_id, region_ref="Many", image_ref="Image", metrics=["mean"],
            limit=500, offset=cursor, max_bytes=32768,
        )
        entries = chunk.get("items") or []
        collected.extend(entry["region_index"] for entry in entries)
        pages_used += 1
        assert chunk.get("returned") == len(entries)
        assert chunk.get("object_indices") == [entry["region_index"] for entry in entries]
        assert len(runtime_tools.dumps_tool(chunk).encode("utf-8")) <= 32768
        next_cursor = chunk.get("next_offset")
        if next_cursor is None:
            assert chunk.get("truncated") is False
            break
        assert next_cursor > cursor
        cursor = next_cursor
    record(
        "T10-10 按 next_offset 连续翻页覆盖 1000/1000 个 Region（max_bytes=32768）",
        sorted(collected) == list(range(1, 1001)),
        f"pages={pages_used} collected={len(collected)} unique={len(set(collected))}",
    )
    cheap = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Many", image_ref="Image", metrics=["mean"], limit=2
    )
    expensive = runtime_tools.inspect_runtime(
        ctx, run_id, region_ref="Many", image_ref="Image",
        metrics=["mean", "histogram", "percentiles"], percentiles=[50.0, 95.0], limit=1,
    )
    expensive_metrics = (expensive.get("items") or [{}])[0].get("metrics", {})
    record(
        "T10-10 昂贵指标按需计算（不请求不算，请求才算）",
        "histogram" not in (cheap.get("items") or [{}])[0].get("metrics", {})
        and (expensive_metrics.get("histogram") or {}).get("bins") == 256
        and {"p50", "p95"} <= set(expensive_metrics.get("percentiles") or {}),
        f"percentiles={expensive_metrics.get('percentiles')}",
    )
    runtime_tools.release_runtime_objects(ctx, run_id)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M10 / M10.1 真实 HALCON 端到端验证")
    parser.add_argument("--workdir", type=Path, default=PROJECT_ROOT / "tmp" / "m10-e2e")
    parser.add_argument("--json", type=Path, default=None, help="写 JSON 证据")
    args = parser.parse_args(argv)
    _force_utf8_stdio()
    workdir = args.workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)

    try:
        python = find_worker_python(None)
    except Exception as exc:
        skip("T10-0 Runtime 解释器", str(exc))
        _write(args.json, workdir)
        return 0
    record("T10-0 Runtime 解释器", True, f"已找到装了绑定的解释器: {python}")

    script_sha_before = _sha(DEFAULT_SCRIPT)
    image_sha_before = _sha(DEFAULT_IMAGE)

    config = RuntimeWorkerConfig(
        python=python,
        home=workdir / "home",
        runs_dir=workdir / "runs",
        work_dir=workdir / "work",
    )
    ctl = RuntimeController(config)
    ctx = runtime_tools.RuntimeToolContext(controller=ctl, runs_dir=config.resolved_runs_dir())
    try:
        check_d2(workdir)

        coin = runtime_tools.run_hdevelop(
            ctx,
            str(DEFAULT_SCRIPT),
            outputs=["CoinCount", "Area", "Row", "Column"],
            limit=32,
            mode="items",
            capture_iconic=["Image", "SelectedRegions", "ConnectedRegions"],
            capture_control=["CoinCount", "Area", "Row", "Column"],
        )
        if not record(
            "T10-0 基线执行（detect_coins，16 枚）",
            coin.get("ok") is True
            and coin.get("variables", {}).get("CoinCount", {}).get("items") == [EXPECTED_COUNT],
            f"status={coin.get('status')} CoinCount={coin.get('variables', {}).get('CoinCount', {}).get('items')}",
        ):
            _write(args.json, workdir)
            return 1

        check_d1(ctl, ctx, workdir)
        check_t10_1(ctx, coin)
        check_t10_2(ctx, coin, workdir)
        check_t10_3(ctx, workdir)
        check_t10_4(ctx, workdir, ctl)
        # T10-4 会杀掉 Worker，之后的用例单独重新执行基线
        coin = runtime_tools.run_hdevelop(
            ctx,
            str(DEFAULT_SCRIPT),
            outputs=["CoinCount", "Area", "Row", "Column"],
            limit=32,
            mode="items",
            capture_iconic=["Image", "SelectedRegions"],
            capture_control=["Area", "Row", "Column"],
        )
        check_t10_5(ctx, workdir)
        check_t10_6(ctx, coin)
        check_t10_7(ctx, workdir)
        check_t10_8(ctx, workdir)
        check_t10_9(ctx, workdir)
        check_t10_10(ctx, workdir)
        check_t10_11(ctx, workdir)
    finally:
        ctl.close()

    record(
        "源文件只读（.hdev / .png 哈希未变）",
        _sha(DEFAULT_SCRIPT) == script_sha_before and _sha(DEFAULT_IMAGE) == image_sha_before,
        f"script={script_sha_before[:12]} image={image_sha_before[:12]}",
    )
    record(
        "Worker 进程清理（close 后无残留）",
        not _worker_processes(),
        f"残留 Worker 进程数={len(_worker_processes())}",
    )

    _write(args.json, workdir)
    failed = [item for item in _results if item["status"] == "FAIL"]
    print()
    print(
        f"PASS {sum(1 for item in _results if item['status'] == 'PASS')} / "
        f"FAIL {len(failed)} / SKIP {sum(1 for item in _results if item['status'] == 'SKIP')}"
    )
    return 1 if failed else 0


def _write(path: Path | None, workdir: Path) -> None:
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "workdir": str(workdir),
        "results": _results,
        "summary": {
            status: sum(1 for item in _results if item["status"] == status)
            for status in ("PASS", "FAIL", "SKIP")
        },
    }
    target = path or (workdir / "e2e-m10.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[info] 证据已写入 {target}")


if __name__ == "__main__":
    raise SystemExit(main())
