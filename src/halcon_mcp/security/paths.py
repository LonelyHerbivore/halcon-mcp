"""读取官方资源时的路径约束。

用户永远不能直接传文件路径：工具只接受内部索引 ID，路径由知识库给出。
即便如此，索引里的路径仍可能被本机篡改（用户换盘、junction 替换），因此每次
按需读取前都要重新验证：

1. 目标必须是 ``root`` 的后代（按路径组件比较，而不是字符串前缀，
   避免 ``C:\\a`` 匹配到 ``C:\\ab``）；
2. 目标本身与整条祖先（从 ``root`` 到目标）不得是重解析点；
3. 目标必须是普通文件。

第 2 条用的是与 M0 探针一致的 ``os.lstat`` 属性位判断：悬空 junction 的
``exists()`` / ``is_symlink()`` 都为 False，只有属性位可靠。
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable
from pathlib import Path


class UnsafePathError(Exception):
    """路径超出允许范围或存在重解析点。"""


def is_reparse_point(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT) or stat.S_ISLNK(st.st_mode)


def _within(root: Path, target: Path) -> bool:
    """target 是否为 root 的后代（按规范化后的路径组件判断）。"""
    try:
        target.relative_to(root)
    except ValueError:
        return False
    return True


def validate_child_path(
    roots: Path | Iterable[Path] | None, target: Path, *, require_file: bool = True
) -> Path:
    """确认 ``target`` 位于某个允许根之内且路径链上没有重解析点。

    允许根可以不止一个：HALCON 安装根与 HALCONEXAMPLES 示例根在官方安装里
    通常就是两个不同目录。**在哪个根下就按哪个根检查祖先链**，而不是取公共
    前缀——公共前缀可能是不相关的上级目录（例如整个盘符）。
    """
    if roots is None:
        raise UnsafePathError("未配置官方资源根目录，无法读取文件")
    candidates = [roots] if isinstance(roots, Path) else list(roots)
    if not candidates:
        raise UnsafePathError("未配置官方资源根目录，无法读取文件")

    try:
        target_abs = Path(os.path.abspath(target))
    except OSError as exc:
        raise UnsafePathError(f"路径无法规范化: {exc}") from exc

    root_abs: Path | None = None
    for candidate in candidates:
        candidate_abs = Path(os.path.abspath(candidate))
        if _within(candidate_abs, target_abs):
            root_abs = candidate_abs
            break
    if root_abs is None:
        raise UnsafePathError(f"拒绝读取官方资源根目录之外的路径: {target_abs}")

    if is_reparse_point(target_abs):
        raise UnsafePathError(f"拒绝读取重解析点: {target_abs}")

    # 从 root 到目标逐级检查（含 root 自身）：任何一级是 junction 都可能把
    # 读取重定向到别处。
    if is_reparse_point(root_abs):
        raise UnsafePathError(f"官方资源根目录本身是重解析点: {root_abs}")
    current = root_abs
    for part in target_abs.relative_to(root_abs).parts:
        current = current / part
        if is_reparse_point(current):
            raise UnsafePathError(f"路径链上存在重解析点: {current}")

    if require_file and not target_abs.is_file():
        raise UnsafePathError(f"文件不存在或不是普通文件: {target_abs}")
    if not require_file:
        if ".." in target.parts:
            raise UnsafePathError("创建路径含父目录穿越")
        for current in (target_abs, *target_abs.parents):
            if is_reparse_point(current):
                raise UnsafePathError(f"创建路径祖先包含重解析点: {current}")
        if target_abs.exists() and not target_abs.is_file():
            raise UnsafePathError(f"目标已占用且非普通文件: {target_abs}")
    return target_abs
