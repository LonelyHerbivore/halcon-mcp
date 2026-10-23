"""M7：CLI `halcon-mcp hdev new|check` 的契约。

`new` 生成最小可加载脚本，`check` 给出物理行 + body 行的错误定位。
两者都不执行 HALCON；真实加载由 scripts/e2e_real_halcon.py 的 T7-2 负责。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from halcon_mcp.cli.main import main
from halcon_mcp.readers.hdevelop import read_hdevelop
from halcon_mcp.writers.validate import validate_file


def test_new_writes_loadable_skeleton(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = workdir / "coins.hdev"
    assert main(["hdev", "new", str(out)]) == 0
    captured = capsys.readouterr()
    assert captured.out == "", "非 --json 模式不往 stdout 写内容"
    assert "hrun.exe -b -P" in captured.err
    assert "未真实运行过就不要声称" in captured.err

    parsed = read_hdevelop(out)
    assert parsed.procedures[0].name == "main"
    assert validate_file(out, require_main=True).ok is True
    assert not out.read_bytes().startswith(b"\xef\xbb\xbf")


def test_new_json_reports_kind_and_verification_command(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = workdir / "coins.hdev"
    assert main(["hdev", "new", str(out), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["kind"] == "hdev"
    assert payload["procedures"] == ["main"]
    assert payload["verification_command"].startswith("hrun.exe -b -P")
    assert payload["bytes"] > 0


def test_new_refuses_overwrite_without_flag(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = workdir / "coins.hdev"
    assert main(["hdev", "new", str(out)]) == 0
    capsys.readouterr()
    assert main(["hdev", "new", str(out)]) == 1
    assert "已存在" in capsys.readouterr().err
    assert main(["hdev", "new", str(out), "--overwrite"]) == 0


def test_new_repeated_generation_is_byte_identical(workdir: Path) -> None:
    out = workdir / "a.hdev"
    assert main(["hdev", "new", str(out)]) == 0
    first = out.read_bytes()
    assert main(["hdev", "new", str(out), "--overwrite"]) == 0
    assert out.read_bytes() == first


def test_new_extra_procedure_lands_in_same_file(workdir: Path) -> None:
    out = workdir / "with_helper.hdev"
    assert main(["hdev", "new", str(out), "--procedure", "helper"]) == 0
    names = [proc.name for proc in read_hdevelop(out).procedures]
    assert names == ["main", "helper"]


def test_new_hdvp_requires_exactly_one_procedure(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = workdir / "lib.hdvp"
    assert main(["hdev", "new", str(out)]) == 2
    assert "必须用 --procedure" in capsys.readouterr().err

    assert main(["hdev", "new", str(out), "--procedure", "a", "--procedure", "b"]) == 2
    capsys.readouterr()

    assert main(["hdev", "new", str(out), "--procedure", "lib"]) == 0
    payload = json.loads(
        _run_json(workdir, ["hdev", "new", str(workdir / "lib2.hdvp"), "--procedure", "lib2"])
    )
    assert payload["kind"] == "hdvp"


def test_new_hdvp_never_suggests_running_library_directly(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """D2 回归：`.hdvp` 不能被 hrun 直接运行，提示必须给出可行验证方式。"""
    out = workdir / "count_bright.hdvp"
    assert main(["hdev", "new", str(out), "--procedure", "count_bright"]) == 0
    err = capsys.readouterr().err
    assert "不能被 hrun 直接运行" in err
    # 不得把 `hrun.exe -b -P "<lib>.hdvp"` 当成验证命令输出。
    assert 'hrun.exe -b -P "count_bright.hdvp"' not in err
    assert "import" in err


def test_new_hdvp_with_verify_driver_emits_runnable_driver(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = workdir / "count_bright.hdvp"
    driver = workdir / "count_bright_verify.hdev"
    assert (
        main(
            [
                "hdev",
                "new",
                str(out),
                "--procedure",
                "count_bright",
                "--verify-driver",
                "--json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["driver_path"] == str(driver)
    assert payload["verification_command"] == f'hrun.exe -b -P "{driver}"'
    assert "库文件" in payload["verification_note"]

    assert driver.is_file()
    parsed = read_hdevelop(driver)
    texts = [line.text for line in parsed.lines if not line.is_comment]
    assert texts == ["import 'count_bright.hdvp'", "count_bright ()"]
    assert validate_file(driver, require_main=True).ok is True


def test_check_hdvp_suggests_driver_not_direct_run(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lib = workdir / "foo.hdvp"
    assert main(["hdev", "new", str(lib), "--procedure", "foo"]) == 0
    capsys.readouterr()
    assert main(["hdev", "check", str(lib)]) == 0
    err = capsys.readouterr().err
    assert "不能被直接运行" in err
    assert 'hrun.exe -b -P "foo.hdvp"' not in err
    assert "foo_verify.hdev" in err


def test_new_rejects_duplicate_procedure_without_writing_file(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """D3 回归：重名 procedure 必须在写盘前拒绝，不留半成品文件。"""
    out = workdir / "dup.hdev"
    assert main(["hdev", "new", str(out), "--procedure", "helper", "--procedure", "helper"]) == 1
    assert "重名" in capsys.readouterr().err
    assert not out.exists(), "生成失败时不得留下文件"

    other = workdir / "dup_main.hdev"
    assert main(["hdev", "new", str(other), "--procedure", "main"]) == 1
    assert "重名" in capsys.readouterr().err
    assert not other.exists()


def _run_json(workdir: Path, argv: list[str]) -> str:
    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        assert main([*argv, "--json"]) == 0
    return buffer.getvalue()


def test_new_uses_explicit_halcon_version(workdir: Path) -> None:
    out = workdir / "v.hdev"
    assert main(["hdev", "new", str(out), "--halcon-version", "24.11.1.0"]) == 0
    assert read_hdevelop(out).halcon_version == "24.11.1.0"


def test_check_reports_plain_text_as_not_xml(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = workdir / "fake.hdev"
    fake.write_text("read_image (Image, 'part')\n", encoding="utf-8")
    assert main(["hdev", "check", str(fake)]) == 1
    err = capsys.readouterr().err
    assert "not_xml" in err
    assert "not a valid XML file" in err


def test_check_reports_physical_line_for_broken_xml(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = workdir / "broken.hdev"
    broken.write_text("<hdevelop>\n  <procedure name='main'>\n</hdevelop>\n", encoding="utf-8")
    assert main(["hdev", "check", str(broken), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    error = payload["errors"][0]
    assert error["code"] == "xml_parse_error"
    assert error["physical_line"] is not None
    assert "physical_line=" in error["location"]


def test_check_reports_body_line_for_comment_without_star(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = workdir / "nostar.hdev"
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '  <procedure name="main"><interface /><body>\n'
        "    <c>没有星号</c>\n"
        "  </body><docu id=\"main\"><parameters /></docu></procedure>\n"
        "</hdevelop>\n",
        encoding="utf-8",
    )
    assert main(["hdev", "check", str(path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    error = payload["errors"][0]
    assert error["code"] == "comment_without_star"
    assert error["body_line"] == 1
    assert error["physical_line"] == 4


def test_check_require_main_flags_library_file(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lib = workdir / "lib.hdvp"
    assert main(["hdev", "new", str(lib), "--procedure", "helper"]) == 0
    capsys.readouterr()
    # .hdvp 是库文件：不要求 main
    assert main(["hdev", "check", str(lib)]) == 0
    # 但若被当成可执行脚本检查，则必须报缺失 main
    assert main(["hdev", "check", str(lib), "--require-main"]) == 1
    assert "missing_main" in capsys.readouterr().err


def test_check_passes_on_generated_file(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = workdir / "ok.hdev"
    assert main(["hdev", "new", str(out)]) == 0
    capsys.readouterr()
    assert main(["hdev", "check", str(out), "--require-main"]) == 0
    err = capsys.readouterr().err
    assert "结构检查通过" in err
    # 必须明确区分「结构通过」与「HALCON 真的跑过」。
    assert "不等于 HALCON 能执行" in err
