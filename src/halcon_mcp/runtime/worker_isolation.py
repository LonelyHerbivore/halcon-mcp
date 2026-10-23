"""M8 / T8-4：证明 HDevEngine 配置是**进程级** singleton，Worker 之间不共享状态。

两条结论必须分开取证：

1. **同进程**：多个 ``HDevEngine`` 实例共享同一份可变配置（官方文档称
   mutable singleton）。这决定了多会话不能靠"多建一个 engine 对象"隔离。
2. **跨进程**：进程退出后配置回到默认值；另一个 Worker 既看不到前一个进程的
   配置，也看不到它的程序变量与 HObject。

本模块只描述事实，不实现 Worker 池；真正的进程/超时/清理属于 M9。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from halcon_mcp.runtime.probes import require_binding

# 探针改动的两个属性都是官方文档列出的引擎属性，读回值可直接比较。
PROBE_ATTRIBUTES = ("ignore_invalid_lines", "debug_port")
DEFAULT_ATTRIBUTES = {"ignore_invalid_lines": 0, "debug_port": 57786}
PROBE_IGNORE = "true"
PROBE_PORT = 60000


def probe_in_process_singleton(procedure_dir: Path | None = None) -> dict[str, Any]:
    """同进程内多个 ``HDevEngine`` 对象是否共享可变状态。

    除了两个官方文档属性，还验证 procedure 搜索路径与已加载 procedure 的可见性：
    它们决定"能不能靠多建 engine 对象隔离不同会话"，是多 Worker 设计的前提。
    """
    ha = require_binding()
    from halcon_mcp.runtime.probes import COIN_PROCEDURE_NAME

    first = ha.HDevEngine()
    second = ha.HDevEngine()
    before = {name: first.get_attribute(name) for name in PROBE_ATTRIBUTES}
    first.set_attribute("ignore_invalid_lines", PROBE_IGNORE)
    shared_ignore = second.get_attribute("ignore_invalid_lines")
    second.set_attribute("debug_port", PROBE_PORT)
    shared_port = first.get_attribute("debug_port")

    path_evidence: dict[str, Any] = {}
    if procedure_dir is not None:
        # 证据链：先清空进程级已加载集合 -> 只给 first 设路径 -> 用静态
        # load_external 加载 -> 两个对象都看得到 -> 从 first 卸载后两个都看不到。
        # 若这里只是"各自的对象状态"，second 不可能跟着 first 一起可见/消失。
        try:
            first.unload_all_procedures()
            before_any_load = {
                "first": COIN_PROCEDURE_NAME in first.get_loaded_procedure_names(),
                "second": COIN_PROCEDURE_NAME in second.get_loaded_procedure_names(),
            }
            first.set_procedure_path(str(procedure_dir))
            ha.HDevProcedure.load_external(COIN_PROCEDURE_NAME)
            after_load = {
                "first": COIN_PROCEDURE_NAME in first.get_loaded_procedure_names(),
                "second": COIN_PROCEDURE_NAME in second.get_loaded_procedure_names(),
            }
            first.unload_all_procedures()
            after_unload = {
                "first": COIN_PROCEDURE_NAME in first.get_loaded_procedure_names(),
                "second": COIN_PROCEDURE_NAME in second.get_loaded_procedure_names(),
            }
            path_evidence = {
                "procedure_dir": str(procedure_dir),
                "loaded_before_any_load": before_any_load,
                "loaded_after_load_via_first_path": after_load,
                "loaded_after_unload_via_first": after_unload,
                "path_and_loaded_set_shared": (
                    not any(before_any_load.values())
                    and after_load["first"]
                    and after_load["second"]
                    and not any(after_unload.values())
                ),
            }
        except Exception as exc:
            path_evidence = {
                "procedure_dir": str(procedure_dir),
                "error": f"{type(exc).__name__}: {exc}",
            }

    # 复位，避免影响后续探针
    first.set_attribute("ignore_invalid_lines", "false")
    second.set_attribute("debug_port", DEFAULT_ATTRIBUTES["debug_port"])
    after_reset = {name: first.get_attribute(name) for name in PROBE_ATTRIBUTES}
    return {
        "distinct_python_objects": first is not second,
        "before": before,
        "second_sees_ignore_from_first": shared_ignore,
        "first_sees_port_from_second": shared_port,
        "after_reset": after_reset,
        "shared": shared_ignore == 1 and shared_port == PROBE_PORT,
        "procedure_path_sharing": path_evidence,
    }


def _worker_python() -> str:
    """Worker 子进程用的解释器：与当前进程同一个（即装了绑定的 Runtime venv）。"""
    return sys.executable


def run_worker(role: str, *extra: str, timeout: float = 180.0) -> dict[str, Any]:
    """在**新进程**里运行一个 Worker 角色，返回它 JSON 输出的证据。

    角色：

    - ``set``：改配置并执行一次 detect_coins，然后退出；
    - ``observe``：只读配置，并检查自己新建的 ProgramCall 里有没有变量；
    - ``count``：在干净进程里数默认已加载的外部 procedure 个数（再加载 1 个后
      复测一次），用来给 M8 报告里的数字提供可复现证据（见 D4）。
    """
    script = Path(__file__).resolve().parent / "worker_probe.py"
    process = subprocess.run(
        [_worker_python(), str(script), role, *extra],
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )
    payload: dict[str, Any] = {
        "role": role,
        "returncode": process.returncode,
        "stdout": process.stdout.strip(),
        "stderr_tail": process.stderr.strip()[-800:],
    }
    marker = "M8_WORKER_JSON:"
    for line in process.stdout.splitlines():
        if line.startswith(marker):
            payload["data"] = json.loads(line[len(marker) :])
            break
    return payload


def probe_native_crash_semantics(*, timeout: float = 180.0) -> dict[str, Any]:
    """D3：失败后读 iconic 触发原生访问违例，但**进程不崩**。

    用独立进程取证：只有"下一次算子调用仍成功"才能证明进程活着。
    """
    payload = run_worker("post_failure", timeout=timeout)
    data = payload.get("data", {})
    reads = data.get("iconic_reads") or []
    return {
        "returncode": payload.get("returncode"),
        "pid": data.get("pid"),
        "execute": data.get("execute"),
        "execute_error_code": data.get("execute_error_code"),
        "iconic_reads": reads,
        "all_reads_access_violation": bool(reads)
        and all(read.get("is_access_violation") for read in reads),
        "control_after_failure": data.get("control_after_failure"),
        "process_alive_after_failure": "alive_threshold_count" in data,
        "alive_image_size": data.get("alive_image_size"),
        "alive_threshold_count": data.get("alive_threshold_count"),
    }


def count_loaded_procedures(procedure_dir: Path, *, timeout: float = 180.0) -> dict[str, Any]:
    """D4：在**新进程**里数默认已加载的外部 procedure 个数。

    必须在干净进程里数——同进程跑过 ``load_external`` 之后数字会变。
    """
    payload = run_worker("count", str(procedure_dir), timeout=timeout)
    data = payload.get("data", {})
    before = data.get("loaded_before")
    after = data.get("loaded_after_load_external")
    return {
        "pid": data.get("pid"),
        "returncode": payload.get("returncode"),
        "loaded_before": before,
        "loaded_after_load_external": after,
        "delta": (after - before) if isinstance(before, int) and isinstance(after, int) else None,
        "sample": data.get("sample"),
    }


def probe_worker_isolation(program_path: Path, *, timeout: float = 180.0) -> dict[str, Any]:
    """跨 Worker / 重启的完整证据链。"""
    setter = run_worker("set", timeout=timeout)
    observer = run_worker("observe", timeout=timeout)
    restarted = run_worker("observe", timeout=timeout)

    setter_attrs = setter.get("data", {}).get("attributes_after_set", {})
    observer_attrs = observer.get("data", {}).get("attributes_observed", {})
    restarted_attrs = restarted.get("data", {}).get("attributes_observed", {})
    fresh_call = observer.get("data", {}).get("fresh_program_call", {})
    setter_count = setter.get("data", {}).get("coin_count")
    default_match = all(
        observer_attrs.get(name) == value for name, value in DEFAULT_ATTRIBUTES.items()
    )
    restart_match = all(
        restarted_attrs.get(name) == value for name, value in DEFAULT_ATTRIBUTES.items()
    )
    # 跨进程"不共享运行上下文"的判据：新进程里同名变量既不是空 tuple、
    # 也不等于 setter 的结果，才说明两边各有一份独立上下文。
    context_shared = bool(fresh_call.get("matches_setter")) or fresh_call.get("value") == (
        setter_count
    )
    return {
        "program": str(program_path),
        "setter": {k: v for k, v in setter.items() if k != "data"},
        "setter_attributes_after_set": setter_attrs,
        "setter_coin_count": setter_count,
        "observer": {k: v for k, v in observer.items() if k != "data"},
        "observer_attributes_observed": observer_attrs,
        "observer_fresh_program_call": fresh_call,
        "restarted_attributes_observed": restarted_attrs,
        "cross_process_config_independent": default_match,
        "restart_resets_config": restart_match,
        "cross_process_context_shared": context_shared,
    }
