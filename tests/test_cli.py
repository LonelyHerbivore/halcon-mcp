"""CLI 契约测试：诊断走 stderr、stdout 保持干净、退出码可判定。"""

from __future__ import annotations

import json
import sqlite3
import sys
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
    assert payload["missing"] == {
        "operators": False,
        "examples": False,
        "guides": False,
        "procedures": False,
    }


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


# ---- 安装根解析与 cwd 无关性（M6） ----


def test_default_home_prefers_env_over_frozen_and_source(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """优先级：HALCON_MCP_HOME > 冻结 exe 目录 > 源码树根 > cwd。

    客户端从任意工作目录启动 `halcon-mcp.exe serve` 时不能把 cwd 当成安装根，
    否则配置与索引会「找不到」或指向别处。
    """
    from halcon_mcp import config

    target = workdir / "explicit-home"
    monkeypatch.setenv(config.CONFIG_ENV, str(target))
    assert config.default_home() == target

    monkeypatch.delenv(config.CONFIG_ENV)
    # 源码运行时：取含 pyproject.toml 的源码树根，而不是当前工作目录。
    project_root = Path(__file__).resolve().parent.parent
    monkeypatch.chdir(workdir)
    assert config.default_home() == project_root


def test_frozen_home_follows_executable_directory(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """冻结发行版的安装根 = exe 所在目录；与调用者的 cwd 无关。"""
    from halcon_mcp import config

    exe_dir = workdir / "installed"
    exe_dir.mkdir()
    exe = exe_dir / "halcon-mcp.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.delenv(config.CONFIG_ENV, raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.chdir(workdir)

    assert config.frozen_home() == exe_dir.resolve()
    assert config.default_home() == exe_dir.resolve()
    # 冻结形态下不存在「源码树根」回退，cwd 也不参与判定。
    assert config.default_home() != Path.cwd()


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
    from halcon_mcp.knowledge.publish import resolve_db_path

    home = _init_and_index(workdir)
    capsys.readouterr()
    db = resolve_db_path(home / "data" / "knowledge.db")
    db.write_bytes(b"not a sqlite database" * 100)

    rc = main(["--home", str(home), "index", "verify"])
    captured = capsys.readouterr()
    assert rc == 1
    assert "Traceback" not in captured.err
    assert "索引不可用" in captured.err or "无法打开知识库" in captured.err


def test_serve_context_degrades_on_corrupt_db(workdir: Path) -> None:
    """坏库时 serve 的上下文必须降级为 unavailable，而不是抛 sqlite3 异常。"""
    from halcon_mcp.config import AppConfig
    from halcon_mcp.knowledge.publish import resolve_db_path
    from halcon_mcp.server import tools
    from halcon_mcp.server.mcp_server import build_context

    home = _init_and_index(workdir)
    db = resolve_db_path(home / "data" / "knowledge.db")
    db.write_bytes(b"garbage bytes" * 500)
    ctx = build_context(AppConfig(home=home, halcon_root=None, db_path=db))
    assert ctx.kb is None
    assert ctx.unavailable_reason
    payload = tools.search_knowledge(ctx, "threshold")
    assert payload["ok"] is False
    assert payload["error"]["code"] == "unavailable"


def _write_sqlite(path: Path, script: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(script)
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("name", "maker", "expect"),
    [
        ("zero_byte", lambda p: p.write_bytes(b""), "缺少 meta"),
        (
            "no_meta_table",
            lambda p: _write_sqlite(p, "CREATE TABLE unrelated(x INTEGER);"),
            "缺少 meta",
        ),
        (
            "wrong_schema_version",
            lambda p: _write_sqlite(
                p,
                "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                "INSERT INTO meta VALUES ('schema_version', '999');",
            ),
            "schema 版本不匹配",
        ),
    ],
)
def test_build_context_rejects_non_project_sqlite(
    workdir: Path, name: str, maker: object, expect: str
) -> None:
    """0 字节 / 无 meta 表 / 错误 schema 都必须判为索引不可用，而不是崩溃。"""
    from halcon_mcp.config import AppConfig
    from halcon_mcp.server.mcp_server import build_context

    db = workdir / name / "data" / "knowledge.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    maker(db)  # type: ignore[operator]
    ctx = build_context(AppConfig(home=workdir / name, db_path=db))
    assert ctx.kb is None
    assert expect in (ctx.unavailable_reason or "")


def test_serve_logs_degradation_without_traceback(
    workdir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """坏库启动 serve 时日志行不得访问 kb.halcon_version 抛堆栈。"""
    from halcon_mcp.config import AppConfig
    from halcon_mcp.server import mcp_server

    db = workdir / "home" / "data" / "knowledge.db"
    _write_sqlite(db, "CREATE TABLE unrelated(x INTEGER);")

    class _StubServer:
        def run(self, transport: str) -> None:
            assert transport == "stdio"

    monkeypatch.setattr(mcp_server, "create_server", lambda ctx: _StubServer())
    rc = mcp_server.serve(AppConfig(home=workdir / "home", db_path=db))
    captured = capsys.readouterr()
    assert rc == 0
    assert "Traceback" not in captured.err
    assert "缺少 meta" in captured.err
    assert captured.out == "", "启动诊断只能走 stderr"


def test_usage_guide_stays_structured_on_broken_index(workdir: Path) -> None:
    """halcon_usage_guide 在坏库下返回结构化结果，不抛 KnowledgeError。"""
    from halcon_mcp.config import AppConfig
    from halcon_mcp.server import tools
    from halcon_mcp.server.mcp_server import build_context

    db = workdir / "home" / "data" / "knowledge.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    db.write_bytes(b"")
    ctx = build_context(AppConfig(home=workdir / "home", db_path=db))
    assert ctx.kb is None
    payload = tools.halcon_usage_guide(ctx, "overview")
    assert payload["ok"] is True
    assert payload["content"]
    assert payload["knowledge_index"]["available"] is False
    assert payload["knowledge_index"]["reason"]


def test_runtime_golden_purpose_choices_follow_contract() -> None:
    """Ticket #2：CLI 的用途枚举直接来自契约层，默认仍是候选。"""
    from halcon_mcp.runtime.experiment_contract import GOLDEN_PURPOSES

    args = build_parser().parse_args(["runtime", "golden", "img.png"])
    assert args.purpose == "candidate"
    assert set(GOLDEN_PURPOSES) == {"candidate", "mechanism_test", "formal_review"}
    parsed = build_parser().parse_args(
        ["runtime", "golden", "img.png", "--purpose", "mechanism_test"]
    )
    assert parsed.purpose == "mechanism_test"
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["runtime", "golden", "img.png", "--purpose", "looks-good"])
    assert exc.value.code == 2
