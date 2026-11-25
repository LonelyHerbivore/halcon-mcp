"""以只读来源清单将 HALCON 错误绑定到确切文件版本。"""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from halcon_mcp.readers.source import SourceDocument, SourceError, parse_source
from halcon_mcp.runtime.contract import ContractError, file_sha256, map_error_location
from halcon_mcp.runtime.validation import MAX_SOURCE_BYTES, snapshot_sources


def collect_run_sources(original: Path, executed: Path, procedure: str | None,
                        check_allowed: Callable[[Path], None], deadline: float,
                        cancel_event: Any, *, original_sha256: str | None = None) -> dict[str, Any]:
    """复用验证的 import/调用作用域分析；仅建清单，不写快照或加载算法。"""
    entry = 'main' if original.suffix.lower() == '.hdev' else original.stem
    if procedure and procedure != entry:
        return {'inventory_reason': 'external_procedure_entry_unconfirmed'}

    def check_source(path: Path) -> None:
        check_allowed(original if path == executed else path)

    try:
        documents, _edges, selected, _calls = snapshot_sources(
            executed, executed.parent, check_source, cancel_event, deadline,
            root_procedure=procedure or entry,
            allow_protected_metadata=True)
        identities = []
        for candidate, document in documents.items():
            source = original if candidate == executed else candidate
            identities.append({
                'source_file': str(source),
                'file_sha256': (original_sha256 or file_sha256(source)) if candidate == executed else document.file_sha256,
                'candidate_file': str(candidate), 'candidate_sha256': document.file_sha256,
                'candidate_procedures': [{'name': p.name, 'locked': p.locked}
                                         for p in document.procedures
                                         if candidate == executed or p.name in selected.get(candidate, set())],
            })
        return {'candidate_sources': identities}
    except (ContractError, OSError, ValueError) as exc:
        return {'inventory_reason': getattr(exc, 'kind', 'source_unavailable')}


def _version_location(path: Path, expected_sha: str, procedure: str, body_line: int,
                      cache: dict[tuple[Path, str], SourceDocument]) -> dict[str, Any]:
    key = (path, expected_sha)
    if key not in cache:
        with path.open('rb') as stream:
            raw = stream.read(MAX_SOURCE_BYTES + 1)
        if len(raw) > MAX_SOURCE_BYTES:
            raise ContractError('定位来源超过单文件限额', kind='source_limit')
        if hashlib.sha256(raw).hexdigest() != expected_sha:
            raise ContractError('定位来源版本变化', kind='source_changed')
        cache[key] = parse_source(raw)
    document = cache[key]
    procedures = [p for p in document.procedures if p.name == procedure]
    if any(p.locked for p in procedures):
        raise ContractError('正文受保护', kind='protected_source')
    procedure_warnings = {warning for p in document.procedures for warning in p.semantic_warnings}
    global_warnings = set(document.semantic_warnings) - procedure_warnings
    if global_warnings or any(p.semantic_warnings for p in procedures):
        raise ContractError('来源包含未核实的行为语义', kind='source_semantics_unverified')
    return map_error_location(document.raw.decode('utf-8-sig'), procedure, body_line)


def _procedure_body_shape(document: SourceDocument, procedure: str) -> list[tuple[int, str]]:
    return [(line.body_line, line.kind) for p in document.procedures if p.name == procedure
            for line in p.lines]


def resolve_error_sources(errors: list[dict[str, Any]], scalar: dict[str, Any],
                          context: dict[str, Any]) -> dict[str, Any]:
    """仅唯一、版本一致的来源可回传源码；逐条保留 HALCON 行号与顺序。"""
    identities = context.get('candidate_sources', [])
    cache: dict[tuple[Path, str], SourceDocument] = {}
    for error in errors:
        if error.get('reason') == 'protected_source':
            error.update(source_file=None, source_sha256=None)
            continue
        procedure = error['procedure']
        candidates = [item for item in identities
                      if any(p['name'] == procedure for p in item.get('candidate_procedures', item.get('procedures', [])))]
        error.update(source_file=None, source_sha256=None, physical_line=None,
                     statement=None, resolved=False)
        locked = [item for item in candidates if any(
            p['name'] == procedure and p.get('locked')
            for p in item.get('candidate_procedures', item.get('procedures', []))
        )]
        if locked:
            error['reason'] = 'protected_source'
            continue
        if len(candidates) != 1:
            error['reason'] = context.get('inventory_reason') or ('source_ambiguous' if candidates else 'source_not_found')
            error['candidate_sources'] = [
                {key: item[key] for key in ('source_file', 'file_sha256', 'candidate_file', 'candidate_sha256') if key in item}
                for item in candidates[:16]
            ]
            error['candidate_sources_meta'] = {
                'reported': len(candidates), 'kept': min(len(candidates), 16),
                'truncated': len(candidates) > 16,
            }
            continue
        identity = candidates[0]
        source = Path(identity['source_file'])
        candidate = Path(identity['candidate_file'])
        if (procedure in context.get('prior_loaded_procedures', []) or
                context.get('runtime_provenance_reason')):
            error['reason'] = 'runtime_binding_unconfirmed'
            continue
        try:
            mapped = _version_location(source, identity['file_sha256'], procedure, error['body_line'], cache)
            loaded = _version_location(candidate, identity['candidate_sha256'], procedure, error['body_line'], cache)
            error.update(mapped, source_file=str(source), source_sha256=identity['file_sha256'],
                         executed_source_file=str(candidate), executed_source_sha256=identity['candidate_sha256'],
                         executed_physical_line=loaded['physical_line'], executed_statement=loaded['statement'])
            original_shape = _procedure_body_shape(cache[(source, identity['file_sha256'])], procedure)
            executed_shape = _procedure_body_shape(cache[(candidate, identity['candidate_sha256'])], procedure)
            if original_shape != executed_shape:
                error.update(physical_line=None, statement=None, statement_truncated=False,
                             resolved=False, reason='executed_structure_changed')
                error.pop('kind', None)
                error.pop('note', None)
            elif error['resolved']:
                error['reason'] = 'unique_source'
                error.pop('note', None)
        except ContractError as exc:
            error['reason'] = exc.kind
        except (OSError, UnicodeError, SourceError):
            error['reason'] = 'source_unavailable'
    return errors[0] if errors else scalar
