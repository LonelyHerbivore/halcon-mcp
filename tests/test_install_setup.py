"""M5：安装后初始化（setup）与手动接入命令契约。

不运行 Setup.exe、不安装软件、不访问真实 HALCON 或注册表：全部使用合成
HALCON 树与临时安装根，验证初始化、升级保留配置、失败降级与命令文本。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from halcon_mcp.cli.main import main
from halcon_mcp.config import load_config
from halcon_mcp.install import client_commands, run_setup, verify_index
from halcon_mcp.knowledge.publish import resolve_db_path
from tests.test_knowledge_index import _build_tree


def _config(workdir: Path):
    home = workdir / "home"
    return load_config(home).with_home(home)


def _examples(workdir: Path) -> Path:
    return workdir / "AppData" / "examples"


def test_setup_discovers_halcon_writes_config_and_builds_index(workdir: Path) -> None:
    halcon = _build_tree(workdir)
    config = _config(workdir)

    result = run_setup(
        config, explicit_root=halcon, explicit_examples=_examples(workdir), scan_registry=False
    )

    assert result.ok, result.errors
    assert result.config_written is True
    assert config.config_path.is_file()
    assert config.config_path.read_text(encoding="utf-8").count("root =") == 1
    assert result.halcon_version == "24.11.1.0"
    assert result.stats is not None and result.stats.operators == 2
    assert result.verify["ok"] is True
    assert resolve_db_path(config.db_path).is_file()


def test_setup_prints_manual_client_commands_without_running_them(workdir: Path) -> None:
    halcon = _build_tree(workdir)
    config = _config(workdir)
    result = run_setup(
        config, explicit_root=halcon, explicit_examples=_examples(workdir), scan_registry=False
    )

    commands = {(item.client, item.server): item.command for item in result.commands}
    # 两个 Agent × 两个 MCP = 四条命令；Knowledge 与 Runtime 各自独立条目。
    assert set(commands) == {
        ("codex", "halcon"),
        ("codex", "halcon-runtime"),
        ("claude", "halcon"),
        ("claude", "halcon-runtime"),
    }
    assert commands[("codex", "halcon")].startswith("codex mcp add halcon -- ")
    assert commands[("codex", "halcon-runtime")].startswith(
        "codex mcp add halcon-runtime -- "
    )
    assert "--transport stdio --scope user halcon -- " in commands[("claude", "halcon")]
    assert "--transport stdio --scope user halcon-runtime -- " in commands[
        ("claude", "halcon-runtime")
    ]
    for (client, server), command in commands.items():
        # 命令只描述「如何接入」，不得夹带自动注册行为或写死开发机盘符。
        assert "/f/" not in command.lower()
        # Knowledge 走 serve，Runtime 走 runtime serve；两者不能混。
        expected = " serve" if server == "halcon" else " runtime serve"
        assert command.endswith(expected), (client, server, command)


def test_setup_failure_when_halcon_missing_is_structured(workdir: Path) -> None:
    config = _config(workdir)
    result = run_setup(
        config, explicit_root=workdir / "nope", scan_registry=False
    )

    assert result.ok is False
    assert result.config_written is False
    assert result.errors
    assert "--halcon-root" in " ".join(result.errors)
    assert not config.config_path.exists()
    # 失败时仍应告诉用户「装上之后怎么接入」，避免只给一个死胡同。
    assert {(item.client, item.server) for item in result.commands} == {
        ("codex", "halcon"),
        ("codex", "halcon-runtime"),
        ("claude", "halcon"),
        ("claude", "halcon-runtime"),
    }


def test_setup_rejects_unsupported_halcon_version(workdir: Path) -> None:
    halcon = _build_tree(workdir)
    (halcon / "version.txt").write_text("17.12.1.0\n", encoding="utf-8")
    config = _config(workdir)

    result = run_setup(config, explicit_root=halcon, scan_registry=False)

    assert result.ok is False
    assert any("17.12.1.0" in message for message in result.errors)
    assert not config.config_path.exists()


def test_setup_upgrade_keeps_existing_config_and_index(workdir: Path) -> None:
    """升级安装：已有 config.toml 必须沿用，不能重新猜测或覆盖。"""
    halcon = _build_tree(workdir)
    config = _config(workdir)
    first = run_setup(
        config, explicit_root=halcon, explicit_examples=_examples(workdir), scan_registry=False
    )
    assert first.ok
    original = config.config_path.read_text(encoding="utf-8")

    # 模拟升级：不传任何路径参数，配置必须被沿用且内容不变。
    second = run_setup(_config(workdir), scan_registry=False)

    assert second.ok, second.errors
    assert second.config_written is False
    assert second.config_path.read_text(encoding="utf-8") == original
    assert second.stats is not None
    # 内容未变时 M4 的幂等发布不应新增版本。
    assert second.stats.new_version is False


def test_setup_upgrade_reports_broken_existing_config(workdir: Path) -> None:
    halcon = _build_tree(workdir)
    config = _config(workdir)
    assert run_setup(config, explicit_root=halcon, scan_registry=False).ok
    (halcon / "version.txt").write_text("23.11.0.0\n", encoding="utf-8")

    result = run_setup(_config(workdir), scan_registry=False)

    assert result.ok is False
    assert any("--halcon-root" in message for message in result.errors)


def test_setup_upgrade_with_new_explicit_root_rewrites_config(workdir: Path) -> None:
    """HALCON 重装到新目录后带 --halcon-root 升级：配置必须跟着改。

    否则索引按新根重建、config.toml 仍指旧根，serve/doctor 会永久错配。
    """
    old = _build_tree(workdir / "old")
    new = _build_tree(workdir / "new")
    config = _config(workdir)
    assert run_setup(config, explicit_root=old, scan_registry=False).ok

    result = run_setup(_config(workdir), explicit_root=new, scan_registry=False)

    assert result.ok, result.errors
    assert result.config_written is True
    assert load_config(config.home).halcon_root == new
    assert result.layout_root == new


def test_setup_upgrade_with_same_explicit_root_keeps_config(workdir: Path) -> None:
    """路径没变就不重写配置：升级不该产生无意义的文件变更。"""
    halcon = _build_tree(workdir)
    config = _config(workdir)
    assert run_setup(config, explicit_root=halcon, scan_registry=False).ok
    original = config.config_path.read_text(encoding="utf-8")

    result = run_setup(_config(workdir), explicit_root=halcon, scan_registry=False)

    assert result.ok, result.errors
    assert result.config_written is False
    assert config.config_path.read_text(encoding="utf-8") == original


def test_setup_reports_unwritable_install_root_instead_of_raising(workdir: Path) -> None:
    """安装根不可写（同名文件占位）时必须结构化失败，不能让安装器看到堆栈。"""
    halcon = _build_tree(workdir)
    home = workdir / "home"
    home.write_text("not a directory", encoding="utf-8")

    result = run_setup(load_config(home).with_home(home), explicit_root=halcon, scan_registry=False)

    assert result.ok is False
    assert any("无法写入配置文件" in message for message in result.errors)


def test_setup_reports_unwritable_data_dir_instead_of_raising(workdir: Path) -> None:
    halcon = _build_tree(workdir)
    home = workdir / "home"
    home.mkdir()
    (home / "data").write_text("blocker", encoding="utf-8")

    result = run_setup(load_config(home).with_home(home), explicit_root=halcon, scan_registry=False)

    assert result.ok is False
    assert any("数据目录不可写" in message for message in result.errors)


def test_setup_skip_index_writes_config_only(workdir: Path) -> None:
    halcon = _build_tree(workdir)
    config = _config(workdir)

    result = run_setup(
        config, explicit_root=halcon, explicit_examples=_examples(workdir),
        skip_index=True, scan_registry=False,
    )

    assert result.ok
    assert result.config_written is True
    assert result.stats is None
    assert not config.db_path.parent.exists()


def test_setup_command_cli_json(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    halcon = _build_tree(workdir)
    home = workdir / "home"
    rc = main(
        [
            "--home", str(home), "setup",
            "--halcon-root", str(halcon),
            "--examples", str(_examples(workdir)),
            "--no-registry", "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)

    assert rc == 0, payload
    assert payload["ok"] is True
    assert payload["halcon_version"] == "24.11.1.0"
    assert payload["index"]["operators"] == 2
    assert {(item["client"], item["server"]) for item in payload["commands"]} == {
        ("codex", "halcon"),
        ("codex", "halcon-runtime"),
        ("claude", "halcon"),
        ("claude", "halcon-runtime"),
    }


def test_setup_command_cli_human_output_keeps_stdout_clean(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """非 --json 模式：诊断与命令走 stderr，stdout 保持空（与其它子命令一致）。"""
    halcon = _build_tree(workdir)
    rc = main(
        [
            "--home", str(workdir / "home"), "setup",
            "--halcon-root", str(halcon), "--no-registry",
        ]
    )
    captured = capsys.readouterr()

    assert rc == 0
    assert captured.out == ""
    # 四条命令都必须出现在 stderr；Runtime 与 Knowledge 分组可辨。
    for expected in (
        "codex mcp add halcon -- ",
        "codex mcp add halcon-runtime -- ",
        "--scope user halcon -- ",
        "--scope user halcon-runtime -- ",
    ):
        assert expected in captured.err
    assert "[codex/halcon-runtime]" in captured.err
    assert "runtime serve" in captured.err


def test_setup_command_cli_failure_exit_code(
    workdir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # 开发机若设置了 HALCONROOT，发现会成功，掩盖本用例要验证的「找不到」路径。
    monkeypatch.delenv("HALCONROOT", raising=False)
    rc = main(
        ["--home", str(workdir / "home"), "setup", "--no-registry"]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""


def test_client_commands_use_target_executable(workdir: Path) -> None:
    exe = (workdir / "home" / "halcon-mcp.exe").resolve()
    commands = client_commands(exe)
    assert len(commands) == 4
    # 两个 MCP 必须共用同一个安装根下的同一个可执行文件，避免路径漂移。
    assert all(str(exe) in item.command for item in commands)
    assert len({item.command.split('"')[1] for item in commands}) == 1


def test_verify_index_reports_failure_for_missing_db(workdir: Path) -> None:
    report = verify_index(workdir / "home" / "data" / "knowledge.db")
    assert report["ok"] is False
    assert "error" in report
