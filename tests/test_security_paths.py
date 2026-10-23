"""按需读取的路径约束：越界、重解析点、非文件一律拒绝。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from halcon_mcp.security.paths import (
    UnsafePathError,
    is_reparse_point,
    validate_child_path,
)


def _file(root: Path, name: str = "x.txt") -> Path:
    path = root / name
    path.write_text("data", encoding="utf-8")
    return path


def test_accepts_file_inside_root(workdir: Path) -> None:
    root = workdir / "halcon"
    root.mkdir()
    target = _file(root)
    assert validate_child_path(root, target) == target.resolve()


def test_accepts_file_inside_second_root(workdir: Path) -> None:
    root_a = workdir / "halcon"
    root_b = workdir / "examples"
    root_a.mkdir()
    root_b.mkdir()
    target = _file(root_b)
    assert validate_child_path([root_a, root_b], target) == target.resolve()


def test_rejects_path_outside_root(workdir: Path) -> None:
    root = workdir / "halcon"
    root.mkdir()
    outside = _file(workdir, "outside.txt")
    with pytest.raises(UnsafePathError, match="之外"):
        validate_child_path(root, outside)


def test_rejects_sibling_with_shared_prefix(workdir: Path) -> None:
    """字符串前缀陷阱：`/halcon` 不能匹配 `/halcon-evil`。"""
    root = workdir / "halcon"
    root.mkdir()
    evil = workdir / "halcon-evil"
    evil.mkdir()
    target = _file(evil)
    with pytest.raises(UnsafePathError):
        validate_child_path(root, target)


def test_rejects_path_traversal(workdir: Path) -> None:
    root = workdir / "halcon"
    root.mkdir()
    outside = _file(workdir, "secret.txt")
    sneaky = root / ".." / outside.name
    with pytest.raises(UnsafePathError):
        validate_child_path(root, sneaky)


def test_rejects_missing_file(workdir: Path) -> None:
    root = workdir / "halcon"
    root.mkdir()
    with pytest.raises(UnsafePathError, match="不存在"):
        validate_child_path(root, root / "nope.txt")


def test_rejects_directory(workdir: Path) -> None:
    root = workdir / "halcon"
    sub = root / "sub"
    sub.mkdir(parents=True)
    with pytest.raises(UnsafePathError):
        validate_child_path(root, sub)


def test_rejects_no_roots_configured(workdir: Path) -> None:
    target = _file(workdir)
    with pytest.raises(UnsafePathError):
        validate_child_path(None, target)
    with pytest.raises(UnsafePathError):
        validate_child_path([], target)


@pytest.mark.skipif(os.name != "nt", reason="Windows 重解析点语义")
def test_rejects_symlinked_file(workdir: Path) -> None:
    root = workdir / "halcon"
    root.mkdir()
    real = _file(workdir, "real.txt")
    link = root / "link.txt"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("当前权限不允许创建符号链接")
    assert is_reparse_point(link)
    with pytest.raises(UnsafePathError, match="重解析点"):
        validate_child_path(root, link)


@pytest.mark.skipif(os.name != "nt", reason="Windows 重解析点语义")
def test_rejects_junction_in_path(workdir: Path) -> None:
    import subprocess

    root = workdir / "halcon"
    root.mkdir()
    real_dir = workdir / "outside"
    real_dir.mkdir()
    target = _file(real_dir)
    junction = root / "jump"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(real_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.skip(f"无法创建 junction: {result.stderr.strip()}")
    assert is_reparse_point(junction)
    with pytest.raises(UnsafePathError, match="重解析点"):
        validate_child_path(root, junction / target.name)


def test_is_reparse_point_false_for_normal_file(workdir: Path) -> None:
    target = _file(workdir)
    assert is_reparse_point(target) is False


def test_is_reparse_point_false_for_missing_path(workdir: Path) -> None:
    assert is_reparse_point(workdir / "missing") is False
