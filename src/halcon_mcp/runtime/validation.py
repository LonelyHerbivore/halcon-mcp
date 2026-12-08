"""指定文件验证：共享源码模型、稳定候选与非执行 driver。"""
from __future__ import annotations

import hashlib
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from halcon_mcp.readers.source import SourceError, SourceProcedure, parse_source
from halcon_mcp.runtime.contract import ContractError, file_sha256
from halcon_mcp.writers.hdevelop import procedure_from_code, render_program

MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_DEPENDENCY_FILES = 128
MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024


def _snapshot_path(folder: Path, source: Path, roots: dict[str, Path]) -> Path:
    drive = source.drive.casefold()
    prefix = re.sub(r"[^A-Za-z0-9_-]", "_", drive) or "root"
    return folder / prefix / source.relative_to(roots[drive])


def _import_path(text: str, parent: Path) -> Path:
    value = text.strip()
    if value[:1] in ("'", '"'):
        if len(value) < 2 or value[-1] != value[0] or value[0] in value[1:-1]:
            raise ContractError("import 常量表达式尚未可靠解释", kind="dependency_unresolved")
        value = value[1:-1]
    elif any(c.isspace() for c in value) or any(c in value for c in "'\"()+"):
        raise ContractError("import 表达式尚未可靠解释", kind="dependency_unresolved")
    def expand(match: re.Match[str]) -> str:
        name = match[1]
        if name not in os.environ:
            raise ContractError(f"import 环境变量未定义: {name}", kind="dependency_unresolved")
        return os.environ[name]
    value = re.sub(r"%([^%]+)%", expand, value)
    path = Path(value)
    try:
        return (path if path.is_absolute() else parent / path).resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise ContractError(f"import 路径无法可靠解析: {parent / path}", kind="dependency_unresolved",
                            details={"dependency_source": str(parent / path)}) from exc


def _called_names(text: str) -> set[str]:
    """提取单行调用名，保留 import 与调用的词法位置供原生名称核验。"""
    control_words = {"if", "else", "elseif", "for", "while", "repeat", "switch", "try"}
    # 字符串里的 ``Foo()`` 只是数据，不能扩大可达 Procedure 闭包。
    code = re.sub(r"'(?:\\.|''|[^'\\])*'|\"(?:\\.|\"\"|[^\"\\])*\"", " ", text)
    return {name for name in re.findall(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)\s*\(", code)
            if name.casefold() not in control_words}


def _candidate_files(imported: Path) -> list[Path]:
    if imported.is_dir():
        files = []
        for count, item in enumerate(imported.iterdir(), 1):
            if count > 4096:
                raise ContractError("import 目录超过 4096 个目录项", kind="source_limit")
            if item.suffix.lower() in (".hdvp", ".hdpl") and item.is_file():
                files.append(item.resolve(strict=True))
                if len(files) > MAX_DEPENDENCY_FILES:
                    raise ContractError("import 目录超过文件限额", kind="source_limit")
        return sorted(files)
    return [imported] if imported.is_file() else []


def snapshot_sources(script: Path, folder: Path, check_allowed: Callable[[Path], None],
                     cancel_event: Any, deadline: float, *,
                     root_procedure: str | None = None,
                     resolve_imports: bool = True,
                     source_identities: dict[Path, str] | None = None,
                     allow_protected_metadata: bool = False,
                     root_source: bytes | None = None) -> tuple[dict[Path, Any], list[dict[str, Any]], dict[Path, set[str]], list[dict[str, Any]]]:
    """冻结目标过程可达的 import 闭包，避免无关过程污染验证结果。"""
    documents: dict[Path, Any] = {}
    edges: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    selected: dict[Path, set[str]] = {}
    source_hashes = source_identities if source_identities is not None else {}
    pending: list[tuple[Path, set[str]]] = [(script, {root_procedure} if root_procedure else set())]
    total = 0

    def read_document(source: Path, *, strict: bool = True) -> tuple[Any, bytes] | None:
        nonlocal total
        if source in documents:
            return documents[source], documents[source].raw
        check_allowed(source)
        if len(documents) >= MAX_DEPENDENCY_FILES:
            raise ContractError("源码快照超过 128 个文件", kind="source_limit")
        if source == script and root_source is not None:
            raw = root_source
        else:
            with source.open("rb") as stream:
                raw = stream.read(MAX_SOURCE_BYTES + 1)
        if len(raw) > MAX_SOURCE_BYTES:
            raise ContractError("源码超过单文件 8 MiB", kind="source_limit")
        total += len(raw)
        if total > MAX_SNAPSHOT_BYTES:
            raise ContractError("源码快照超过 32 MiB", kind="source_limit")
        source_hashes[source] = hashlib.sha256(raw).hexdigest()
        try:
            document = parse_source(raw)
        except SourceError as exc:
            if not strict:
                return None
            raise ContractError(f"来源格式无法解析: {source}", kind="program_format",
                                details={"source_file": str(source)}) from exc
        documents[source] = document
        if sum(len(doc.procedures) for doc in documents.values()) > 1024:
            raise ContractError("快照超过 1024 个过程", kind="source_limit")
        return document, raw

    while pending:
        if cancel_event is not None and cancel_event.is_set():
            raise ContractError("验证准备已取消", kind="cancelled")
        if time.monotonic() >= deadline:
            raise ContractError("验证准备超过截止", kind="timeout")
        source, requested = pending.pop()
        loaded = read_document(source)
        if loaded is None:
            continue
        document, raw = loaded
        names = [proc.name for proc in document.procedures]
        wanted = (set(names) if not requested else set(requested)) & set(names)
        fresh = wanted - selected.setdefault(source, set())
        if not fresh:
            continue
        selected[source].update(fresh)
        if not resolve_imports:
            continue
        try:
            raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ContractError("非 UTF-8 源码的 HALCON 验证尚未支持", kind="source_encoding_unsupported",
                                details={"source_file": str(source)}) from exc
        selected_procedures = [proc for proc in document.procedures if proc.name in fresh]
        if any(proc.locked for proc in selected_procedures) and not allow_protected_metadata:
            raise ContractError("受保护来源的依赖与正文验证尚未核实", kind="protected_source",
                                details={"source_file": str(source), "capability_status": "UNSUPPORTED"})
        selected_names = [proc.name for proc in selected_procedures]
        if len(selected_names) != len(set(selected_names)):
            raise ContractError("来源含同名目标 Procedure", kind="procedure_ambiguous",
                                details={"source_file": str(source), "procedure_names": selected_names})
        for proc in selected_procedures:
            if proc.locked:
                continue
            if proc.semantic_warnings:
                raise ContractError("目标 Procedure 包含未可靠解释的语义", kind="semantic_unsupported",
                                    details={"source_file": str(source),
                                             "procedure": proc.name,
                                             "semantic_warnings": list(proc.semantic_warnings)})
            # 每个过程从本文件定义开始；import 只改变所在过程后续调用的来源。
            scope = {name: [source] for name in names}
            for line in proc.lines:
                if line.kind != "statement":
                    continue
                found = re.fullmatch(r"\s*import\s+(.+?)\s*", line.text, re.DOTALL)
                if not found:
                    for called in sorted(_called_names(line.text)):
                        candidates = scope.get(called, [])
                        calls.append({"source_file": str(source), "procedure": proc.name,
                                      "body_line": line.body_line, "called_procedure": called,
                                      "candidate_sources": [str(p) for p in candidates]})
                        for candidate in candidates:
                            if called not in selected.get(candidate, set()):
                                pending.append((candidate, {called}))
                    continue
                imported = _import_path(found[1], source.parent)
                check_allowed(imported)
                files = _candidate_files(imported)
                if len(edges) >= 256:
                    raise ContractError("快照超过 256 个 import 声明", kind="source_limit")
                edge = {"source_file": str(source), "procedure": proc.name,
                        "body_line": line.body_line, "import_path": str(imported),
                        "directory": imported.is_dir(), "import_expression": found[1],
                        "status": "PASS" if files else "UNVERIFIED",
                        "reason": "snapshot_candidates" if files else "missing_or_empty_import_declaration",
                        "candidate_sources": [str(p) for p in files],
                        "candidate_identities": [],
                        "scope": "reachable", "resolved": True,
                        "rebase": Path(found[1].strip("'\"")).is_absolute() or "%" in found[1]}
                edges.append(edge)
                imported_names: dict[str, list[Path]] = {}
                for candidate in files:
                    loaded_candidate = read_document(candidate, strict=False)
                    edge["candidate_identities"].append({
                        "source_file": str(candidate), "file_sha256": source_hashes[candidate],
                    })
                    if loaded_candidate is None:
                        continue
                    candidate_doc, _ = loaded_candidate
                    for item in candidate_doc.procedures:
                        if item.visibility != "private":
                            imported_names.setdefault(item.name, []).append(candidate)
                scope.update(imported_names)
    for source, document in documents.items():
        if not resolve_imports or not selected.get(source):
            continue
        for proc in document.procedures:
            if proc.name in selected[source]:
                continue
            for line in proc.lines:
                found = (re.fullmatch(r"\s*import\s+(.+?)\s*", line.text, re.DOTALL)
                         if line.kind == "statement" else None)
                if not found:
                    continue
                resolved_path: Path | None
                resolution_error: str | None = None
                try:
                    resolved_path = _import_path(found[1], source.parent)
                except ContractError as exc:
                    resolved_path = None
                    resolution_error = exc.kind
                if len(edges) >= 256:
                    raise ContractError("快照超过 256 个 import 声明", kind="source_limit")
                edges.append({"source_file": str(source), "procedure": proc.name,
                              "body_line": line.body_line,
                              "import_path": str(resolved_path) if resolved_path else None,
                              "directory": bool(resolved_path and resolved_path.is_dir()),
                              "import_expression": found[1], "status": "UNVERIFIED",
                              "reason": "unselected_procedure_declaration",
                              "resolution_error": resolution_error,
                              "candidate_sources": [], "scope": "unselected_procedure",
                              "resolved": resolved_path is not None, "rebase": False})
    return documents, edges, selected, calls


def coverage(level: str) -> dict[str, Any]:
    return {name: {"status": "UNVERIFIED", "reason": "尚未请求或取得该层证据"}
            for name in ("structure", "target_load", "dependencies", "body_parse",
                         "execution", "algorithm_accuracy")}


def _write_snapshot(documents: dict[Path, Any], edges: list[dict[str, Any]],
                    selected: dict[Path, set[str]], folder: Path) -> list[dict[str, Any]]:
    identities = []
    reachable = [source for source in documents if selected.get(source)]
    active_edges = [edge for edge in edges if edge.get("scope", "reachable") == "reachable"]
    paths = [*reachable, *(Path(edge["import_path"]) for edge in active_edges)]
    roots = {drive: Path(os.path.commonpath([str(p.parent) for p in paths if p.drive.casefold() == drive]))
             for drive in {p.drive.casefold() for p in paths}}
    for source in reachable:
        document = documents[source]
        patches = []
        for element in document.root.findall("procedure"):
            if element.get("name") in selected[source]:
                continue
            span = document.element_spans.get(id(element))
            if span is None:
                raise ContractError("Procedure 编码暂未支持裁剪", kind="semantic_unsupported")
            patches.append((span[0], span[3], b""))
        for edge in (e for e in active_edges if e["source_file"] == str(source)):
            relative = edge["import_expression"].strip("'\"")
            mapped = _snapshot_path(folder, Path(edge["import_path"]), roots)
            if not edge["rebase"] and (_snapshot_path(folder, source, roots).parent / relative).resolve() == mapped:
                continue
            edge["rebase"] = True
            elements = [p for p in document.root.findall("procedure") if p.get("name") == edge["procedure"]]
            if len(elements) != 1:
                raise ContractError("import 所在过程有歧义", kind="dependency_ambiguous")
            node = list(elements[0].find("body"))[edge["body_line"] - 1]
            if id(node) not in document.element_spans:
                raise ContractError("import 编码暂未支持重定位", kind="dependency_unresolved")
            _, start, end, _ = document.element_spans[id(node)]
            path = _snapshot_path(folder, Path(edge["import_path"]), roots)
            text = f'import "{path.as_posix()}"'.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            patches.append((start, end, text.encode("utf-8")))
        raw = document.raw
        for start, end, replacement in sorted(patches, reverse=True):
            raw = raw[:start] + replacement + raw[end:]
        candidate = _snapshot_path(folder, source, roots)
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_bytes(raw)
        identities.append({"source_file": str(source), "file_sha256": document.file_sha256,
                           "candidate_file": str(candidate), "candidate_sha256": file_sha256(candidate),
                           "procedures": [{"name": p.name, "visibility": p.visibility, "locked": p.locked}
                                          for p in document.procedures],
                           "candidate_procedures": [{"name": p.name, "visibility": p.visibility,
                                                     "locked": p.locked}
                                                    for p in document.procedures
                                                    if p.name in selected[source]],
                           "role": "reachable_import_snapshot"})
    return identities


def changed_sources(identities: list[dict[str, Any]],
                    imports: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    changed = []
    sources = {(identity["source_file"], identity["file_sha256"]): identity for identity in identities}
    for edge in imports or []:
        if edge.get("scope", "reachable") == "reachable":
            for identity in edge.get("candidate_identities", []):
                # 同一路径可在准备期间读到多个版本，逐一保留以识别来源变化。
                sources.setdefault((identity["source_file"], identity["file_sha256"]), identity)
    for identity in sources.values():
        try:
            actual = file_sha256(Path(identity["source_file"]))
        except OSError:
            actual = None
        if actual != identity["file_sha256"]:
            changed.append({"source_file": identity["source_file"],
                            "expected_sha256": identity["file_sha256"], "actual_sha256": actual})
    for edge in imports or []:
        if edge.get("scope", "reachable") != "reachable" or not edge.get("import_path"):
            continue
        path = Path(edge["import_path"])
        if edge.get("status") == "UNVERIFIED" and not edge.get("directory") and path.exists():
            changed.append({"source_file": str(path), "reason": "previously_missing_import_appeared"})
        if not edge.get("directory"):
            continue
        try:
            actual_files = sorted(str(p.resolve(strict=True)) for p in path.iterdir()
                                  if p.suffix.lower() in (".hdvp", ".hdpl") and p.is_file())
        except OSError:
            actual_files = []
        if actual_files != edge["candidate_sources"]:
            changed.append({"source_file": str(path), "reason": "import_directory_changed",
                            "expected_sources": edge["candidate_sources"], "actual_sources": actual_files})
    return changed


def prepare_validation(script: Path, folder: Path, procedure: str | None,
                       expected_sha256: str | None, level: str,
                       check_allowed: Callable[[Path], None], cancel_event: Any,
                       deadline: float, *,
                       source_identities: dict[Path, str] | None = None) -> dict[str, Any]:
    """先锁定文件与过程，再生成独占候选；原件始终只读。"""
    name = procedure or ("main" if script.suffix.lower() == ".hdev" else script.stem)
    documents, edges, selected_names, calls = snapshot_sources(
        script, folder, check_allowed, cancel_event, deadline,
        root_procedure=name, resolve_imports=level != "structure",
        source_identities=source_identities)
    document = documents[script]
    if expected_sha256 is not None and expected_sha256 != document.file_sha256:
        raise ContractError("目标文件版本已变化", kind="stale_source")
    selected = [p for p in document.procedures if p.name == name]
    if len(selected) != 1:
        raise ContractError("目标 Procedure 缺失或重复", kind=(
            "procedure_not_found" if not selected else "procedure_ambiguous"))
    target = selected[0]
    procedure_warnings = {warning for item in document.procedures for warning in item.semantic_warnings}
    semantic_warnings = [warning for warning in document.semantic_warnings
                         if warning in target.semantic_warnings or warning not in procedure_warnings]
    if target.locked and level != "structure":
        raise ContractError("目标正文受保护，验证范围尚未核实", kind="protected_source",
                            details={"capability_status": "UNSUPPORTED"})
    if script.suffix.lower() != ".hdev" and target.visibility != "public":
        raise ContractError("目标 Procedure 对外部 driver 不可见", kind="procedure_not_visible")
    if script.suffix.lower() == ".hdvp" and name != script.stem:
        raise ContractError("hdvp 文件主名与目标名称不一致", kind="procedure_identity_mismatch")
    identities = _write_snapshot(documents, edges, selected_names, folder)
    target_identity = next(item for item in identities if item["source_file"] == str(script))
    candidate = Path(target_identity["candidate_file"])
    result: dict[str, Any] = {"target": {**target_identity, "procedure": name, "role": "requested_target",
                                        "interface": target.interface, "parameters": list(target.parameters),
                                        "visibility": target.visibility, "locked": target.locked},
              "dependencies": [item for item in identities if item is not target_identity],
              "imports": edges, "source_calls": calls,
              "dependency_inventory_scope": "target_and_reachable_procedure_imports",
              "coverage": coverage(level),
              "validation_level": level, "body_verified": False, "executed": False,
              "candidate": str(candidate), "engine_file": str(candidate),
              "procedures": [p.name for p in document.procedures]}
    try:
        document.raw.decode("utf-8-sig")
        encoding_supported = True
    except UnicodeDecodeError:
        encoding_supported = False
    result["coverage"]["structure"] = {
        "status": "UNVERIFIED" if semantic_warnings or not encoding_supported else "PASS",
        "evidence": "shared_source_model", "xml_parsed": True,
        "semantic_warnings": semantic_warnings,
        "halcon_validation_encoding_supported": encoding_supported}
    if script.suffix.lower() != ".hdev":
        driver = folder / "__validate_target__.hdev"
        statement = f'import "{candidate.as_posix()}"'
        if level == "load":
            text = render_program(
                statements=(statement,), halcon_version=document.root.get("halcon_version")
            )
        else:
            # 接口输入在局部过程内原生已声明；无需执行占位赋值或初始化用户算法输入。
            wrapper_name = "__runtime_validation_entry"
            while wrapper_name in result["procedures"]:
                wrapper_name += "_"
            parameters = [{key: item[key] for key in ("name", "base_type", "direction", "dimension")}
                          for item in target.parameters]
            wrapper = procedure_from_code(wrapper_name, statement + "\n" + procedure_call(target), parameters)
            text = render_program(
                extra_procedures=(wrapper,), halcon_version=document.root.get("halcon_version")
            )
            result["driver_procedure"] = wrapper_name
        driver.write_text(text, encoding="utf-8")
        result["engine_file"] = str(driver)
    result["engine_sha256"] = file_sha256(Path(result["engine_file"]))
    return result


def verify_candidate_snapshot(validation: dict[str, Any]) -> None:
    for identity in [validation["target"], *validation["dependencies"]]:
        if file_sha256(Path(identity["candidate_file"])) != identity["candidate_sha256"]:
            raise ContractError("候选快照版本已变化", kind="stale_source")
    expected = validation.get("engine_sha256")
    if expected is not None and file_sha256(Path(validation["engine_file"])) != expected:
        raise ContractError("验证 driver 版本已变化", kind="stale_source")


def format_failure_candidate(script: Path, folder: Path, level: str,
                             expected_sha256: str | None) -> dict[str, Any]:
    """保留旧 hdev 格式错误的真实 HALCON 回执；该分支始终拒绝通过。"""
    with script.open("rb") as stream:
        raw = stream.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES or b"<!DOCTYPE" in raw.upper():
        raise ContractError("格式错误来源超过安全解析范围", kind="program_format")
    folder.mkdir(parents=True, exist_ok=True)
    candidate = folder / script.name
    candidate.write_bytes(raw)
    digest = file_sha256(candidate)
    if expected_sha256 is not None and digest != expected_sha256:
        raise ContractError("目标文件版本已变化", kind="stale_source")
    return {"target": {"source_file": str(script), "file_sha256": digest, "procedure": "main",
                       "candidate_file": str(candidate), "candidate_sha256": digest,
                       "procedures": []},
            "candidate": str(candidate), "engine_file": str(candidate), "procedures": [],
            "dependencies": [], "imports": [], "validation_level": level,
            "body_verified": False, "executed": False, "structural_failure": True,
            "coverage": coverage(level)}


def procedure_call(procedure: SourceProcedure) -> str:
    """仅供解析的调用语句；参数值与正文均不执行。"""
    arguments = [name for key in ("iconic_inputs", "iconic_outputs", "control_inputs", "control_outputs")
                 for name in procedure.interface[key]]
    return f"{procedure.name} ({', '.join(arguments)})"
