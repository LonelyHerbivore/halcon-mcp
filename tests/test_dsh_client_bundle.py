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
            "dependencies": {"other-plugin": "0.1.0", "@deepseek-ai/dsh-mcp-client": "0.2.2-rc.1"},
            "dsh": {"profile": {"bundles": ["@deepseek-ai/dsh-base"]}},
        }), encoding="utf-8",
    )
    client = profile / "node_modules" / "@deepseek-ai" / "dsh-mcp-client"
    client.mkdir(parents=True)
    (client / "package.json").write_text(
        json.dumps({"name": "@deepseek-ai/dsh-mcp-client", "version": "0.2.2-rc.1"}),
        encoding="utf-8",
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
        self.fail_add_after_register = False
        self.fail_remove = False
        self.fail_client_add = False
        self.version = "0.2.2-rc.1"

    def run(self, argv: list[str], **kwargs: object) -> SimpleNamespace:
        assert kwargs["env"]["DSH_HOME"] == str(self.home)
        self.calls.append(argv)
        if argv[1:] == ["--version"]:
            return SimpleNamespace(returncode=0, stdout=self.version + "\n", stderr="")
        profile_name = argv[3] if argv[1] == "plugin" else argv[2]
        path = self.home / "profiles" / profile_name
        if argv[1] == "plugin":
            assert argv[2:4] == ["--profile", profile_name]
            command, value = argv[4:6]
            if command == "add" and value.startswith("@deepseek-ai/dsh-mcp-client@"):
                if self.fail_client_add:
                    return SimpleNamespace(returncode=1, stdout="", stderr="unavailable")
                version = value.rsplit("@", 1)[-1]
                manifest = json.loads((path / "package.json").read_text(encoding="utf-8"))
                manifest["dependencies"]["@deepseek-ai/dsh-mcp-client"] = version
                (path / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
                package = path / "node_modules" / "@deepseek-ai" / "dsh-mcp-client"
                package.mkdir(parents=True, exist_ok=True)
                (package / "package.json").write_text(
                    json.dumps({"name": "@deepseek-ai/dsh-mcp-client", "version": version}),
                    encoding="utf-8",
                )
                return SimpleNamespace(returncode=0, stdout="Done\n", stderr="")
            if command == "add" and self.fail_add:
                return SimpleNamespace(returncode=1, stdout="", stderr="failed")
            if command == "remove" and self.fail_remove:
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
            if command == "add" and self.fail_add_after_register:
                return SimpleNamespace(returncode=1, stdout="", stderr="failed after link")
            return SimpleNamespace(returncode=0, stdout="Done\n", stderr="")
        assert argv[1:] == ["--profile", profile_name, "--dump-config"]
        manifest = json.loads((path / "package.json").read_text(encoding="utf-8"))
        layers = [(path / "cordis.patch.yml").read_text(encoding="utf-8")]
        if bridge.BUNDLE_NAME in manifest["dsh"]["profile"]["bundles"]:
            entry = manifest["dependencies"][bridge.BUNDLE_NAME]
            bundle = Path(entry[5:].replace("/", "\\"))
            layers.append((bundle / "cordis.patch.yml").read_text(encoding="utf-8"))
        return SimpleNamespace(returncode=0, stdout="\n".join(layers), stderr="")


def _clone_profile(home: Path, name: str) -> Path:
    source = home / "profiles" / "web"
    target = home / "profiles" / name
    target.mkdir(parents=True)
    (target / "package.json").write_bytes((source / "package.json").read_bytes())
    (target / "cordis.patch.yml").write_bytes((source / "cordis.patch.yml").read_bytes())
    source_client = source / "node_modules" / "@deepseek-ai" / "dsh-mcp-client" / "package.json"
    target_client = target / "node_modules" / "@deepseek-ai" / "dsh-mcp-client" / "package.json"
    target_client.parent.mkdir(parents=True)
    target_client.write_bytes(source_client.read_bytes())
    return target


def test_four_profiles_preserve_shared_guidance_and_foreign_dependencies(
    sandbox: tuple[Path, Path, Path, FakeDsh],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install, home, worker, fake = sandbox
    for name in ("desktop", "headless", "dsh-tui"):
        _clone_profile(home, name)
    cli = "C:/Users/Test/AppData/Local/Programs/DeepSeek Harness/resources/runtime/cli/bin/dsh.cmd"
    monkeypatch.setattr(bridge, "_find_desktop_cli", lambda: cli)
    profiles = ("web", "desktop", "headless", "dsh-tui")
    original = {
        name: (home / "profiles" / name / "cordis.patch.yml").read_bytes()
        for name in profiles
    }
    for name in profiles:
        result = bridge.sync_dsh(install, worker, profile=name, dsh_home=home)
        assert result["status"] == "configured"
        assert result["profile"] == name
        assert result["guidance"] in ("updated", "unchanged")
        assert (bridge._bundle_for_profile(install, name) / "package.json").exists()
    assert len({bridge._bundle_for_profile(install, name) for name in profiles}) == 4
    assert b"halcon-mcp:begin" in (home / "AGENTS.md").read_bytes()
    result = bridge.remove_dsh(install)
    assert result["status"] == "removed"
    assert len(result["results"]) == 4
    assert [entry["guidance"] for entry in result["results"]] == [
        "shared_preserved", "shared_preserved", "shared_preserved", "removed",
    ]
    assert b"halcon-mcp:begin" not in (home / "AGENTS.md").read_bytes()
    for name in profiles:
        target = home / "profiles" / name
        assert (target / "cordis.patch.yml").read_bytes() == original[name]
        manifest = json.loads((target / "package.json").read_text(encoding="utf-8"))
        assert bridge.BUNDLE_NAME not in manifest["dependencies"]
        assert manifest["dependencies"]["other-plugin"] == "0.1.0"
    assert bridge.remove_dsh(install)["status"] == "untracked"
    assert all("add" in call or "remove" in call or "--dump-config" in call or "--version" in call for call in fake.calls)


def test_failed_second_profile_does_not_remove_first_profile_or_guidance(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    _clone_profile(home, "headless")
    bridge.sync_dsh(install, worker, profile="web", dsh_home=home)
    fake.fail_add = True
    with pytest.raises(LifecycleError):
        bridge.sync_dsh(install, worker, profile="headless", dsh_home=home)
    assert b"halcon-mcp:begin" in (home / "AGENTS.md").read_bytes()
    web_manifest = json.loads((home / "profiles" / "web" / "package.json").read_text())
    assert bridge.BUNDLE_NAME in web_manifest["dependencies"]
    fake.fail_add = False
    assert bridge.remove_dsh(install)["status"] == "removed"
    assert b"halcon-mcp:begin" not in (home / "AGENTS.md").read_bytes()


@pytest.mark.parametrize(
    "installation_folder",
    ["DeepSeek Harness", "DeepSeekHarness"],
)
def test_desktop_cli_accepts_both_official_directory_names(installation_folder: str) -> None:
    cli = f"D:/程序/{installation_folder}/resources/runtime/cli/bin/dsh.cmd"
    assert bridge._desktop_cli(cli)
    assert not bridge._desktop_cli("dsh.cmd")
    assert not bridge._desktop_cli(f"D:/程序/{installation_folder}/other/dsh.cmd")


def test_desktop_custom_drive_without_path_registers_via_installer_lookup(
    sandbox: tuple[Path, Path, Path, FakeDsh],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install, home, worker, fake = sandbox
    _clone_profile(home, "desktop")
    custom_root = home / "DeepSeekHarness"
    bundled_cli = custom_root / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    bundled_cli.parent.mkdir(parents=True)
    bundled_cli.write_text("@echo off", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(home / "no-default-install"))
    monkeypatch.setattr(bridge.shutil, "which", lambda _: None)
    monkeypatch.setattr(bridge, "_desktop_registry_roots", lambda: [custom_root])
    assert bridge._find_desktop_cli() == str(bundled_cli)

    result = bridge.sync_dsh(install, worker, profile="desktop", dsh_home=home)
    assert result["status"] == "configured"
    assert result["profile"] == "desktop"
    assert fake.calls[0][0] == str(bundled_cli)


def test_desktop_rejects_non_desktop_cli(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, _ = sandbox
    _clone_profile(home, "desktop")
    with pytest.raises(LifecycleError, match="桌面端内置"):
        bridge.sync_dsh(install, worker, profile="desktop", dsh_home=home, dsh_command="dsh.cmd")
    assert not (bridge._bundle_for_profile(install, "desktop") / "package.json").exists()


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


def test_missing_official_client_installs_exact_dsh_version_first(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    profile = home / "profiles" / "web"
    manifest_path = profile / "package.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["dependencies"]["@deepseek-ai/dsh-mcp-client"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    (profile / "node_modules" / "@deepseek-ai" / "dsh-mcp-client" / "package.json").unlink()
    outcome = bridge.sync_dsh(install, worker, dsh_home=home)
    assert outcome["client"] == "installed"
    adds = [call for call in fake.calls if "add" in call]
    assert len(adds) == 2
    assert adds[0][-1] == "@deepseek-ai/dsh-mcp-client@0.2.2-rc.1"
    assert adds[1][-1].endswith("halcon-mcp-bundle")
    assert bridge.sync_dsh(install, worker, dsh_home=home)["client"] == "reused"
    assert bridge.remove_dsh(install)["status"] == "removed"
    after = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert after["dependencies"]["@deepseek-ai/dsh-mcp-client"] == "0.2.2-rc.1"


def test_broken_official_client_is_repaired_via_pinned_cli(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    module = home / "profiles" / "web" / "node_modules" / "@deepseek-ai" / "dsh-mcp-client" / "package.json"
    module.unlink()
    outcome = bridge.sync_dsh(install, worker, dsh_home=home)
    assert outcome["client"] == "installed"
    adds = [call for call in fake.calls if "add" in call]
    assert adds[0][-1] == "@deepseek-ai/dsh-mcp-client@0.2.2-rc.1"


def test_foreign_incompatible_client_version_is_not_overwritten(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    path = home / "profiles" / "web" / "package.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["dependencies"]["@deepseek-ai/dsh-mcp-client"] = "0.1.0"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(LifecycleError, match="版本冲突"):
        bridge.sync_dsh(install, worker, dsh_home=home)
    assert path.read_bytes() == before
    assert not any("add" in call for call in fake.calls)


def test_invalid_client_package_metadata_refuses_registration(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, _ = sandbox
    package = home / "profiles" / "web" / "node_modules" / "@deepseek-ai" / "dsh-mcp-client" / "package.json"
    package.write_text("[]", encoding="utf-8")
    with pytest.raises(LifecycleError, match="版本冲突"):
        bridge.sync_dsh(install, worker, dsh_home=home)
    assert not (install / bridge.BUNDLE_RELATIVE).exists()


def test_official_client_install_failure_keeps_bundle_and_guidance_absent(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    path = home / "profiles" / "web" / "package.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    del manifest["dependencies"]["@deepseek-ai/dsh-mcp-client"]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    fake.fail_client_add = True
    with pytest.raises(LifecycleError, match="官方 MCP Client"):
        bridge.sync_dsh(install, worker, dsh_home=home)
    assert not (install / bridge.BUNDLE_RELATIVE).exists()
    assert (home / "AGENTS.md").read_bytes() == b"User instructions\r\n"


def test_runtime_python_upgrade_updates_only_owned_bundle(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    bridge.sync_dsh(install, worker, dsh_home=home)
    original_foreign = (home / "profiles" / "web" / "cordis.patch.yml").read_bytes()
    second = worker.parent / "python-new.exe"
    second.write_bytes(b"second runtime")
    upgraded = bridge.sync_dsh(install, second, dsh_home=home)
    assert upgraded["status"] == "configured"
    assert upgraded["client"] == "reused"
    source = (install / bridge.BUNDLE_RELATIVE / "cordis.patch.yml").read_text(encoding="utf-8")
    assert json.dumps(str(second)) in source
    assert json.dumps(str(worker)) not in source
    assert (home / "profiles" / "web" / "cordis.patch.yml").read_bytes() == original_foreign
    assert len([call for call in fake.calls if "add" in call]) == 2
    assert bridge.remove_dsh(install)["status"] == "removed"
    assert (home / "profiles" / "web" / "cordis.patch.yml").read_bytes() == original_foreign


def test_foreign_name_conflict_does_not_trigger_official_client_install(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    profile = home / "profiles" / "web"
    manifest_path = profile / "package.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["dependencies"]["@deepseek-ai/dsh-mcp-client"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    (profile / "cordis.patch.yml").write_text("  serverName: halcon\n", encoding="utf-8")
    with pytest.raises(LifecycleError, match="同名"):
        bridge.sync_dsh(install, worker, dsh_home=home)
    assert not any("add" in call for call in fake.calls)


@pytest.mark.parametrize("version", ["0.1.7-rc.2", "0.1.9", "bad"])
def test_dsh_below_020_rejected_before_any_registration(
    sandbox: tuple[Path, Path, Path, FakeDsh], version: str,
) -> None:
    install, home, worker, fake = sandbox
    fake.version = version
    with pytest.raises(LifecycleError, match="0.2.0"):
        bridge.sync_dsh(install, worker, dsh_home=home)
    assert not (install / bridge.BUNDLE_RELATIVE).exists()
    assert not any("add" in call for call in fake.calls)


def test_dsh_020_release_candidate_is_accepted(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    fake.version = "0.2.0-rc.2"
    profile = home / "profiles" / "web"
    manifest_file = profile / "package.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    manifest["dependencies"]["@deepseek-ai/dsh-mcp-client"] = fake.version
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    package = profile / "node_modules" / "@deepseek-ai" / "dsh-mcp-client" / "package.json"
    package.write_text(json.dumps({
        "name": "@deepseek-ai/dsh-mcp-client", "version": fake.version,
    }), encoding="utf-8")
    result = bridge.sync_dsh(install, worker, dsh_home=home)
    assert result["client_version"] == fake.version
    assert result["client"] == "reused"
    assert ">=0.2.0-rc.1" in (install / bridge.BUNDLE_RELATIVE / "package.json").read_text(
        encoding="utf-8"
    )
    assert bridge.remove_dsh(install)["status"] == "removed"


def test_dsh_cli_failure_writes_actionable_receipt_and_success_clears_it(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    fake.version = "0.1.7-rc.2"
    command = [
        "--home", str(install), "lifecycle", "dsh-sync",
        "--dsh-home", str(home), "--runtime-python", str(worker),
    ]
    assert main(command) == 2
    report = install / "logs" / "dsh-sync-error.txt"
    assert "要求 0.2.0" in report.read_text(encoding="utf-8")
    fake.version = "0.2.2-rc.1"
    assert main(command) == 0
    assert not report.exists()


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


def test_resync_rejects_user_modified_owned_bundle(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    bridge.sync_dsh(install, worker, dsh_home=home)
    managed = install / bridge.BUNDLE_RELATIVE / "cordis.patch.yml"
    managed.write_bytes(managed.read_bytes() + b"# user change\n")
    modified = managed.read_bytes()
    add_calls = sum("add" in call for call in fake.calls)
    with pytest.raises(LifecycleError, match="被修改"):
        bridge.sync_dsh(install, worker, dsh_home=home)
    assert managed.read_bytes() == modified
    assert sum("add" in call for call in fake.calls) == add_calls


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


def test_uninstall_recovers_after_guidance_cleanup_failure(
    sandbox: tuple[Path, Path, Path, FakeDsh],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install, home, worker, fake = sandbox
    bridge.sync_dsh(install, worker, dsh_home=home)
    original = bridge.update_guidance
    fails = 0

    def flaky(path: Path, action: str = "install") -> object:
        nonlocal fails
        if action == "remove" and fails == 0:
            fails += 1
            raise OSError("Guidance file is temporarily locked")
        return original(path, action)

    monkeypatch.setattr(bridge, "update_guidance", flaky)
    with pytest.raises(OSError, match="locked"):
        bridge.remove_dsh(install)
    assert sum("remove" in call for call in fake.calls) == 1
    result = bridge.remove_dsh(install)
    assert result["status"] == "removed"
    assert sum("remove" in call for call in fake.calls) == 1
    assert bridge.remove_dsh(install)["status"] == "untracked"
    assert b"halcon-mcp:begin" not in (home / "AGENTS.md").read_bytes()


def test_uninstall_retry_refuses_foreign_replacement(
    sandbox: tuple[Path, Path, Path, FakeDsh],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install, home, worker, _ = sandbox
    bridge.sync_dsh(install, worker, dsh_home=home)
    original = bridge.update_guidance

    def fail_once(path: Path, action: str = "install") -> object:
        if action == "remove":
            raise OSError("locked")
        return original(path, action)

    monkeypatch.setattr(bridge, "update_guidance", fail_once)
    with pytest.raises(OSError, match="locked"):
        bridge.remove_dsh(install)
    manifest_path = home / "profiles" / "web" / "package.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["dependencies"][bridge.BUNDLE_NAME] = "link:D:/foreign/bundle"
    manifest["dsh"]["profile"]["bundles"].append(bridge.BUNDLE_NAME)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(LifecycleError, match="被替换"):
        bridge.remove_dsh(install)
    assert (install / bridge.BUNDLE_RELATIVE / "package.json").is_file()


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


def test_invalid_profile_path_is_rejected_without_touching_web(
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
    with pytest.raises(LifecycleError, match="DSH Home 或 Profile 非法"):
        bridge.sync_dsh(install, worker, profile="../other", dsh_home=home)
    manifest = json.loads((home / "profiles" / "web" / "package.json").read_text())
    assert bridge.BUNDLE_NAME in manifest["dependencies"]


def test_failed_rollback_retains_linked_bundle_source(
    sandbox: tuple[Path, Path, Path, FakeDsh],
) -> None:
    install, home, worker, fake = sandbox
    fake.fail_add_after_register = True
    fake.fail_remove = True
    with pytest.raises(LifecycleError, match="回滚"):
        bridge.sync_dsh(install, worker, dsh_home=home)
    # The plugin is still linked. Removing its source would corrupt DSH startup.
    manifest = json.loads((home / "profiles" / "web" / "package.json").read_text())
    assert bridge.BUNDLE_NAME in manifest["dependencies"]
    assert (install / bridge.BUNDLE_RELATIVE / "package.json").is_file()
    assert (install / bridge.BUNDLE_RELATIVE / "cordis.patch.yml").is_file()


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
