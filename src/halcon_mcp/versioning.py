"""Shared HALCON version policy for discovery, Runtime and knowledge metadata."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

MIN_PYTHON_BINDING_VERSION = (20, 11)
_VERSION_RE = re.compile(r"^\s*(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?\s*$")


class VersionPolicyError(ValueError):
    """A version or Runtime identity violates the supported policy."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class HalconVersion:
    major: int
    minor: int
    patch: int = 0
    build: int | None = None
    raw: str = ""

    @property
    def release(self) -> tuple[int, int, int]:
        return self.major, self.minor, self.patch

    def __str__(self) -> str:
        return self.raw or ".".join(
            str(value) for value in (self.major, self.minor, self.patch, self.build)
            if value is not None
        )


@lru_cache(maxsize=256)
def parse_version(text: str) -> HalconVersion | None:
    """Parse a two-to-four-component HALCON version without prefix matching."""
    if not isinstance(text, str):
        return None
    match = _VERSION_RE.fullmatch(text)
    if match is None:
        return None
    major, minor, patch, build = match.groups()
    return HalconVersion(
        int(major), int(minor), int(patch or 0), int(build) if build is not None else None,
        text.strip(),
    )


def compare_versions(
    left: str | HalconVersion, right: str | HalconVersion, *, include_build: bool = False
) -> int:
    """Compare parsed releases; build numbers are ignored unless explicitly requested."""
    first = parse_version(left) if isinstance(left, str) else left
    second = parse_version(right) if isinstance(right, str) else right
    if first is None or second is None:
        raise VersionPolicyError("invalid_version", f"HALCON 版本无法比较: {left!r}, {right!r}")
    first_parts = first.release + ((first.build or 0,) if include_build else ())
    second_parts = second.release + ((second.build or 0,) if include_build else ())
    return (first_parts > second_parts) - (first_parts < second_parts)


def version_at_least_minimum(version: HalconVersion) -> bool:
    return (version.major, version.minor) >= MIN_PYTHON_BINDING_VERSION


def read_install_version(root: Path) -> HalconVersion:
    path = root / "version.txt"
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        raise VersionPolicyError("version_file_unreadable", f"HALCON version.txt 无法读取: {path}") from exc
    except UnicodeError as exc:
        raise VersionPolicyError("invalid_version_file", f"HALCON version.txt 编码无效: {path}") from exc
    version = parse_version(lines[0] if lines else "")
    if version is None:
        raise VersionPolicyError("invalid_version_file", f"HALCON version.txt 格式无效: {path}")
    if not version_at_least_minimum(version):
        raise VersionPolicyError(
            "python_binding_unsupported",
            f"HALCON {version} 低于最低版本 20.11；该版本没有官方 Python 绑定。",
        )
    return version


def halcon_bin_from_path(path_value: str | None = None) -> Path | None:
    """Find a HALCON bin directory supplied only through PATH."""
    for raw in (path_value if path_value is not None else os.environ.get("PATH", "")).split(os.pathsep):
        value = raw.strip().strip('"').strip()
        if not value:
            continue
        candidate = Path(value)
        try:
            if (candidate / "halcon.dll").is_file():
                return candidate
        except OSError:
            continue
    return None


@lru_cache(maxsize=128)
def wheel_version_spec(version_text: str) -> str:
    """Map HALCON release identity to the official mvtec-halcon wheel version prefix."""
    version = parse_version(version_text)
    if version is None or not version_at_least_minimum(version):
        raise VersionPolicyError("unknown_wheel_mapping", f"无法从 HALCON 版本推导 Python wheel: {version_text!r}")
    return f"{version.major:02d}{version.minor:02d}{version.patch}.*"


@dataclass(frozen=True)
class RuntimeIdentity:
    install_version: str
    binding_version: str
    native_version: str
    distribution_version: str | None
    compatibility: str = "UNVERIFIED"
    warnings: tuple[str, ...] = ()

    @classmethod
    def validate(
        cls,
        install_version: str,
        binding_version: str,
        native_version: str,
        distribution_version: str | None = None,
    ) -> RuntimeIdentity:
        install = parse_version(install_version)
        binding = parse_version(binding_version)
        native = parse_version(native_version)
        if install is None:
            raise VersionPolicyError("invalid_version_file", f"HALCON 安装根 version.txt 版本无法解析: {install_version!r}")
        if binding is None:
            raise VersionPolicyError("invalid_binding_version", f"halcon.meta.halcon_version 无法解析: {binding_version!r}")
        if native is None:
            raise VersionPolicyError("invalid_native_version", f"halcon.get_system_s('file_version') 无法解析: {native_version!r}")
        for label, version in (("安装根 version.txt", install), ("Python binding", binding), ("native HALCON", native)):
            if not version_at_least_minimum(version):
                raise VersionPolicyError(
                    "python_binding_unsupported",
                    f"{label}版本 {version} 低于最低版本 20.11；该版本没有官方 Python 绑定。",
                )
        if binding.release != native.release:
            raise VersionPolicyError(
                "binding_native_version_mismatch",
                f"Python binding 版本 {binding} 与 native HALCON 版本 {native} 的 major.minor.patch 不一致。",
            )
        if install.release != native.release:
            raise VersionPolicyError(
                "install_native_version_mismatch",
                f"HALCON 安装根 version.txt 版本 {install} 与 Runtime native 版本 {native} 的 major.minor.patch 不一致。",
            )
        warnings: list[str] = []
        for label, left, right in (("binding/native", binding, native), ("install/native", install, native)):
            if left.build is not None and right.build is not None and left.build != right.build:
                warnings.append(f"{label} build 版本不同: {left} / {right}；已按 major.minor.patch 放行。")
        try:
            expected_distribution = wheel_version_spec(str(install))
        except VersionPolicyError:
            expected_distribution = ""
        if distribution_version and expected_distribution and not distribution_version.startswith(expected_distribution[:-1]):
            warnings.append(
                f"mvtec-halcon distribution 版本 {distribution_version} 与期望 wheel 前缀 "
                f"{expected_distribution} 不一致；distribution 仅作诊断。"
            )
        return cls(
            str(install), str(binding), str(native), distribution_version,
            "VERIFIED", tuple(warnings),
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "install_version": self.install_version,
            "binding_version": self.binding_version,
            "native_version": self.native_version,
            "distribution_version": self.distribution_version,
            "compatibility": self.compatibility,
            "version_warnings": list(self.warnings),
        }


def read_bootstrap_result(
    path: Path, *, current_install_version: str | None = None,
    current_install_root: Path | None = None,
) -> dict[str, object] | None:
    """Read a successful, internally consistent bootstrap receipt, ignoring stale data."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("ok") is not True:
        return None
    python = raw.get("python")
    install = raw.get("install_version")
    binding = raw.get("binding_version")
    native = raw.get("native_version")
    distribution = raw.get("distribution_version")
    if not isinstance(python, str) or not python:
        return None
    if not isinstance(install, str) or not install:
        return None
    if not isinstance(binding, str) or not binding:
        return None
    if not isinstance(native, str) or not native:
        return None
    if distribution is not None and not isinstance(distribution, str):
        return None
    try:
        if not Path(python).is_file():
            return None
        identity = RuntimeIdentity.validate(install, binding, native, distribution)
    except (OSError, RuntimeError, ValueError):
        return None
    legacy_root_missing = False
    if current_install_root is not None:
        try:
            if "halcon_root" in raw:
                recorded_root = raw["halcon_root"]
                if (not isinstance(recorded_root, str) or not recorded_root.strip()
                        or Path(recorded_root).resolve() != current_install_root.resolve()):
                    return None
            else:
                legacy_root_missing = True
            current_install_version = str(read_install_version(current_install_root))
        except (OSError, RuntimeError, ValueError, TypeError):
            return None
    if current_install_version is not None:
        current = parse_version(current_install_version)
        installed = parse_version(identity.install_version)
        if (current is None or installed is None
                or compare_versions(current, installed, include_build=True) != 0):
            return None
    result = {**raw, **identity.as_dict()}
    if legacy_root_missing:
        result["version_warnings"] = [
            *identity.warnings,
            "旧 Runtime bootstrap 回执缺少 halcon_root，已按当前安装根版本校验。",
        ]
    return result


@dataclass(frozen=True)
class KnowledgeIdentity:
    knowledge_version: str
    runtime_version: str
    compatibility: str
    warnings: tuple[str, ...] = ()


def knowledge_compatibility(knowledge_version: str, runtime_version: str) -> KnowledgeIdentity:
    knowledge = parse_version(knowledge_version)
    runtime = parse_version(runtime_version)
    if knowledge is None or runtime is None:
        return KnowledgeIdentity(knowledge_version, runtime_version, "UNVERIFIED", ("知识或 Runtime 版本无法解析。",))
    if knowledge.release != runtime.release:
        return KnowledgeIdentity(
            knowledge_version, runtime_version, "UNVERIFIED",
            (f"知识索引版本 {knowledge} 与 Runtime 版本 {runtime} 不一致。",),
        )
    warnings: tuple[str, ...] = ()
    if knowledge.build is not None and runtime.build is not None and knowledge.build != runtime.build:
        warnings = (f"知识与 Runtime build 版本不同: {knowledge} / {runtime}；major.minor.patch 一致。",)
    return KnowledgeIdentity(knowledge_version, runtime_version, "VERIFIED", warnings)


__all__ = [
    "MIN_PYTHON_BINDING_VERSION", "HalconVersion", "KnowledgeIdentity", "RuntimeIdentity",
    "VersionPolicyError", "compare_versions", "knowledge_compatibility", "parse_version",
    "read_install_version", "version_at_least_minimum", "wheel_version_spec",
]
