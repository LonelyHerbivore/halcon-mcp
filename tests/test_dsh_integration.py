"""DSH integration compatibility gates and synthetic-profile regression tests.

The public DSH CLI currently has no external Settings write command. A
config-dump is useful for determining whether the official Manager is mounted,
but it is not itself proof of tool registration.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from halcon_mcp.cli.main import build_parser, main
from halcon_mcp.guidance import BEGIN, END, guidance_path, update_guidance
from halcon_mcp.installer import dsh


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "中文 DSH Home"
    web = home / "profiles" / "web"
    web.mkdir(parents=True)
    (web / "package.json").write_text(
        json.dumps({"name": "dsh-profile-web"}), encoding="utf-8"
    )
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("DSH_HOME", str(home))
    return home


def fake_cli(monkeypatch: pytest.MonkeyPatch, tree: str = "") -> None:
    monkeypatch.setattr(dsh.shutil, "which", lambda _: "dsh.cmd")

    def run(argv: list[str], **kwargs: object) -> SimpleNamespace:
        if argv[-1] == "--version":
            return SimpleNamespace(returncode=0, stdout="0.2.2-rc.1\n", stderr="")
        if argv[-1] == "--dump-config":
            return SimpleNamespace(returncode=0, stdout=tree, stderr="")
        raise AssertionError(argv)

    monkeypatch.setattr(dsh.subprocess, "run", run)


def test_dsh_home_guidance_path_supports_custom_home_and_keeps_other_text(
    profile: Path,
) -> None:
    instruction = guidance_path("dsh")
    assert instruction == profile / "AGENTS.md"
    instruction.write_bytes(b"\xef\xbb\xbfUser instructions\r\n")
    assert update_guidance(instruction).status == "updated"
    assert BEGIN in instruction.read_text(encoding="utf-8-sig")
    assert END in instruction.read_text(encoding="utf-8-sig")
    original = instruction.read_bytes()
    assert update_guidance(instruction).status == "unchanged"
    assert instruction.read_bytes() == original
    assert update_guidance(instruction, "remove").status == "removed"
    assert instruction.read_bytes().startswith(b"\xef\xbb\xbfUser instructions\r\n")
    assert BEGIN.encode() not in instruction.read_bytes()


def test_missing_dsh_cli_never_changes_profile(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dsh.shutil, "which", lambda _: None)
    patch = profile / "profiles" / "web" / "cordis.patch.yml"
    patch.write_bytes(b"- id: other\n")
    result = dsh.inspect_dsh("web")
    assert result["status"] == "dsh_not_installed"
    assert result["ready"] is False
    assert patch.read_bytes() == b"- id: other\n"
    assert not (profile / "AGENTS.md").exists()


def test_legacy_profile_missing_official_manager_fails_closed(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_cli(monkeypatch, "- id: mcp-fastctx\n  name: '@deepseek-ai/dsh-mcp-client'\n")
    result = dsh.inspect_dsh("web")
    assert result["version"] == "0.2.2-rc.1"
    assert result["status"] == "manager_missing"
    assert result["manager_mounted"] is False
    assert result["ready"] is False


def test_installed_but_unmounted_official_manager_is_distinguished(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = profile / "profiles" / "web" / "node_modules" / "@deepseek-ai" / "dsh-mcp-manager"
    package.mkdir(parents=True)
    fake_cli(monkeypatch, "- id: mcp\n  name: '@deepseek-ai/dsh-mcp-client'\n")
    result = dsh.inspect_dsh("web")
    assert result["manager_package_installed"] is True
    assert result["manager_mounted"] is False
    assert result["status"] == "manager_not_mounted"


def test_official_manager_present_but_external_settings_not_supported(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_cli(
        monkeypatch,
        "- id: mcp\n  name: '@deepseek-ai/dsh-mcp-manager'\n"
        "- id: settings\n  name: '@deepseek-ai/dsh-settings'\n",
    )
    result = dsh.inspect_dsh("web")
    assert result["manager_mounted"] is True
    assert result["status"] == "external_settings_unavailable"
    assert result["ready"] is False
    assert result["profile"] == "web"


def test_unsupported_profile_fails_before_executing_dsh(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dsh.shutil, "which", lambda _: pytest.fail("CLI used"))
    result = dsh.inspect_dsh("../web")
    assert result["status"] == "unsupported_profile"


def test_manually_configurable_stdio_entries_are_separate(
    profile: Path,
) -> None:
    exe = profile / "HALCON MCP 中文" / "halcon-mcp.exe"
    python = profile / "HALCON MCP 中文" / "runtime" / ".venv" / "Scripts" / "python.exe"
    python.parent.mkdir(parents=True)
    python.write_bytes(b"runtime fixture")
    entries = dsh.suggested_servers(exe, python)
    assert set(entries) == {"halcon", "halcon-runtime"}
    assert entries["halcon"]["transport"] == "stdio"
    assert entries["halcon"]["args"] == ["serve"]
    assert entries["halcon-runtime"]["args"] == ["runtime", "serve"]
    assert entries["halcon-runtime"]["env"]["HALCON_MCP_RUNTIME_PYTHON"] == str(python)


def test_dsh_probe_report_goes_only_to_install_root(
    profile: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    fake_cli(monkeypatch)
    install = tmp_path / "install"
    install.mkdir()
    assert main(["--home", str(install), "lifecycle", "dsh-probe", "--report"]) == 0
    payload = json.loads((install / "dsh-manual-servers.json").read_text(encoding="utf-8"))
    assert payload["profile"] == "web"
    assert payload["status"] == "manager_missing"
    assert payload["runtime_registration"] == "blocked_bootstrap"
    assert not (profile / "AGENTS.md").exists()
    assert not (profile / "profiles" / "web" / "cordis.patch.yml").exists()


def test_dsh_cli_reports_state_without_adding_any_server(
    profile: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_cli(monkeypatch)
    assert main(["lifecycle", "dsh-probe", "--dsh-profile", "web", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "manager_missing"
    assert payload["ready"] is False
    assert not (profile / "AGENTS.md").exists()
    args = build_parser().parse_args(["guidance", "install", "--client", "dsh"])
    assert args.client == "dsh"
