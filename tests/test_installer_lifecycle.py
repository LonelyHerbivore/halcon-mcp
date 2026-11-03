"""Client registration ownership, upgrade, uninstall and process preflight tests."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from halcon_mcp.cli.main import build_parser
from halcon_mcp.guidance import BEGIN, END, update_guidance
from halcon_mcp.installer import lifecycle


@pytest.fixture
def setup_environment(monkeypatch: pytest.MonkeyPatch, workdir: Path):
    root = workdir / "install"
    root.mkdir()
    exe = root / "halcon-mcp.exe"
    exe.write_bytes(b"fake exe")
    worker = root / "runtime" / ".venv" / "Scripts" / "python.exe"
    worker.parent.mkdir(parents=True)
    worker.write_bytes(b"fake python")
    profile = workdir / "user"
    profile.mkdir()
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    return root, exe, worker, profile


def _claude(profile: Path) -> Path:
    return profile / ".claude.json"


def _codex(profile: Path) -> Path:
    return profile / ".codex" / "config.toml"


def _owner_args(exe: Path, name: str, worker: Path) -> dict:
    return {
        "command": str(exe),
        "args": ["runtime", "serve"] if name == "halcon-runtime" else ["serve"],
        "env": {"HALCON_MCP_RUNTIME_PYTHON": str(worker)},
    }


def test_claude_upgrade_migrates_old_python_and_preserves_other_servers(setup_environment) -> None:
    root, exe, worker, profile = setup_environment
    path = _claude(profile)
    original = {
        "hasCompletedOnboarding": True,
        "mcpServers": {
            "unrelated": {"command": "other.exe", "args": []},
            "halcon": _owner_args(exe, "halcon", Path(r"D:\dev\.venv-runtime\python.exe")),
            "halcon-runtime": _owner_args(
                exe, "halcon-runtime", Path(r"D:\dev\.venv-runtime\python.exe")
            ),
        },
    }
    path.write_text(json.dumps(original), encoding="utf-8")
    result = lifecycle.sync_client("claude", root, worker)
    assert result["results"] == {"halcon": "updated", "halcon-runtime": "updated"}
    actual = json.loads(path.read_text(encoding="utf-8"))
    assert actual["hasCompletedOnboarding"] is True
    assert actual["mcpServers"]["unrelated"] == original["mcpServers"]["unrelated"]
    for name in ("halcon", "halcon-runtime"):
        assert actual["mcpServers"][name]["env"]["HALCON_MCP_RUNTIME_PYTHON"] == str(worker)
    assert lifecycle.sync_client("claude", root, worker)["results"] == {
        "halcon": "unchanged",
        "halcon-runtime": "unchanged",
    }
    owners = json.loads((root / lifecycle.OWNERS_FILE).read_text(encoding="utf-8"))
    assert owners["clients"]["claude"]["config"] == str(path)


def test_claude_foreign_name_fails_without_touching_existing_config(setup_environment) -> None:
    root, _, worker, profile = setup_environment
    path = _claude(profile)
    original = {"mcpServers": {"halcon": {"command": "another-team.exe", "args": ["serve"]}}}
    before = json.dumps(original).encode()
    path.write_bytes(before)
    with pytest.raises(lifecycle.LifecycleError, match="其他项目"):
        lifecycle.sync_client("claude", root, worker)
    assert path.read_bytes() == before
    assert json.loads(path.read_bytes()) == original


def test_claude_remove_deletes_only_owned_mcp_and_guidance(setup_environment) -> None:
    root, exe, worker, profile = setup_environment
    guidance = profile / ".claude" / "CLAUDE.md"
    guidance.parent.mkdir()
    guidance.write_text("personal instructions\n", encoding="utf-8")
    update_guidance(guidance)
    assert BEGIN in guidance.read_text(encoding="utf-8")
    lifecycle.sync_client("claude", root, worker)
    config = _claude(profile)
    original = json.loads(config.read_text(encoding="utf-8"))
    original["mcpServers"]["unrelated"] = {"command": "myother.exe"}
    original["mcpServers"]["halcon-e"] = {"command": "owned-by-another.exe", "args": ["serve"]}
    config.write_text(json.dumps(original), encoding="utf-8")
    result = lifecycle.remove_client("claude", root)
    assert result["results"]["halcon"] == "removed"
    assert result["results"]["halcon-runtime"] == "removed"
    assert result["results"]["halcon-e"] == "foreign"
    after = json.loads(config.read_text(encoding="utf-8"))
    assert set(after["mcpServers"]) == {"unrelated", "halcon-e"}
    assert BEGIN not in guidance.read_text(encoding="utf-8")
    assert END not in guidance.read_text(encoding="utf-8")
    assert guidance.read_text(encoding="utf-8").strip() == "personal instructions"


def test_cleanup_untracked_client_never_opens_user_config(setup_environment) -> None:
    root, _, _, profile = setup_environment
    config = _claude(profile)
    config.write_text('{"mcpServers":{"halcon":{"command":"foreign"}}}', encoding="utf-8")
    before = config.read_bytes()
    assert lifecycle.remove_client("claude", root)["status"] == "untracked"
    assert config.read_bytes() == before


def test_codex_sync_and_removal_preserve_toml_and_foreign_sections(setup_environment) -> None:
    root, exe, worker, profile = setup_environment
    path = _codex(profile)
    path.parent.mkdir()
    original = """
model = "gpt-6"
[projects.'D:\\\\Test']
trust_level = "trusted"

[mcp_servers.unrelated]
command = "other.exe"
args = ["test"]

[mcp_servers.halcon]
command = "{exe}"
args = ["serve"]

[mcp_servers.halcon.env]
HALCON_MCP_RUNTIME_PYTHON = "D:\\\\old"
""".replace("{exe}", str(exe).replace("\\", "\\\\"))
    path.write_text(original, encoding="utf-8")
    result = lifecycle.sync_client("codex", root, worker)
    assert result["results"]["halcon"] == "updated"
    assert result["results"]["halcon-runtime"] == "created"
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data["model"] == "gpt-6"
    assert data["mcp_servers"]["unrelated"] == {"command": "other.exe", "args": ["test"]}
    for n in ("halcon", "halcon-runtime"):
        assert data["mcp_servers"][n]["env"]["HALCON_MCP_RUNTIME_PYTHON"] == str(worker)
    lifecycle.remove_client("codex", root)
    after = tomllib.loads(path.read_text(encoding="utf-8"))
    assert set(after["mcp_servers"]) == {"unrelated"}
    assert after["model"] == "gpt-6"


def test_codex_foreign_mcp_protected(setup_environment) -> None:
    root, exe, worker, profile = setup_environment
    path = _codex(profile)
    path.parent.mkdir()
    config = '[mcp_servers.halcon]\ncommand = "C:\\\\Other\\\\tool.exe"\nargs = ["serve"]\n'
    path.write_text(config, encoding="utf-8")
    with pytest.raises(lifecycle.LifecycleError, match="其他项目"):
        lifecycle.sync_client("codex", root, worker)
    assert path.read_text(encoding="utf-8") == config


def test_codex_inline_mcp_table_rejected_before_modification(setup_environment) -> None:
    root, exe, worker, profile = setup_environment
    path = _codex(profile)
    path.parent.mkdir()
    config = (
        'mcp_servers = { halcon = { command = "'
        + str(exe).replace("\\", "\\\\")
        + '", args = ["serve"] } }\n'
    )
    path.write_text(config, encoding="utf-8")
    with pytest.raises(lifecycle.LifecycleError, match="内联表"):
        lifecycle.sync_client("codex", root, worker)
    assert path.read_text(encoding="utf-8") == config


def test_owner_manifest_prevents_cross_profile_cleanup(setup_environment, monkeypatch) -> None:
    root, exe, worker, profile = setup_environment
    lifecycle.sync_client("claude", root, worker)
    different = profile.parent / "other-user"
    different.mkdir()
    monkeypatch.setenv("USERPROFILE", str(different))
    with pytest.raises(lifecycle.LifecycleError, match="另一用户"):
        lifecycle.sync_client("claude", root, worker)
    # Even if the uninstaller runs under a different account, it uses recorded
    # profile paths and cleans the configuration that the installer created.
    lifecycle.remove_client("claude", root)
    assert "halcon" not in json.loads(_claude(profile).read_bytes())["mcpServers"]


def test_processes_are_only_selected_by_exact_exe_path(setup_environment, monkeypatch) -> None:
    root, exe, worker, _ = setup_environment
    processes = [
        {"ProcessId": 100, "ExecutablePath": str(exe)},
        {"ProcessId": 101, "ExecutablePath": str(worker)},
        {"ProcessId": 102, "ExecutablePath": str(root / "other.exe")},
        {"ProcessId": 103, "ExecutablePath": r"D:\other\halcon-mcp.exe"},
    ]
    monkeypatch.setattr(lifecycle.shutil, "which", lambda *_: "powershell.exe")
    monkeypatch.setattr(
        lifecycle.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=json.dumps(processes)),
    )
    found = lifecycle.active_processes(root)
    assert {x["pid"] for x in found} == {100, 101}


def test_cli_lifecycle_args() -> None:
    args = build_parser().parse_args(
        [
            "--home",
            "F:/HALCON-MCP",
            "lifecycle",
            "sync",
            "--client",
            "claude",
            "--runtime-python",
            "F:/HALCON-MCP/runtime/.venv/Scripts/python.exe",
            "--json",
        ]
    )
    assert args.command == "lifecycle"
    assert args.action == "sync"
    assert args.client == "claude"


def test_same_user_check_fails_closed(monkeypatch: pytest.MonkeyPatch, setup_environment) -> None:
    from halcon_mcp.cli.main import cmd_lifecycle

    root, _, _, profile = setup_environment
    match = build_parser().parse_args(
        ["--home", str(root), "lifecycle", "same-user", "--profile", str(profile)]
    )
    assert cmd_lifecycle(match) == 0
    different = build_parser().parse_args(
        ["--home", str(root), "lifecycle", "same-user", "--profile", r"C:\DifferentAccount"]
    )
    assert cmd_lifecycle(different) == 2


def test_sync_rolls_back_config_if_manifest_write_fails(
    monkeypatch: pytest.MonkeyPatch, setup_environment
) -> None:
    root, exe, worker, profile = setup_environment
    config = _claude(profile)
    before = json.dumps({"mcpServers": {"halcon": _owner_args(exe, "halcon", worker)}}).encode()
    config.write_bytes(before)
    normal = lifecycle._replace

    def fail_manifest(path: Path, old: bytes | None, new: bytes) -> bool:
        if path == root / lifecycle.OWNERS_FILE:
            raise PermissionError("protected install directory")
        return normal(path, old, new)

    monkeypatch.setattr(lifecycle, "_replace", fail_manifest)
    with pytest.raises(PermissionError, match="protected"):
        lifecycle.sync_client("claude", root, worker)
    assert config.read_bytes() == before


def test_codex_crlf_preserved(setup_environment) -> None:
    root, _, worker, profile = setup_environment
    config = _codex(profile)
    config.parent.mkdir()
    config.write_bytes(b'[mcp_servers.other]\r\ncommand = "other.exe"\r\n')
    lifecycle.sync_client("codex", root, worker)
    data = config.read_bytes()
    assert b"\r\r\n" not in data
    assert b"\r\n" in data
    tomllib.loads(data.decode("utf-8"))
