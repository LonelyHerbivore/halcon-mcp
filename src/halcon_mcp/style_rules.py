"""Resolve R02 exclusively from the project's verified profile snapshots."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

PARAMETERS = "r02.json"
_MAIN = "HALCON_CODING_STANDARDS.md"
# Hash of the exact v5 format section, unchanged by the composition index.
_V5_SECTION = "3d4f289cfc4a6328809ef700470cc4f7c460e9ce2ee21b48ad59cc18f64355dc"
_RULES = {
    "indent_width": ("R02-INDENT", "nonblank_lines_and_matched_blocks"),
    "allow_tabs": ("R02-INDENT", "leading_whitespace"),
    "call_space": ("R02-CALL-SPACE", "statement_head"),
    "comma_before": ("R02-COMMA-SPACE", "argument_or_element"),
    "comma_after": ("R02-COMMA-SPACE", "argument_or_element"),
    "assign_before": ("R02-ASSIGN-SPACE", "statement_assignment"),
    "assign_after": ("R02-ASSIGN-SPACE", "statement_assignment"),
    "comment_space": ("R02-COMMENT-FORMAT", "nonblank_comments"),
    "layout_threshold": ("R02-LAYOUT", "statement_run"),
    "comment_threshold": ("R02-COMMENT", "procedure"),
}


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("r02.json 含重复字段")
    return result


def parameters(raw: bytes | None, metadata: dict[str, Any]) -> dict[str, int]:
    """An absent personal atom is undecided. Malformed declared assets are errors."""
    values: dict[str, int] = {}
    if raw is not None:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        if (not isinstance(data, dict) or set(data) != {"schema_version", "confirmed"}
                or type(data["schema_version"]) is not int or data["schema_version"] != 1
                or not isinstance(data["confirmed"], dict)):
            raise ValueError("r02.json 须为 schema_version 1 和 confirmed 参数对象")
        values = data["confirmed"]
        for name, value in values.items():
            minimum = int(name == "indent_width" or name.endswith("_threshold"))
            if name == "allow_tabs":
                valid = type(value) is bool
            else:
                valid = name in _RULES and type(value) is int and value >= minimum
            if not valid:
                raise ValueError(f"r02.json confirmed 参数无效: {name}")
    if metadata.get("name") == "default" and str(metadata.get("version")) == "6" and (
        values != {"indent_width": 4, "allow_tabs": False, "call_space": 1,
                   "comma_before": 0, "comma_after": 1, "assign_before": 1, "assign_after": 1,
                   "comment_space": 1, "layout_threshold": 10, "comment_threshold": 10}
    ):
        raise ValueError("default v6 的 r02.json 参数缺失或与规范不符")
    return values


def _declared(project: Path, profile: Path, metadata: dict[str, Any]) -> dict[str, dict[str, Any]]:
    name, version = metadata.get("name"), metadata.get("version")
    legacy = name == "default" and str(version) == "5" and PARAMETERS not in metadata["files"]
    source = _MAIN if legacy else PARAMETERS
    if source not in metadata["files"]:
        return {}
    raw = (profile / source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != metadata["files"][source].lower():
        raise ValueError(f"SHA-256 不符: {source}")
    if legacy:
        text = raw.decode("utf-8").replace("\r\n", "\n")
        parts = text.split("## 2. 代码格式\n")
        if len(parts) != 2:
            return {}
        section = parts[1].split("\n## ")[0].strip()
        if hashlib.sha256(section.encode()).hexdigest() != _V5_SECTION:
            return {}
        values = {"indent_width": 4, "call_space": 1, "comma_after": 1}
    else:
        values = parameters(raw, metadata)
    relative = (profile / source).relative_to(project.parent).as_posix()
    return {key: {"value": value, "source": relative,
                  "profile": name, "version": version, "legacy": legacy}
            for key, value in values.items()}


def _identity_problem(snapshot: dict[str, Any]) -> str | None:
    version = snapshot.get("version")
    if not ((isinstance(version, str) and version.strip()) or (type(version) is int and version >= 0)):
        return "missing_version"
    name = snapshot.get("name")
    if not isinstance(name, str) or not name.strip():
        return "missing_name"
    return None


def resolve_rules(
    project: Path, metadata: dict[str, Any] | None, inherited: dict[str, dict[str, Any]],
    *, samples: bool,
) -> dict[str, Any]:
    """Resolve each atom on the inheritance graph. Sibling conflicts stay undecided."""
    snapshots = {**inherited, "": metadata or {}}
    resolved: dict[str, dict[str, list[dict[str, Any]]]] = {}
    visiting: set[str] = set()

    def visit(slug: str) -> dict[str, list[dict[str, Any]]]:
        if slug in visiting:
            raise ValueError("profile inherits 存在循环")
        if slug in resolved:
            return resolved[slug]
        visiting.add(slug)
        profile = project / "inherited" / slug if slug else project
        snapshot = snapshots[slug]
        atoms: dict[str, list[dict[str, Any]]] = {}
        for parent in snapshot.get("direct_inherits", snapshot.get("inherits", [])):
            if parent not in inherited:
                # A standalone legacy declaration can lack a local snapshot.
                # Do not infer that parent's values from another baseline.
                missing = {"profile": parent, "version": None, "value": None,
                           "source": f"halcon-mcp/inherited/{parent}/metadata.json",
                           "reason": "missing_parent"}
                for key in _RULES:
                    atoms.setdefault(key, []).append(missing)
                continue
            for key, candidates in visit(parent).items():
                group = atoms.setdefault(key, [])
                group.extend(candidate for candidate in candidates if candidate not in group)
        if snapshot:
            for key, entry in _declared(project, profile, snapshot).items():
                atoms[key] = [entry]
            # Keep ambiguous overrides visible instead of falling back to a
            # parent's apparently definite rule through an unidentified link.
            problem = _identity_problem(snapshot)
            if problem:
                for key, group in atoms.items():
                    atoms[key] = [{**choice, "reason": problem} for choice in group]
        visiting.remove(slug)
        resolved[slug] = atoms
        return atoms

    active = visit("")
    info = metadata or {}
    identity = {"profile": info.get("name"), "version": info.get("version")}
    rules: dict[str, dict[str, Any]] = {}
    for key, (rule_id, scope) in _RULES.items():
        choices = active.get(key, [])
        reason = next((choice["reason"] for choice in choices if "reason" in choice), None)
        if not choices:
            reason = (_identity_problem(info) or "undeclared") if metadata else "no_profile"
        elif not reason and len({(choice["value"], choice["legacy"]) for choice in choices}) > 1:
            reason = "conflict"
        if reason:
            atom = {**identity, "source": "halcon-mcp/metadata.json" if metadata else None,
                    "value": None, "candidates": choices}
        else:
            atom = dict(choices[0])
            if atom.pop("legacy"):
                scope = {"call_space": "operator_head", "comma_after": "operator_arguments"}.get(key, scope)
        rules[key] = {**atom, "rule_id": rule_id, "scope": scope, "reason": reason,
                      "status": "samples" if samples else "REVIEW" if reason else "active",
                      "hard": not (samples or reason or key.endswith("_threshold"))}
    return {**identity, "mode": "samples" if samples else "project", "rules": rules}
