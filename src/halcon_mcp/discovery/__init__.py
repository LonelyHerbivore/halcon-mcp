"""HALCON 安装实例与官方资源目录发现（M1）。

约束（docs/knowledge-sources.md）：
- 只读扫描，不修改 HALCON 安装内容，不写系统环境变量；
- 只接受 24.11.x，绝不把 17.x / 其他版本当成 24.11 使用；
- 不做全盘递归扫描，只按登记的候选根逐层验证；
- 缺失示例或指南不阻断算子查询，只让对应能力降级。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED_MAJOR_MINOR = (24, 11)
_VERSION_RE = re.compile(r"^\s*(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?\s*$")

# 环境变量只作为候选，必须经 _probe_root 验证后才可用。
ROOT_ENV_VARS = ("HALCONROOT",)
EXAMPLES_ENV_VARS = ("HALCONEXAMPLES", "HALCONIMAGES")


class DiscoveryError(Exception):
    """发现过程中的可报告错误。"""


@dataclass(frozen=True)
class HalconVersion:
    raw: str
    major: int
    minor: int
    patch: int
    build: int | None = None

    @property
    def is_supported(self) -> bool:
        return (self.major, self.minor) == SUPPORTED_MAJOR_MINOR

    def __str__(self) -> str:
        return self.raw


def parse_version(text: str) -> HalconVersion | None:
    match = _VERSION_RE.match(text)
    if not match:
        return None
    major, minor, patch, build = match.groups()
    return HalconVersion(
        raw=text.strip(),
        major=int(major),
        minor=int(minor),
        patch=int(patch or 0),
        build=int(build) if build else None,
    )


def read_version_file(root: Path) -> HalconVersion | None:
    """读取 HALCON 根目录的 version.txt；不存在或格式不符返回 None。"""
    version_file = root / "version.txt"
    try:
        text = version_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return parse_version(text.splitlines()[0] if text.splitlines() else "")


def _is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


@dataclass(frozen=True)
class ResourceLayout:
    """已确认的官方资源位置；缺失的类别为 None。"""

    root: Path
    version: HalconVersion
    operators_dir: Path | None = None
    manual_indexes: tuple[Path, ...] = ()
    examples_index: Path | None = None
    examples_dir: Path | None = None
    guides_pdf_dir: Path | None = None
    manuals_html_dir: Path | None = None
    # M13：官方 procedure 库（``<root>/procedures``）。与算子帮助页无关，
    # 只用于把 get_operator 的 unavailable 诊断落到「这是官方 procedure」。
    procedures_dir: Path | None = None

    def missing(self) -> dict[str, bool]:
        return {
            "operators": self.operators_dir is None,
            "examples": self.examples_dir is None or self.examples_index is None,
            "guides": not self.manual_indexes and self.guides_pdf_dir is None,
            "procedures": self.procedures_dir is None,
        }


@dataclass(frozen=True)
class DiscoveryResult:
    layout: ResourceLayout | None
    searched: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return self.layout is not None


def probe_root(root: Path) -> tuple[ResourceLayout | None, list[str]]:
    """验证一个候选根是否为可用的 HALCON 24.11 安装。

    返回 (layout, problems)。layout 为 None 表示不可用，problems 是可读原因。
    """
    problems: list[str] = []
    root = root.expanduser()
    if not _is_dir(root):
        return None, [f"{root}: 目录不存在或不可读"]
    version = read_version_file(root)
    if version is None:
        return None, [f"{root}: 缺少可解析的 version.txt，无法证明 HALCON 版本"]
    if not version.is_supported:
        return None, [f"{root}: HALCON 版本 {version} 不是支持的 24.11.x"]

    operators = root / "doc" / "html" / "reference" / "operators"
    operators_dir = operators if _is_dir(operators) else None
    if operators_dir is None:
        problems.append(f"{root}: 未找到 doc/html/reference/operators（算子帮助缺失）")

    manual_indexes = tuple(
        path
        for path in (
            root / "help" / "index_manuals_en_US.xml",
            root / "help" / "index_manuals_de_DE.xml",
            root / "help" / "index_manuals_ja_JP.xml",
        )
        if path.is_file()
    )
    examples_index = root / "help" / "index_examples_en_US.xml"
    if not examples_index.is_file():
        examples_index = None  # type: ignore[assignment]

    guides_pdf = root / "doc" / "pdf" / "solution_guide"
    manuals_html = root / "doc" / "html" / "manuals"
    # procedures 不是 v1 核心能力：缺失只影响诊断精度，不阻断发现。
    procedures = root / "procedures"

    layout = ResourceLayout(
        root=root,
        version=version,
        operators_dir=operators_dir,
        manual_indexes=manual_indexes,
        examples_index=examples_index,
        guides_pdf_dir=guides_pdf if _is_dir(guides_pdf) else None,
        manuals_html_dir=manuals_html if _is_dir(manuals_html) else None,
        procedures_dir=procedures if _is_dir(procedures) else None,
    )
    return layout, problems


def find_examples_dir(candidates: list[Path], halcon_root: Path) -> Path | None:
    """在候选位置中确认官方示例根（须含 hdevelop 子目录）。"""
    seen: set[str] = set()
    for candidate in candidates:
        if candidate is None:
            continue
        key = os.path.normcase(os.path.abspath(candidate))
        if key in seen:
            continue
        seen.add(key)
        base = candidate.expanduser()
        if _is_dir(base / "hdevelop"):
            return base
        if _is_dir(base / "examples" / "hdevelop"):
            return base / "examples"
    fallback = halcon_root / "examples"
    if _is_dir(fallback / "hdevelop") and os.path.normcase(
        os.path.abspath(fallback)
    ) not in seen:
        return fallback
    return None


def _env_candidates(names: tuple[str, ...]) -> list[Path]:
    values: list[Path] = []
    for name in names:
        raw = os.environ.get(name)
        if raw and raw.strip():
            values.append(Path(raw.strip()))
    return values


# 注册表里可证实 HALCON 安装的位置（只读查询，不做全盘扫描）。
# HALCON 由 MVTec Software Manager 安装时会写 Uninstall 项并给出 InstallLocation。
_UNINSTALL_KEYS = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
)
_UNINSTALL_HIVES = ("HKLM", "HKCU")
MAX_REGISTRY_CANDIDATES = 16


def registry_candidates() -> list[Path]:
    """从 Windows 卸载注册表项中收集 HALCON 安装根（只读、有上限）。

    仅在 Windows 上有效；其他平台或注册表不可读时返回空列表，不抛异常——
    发现流程本来就允许「什么都没找到」，由调用方提示手动指定。
    """
    if os.name != "nt":  # pragma: no cover - 项目仅发行 Windows
        return []
    try:
        import winreg
    except ImportError:  # pragma: no cover
        return []

    found: list[Path] = []
    seen: set[str] = set()
    for hive_name in _UNINSTALL_HIVES:
        hive = getattr(winreg, hive_name, None)
        if hive is None:
            continue
        for key_path in _UNINSTALL_KEYS:
            try:
                with winreg.OpenKey(hive, key_path) as root:
                    count = winreg.QueryInfoKey(root)[0]
                    for index in range(count):
                        try:
                            sub_name = winreg.EnumKey(root, index)
                            with winreg.OpenKey(root, sub_name) as sub:
                                display = _reg_str(sub, "DisplayName")
                                if not display or "HALCON" not in display.upper():
                                    continue
                                location = _reg_str(sub, "InstallLocation")
                        except OSError:
                            continue
                        candidate = _registry_location(location)
                        if candidate is None or not _is_dir(candidate):
                            continue
                        key = os.path.normcase(os.path.abspath(candidate))
                        if key in seen:
                            continue
                        seen.add(key)
                        found.append(candidate)
                        if len(found) >= MAX_REGISTRY_CANDIDATES:
                            return found
            except OSError:
                continue
    return found


def _reg_str(key: object, name: str) -> str:
    import winreg

    try:
        value, _kind = winreg.QueryValueEx(key, name)  # type: ignore[arg-type]
    except OSError:
        return ""
    return value.strip() if isinstance(value, str) else ""


def _registry_location(raw: str) -> Path | None:
    """InstallLocation 可能带引号或带尾部反斜杠，也可能是空的。"""
    text = raw.strip().strip('"').strip()
    if not text:
        return None
    path = Path(text)
    return path if path.is_absolute() else None


def discover(
    *,
    explicit_root: Path | None = None,
    explicit_examples: Path | None = None,
    extra_candidates: list[Path] | None = None,
) -> DiscoveryResult:
    """按确定性顺序发现 HALCON 安装，不做全盘扫描。

    顺序：显式配置 → 环境变量候选 → 调用方给出的额外候选。

    **显式根是硬边界**：调用方（CLI 参数或 config.toml）明确指定了安装根时，
    它不可用就直接失败，绝不静默改用环境变量里的另一个安装——否则用户指向
    17.x 却拿到 24.11 的索引，还会以为「17.x 也能用」。
    """
    searched: list[str] = []
    errors: list[str] = []
    notes: list[str] = []

    candidates: list[Path] = []
    if explicit_root is not None:
        candidates.append(explicit_root)
        searched.append(f"explicit:{explicit_root}")
    if not candidates:
        for env_value in _env_candidates(ROOT_ENV_VARS):
            candidates.append(env_value)
            searched.append(f"env:{env_value}")
        for extra in extra_candidates or []:
            candidates.append(extra)
            searched.append(f"candidate:{extra}")
    if not candidates:
        return DiscoveryResult(
            layout=None,
            searched=(),
            errors=("未提供 HALCON 安装根：请通过配置或 --halcon-root 指定",),
        )

    layout: ResourceLayout | None = None
    for candidate in candidates:
        probed, problems = probe_root(candidate)
        if probed is None:
            errors.extend(problems)
            continue
        layout = probed
        break
    if layout is None:
        return DiscoveryResult(
            layout=None, searched=tuple(searched), errors=tuple(errors)
        )

    example_candidates: list[Path] = []
    if explicit_examples is not None:
        example_candidates.append(explicit_examples)
    example_candidates.extend(_env_candidates(EXAMPLES_ENV_VARS))
    examples_dir = find_examples_dir(example_candidates, layout.root)
    if examples_dir is None:
        notes.append("未找到官方示例目录：search_examples/read_example 将不可用")
    else:
        notes.append(f"官方示例目录: {examples_dir}")

    layout = ResourceLayout(
        root=layout.root,
        version=layout.version,
        operators_dir=layout.operators_dir,
        manual_indexes=layout.manual_indexes,
        examples_index=layout.examples_index,
        examples_dir=examples_dir,
        guides_pdf_dir=layout.guides_pdf_dir,
        manuals_html_dir=layout.manuals_html_dir,
        procedures_dir=layout.procedures_dir,
    )
    return DiscoveryResult(
        layout=layout,
        searched=tuple(searched),
        errors=tuple(errors),
        notes=tuple(notes),
    )
