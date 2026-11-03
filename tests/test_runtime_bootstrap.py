"""Installer Runtime bootstrap: isolated root, version matching and failure gates."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from halcon_mcp.cli.main import build_parser
from halcon_mcp.runtime import bootstrap


def _halcon_root(workdir: Path, version: str = "24.11.1.0") -> Path:
    halcon = workdir / "external-halcon"
    halcon.mkdir(exist_ok=True)
    (halcon / "version.txt").write_text(version, encoding="utf-8")
    return halcon


@pytest.mark.parametrize(
    ("halcon", "expected"),
    [("24.11.1.0", "24111.0.0"), ("24.11.2.0", "24112.0.0"), ("24.11.3.2", "24113.0.0")],
)
def test_pins_binding_to_installed_halcon_revision(
    workdir: Path,
    halcon: str,
    expected: str,
) -> None:
    assert bootstrap.required_binding(_halcon_root(workdir, halcon)) == expected


@pytest.mark.parametrize("bad", ["23.11.1.0", "24.05.1.0", "24.11.dev"])
def test_rejects_unsupported_halcon(workdir: Path, bad: str) -> None:
    with pytest.raises(bootstrap.RuntimeBootstrapError, match="24.11"):
        bootstrap.required_binding(_halcon_root(workdir, bad))


def test_reuses_healthy_install_root_venv_without_pip(
    monkeypatch: pytest.MonkeyPatch,
    workdir: Path,
) -> None:
    python = workdir / "runtime" / ".venv" / "Scripts" / "python.exe"
    python.parent.mkdir(parents=True)
    python.write_bytes(b"fake-python")
    monkeypatch.setattr(bootstrap, "_binding_ok", lambda path, version, env: path == python)
    monkeypatch.setattr(bootstrap, "_run", lambda *a, **kw: pytest.fail("must not run pip"))
    result = bootstrap.prepare_runtime(
        workdir,
        _halcon_root(workdir),
        allow_download=False,
    )
    assert result.python == python
    assert result.reused
    assert result.binding == "24111.0.0"


def test_bootstrap_installs_to_private_venv_using_existing_python(
    monkeypatch: pytest.MonkeyPatch,
    workdir: Path,
) -> None:
    system_python = workdir / "system-python.exe"
    system_python.write_bytes(b"stub")
    installed = False
    private = workdir / "runtime" / ".venv" / "Scripts" / "python.exe"
    commands: list[list[str]] = []

    def valid_base(candidate: Path, env: dict[str, str]) -> bool:
        return candidate.exists()

    def binding_ok(candidate: Path, version: str, env: dict[str, str]) -> bool:
        return installed and candidate == private

    def run(command: list[str], env: dict[str, str], *, timeout: int = 180) -> str:
        nonlocal installed
        commands.append(command)
        assert Path(env["TMP"]).is_relative_to(workdir / "runtime")
        if command[2] == "venv":
            private.parent.mkdir(parents=True)
            private.write_bytes(b"stub")
        if command[2] == "pip":
            installed = True
        return ""

    monkeypatch.setattr(bootstrap, "_valid_base", valid_base)
    monkeypatch.setattr(bootstrap, "_binding_ok", binding_ok)
    monkeypatch.setattr(bootstrap, "_run", run)
    result = bootstrap.prepare_runtime(
        workdir,
        _halcon_root(workdir),
        base_python=system_python,
        allow_download=False,
    )
    assert result.python == private
    assert not result.reused
    assert result.source == "system"
    assert any("mvtec-halcon==24111.0.0" in part for part in commands[-1])
    assert all(str(workdir / "runtime") in str(c[-1]) or "venv" not in c for c in commands)


def test_no_compatible_python_and_no_download_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    workdir: Path,
) -> None:
    monkeypatch.setattr(bootstrap, "_valid_base", lambda *a: False)
    monkeypatch.setattr(bootstrap, "_binding_ok", lambda *a: False)
    with pytest.raises(bootstrap.RuntimeBootstrapError, match="禁止自动下载"):
        bootstrap.prepare_runtime(
            workdir,
            _halcon_root(workdir),
            allow_download=False,
        )


def test_portable_python_extracts_only_official_tools_tree(
    monkeypatch: pytest.MonkeyPatch,
    workdir: Path,
) -> None:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as zf:
        zf.writestr("tools/python.exe", b"python-stub")
        zf.writestr("tools/LICENSE.txt", b"PSF")
        zf.writestr("_rels/x.txt", b"ignore")
    monkeypatch.setattr(
        bootstrap.urllib.request,
        "urlopen",
        lambda *a, **k: io.BytesIO(stream.getvalue()),
    )
    monkeypatch.setattr(bootstrap, "_valid_base", lambda p, e: p.exists())
    root = workdir / "runtime"
    root.mkdir()
    python = bootstrap._download_portable_python(root, {"PATH": ""})
    assert python.read_bytes() == b"python-stub"
    assert (root / "python" / "LICENSE.txt").read_bytes() == b"PSF"
    assert not (root / "python" / "_rels").exists()
    assert not (root / ".python-nuget-download").exists()


@pytest.mark.parametrize(
    ("installed_binding", "native_version", "expected"),
    [
        ("24111.0.0", "24.11.1", True),
        ("24111.0.0", "24.11.1.0", True),
        ("24111.0.0", "24.11.1.2", True),
        ("24111.0.0", "24.11.10", False),
        ("24111.0.0", "24.11.2", False),
        ("24111.0.0", "24.12.1", False),
        ("24111.0.0", "24.11.1beta", False),
        ("24111.0.0", "24.11.1.0.extra", False),
        ("24112.0.0", "24.11.1", False),
    ],
)
def test_binding_accepts_short_and_full_native_versions(
    monkeypatch: pytest.MonkeyPatch,
    workdir: Path,
    installed_binding: str,
    native_version: str,
    expected: bool,
) -> None:
    python = workdir / "python.exe"
    python.write_bytes(b"fake")
    monkeypatch.setattr(
        bootstrap,
        "_run",
        lambda *args, **kwargs: (
            '{"binding": "' + installed_binding + '", "halcon": "' + native_version + '"}'
        ),
    )
    assert bootstrap._binding_ok(python, "24111.0.0", {"PATH": ""}) is expected


def test_binding_rejects_mismatched_native_revision(
    monkeypatch: pytest.MonkeyPatch,
    workdir: Path,
) -> None:
    python = workdir / "python.exe"
    python.write_bytes(b"fake")
    monkeypatch.setattr(
        bootstrap,
        "_run",
        lambda *args, **kwargs: '{"binding": "24111.0.0", "halcon": "24.11.2.0"}',
    )
    assert not bootstrap._binding_ok(python, "24111.0.0", {"PATH": ""})


def test_portable_archive_rejects_path_escape(
    monkeypatch: pytest.MonkeyPatch,
    workdir: Path,
) -> None:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as zf:
        zf.writestr("tools/../outside.txt", b"unsafe")
    monkeypatch.setattr(
        bootstrap.urllib.request,
        "urlopen",
        lambda *args, **kwargs: io.BytesIO(stream.getvalue()),
    )
    root = workdir / "runtime"
    root.mkdir()
    with pytest.raises(bootstrap.RuntimeBootstrapError, match="非法路径"):
        bootstrap._download_portable_python(root, {"PATH": ""})
    assert not (root / "outside.txt").exists()


def test_cli_runtime_bootstrap_flags() -> None:
    args = build_parser().parse_args(
        [
            "--home",
            "D:/test-install",
            "runtime",
            "bootstrap",
            "--halcon-root",
            "F:/HALCON",
            "--python",
            "C:/Python312/python.exe",
            "--no-download",
            "--json",
        ]
    )
    assert args.runtime_action == "bootstrap"
    assert args.no_download
    assert args.python == Path("C:/Python312/python.exe")


def test_installer_gates_runtime_registration_after_bootstrap() -> None:
    iss = (Path(__file__).resolve().parents[1] / "packaging" / "halcon-mcp.iss").read_text(
        encoding="utf-8"
    )
    assert "RuntimeSetupSucceeded := BootstrapRuntime;" in iss
    assert "runtime bootstrap --halcon-root" in iss
    assert "if RuntimeSetupSucceeded then" in iss
    assert "SyncSelectedAgent" in iss
    assert "RuntimeBootstrapNote" in iss
    assert "agent-registration.txt" in iss
    assert "runtime\\bootstrap-result.json" in iss
