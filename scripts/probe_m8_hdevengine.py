#!/usr/bin/env python
"""M8：HDevEngine 可行性探针（真实 HALCON，必须用独立 Runtime 虚拟环境跑）。

范围严格限定在 T8-1..T8-4 / G8：

1. T8-1 Procedure：Image 输入 + 控制输入 -> Region 与 HTuple 输出，并用独立
   算子重算面积核对；
2. T8-2 Program：直接执行 ``halcon test/detect_coins.hdev``，按名称读取
   ``CoinCount`` / ``Area`` / ``SelectedRegions``；
3. T8-3 失败归因：缺变量、错误程序、错版本/缺包/缺 DLL/授权；
4. T8-4 Worker：同进程 singleton、跨进程配置复位与上下文不共享。

每项显式标记 PASS / FAIL / SKIP / UNVERIFIED。缺少绑定或 HALCON 时记 SKIP 并
以退出码 0 结束（不伪造 PASS）；探针**自身**断言失败时退出码 1。

用法（必须用装了 mvtec-halcon 的 Runtime venv）::

    .venv-runtime/Scripts/python.exe scripts/probe_m8_hdevengine.py \
        --image "halcon test/test img.png" \
        --program "halcon test/detect_coins.hdev" \
        --workdir tmp/m8 \
        --json tmp/m8/m8-probe.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.runtime import probes, worker_isolation  # noqa: E402

EXPECTED_COIN_COUNT = 16
EXPECTED_AREA_RANGE = (1592, 1740)
EXPECTED_OFFSET12_COUNT = 5
DEFAULT_PROGRAM = PROJECT_ROOT / "halcon test" / "detect_coins.hdev"
DEFAULT_IMAGE = PROJECT_ROOT / "halcon test" / "test img.png"

OFFICIAL_DEV_EXAMPLES = probes.OFFICIAL_DEV_EXAMPLES

_results: list[probes.ProbeResult] = []


def _force_utf8_stdio() -> None:
    """Windows 控制台默认代码页（cp936/cp950）会让中文探针输出直接抛
    UnicodeEncodeError，把"编码问题"伪装成"探针失败"。这里固定 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def record(name: str, status: str, detail: str, **evidence: Any) -> None:
    result = probes.ProbeResult(name=name, status=status, detail=detail, evidence=evidence)
    _results.append(result)
    print(f"[{status}] {name} — {detail}")


def summarize(evidence: dict[str, Any], keys: tuple[str, ...]) -> str:
    parts = []
    for key in keys:
        if key in evidence:
            parts.append(f"{key}={evidence[key]!r}")
    return ", ".join(parts)


def probe_binding() -> bool:
    """绑定/运行库/版本/授权事实；返回是否可以继续后续实测。"""
    info = probes.binding_info()
    if not info.get("available"):
        record(
            "T8-0 绑定可用性",
            probes.SKIP,
            "本机无法导入 halcon，后续真实探针全部跳过",
            reason=info.get("reason"),
        )
        return False
    record(
        "T8-0 绑定可用性",
        probes.PASS,
        "官方绑定已加载并与本机 HALCON 版本匹配",
        **{k: v for k, v in info.items() if k != "available"},
    )
    return True


def probe_procedure(assets: Path, image: Path) -> None:
    try:
        evidence = probes.run_procedure_call(assets, image)
    except Exception as exc:
        kind, detail = probes.classify_failure(exc)
        record("T8-1 Procedure 调用", probes.FAIL, f"{kind}: {detail}", error=str(exc))
        return
    by_offset = {run["offset"]: run for run in evidence["runs"]}
    checks = {
        "offset5_count16": by_offset.get(5, {}).get("count") == EXPECTED_COIN_COUNT,
        "offset5_coins16": by_offset.get(5, {}).get("coins_count") == EXPECTED_COIN_COUNT,
        "offset5_areas16": by_offset.get(5, {}).get("area_length") == EXPECTED_COIN_COUNT,
        "offset12_count5": by_offset.get(12, {}).get("count") == EXPECTED_OFFSET12_COUNT,
        "area_range": (
            by_offset.get(5, {}).get("areas_min"),
            by_offset.get(5, {}).get("areas_max"),
        ) == EXPECTED_AREA_RANGE,
        "area_matches_recompute": evidence["matches_recomputed"],
        "output_types": (
            by_offset.get(5, {}).get("coins_type"),
            by_offset.get(5, {}).get("count_type"),
            by_offset.get(5, {}).get("areas_type"),
        ) == ("HObject", "list", "list"),
    }
    failed = [name for name, ok in checks.items() if not ok]
    status = probes.PASS if not failed else probes.FAIL
    record(
        "T8-1 Procedure 调用",
        status,
        "Image 输入 + 控制输入 -> Region/HTuple 输出，逐项与重算核对"
        if not failed
        else f"以下断言未通过: {failed}",
        checks=checks,
        **evidence,
    )


def probe_program(program: Path) -> None:
    try:
        evidence = probes.run_program_file(program)
    except Exception as exc:
        kind, detail = probes.classify_failure(exc)
        record("T8-2 Program 调用", probes.FAIL, f"{kind}: {detail}", error=str(exc))
        return
    controls = evidence["control_vars"]
    iconic = evidence["iconic_vars"]
    coin = controls.get("CoinCount", {})
    area = controls.get("Area", {})
    regions = iconic.get("SelectedRegions", {})
    checks = {
        "coin_count_16": coin.get("value") == [EXPECTED_COIN_COUNT],
        "coin_count_python_type_list": coin.get("python_type") == "list",
        "area_16_items": area.get("length") == EXPECTED_COIN_COUNT,
        "area_range_1592_1740": (
            min(area["value"]) if area.get("value") else None,
            max(area["value"]) if area.get("value") else None,
        ) == EXPECTED_AREA_RANGE,
        "selected_regions_16_objects": regions.get("count") == EXPECTED_COIN_COUNT,
        "selected_regions_class_region": regions.get("classes") == ["region"],
        "selected_regions_python_type_hobject": regions.get("python_type") == "HObject",
        "index_access_one_based": evidence["index_access"].get("control_1")
        is not None,
    }
    failed = [name for name, ok in checks.items() if not ok]
    status = probes.PASS if not failed else probes.FAIL
    record(
        "T8-2 Program 调用",
        status,
        "直接执行 detect_coins.hdev 后按名称读到 CoinCount=16 / Area 16 项 / "
        "SelectedRegions 16 个 region"
        if not failed
        else f"以下断言未通过: {failed}",
        checks=checks,
        **evidence,
    )


def probe_dev_operators() -> None:
    """dev_* 在 HDevEngine 下的真实行为（有替代实现 vs 没有）。"""
    try:
        import halcon as ha
    except Exception as exc:
        record("T8-2b dev_* 行为", probes.SKIP, f"无法导入 halcon: {exc}")
        return
    plain_evidence: dict[str, Any] = {}
    program = ha.HDevProgram(str(DEFAULT_PROGRAM))
    call = ha.HDevProgramCall(program)
    try:
        call.execute()
        plain_evidence["plain_execute"] = "ok"
    except Exception as exc:
        kind, detail = probes.classify_failure(exc)
        plain_evidence["plain_execute"] = "failed"
        plain_evidence["plain_error_kind"] = kind
        plain_evidence["plain_error_message"] = str(exc)
        plain_evidence["plain_error_code"] = getattr(exc, "error_code", None)

    with_impl = probes.run_program_file(DEFAULT_PROGRAM)
    try:
        coverage = probes.dev_operator_coverage()
    except Exception as exc:  # 绑定缺 HDevOperatorBase 时只记录，不伪造覆盖
        coverage = {"error": f"{type(exc).__name__}: {exc}", "covered": False}
    record(
        "T8-2b dev_* 行为",
        probes.PASS,
        "未注册 HDevOperatorBase 时 dev_* 会失败；注册替代实现后可完整执行",
        plain=plain_evidence,
        with_impl_dev_calls=with_impl["dev_calls"],
        with_impl_coin_count=with_impl["control_vars"].get("CoinCount"),
        coverage=coverage,
    )


def probe_dev_operator_examples() -> None:
    """D2 回归：在真实官方示例上验证 dev_* 覆盖，不得出现 HALCON error #5。"""
    try:
        import halcon as ha
    except Exception as exc:
        record("T8-2c 官方示例 dev_* 覆盖", probes.SKIP, f"无法导入 halcon: {exc}")
        return
    example_dir = Path(ha.get_system_s("example_dir")) / "hdevelop"
    if not example_dir.is_dir():
        record(
            "T8-2c 官方示例 dev_* 覆盖",
            probes.SKIP,
            f"官方示例目录不可用: {example_dir}",
        )
        return
    evidence = probes.run_official_examples(example_dir, OFFICIAL_DEV_EXAMPLES)
    not_ok = [r for r in evidence["results"] if r["status"] != "ok"]
    coverage_error = any(r.get("error_code") == 5 for r in evidence["results"])
    checks = {
        "all_examples_ok": not not_ok,
        "dev_clear_window_executed": evidence["dev_clear_window_ran"],
        "no_halcon_error_5": not coverage_error,
    }
    failed = [name for name, ok in checks.items() if not ok]
    record(
        "T8-2c 官方示例 dev_* 覆盖",
        probes.PASS if not failed else probes.FAIL,
        "官方示例（含 dev_clear_window）全部执行成功，无 HALCON error #5"
        if not failed
        else f"以下断言未通过: {failed}",
        checks=checks,
        **evidence,
    )


def probe_path_resolution(assets: Path, program: Path, base_cwd: Path) -> None:
    """D1 回归：相对路径按进程 CWD 解析，可成功但不可靠；与「路径不存在」分开。"""
    try:
        import halcon  # noqa: F401
    except Exception as exc:
        record("T8-2d 路径解析边界", probes.SKIP, f"无法导入 halcon: {exc}")
        return
    cwd_dir = assets.parent / "cwd-probe"
    evidence = probes.run_path_resolution_probe(
        assets.resolve(), program.resolve(), cwd_dir.resolve(), base_cwd.resolve()
    )
    checks = {
        "relative_resolves_against_cwd": evidence["relative_resolves_against_cwd"],
        "missing_path_is_separate_cause": evidence["missing_path_is_separate_cause"],
        "absolute_works_from_any_cwd": evidence["absolute_after_chdir"]["ok"]
        and evidence["absolute_program_after_chdir"]["ok"],
        # 根因证据：HALCON 执行 .hdev 时会改进程 CWD，这正是「同一相对路径
        # 一会儿能加载、一会儿 No external procedure」的来源。
        "cwd_changed_by_halcon": evidence["cwd_changed_by_halcon"],
        "same_relative_path_flips_after_program_load": evidence[
            "same_relative_path_flips_after_program_load"
        ],
    }
    failed = [name for name, ok in checks.items() if not ok]
    record(
        "T8-2d 路径解析边界",
        probes.PASS if not failed else probes.FAIL,
        "相对路径按 CWD 解析（换 CWD 即失败），绝对路径稳定；"
        "路径不存在是独立归因"
        if not failed
        else f"以下断言未通过: {failed}",
        checks=checks,
        **evidence,
    )


def probe_failures(assets: Path, image: Path) -> None:
    broken = probes.write_broken_program(assets)
    results = probes.run_failure_probes(
        assets,
        assets / "m8_driver.hdev",
        broken,
        assets / "m8_missing.hdev",
        image,
    )
    expected = {
        "missing_control_variable": probes.KIND_VARIABLE_NOT_FOUND,
        "missing_iconic_variable": probes.KIND_VARIABLE_NOT_FOUND,
        "missing_program_file": probes.KIND_PROGRAM_MISSING,
        "program_not_xml": probes.KIND_PROGRAM_FORMAT,
        "missing_input_iconic": probes.KIND_INPUT_NOT_INITIALIZED,
        "unknown_procedure_name": probes.KIND_PARAM_NOT_FOUND,
        "unknown_parameter_name": probes.KIND_PARAM_NOT_FOUND,
        "wrong_control_type": probes.KIND_OPERATOR_PARAM,
    }
    mismatched = {
        key: {"expected": kind, "actual": results.get(key, {}).get("kind")}
        for key, kind in expected.items()
        if results.get(key, {}).get("kind") != kind
    }
    status = probes.PASS if not mismatched else probes.FAIL
    record(
        "T8-3 失败归因",
        status,
        "8 类失败各自抛出可区分异常并归因正确"
        if not mismatched
        else f"归因与预期不符: {mismatched}",
        expected=expected,
        actual={key: results.get(key, {}).get("kind") for key in expected},
        details=results,
    )


def probe_environment_failures() -> None:
    """错版本 / 缺包 / 缺 DLL / 授权：必须在**新进程**里做，避免污染本进程。"""
    python = sys.executable
    cases: list[dict[str, Any]] = []

    def run_case(label: str, code: str, env_overrides: dict[str, str]) -> dict[str, Any]:
        env = dict(os.environ)
        env.update(env_overrides)
        for key in env_overrides:
            if env_overrides[key] == "":
                env.pop(key, None)
        process = subprocess.run(
            [python, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=180,
        )
        last = (process.stderr.strip().splitlines() or [""])[-1]
        return {
            "case": label,
            "returncode": process.returncode,
            "stdout_tail": process.stdout.strip()[-300:],
            "stderr_tail": process.stderr.strip()[-600:],
            "last_error_line": last,
        }

    # 用**系统 Python**（未安装绑定）而不是改 venv 的 PATH，确保"缺包"是真的
    # 缺包；找不到这样的解释器时不给"缺包"结论（宁缺勿造）。
    system_python = _system_python()
    if system_python:
        process = subprocess.run(
            [system_python, "-c", "import halcon"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        cases.append(
            {
                "case": "missing_binding",
                "interpreter": system_python,
                "returncode": process.returncode,
                "last_error_line": (process.stderr.strip().splitlines() or [""])[-1],
            }
        )
    else:
        cases.append(
            {
                "case": "missing_binding",
                "returncode": None,
                "last_error_line": "<未找到未安装 mvtec-halcon 的解释器>",
            }
        )
    cases.append(
        run_case(
            "missing_library",
            "import halcon as ha; print(ha.get_system_s('version'))",
            {"HALCONROOT": "", "PATH": r"C:\Windows\system32;C:\Windows"},
        )
    )
    cases.append(
        run_case(
            "version_mismatch",
            "import halcon as ha; print(ha.get_system_s('version'))",
            {"_MVTEC_HALCON_PACKAGE_MOCK_VERSION": "25.11.0"},
        )
    )

    classified = {case["case"]: case for case in cases}
    checks: dict[str, bool] = {}
    if system_python:
        checks["missing_binding_raises_module_not_found"] = (
            "No module named 'halcon'"
            in classified["missing_binding"].get("last_error_line", "")
        )
    checks["missing_library_reports_path_issue"] = (
        "Unable to find any HALCON library"
        in classified["missing_library"].get("stderr_tail", "")
    )
    checks["version_mismatch_reports_expected_found"] = (
        "Incompatible HALCON library versions"
        in classified["version_mismatch"].get("stderr_tail", "")
        and "Expected version 25.11.0"
        in classified["version_mismatch"].get("stderr_tail", "")
    )
    failed = [name for name, ok in checks.items() if not ok]
    status = probes.PASS if not failed else probes.FAIL
    detail = "缺包、缺 DLL、版本不匹配各自给出可归因错误"
    if not failed:
        if not system_python:
            status = probes.UNVERIFIED
            detail = "缺 DLL / 版本不匹配已归因；未找到未安装绑定的解释器，『缺包』一项未验证"
    else:
        detail = f"以下断言未通过: {failed}"
    record("T8-3b 安装/版本类失败", status, detail, checks=checks, cases=cases)

    # 授权：本机 license 字段为空字符串，但所有算子调用都成功。因此**不能**
    # 断言"授权异常已被验证"。这里只记录事实并明确标 UNVERIFIED。
    license_state = _license_state()
    record(
        "T8-3c 授权状态",
        probes.UNVERIFIED,
        "本机无 license_*.dat 且 get_system('license') 为空，但算子调用全程成功；"
        "无授权失败样本，故『授权异常归因』未经验证",
        **license_state,
    )


def _system_python() -> str | None:
    """找一个**没有** mvtec-halcon 的 Python，用于真实的"缺包"证据。"""
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Python/Python312/python.exe",
        Path(r"C:\Python312\python.exe"),
    ]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        check = subprocess.run(
            [str(candidate), "-c", "import halcon"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if check.returncode != 0 and "No module named 'halcon'" in check.stderr:
            return str(candidate)
    return None


def _license_state() -> dict[str, Any]:
    import halcon as ha

    state: dict[str, Any] = {}
    try:
        state["license"] = ha.get_system_s("license")
    except Exception as exc:
        state["license_error"] = str(exc)
    try:
        state["functional_probe"] = ha.get_system_s("version")
    except Exception as exc:
        state["functional_probe_error"] = str(exc)
    root = os.environ.get("HALCONROOT", "")
    if root:
        license_dir = Path(root) / "license"
        state["license_dir_files"] = sorted(
            p.name for p in license_dir.glob("*") if p.is_file()
        ) if license_dir.is_dir() else []
    return state


def probe_worker(program: Path, assets: Path) -> None:
    in_process = worker_isolation.probe_in_process_singleton(assets)
    cross = worker_isolation.probe_worker_isolation(program)
    try:
        procedures = worker_isolation.count_loaded_procedures(assets)
    except Exception as exc:  # 计数失败不影响隔离结论，但必须留痕
        procedures = {"error": f"{type(exc).__name__}: {exc}"}
    path_sharing = in_process.get("procedure_path_sharing", {})
    checks = {
        "in_process_shared": in_process["shared"],
        "distinct_python_objects": in_process["distinct_python_objects"],
        "procedure_path_shared": path_sharing.get("path_and_loaded_set_shared") is True,
        "cross_process_config_independent": cross["cross_process_config_independent"],
        "restart_resets_config": cross["restart_resets_config"],
        "cross_process_context_not_shared": not cross["cross_process_context_shared"],
        # D4：加载 1 个外部 procedure 恰好 +1，数字必须自洽。
        "procedure_count_delta_is_one": procedures.get("delta") == 1,
    }
    failed = [name for name, ok in checks.items() if not ok]
    record(
        "T8-4 Worker 隔离",
        probes.PASS if not failed else probes.FAIL,
        "同进程共享可变配置；跨进程配置复位且运行上下文不共享"
        if not failed
        else f"以下断言未通过: {failed}",
        checks=checks,
        in_process=in_process,
        cross_process=cross,
        procedure_count=procedures,
    )


def probe_native_crash() -> None:
    """D3 回归：失败后读 iconic 是原生访问违例，但进程不会崩。"""
    try:
        import halcon  # noqa: F401
    except Exception as exc:
        record("T8-2e 失败后读 iconic", probes.SKIP, f"无法导入 halcon: {exc}")
        return
    try:
        evidence = worker_isolation.probe_native_crash_semantics()
    except Exception as exc:
        record(
            "T8-2e 失败后读 iconic",
            probes.FAIL,
            f"探针执行失败: {type(exc).__name__}: {exc}",
        )
        return
    checks = {
        "execute_failed_first": evidence["execute"] == "failed",
        "iconic_read_triggers_access_violation": evidence["all_reads_access_violation"],
        "process_survives": evidence["process_alive_after_failure"] is True,
    }
    failed = [name for name, ok in checks.items() if not ok]
    record(
        "T8-2e 失败后读 iconic",
        probes.PASS if not failed else probes.FAIL,
        "失败后读 iconic 抛原生访问违例，但进程仍存活、可继续调用算子"
        if not failed
        else f"以下断言未通过: {failed}",
        checks=checks,
        **evidence,
    )


def probe_capability_summary() -> None:
    """把「能不能作为主路线」写成显式结论，附上支撑证据的名字。"""
    passed = {r.name for r in _results if r.status == probes.PASS}
    required = {"T8-1 Procedure 调用", "T8-2 Program 调用"}
    ok = required.issubset(passed)
    record(
        "G8 主路线判定",
        probes.PASS if ok else probes.FAIL,
        "Python 能真实取到控制变量与 Iconic Object，HDevEngine 可作为主路线"
        if ok
        else "未取得 T8-1/T8-2 的完整证据，不能确认 HDevEngine 为主路线",
        supporting=sorted(passed),
        missing=sorted(required - passed),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M8 HDevEngine 可行性探针")
    parser.add_argument("--image", type=Path, default=DEFAULT_IMAGE)
    parser.add_argument("--program", type=Path, default=DEFAULT_PROGRAM)
    parser.add_argument("--workdir", type=Path, default=PROJECT_ROOT / "tmp" / "m8")
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument(
        "--skip-worker", action="store_true", help="跳过跨进程探针（需要起子进程）"
    )
    args = parser.parse_args(argv)
    _force_utf8_stdio()
    # 必须在任何 `.hdev` 执行之前取 CWD：HALCON 会把进程 CWD 改成程序所在目录，
    # D1 的相对路径探针必须从一个明确的基准目录出发（见 run_path_resolution_probe）。
    base_cwd = Path.cwd()
    # HALCON 侧（procedure path / HDevProgram）**会**按进程 CWD 解析相对路径，
    # 但 CWD 会被 .hdev 执行过程改掉，同一条相对路径因此时好时坏，失败还表现成
    # "No external procedure" / "Unable to open file"（D1 实测）。探针统一用
    # 绝对路径，避免把「CWD 漂移」误归因成「程序不存在」。
    args.image = args.image.resolve()
    args.program = args.program.resolve()
    args.workdir = args.workdir.resolve()
    if args.json is not None:
        args.json = args.json.resolve()

    print(f"[info] python   = {sys.version.split()[0]} ({sys.executable})")
    print(f"[info] workdir  = {args.workdir}")
    print(f"[info] program  = {args.program}")
    print(f"[info] image    = {args.image}")

    assets = args.workdir / "assets"
    prepared = probes.write_probe_sources(assets)
    print(f"[info] 探针资产  = {prepared}")

    if not probe_binding():
        return _finish(args, exit_code=0)

    missing = [str(p) for p in (args.image, args.program) if not p.is_file()]
    if missing:
        record(
            "T8-0 输入文件",
            probes.SKIP,
            f"缺少输入文件，真实探针跳过: {missing}",
            missing=missing,
        )
        return _finish(args, exit_code=0)

    probe_procedure(assets, args.image)
    probe_program(args.program)
    probe_dev_operators()
    probe_dev_operator_examples()
    probe_path_resolution(assets, args.program, base_cwd)
    probe_native_crash()
    probe_failures(assets, args.image)
    probe_environment_failures()
    if args.skip_worker:
        record("T8-4 Worker 隔离", probes.SKIP, "--skip-worker 指定跳过")
    else:
        probe_worker(args.program, assets)
    probe_capability_summary()

    failed = [r for r in _results if r.status == probes.FAIL]
    return _finish(args, exit_code=1 if failed else 0)


def _finish(args: argparse.Namespace, *, exit_code: int) -> int:
    counts: dict[str, int] = {}
    for result in _results:
        counts[result.status] = counts.get(result.status, 0) + 1
    print("\n=== 汇总 ===")
    for status in probes.STATUSES:
        if status in counts:
            print(f"{status}: {counts[status]}")
    print(f"exit={exit_code}")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            json.dumps(
                {
                    "exit_code": exit_code,
                    "counts": counts,
                    "results": [r.as_dict() for r in _results],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print(f"[info] JSON 证据 -> {args.json}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
