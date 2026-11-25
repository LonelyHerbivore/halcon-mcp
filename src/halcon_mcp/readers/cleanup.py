"""源码写入操作的局部临时产物回收及次要错误诊断。"""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any


def source_workspace(path: Path) -> Path | None:
    """普通文件目录约定：授权明文及其验证副本共享一个可回收目录。"""
    for parent in path.parents:
        if (parent.name.startswith(".hdevelop-protected-")
                and path.relative_to(parent).parts[0] in ("plain", "edited", "reopened")):
            return parent
    return None


def cleanup_source_paths(
    paths: list[tuple[Path, str]], result: dict[str, Any], *, committed: bool,
) -> None:
    """仅清理调用方登记的所有物；清理故障保留主要结果或正在传播的异常。"""
    failures: list[dict[str, Any]] = []
    for path, kind in paths:
        for attempt in range(3):
            try:
                if kind == "tree":
                    shutil.rmtree(path)
                elif kind == "file":
                    path.unlink()
                else:
                    path.rmdir()
                break
            except FileNotFoundError:
                break
            except OSError as exc:
                # Windows 共享/锁冲突可能随句柄释放恢复；访问拒绝等错误直接披露。
                if getattr(exc, "winerror", None) in (32, 33) and attempt < 2:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                failures.append({
                    "path": str(path), "attempts": attempt + 1,
                    "error": {"type": type(exc).__name__, "message": str(exc),
                              "errno": exc.errno, "winerror": getattr(exc, "winerror", None),
                              "filename": str(exc.filename) if exc.filename else None},
                })
                break
    if failures:
        diagnostic = {"status": "failed", "failures": failures}
        result["cleanup"] = diagnostic
        result["committed"] = committed
        active = sys.exception()
        if active is not None:
            active.add_note("cleanup: " + json.dumps(diagnostic, ensure_ascii=False))
