# Installer: installation-root Runtime Python bootstrap

## Decision (2026-11-03)

Preserve one HALCON MCP installation root, the separate knowledge/runtime MCP
registrations and the existing PyInstaller executable. The Runtime worker uses
a **private Python venv at <install-root>\runtime\.venv**. A system Python can be
used only as the *base interpreter* to create it; pip does not install
mvtec-halcon into that system Python.

The setup operation tests the installed native HALCON version and selects an
exact matching MVTec PyPI binding (for example HALCON 24.11.1.0 requires
mvtec-halcon==24111.0.0). It verifies HALCON import and executes a minimal
HDevelop program using the actual Runtime Worker before the runtime MCP is
registered.

### Python availability

1. Prefer an existing x64 CPython 3.11/3.12 with venv and ensurepip. Preserve
   the current installed Python and its site-packages.
2. If none is available, download the official CPython 3.12.10 NuGet distribution
   over HTTPS and unpack its tools tree under <install-root>\runtime\python.
   This requires network access unless a compatible Python already exists.
3. Create <install-root>\runtime\.venv from that interpreter.
4. Install the exact version of mvtec-halcon from PyPI into the private venv.
   For offline deployments, prepare the matching Windows wheel separately and
   run the CLI with --wheel-dir. MVTec proprietary libraries, documentation,
   installed DLLs, HALCON packages and licenses are never bundled into the
   Setup.exe.
5. Use process-local DLL/PATH settings derived from the selected HALCON root.
   Never modify machine-wide Python installations or environment variables.

### Failure behavior

If downloading or installing the binding, importing native DLLs, loading
HDevelop, or executing HDevelop fails, runtime/bootstrap-result.json records
the error and installer registration skips halcon-runtime for selected agents.
Knowledge MCP registration and guidance still proceed. The installer records
the Runtime failure in agent-registration.txt. A previous runtime registration
may remain in an existing client configuration and should be reviewed manually.

Repeated Setup on a healthy private venv reuses it. A changed HALCON patch
revision triggers a matching binding installation. The install root is preserved
on upgrade; uninstall removes the generated runtime directory. Installation
without network needs pre-provisioned Python and a locally supplied matching
wheel. A native HALCON installation and valid license remain prerequisites.

### Existing Agent registrations and safe uninstall (2026-11-03)

A same-name Claude Code MCP is updated automatically only when its
`command` and `args` prove it belongs to the current installation root.
The same check protects Codex's TOML configuration. Unrelated same-name
entries are preserved, and an explicit failure is recorded. Original-user
config paths are tracked in `config/installer-agent-owners.json` (without
client secrets), after a successful sync; failures roll back the config.
Installer elevation and original-user profile must match for automatic
registration; otherwise it reports failure and avoids cross-account edits.

During uninstall, the installed executable checks exact process paths
before file removal, allowing an explicit user-approved force stop or
cancellation. Uninstall cleanup uses `Exec` (supported by the uninstaller)
and the recorded config paths. Only entries with matching executable
path and start arguments and only HALCON MCP marked guidance blocks are
removed. No installed Agent CLI is required for removal. Silent uninstall
aborts when those processes are still active. Logs are preserved under
`logs/uninstall-registration.txt` unless the user chooses to delete data.
Actual Setup/Uninstall interaction on a separate clean machine remains unverified.

### Manual retry / diagnostic

    "F:\HALCON-MCP\halcon-mcp.exe" runtime bootstrap --halcon-root "<HALCON root>" --python "<system Python>" --json

If using offline wheels:

    "F:\HALCON-MCP\halcon-mcp.exe" runtime bootstrap --halcon-root "<HALCON root>" --wheel-dir "<wheel directory>" --no-download --json

The paths above are **examples** and the actual installation root can be any
user-selected drive. All generated files are kept under that root. On Windows
the Bootstrap process sets TEMP/TMP and disables pip caches for its subprocesses.

### Verification and remaining limits

- Automated tests: binding version mapping, installed venv reuse, system Python
  path, portable NuGet extraction and registration failure gating.
- Installer compiler validates Inno Setup syntax and file layout.
- Frozen worker test covers HDevelop validate/run and captures no MVTec
  proprietary package in Setup.
- Clean-machine installation and offline/no-Python installation should be
  separately exercised in a test VM; deployment claims stay UNVERIFIED until
  this is done.
