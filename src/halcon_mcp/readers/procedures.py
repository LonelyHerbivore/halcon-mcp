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

版式（实测基线 24.11.1.0，``<HALCONROOT>/procedures/general/disp_message.hdvp``）：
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
    # <interface> 里的分组：io/oo 是对象参数，ic/oc 是控制参数。
    group: str = ""

    @property
    def direction(self) -> str:
        """``io``/``oo`` 是对象参数；其余按 ``base_type`` 判定控制参数。"""
        if self.group in ("io", "oo"):
            return "object"
        return "control" if self.base_type == "ctrl" else "object"

    @property
    def is_output(self) -> bool:
        return self.group in ("oo", "oc")


@dataclass(frozen=True)
class ProcedureDoc:
    name: str
    # 相对 procedures 根的第一层目录，用于定位库文件（general/dl/templates）。
    library: str
    # 官方 <docu><library>，如 "MVTec Standard Procedures"；缺失时为 None。
    official_library: str | None
    path: Path
    rel_path: str
    halcon_version: str | None
    # 按官方 <interface> 的文档顺序保留全部四组：对象输入 <io>、对象输出 <oo>、
    # 控制输入 <ic>、控制输出 <oc>。只读 ic/oc 会丢掉对象参数（实测基线 24.11.1.0，
    # 66 个 procedure 有 <io>、47 个有 <oo>），拼出的 call_form 参数个数就是错的。
    params: tuple[ProcedureParam, ...]
    summary: str

    def signature(self) -> str:
        """按 HDevelop 的 procedure 调用形式拼出 ``name (p1, p2, ...)``。

        procedure 与算子不同：HDevelop 里是**平铺**参数列表，没有 ``In : Out``
        分隔（官方 <docu><example> 与库内真实调用均为平铺）。顺序取
        ``<interface>`` 子元素的文档顺序，不自行重排。
        """
        return f"{self.name} ({', '.join(param.name for param in self.params)})"


# <interface> 子元素 → 参数方向。HDevelop 的 procedure 调用是平铺参数列表，
# 分组只为让调用方知道哪些是对象、哪些是控制值。
_INTERFACE_GROUPS = ("io", "oo", "ic", "oc")


def _params(interface: ET.Element | None) -> tuple[ProcedureParam, ...]:
    """按 ``<interface>`` 的文档顺序读出全部参数（含对象参数）。"""
    if interface is None:
        return ()
    params: list[ProcedureParam] = []
    for container in interface:
        if container.tag not in _INTERFACE_GROUPS:
            continue
        for node in container.findall("par"):
            name = (node.get("name") or "").strip()
            if not name:
                continue
            params.append(
                ProcedureParam(
                    name=name,
                    base_type=node.get("base_type") or "",
                    dimension=node.get("dimension") or "0",
                    group=container.tag,
                )
            )
    return tuple(params)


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
        docu = node.find("docu")
        docs.append(
            ProcedureDoc(
                name=name,
                library=library,
                official_library=_official_library(docu),
                path=path,
                rel_path=rel_path,
                halcon_version=version,
                params=_params(interface),
                summary=_summary(node),
            )
        )
    return docs


def _official_library(docu: ET.Element | None) -> str | None:
    """官方 ``<docu><library>``（如 "MVTec Standard Procedures"）；无则 None。

    目录名只是安装布局（general/dl/templates），不是官方库名，两者不能混用。
    """
    if docu is None:
        return None
    text = (docu.findtext("library") or "").strip()
    return text or None


def _summary(node: ET.Element, max_chars: int = 400) -> str:
    """procedure 说明：**优先**取官方 ``<docu>`` 的 short/abstract。

    实测基线 24.11.1.0 中的 444/444 个 procedure 都有 ``<docu>``，其中 334 个有 abstract、
    short 更全；而 ``<body>`` 开头的注释只是实现备注（62 个 procedure 的 body
    首节点根本不是注释，取出来的人话会变成 "Make sure, ImageDir ends with ..."
    这类实现细节）。因此 docu 有内容时不再回退到 body 注释。
    """
    docu = node.find("docu")
    if docu is not None:
        for tag in ("short", "abstract"):
            for element in docu.findall(tag):
                text = " ".join((element.text or "").split())
                if text:
                    return text[:max_chars]
    return _body_comment_summary(node, max_chars=max_chars)


def _body_comment_summary(node: ET.Element, max_chars: int = 400) -> str:
    """仅在缺少 ``<docu>`` 时兜底：取正文开头的连续注释。"""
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
