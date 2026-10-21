"""pytest 全局配置：所有临时产物必须落在项目目录内。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TMP_ROOT = PROJECT_ROOT / "tmp" / "pytest"


def pytest_configure(config: pytest.Config) -> None:
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    for var in ("TEMP", "TMP"):
        os.environ[var] = str(TMP_ROOT)
    os.environ["PYTHONPYCACHEPREFIX"] = str(PROJECT_ROOT / ".cache" / "pycache")


@pytest.fixture()
def workdir(tmp_path: Path) -> Path:
    """确保测试临时目录位于项目 tmp/ 下，而不是系统临时目录。"""
    assert PROJECT_ROOT in tmp_path.parents or tmp_path == TMP_ROOT
    return tmp_path
