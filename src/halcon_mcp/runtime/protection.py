"""授权官方转换；临时源码以普通文件交接，各次调用独立核对原件。"""
from __future__ import annotations

import base64
import binascii
import os
import re
import secrets
import stat
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn
from xml.parsers import expat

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
from halcon_mcp.versioning import (
    RuntimeIdentity,
    VersionPolicyError,
    parse_version,
    read_install_version,
    version_at_least_minimum,
)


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


def _is_plain_library(elem: ET.Element) -> bool:
    return (elem.tag == "library" and not elem.attrib and not len(elem)
            and not (elem.text or "").strip())


def _is_protected_library(elem: ET.Element) -> bool:
    return (elem.tag == "library" and elem.attrib == {"prot": "1"}
            and len(elem) == 1 and elem[0].tag == "xb"
            and not elem[0].attrib and not len(elem[0])
            and not (elem.text or "").strip() and not (elem[0].tail or "").strip()
            and _is_valid_xb_payload(elem[0].text or ""))


def _layout(document: SourceDocument, scope: list[str], suffix: str) -> None:
    names = [item.name for item in document.procedures]
    locked = [item.name for item in document.procedures if item.locked]
    libraries = document.root.findall("library")
    valid_library = (
        len(libraries) == 1
        and (_is_plain_library(libraries[0]) or _is_protected_library(libraries[0]))
    )
    if (not names or len(set(names)) != len(names) or set(locked) != set(names)
            or len(scope) != len(set(scope)) or set(scope) != set(locked)
            or (suffix == ".hdvp" and len(names) != 1)
            or (suffix == ".hdpl" and not valid_library)
            or (suffix != ".hdpl" and bool(libraries))):
        raise ProtectionError("unsupported_protection_layout", "仅支持 #58 核验的整文件统一单密码保护范围")


def _tools(halcon_bin: Path, identity: RuntimeIdentity) -> tuple[Path, dict[str, Any]]:
    try:
        install_version = read_install_version(halcon_bin.parent.parent)
    except VersionPolicyError as exc:
        raise ProtectionError("capability_unavailable", str(exc)) from exc
    native_version = parse_version(identity.native_version)
    if native_version is None or install_version.release != native_version.release:
        raise ProtectionError(
            "install_native_version_mismatch",
            "活动 Runtime 的安装根 version.txt 与 native HALCON 版本不一致。",
        )
    missing = [name for name in ("hdevelop.exe", "hrun.exe") if not (halcon_bin / name).is_file()]
    if missing:
        raise ProtectionError(
            "capability_unavailable",
            f"活动 Runtime 安装缺少官方工具: {', '.join(missing)} ({halcon_bin})",
        )
    return halcon_bin, {
        "source": "active_runtime_identity",
        "install_root": str(halcon_bin.parent.parent),
        "tool_bin": str(halcon_bin),
        "tool_version": str(install_version),
        "native_version": identity.native_version,
        "binding_version": identity.binding_version,
        "runtime_identity": identity.as_dict(),
    }


def _environment(folder: Path, halcon_bin: Path | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key, name in {"TEMP": "temp", "TMP": "temp", "TMPDIR": "temp", "HOME": "home",
                      "USERPROFILE": "home", "APPDATA": "roaming", "LOCALAPPDATA": "local"}.items():
        target = folder / "profile" / name
        target.mkdir(parents=True, exist_ok=True)
        env[key] = str(target)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if halcon_bin is not None:
        env["HALCON_MCP_HALCON_BIN"] = str(halcon_bin)
        env["PATH"] = str(halcon_bin) + os.pathsep + env.get("PATH", "")
    return env


def _run_hdevelop_convert(
    binary: Path, source: Path, output: Path, folder: Path,
    action: str | None, password: str | None, deadline: float, signal: Any,
) -> dict[str, Any]:
    output.parent.mkdir(parents=True, exist_ok=True)
    args = [str(binary / "hdevelop.exe"), "-use_preferences",
            str(folder / "profile/hdevelop.preferences")]
    if action is not None and password is not None:
        args.append(f"-{action}:{password}")
    args.extend(["-convert", str(source), str(output), "-no_msg_box"])
    return run_official(args, cwd=source.parent, env=_environment(folder, binary),
                        deadline=deadline, cancel_event=signal)


def _synthetic_probe_source(
    suffix: str, path: Path, *, halcon_version: str | None = None,
) -> None:
    from halcon_mcp.writers.hdevelop import (
        BodyItem,
        ProcedureSpec,
        render,
        render_program,
        resolve_halcon_version,
    )

    version = resolve_halcon_version(halcon_version)
    path.parent.mkdir(parents=True, exist_ok=True)
    if suffix == ".hdev":
        text = render_program(statements=("Probe := 1",), halcon_version=version)
        path.write_text(text, encoding="utf-8")
        return
    spec = ProcedureSpec("probe_proc", (), (BodyItem("statement", "Probe := 1"),))
    root = ET.fromstring(render((spec,), halcon_version=version))
    if suffix == ".hdpl":
        root.insert(0, ET.Element("library"))
    path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))


_PROTECTED_BODY_WARNING = "Procedure 含不透明的受保护正文，需授权转换后读取"
_DIRECT_XB_WARNINGS = frozenset({
    _PROTECTED_BODY_WARNING,
    "Procedure 结构包含未解释或缺失的内容",
    "Procedure 含未解释的行为属性",
    "库标记包含未解释的内容",
})
_WRAPPED_XB_WARNINGS = frozenset({
    _PROTECTED_BODY_WARNING,
    "代码体包含无法投影为纯代码的内容",
    "Procedure 含未解释的行为属性",
    "库标记包含未解释的内容",
})
_XML_WS = " \t\r\n"
_XB_B64_PADDED_RE = re.compile(r"^[A-Za-z0-9+/]+={1,2}$")
_XB_B64_UNPADDED_RE = re.compile(r"^[A-Za-z0-9+/]+$")
_XB_WS_RE = re.compile(r"[ \t\r\n]+")
_MAX_PROBE_XB_BYTES = 64 * 1024


def _valid_halcon_version(raw: str) -> bool:
    version = parse_version(raw)
    return version is not None and version_at_least_minimum(version)


class _ProbeXmlRejected(Exception):
    """探针 XML 含注释、处理指令、CDATA、DOCTYPE、游离文本或非法结构。"""


def _is_valid_xb_payload(raw_text: str) -> bool:
    """校验 <xb> 为实测基线 24.11.1.0 接受的规范 Base64（允许无填充），且解码后非空、长度合理。"""
    compact = _XB_WS_RE.sub("", raw_text)
    if not compact:
        return False
    if "=" in compact:
        if len(compact) % 4 != 0 or _XB_B64_PADDED_RE.fullmatch(compact) is None:
            return False
        padded = compact
    else:
        if len(compact) % 4 == 1 or _XB_B64_UNPADDED_RE.fullmatch(compact) is None:
            return False
        padded = compact + ("=" * ((4 - len(compact) % 4) % 4))
    try:
        decoded = base64.b64decode(padded.encode("ascii"), validate=True)
    except (ValueError, binascii.Error):
        return False
    if not (1 <= len(decoded) <= _MAX_PROBE_XB_BYTES):
        return False
    return base64.b64encode(decoded).decode("ascii").rstrip("=") == compact.rstrip("=")


def _canonical_probe_xml(raw: bytes, *, locked: bool) -> tuple[Any, ...] | None:
    """用 expat 将探针 XML 规整为完整内容树；保留精确版本号，仅在 Base64 校验通过后折叠 <xb> 密文。"""
    parser = expat.ParserCreate()
    parser.ordered_attributes = True
    stack: list[tuple[str, tuple[tuple[str, str], ...], list[str], list[tuple[Any, ...]]]] = []
    root_node: tuple[Any, ...] | None = None

    def reject(*_args: Any) -> NoReturn:
        raise _ProbeXmlRejected

    def start(name: str, attrs: Any) -> None:
        if stack:
            parent_text = stack[-1][2]
            if "".join(parent_text).strip(_XML_WS):
                raise _ProbeXmlRejected
            parent_text.clear()
        if isinstance(attrs, list):
            pairs = tuple((str(attrs[i]), str(attrs[i + 1])) for i in range(0, len(attrs), 2))
        else:
            pairs = tuple((str(k), str(v)) for k, v in attrs.items())
        if not stack and (
            name != "hdevelop"
            or len(pairs) != 2
            or [k for k, _ in pairs] != ["file_version", "halcon_version"]
            or not _valid_halcon_version(pairs[1][1])
        ):
            raise _ProbeXmlRejected
        stack.append((name, pairs, [], []))

    def char_data(data: str) -> None:
        if not stack:
            if data.strip(_XML_WS):
                raise _ProbeXmlRejected
            return
        if stack[-1][3]:
            if data.strip(_XML_WS):
                raise _ProbeXmlRejected
            return
        stack[-1][2].append(data)

    def end(name: str) -> None:
        nonlocal root_node
        tag, pairs, text_parts, children = stack.pop()
        if tag != name:
            raise _ProbeXmlRejected
        raw_text = "".join(text_parts)
        if children:
            if raw_text.strip(_XML_WS):
                raise _ProbeXmlRejected
            text = ""
        elif tag == "l":
            text = raw_text
        elif tag == "xb":
            if not locked or not _is_valid_xb_payload(raw_text):
                raise _ProbeXmlRejected
            text = "__XB__"
        else:
            if raw_text.strip(_XML_WS):
                raise _ProbeXmlRejected
            text = ""
        xb_node = ("xb", (), "__XB__", ())
        if locked and tag == "library" and pairs == (("prot", "1"),) and children == [xb_node]:
            pairs, children = (), []
        if locked and tag == "procedure" and any(
            child == xb_node or child == ("body", (), "", (xb_node,)) for child in children
        ):
            pairs = tuple(pair for pair in pairs if pair != ("prot", "1"))
        node: tuple[Any, ...] = (tag, pairs, text, tuple(children))
        if stack:
            stack[-1][3].append(node)
        else:
            if root_node is not None:
                raise _ProbeXmlRejected
            root_node = node

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = char_data
    parser.CommentHandler = reject
    parser.ProcessingInstructionHandler = reject
    parser.StartCdataSectionHandler = reject
    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.UnparsedEntityDeclHandler = reject
    parser.NotationDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.SkippedEntityHandler = reject
    try:
        parser.Parse(raw, True)
    except (_ProbeXmlRejected, expat.ExpatError):
        return None
    return root_node


def _replace_probe_body(
    plain_tree: tuple[Any, ...], replacement: tuple[Any, ...],
) -> tuple[Any, ...] | None:
    expected_body = ("body", (), "", (("l", (), "Probe := 1", ()),))
    root_tag, root_attrs, root_text, root_children = plain_tree
    new_root_children: list[tuple[Any, ...]] = []
    replaced = 0
    for child in root_children:
        if child[0] != "procedure":
            new_root_children.append(child)
            continue
        p_tag, p_attrs, p_text, p_children = child
        new_p_children: list[tuple[Any, ...]] = []
        for p_child in p_children:
            if p_child == expected_body:
                new_p_children.append(replacement)
                replaced += 1
            else:
                new_p_children.append(p_child)
        new_root_children.append((p_tag, p_attrs, p_text, tuple(new_p_children)))
    if replaced != 1:
        return None
    return (root_tag, root_attrs, root_text, tuple(new_root_children))


def _probe_matches(
    doc: SourceDocument, plain_doc: SourceDocument, suffix: str, *, locked: bool,
) -> bool:
    """按合成探针源做完整 XML 内容等价核对（节点、属性顺序与值、文本/尾文本、子序及语义视图）。"""
    expected_name = "main" if suffix == ".hdev" else "probe_proc"
    if (len(doc.procedures) != 1 or len(plain_doc.procedures) != 1
            or doc.procedures[0].name != expected_name
            or doc.procedures[0].locked is not locked
            or any(bool(item.documentation.get("incomplete_semantic_view")) for item in doc.procedures)
            or any(bool(item.documentation.get("incomplete_semantic_view")) for item in plain_doc.procedures)):
        return False
    plain_tree = _canonical_probe_xml(plain_doc.raw, locked=False)
    doc_tree = _canonical_probe_xml(doc.raw, locked=locked)
    if plain_tree is None or doc_tree is None:
        return False
    if not locked:
        return not doc.semantic_warnings and doc_tree == plain_tree
    direct_tree = _replace_probe_body(plain_tree, ("xb", (), "__XB__", ()))
    wrapped_tree = _replace_probe_body(plain_tree, ("body", (), "", (("xb", (), "__XB__", ()),)))
    if doc_tree == direct_tree:
        allowed_warnings = _DIRECT_XB_WARNINGS
    elif doc_tree == wrapped_tree:
        allowed_warnings = _WRAPPED_XB_WARNINGS
    else:
        return False
    return (_PROTECTED_BODY_WARNING in doc.semantic_warnings
            and set(doc.semantic_warnings) <= allowed_warnings)


def _diagnose_unprotect_failure(
    binary: Path, source: Path, folder: Path,
    receipt: dict[str, Any], output: Path, deadline: float, signal: Any,
) -> ProtectionError:
    """对官方 -1/4294967295 返回做可核实归因；仅凭完整且结构吻合的能力探针报 capability_unavailable，
    任何空集合、结构不符或无法可靠区分密码错误/多密码/载荷损坏的情形一律保守报 conversion_failed。"""
    if receipt["returncode"] not in (-1, 4294967295) or output.is_file():
        return ProtectionError("conversion_failed", "官方解锁转换失败或未生成有效候选；请检查源文件与转换环境")
    suffix = source.suffix.lower()
    diag = folder / "diagnose" / uuid.uuid4().hex
    probe_name = f"probe_proc{suffix}"
    probe_plain = diag / "plain" / probe_name
    probe_copy = diag / "plain_copy" / probe_name
    probe_locked = diag / "locked" / probe_name
    probe_unlocked = diag / "unlocked" / probe_name
    probe_pw = secrets.token_hex(16)
    try:
        version_file = binary.parent.parent / "version.txt"
        tool_version = (
            version_file.read_text(encoding="utf-8-sig").strip()
            if version_file.is_file() else None
        )
        _synthetic_probe_source(suffix, probe_plain, halcon_version=tool_version)
        plain_doc = _read(probe_plain)
        prot_receipt = _run_hdevelop_convert(
            binary, probe_plain, probe_locked, folder, "protect", probe_pw, deadline, signal
        )
        if prot_receipt["returncode"] == 0 and probe_locked.is_file():
            if not _probe_matches(_read(probe_locked), plain_doc, suffix, locked=True):
                return ProtectionError("conversion_failed", "官方保护探针产物结构不符，无法核实失败原因")
        else:
            plain_receipt = _run_hdevelop_convert(
                binary, probe_plain, probe_copy, folder, None, None, deadline, signal
            )
            if (plain_receipt["returncode"] == 0 and probe_copy.is_file()
                    and _probe_matches(_read(probe_copy), plain_doc, suffix, locked=False)):
                return ProtectionError("capability_unavailable", "官方工具不支持该类型源码的保护转换能力")
            return ProtectionError("conversion_failed", "官方转换失败且无法核实原因")
        unprot_receipt = _run_hdevelop_convert(
            binary, probe_locked, probe_unlocked, folder, "unprotect", probe_pw, deadline, signal
        )
        if unprot_receipt["returncode"] != 0 or not probe_unlocked.is_file():
            return ProtectionError("capability_unavailable", "官方工具不支持解锁该类型受保护源码")
        if not _probe_matches(_read(probe_unlocked), plain_doc, suffix, locked=False):
            return ProtectionError("conversion_failed", "官方解锁探针产物结构不符，无法核实失败原因")
        # 实测基线 24.11.1.0 对密码错误、多密码布局与合法 Base64 密文损坏均返回同一退出码且无输出；
        # 缺乏针对原件的可核实官方证据时保守返回 conversion_failed，避免误报。
        return ProtectionError(
            "conversion_failed",
            "官方转换未生成解锁候选；工具支持该格式，但官方退出码无法区分密码错误、多密码布局或受保护载荷损坏，请核对密码与原件完整性",
        )
    except OfficialProcessError:
        raise
    except Exception:  # noqa: BLE001 - 诊断探针未得到可核实结论时保守返回 conversion_failed
        return ProtectionError("conversion_failed", "官方转换失败且无法核实原因")


def _convert(binary: Path, source: Path, output: Path, folder: Path,
             action: str, password: str, deadline: float, signal: Any,
             *, diagnose: bool = True) -> dict[str, Any]:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise ProtectionError("conversion_failed", "转换候选路径已占用")
    before = _read(source).file_sha256
    receipt = _run_hdevelop_convert(binary, source, output, folder, action, password, deadline, signal)
    if _read(source).file_sha256 != before:
        raise ProtectionError("file_changed", "转换来源在操作期间变化")
    if receipt["returncode"] != 0 or not output.is_file():
        if action == "protect" or not diagnose:
            raise ProtectionError("reprotect_failed", "官方复保或重开转换未成功生成有效候选")
        raise _diagnose_unprotect_failure(
            binary, source, folder, receipt, output, deadline, signal
        )
    return receipt


def _semantic(element: ET.Element) -> tuple[Any, ...]:
    return (
        element.tag,
        sorted(element.attrib.items()),
        element.text or "" if not len(element) else (element.text or "").strip(),
        (element.tail or "").strip(),
        tuple(_semantic(child) for child in element),
    )


def _metadata(document: SourceDocument) -> tuple[Any, ...]:
    is_library = document.root.find("library") is not None
    non_procs = tuple(
        (item.tag, [], "", (item.tail or "").strip(), ())
        if _is_protected_library(item) else _semantic(item)
        for item in document.root if item.tag != "procedure"
    )
    procs = [
        (item.tag, sorted((key, value) for key, value in item.attrib.items()
                          if (key, value) != ("prot", "1") or item.find(".//xb") is None),
         tuple(_semantic(child) for child in item if child.tag not in ("body", "xb")))
        for item in document.root if item.tag == "procedure"
    ]
    if is_library:
        procs.sort(key=lambda entry: next((v for k, v in entry[1] if k == "name"), ""))
    return (sorted(document.root.attrib.items()), non_procs, tuple(procs))


_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _docu_without_parameters(docu: ET.Element | None) -> tuple[Any, ...] | None:
    if docu is None:
        return None
    non_id_attrib = sorted((k, v) for k, v in docu.attrib.items() if k != "id")
    children = tuple(_semantic(child) for child in docu if child.tag != "parameters")
    return (non_id_attrib, children)


def _docu_parameters_map(docu: ET.Element | None) -> dict[str, tuple[Any, ...]]:
    if docu is None:
        return {}
    result: dict[str, tuple[Any, ...]] = {}
    for par in docu.findall("parameters/parameter"):
        result[par.get("id", "")] = tuple(_semantic(child) for child in par)
    return result


def _preserved(
    original: SourceDocument, candidate: SourceDocument, procedures: list[str], *,
    added_procedures: list[str] | None = None,
    renamed_procedures: dict[str, str] | None = None,
    interface_procedures: list[str] | None = None,
) -> None:
    """转换会重排 XML 空白与 .hdpl 过程顺序；严格核对未授权函数、接口与元数据。"""
    before = original.root.findall("procedure")
    after = candidate.root.findall("procedure")
    before_names = [item.get("name", "") for item in before]
    after_names = [item.get("name", "") for item in after]
    added = list(added_procedures or ())
    renamed = dict(renamed_procedures or {})
    iface = set(interface_procedures or ())
    body_auth = set(procedures or ())
    is_library = (original.root.find("library") is not None
                  and candidate.root.find("library") is not None)
    if (added or renamed or iface) and not is_library:
        raise ProtectionError("scope_mismatch", "仅全库统一密码保护的 .hdpl 支持 Procedure 新增、改名或接口调整")
    if (not (body_auth or added or renamed or iface)
            or len(before_names) != len(set(before_names))
            or len(after_names) != len(set(after_names))
            or candidate.semantic_warnings
            or any(item.locked for item in candidate.procedures)):
        raise ProtectionError("scope_mismatch", "候选的 Procedure 范围或可靠源码语义发生变化")
    if (original.root.attrib != candidate.root.attrib
            or [_semantic(item) for item in original.root if item.tag != "procedure"]
            != [_semantic(item) for item in candidate.root if item.tag != "procedure"]):
        raise ProtectionError("scope_mismatch", "文件元数据发生变化")
    before_set = set(before_names)
    if (len(added) != len(set(added))
            or any(name in before_set or name == "main" or not _IDENT.fullmatch(name) for name in added)
            or any(old not in before_set or new in before_set or old == new or new == "main"
                   or not _IDENT.fullmatch(new) for old, new in renamed.items())
            or len(set(renamed.values())) != len(renamed)
            or bool(set(added) & set(renamed.values()))):
        raise ProtectionError("scope_mismatch", "新增或改名 Procedure 授权声明无效或冲突")
    expected_names = [renamed.get(name, name) for name in before_names] + added
    expected_set = set(expected_names)
    if (not body_auth.issubset(expected_set)
            or not iface.issubset(expected_set)
            or (not is_library and after_names != expected_names)
            or (is_library and set(after_names) != expected_set)):
        raise ProtectionError("scope_mismatch", "候选的 Procedure 集合超出显式授权范围")
    before_map = {item.get("name", ""): item for item in before}
    after_map = {item.get("name", ""): item for item in after}
    for old_name in before_names:
        new_name = renamed.get(old_name, old_name)
        left, right = before_map[old_name], after_map[new_name]
        authorized_rename = old_name in renamed
        authorized_body = new_name in body_auth
        authorized_iface = new_name in iface
        if not (authorized_rename or authorized_body or authorized_iface):
            if _semantic(left) != _semantic(right):
                raise ProtectionError("scope_mismatch", "未授权 Procedure 发生变化")
            continue
        expected_attrib = dict(left.attrib)
        expected_attrib["name"] = new_name
        if right.attrib != expected_attrib:
            raise ProtectionError("scope_mismatch", "可见性或 Procedure 属性发生未授权变化")
        left_other = [_semantic(c) for c in left if c.tag not in ("interface", "body", "docu")]
        right_other = [_semantic(c) for c in right if c.tag not in ("interface", "body", "docu")]
        if left_other != right_other:
            raise ProtectionError("scope_mismatch", "Procedure 含未授权结构变化")
        left_body, right_body = left.find("body"), right.find("body")
        if not authorized_body and (
            (left_body is None) != (right_body is None)
            or (left_body is not None and right_body is not None
                and _semantic(left_body) != _semantic(right_body))
        ):
            raise ProtectionError("scope_mismatch", "未授权修改该 Procedure 正文")
        left_iface, right_iface = left.find("interface"), right.find("interface")
        if not authorized_iface and (
            (left_iface is None) != (right_iface is None)
            or (left_iface is not None and right_iface is not None
                and _semantic(left_iface) != _semantic(right_iface))
        ):
            raise ProtectionError("scope_mismatch", "未授权修改 Procedure 接口")
        left_doc, right_doc = left.find("docu"), right.find("docu")
        if (left_doc is None) != (right_doc is None):
            raise ProtectionError("scope_mismatch", "Procedure 文档结构发生变化")
        if left_doc is not None and right_doc is not None:
            expected_doc_id = new_name if authorized_rename else left_doc.get("id")
            if (right_doc.get("id") != expected_doc_id
                    or _docu_without_parameters(left_doc) != _docu_without_parameters(right_doc)):
                raise ProtectionError("scope_mismatch", "Procedure 文档元数据发生变化")
            if not authorized_iface:
                left_params = left_doc.find("parameters")
                right_params = right_doc.find("parameters")
                if ((left_params is None) != (right_params is None)
                        or (left_params is not None and right_params is not None
                            and _semantic(left_params) != _semantic(right_params))):
                    raise ProtectionError("scope_mismatch", "未授权修改 Procedure 参数文档")
    for added_name in added:
        proc_el = after_map[added_name]
        doc_el = proc_el.find("docu")
        if doc_el is not None and doc_el.get("id") not in (None, added_name):
            raise ProtectionError("scope_mismatch", "新增 Procedure 的 docu id 与名称不一致")


def _roundtrip_preserved(
    selected: SourceDocument, reopened: SourceDocument, *,
    is_library: bool, docu_params_normalized: set[str],
) -> None:
    """核对原密码重开结果与编辑候选一致；兼容实测基线 24.11.1.0 的 .hdpl 排序及变更接口参数文档同步行为。"""
    if reopened.semantic_warnings or any(item.locked for item in reopened.procedures):
        raise ProtectionError("reprotect_failed", "原密码重开后存在未解锁或不可靠语义")
    if (selected.root.attrib != reopened.root.attrib
            or [_semantic(item) for item in selected.root if item.tag != "procedure"]
            != [_semantic(item) for item in reopened.root if item.tag != "procedure"]):
        raise ProtectionError("reprotect_failed", "原密码重开后的文件元数据与编辑候选不同")
    left_procs = selected.root.findall("procedure")
    right_procs = reopened.root.findall("procedure")
    left_names = [item.get("name", "") for item in left_procs]
    right_names = [item.get("name", "") for item in right_procs]
    if ((not is_library and left_names != right_names)
            or (is_library and (set(left_names) != set(right_names)
                                or len(right_names) != len(set(right_names))))):
        raise ProtectionError("reprotect_failed", "原密码重开后的 Procedure 集合与编辑候选不同")
    left_map = {item.get("name", ""): item for item in left_procs}
    right_map = {item.get("name", ""): item for item in right_procs}
    for name in left_names:
        left, right = left_map[name], right_map[name]
        if left.attrib != right.attrib:
            raise ProtectionError("reprotect_failed", "原密码重开后的 Procedure 属性与编辑候选不同")
        left_non_doc = [_semantic(c) for c in left if c.tag != "docu"]
        right_non_doc = [_semantic(c) for c in right if c.tag != "docu"]
        if left_non_doc != right_non_doc:
            raise ProtectionError("reprotect_failed", "原密码重开后的正文或接口与编辑候选不同")
        left_doc, right_doc = left.find("docu"), right.find("docu")
        if name not in docu_params_normalized:
            if ((left_doc is None) != (right_doc is None)
                    or (left_doc is not None and right_doc is not None
                        and _semantic(left_doc) != _semantic(right_doc))):
                raise ProtectionError("reprotect_failed", "原密码重开后的文档元数据与编辑候选不同")
        else:
            if ((left_doc is None) != (right_doc is None)
                    or (left_doc is not None and right_doc is not None and (
                        left_doc.get("id") != right_doc.get("id")
                        or _docu_without_parameters(left_doc) != _docu_without_parameters(right_doc)))):
                raise ProtectionError("reprotect_failed", "原密码重开后的文档元数据与编辑候选不同")
            if right_doc is not None:
                iface_names = {par.get("name", "") for par in right.findall("interface/*/par")}
                right_pmap = _docu_parameters_map(right_doc)
                left_pmap = _docu_parameters_map(left_doc)
                if set(right_pmap) != iface_names:
                    raise ProtectionError("reprotect_failed", "原密码重开后的参数文档与接口不一致")
                for pname in set(left_pmap) & set(right_pmap):
                    if left_pmap[pname] != right_pmap[pname]:
                        raise ProtectionError("reprotect_failed", "原密码重开后的既有参数文档发生变化")


def _validate(candidate: Path, procedures: list[str], folder: Path,
              deadline: float, signal: Any, home: Path | None,
              halcon_bin: Path | None = None,
              runtime_python: Path | None = None) -> list[dict[str, Any]]:
    from halcon_mcp.runtime.contract import ValidateRequest
    from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig

    config = RuntimeWorkerConfig(python=runtime_python, home=home, halcon_bin=halcon_bin,
                                 runs_dir=folder / "validation/runs",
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
             check: str, deadline: float, signal: Any, *, protected: bool,
             halcon_version: str) -> dict[str, Any]:
    from halcon_mcp.writers.hdevelop import procedure_from_code, render

    if candidate.suffix.lower() == ".hdev":
        driver = candidate
    else:
        driver = folder / "verify.hdev"
        literal = candidate.as_posix().replace("'", "\\'")
        driver.write_text(render((procedure_from_code(
            "main", f"import '{literal}'\n{code}"),), halcon_version=halcon_version), encoding="utf-8")
    args = [str(binary / "hrun.exe"), "-b", "-P"]
    if not (candidate.suffix.lower() == ".hdev" and protected):
        args.append(f"--check={check}")
    args.append(str(driver))
    result = run_official(args, cwd=folder, env=_environment(folder, binary), deadline=deadline,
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


def _validate_authorized_path(
    raw_path: str, allowed_roots: tuple[Path, ...], *, require_file: bool, label: str,
) -> Path:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ProtectionError("invalid_argument", f"请提供有效的{label}")
    candidate = Path(raw_path).expanduser()
    if ".." in candidate.parts:
        raise ProtectionError("path_not_allowed", f"{label}不得包含父目录穿越")
    absolute = Path(os.path.abspath(candidate))
    if not absolute.anchor:
        raise ProtectionError("path_not_allowed", f"{label}路径无效")
    roots = allowed_roots or (Path(absolute.anchor),)
    try:
        return validate_child_path(roots, candidate, require_file=require_file)
    except UnsafePathError as exc:
        raise ProtectionError("path_not_allowed", f"{label}超出授权范围或存在重解析点") from exc


def _reprotect(binary: Path, target: Path, original: SourceDocument, baseline: SourceDocument,
               candidate: Path, candidate_sha: str, procedures: list[str],
               scope: list[str], password: str, folder: Path, code: str | None,
               check: str, deadline: float, signal: Any, home: Path | None,
               roots: tuple[Path, ...], candidate_paths: list[tuple[Path, str]], *,
               runtime_python: Path | None, halcon_version: str,
               added_procedures: list[str] | None = None,
               renamed_procedures: dict[str, str] | None = None,
               interface_procedures: list[str] | None = None) -> dict[str, Any]:
    added = list(added_procedures or ())
    renamed = dict(renamed_procedures or {})
    iface = list(interface_procedures or ())
    selected = _read(candidate)
    if selected.file_sha256 != candidate_sha:
        raise ProtectionError("file_changed", "临时编辑候选已变化")
    _preserved(baseline, selected, procedures, added_procedures=added,
               renamed_procedures=renamed, interface_procedures=iface)
    target_scope = [renamed.get(name, name) for name in scope] + added
    validate_procedures = list(dict.fromkeys([
        *procedures, *added, *renamed.values(), *iface,
    ]))
    is_library = target.suffix.lower() == ".hdpl"
    baseline_layout = _source_layout(target, baseline.raw, roots, deadline, signal)
    baseline_layout.check_candidate_dependencies(candidate)
    layout = _source_layout(target, selected.raw, roots, deadline, signal)
    snapshot = layout.copy(folder / "edited")
    validation = _validate(
        snapshot, validate_procedures, folder, deadline, signal, home, binary,
        runtime_python=runtime_python,
    )
    restored = layout.copy(folder / "protected", include_target=False)
    conversion = _convert(binary, snapshot, restored, folder, "protect", password, deadline, signal)
    protected = _read(restored)
    _layout(protected, target_scope, target.suffix.lower())
    reopened_path = layout.copy(folder / "reopened", include_target=False)
    reopen = _convert(binary, restored, reopened_path, folder, "unprotect", password,
                      deadline, signal, diagnose=False)
    reopened = _read(reopened_path)
    _roundtrip_preserved(
        selected, reopened, is_library=is_library,
        docu_params_normalized=set(iface) | set(added),
    )
    execution = _execute(
        binary, restored, folder, code, check, deadline, signal,
        protected=True, halcon_version=halcon_version,
    )
    reopened_execution = _execute(
        binary, reopened_path, folder, code, check, deadline, signal,
        protected=False, halcon_version=halcon_version,
    )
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
                              "candidate_sha256": candidate_sha,
                              "protection_scope": target_scope,
                              "previous_protection_scope": list(scope),
                              "validation": validation, "conversion": conversion, "reopen": reopen,
                              "execution": execution, "reopened_execution": reopened_execution}
    if added or renamed or iface:
        result["structural_changes"] = {
            "added_procedures": added,
            "renamed_procedures": renamed,
            "interface_procedures": iface,
        }
    # 明文与验证快照全部清理成功后，才让受保护候选进入正式路径。
    cleanup_source_paths([(folder / name, "tree") for name in
                          ("original", "unlocked-source", "plain", "edited", "reopened",
                           "validation", "checks", "profile", "diagnose")]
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
    added_procedures: list[str] | None = None,
    renamed_procedures: dict[str, str] | None = None,
    interface_procedures: list[str] | None = None,
    allowed_roots: tuple[Path, ...] = (), cancel_event: Any = None,
    home: Path | None = None, runtime_python: Path | None = None,
    halcon_bin: Path | None = None,
) -> dict[str, Any]:
    """使用本次密码创建明文副本，或核验候选并恢复保护后原子提交。"""
    if not password and action not in ("reprotect", "discard"):
        return {**error("password_required", "请用户提供本次授权密码"),
                "password_disclosure": PASSWORD_DISCLOSURE}
    folder: Path | None = None
    candidate: Path | None = None
    candidate_paths: list[tuple[Path, str]] = []
    result: dict[str, Any] = {}
    tool_receipt: dict[str, Any] | None = None
    keep_plain = False
    try:
        if (action not in ("unprotect", "reprotect", "discard")
                or not isinstance(expected_sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None
                or not isinstance(protection_scope, list)
                or not all(isinstance(name, str) for name in protection_scope)):
            raise ProtectionError("invalid_argument", "请提供操作、原件 SHA 和明确保护范围")
        target = _validate_authorized_path(
            path, allowed_roots, require_file=action == "unprotect", label="源码路径",
        )
        if target.suffix.lower() not in (".hdev", ".hdvp", ".hdpl"):
            raise ProtectionError("path_not_allowed", "请选择授权工程中的 .hdev、.hdvp 或 .hdpl 源码")
        if not isinstance(work_dir, str) or not work_dir.strip():
            raise ProtectionError("invalid_argument", "请提供有效的 work_dir")
        raw_work = Path(work_dir).expanduser()
        if ".." in raw_work.parts:
            raise ProtectionError("path_not_allowed", "work_dir 不得包含父目录穿越")
        work = Path(os.path.abspath(raw_work))
        if not work.anchor:
            raise ProtectionError("path_not_allowed", "work_dir 路径无效")
        try:
            validate_child_path(allowed_roots or (Path(work.anchor),), work / ".conversion-path-check",
                                require_file=False)
        except UnsafePathError as exc:
            raise ProtectionError("path_not_allowed", "work_dir 超出授权范围或存在重解析点") from exc
        if not work.is_dir():
            raise ProtectionError("path_not_allowed", "work_dir 须为用户授权的现有目录")
        added: list[str] = []
        renamed: dict[str, str] = {}
        iface: list[str] = []
        body_procedures: list[str] = []
        if action in ("reprotect", "discard"):
            if not isinstance(candidate_path, str) or not candidate_path:
                raise ProtectionError("invalid_argument", "请提供本次需清理的临时候选路径")
            raw_candidate = Path(candidate_path).expanduser()
            if ".." in raw_candidate.parts:
                raise ProtectionError("path_not_allowed", "临时候选路径不得包含父目录穿越")
            proposed = validate_child_path((work,), raw_candidate, require_file=False)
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
            if added_procedures is not None:
                if (not isinstance(added_procedures, list)
                        or not all(isinstance(n, str) and _IDENT.fullmatch(n) and n != "main"
                                   for n in added_procedures)
                        or len(set(added_procedures)) != len(added_procedures)):
                    raise ProtectionError("invalid_argument", "added_procedures 须为无重复的合法 Procedure 名称列表")
                added = list(added_procedures)
            if renamed_procedures is not None:
                if (not isinstance(renamed_procedures, dict)
                        or not all(isinstance(k, str) and isinstance(v, str)
                                   and _IDENT.fullmatch(k) and _IDENT.fullmatch(v)
                                   and k != v and v != "main"
                                   for k, v in renamed_procedures.items())
                        or len(set(renamed_procedures.values())) != len(renamed_procedures)):
                    raise ProtectionError("invalid_argument", "renamed_procedures 须为合法的 {旧名: 新名} 映射")
                renamed = dict(renamed_procedures)
            if interface_procedures is not None:
                if (not isinstance(interface_procedures, list)
                        or not all(isinstance(n, str) and _IDENT.fullmatch(n)
                                   for n in interface_procedures)
                        or len(set(interface_procedures)) != len(interface_procedures)):
                    raise ProtectionError("invalid_argument", "interface_procedures 须为无重复的合法 Procedure 名称列表")
                iface = list(interface_procedures)
            has_structural = bool(added or renamed or iface)
            if has_structural and target.suffix.lower() != ".hdpl":
                raise ProtectionError("unsupported_protection_layout",
                                      "仅全库统一密码保护的 .hdpl 支持 Procedure 新增、改名或接口调整")
            if procedures is not None:
                if (not isinstance(procedures, list)
                        or not all(isinstance(name, str) and name for name in procedures)
                        or len(set(procedures)) != len(procedures)):
                    raise ProtectionError("invalid_argument", "procedures 须为无重复的非空 Procedure 名称列表")
                body_procedures = list(procedures)
            if (not isinstance(candidate_sha256, str)
                    or re.fullmatch(r"[0-9a-f]{64}", candidate_sha256) is None
                    or (not body_procedures and not has_structural)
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
        from halcon_mcp.runtime.controller import RuntimeUnavailable, active_runtime_identity

        try:
            identity, active_bin = active_runtime_identity(
                python=runtime_python, home=home, halcon_bin=halcon_bin,
            )
        except RuntimeUnavailable as exc:
            raise ProtectionError("capability_unavailable", str(exc)) from exc
        binary, tool_receipt = _tools(active_bin, identity)
        if target.is_relative_to(binary.parent.parent) or work.is_relative_to(binary.parent.parent):
            raise ProtectionError("path_not_allowed", "请选择用户工程文件与授权工作目录")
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
            assert candidate is not None and candidate_sha256 is not None
            assert verification_check is not None
            result = _reprotect(binary, target, document, unlocked, candidate, candidate_sha256,
                                body_procedures, protection_scope, password, folder, verification_code,
                                verification_check, deadline, cancel_event, home, allowed_roots,
                                candidate_paths, runtime_python=runtime_python,
                                halcon_version=identity.native_version,
                                added_procedures=added,
                                renamed_procedures=renamed, interface_procedures=iface)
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
    except UnsafePathError:
        result = error("path_not_allowed", "路径超出授权范围或存在重解析点，原件保持不变")
    except (OSError, SourceError, ValueError):
        result = error("conversion_failed", "源码或官方转换不可用，原件保持不变")
    except Exception:  # noqa: BLE001 - Worker/第三方异常统一返回脱敏失败
        result = error("validation_failed", "独立验证未完成，原件保持不变")
    finally:
        paths: list[tuple[Path, str]] = []
        paths.extend(candidate_paths)
        if folder is not None:
            paths.extend([(folder / name, "tree") for name in ("profile", "original", "unlocked-source", "diagnose")]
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
    if tool_receipt is not None:
        result["tool"] = tool_receipt
    return result
