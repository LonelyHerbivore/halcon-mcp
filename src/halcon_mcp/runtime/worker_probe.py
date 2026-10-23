"""Worker 子进程：由 :mod:`halcon_mcp.runtime.worker_isolation` 启动。

独立脚本而不是 ``python -c``，这样 Worker 里运行的是与产品一致的入口形态，
也让跨进程证据可被人工复现（命令见报告的「可复现命令」一节）。

角色：

- ``set``：把引擎属性改掉，再执行一次 detect_coins（证明改配置的同时也能跑程序）；
- ``observe``：只读属性，并新建一个 ProgramCall 看能否拿到上一个 Worker 的变量；
- ``count``：数默认已加载的外部 procedure 个数，再加载 1 个复测（D4 证据）；
- ``post_failure``：execute 失败后分别读 iconic / 控制变量，并验证进程仍然存活
  （D3 证据：访问违例抛 ``OSError``，但不会杀死进程）。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.runtime.probes import (  # noqa: E402
    COIN_PROCEDURE_NAME,
    RecordingDevOperators,
    make_dev_operator_impl,
    require_binding,
)

MARKER = "M8_WORKER_JSON:"
DEFAULT_ATTRIBUTES = ("ignore_invalid_lines", "debug_port")
PROBE_PORT = 60000
PROBE_IGNORE = "true"


def _emit(payload: dict[str, object]) -> None:
    print(MARKER + json.dumps(payload, ensure_ascii=False))


def _detect_coins() -> Path:
    return PROJECT_ROOT / "halcon test" / "detect_coins.hdev"


def _run_set() -> int:
    ha = require_binding()
    engine = ha.HDevEngine()
    engine.set_attribute("ignore_invalid_lines", PROBE_IGNORE)
    engine.set_attribute("debug_port", PROBE_PORT)
    engine.set_hdev_operator_impl(make_dev_operator_impl(RecordingDevOperators()))
    call = ha.HDevProgramCall(ha.HDevProgram(str(_detect_coins())))
    call.execute()
    _emit(
        {
            "pid": os.getpid(),
            "role": "set",
            "attributes_after_set": {n: engine.get_attribute(n) for n in DEFAULT_ATTRIBUTES},
            "coin_count": call.get_control_var_by_name("CoinCount"),
        }
    )
    return 0


def _run_observe() -> int:
    ha = require_binding()
    engine = ha.HDevEngine()
    observed = {name: engine.get_attribute(name) for name in DEFAULT_ATTRIBUTES}
    # 上一个 Worker 执行的程序变量不会出现在这个进程新建的 ProgramCall 里。
    # 实测语义：程序里**声明过**的变量按名可读，但从未执行过，因此值是空 tuple
    # （``[]``），而不是 setter 进程里的 ``[16]``。任何"跨进程共享"都会表现为
    # 这里直接读到 [16]。
    fresh = ha.HDevProgramCall(ha.HDevProgram(str(_detect_coins())))
    try:
        value = fresh.get_control_var_by_name("CoinCount")
        fresh_result: dict[str, object] = {
            "value": value,
            "empty": value == [],
            "matches_setter": value == [16],
        }
    except Exception as exc:  # 另一种可能的实现：变量尚未创建，按名读取直接报错
        fresh_result = {
            "raised": type(exc).__name__,
            "message": str(exc),
            "matches_setter": False,
        }
    _emit(
        {
            "pid": os.getpid(),
            "role": "observe",
            "attributes_observed": observed,
            "fresh_program_call": fresh_result,
        }
    )
    return 0


def _run_count(procedure_dir: str | None) -> int:
    """D4：干净进程里默认加载了多少个外部 procedure。"""
    ha = require_binding()
    engine = ha.HDevEngine()
    before = len(engine.get_loaded_procedure_names())
    after = before
    sample: list[str] = []
    if procedure_dir:
        engine.set_procedure_path(procedure_dir)
        # procedure 名 = 文件名 stem（M7 实测规则），不是目录名。
        ha.HDevProcedure.load_external(COIN_PROCEDURE_NAME)
        names = engine.get_loaded_procedure_names()
        after = len(names)
        sample = sorted(names)[:3]
    _emit(
        {
            "pid": os.getpid(),
            "role": "count",
            "loaded_before": before,
            "loaded_after_load_external": after,
            "sample": sample,
        }
    )
    return 0


def _run_post_failure() -> int:
    """D3：失败后读 iconic 会原生访问违例，但进程不会崩。

    故意**不注册** dev_* 实现，让 ``execute()`` 在执行中途失败（#1201），与 D3
    要纠正的表述场景一致；随后在同一个进程里验证它仍能继续调用算子——崩溃与否
    只能靠"下一个调用是否成功"来证明，且必须在独立子进程里做。
    """
    ha = require_binding()
    program_path = _detect_coins()
    call = ha.HDevProgramCall(ha.HDevProgram(str(program_path)))
    result: dict[str, object] = {}
    try:
        call.execute()
        result["execute"] = "ok"
    except Exception as exc:
        result["execute"] = "failed"
        result["execute_error_code"] = getattr(exc, "error_code", None)
        result["execute_error_type"] = type(exc).__name__
    iconic_errors: list[dict[str, object]] = []
    for _ in range(2):
        try:
            call.get_iconic_var_by_name("Image")
            iconic_errors.append({"raised": None})
        except Exception as exc:
            iconic_errors.append(
                {
                    "raised": type(exc).__name__,
                    "message": str(exc)[:120],
                    "is_access_violation": "access violation" in str(exc),
                }
            )
    result["iconic_reads"] = iconic_errors
    try:
        result["control_after_failure"] = call.get_control_var_by_name("CoinCount")
    except Exception as exc:
        result["control_after_failure"] = {"raised": type(exc).__name__, "message": str(exc)[:120]}
    # 进程存活证据：失败之后继续调用真实算子。
    try:
        image = ha.read_image(str(PROJECT_ROOT / "halcon test" / "test img.png"))
        result["alive_image_size"] = list(ha.get_image_size_s(image))
        result["alive_threshold_count"] = ha.count_obj(ha.threshold(image, 128, 255))
        result["alive_new_engine_port"] = ha.HDevEngine().get_attribute("debug_port")
    except Exception as exc:
        result["alive_error"] = f"{type(exc).__name__}: {exc}"
    _emit({"pid": os.getpid(), "role": "post_failure", **result})
    return 0


def main(argv: list[str]) -> int:
    if len(argv) not in {2, 3} or argv[1] not in {
        "set",
        "observe",
        "count",
        "post_failure",
    }:
        print(
            "usage: worker_probe.py set|observe|count [procedure_dir]|post_failure",
            file=sys.stderr,
        )
        return 2
    if argv[1] == "count":
        return _run_count(argv[2] if len(argv) == 3 else None)
    if len(argv) != 2:
        print("usage: worker_probe.py set|observe|post_failure", file=sys.stderr)
        return 2
    if argv[1] == "post_failure":
        return _run_post_failure()
    return _run_set() if argv[1] == "set" else _run_observe()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
