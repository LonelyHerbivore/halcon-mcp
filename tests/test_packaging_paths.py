"""工程约束测试：缓存与临时目录必须位于项目根目录内。"""

from __future__ import annotations

import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_pytest_cache_dir_is_inside_project() -> None:
    config = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    cache_dir = Path(config["tool"]["pytest"]["ini_options"]["cache_dir"])
    assert not cache_dir.is_absolute()
    assert cache_dir.parts[0] in {".cache", "tmp"}


def test_tool_caches_are_project_local() -> None:
    config = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert Path(config["tool"]["ruff"]["cache-dir"]).parts[0] == ".cache"
    assert Path(config["tool"]["mypy"]["cache_dir"]).parts[0] == ".cache"


def test_dependencies_are_pinned_exactly() -> None:
    config = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    groups = [config["project"]["dependencies"]]
    groups.extend(config["project"]["optional-dependencies"].values())
    for group in groups:
        for spec in group:
            name_part = spec.split(";")[0]
            assert "==" in name_part, f"依赖未精确锁定: {spec}"


def test_lockfile_exists() -> None:
    assert (PROJECT_ROOT / "uv.lock").is_file()


def test_gitignore_excludes_caches_and_artifacts() -> None:
    text = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    for entry in (".venv/", ".cache/", "tmp/", "logs/", "build/", "dist/", "*.db"):
        assert entry in text, f".gitignore 缺少 {entry}"
