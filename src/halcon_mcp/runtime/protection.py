"""授权官方转换；临时源码以普通文件交接，各次调用独立核对原件。"""
from __future__ import annotations

import os
import re
import stat
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from halcon_mcp.config import load_config
from halcon_mcp.readers.cleanup import (
    candidate_cleanup_paths,
    cleanup_source_paths,
    record_source_artifacts,
    source_workspace,
)
from halcon_mcp.readers.code import PASSWORD_DISCLOSURE, error
from halcon_mcp.readers.source import SourceDocument, SourceError, parse_source
from halcon_mcp.runtime.contract import ContractError
from halcon_mcp.runtime.convert_process import OfficialProcessError, run_official
from halcon_mcp.runtime.protected_commit import check_interrupt, publish
from halcon_mcp.security.paths import UnsafePathError, validate_child_path


class ProtectionError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _read(path: Path) -> SourceDocument:
    path = validate_child_path((Path(path.anchor),), path)
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ProtectionError("source_too_large", "源码超过 4 MiB 限额")
    return parse_source(raw)


def _layout(document: SourceDocument, scope: list[str], suffix: str) -> None:
    names = [item.name for item in document.procedures]
    locked = [item.name for item in document.procedures if item.locked]
    if (not names or len(set(names)) != len(names) or set(locked) != set(names)
            or len(scope) != len(set(scope)) or set(scope) != set(locked)
            or (suffix == ".hdvp" and len(names) != 1)
            or (suffix == ".hdpl" and document.root.find("library") is None)):
        raise ProtectionError("unsupported_protection_layout", "仅支持 #58 核验的整文件统一单密码保护范围")


def _tools(home: Path | None) -> Path:
    configured = load_config(home).halcon_root
    binary = os.environ.get("HALCON_MCP_HALCON_BIN")
    root = os.environ.get("HALCONROOT")
    folder = (Path(binary) if binary else
              Path(root) / "bin/x64-win64" if root else
              configured / "bin/x64-win64" if configured else None)
    if folder is None:
        raise ProtectionError("capability_unavailable", "请配置 HALCON 24.11 官方命令行工具")
    version = (folder.parent.parent / "version.txt").read_text(encoding="utf-8-sig").strip()
    if (not version.startswith("24.11.")
            or not all((folder / name).is_file() for name in ("hdevelop.exe", "hrun.exe"))):
        raise ProtectionError("capability_unavailable", "需要 HALCON 24.11 官方 hdevelop.exe 与 hrun.exe")
    return folder


def _environment(folder: Path) -> dict[str, str]:
    env = dict(os.environ)
    for key, name in {"TEMP": "temp", "TMP": "temp", "TMPDIR": "temp", "HOME": "home",
                      "USERPROFILE": "home", "APPDATA": "roaming", "LOCALAPPDATA": "local"}.items():
        target = folder / "profile" / name
        target.mkdir(parents=True, exist_ok=True)
        env[key] = str(target)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _convert(binary: Path, source: Path, output: Path, folder: Path,
             action: str, password: str, deadline: float, signal: Any) -> dict[str, Any]:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise ProtectionError("conversion_failed", "转换候选路径已占用")
    before = _read(source).file_sha256
    args = [str(binary / "hdevelop.exe"), "-use_preferences",
            str(folder / "profile/hdevelop.preferences"), f"-{action}:{password}",
            "-convert", str(source), str(output), "-no_msg_box"]
    receipt = run_official(args, cwd=source.parent, env=_environment(folder),
                           deadline=deadline, cancel_event=signal)
    if _read(source).file_sha256 != before:
        raise ProtectionError("file_changed", "转换来源在操作期间变化")
    if receipt["returncode"] != 0 or not output.is_file():
        code = "reprotect_failed" if action == "protect" else "conversion_failed"
        if action == "unprotect" and receipt["returncode"] in (-1, 4294967295):
            code = "capability_unavailable" if source.suffix.lower() == ".hdpl" else "wrong_password"
        raise ProtectionError(code, "官方转换未解开已声明范围或未生成候选；请核对密码和单密码布局")
    return receipt


def _semantic(element: ET.Element) -> tuple[Any, ...]:
    return (element.tag, sorted(element.attrib.items()), element.text or "" if not len(element) else
            (element.text or "").strip(), tuple(_semantic(child) for child in element))


def _metadata(document: SourceDocument) -> tuple[Any, ...]:
    return (sorted(document.root.attrib.items()), tuple(
        (item.tag, sorted(item.attrib.items()),
         tuple(_semantic(child) for child in item if child.tag not in ("body", "xb")))
        if item.tag == "procedure" else _semantic(item) for item in document.root))


def _preserved(original: SourceDocument, candidate: SourceDocument, procedures: list[str]) -> None:
    """转换会重排 XML 空白；核对全部接口/文档及未授权正文的语义。"""
    before = original.root.findall("procedure")
    after = candidate.root.findall("procedure")
    names = [item.get("name") for item in before]
    if (names != [item.get("name") for item in after]
            or not set(procedures).issubset(names) or not procedures
            or candidate.semantic_warnings or any(item.locked for item in candidate.procedures)):
        raise ProtectionError("scope_mismatch", "候选的 Procedure 范围或可靠源码语义发生变化")
    if (original.root.attrib != candidate.root.attrib
            or [_semantic(item) for item in original.root if item.tag != "procedure"]
            != [_semantic(item) for item in candidate.root if item.tag != "procedure"]):
        raise ProtectionError("scope_mismatch", "文件元数据发生变化")
    for left, right in zip(before, after, strict=True):
        if (left.attrib != right.attrib
                or [_semantic(item) for item in left if item.tag != "body"]
                != [_semantic(item) for item in right if item.tag != "body"]
                or (left.get("name") not in procedures and _semantic(left) != _semantic(right))):
            raise ProtectionError("scope_mismatch", "接口、文档、可见性或未授权 Procedure 发生变化")


def _validate(candidate: Path, procedures: list[str], folder: Path,
              deadline: float, signal: Any, home: Path | None) -> list[dict[str, Any]]:
    from halcon_mcp.runtime.contract import ValidateRequest
    from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig

    config = RuntimeWorkerConfig(home=home, runs_dir=folder / "validation/runs",
                                 work_dir=folder / "validation/work")
    controller = RuntimeController(config)
    receipts = []
    document = _read(candidate)
    from halcon_mcp.runtime.validation import snapshot_sources

    try:
        for procedure in procedures:
            requested = next(item for item in document.procedures if item.name == procedure)
            entry = procedure
            if requested.visibility == "private" and candidate.suffix.lower() == ".hdpl":
                entry = ""
                for public in (item for item in document.procedures if item.visibility == "public"):
                    _, _, selected, _ = snapshot_sources(
                        candidate, folder / "reachability", lambda path: None, signal, deadline,
                        root_procedure=public.name)
                    if procedure in selected.get(candidate, set()):
                        entry = public.name
                        break
                if not entry:
                    raise ProtectionError("capability_unavailable", "Private Procedure 缺少可验证的公开调用入口")
            result = controller.validate(ValidateRequest(
                script=candidate, procedure=entry, validation_level="body",
                expected_sha256=_read(candidate).file_sha256,
                timeout_seconds=max(0.001, deadline - time.monotonic())), cancel_event=signal)
            if not result.get("ok"):
                kind = str((result.get("failure") or {}).get("kind", "validation_failed"))
                raise ProtectionError(kind if kind in ("cancelled", "timeout") else "validation_failed",
                                      "候选未通过指定 Procedure 的独立 HALCON 正文验证")
            receipts.append({"procedure": procedure, "entry_procedure": entry, "status": "PASS",
                             "worker": result.get("worker"),
                             "halcon_version": result.get("halcon_version"),
                             "validation_level": "body", "executed": False})
    finally:
        controller.close()
    return receipts


def _execute(binary: Path, candidate: Path, folder: Path, code: str | None,
             check: str, deadline: float, signal: Any, *, protected: bool) -> dict[str, Any]:
    from halcon_mcp.writers.hdevelop import procedure_from_code, render

    if candidate.suffix.lower() == ".hdev":
        driver = candidate
    else:
        driver = folder / "verify.hdev"
        literal = candidate.as_posix().replace("'", "\\'")
        driver.write_text(render((procedure_from_code(
            "main", f"import '{literal}'\n{code}"),)), encoding="utf-8")
    args = [str(binary / "hrun.exe"), "-b", "-P"]
    if not (candidate.suffix.lower() == ".hdev" and protected):
        args.append(f"--check={check}")
    args.append(str(driver))
    result = run_official(args, cwd=folder, env=_environment(folder), deadline=deadline,
                          cancel_event=signal)
    if result["returncode"] != 0:
        raise ProtectionError("validation_failed", "独立 HALCON 实际调用或调用方断言失败")
    return {**result, "status": "PASS", "executed": True,
            "check_verified": not (candidate.suffix.lower() == ".hdev" and protected),
            "algorithm_accuracy": "UNVERIFIED"}


@dataclass
class _SourceLayout:
    target: Path
    root: Path
    documents: dict[Path, Any]
    imports: list[dict[str, Any]]

    def copy(self, destination: Path, *, include_target: bool = True) -> Path:
        for source, document in self.documents.items():
            if source == self.target and not include_target:
                continue
            path = destination / source.relative_to(self.root)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(document.raw)
        for declaration in self.imports:
            if declaration.get("directory"):
                (destination / Path(declaration["import_path"]).relative_to(self.root)).mkdir(
                    parents=True, exist_ok=True)
        return destination / self.target.relative_to(self.root)

    def check(self) -> None:
        from halcon_mcp.runtime.validation import changed_sources

        identities = [{"source_file": str(path), "file_sha256": doc.file_sha256}
                      for path, doc in self.documents.items() if path != self.target]
        if changed_sources(identities, self.imports):
            raise ProtectionError("file_changed", "工程依赖在转换期间发生变化")

    def check_candidate_dependencies(self, candidate: Path) -> None:
        for source, document in self.documents.items():
            if source == self.target:
                continue
            snapshot = candidate.parent / os.path.relpath(source, self.target.parent)
            if _read(snapshot).file_sha256 != document.file_sha256:
                raise ProtectionError("file_changed", "依赖已变化，请重新取得授权副本")


def _source_layout(target: Path, raw: bytes, roots: tuple[Path, ...],
                   deadline: float, signal: Any) -> _SourceLayout:
    from halcon_mcp.runtime.validation import snapshot_sources

    def check_allowed(path: Path) -> None:
        if roots:
            validate_child_path(roots, path / ".scope-check" if path.is_dir() else path,
                                require_file=not path.is_dir())
    documents, imports, _, _ = snapshot_sources(
        target, target.parent, check_allowed, signal, deadline, root_source=raw)
    paths = [path.parent for path in documents]
    paths.extend(Path(item["import_path"]).parent for item in imports if item.get("resolved"))
    if len({path.drive.casefold() for path in paths}) != 1:
        raise ProtectionError("capability_unavailable", "转换工程快照须位于同一盘符")
    root = Path(os.path.commonpath(paths))
    return _SourceLayout(target, root, documents, imports)


def _reprotect(binary: Path, target: Path, original: SourceDocument, baseline: SourceDocument,
               candidate: Path, candidate_sha: str, procedures: list[str],
               scope: list[str], password: str, folder: Path, code: str | None,
               check: str, deadline: float, signal: Any, home: Path | None,
               roots: tuple[Path, ...], candidate_paths: list[tuple[Path, str]]) -> dict[str, Any]:
    selected = _read(candidate)
    if selected.file_sha256 != candidate_sha:
        raise ProtectionError("file_changed", "临时编辑候选已变化")
    _preserved(baseline, selected, procedures)
    baseline_layout = _source_layout(target, baseline.raw, roots, deadline, signal)
    baseline_layout.check_candidate_dependencies(candidate)
    layout = _source_layout(target, selected.raw, roots, deadline, signal)
    snapshot = layout.copy(folder / "edited")
    validation = _validate(snapshot, procedures, folder, deadline, signal, home)
    restored = layout.copy(folder / "protected", include_target=False)
    conversion = _convert(binary, snapshot, restored, folder, "protect", password, deadline, signal)
    protected = _read(restored)
    _layout(protected, scope, target.suffix.lower())
    reopened_path = layout.copy(folder / "reopened", include_target=False)
    reopen = _convert(binary, restored, reopened_path, folder, "unprotect", password, deadline, signal)
    reopened = _read(reopened_path)
    _preserved(selected, reopened, procedures)
    if [_semantic(item) for item in selected.root] != [_semantic(item) for item in reopened.root]:
        raise ProtectionError("reprotect_failed", "原密码重开后的正文或元数据与编辑候选不同")
    execution = _execute(binary, restored, folder, code, check, deadline, signal, protected=True)
    reopened_execution = _execute(binary, reopened_path, folder, code, check, deadline, signal,
                                  protected=False)
    if (time.monotonic() >= deadline or (signal is not None and signal.is_set())):
        raise ProtectionError("cancelled" if signal is not None and signal.is_set() else "timeout",
                              "提交前已取消或超过截止")
    if _read(candidate).file_sha256 != candidate_sha or _read(target).file_sha256 != original.file_sha256:
        raise ProtectionError("file_changed", "提交前原件或候选已变化")
    baseline_layout.check()
    layout.check()
    result: dict[str, Any] = {"ok": True, "action": "reprotect", "committed": False,
                              "source_sha256": original.file_sha256,
                              "new_file_sha256": protected.file_sha256,
                              "candidate_sha256": candidate_sha, "protection_scope": scope,
                              "validation": validation, "conversion": conversion, "reopen": reopen,
                              "execution": execution, "reopened_execution": reopened_execution}
    # 明文与验证快照全部清理成功后，才让受保护候选进入正式路径。
    cleanup_source_paths([(folder / name, "tree") for name in
                          ("original", "unlocked-source", "plain", "edited", "reopened",
                           "validation", "checks", "profile")]
                         + [(folder / "protected" / path.relative_to(layout.root), "file")
                            for path in layout.documents if path != target]
                         + [(folder / "verify.hdev", "file")]
                         + candidate_paths,
                         result, committed=False)
    if result.get("cleanup"):
        result.update(ok=False, error={"code": "cleanup_failed", "kind": "cleanup_failed",
                                      "message": "提交前明文清理失败，原件保持不变"})
        return result
    os.chmod(restored, stat.S_IMODE(target.stat().st_mode))
    with restored.open("r+b") as handle:
        handle.flush()
        os.fsync(handle.fileno())
    check_interrupt(deadline, signal)
    result["publication"] = publish(restored, target, original.file_sha256, protected.file_sha256,
                                    deadline=deadline, signal=signal)
    result["committed"] = True
    return result


def convert_hdevelop_source(
    path: str, action: str, expected_sha256: str, work_dir: str,
    protection_scope: list[str], password: str | None = None,
    *, candidate_path: str | None = None, candidate_sha256: str | None = None,
    procedures: list[str] | None = None, verification_code: str | None = None,
    verification_check: str | None = None, timeout_seconds: float = 60,
    allowed_roots: tuple[Path, ...] = (), cancel_event: Any = None,
    home: Path | None = None,
) -> dict[str, Any]:
    """使用本次密码创建明文副本，或核验候选并恢复保护后原子提交。"""
    if not password and action not in ("reprotect", "discard"):
        return {**error("password_required", "请用户提供本次授权密码"),
                "password_disclosure": PASSWORD_DISCLOSURE}
    folder: Path | None = None
    candidate: Path | None = None
    candidate_paths: list[tuple[Path, str]] = []
    result: dict[str, Any] = {}
    keep_plain = False
    try:
        if (action not in ("unprotect", "reprotect", "discard")
                or not isinstance(expected_sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None
                or not isinstance(protection_scope, list)
                or not all(isinstance(name, str) for name in protection_scope)):
            raise ProtectionError("invalid_argument", "请提供操作、原件 SHA 和明确保护范围")
        target = validate_child_path(allowed_roots or (Path(path).absolute().parent,), Path(path),
                                     require_file=action == "unprotect")
        if target.suffix.lower() not in (".hdev", ".hdvp", ".hdpl") or target.drive.upper() != "D:":
            raise ProtectionError("path_not_allowed", "请选择 D 盘授权工程中的 HDevelop 源码")
        work = Path(os.path.abspath(work_dir))
        validate_child_path(allowed_roots or (Path(work.anchor),), work / ".conversion-path-check",
                            require_file=False)
        if work.drive.upper() != "D:" or not work.is_dir():
            raise ProtectionError("path_not_allowed", "work_dir 须为用户授权的现有 D 盘目录")
        if action in ("reprotect", "discard"):
            if not isinstance(candidate_path, str) or not candidate_path:
                raise ProtectionError("invalid_argument", "请提供本次需清理的临时候选路径")
            proposed = validate_child_path((work,), Path(candidate_path), require_file=False)
            candidate_workspace = source_workspace(proposed)
            if candidate_workspace is not None:
                validate_child_path((work,), candidate_workspace / ".cleanup-scope", require_file=False)
                if allowed_roots:
                    validate_child_path(allowed_roots, candidate_workspace / ".cleanup-scope",
                                        require_file=False)
            if (proposed == target or proposed.name != target.name
                    or (candidate_workspace is not None and target.is_relative_to(candidate_workspace))):
                raise ProtectionError("path_not_allowed", "临时候选及其回收目录须与原件分离并保留文件名")
            candidate = proposed
            candidate_paths = candidate_cleanup_paths(candidate, result)
            if result.get("cleanup"):
                return result
            if not password and action == "reprotect":
                result = {**error("password_required", "请用户提供本次授权密码"),
                          "password_disclosure": PASSWORD_DISCLOSURE}
                return result
            if action == "discard":
                result = {"ok": True, "action": "discard", "committed": False}
                return result
            if (not isinstance(candidate_sha256, str)
                    or re.fullmatch(r"[0-9a-f]{64}", candidate_sha256) is None
                    or not isinstance(procedures, list) or not procedures
                    or not all(isinstance(name, str) and name for name in procedures)
                    or len(set(procedures)) != len(procedures)
                    or not isinstance(verification_check, str)
                    or re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", verification_check) is None
                    or (target.suffix.lower() != ".hdev" and
                        (not isinstance(verification_code, str) or not verification_code.strip()))):
                raise ProtectionError("invalid_argument", "复保须提供候选 SHA、授权 Procedure 和显式执行断言")
        document = _read(target)
        if document.file_sha256 != expected_sha256:
            raise ProtectionError("file_changed", "原受保护文件已变化，请重新读取")
        _layout(document, protection_scope, target.suffix.lower())
        if not isinstance(password, str) or len(password) > 1024 or any(c in password for c in "\x00\r\n"):
            raise ProtectionError("invalid_argument", "密码参数格式无效")
        if (type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= 600):
            raise ProtectionError("invalid_argument", "转换超时须在 0 至 600 秒内")
        binary = _tools(home)
        if target.is_relative_to(binary.parent.parent):
            raise ProtectionError("path_not_allowed", "请选择用户工程文件")
        deadline = time.monotonic() + timeout_seconds
        if cancel_event is not None and cancel_event.is_set():
            raise ProtectionError("cancelled", "用户已取消本次转换")
        folder = Path(tempfile.mkdtemp(prefix=".hdevelop-protected-", dir=work))
        source = folder / "original" / target.name
        source.parent.mkdir()
        source.write_bytes(document.raw)
        raw_source = folder / "unlocked-source" / target.name
        conversion = _convert(binary, source, raw_source, folder, "unprotect", password, deadline, cancel_event)
        unlocked = _read(raw_source)
        remaining = [item.name for item in unlocked.procedures if item.locked]
        if remaining:
            raise ProtectionError("wrong_password" if len(remaining) == len(document.procedures)
                                  else "unsupported_protection_layout",
                                  "密码未解开全部原保护范围；请核对密码及单密码布局")
        if unlocked.semantic_warnings or not unlocked.procedures:
            raise ProtectionError("unsupported_protection_layout", "转换结果含未可靠解释的源码语义")
        if _metadata(document) != _metadata(unlocked):
            raise ProtectionError("scope_mismatch", "官方转换改变了原件的 Procedure 或接口、文档、可见性")
        if _read(target).file_sha256 != expected_sha256:
            raise ProtectionError("file_changed", "原受保护文件已变化")
        layout = _source_layout(target, unlocked.raw, allowed_roots, deadline, cancel_event)
        plain = layout.copy(folder / "plain")
        layout.check()
        check_interrupt(deadline, cancel_event)
        if action == "reprotect":
            assert candidate is not None and candidate_sha256 is not None and procedures is not None
            assert verification_check is not None
            result = _reprotect(binary, target, document, unlocked, candidate, candidate_sha256,
                                procedures, protection_scope, password, folder, verification_code,
                                verification_check, deadline, cancel_event, home, allowed_roots, candidate_paths)
        else:
            record_source_artifacts(folder, [folder / "plain" / path.relative_to(layout.root)
                                            for path in layout.documents], candidate=plain)
            keep_plain = True
            result = {"ok": True, "action": action, "source_sha256": expected_sha256,
                      "candidate_path": str(plain), "candidate_sha256": unlocked.file_sha256,
                      "protection_scope": protection_scope, "conversion": conversion,
                      "password_disclosure": PASSWORD_DISCLOSURE, "committed": False}
    except ProtectionError as exc:
        result = error(exc.code, str(exc))
    except OfficialProcessError as exc:
        result = error(exc.code, "官方转换已取消、超时或进程身份未能确认")
    except ContractError as exc:
        result = error(exc.kind, "源码准备或验证未完成，原件保持不变")
    except KeyboardInterrupt:
        result = error("cancelled", "用户已取消本次转换，原件保持不变")
    except PermissionError:
        result = error("file_locked", "文件占用或访问被拒绝，原件保持不变")
    except (OSError, SourceError, UnsafePathError, ValueError):
        result = error("conversion_failed", "源码或官方转换不可用，原件保持不变")
    except Exception:  # noqa: BLE001 - Worker/第三方异常统一返回脱敏失败
        result = error("validation_failed", "独立验证未完成，原件保持不变")
    finally:
        paths: list[tuple[Path, str]] = []
        paths.extend(candidate_paths)
        if folder is not None:
            paths.extend([(folder / name, "tree") for name in ("profile", "original", "unlocked-source")]
                         if keep_plain else [(folder, "tree")])
        cleanup_source_paths(paths, result, committed=bool(result.get("committed")))
        if keep_plain and folder is not None and not result.get("cleanup"):
            try:
                check_interrupt(deadline, cancel_event)
            except OfficialProcessError as exc:
                result = error(exc.code, "转换结束前已取消或超时，回收临时明文")
                cleanup_source_paths([(folder, "tree")], result, committed=False)
        if result.get("cleanup"):
            if keep_plain and folder is not None:
                cleanup_source_paths([(folder, "tree")], result, committed=False)
                result.pop("candidate_path", None)
            result.update(ok=False, error={"code": "cleanup_failed", "kind": "cleanup_failed",
                                          "message": "临时明文清理未完成，详见 cleanup"})
    return result
