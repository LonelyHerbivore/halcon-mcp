"""CLI 契约测试：诊断走 stderr、stdout 保持干净、退出码可判定。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from halcon_mcp.cli.main import build_parser, main
from tests.test_knowledge_index import _build_tree


def test_parser_requires_command() -> None:
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args([])
    assert exc.value.code == 2


def test_index_requires_known_action() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["index", "rebuild-everything"])


def test_init_writes_config_without_stdout_noise(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    halcon = _build_tree(workdir)
    home = workdir / "home"
    rc = main(["--home", str(home), "init", "--halcon-root", str(halcon)])
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.out == "", "非 --json 模式下不应往 stdout 写内容"
    config_file = home / "config" / "config.toml"
    assert config_file.is_file()
    text = config_file.read_text(encoding="utf-8")
    assert str(halcon).replace("\\", "\\\\") in text


def test_init_json_reports_resources(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    halcon = _build_tree(workdir)
    home = workdir / "home"
    rc = main(
        [
            "--home",
            str(home),
            "init",
            "--halcon-root",
            str(halcon),
            "--examples",
            str(workdir / "AppData" / "examples"),
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["ok"] is True
    assert payload["halcon_version"] == "24.11.1.0"
    assert payload["missing"] == {"operators": False, "examples": False, "guides": False}


def test_init_refuses_overwrite_without_force(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    halcon = _build_tree(workdir)
    home = workdir / "home"
    assert main(["--home", str(home), "init", "--halcon-root", str(halcon)]) == 0
    capsys.readouterr()
    assert main(["--home", str(home), "init", "--halcon-root", str(halcon)]) == 1
    assert "--force" in capsys.readouterr().err
    assert main(["--home", str(home), "init", "--halcon-root", str(halcon), "--force"]) == 0


def test_init_rejects_unsupported_version(
    workdir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # 开发机若设置了 HALCONROOT，discover 会把它当候选，掩盖本用例要验证的行为。
    monkeypatch.delenv("HALCONROOT", raising=False)
    halcon = _build_tree(workdir)
    (halcon / "version.txt").write_text("17.12.1.0\n", encoding="utf-8")
    rc = main(["--home", str(workdir / "home"), "init", "--halcon-root", str(halcon)])
    assert rc == 2
    assert "24.11" in capsys.readouterr().err


def test_index_update_then_verify(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    halcon = _build_tree(workdir)
    home = workdir / "home"
    assert (
        main(
            [
                "--home",
                str(home),
                "init",
                "--halcon-root",
                str(halcon),
                "--examples",
                str(workdir / "AppData" / "examples"),
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert main(["--home", str(home), "index", "update", "--json"]) == 0
    update_payload = json.loads(capsys.readouterr().out)
    assert update_payload["operators"] == 2

    assert main(["--home", str(home), "index", "verify", "--json"]) == 0
    verify_payload = json.loads(capsys.readouterr().out)
    assert verify_payload["ok"] is True
    assert verify_payload["integrity"] == "ok"
    assert verify_payload["counts"]["operators"] == 2


def test_index_update_without_halcon_fails(
    workdir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # 同 test_init_rejects_unsupported_version：清掉开发机环境变量，才能测「找不到」。
    monkeypatch.delenv("HALCONROOT", raising=False)
    rc = main(["--home", str(workdir / "home"), "index", "update"])
    assert rc == 2
    assert capsys.readouterr().err


def test_verify_missing_db_fails(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["--home", str(workdir / "home"), "index", "verify"])
    assert rc == 1
    assert "知识库不存在" in capsys.readouterr().err


def test_doctor_reports_missing_config(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["--home", str(workdir / "home"), "doctor", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert payload["config_exists"] is False
    assert payload["db_exists"] is False


def test_doctor_healthy_after_index(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    halcon = _build_tree(workdir)
    home = workdir / "home"
    main(
        [
            "--home",
            str(home),
            "init",
            "--halcon-root",
            str(halcon),
            "--examples",
            str(workdir / "AppData" / "examples"),
        ]
    )
    main(["--home", str(home), "index", "update"])
    capsys.readouterr()
    rc = main(["--home", str(home), "doctor", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0, payload
    assert payload["halcon_ok"] is True
    assert payload["index_matches_install"] is True


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "halcon-mcp" in capsys.readouterr().out


# ---- 健壮性回归：显式根、空索引、坏库 ----


def _init_and_index(workdir: Path) -> Path:
    halcon = _build_tree(workdir)
    home = workdir / "home"
    main(
        [
            "--home",
            str(home),
            "init",
            "--halcon-root",
            str(halcon),
            "--examples",
            str(workdir / "AppData" / "examples"),
        ]
    )
    main(["--home", str(home), "index", "update"])
    return home


def test_explicit_bad_root_does_not_silently_use_env(
    workdir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """显式 --halcon-root 指向 17.x 时必须失败，哪怕环境变量里有合法 24.11。"""
    good = _build_tree(workdir / "good")
    (good / "version.txt").write_text("24.11.1.0\n", encoding="utf-8")
    monkeypatch.setenv("HALCONROOT", str(good))
    bad = _build_tree(workdir / "bad")
    (bad / "version.txt").write_text("17.12.1.0\n", encoding="utf-8")

    rc = main(
        ["--home", str(workdir / "home"), "index", "update", "--halcon-root", str(bad)]
    )
    captured = capsys.readouterr()
    assert rc == 2, captured.err
    assert "17.12.1.0" in captured.err
    # 不得建出索引，否则「17.x 也能建索引」的误解就成立了。
    assert not (workdir / "home" / "data" / "knowledge.db").exists()


def test_index_update_fails_when_no_operators(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """24.11 但缺 operators 目录：建库必须非 0，不能写出空索引当成功。"""
    halcon = _build_tree(workdir)
    ops = halcon / "doc" / "html" / "reference" / "operators"
    for item in ops.iterdir():
        item.unlink()
    ops.rmdir()
    home = workdir / "home"
    main(["--home", str(home), "init", "--halcon-root", str(halcon)])
    capsys.readouterr()
    rc = main(["--home", str(home), "index", "update"])
    captured = capsys.readouterr()
    assert rc == 1, captured.err
    assert "没有任何算子" in captured.err
    # 失败时不能留下「看起来可用」的空库，也不能留下临时库。
    data_dir = home / "data"
    assert not (data_dir / "knowledge.db").exists()
    if data_dir.exists():
        assert not list(data_dir.glob("knowledge.db.build*"))


def test_verify_corrupt_db_is_structured_error(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = _init_and_index(workdir)
    capsys.readouterr()
    db = home / "data" / "knowledge.db"
    db.write_bytes(b"not a sqlite database" * 100)

    rc = main(["--home", str(home), "index", "verify"])
    captured = capsys.readouterr()
    assert rc == 1
    assert "Traceback" not in captured.err
    assert "索引不可用" in captured.err or "无法打开知识库" in captured.err


def test_serve_context_degrades_on_corrupt_db(workdir: Path) -> None:
    """坏库时 serve 的上下文必须降级为 unavailable，而不是抛 sqlite3 异常。"""
    from halcon_mcp.config import AppConfig
    from halcon_mcp.server import tools
    from halcon_mcp.server.mcp_server import build_context

    home = _init_and_index(workdir)
    db = home / "data" / "knowledge.db"
    db.write_bytes(b"garbage bytes" * 500)
    ctx = build_context(AppConfig(home=home, halcon_root=None, db_path=db))
    assert ctx.kb is None
    assert ctx.unavailable_reason
    payload = tools.search_knowledge(ctx, "threshold")
    assert payload["ok"] is False
    assert payload["error"]["code"] == "unavailable"
