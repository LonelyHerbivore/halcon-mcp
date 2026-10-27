"""官方 HDevelop Procedure 库（``<HALCONROOT>/procedures``）解析。

为什么单独一层
--------------
M13 的复盘问题是「官方算子与 Procedure 混淆」：``disp_message``、``dev_update_off``
这类名字看起来像算子，实际是 MVTec 随安装提供的 **HDevelop procedure 库成员**，
没有 Operator Reference 页面，也没有 ``get_operator`` 意义上的签名。把它们当成
算子返回任何签名都是编造；把它们一律说成「不存在」又会让 Agent 反复试错。

因此本模块只做一件只读的事：确认某个名字**是否是当前安装里的官方 procedure**，
并给出它来自哪个库文件、参数表与来源路径。签署名一律取自 ``<interface>`` 里的
``<par>`` 列表，不推测类型、不补默认值。

版式（HALCON 24.11 实测，``F:\\Halcon24\\...\\procedures\\general\\disp_message.hdvp``）：
``<procedure name="…"><interface><ic><par name=… base_type=… dimension=…/></ic>``
``<oc>…</oc></interface><body>…``。``.hdpl`` 是库文件，一个文件里可以有多个
``<procedure>``。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

PROCEDURE_SUFFIXES = (".hdvp", ".hdpl")


class ProcedureParseError(Exception):
    """文件不是可解析的 HDevelop procedure 文件。"""


@dataclass(frozen=True)
class ProcedureParam:
    name: str
    base_type: str
    dimension: str

    @property
    def direction(self) -> str:
        """``ctrl`` 是控制参数；其余（iconic/object）按 HALCON 惯例视为对象。"""
        return "control" if self.base_type == "ctrl" else "object"


@dataclass(frozen=True)
class ProcedureDoc:
    name: str
    library: str
    path: Path
    rel_path: str
    halcon_version: str | None
    input_params: tuple[ProcedureParam, ...]
    output_params: tuple[ProcedureParam, ...]
    summary: str

    def signature(self) -> str:
        """按 HDevelop 显示习惯拼出调用形式：``name (In : Out)``。

        只有**名字与方向**来自官方文件；参数类型不在此拼装，避免把
        ``base_type`` 之外的信息当成官方签名。
        """
        inputs = ", ".join(param.name for param in self.input_params)
        outputs = ", ".join(param.name for param in self.output_params)
        return f"{self.name} ({inputs} : {outputs})"


def _params(container: ET.Element | None) -> tuple[ProcedureParam, ...]:
    if container is None:
        return ()
    return tuple(
        ProcedureParam(
            name=node.get("name") or "",
            base_type=node.get("base_type") or "",
            dimension=node.get("dimension") or "0",
        )
        for node in container.findall("par")
        if (node.get("name") or "").strip()
    )


def parse_procedure_file(path: Path, *, root: Path | None = None) -> list[ProcedureDoc]:
    """解析一个 ``.hdvp``/``.hdpl``，返回其中全部 procedure。

    只接受以 ``<hdevelop>`` 为根的 XML；纯文本或坏 XML 抛
    :class:`ProcedureParseError`，由调用方计入构建失败而不是静默忽略。
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ProcedureParseError(f"无法读取 {path}: {exc}") from exc
    try:
        document = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ProcedureParseError(f"不是有效的 HDevelop XML: {path}: {exc}") from exc
    if document.tag != "hdevelop":
        raise ProcedureParseError(f"根元素不是 <hdevelop>: {path}")

    base = root if root is not None else path.parent
    try:
        rel_path = path.relative_to(base).as_posix()
    except ValueError:
        rel_path = path.name
    # 库名取相对 procedures 根的第一层目录（本机为 general/dl/templates）。
    library = rel_path.split("/", 1)[0] if "/" in rel_path else path.parent.name

    version = document.get("halcon_version")
    docs: list[ProcedureDoc] = []
    for node in document.findall("procedure"):
        name = (node.get("name") or "").strip()
        if not name:
            continue
        interface = node.find("interface")
        docs.append(
            ProcedureDoc(
                name=name,
                library=library,
                path=path,
                rel_path=rel_path,
                halcon_version=version,
                input_params=_params(interface.find("ic") if interface is not None else None),
                output_params=_params(interface.find("oc") if interface is not None else None),
                summary=_summary(node),
            )
        )
    return docs


def _summary(node: ET.Element, max_chars: int = 400) -> str:
    """取 procedure 正文开头的连续注释作为说明（官方库的惯例）。

    只读 ``<body>`` 的前若干 ``<c>``；遇到第一条 ``<l>`` 即停，避免把整段
    实现注释当成摘要。
    """
    body = node.find("body")
    if body is None:
        return ""
    parts: list[str] = []
    for child in body:
        if child.tag != "c":
            if parts:
                break
            continue
        text = (child.text or "").lstrip("*").strip()
        if text.startswith("****"):
            continue
        if text:
            parts.append(text)
        if sum(len(part) + 1 for part in parts) > max_chars:
            break
    return " ".join(parts)[:max_chars].strip()
