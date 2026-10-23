"""资源发现：版本辨别与资源定位（M1 门禁 G1）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from halcon_mcp.discovery import (
    discover,
    find_examples_dir,
    parse_version,
    probe_root,
    read_version_file,
)


def _make_halcon(root: Path, version: str = "24.11.1.0") -> Path:
    (root).mkdir(parents=True, exist_ok=True)
    (root / "version.txt").write_text(version + "\n", encoding="utf-8")
    ops = root / "doc" / "html" / "reference" / "operators"
    ops.mkdir(parents=True, exist_ok=True)
    (ops / "threshold.html").write_text("<html></html>", encoding="utf-8")
    (root / "help").mkdir(exist_ok=True)
    (root / "help" / "index_examples_en_US.xml").write_text("<examples/>", encoding="utf-8")
    (root / "help" / "index_manuals_en_US.xml").write_text("<topics/>", encoding="utf-8")
    return root


@pytest.mark.parametrize(
    ("text", "supported"),
    [
        ("24.11.1.0", True),
        ("24.11.0.0", True),
        ("24.11", True),
        ("17.12.1.0", False),
        ("25.05.0.0", False),
        ("24.12.0.0", False),
    ],
)
def test_version_support_matrix(text: str, supported: bool) -> None:
    parsed = parse_version(text)
    assert parsed is not None
    assert parsed.is_supported is supported


@pytest.mark.parametrize("text", ["", "abc", "garbage", "24", "24.x.1"])
def test_version_rejects_unparseable(text: str) -> None:
    """无法解析的版本必须返回 None：绝不能被当成受支持版本。"""
    assert parse_version(text) is None


def test_read_version_file_missing(workdir: Path) -> None:
    assert read_version_file(workdir) is None


def test_probe_root_accepts_supported_install(workdir: Path) -> None:
    root = _make_halcon(workdir / "halcon")
    layout, problems = probe_root(root)
    assert layout is not None
    assert str(layout.version) == "24.11.1.0"
    assert layout.operators_dir is not None
    assert layout.missing()["operators"] is False
    assert problems == []


@pytest.mark.parametrize("version", ["17.12.1.0", "25.05.0.0"])
def test_probe_root_rejects_other_versions(workdir: Path, version: str) -> None:
    root = _make_halcon(workdir / "halcon", version)
    layout, problems = probe_root(root)
    assert layout is None
    assert any("24.11" in problem for problem in problems)


def test_probe_root_rejects_missing_version_file(workdir: Path) -> None:
    root = workdir / "halcon"
    (root / "doc").mkdir(parents=True)
    layout, problems = probe_root(root)
    assert layout is None
    assert any("version.txt" in problem for problem in problems)


def test_probe_root_tolerates_missing_operators(workdir: Path) -> None:
    root = _make_halcon(workdir / "halcon")
    for child in (root / "doc" / "html" / "reference").iterdir():
        if child.is_dir():
            for item in child.iterdir():
                item.unlink()
            child.rmdir()
    layout, problems = probe_root(root)
    assert layout is not None
    assert layout.missing()["operators"] is True
    assert any("operators" in problem for problem in problems)


def test_find_examples_dir_prefers_candidate_then_fallback(workdir: Path) -> None:
    halcon_root = _make_halcon(workdir / "halcon")
    external = workdir / "AppData" / "examples"
    (external / "hdevelop").mkdir(parents=True)
    assert find_examples_dir([external], halcon_root) == external

    fallback_root = _make_halcon(workdir / "halcon2")
    (fallback_root / "examples" / "hdevelop").mkdir(parents=True)
    assert find_examples_dir([], fallback_root) == fallback_root / "examples"


def test_find_examples_dir_returns_none_when_absent(workdir: Path) -> None:
    halcon_root = _make_halcon(workdir / "halcon")
    assert find_examples_dir([workdir / "nope"], halcon_root) is None


def test_discover_without_candidates_reports_actionable_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """没有任何候选时给可操作提示；不能依赖开发机上的 HALCONROOT。"""
    monkeypatch.delenv("HALCONROOT", raising=False)
    result = discover()
    assert result.ok is False
    assert result.errors and "指定" in result.errors[0]


def test_discover_requires_explicit_root_when_env_missing(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HALCONROOT", raising=False)
    root = _make_halcon(workdir / "halcon")
    result = discover(explicit_root=root)
    assert result.ok is True
    assert result.layout is not None
    assert result.layout.root == root


def test_explicit_root_failure_is_hard_fail(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """显式指定的 17.x 不能被环境变量里的 24.11 静默顶替。"""
    good = _make_halcon(workdir / "good", "24.11.1.0")
    monkeypatch.setenv("HALCONROOT", str(good))
    bad = _make_halcon(workdir / "bad", "17.12.1.0")

    result = discover(explicit_root=bad)
    assert result.ok is False
    assert result.layout is None
    # 只报告显式根的问题，不暴露环境变量候选（否则调用方以为还有别的选择）。
    assert any("17.12.1.0" in problem for problem in result.errors)
    assert all("good" not in problem for problem in result.errors)


def test_explicit_root_does_not_fall_back_to_extra_candidates(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HALCONROOT", raising=False)
    good = _make_halcon(workdir / "good", "24.11.1.0")
    bad = _make_halcon(workdir / "bad", "17.12.1.0")
    result = discover(explicit_root=bad, extra_candidates=[good])
    assert result.ok is False and result.layout is None


def test_env_candidate_used_when_no_explicit_root(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没有显式根时仍然允许环境变量候选（原有发现顺序的降级路径）。"""
    good = _make_halcon(workdir / "good", "24.11.1.0")
    monkeypatch.setenv("HALCONROOT", str(good))
    result = discover()
    assert result.ok is True
    assert result.layout is not None
    assert result.layout.root == good
