#!/usr/bin/env python
"""M9 / N1：验证 ``dev_close_window`` 真关窗口，而不是只记录。

M8 验收 N1 的实测结论是：HALCON 窗口只有真正 ``close_window`` 才释放帧缓冲；
只要 recorder 还持有 ``_window`` 引用，``HHandle.__del__`` 兜底也救不回来
（800×800 每窗约 5 MB）。M9 的 Worker 因此改成「真关 + 置空」。

本探针把三条臂各自放在**独立子进程**里跑（同进程连续测会被上一组残留污染，
M8 验收已踩过）：

- ``keep``：只记录、保留引用（M8 探针形态）→ 内存随窗口数线性增长；
- ``close``：M9 的 ``SilentDevOperators``（真关）→ 内存应持平；
- ``handle``：真关后再访问句柄 → 必须报 ``#2454 HALCON handle was already cleared``。

用法::

    .venv-runtime/Scripts/python.exe scripts/probe_m9_n1_window.py \
        --windows 50 --size 800 --json tmp/m9-n1/n1.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

ARM_SCRIPT = r"""
import ctypes, json, sys
from ctypes import wintypes
from pathlib import Path

PROJECT_ROOT = Path(sys.argv[1])
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "src"))
arm = sys.argv[2]
count = int(sys.argv[3])
size = int(sys.argv[4])

import halcon


class _PMC(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def working_set_kb() -> int:
    info = _PMC()
    info.cb = ctypes.sizeof(_PMC)
    fn = ctypes.windll.kernel32.K32GetProcessMemoryInfo
    fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
    fn(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(info), info.cb)
    return int(info.WorkingSetSize // 1024)


payload = {"arm": arm, "windows": count, "size": size}
if arm == "keep":
    opened = []
    halcon.open_window(0, 0, 64, 64, 0, "invisible", "")  # 预热，避免首个窗口的固定开销
    base = working_set_kb()
    for _ in range(count):
        opened.append(halcon.open_window(0, 0, size, size, 0, "invisible", ""))
    payload["delta_kb"] = working_set_kb() - base
    payload["retained"] = len(opened)
else:
    from halcon_mcp.runtime.worker import SilentDevOperators

    recorder = SilentDevOperators()
    recorder.dev_open_window([0], [0], [64], [64], ["black"])  # 预热
    recorder.dev_close_window()
    base = working_set_kb()
    for _ in range(count):
        recorder.dev_open_window([0], [0], [size], [size], ["black"])
        recorder.dev_close_window()
    payload["delta_kb"] = working_set_kb() - base
    payload["closed_windows"] = recorder._closed_windows
    payload["window_after_close"] = recorder._window
    if arm == "handle":
        handle = recorder.dev_open_window([0], [0], [size], [size], ["black"])
        recorder.dev_close_window()
        try:
            halcon.get_window_extents(handle)
            payload["handle_after_close"] = "still_accessible"
        except Exception as exc:
            payload["handle_after_close"] = f"{type(exc).__name__}: {str(exc)[:90]}"
print("N1_ARM_JSON:" + json.dumps(payload, ensure_ascii=False))
"""


def run_arm(python: Path, arm: str, windows: int, size: int) -> dict[str, Any]:
    proc = subprocess.run(
        [str(python), "-c", ARM_SCRIPT, str(PROJECT_ROOT), arm, str(windows), str(size)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=300,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("N1_ARM_JSON:"):
            return json.loads(line[len("N1_ARM_JSON:") :])
    return {
        "arm": arm,
        "error": "no output",
        "returncode": proc.returncode,
        "stderr": proc.stderr.strip()[-800:],
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="M9 N1：dev_close_window 真关验证")
    parser.add_argument("--windows", type=int, default=50)
    parser.add_argument("--size", type=int, default=800)
    parser.add_argument("--python", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)

    python = args.python or PROJECT_ROOT / ".venv-runtime" / "Scripts" / "python.exe"
    if not python.is_file():
        print(f"[SKIP] 缺少 Runtime 解释器: {python}（不伪造 PASS）")
        return 0

    arms = {arm: run_arm(python, arm, args.windows, args.size) for arm in ("keep", "close", "handle")}
    keep = arms["keep"]
    close = arms["close"]
    handle = arms["handle"]

    ok_keep = keep.get("delta_kb", 0) > 0
    ok_close = close.get("delta_kb") is not None and close["delta_kb"] < max(
        1024, args.windows * 2
    )
    ok_handle = "already cleared" in str(handle.get("handle_after_close", ""))

    print(f"[{'PASS' if ok_keep else 'FAIL'}] keep  手臂（只记录）: delta={keep.get('delta_kb')} KB")
    print(f"[{'PASS' if ok_close else 'FAIL'}] close 手臂（真关）  : delta={close.get('delta_kb')} KB "
          f"closed={close.get('closed_windows')}")
    print(f"[{'PASS' if ok_handle else 'FAIL'}] handle 手臂          : {handle.get('handle_after_close')}")

    payload = {
        "windows": args.windows,
        "size": args.size,
        "arms": arms,
        "verdict": {
            "keep_arm_leaks": ok_keep,
            "close_arm_stable": ok_close,
            "closed_handle_is_invalid": ok_handle,
        },
    }
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    all_ok = ok_keep and ok_close and ok_handle
    print(f"\n[summary] N1 {'PASS' if all_ok else 'FAIL'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
