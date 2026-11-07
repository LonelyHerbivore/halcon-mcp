"""User-scoped HALCON MCP global guidance block integration tests."""

from __future__ import annotations

import codecs
from pathlib import Path

import pytest

from halcon_mcp.guidance import BEGIN, END, GuidanceConflict, guidance_path, update_guidance


def test_guidance_path_respects_user_scope_and_overrides(tmp_path: Path) -> None:
    env = {"USERPROFILE": str(tmp_path), "CODEX_HOME": str(tmp_path / "codex")}
    assert guidance_path("codex", env=env) == tmp_path / "codex" / "AGENTS.md"
    assert guidance_path("claude", env=env) == tmp_path / ".claude" / "CLAUDE.md"
    env["CLAUDE_CONFIG_DIR"] = str(tmp_path / "claude")
    assert guidance_path("claude", env=env) == tmp_path / "claude" / "CLAUDE.md"


def test_install_creates_idempotent_default_block(tmp_path: Path) -> None:
    target = tmp_path / "user" / "AGENTS.md"
    assert update_guidance(target).status == "created"
    original = target.read_bytes()
    assert original.count(BEGIN.encode()) == 1 and original.count(END.encode()) == 1
    assert b"connection" in original and b"inspect_runtime" in original
    text = original.decode("utf-8")
    assert text.index("read_hdevelop_code") < text.index("edit_hdevelop_code")
    for keyword in ("body_line", "file_sha256", "expected_sha256", "edits[]",
                    "dry_run=true", "dry_run=false", "validation.status=UNVERIFIED",
                    "new_file_sha256", "validate_hdevelop", "run_hdevelop"):
        assert keyword in text
    assert "Batch independent changes in one transaction" in text
    assert update_guidance(target).status == "unchanged"
    assert target.read_bytes() == original


def test_install_replaces_existing_block_preserving_other_text(tmp_path: Path) -> None:
    target = tmp_path / "CLAUDE.md"
    target.write_bytes(
        ("my head\n\n" + BEGIN + "\nOLD USER EDIT\n" + END + "\nmy tail\n").encode("utf-8")
    )
    assert update_guidance(target).status == "updated"
    text = target.read_text(encoding="utf-8")
    assert "OLD USER EDIT" not in text
    assert text.startswith("my head\n\n" + BEGIN)
    assert text.endswith(END + "\nmy tail\n")
    assert text.count(BEGIN) == text.count(END) == 1


def test_preserves_utf8_bom_crlf_and_outside_content(tmp_path: Path) -> None:
    target = tmp_path / "AGENTS.md"
    before = "用户规则\r\n\r\n" + BEGIN + "\r\nold\r\n" + END + "\r\n尾部规则\r\n"
    target.write_bytes(codecs.BOM_UTF8 + before.encode("utf-8"))
    update_guidance(target)
    after = target.read_bytes()
    assert after.startswith(codecs.BOM_UTF8 + "用户规则\r\n\r\n".encode())
    assert after.endswith("尾部规则\r\n".encode())
    assert b"\n" not in after.replace(b"\r\n", b"")
    assert update_guidance(target).status == "unchanged"


def test_preserves_utf16_and_gbk(tmp_path: Path) -> None:
    for codec, bom in [("utf-16-le", codecs.BOM_UTF16_LE), ("gb18030", b"")]:
        target = tmp_path / ("AGENTS-u16.md" if bom else "AGENTS-gbk.md")
        target.write_bytes(
            bom + ("旧前言\r\n" + BEGIN + "\r\nold\r\n" + END + "\r\n后记\r\n").encode(codec)
        )
        update_guidance(target)
        assert target.read_bytes().startswith(bom + "旧前言\r\n".encode(codec))
        assert target.read_bytes().endswith("后记\r\n".encode(codec))


@pytest.mark.parametrize(
    "text",
    [
        BEGIN + "\nmissing end",
        "missing begin\n" + END,
        BEGIN + "\none\n" + END + "\n" + BEGIN + "\ntwo\n" + END,
        END + "\n" + BEGIN,
        "prefix " + BEGIN + "\ntext\n" + END,
    ],
)
def test_malformed_markers_fail_without_writing(tmp_path: Path, text: str) -> None:
    target = tmp_path / "AGENTS.md"
    target.write_bytes(text.encode("utf-8"))
    original = target.read_bytes()
    with pytest.raises(GuidanceConflict):
        update_guidance(target)
    assert target.read_bytes() == original


def test_remove_only_managed_block(tmp_path: Path) -> None:
    target = tmp_path / "CLAUDE.md"
    target.write_bytes(b"personal notes\n")
    update_guidance(target)
    assert update_guidance(target, "remove").status == "removed"
    assert target.read_bytes().startswith(b"personal notes\n")
    assert BEGIN not in target.read_text(encoding="utf-8")
    assert update_guidance(target, "remove").status == "missing"


def test_missing_remove_does_not_create_directory(tmp_path: Path) -> None:
    target = tmp_path / "missing" / "AGENTS.md"
    assert update_guidance(target, "remove").status == "missing"
    assert not target.parent.exists()


def test_guidance_cli_uses_original_user_profile(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from halcon_mcp.cli.main import main

    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

    assert main(["guidance", "install", "--client", "codex"]) == 0
    assert main(["guidance", "install", "--client", "claude"]) == 0
    assert (tmp_path / ".codex" / "AGENTS.md").exists()
    assert (tmp_path / ".claude" / "CLAUDE.md").exists()
    assert main(["guidance", "install", "--client", "codex"]) == 0
    assert main(["guidance", "remove", "--client", "codex"]) == 0
    assert BEGIN not in (tmp_path / ".codex" / "AGENTS.md").read_text(encoding="utf-8")


def test_guidance_cli_fails_closed_on_bad_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from halcon_mcp.cli.main import main

    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    target = tmp_path / ".codex" / "AGENTS.md"
    target.parent.mkdir()
    target.write_bytes((BEGIN + "\nMISSING END\n").encode("utf-8"))
    original = target.read_bytes()
    assert main(["guidance", "install", "--client", "codex"]) == 1
    assert target.read_bytes() == original
