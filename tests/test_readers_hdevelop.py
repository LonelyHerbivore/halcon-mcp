"""HDevelop 源文件解析：procedure 展平行号、注释与算子提取。

合成样本，不引用 MVTec 原始示例全文。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from halcon_mcp.readers.hdevelop import HDevelopParseError, read_hdevelop

SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<hdevelop file_version="1.2" halcon_version="24.11.1.0">
<procedure name="main">
<interface/>
<body>
<c>* Example: threshold demo</c>
<c>* Second comment line</c>
<c>* **********</c>
<l>read_image (Image, 'part')</l>
<l>threshold (Image, Region, 128, 255)</l>
<l>dev_display (Region)</l>
</body>
<docu id="main"><parameters/></docu>
</procedure>
<procedure name="helper">
<body>
<c>* helper</c>
<l>return ()</l>
</body>
</procedure>
</hdevelop>
"""


def _write(tmp: Path, text: str = SAMPLE) -> Path:
    path = tmp / "sample.hdev"
    path.write_text(text, encoding="utf-8")
    return path


def test_reads_version_and_procedures(workdir: Path) -> None:
    parsed = read_hdevelop(_write(workdir))
    assert parsed.halcon_version == "24.11.1.0"
    assert parsed.file_version == "1.2"
    assert [proc.name for proc in parsed.procedures] == ["main", "helper"]


def test_flattened_line_numbering_across_procedures(workdir: Path) -> None:
    parsed = read_hdevelop(_write(workdir))
    numbers = [line.number for line in parsed.lines]
    assert numbers == list(range(1, 9))
    # 第二个 procedure 从 7 继续，证明是按文档顺序展平而不是每个 procedure 重置。
    assert parsed.lines[6].procedure == "helper"
    assert parsed.procedures[0].line_numbers == (1, 2, 3, 4, 5, 6)
    assert parsed.procedures[1].line_numbers == (7, 8)


def test_comments_and_statements_are_distinguished(workdir: Path) -> None:
    parsed = read_hdevelop(_write(workdir))
    assert [line.kind for line in parsed.lines[:3]] == ["comment"] * 3
    assert parsed.lines[3].kind == "statement"
    assert parsed.lines[3].text.startswith("read_image")


def test_operators_excludes_keywords_and_procedure_calls(workdir: Path) -> None:
    parsed = read_hdevelop(_write(workdir))
    ops = parsed.operators()
    assert "read_image" in ops
    assert "threshold" in ops
    assert "dev_display" in ops
    # `return ()` 是关键字而非算子
    assert "return" not in ops


def test_comment_summary_skips_banner(workdir: Path) -> None:
    parsed = read_hdevelop(_write(workdir))
    summary = parsed.comment_summary()
    assert summary.startswith("Example: threshold demo")
    assert "****" not in summary


def test_non_xml_file_raises(workdir: Path) -> None:
    path = workdir / "bad.hdev"
    path.write_text("not xml at all", encoding="utf-8")
    with pytest.raises(HDevelopParseError):
        read_hdevelop(path)


def test_wrong_root_element_raises(workdir: Path) -> None:
    path = workdir / "wrong.hdev"
    path.write_text("<?xml version='1.0'?><root/>", encoding="utf-8")
    with pytest.raises(HDevelopParseError):
        read_hdevelop(path)


def test_missing_file_raises(workdir: Path) -> None:
    with pytest.raises(HDevelopParseError):
        read_hdevelop(workdir / "missing.hdev")


def test_physical_line_numbers_map_to_xml_lines(workdir: Path) -> None:
    """除展平行号外还要给出物理行号，否则无法按原文件核对。"""
    path = _write(workdir)
    parsed = read_hdevelop(path)
    raw_lines = path.read_text(encoding="utf-8").splitlines()
    # 展平第 1 行是第 6 个物理行（`<c>* Example...`），逐个按文本核对。
    for line in parsed.lines:
        assert line.physical_line is not None
        assert line.text in raw_lines[line.physical_line - 1]
    # 第二个 procedure 的元素也要映射到各自的物理行，不能整体后移。
    helper = [line for line in parsed.lines if line.procedure == "helper"]
    assert len({line.physical_line for line in helper}) == len(helper)
