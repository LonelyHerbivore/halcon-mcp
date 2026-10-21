"""CLI 骨架测试：stdout 不得被诊断文本污染。"""

from __future__ import annotations

import pytest

from halcon_mcp.cli.main import build_parser, main


@pytest.mark.parametrize("command", ["init", "doctor", "serve", "index update"])
def test_unimplemented_commands_exit_nonzero_on_stderr(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = main(command.split())
    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == "", "MCP 进程的 stdout 只能包含协议消息"
    assert "not implemented yet" in captured.err


def test_parser_requires_command() -> None:
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args([])
    assert exc.value.code == 2


def test_index_requires_known_action() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["index", "rebuild-everything"])
