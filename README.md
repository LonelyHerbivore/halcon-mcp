<p align="right">
  <a href="./README.md">English</a> · <a href="./README.zh-CN.md">简体中文</a>
</p>

<div align="center">

<h1>HALCON MCP</h1>

<p><strong>A local toolbox for AI agents working with MVTec HALCON 24.11 (HDevelop).</strong></p>

<p>Look up official operators, examples, and guides offline — then edit <code>.hdev/.hdvp/.hdpl</code> files, run real HDevEngine code, inspect overlays, and sweep parameters on your own machine.</p>

<p>
  <a href="#showcase">Showcase</a> ·
  <a href="#two-servers">Two Servers</a> ·
  <a href="#tools">22 Tools</a> ·
  <a href="#installation">Installation</a> ·
  <a href="#clients">Clients</a> ·
  <a href="#limitations">Limitations</a>
</p>

<p>
  <img src="https://img.shields.io/badge/protocol-MCP-1f6feb?style=flat-square" alt="MCP" />
  <img src="https://img.shields.io/badge/HALCON-24.11-2ea043?style=flat-square" alt="HALCON 24.11" />
  <img src="https://img.shields.io/badge/platform-Windows%20x64-0969da?style=flat-square" alt="Windows x64" />
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat-square" alt="Python 3.11+" />
</p>

</div>

---

## Why build this?

If you have ever tried asking an AI coding agent to write HALCON algorithms, you have probably hit these exact walls:

- **Hallucinated signatures**: swapping iconic and control parameters, mixing up older HALCON versions, or inventing parameters that do not exist.
- **Plain text renamed to `.hdev`**: HDevelop `.hdev`, `.hdvp`, and `.hdpl` files are UTF-8 XML. Dropping raw text into a `.hdev` fails to load immediately.
- **Blind parameter tuning**: without a real HDevEngine worker and image overlays, the agent is guessing thresholds in the dark.
- **The "right count" illusion**: getting the expected object count while actually having one merged blob and one missed object—impossible to catch without spatial matching.
- **Painful multi-procedure & encrypted workflows**: tracing cross-file errors across `.hdpl` libraries or safely editing password-protected procedures is tedious by hand.

This project started as a simple offline HALCON 24.11 reference manual for AI agents. As we kept hitting real inspection and debugging pain points on the shop floor, it grew into a split local MCP suite covering both **read-only official knowledge** and **real HDevelop execution & visual debugging**—all running locally on Windows without uploading your production images or bundling MVTec commercial assets.

---

<a id="showcase"></a>
## Showcase

> All showcased examples were completed in Claude Code using the **deepseek-v4.1-flash-1017** model with **high** reasoning effort.

Real HDevelop algorithms written, validated, and inspected end-to-end through HALCON MCP on HALCON 24.11:

### 1. Gear Face Whitening Defect Detection
Extracts the machined gear face (excluding teeth and central hub), isolates low-contrast bright whitening patches via `mean_image` + `threshold` + morphology, draws red defect boundaries, and reports defect count, area, and area fraction.

| Input | Result |
| :---: | :---: |
| <img src="./assets/showcase/gear-whitening-input.jpg" width="380" alt="Gear input image" /> | <img src="./assets/showcase/gear-whitening-result.jpg" width="380" alt="Gear whitening defect result" /> |

### 2. Coin Segmentation under Uneven Lighting & Overlap
Compensates illumination gradients with `binomial_filter` + large-kernel `mean_image` + `dyn_threshold`, selects foreground polarity automatically, and splits touching coins via `distance_transform` + `watersheds_threshold` with green contours and red center crosses.

| Input | Result |
| :---: | :---: |
| <img src="./assets/showcase/coins-input.png" width="320" alt="Coins input image" /> | <img src="./assets/showcase/coins-result.png" width="320" alt="Coins segmentation result" /> |

### 3. Occluded White Rectangle Restoration
Recovers the original rectangular boundary when dark shapes intrude from the left and right edges using `binary_threshold('max_separability')`, main-component selection, and `smallest_rectangle1`, overlaying the restored outline and computing intrusion area.

| Input | Result |
| :---: | :---: |
| <img src="./assets/showcase/rect-restore-input.png" width="280" alt="Occluded white rectangle input" /> | <img src="./assets/showcase/rect-restore-result.png" width="280" alt="Restored rectangle overlay" /> |

---

<a id="two-servers"></a>
## Two Independent Servers, Enable What You Need

To keep read-only lookup lightweight and execution strictly opt-in, HALCON MCP splits into two separate local stdio MCP servers:

1. **`halcon` — Read-Only Knowledge Server (7 tools)**
   - Indexes the official HALCON 24.11 operators, HDevelop examples, and Solution/User Guides already installed on your machine.
   - Backed by local **SQLite FTS5**—no embeddings, no vector DB, never imports `halcon`, never executes code.
   - Supports batch operator checks (up to 10 names per call, with a compact mode to save tokens), distinguishes official library procedures (like `disp_message`) from built-in operators, and returns `unavailable` rather than guessing.

2. **`halcon-runtime` — Execution & Debugging Server (15 tools, optional)**
   - Requires local HALCON 24.11 and the matching `mvtec-halcon` Python binding. Only runs code when you explicitly enable it.
   - Covers the full loop from **code editing → layered validation → execution → object/gray inspection → visual viewport → parameter sweeps**:
     - **Read & edit HDevelop like normal code**: parses `.hdev/.hdvp/.hdpl` into clean HDevelop code, procedure lists, visibility, docs, and ordered interfaces. Supports creating new files and SHA-256-guarded `dry_run` + diff edits—no hand-editing XML.
     - **Authorized editing of password-protected sources**: when encountering protected `.hdev`, `.hdvp`, or single-password full-library `.hdpl` files, prompts for the per-operation password and uses official `hdevelop.exe` to unlock an isolated plaintext copy in an authorized directory, verify changes (including explicitly authorized procedure additions, renames, and interface updates on single-password `.hdpl` libraries), re-protect, clean plaintext, and commit atomically via Windows file transactions. Passwords are never stored.
     - **Layered validation & cross-file error mapping**: supports `structure` (no HALCON needed), `load` (import declarations), and `body` (non-executing HDevEngine parse of target procedure + reachable dependencies), mapping errors back to exact file, procedure, and line numbers.
     - **Isolated execution**: runs inside a dedicated Worker subprocess. Original scripts and images remain untouched (inline `:=` constant overrides only touch an isolated copy, verified by SHA-256). Timeouts or cancellations kill the entire Worker process tree and auto-restart cleanly on the next call.
     - **Object & gray/color inspection**: inspects captured `HTuple`, `Image`, `Region`, and `XLD` objects, plus `Region × Image` statistics (`mean`, `stddev`, `variance`, `min`, `max`, `range`, `percentiles`, `histogram`, `entropy`). Multi-channel images require an explicit channel or `'all'`—never silently mixed into grayscale.
     - **Visual Viewport for multimodal agents**: persistent zoom, pan, focus-on-object, toggleable Region/XLD/index overlays, returning real PNGs including lossless 1:1 `native_roi` crops with explicit fidelity reporting.
     - **Spatial parameter sweeps**: bounded grid search that matches every prediction 1-to-1 against an independent Golden reference (IoU + center distance), classifying mismatches into `merged`, `split`, `shifted`, `false_positive`, and `missed`.

---

<a id="tools"></a>
## All 22 MCP Tools at a Glance

### Knowledge Server `halcon` (7 read-only tools)

| Tool | Purpose |
| --- | --- |
| `search_knowledge` | Unified FTS5 search across official operators, examples, and guides (use `kind="guide"` first for open-ended vision tasks) |
| `get_operator` | Exact operator signature, parameter table, defaults, and help path; supports `batch` (up to 10) and `detail="compact"`, plus official procedure detection |
| `search_examples` | Find local official `.hdev` / `.hdvp` examples by keyword or operator name |
| `read_example` | Paginated read of an official example by indexed `example_id` (never accepts arbitrary disk paths) |
| `get_guide_links` | Locate relevant chapters and pages in HALCON Solution Guides / User Guides (local path + official URL) |
| `read_guide_section` | Extract text from an HTML section or PDF page on demand (reports when figures/formulas cannot be extracted) |
| `halcon_usage_guide` | Built-in workflow guidance for agents (when to consult guides, batch lookups, safe HDevelop authoring) |

### Runtime Server `halcon-runtime` (15 tools)

| Category | Tool | Purpose |
| --- | --- | --- |
| **Source & Protection** | `read_hdevelop_code` | Read clean HDevelop code, procedure inventory, visibility, interfaces, and docs from `.hdev/.hdvp/.hdpl` |
| | `edit_hdevelop_code` | Create `.hdev/.hdvp` from `code` or native `.hdpl` from `procedures` (`mode="create"`), or preview and apply SHA-checked line/procedure edits (`mode="edit"`) |
| | `convert_hdevelop_source` | Call official `hdevelop.exe` with per-call password authorization to `unprotect`, `reprotect`, or `discard` temporary copies |
| **Validation & Run** | `validate_hdevelop` | Non-executing validation (`structure` / `load` / `body`) with cross-file error location |
| | `run_hdevelop` | Execute scripts or procedures with inputs, isolated constant overrides, object capture, and optional one-shot `observe` stats/overlays |
| | `get_run_variables` | Paginate previously captured control variables without re-running HALCON |
| **Inspection** | `inspect_runtime` | Inspect captured `HTuple / Image / Region / XLD` properties or compute `Region × Image` gray/color statistics |
| | `release_runtime_objects` | Explicitly free object references held in Worker memory for one run or all runs |
| **Viewport** | `open_view` | Open a persistent view bound to an image file or a captured runtime Image |
| | `update_view` | Adjust `zoom` / `zoom_factor`, `pan`, `center`, focus target objects, and overlay layers |
| | `capture_view` | Export PNG of current display view (`display`) or lossless 1:1 crop (`native_roi`) |
| **Experiments** | `sweep_parameters` | Bounded parameter grid search with per-run JSON/CSV/overlay artifacts |
| | `compare_runs` | Compare segmentation contours across runs and attribute spatial errors against an independent Golden |
| | `build_golden` | Generate a candidate Golden via an independent pipeline (`mark_verified=false` by default until human review) |
| | `get_experiment_status` | Read connection-scoped experiment ownership, status, Worker PID, and cancellation/interruption state |

---

<a id="installation"></a>
## Installation & Quick Start

### Option 1: Windows Installer (Recommended, no Python required)

1. Run `HALCON-MCP-0.3.1-Setup.exe` as Administrator, pick a **single installation root** (all binaries, configs, indexes, logs, and the isolated runtime stay inside this folder), and point it to your local **HALCON 24.11 installation directory**.
2. The installer handles three steps automatically:
   - **Builds the knowledge index** from your local HALCON 24.11 docs and examples (usually 20–40 seconds).
   - **Bootstraps an isolated Runtime environment**: reuses a local 64-bit Python 3.11/3.12 if found (or downloads official CPython 3.12.10 into `<install-root>\runtime\python`), creates `<install-root>\runtime\.venv`, installs the exact matching `mvtec-halcon` binding from PyPI, and runs a real verification script. **Your system Python is never modified.**
   - **Optionally registers Agent clients**: check **Codex**, **Claude Code**, **DeepSeek Harness (DSH)**, or **Antigravity** in the wizard to register MCP servers and manage the marker-delimited guidance block (`<!-- halcon-mcp:begin -->` … `<!-- halcon-mcp:end -->`) without touching your other notes.
3. If Runtime bootstrap fails (e.g., offline machine), the `halcon` knowledge server still works normally. Details are written to `<install-root>\runtime\bootstrap-result.json`, and you can retry anytime:

```powershell
# Online retry
"D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime bootstrap --halcon-root "<HALCON install dir>" --json

# Offline retry with local Python 3.11/3.12 and pre-downloaded mvtec-halcon wheel
"D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime bootstrap --halcon-root "<HALCON install dir>" --python "<python.exe>" --wheel-dir "<wheel dir>" --no-download --json
```

> **Upgrades & uninstalls**: Upgrades preserve `config/`, `data/`, `users/`, `logs/`, and healthy `runtime/` environments. Uninstall checks for active processes under the install root and only removes client registrations verified to belong to this installation (`config\installer-agent-owners.json`). Indexes and logs are kept by default unless you choose to delete them.

### Option 2: Run from Source (Dev Machine)

Requires Python 3.11+ (`uv` recommended):

```bash
uv sync --locked

# 1) Discover local HALCON 24.11 and write config (--home defaults to project root)
python -m halcon_mcp.cli.main --home <root> init

# 2) Build or incrementally update the local FTS5 index
python -m halcon_mcp.cli.main --home <root> index update

# 3) Run read-only diagnostics
python -m halcon_mcp.cli.main --home <root> doctor

# 4) Start the read-only knowledge MCP over stdio
python -m halcon_mcp.cli.main --home <root> serve
```

To enable the optional **Runtime MCP**, keep `mvtec-halcon` in a separate virtual environment:

```bash
python -m venv .venv-runtime
.venv-runtime/Scripts/python.exe -m pip install --no-input "mvtec-halcon==24111.0.0"

python -m halcon_mcp.cli.main runtime serve \
    --allow-root "<your-script-dir>" \
    --runtime-python "<project-dir>/.venv-runtime/Scripts/python.exe"
```

---

<a id="clients"></a>
## Connecting MCP Clients

Assuming installation at `D:\Tools\HALCON-MCP` with a verified Runtime (skip the second line if you only need knowledge lookup):

### Codex CLI / Claude Code

```powershell
codex mcp add halcon -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" serve
codex mcp add halcon-runtime --env "HALCON_MCP_RUNTIME_PYTHON=D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe" -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime serve
```

The installer also writes exact ready-to-copy commands into `<install-root>\client-commands.txt`. To refresh managed guidance blocks after an upgrade:

```powershell
"D:\Tools\HALCON-MCP\halcon-mcp.exe" guidance install --client codex   # codex | claude | dsh | antigravity
```

### DeepSeek Harness (DSH)

DSH connects via the official `@deepseek-ai/dsh-mcp-client` over stdio (**no `dsh-mcp-manager` needed**). The wizard offers independent checkboxes for `web`, `desktop`, `headless`, and `dsh-tui` profiles. To sync or clean manually (example for `web`; for `desktop`, launch Desktop once to initialize its profile and exit completely first):

```powershell
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle dsh-sync --dsh-profile web --runtime-python "D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe" --json
dsh --profile web --dump-config
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle dsh-remove --json
```

### Antigravity

Select **Antigravity** in Setup. The current desktop App and agy CLI share `%USERPROFILE%\.gemini\config\mcp_config.json` and `%USERPROFILE%\.gemini\AGENTS.md`; CLI installation is not required for the App. Close both clients before synchronization. Setup preserves unrelated entries and legacy configurations. If Runtime is unavailable, omit its Python argument to register Knowledge only. For managed manual retry (run in the original user's environment with write access to the installation root):

```powershell
& "D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle sync --client antigravity --runtime-python "D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe"
& "D:\Tools\HALCON-MCP\halcon-mcp.exe" guidance install --client antigravity
```

Native CLI alternatives (manual registrations are not installer-managed until adopted by lifecycle sync):

```powershell
agy mcp add halcon "D:\Tools\HALCON-MCP\halcon-mcp.exe" serve
agy mcp add --env "HALCON_MCP_RUNTIME_PYTHON=D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe" halcon-runtime "D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime serve
```

Managed uninstall uses `lifecycle remove --client antigravity` with the same explicit installation root. Older independent configuration layouts are not migrated automatically. Actual App/CLI compatibility and installation behavior are pending owner verification.

### WebCodex & Other MCP Clients

Any client that supports local stdio MCP servers works with the same executable command and `HALCON_MCP_RUNTIME_PYTHON` environment variable; in WebCodex, add the servers through its MCP configuration UI.

---

## Engineering Principles We Stick To

- **Non-disruptive index updates**: Windows locks open SQLite files, so `index update` builds into a staging file, runs `PRAGMA integrity_check`, publishes to `data/versions/knowledge-<timestamp>-<sha8>.db`, and atomically swaps `data/current.json`. Active clients stay uninterrupted; unchanged sources are a no-op.
- **No pretending static checks mean "it works"**: `hdev check` proves XML structure, `validate_hdevelop(validation_level="body")` proves HDevEngine can parse reachable code without execution—neither claims algorithm correctness until `run_hdevelop` actually runs with verified outputs.
- **Source files stay untouched unless explicitly committed**: constant sweeps edit isolated copies; protected-source edits only replace the original via a Windows file transaction after re-protection, re-open verification, real execution check, and full plaintext cleanup.
- **Honest boundaries**: unknown operators return `unavailable`; truncated responses declare budget metadata; non-PNG-native images (`real`, 2-ch, 4-ch) disclose their display mapping instead of pretending to be lossless.

---

## Handy CLI Commands

```bash
# Index maintenance
halcon-mcp index status
halcon-mcp index verify
halcon-mcp index cleanup

# Read-only coding-style scan and global profile library
halcon-mcp style scan "D:\\work\\hdevelop" --format json
halcon-mcp style scan . --format table --max-files 200
halcon-mcp style list
halcon-mcp style use default --dest . --force

# HDevelop source utilities (non-executing)
halcon-mcp hdev new coins.hdev
halcon-mcp hdev new lib.hdvp --procedure lib --verify-driver
halcon-mcp hdev check coins.hdev --require-main
halcon-mcp hdev show library.hdpl --procedure helper --json
halcon-mcp hdev convert locked.hdpl --action unprotect --expected-sha256 <sha> \
    --work-dir "D:\work" --protection-scope helper --password-stdin --json

# Runtime CLI
halcon-mcp runtime validate library.hdpl --procedure Probe --validation-level body --json
halcon-mcp runtime run detect.hdev --constant DynOffset=7 --output CoinCount --mode items --json
halcon-mcp runtime inspect --script detect.hdev --region SelectedRegions --image Image \
    --metric mean --metric stddev --json
halcon-mcp runtime view capture --image sample.png --zoom 2 --mode display
halcon-mcp runtime sweep / compare / golden / evidence status|list|clean
```

`style scan` schema 2 reports `enforced_files[]`, `skipped_exempt[]`, and located `checks[]` with rule source, confidence and severity. Unread enforced files remain in `skipped[]`; exit 0 means the deterministic checks passed, 1 means a hard failure or command error, and 2 means incomplete coverage. Add forbidden operators through profile `forbidden_operators` or repeatable `--forbid-operator`. Resource pairing and same-source image writes are advisory; independent review covers the remaining hard acceptance cards.

`style list` always exposes the `engineering` builtin baseline. `style use` combines it with the selected profile and recursive `inherits`, records source snapshots in `composition`, and verifies all copied file hashes. Schema 1 profiles remain readable and produce schema 2 project copies; existing projects migrate with an authorized `--force` copy and retained `.bak`. The installed author skill's `references/profile-layout.md` describes the migration and review-session evidence format.

---

## Building the Windows Installer from Source

Requires **Inno Setup 6** (override `ISCC.exe` path via `HALCON_MCP_ISCC` if needed):

```bash
uv sync --locked --extra dev --extra packaging

bash packaging/build_installer.sh               # Freeze → audit → compile Setup.exe → SHA-256
bash packaging/build_installer.sh --frozen-only # PyInstaller freeze only

python -m halcon_mcp.packaging licenses
python -m halcon_mcp.packaging manifest \
    --frozen build/pyinstaller/dist/halcon-mcp \
    --installer dist/HALCON-MCP-0.3.1-Setup.exe \
    --out dist/release-manifest.json
```

The build script only writes under `build/` and `dist/`; it never runs the installer or changes system settings.

---

<a id="limitations"></a>
## Honest Limitations & Current Boundaries

This is an early `0.3.1` release. A few things to know upfront before you rely on it:

- **Platform & version**: Windows x64 + **HALCON 24.11.x (HDevelop)** only. C# / C++ / Python operator signatures and other HALCON versions are not covered.
- **Bring your own HALCON**: neither this repository nor the installer ships MVTec documentation, examples, binaries, or licenses. `mvtec-halcon` is installed on your machine during bootstrap from PyPI or a local wheel.
- **Installer & host coverage gaps**:
  - `Setup.exe` is currently **unsigned** (SmartScreen / antivirus may warn).
  - Full install/upgrade/uninstall cycles on a completely clean non-dev Windows machine are not yet end-to-end verified.
  - For DSH, live host tool calls have been verified on isolated `web`; `desktop`, `headless`, and `dsh-tui` live host verification is still pending.
  - Protected-source editing supports full `.hdev`, single `.hdvp`, and single-password full-library `.hdpl` files; mixed or multi-password layouts are rejected safely.
- **Security scope**: the program enforces authorized root boundaries, blocks path traversal and reparse points, keeps official HALCON dirs read-only, limits request budgets, and keeps stdio stdout strictly JSON-RPC. **Multi-user Windows isolation, directory ACL hardening, and cross-account protection** are out of scope—treat this as a single-user workstation tool.
- **Repository scope**: the public repo contains source code, scripts, showcase images, and packaging configs; internal design specs, private test suites, and field datasets stay local with the maintainer.
- **Trademarks**: this is an independent project and is not affiliated with or endorsed by MVTec Software GmbH. HALCON and HDevelop are registered trademarks of MVTec Software GmbH.

---

## Star History

<a href="https://www.star-history.com/LonelyHerbivore/halcon-mcp">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=LonelyHerbivore/halcon-mcp&amp;type=Date&amp;theme=dark">
    <img alt="Star History of HALCON MCP" src="https://api.star-history.com/svg?repos=LonelyHerbivore/halcon-mcp&amp;type=Date">
  </picture>
</a>

---

## Support HALCON MCP ☕

If HALCON MCP has helped with your machine vision development, you can optionally buy the maintainer a coffee to support ongoing development and maintenance. Sponsorship is entirely voluntary; all features remain freely available. Stars, feedback, and contributions are equally appreciated.

| WeChat appreciation | Alipay |
| :---: | :---: |
| <a href="./assets/sponsor/wechat.png"><img src="./assets/sponsor/wechat.png" alt="WeChat appreciation code" width="240"></a> | <a href="./assets/sponsor/alipay.jpg"><img src="./assets/sponsor/alipay.jpg" alt="Alipay payment code" width="240"></a> |

Click either image to view the original. Please verify the recipient in your payment app before sending a tip. These are voluntary contributions directly to the maintainer, not payments processed by GitHub.

---

## License

This project is licensed under the [Apache License 2.0 (Apache-2.0)](LICENSE), which permits use, modification, distribution, and commercial use subject to its terms.

This license applies to HALCON MCP project code. It does not grant rights to use or redistribute MVTec HALCON, official documentation, examples, or third-party components. HALCON remains subject to MVTec licensing terms.
