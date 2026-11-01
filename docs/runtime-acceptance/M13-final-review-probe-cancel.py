"""探针：observe 阶段（统计/预览）是否响应 cancel_event 与 timeout 预算。

不依赖真实 HALCON：用可控的假 controller 让 inspect/view 各自耗时，
断言「取消置位后 observe 阶段是否会被中断」。

判别力要求：如果实现正确，取消置位后 observe 应尽快返回（或被中断）；
如果实现忽略 cancel_event，则 observe 会跑满全部项的耗时。
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from halcon_mcp.runtime import tools as runtime_tools  # noqa: E402
from halcon_mcp.runtime.contract import RunRequest  # noqa: E402
from halcon_mcp.runtime.observe import ObserveRequest  # noqa: E402

INSPECT_DELAY = 1.0
CALLS: list[str] = []


class FakeController:
    """每次 inspect/view 都耗时 INSPECT_DELAY，模拟大对象统计。"""

    def __init__(self) -> None:
        self.cancelled_seen = False

    def run(self, request: RunRequest, *, cancel_event=None):
        return {
            "ok": True, "status": "ok", "run_id": "run_fake", "duration_ms": 1.0,
            "object_refs": {"worker_epoch": "epoch_fake"}, "variables": {},
        }

    def inspect(self, request, *, cancel_event=None):
        CALLS.append("inspect")
        if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
            self.cancelled_seen = True
        time.sleep(INSPECT_DELAY)
        return {"ok": True, "count": 1, "objects": [{"area": 1}]}

    def view(self, action, payload, *, timeout_seconds=60.0, cancel_event=None):
        CALLS.append(f"view:{action}")
        time.sleep(INSPECT_DELAY)
        return {"ok": True, "view_id": "view_fake", "display": {"path": "x.png"}}


class Signal:
    def __init__(self) -> None:
        self._e = threading.Event()

    def is_set(self) -> bool:
        return self._e.is_set()

    def set(self) -> None:
        self._e.set()


def main() -> int:
    ctl = FakeController()
    ctx = runtime_tools.RuntimeToolContext(controller=ctl, runs_dir=Path("."))
    signal = Signal()

    def fire() -> None:
        time.sleep(0.2)
        signal.set()

    threading.Thread(target=fire, daemon=True).start()
    started = time.perf_counter()
    payload = runtime_tools.run_hdevelop(
        ctx, "fake.hdev",
        observe={"image": "Image", "regions": "R", "metrics": ["count"],
                 "region_stats": ["mean"], "preview": True},
        cancel_event=signal,
    )
    elapsed = time.perf_counter() - started
    obs = payload.get("observation") or {}
    print(f"items 调用序列: {CALLS}")
    print(f"总耗时: {elapsed:.2f}s（每项 {INSPECT_DELAY}s，共 {len(CALLS)} 项）")
    print(f"inspect 内看到 cancel_event 已置位: {ctl.cancelled_seen}")
    print(f"observation.status: {obs.get('status')}  succeeded={obs.get('succeeded')}")

    # 计划共有 4 项（regions / region_stats / view:open / view:capture）。
    # 取消在 0.2s 置位：正确实现应在第一项跑完后停止后续项。
    planned = 4
    interrupted = len(CALLS) < planned and elapsed < INSPECT_DELAY * planned * 0.8
    print(
        f"\n判定：取消置位后 observe 阶段"
        f"{'被中断（后续项未执行）' if interrupted else '仍跑完全部项（未响应取消）'}"
        f" — 实际执行 {len(CALLS)}/{planned} 项"
    )
    return 0 if interrupted else 2


if __name__ == "__main__":
    raise SystemExit(main())
