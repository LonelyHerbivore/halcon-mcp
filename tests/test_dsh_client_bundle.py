"""DSH official CLI bundle adapter: ownership, conflicts, uninstall and retry."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from halcon_mcp.cli.main import main
from halcon_mcp.installer import dsh_client_bundle as bridge
from halcon_mcp.installer.lifecycle import LifecycleError


@pytest.fixture
def sandbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path, Path, FakeDsh]:
    if os.name != "nt":
        pytest.skip("Windows installer integration uses native drive-letter paths")
    install = tmp_path / "HALCON 中文 MCP"
    install.mkdir()
    (install / "halcon-mcp.exe").write_bytes(b"fake exe")
    home = tmp_path / "DSH Home 中文"
    profile = home / "profiles" / "web"
    profile.mkdir(parents=True)
    (profile / "package.json").write_text(
        json.dumps({
            "name": "dsh-profile-web",
            "dependencies": {"other-plugin": "0.1.0"},
            "dsh": {"profile": {"bundles": ["@deepseek-ai/dsh-base"]}},
        }), encoding="utf-8",
    )
    (profile / "cordis.patch.yml").write_text(
        "- id: other\n  name: '@deepseek-ai/dsh-mcp-client'\n"
        "  config:\n    serverName: unowned\n", encoding="utf-8",
    )
    (home / "AGENTS.md").write_bytes(b"User instructions\r\n")
    worker = tmp_path / "Runtime" / "python.exe"
    worker.parent.mkdir(parents=True)
    worker.write_bytes(b"fake runtime")
    fake = FakeDsh(home)
    monkeypatch.setattr(bridge.shutil, "which", lambda _: "dsh.cmd")
    monkeypatch.setattr(bridge.subprocess, "run", fake.run)
    monkeypatch.setenv("DSH_HOME", str(home))
    return install, home, worker, fake


class FakeDsh:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.calls: list[list[str]] = []
        self.fail_add = False

    def run(self, argv: list[str], **kwargs: object) -> SimpleNamespace:
        assert kwargs["env"]["DSH_HOME"] == str(self.home)
        self.calls.append(argv)
        if argv[1:] == ["--version"]:
            return SimpleNamespace(returncode=0, stdout="0.2.2-rc.1\n", stderr="")
        path = self.home / "profiles" / "web"
        if argv[1] == "plugin":
            assert argv[2:4] == ["--profile", "web"]
            command, value = argv[4:6]
            if command == "add" and self.fail_add:
                return SimpleNamespace(returncode=1, stdout="", stderr="failed")
            manifest = json.loads((path / "package.json").read_text(encoding="utf-8"))
            if command == "add":
                manifest["dependencies"][bridge.BUNDLE_NAME] = "link:" + value.replace("\\", "/")
                if bridge.BUNDLE_NAME not in manifest["dsh"]["profile"]["bundles"]:
                    manifest["dsh"]["profile"]["bundles"].append(bridge.BUNDLE_NAME)
            elif command == "remove":
                assert value == bridge.BUNDLE_NAME
                manifest["dependencies"].pop(bridge.BUNDLE_NAME, None)
                manifest["dsh"]["profile"]["bundles"].remove(bridge.BUNDLE_NAME)
            else:
                raise AssertionError(argv)
            (path / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="Done\n", stderr="")
        assert argv[1:] == ["--profile", "web", "--dump-config"]
        manifest = json.loads((path / "package.json").read_text(encoding="utf-8"))
        layers = [(path / "cordis.patch.yml").read_text(encoding="utf-8")]
        if bridge.BUNDLE_NAME in manifest["dsh"]["profile"]["bundles"]:
            entry = manifest["dependencies"][bridge.BUNDLE_NAME]
            bundle = Path(entry[5:].replace("/", "\\"))
            layers.append((bundle / "cordis.patch.yml").read_text(encoding="utf-8"))
        return SimpleNamespace(returncode=0, stdout="\n".join(layers), stderr="")


def test_sync_is_idempotent_and_preserves_other_profile_entries(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    first = bridge.sync_dsh(install, worker, profile="web", dsh_home=home)
    assert first["status"] == "configured"
    assert first["knowledge"] == first["runtime"] == "configured"
    assert first["guidance"] == "updated"
    assert first["tool_probe"] == "host_reload_required"
    assert len([call for call in fake.calls if "add" in call]) == 1
    first_patch = (install / bridge.BUNDLE_RELATIVE / "cordis.patch.yml").read_bytes()
    assert b"serverName: halcon-runtime" in first_patch
    original = (home / "profiles" / "web" / "cordis.patch.yml").read_bytes()
    second = bridge.sync_dsh(install, worker, profile="web", dsh_home=home)
    assert second["status"] == "configured"
    assert second["guidance"] == "unchanged"
    assert (install / bridge.BUNDLE_RELATIVE / "cordis.patch.yml").read_bytes() == first_patch
    assert (home / "profiles" / "web" / "cordis.patch.yml").read_bytes() == original
    manifest = json.loads((home / "profiles" / "web" / "package.json").read_text())
    assert manifest["dsh"]["profile"]["bundles"].count(bridge.BUNDLE_NAME) == 1
    assert manifest["dependencies"]["other-plugin"] == "0.1.0"


def test_uninstall_only_removes_our_bundle_and_guidance(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, _ = sandbox
    before = (home / "profiles" / "web" / "cordis.patch.yml").read_bytes()
    bridge.sync_dsh(install, worker, dsh_home=home)
    result = bridge.remove_dsh(install)
    assert result["status"] == "removed"
    assert result["results"][0]["guidance"] == "removed"
    assert bridge.remove_dsh(install)["status"] == "untracked"
    manifest = json.loads((home / "profiles" / "web" / "package.json").read_text())
    assert bridge.BUNDLE_NAME not in manifest["dependencies"]
    assert manifest["dependencies"]["other-plugin"] == "0.1.0"
    assert (home / "profiles" / "web" / "cordis.patch.yml").read_bytes() == before
    guidance = (home / "AGENTS.md").read_bytes()
    assert guidance.strip() == b"User instructions"
    assert b"halcon-mcp:begin" not in guidance
    assert not (install / bridge.BUNDLE_RELATIVE / "package.json").exists()
    assert not (install / bridge.BUNDLE_RELATIVE / "cordis.patch.yml").exists()


def test_foreign_server_name_blocks_all_writes(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, _ = sandbox
    patch = home / "profiles" / "web" / "cordis.patch.yml"
    patch.write_text("  serverName: halcon\n", encoding="utf-8")
    with pytest.raises(LifecycleError, match="同名"):
        bridge.sync_dsh(install, worker, dsh_home=home)
    assert not (install / bridge.BUNDLE_RELATIVE).exists()
    assert (home / "AGENTS.md").read_bytes() == b"User instructions\r\n"


def test_foreign_bundle_link_blocks_all_writes(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, _ = sandbox
    file = home / "profiles" / "web" / "package.json"
    data = json.loads(file.read_text())
    data["dependencies"][bridge.BUNDLE_NAME] = "link:D:/somebody-else/bundle"
    data["dsh"]["profile"]["bundles"].append(bridge.BUNDLE_NAME)
    file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(LifecycleError, match="第三方"):
        bridge.sync_dsh(install, worker, dsh_home=home)
    assert not (install / bridge.BUNDLE_RELATIVE).exists()


def test_bootstrap_missing_still_registers_knowledge(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, _, _ = sandbox
    result = bridge.sync_dsh(install, None, dsh_home=home)
    assert result["knowledge"] == "configured"
    assert result["runtime"] == "bootstrap_missing"
    patch = (install / bridge.BUNDLE_RELATIVE / "cordis.patch.yml").read_text(encoding="utf-8")
    assert "serverName: halcon\n" in patch
    assert "serverName: halcon-runtime\n" not in patch


def test_user_modified_bundle_is_preserved_on_uninstall(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, _ = sandbox
    bridge.sync_dsh(install, worker, dsh_home=home)
    source = install / bridge.BUNDLE_RELATIVE / "cordis.patch.yml"
    source.write_bytes(source.read_bytes() + b"# User change\n")
    with pytest.raises(LifecycleError, match="被修改"):
        bridge.remove_dsh(install)
    data = json.loads((home / "profiles" / "web" / "package.json").read_text())
    assert bridge.BUNDLE_NAME in data["dependencies"]


def test_user_modified_bundle_manifest_is_preserved_on_uninstall(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, _ = sandbox
    bridge.sync_dsh(install, worker, dsh_home=home)
    source = install / bridge.BUNDLE_RELATIVE / "package.json"
    source.write_bytes(source.read_bytes() + b" ")
    with pytest.raises(LifecycleError, match="被修改"):
        bridge.remove_dsh(install)
    data = json.loads((home / "profiles" / "web" / "package.json").read_text())
    assert bridge.BUNDLE_NAME in data["dependencies"]


def test_cli_dispatch_and_preexisting_profile_requirement(
    sandbox: tuple[Path, Path, Path, FakeDsh],
    capsys: pytest.CaptureFixture[str],
) -> None:
    install, home, worker, _ = sandbox
    assert main([
        "--home", str(install), "lifecycle", "dsh-sync",
        "--dsh-home", str(home), "--runtime-python", str(worker), "--json",
    ]) == 0
    assert json.loads(capsys.readouterr().out)["strategy"] == "official-dsh-mcp-client-bundle"
    assert main(["--home", str(install), "lifecycle", "dsh-remove", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "removed"
    with pytest.raises(LifecycleError, match="不存在"):
        bridge.sync_dsh(install, worker, profile="fresh", dsh_home=home)


def test_multiple_profiles_must_not_share_bundle_source(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, _ = sandbox
    bridge.sync_dsh(install, worker, dsh_home=home)
    other = home / "profiles" / "other"
    other.mkdir()
    (other / "package.json").write_text(json.dumps({
        "name": "dsh-profile-other", "dependencies": {},
        "dsh": {"profile": {"bundles": []}},
    }), encoding="utf-8")
    with pytest.raises(LifecycleError, match="单一 DSH Profile"):
        bridge.sync_dsh(install, worker, profile="other", dsh_home=home)
    manifest = json.loads((home / "profiles" / "web" / "package.json").read_text())
    assert bridge.BUNDLE_NAME in manifest["dependencies"]


def test_failed_cli_install_does_not_leave_untracked_bundle(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    fake.fail_add = True
    with pytest.raises(LifecycleError, match="退出码"):
        bridge.sync_dsh(install, worker, dsh_home=home)
    assert not (install / bridge.BUNDLE_RELATIVE / "package.json").exists()
    manifest = json.loads((home / "profiles" / "web" / "package.json").read_text())
    assert bridge.BUNDLE_NAME not in manifest["dependencies"]
