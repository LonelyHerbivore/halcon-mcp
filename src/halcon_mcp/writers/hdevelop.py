"""原生 HDevelop XML 生成器。

HALCON 的 ``.hdev`` / ``.hdvp`` / ``.hdpl`` 是 UTF-8 XML（本机官方示例实测）::

    <hdevelop file_version="1.2" halcon_version="20.11.0.0">
      <procedure name="main">
        <interface />
        <body>
          <l>read_image (Image, 'part')</l>
          <c>* 注释</c>
        </body>
        <docu id="main"><parameters /></docu>
      </procedure>
    </hdevelop>

关键事实（本机 ``hrun.exe -b -P`` 实测）：

- ``<l>`` 是语句行，``<c>`` 是注释行，且 ``<c>`` 的文本**必须**以 ``*`` 开头；
  不带 ``*`` 的 ``<c>`` 会被判为 ``invalid program line``。
- 纯文本文件改名成 ``.hdev`` 一律加载失败（``not a valid XML file``），
  本模块因此只生成 XML，绝不提供"纯文本直写"的旁路。
- 执行入口是名为 ``main`` 的 procedure；``.hdvp`` 存放单个可复用 procedure，``.hdpl`` 库包含
  多个可复用 procedure，并须带空的 ``<library />`` 标记。
- 一个语句一行：官方 916 个示例中 ``<l>`` 内没有换行，因此本生成器拒绝
  含换行的语句，而不是把它折行后静默改变语义。

生成结果是**确定性**的：同样的输入必然得到逐字节相同的输出（无时间戳、
无随机顺序、固定缩进与行尾）。这可让"重复生成"成为可断言的契约。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from halcon_mcp.versioning import (
    HalconVersion,
    parse_version,
    read_install_version,
    version_at_least_minimum,
)

DEFAULT_FILE_VERSION = "1.2"
XML_DECLARATION = "<?xml version='1.0' encoding='utf-8'?>\n"
INDENT = "  "

_IDENTIFIER = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_BASE_TYPES = ("ctrl", "iconic")
_DIRECTIONS = ("in", "out")
_BODY_KINDS = ("statement", "comment")


class HDevelopWriteError(ValueError):
    """生成参数不合法（会产出 HALCON 无法加载的文件）。

    ``location`` 是可选的定位说明（procedure / 语句序号），便于 CLI 直接报给
    Agent；不要把它塞进 XML，生成失败时文件根本不该落盘。
    """

    def __init__(self, message: str, *, location: str | None = None) -> None:
        super().__init__(message)
        self.location = location


def resolve_halcon_version(halcon_version: str | None = None, *, home: Path | None = None) -> str:
    """Resolve a source header from a selected install or local knowledge index."""
    explicit = parse_version(halcon_version) if halcon_version is not None else None
    if halcon_version is not None and (explicit is None or not version_at_least_minimum(explicit)):
        raise HDevelopWriteError(f"halcon_version 须为 20.11 或更高版本: {halcon_version!r}")

    from halcon_mcp.config import load_config

    config = load_config(home)
    runtime_version: HalconVersion | None = None
    try:
        receipt = json.loads(
            (config.home / "runtime" / "bootstrap-result.json").read_text(encoding="utf-8")
        )
        if isinstance(receipt, dict) and receipt.get("ok") and isinstance(receipt.get("native_version"), str):
            runtime_version = parse_version(receipt["native_version"])
            if runtime_version is None or not version_at_least_minimum(runtime_version):
                runtime_version = None
    except (OSError, ValueError):
        pass
    if runtime_version is not None:
        if explicit is not None and explicit.release != runtime_version.release:
            raise HDevelopWriteError(
                f"源码版本 {explicit} 与 Runtime 版本 {runtime_version} 不一致。"
            )
        return str(explicit or runtime_version)

    selected_bin = os.environ.get("HALCON_MCP_HALCON_BIN", "").strip()
    roots: list[Path] = []
    if selected_bin:
        roots.append(Path(selected_bin).parent.parent)
    env_root = os.environ.get("HALCONROOT", "").strip()
    if env_root:
        roots.append(Path(env_root))
    if config.halcon_root is not None:
        roots.append(config.halcon_root)
    explicit_roots = set(roots)
    from halcon_mcp.discovery import registry_candidates

    roots.extend(registry_candidates())
    root_versions: list[HalconVersion] = []
    for root in dict.fromkeys(roots):
        try:
            root_versions.append(read_install_version(root))
        except ValueError as exc:
            if root in explicit_roots:
                raise HDevelopWriteError(str(exc)) from exc
    if explicit is not None:
        if any(version.release == explicit.release for version in root_versions):
            return str(explicit)
        if root_versions:
            raise HDevelopWriteError(
                f"源码版本 {explicit} 与本机 HALCON Runtime 安装版本不一致。"
            )
        return str(explicit)
    if root_versions:
        return str(root_versions[0])

    try:
        from halcon_mcp.knowledge.publish import resolve_db_path
        from halcon_mcp.knowledge.query import KnowledgeBase

        knowledge = KnowledgeBase(resolve_db_path(config.db_path))
        try:
            knowledge.open()
            version_text = knowledge.halcon_version
        finally:
            knowledge.close()
        version = parse_version(version_text)
        if version is not None and version_at_least_minimum(version):
            return str(version)
    except Exception:
        pass
    raise HDevelopWriteError(
        "无法从 Runtime、HALCON 配置或本机知识索引确定版本；离线生成时请显式提供 --halcon-version。"
    )


@dataclass(frozen=True)
class Parameter:
    """procedure 接口参数。``base_type`` 只有 ctrl / iconic 两种。"""

    name: str
    base_type: str = "ctrl"
    direction: str = "in"
    dimension: int = 0

    def __post_init__(self) -> None:
        if not _IDENTIFIER.fullmatch(self.name):
            raise HDevelopWriteError(
                f"参数名必须是合法标识符（字母/下划线开头）: {self.name!r}"
            )
        if self.base_type not in _BASE_TYPES:
            raise HDevelopWriteError(
                f"base_type 必须是 {'/'.join(_BASE_TYPES)}: {self.base_type!r}"
            )
        if self.direction not in _DIRECTIONS:
            raise HDevelopWriteError(
                f"direction 必须是 {'/'.join(_DIRECTIONS)}: {self.direction!r}"
            )
        if self.dimension < 0:
            raise HDevelopWriteError(f"dimension 不能为负: {self.dimension}")


@dataclass(frozen=True)
class BodyItem:
    """一行程序内容：``kind="statement"`` 进 ``<l>``，``comment`` 进 ``<c>``。"""

    kind: str
    text: str

    def __post_init__(self) -> None:
        if self.kind not in _BODY_KINDS:
            raise HDevelopWriteError(
                f"kind 必须是 {'/'.join(_BODY_KINDS)}: {self.kind!r}"
            )


@dataclass(frozen=True)
class ProcedureSpec:
    """一个 procedure 的完整描述。"""

    name: str
    parameters: tuple[Parameter, ...] = ()
    body: tuple[BodyItem, ...] = ()

    def __post_init__(self) -> None:
        if not _IDENTIFIER.fullmatch(self.name):
            raise HDevelopWriteError(
                f"procedure 名必须是合法标识符（字母/下划线开头）: {self.name!r}"
            )
        seen: set[str] = set()
        for parameter in self.parameters:
            if parameter.name in seen:
                raise HDevelopWriteError(f"参数名重复: {parameter.name!r}")
            seen.add(parameter.name)


def procedure_from_code(name: str, code: str, parameters: Any = None) -> ProcedureSpec:
    """把单个 Procedure 的纯代码和接口转换为生成器模型，与文件类型规则分离。"""
    if parameters is not None and (not isinstance(parameters, list) or len(parameters) > 200):
        raise HDevelopWriteError("parameters 须为最多 200 项的接口列表")
    parsed: list[Parameter] = []
    for item in parameters or []:
        if not isinstance(item, dict) or set(item) - {"name", "base_type", "direction", "dimension"}:
            raise HDevelopWriteError("接口字段支持 name/base_type/direction/dimension")
        if not isinstance(item.get("name"), str):
            raise HDevelopWriteError("接口须提供字符串 name")
        if type(item.get("dimension", 0)) is not int:
            raise HDevelopWriteError("dimension 须为整数")
        if not isinstance(item.get("base_type", "ctrl"), str) or not isinstance(item.get("direction", "in"), str):
            raise HDevelopWriteError("base_type 与 direction 须为字符串")
        parsed.append(Parameter(**item))
    items: list[BodyItem] = []
    for number, line in enumerate(code.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        location = f"code 第 {number} 行"
        if not line.strip() or line.lstrip().startswith("*"):
            items.append(BodyItem("comment", line))
            continue
        quote: str | None = None
        brackets: list[str] = []
        escaped = False
        for char in line:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif quote:
                if char == quote:
                    quote = None
            elif char in ("'", '"'):
                quote = char
            elif char in "([":
                brackets.append(char)
            elif char in ")]" and (not brackets or brackets.pop() != {")": "(", "]": "["}[char]):
                raise HDevelopWriteError("括号未配对", location=location)
        # |Tuple| 可在行尾闭合长度表达式；其语义留给 HDevEngine 加载验证。
        if quote or brackets or escaped or line.rstrip().endswith((":=", ",", "\\", "+", "-", "*", "/", "=", "<", ">", "&")):
            raise HDevelopWriteError("请将完整语句写在同一物理行；多行或续行结构暂未支持", location=location)
        if line.lstrip().startswith("<") or re.match(r"\s*(?:procedure|endproc)\b", line):
            raise HDevelopWriteError("code 只接受单个 Procedure 的纯 HDevelop body", location=location)
        items.append(BodyItem("statement", line))
    return ProcedureSpec(name=name, parameters=tuple(parsed), body=tuple(items))


@dataclass
class _Sections:
    """按 HDevelop 的固定顺序分组的 interface 参数。"""

    iconic_in: list[Parameter] = field(default_factory=list)
    iconic_out: list[Parameter] = field(default_factory=list)
    ctrl_in: list[Parameter] = field(default_factory=list)
    ctrl_out: list[Parameter] = field(default_factory=list)


def _escape_text(value: str) -> str:
    """XML 文本节点转义（与 ElementTree 一致：& < >，引号在文本节点可留原样）。"""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_attr(value: str) -> str:
    return _escape_text(value).replace('"', "&quot;")


def _sections(parameters: tuple[Parameter, ...]) -> _Sections:
    grouped = _Sections()
    for parameter in parameters:
        target = {
            ("iconic", "in"): grouped.iconic_in,
            ("iconic", "out"): grouped.iconic_out,
            ("ctrl", "in"): grouped.ctrl_in,
            ("ctrl", "out"): grouped.ctrl_out,
        }[(parameter.base_type, parameter.direction)]
        target.append(parameter)
    return grouped


def _interface_lines(parameters: tuple[Parameter, ...], pad: str) -> list[str]:
    if not parameters:
        return [f"{pad}<interface />"]
    grouped = _sections(parameters)
    lines = [f"{pad}<interface>"]
    # 段顺序与官方 HDevelop 保存的 .hdvp 一致（detect_datacode.hdvp 实测）：
    # 输入对象 → 输出对象 → 输入控制 → 输出控制。段顺序不影响调用签名顺序，
    # 调用签名始终按 io, oo, ic, oc 展开，这里只是保持文件风格可预期。
    for tag, group in (
        ("io", grouped.iconic_in),
        ("oo", grouped.iconic_out),
        ("ic", grouped.ctrl_in),
        ("oc", grouped.ctrl_out),
    ):
        if not group:
            continue
        lines.append(f"{pad}{INDENT}<{tag}>")
        for parameter in group:
            lines.append(
                f"{pad}{INDENT}{INDENT}"
                f'<par name="{_escape_attr(parameter.name)}" '
                f'base_type="{parameter.base_type}" '
                f'dimension="{parameter.dimension}" />'
            )
        lines.append(f"{pad}{INDENT}</{tag}>")
    lines.append(f"{pad}</interface>")
    return lines


def _body_lines(
    procedure: ProcedureSpec, pad: str, *, preserve_source: bool = False,
) -> list[str]:
    if not procedure.body:
        return [f"{pad}<body />"]
    lines = [f"{pad}<body>"]
    for index, item in enumerate(procedure.body, start=1):
        location = f"{procedure.name} 第 {index} 行"
        if preserve_source:
            if "\n" in item.text or "\r" in item.text:
                raise HDevelopWriteError("源码条目须为单个物理行", location=location)
            if item.kind == "statement" and not item.text.strip():
                raise HDevelopWriteError("语句不能为空", location=location)
            if item.kind == "comment" and item.text.strip() and not item.text.lstrip().startswith("*"):
                raise HDevelopWriteError("非空注释须以 * 开头", location=location)
            tag = "l" if item.kind == "statement" else "c"
            lines.append(f"{pad}{INDENT}<{tag}>{_escape_text(item.text)}</{tag}>")
        elif item.kind == "statement":
            if "\n" in item.text or "\r" in item.text:
                # HALCON 允许单条语句折行（换行当空白），但无法从字符串区分
                # 「一条语句折行」与「两条语句写进同一 <l>」——后者会报
                # invalid program line。生成器宁可显式拒绝，保证产出必可加载。
                raise HDevelopWriteError(
                    "一条语句不能包含换行：请把折行合并成一行，"
                    "多条语句请拆成多个 statements 条目",
                    location=location,
                )
            text = item.text.strip()
            if not text:
                raise HDevelopWriteError("语句不能为空", location=location)
            lines.append(f"{pad}{INDENT}<l>{_escape_text(text)}</l>")
        else:
            # 注释：去掉调用方可能自带的星号前缀，统一由生成器加 "* "，
            # 空注释渲染成 "*"（HDevelop 允许，且与官方示例的空白注释一致）。
            body = item.text.replace("\r\n", "\n").replace("\r", "\n")
            for raw in body.split("\n"):
                content = raw.strip()
                while content.startswith("*"):
                    content = content[1:].lstrip()
                rendered = f"* {content}" if content else "*"
                lines.append(f"{pad}{INDENT}<c>{_escape_text(rendered)}</c>")
    lines.append(f"{pad}</body>")
    return lines


def _procedure_lines(procedure: ProcedureSpec, *, preserve_source: bool = False) -> list[str]:
    pad = INDENT
    lines = [f'{pad}<procedure name="{_escape_attr(procedure.name)}">']
    lines.extend(_interface_lines(procedure.parameters, pad + INDENT))
    lines.extend(_body_lines(procedure, pad + INDENT, preserve_source=preserve_source))
    lines.append(f"{pad}{INDENT}<docu id=\"{_escape_attr(procedure.name)}\">")
    if procedure.parameters:
        lines.append(f"{pad}{INDENT}{INDENT}<parameters>")
        for parameter in procedure.parameters:
            lines.append(
                f"{pad}{INDENT}{INDENT}{INDENT}"
                f'<parameter id="{_escape_attr(parameter.name)}" />'
            )
        lines.append(f"{pad}{INDENT}{INDENT}</parameters>")
    else:
        lines.append(f"{pad}{INDENT}{INDENT}<parameters />")
    lines.extend([f"{pad}{INDENT}</docu>", f"{pad}</procedure>"])
    return lines


def render(
    procedures: tuple[ProcedureSpec, ...],
    *,
    halcon_version: str | None = None,
    file_version: str = DEFAULT_FILE_VERSION,
    preserve_source: bool = False,
    library: bool = False,
) -> str:
    """渲染完整 HDevelop 文本；library=True 时生成原生 .hdpl 标记。"""
    if not procedures:
        raise HDevelopWriteError("至少需要一个 procedure")
    halcon_version = resolve_halcon_version(halcon_version)
    # 重名 procedure 必须在渲染阶段（也就是写盘之前）拒绝：否则会先落一个
    # 结构错误的文件、再靠校验器报错，留下需要人工清理的垃圾。
    seen: set[str] = set()
    for procedure in procedures:
        if procedure.name in seen:
            raise HDevelopWriteError(
                f"procedure 重名: {procedure.name}；同一个文件内 procedure 名必须唯一",
                location=procedure.name,
            )
        seen.add(procedure.name)
    for version in (halcon_version, file_version):
        if not re.match(r"^\d+\.\d+(?:\.\d+)*$", version):
            raise HDevelopWriteError(f"版本号格式不合法: {version!r}")
    lines = [XML_DECLARATION.rstrip("\n")]
    lines.append(
        f'<hdevelop file_version="{_escape_attr(file_version)}" '
        f'halcon_version="{_escape_attr(halcon_version)}">'
    )
    if library:
        lines.append(f"{INDENT}<library />")
    for procedure in procedures:
        lines.extend(_procedure_lines(procedure, preserve_source=preserve_source))
    lines.append("</hdevelop>")
    return "\n".join(lines) + "\n"


def render_program(
    *,
    statements: tuple[str, ...] = (),
    comments: tuple[str, ...] = (),
    procedure_name: str = "main",
    extra_procedures: tuple[ProcedureSpec, ...] = (),
    halcon_version: str | None = None,
    file_version: str = DEFAULT_FILE_VERSION,
) -> str:
    """生成一个可直接由 ``hrun`` 执行的脚本（含 ``main``）。"""
    body = tuple(BodyItem("comment", text) for text in comments) + tuple(
        BodyItem("statement", text) for text in statements
    )
    main = ProcedureSpec(name=procedure_name, body=body)
    return render(
        (main, *extra_procedures),
        halcon_version=halcon_version,
        file_version=file_version,
    )


def render_procedure(
    spec: ProcedureSpec,
    *,
    halcon_version: str | None = None,
    file_version: str = DEFAULT_FILE_VERSION,
) -> str:
    """生成 ``.hdvp``：单个 procedure，不含 ``main``，供 ``import`` 或 ``-p`` 引用。"""
    if spec.name == "main":
        raise HDevelopWriteError(
            "独立的 .hdvp 不应命名为 main；主程序请用 render_program() 写入 .hdev"
        )
    return render((spec,), halcon_version=halcon_version, file_version=file_version)


def render_verification_driver(
    library_filename: str,
    *,
    halcon_version: str | None = None,
) -> str:
    """生成验证 ``.hdvp`` 用的 driver ``.hdev``：``import`` + 真实调用。

    两条本机实测事实决定了这个形态：

    1. HALCON 的外部过程调用名是**库文件的主文件名**（stem），不是文件内部的
       ``<procedure name>``；所以 driver 里调用 ``<stem> ()``，同时要求
       ``.hdvp`` 的 procedure 名与文件名一致（CLI 已强制）。
    2. 只 ``import`` 不会解析库里的 body——库内有非法语句时 import 仍返回 0；
       必须真的调用一次，HALCON 才会报错。因此 driver 不能只 import。

    骨架 procedure 没有参数，driver 用无参调用；有参数时请自行补实参。
    """
    stem = Path(library_filename).name
    if stem.lower().endswith(".hdvp"):
        stem = stem[: -len(".hdvp")]
    if not stem:
        raise HDevelopWriteError(f"库文件名不合法: {library_filename!r}")
    library = Path(library_filename).name
    return render_program(
        statements=(
            f"import '{library}'",
            f"{stem} ()",
        ),
        comments=(
            f"验证 driver：import {library} 后真实调用 {stem} ()。",
            "import 只登记文件、不解析 body，必须调用一次才能暴露库内语句错误。",
            "本文件由 `halcon-mcp hdev new` 生成，仅用于验证，可随时删除。",
        ),
        halcon_version=halcon_version,
    )


def minimal_program(
    *,
    halcon_version: str | None = None,
    extra_procedures: tuple[ProcedureSpec, ...] = (),
) -> str:
    """最小可加载脚本：只做 ``dev_update_off`` / ``dev_update_on`` 与一句注释。

    这里刻意不调用任何需要图像或窗口的算子，保证在无 GUI、无样例图的机器上
    也能通过 ``hrun -b -P`` 的严格加载检查。需要先建好 procedure 骨架时，
    用 ``extra_procedures`` 一并写入同一文件（同文件多 procedure 已实测可加载）。
    """
    return render_program(
        statements=("dev_update_off ()", "dev_update_on ()"),
        comments=("HALCON 最小脚本骨架：先确认它可加载，再逐步扩展算法。",),
        extra_procedures=extra_procedures,
        halcon_version=halcon_version,
    )


def write_source(path: Path, text: str, *, overwrite: bool = False) -> Path:
    """以 UTF-8（无 BOM）+ LF 写盘；``overwrite=False`` 时拒绝覆盖已有文件。"""
    if path.exists() and not overwrite:
        raise HDevelopWriteError(f"目标文件已存在: {path}（需要覆盖请显式指定）")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path


__all__ = [
    "DEFAULT_FILE_VERSION",
    "BodyItem",
    "HDevelopWriteError",
    "Parameter",
    "ProcedureSpec",
    "minimal_program",
    "procedure_from_code",
    "render",
    "render_procedure",
    "render_program",
    "render_verification_driver",
    "resolve_halcon_version",
    "write_source",
]
