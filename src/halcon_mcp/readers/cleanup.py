"""源码写入操作的局部临时产物回收及次要错误诊断。"""

from __future__ import annotations

import errno
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from halcon_mcp.security.paths import UnsafePathError, validate_child_path

_ARTIFACTS = ".source-artifacts.json"


def source_workspace(path: Path) -> Path | None:
    """普通文件目录约定：授权明文及其验证副本共享一个可回收目录。"""
    for parent in path.parents:
        if (parent.name.startswith(".hdevelop-protected-")
                and path.relative_to(parent).parts[0] in ("plain", "edited", "reopened")):
            return parent
    return None


def _artifact_manifest(workspace: Path, candidate: Path | None = None) -> tuple[Path, dict[str, Any]]:
    manifest = validate_child_path((workspace,), workspace / _ARTIFACTS, require_file=False)
    with manifest.open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("源码产物清单超过限额")
    data = json.loads(raw)
    if (not isinstance(data, dict) or not isinstance(data.get("candidate"), str)
            or not isinstance(data.get("files"), list)
            or not all(isinstance(name, str) for name in data["files"])
            or (candidate is not None and data["candidate"] != candidate.relative_to(workspace).as_posix())):
        raise ValueError("源码产物清单与候选不匹配")
    for name in [data["candidate"], *data["files"]]:
        relative = Path(name)
        if relative.is_absolute() or not relative.parts or relative.parts[0] not in ("plain", "checks"):
            raise ValueError("源码产物清单路径无效")
        validate_child_path((workspace,), workspace / relative, require_file=False)
    return manifest, data


def record_source_artifacts(workspace: Path, paths: list[Path], *, candidate: Path | None = None) -> None:
    """按根候选登记具体产物；派生编辑验证继续追加到同一份普通文件清单。"""
    if candidate is not None:
        manifest = validate_child_path((workspace,), workspace / _ARTIFACTS, require_file=False)
        data = {"candidate": candidate.relative_to(workspace).as_posix(), "files": []}
    else:
        try:
            manifest, data = _artifact_manifest(workspace)
        except FileNotFoundError:
            return
    names = set(data["files"])
    for path in paths:
        validate_child_path((workspace,), path)
        relative = path.relative_to(workspace)
        if relative.parts[0] not in ("plain", "checks"):
            raise ValueError("仅登记明文和验证产物")
        names.add(relative.as_posix())
    data["files"] = sorted(names)
    with manifest.open("x" if candidate is not None else "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def candidate_cleanup_paths(candidate: Path, result: dict[str, Any]) -> list[tuple[Path, str]]:
    """候选本身有显式清理授权；祖先中只回收清单逐项登记的文件。"""
    paths = [(candidate, "file")]
    workspace = source_workspace(candidate)
    if workspace is None:
        return paths
    try:
        manifest, data = _artifact_manifest(workspace, candidate)
    except FileNotFoundError:
        return paths
    except (OSError, ValueError, UnsafePathError):
        result["cleanup"] = {"status": "failed", "failures": [{
            "path": str(workspace / _ARTIFACTS), "error": {"type": "artifact_manifest_invalid"}}]}
        return paths
    files = {workspace / name for name in data["files"]}
    paths.extend((path, "file") for path in sorted(files - {candidate}))
    paths.append((manifest, "manifest"))
    directories = {parent for path in files | {candidate} for parent in path.parents
                   if parent == workspace or parent.is_relative_to(workspace)}
    paths.extend((path, "empty_dir") for path in sorted(directories, key=lambda item: len(item.parts), reverse=True))
    return paths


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
                elif kind in ("file", "manifest"):
                    if kind == "manifest" and (failures or result.get("cleanup")):
                        break
                    path.unlink()
                else:
                    path.rmdir()
                break
            except FileNotFoundError:
                break
            except OSError as exc:
                if kind == "empty_dir" and exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
                    break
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
