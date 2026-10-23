"""Worker 子进程：由 :mod:`halcon_mcp.runtime.worker_isolation` 启动。

独立脚本而不是 ``python -c``，这样 Worker 里运行的是与产品一致的入口形态，
也让跨进程证据可被人工复现（命令见报告的「可复现命令」一节）。

角色：

- ``set``：把引擎属性改掉，再执行一次 detect_coins（证明改配置的同时也能跑程序）；
- ``observe``：只读属性，并新建一个 ProgramCall 看能否拿到上一个 Worker 的变量。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.runtime.probes import (  # noqa: E402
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


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in {"set", "observe"}:
        print("usage: worker_probe.py set|observe", file=sys.stderr)
        return 2
    return _run_set() if argv[1] == "set" else _run_observe()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
