<p align="right">
  <a href="./README.md">English</a> · <a href="./README.zh-CN.md">简体中文</a>
</p>

<div align="center">

<h1>HALCON MCP</h1>

<p><strong>A local toolbox for AI agents working with MVTec HALCON (HDevelop).</strong></p>

<p>Supports HALCON releases with official Python bindings, 20.11 and newer; tested baseline: 24.11.1.0.</p>

<p>Look up official operators, examples, and guides offline — then edit <code>.hdev/.hdvp/.hdpl</code> files, run real HDevEngine code, inspect overlays, sweep parameters, and enforce HDevelop coding standards on your own machine.</p>

<p>
  <a href="#showcase">Showcase</a> ·
  <a href="#two-servers">Two Servers</a> ·
  <a href="#style-framework">Coding Style &amp; Skills</a> ·
  <a href="#tools">22 Tools</a> ·
  <a href="#installation">Installation</a> ·
  <a href="#clients">Clients</a> ·
  <a href="#usage-example">Usage Example</a> ·
  <a href="#limitations">Limitations</a>
</p>

<p>
  <img src="https://img.shields.io/badge/version-0.7.0-blue?style=flat-square" alt="Version 0.7.0" />
  <img src="https://img.shields.io/badge/protocol-MCP-1f6feb?style=flat-square" alt="MCP" />
  <img src="https://img.shields.io/badge/HALCON-20.11%2B-2ea043?style=flat-square" alt="HALCON 20.11 and newer" />
  <img src="https://img.shields.io/badge/platform-Windows%20x64-0969da?style=flat-square" alt="Windows x64" />
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat-square" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-lightgrey?style=flat-square" alt="Apache-2.0" />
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
- **Fragile one-off scripts**: AI-written `.hdev` files often skip resource cleanup, use slow per-object loops where native batch operators exist, or slip in tautological self-checks as "passing tests."

This project started as a simple offline HALCON reference manual for AI agents. As we kept hitting real inspection, debugging, and delivery pain points on the shop floor, it grew into a split local MCP suite covering **read-only official knowledge**, **real HDevelop execution & visual debugging**, and a **coding style & review-gate framework**—all running locally on Windows without uploading your production images or bundling MVTec commercial assets.

---

<a id="showcase"></a>
## Showcase

Real HDevelop algorithms written, validated, and inspected end-to-end through HALCON MCP on the tested baseline **HALCON 24.11.1.0**:

> All showcased examples were completed in Claude Code using the **deepseek-v4.1-flash-1017** model with **high** reasoning effort.

### 1. Packaging Dot-Matrix Inkjet Date OCR
A pure traditional HALCON 24.11 OCR pipeline (zero deep learning / Deep OCR) across 36 mixed JPG/TIFF packaging images: locates dual dot-matrix code lines via `mean_image` + `dyn_threshold` + `closing_rectangle1`, segments individual characters with `segment_characters` + `select_characters`, and combines a self-trained traditional MLP classifier (`pack_digit.omc`, 11 classes `B` + `0–9`) with built-in `DotPrint` classifiers to read both the batch code and expiry date at **10.6 ms/image** on average (see the full walkthrough in [Usage Example](#usage-example)).

<p align="center">
  <img src="./assets/showcase/pack-code-ocr-result.png" width="700" alt="Packaging dot-matrix inkjet date OCR overlay" />
</p>

### 2. Gear Face Whitening Defect Detection
Extracts the machined gear face (excluding teeth and central hub), isolates low-contrast bright whitening patches via `mean_image` + `threshold` + morphology, draws red defect boundaries, and reports defect count, area, and area fraction.

| Input | Result |
| :---: | :---: |
| <img src="./assets/showcase/gear-whitening-input.jpg" width="380" alt="Gear input image" /> | <img src="./assets/showcase/gear-whitening-result.jpg" width="380" alt="Gear whitening defect result" /> |

### 3. Coin Segmentation under Uneven Lighting & Overlap
Compensates illumination gradients with `binomial_filter` + large-kernel `mean_image` + `dyn_threshold`, selects foreground polarity automatically, and splits touching coins via `distance_transform` + `watersheds_threshold` with green contours and red center crosses.

| Input | Result |
| :---: | :---: |
| <img src="./assets/showcase/coins-input.png" width="320" alt="Coins input image" /> | <img src="./assets/showcase/coins-result.png" width="320" alt="Coins segmentation result" /> |

### 4. Occluded White Rectangle Restoration
Recovers the original rectangular boundary when dark shapes intrude from the left and right edges using `binary_threshold('max_separability')`, main-component selection, and `smallest_rectangle1`, overlaying the restored outline and computing intrusion area.

| Input | Result |
| :---: | :---: |
| <img src="./assets/showcase/rect-restore-input.png" width="280" alt="Occluded white rectangle input" /> | <img src="./assets/showcase/rect-restore-result.png" width="280" alt="Restored rectangle overlay" /> |

---

<a id="two-servers"></a>
## Two Independent Servers, Enable What You Need

To keep read-only lookup lightweight and execution strictly opt-in, HALCON MCP splits into two separate local stdio MCP servers:

1. **`halcon` — Read-Only Knowledge Server (7 tools)**
   - Indexes the installed local HALCON official operators, HDevelop examples, and Solution/User Guides (20.11+).
   - Backed by local **SQLite FTS5**—no embeddings, no vector DB, never imports `halcon`, never executes code.
   - Supports batch operator checks (up to 10 names per call, with a `detail="compact"` mode to save tokens), distinguishes official library procedures (like `disp_message`) from built-in operators, and returns `unavailable` rather than guessing.

2. **`halcon-runtime` — Execution & Debugging Server (15 tools, optional)**
   - Supports HALCON 20.11+ releases with official Python bindings; verifies the loaded binding, native Runtime, and installation versions before execution.
   - Covers the full loop from **code editing → layered validation → execution → object/gray inspection → visual viewport → parameter sweeps**:
     - **Read and edit HDevelop code** with adaptive paging, compact text output, procedure lists, visibility, docs, and ordered interfaces. Create `.hdev`, `.hdvp`, and native multi-procedure `.hdpl` libraries (`mode="create"`) or preview SHA-256-guarded edits (`mode="edit"`). Mismatch diagnostics include `actual_text`, surrounding `context`, and `closest_match`.
     - **Mix statements, comments, and blank lines** in `insert` or `replace` with `kind="auto"`. Omitting `kind` enables automatic classification for `insert`. For `replace` it preserves the selected type and rejects mixed selections. Check `dry_run` for removed comments and blank lines, commit against the same SHA, then read back with the new SHA before validation and execution.
     - **Authorized editing of password-protected sources**: when encountering protected `.hdev`, `.hdvp`, or single-password full-library `.hdpl` files under `allowed_roots`, prompts for the per-operation password and uses official `hdevelop.exe` to unlock an isolated plaintext copy in an authorized directory, verify changes (including explicitly authorized procedure additions, renames, and interface updates on single-password `.hdpl` libraries, with version-aware metadata compatibility and official probe-backed error attribution), re-protect, clean plaintext, and commit atomically via Windows file transactions. Passwords are never stored.
     - **Layered validation & cross-file error mapping**: supports `structure` (no HALCON needed), `load` (import declarations), and `body` (non-executing HDevEngine parse of target procedure + reachable dependencies), mapping errors back to exact file, procedure, and line numbers.
     - **Isolated execution with token-friendly receipts**: runs inside a dedicated Worker subprocess. Original scripts and images remain untouched (inline `:=` constant overrides only touch an isolated copy, verified by SHA-256). Timeouts or cancellations kill the entire Worker process tree and auto-restart cleanly on the next call. Five high-frequency tools (`read_hdevelop_code`, `edit_hdevelop_code`, `validate_hdevelop`, `run_hdevelop`, `capture_view`) default to `detail="compact"` (with `detail="full"` opt-in and complete `run.json` on disk) to keep agent context lean. `run_hdevelop` also emits explicit `display_not_rendered` warnings when headless `dev_*` draw calls do not paint to a buffer, and defaults to `capture_policy="lightweight"` so control variables can be queried later via `get_run_variables` without re-running HALCON. Truncated `outputs` include `resume.next_request`; `get_run_variables` reads the run record first, then continues from the same live Worker's `runtime_capture` store, or returns `run_expired` without automatically rerunning the script.
     - **Object & gray/color inspection**: inspects captured `HTuple`, `Image`, `Region`, and `XLD` objects, plus `Region × Image` statistics (`mean`, `stddev`, `variance`, `min`, `max`, `range`, `percentiles`, `histogram`, `entropy`). Multi-channel images require an explicit channel or `'all'`—never silently mixed into grayscale.
     - **Visual Viewport for multimodal agents**: persistent zoom, pan, focus-on-object, toggleable Region/XLD/index overlays, returning real PNGs including lossless 1:1 `native_roi` crops with explicit fidelity reporting. For multi-image probes, aggregate with HDevelop `concat_obj` and explicitly request `observe.aggregation="mosaic"` for one bounded, indexed grid preview (up to 9 items / 1024×1024 pixels). The final PNG is losslessly encoded and checked against a full HALCON pixel readback; downscaling, channel changes, overlays, or non-native type mappings are reported separately and do not claim source-pixel losslessness. Use `inspect_runtime` or a focused view for details.
     - **Spatial parameter sweeps**: bounded grid search that matches every prediction 1-to-1 against an independent Golden reference (IoU + center distance), classifying mismatches into `merged`, `split`, `shifted`, `false_positive`, and `missed`.

---

<a id="style-framework"></a>
## Coding Style Framework & Built-in Agent Skills

Beyond running HALCON code, HALCON MCP includes a deterministic coding-style and delivery-gate framework (`halcon-mcp style` + two bundled Agent Skills) so production `.hdev/.hdvp/.hdpl` deliverables stay maintainable, auditable, and reproducible:

- **Composable Standards with a Built-in Engineering Baseline**:
  - Ships with the built-in `engineering` baseline (`E01` resource create/release pairing across normal and error paths, `E02` discriminative acceptance assertions with positive/negative counterexamples, `E03` reproducible evidence with SHA-256 snapshots and metric denominators) plus the `default` v6 standard with four coding skeletons and a five-item first-review evidence checklist in `templates_and_checklist.md` (naming, formatting, native batch operators over unnecessary loops, output pre-initialization, forbidden operators).
  - `halcon-mcp style use <profile> --dest <project-root>` composes the `engineering` baseline with the selected profile and recursive `inherits`, writes `halcon-mcp/HALCON_CODING_STANDARDS.md` and `metadata.json` (schema 2), records source snapshots in `composition`, and verifies every copied file hash.
- **Deterministic Static Scanner (`halcon-mcp style scan`)**:
  - Schema 3 preserves `enforced_files[]`, `skipped_exempt[]`, unread `skipped[]`, and located `checks[]`. Each R02 rule reports its source, profile version, scope, value and any reason for manual review.
  - Checks named `forbidden_operators` and repeatable `--forbid-operator` entries, tautological acceptance assertions (`E02`), ignored exceptions (`R07.2`) and unsafe uses of `tuple_find` results (`R09`). Resource pairing (`E01`) and same-source RGB writes (`A-IMAGE`) receive advisory checks. Loop counts and nesting support manual R06 review.
  - Clear exit codes for automation: `0` deterministic checks pass, `1` hard failure, `2` incomplete coverage (`UNVERIFIED`), `3` encoding or invocation error.
- **Two Bundled Agent Skills (auto-synced to Codex, Claude Code, DSH, and Antigravity)**:
  - **`halcon-style-develop`** *(manual-only)*: runs only when explicitly invoked or requested by the user, including when promoting experimental/probe code to deliverable `.hdev/.hdvp/.hdpl` files. Runs the full deterministic pre-review gate (`validate_hdevelop(validation_level="body")` + `style scan` + real `run_hdevelop`), an independent read-only reviewer loop with cumulative budgets tracked in `evidence/review_session.json`, and a 4-status synthesized gate verdict (`style`, `execution`, `accuracy`, `evidence`).
  - **`halcon-style-author`** *(manual-only)*: invoked explicitly by the user to extract a team's coding standard from reference HDevelop code into the global library (`~/.halcon-mcp/style/` or `HALCON_MCP_STYLE_HOME`) with rule-by-rule confirmation, or to list and apply profiles to a project.
  - Both skills require explicit user invocation or request; DSH applies this policy on a best-effort basis through descriptions, body guards, and guidance.

---

<a id="tools"></a>
## All 22 MCP Tools at a Glance

### Knowledge Server `halcon` (7 read-only tools)

| Tool | Purpose |
| --- | --- |
| `search_knowledge` | Unified FTS5 search across official operators, examples, and guides (use `kind="guide"` first for open-ended vision tasks) |
| `get_operator` | Exact operator signature, parameter table, defaults, and help path; `detail="full"` deduplicates `description` by default with total/truncation/normalization markers; `description_normalize=false` restores the legacy body for one compatibility cycle; supports `batch` (up to 10), `detail="compact"`, and Unicode-aware paging (limit 8000) |
| `search_examples` | Find local official `.hdev` / `.hdvp` examples by keyword or operator name; every result summary verifies official operators from source when readable, marks unreadable sources `UNVERIFIED`, and uses `operators_total` for distinct names rather than call occurrences; operator filters also return `matched_procedures` |
| `read_example` | Paginated read of an official example by indexed `example_id` (never accepts arbitrary disk paths); default `format="text"` returns compact `code`, while `format="json"` preserves the legacy `lines[]` structure |
| `get_guide_links` | Locate relevant chapters and pages in HALCON Solution Guides / User Guides (local path + official URL) |
| `read_guide_section` | Extract text from an HTML section or PDF page on demand (reports when figures/formulas cannot be extracted) |
| `halcon_usage_guide` | Built-in workflow guidance for agents (when to consult guides, batch lookups, safe HDevelop authoring) |

Textual tool results use compact JSON, and `result` strings can be parsed with ordinary `json.loads`; `capture_view` retains its image content blocks. The knowledge index exposes `operator_migration.state="refresh_required"` until `index update` rebuilds operator descriptions from local HALCON help; otherwise it reports `current`.

### Runtime Server `halcon-runtime` (15 tools)

| Category | Tool | Purpose |
| --- | --- | --- |
| **Source & Protection** | `read_hdevelop_code` | Read clean HDevelop code, procedure inventory, visibility, interfaces, and docs from `.hdev/.hdvp/.hdpl` (adaptive paging, `detail="compact"\|"full"`) |
| | `edit_hdevelop_code` | Create `.hdev/.hdvp` from `code` or native `.hdpl` from `procedures` (`mode="create"`), or preview and apply SHA-checked line/procedure edits (`mode="edit"`, `kind="auto"`, actionable mismatch diagnostics, `detail="compact"\|"full"`) |
| | `convert_hdevelop_source` | Call official `hdevelop.exe` with per-call password authorization to `unprotect`, `reprotect`, or `discard` temporary copies |
| **Validation & Run** | `validate_hdevelop` | Non-executing validation (`structure` / `load` / `body`) with cross-file error location (`detail="compact"\|"full"`) |
| | `run_hdevelop` | Execute scripts or procedures with inputs, isolated constant overrides, object capture, optional `observe` stats/overlays, explicitly bounded mosaic previews (`aggregation="mosaic"`, optional `max_items`/`max_pixels`/`layout`), `display_not_rendered` warnings, and lightweight control-value persistence (`detail="compact"\|"full"`) |
| | `get_run_variables` | Read persisted pages first, then continue from the live Worker's `runtime_capture`; return `run_expired` when unavailable and never rerun automatically |
| **Inspection** | `inspect_runtime` | Inspect captured `HTuple / Image / Region / XLD` properties (`detail="summary"\|"items"`) or compute `Region × Image` gray/color statistics |
| | `release_runtime_objects` | Explicitly free object references held in Worker memory for one run or all runs |
| **Viewport** | `open_view` | Open a persistent view bound to an image file or a captured runtime Image |
| | `update_view` | Adjust `zoom` / `zoom_factor`, `pan`, `center`, focus target objects, and overlay layers |
| | `capture_view` | Export PNG of current display view (`display`) or lossless 1:1 crop (`native_roi`, `detail="compact"\|"full"`) |
| **Experiments** | `sweep_parameters` | Bounded parameter grid search with per-run JSON/CSV/overlay artifacts |
| | `compare_runs` | Compare segmentation contours across runs and attribute spatial errors against an independent Golden |
| | `build_golden` | Generate a candidate Golden via an independent pipeline (`mark_verified=false` by default until human review) |
| | `get_experiment_status` | Read connection-scoped experiment ownership, status, Worker PID, and cancellation/interruption state |

The optional `run_hdevelop` parameters `extra_inputs: list[str]` and `extra_input_dirs: list[str]` declare individual resources or directories when script paths are dynamic. Directories are expanded non-recursively in filename order, capped at 200 files and 256 MiB; truncation is reported as `inputs_truncated`. Literal `list_files` / `list_image_files` directories are discovered best-effort. Unresolved dynamic inputs without declarations are reported as `inputs_untracked` and `input_warnings`. For example:

```json
{
  "path": "D:/project/inspect.hdev",
  "extra_inputs": [
    "D:/project/images/input.png",
    "D:/project/models/digits.omc",
    "D:/project/halcon-mcp/HALCON_CODING_STANDARDS.md"
  ],
  "extra_input_dirs": ["D:/project/images"]
}
```

Use absolute paths when possible; relative paths resolve from the MCP service's current working directory, and `~` expands to the user's home directory. Existing declared files receive SHA-256 fingerprints before and after execution, tied to the current `run_id` in `inputs[]` and `run.json`: `source="declared"`, `sha256` (after), `sha256_before` (before), and `bytes`. Files expanded from `extra_input_dirs` also carry `relative_path` and `declared_via="extra_input_dirs[index]"`; the receipt lists directory declarations in `input_directories`. Two valid, different hashes add `content_changed=true`; a failed sampling phase adds `fingerprint_status="unverified"` and preserves any hash already obtained.

Each declared path is checked for a regular file, with file diagnostics independent of the script's `ok/status/exit_status`: missing files report `input_missing` (`exists=false`), directories and other non-files report `input_not_file` (`exists=true` when the path exists), permission failures report `input_permission_denied`, and other file I/O or SHA read failures report `input_io_error`. `inputs[].error` is a structured object; `errors[]` retains every failure with `phase="before"|"after"`, stable `code/kind`, `path`, `field="extra_inputs[index]"`, and `message`. OS exceptions also retain `cause.type/message/errno/winerror`. These diagnostics appear identically in compact/full receipts and `run.json`. Path expansion or resolution exceptions return `ok=false` before Worker startup, with `phase="resolve"`, the field, original path, and cause inside the top-level `error`; invalid paths or home-directory resolution failures use `input_path_error`.

Static `read_image` files retain `source="static"`; files found in literal `list_files` / `list_image_files` directories also carry `discovery="list_files"` and best-effort metadata. Iconic inputs actually passed to a Procedure use `source="iconic_input"`; duplicate paths merge under the strongest source. A declaration records file identity, not proof of loading. A non-directory in `extra_input_dirs` returns `phase="resolve"`, `code="input_not_dir"`. Dynamic unresolved paths without matching declarations return `inputs_untracked=true` and `input_warnings`; warnings do not change execution status. `worker.stderr_tail` contains only the current call's unclassified stderr, while `stderr_log` retains the full log path; successful cleanup-phase `HObjectBase.__del__` / `#4051` output is reported as `worker.cleanup_warnings`. Other stderr exceptions remain failures. Omitting either declaration parameter or passing `null` / `[]` preserves previous discovery behavior.

---

<a id="installation"></a>
## Installation & Quick Start

### Option 1: Windows Installer (Recommended, no Python required)

1. Run `HALCON-MCP-0.7.0-Setup.exe` as Administrator, pick a **single installation root** (all binaries, configs, indexes, logs, and the isolated runtime stay inside this folder), and point it to your local **HALCON 20.11+ installation directory**.
   - If an earlier HALCON MCP installation is detected, the wizard lets you choose **"Uninstall existing version first, then install"** (stops running `halcon-mcp.exe` process trees and silently removes the previous version) or uncheck it for an in-place upgrade.
2. The installer handles three steps automatically:
   - **Builds the knowledge index** from your local HALCON docs and examples (usually 20–40 seconds).
   - **Bootstraps an isolated Runtime environment**: reuses a preinstalled Runtime interpreter only after its HALCON binding, native Runtime, and smoke test pass; otherwise, private venv creation uses 64-bit CPython 3.11/3.12 (or downloads official CPython 3.12.10 into `<install-root>\runtime\python`), installs the exact matching `mvtec-halcon` binding from PyPI, and runs a real verification script. **Your system Python is never modified.**
   - **Optionally registers Agent clients & syncs Skills**: check **Codex**, **Claude Code**, **DeepSeek Harness (DSH)**, or **Antigravity** in the wizard to register MCP servers, write the marker-delimited guidance block (`<!-- halcon-mcp:begin -->` … `<!-- halcon-mcp:end -->`) without touching your other notes, install the `default` style profile into `~/.halcon-mcp/style/`, and sync/update both bundled Skills (`halcon-style-develop` and `halcon-style-author`; unmanaged existing skill folders are backed up to `~/.halcon-mcp/.bak-*` before replacement).
3. If Runtime bootstrap fails (e.g., offline machine), the `halcon` knowledge server still works normally. Details are written to `<install-root>\runtime\bootstrap-result.json`, and you can retry anytime:

```powershell
# Online retry
"D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime bootstrap --halcon-root "<HALCON install dir>" --json

# Offline retry with local Python 3.11/3.12 and pre-downloaded mvtec-halcon wheel
"D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime bootstrap --halcon-root "<HALCON install dir>" --python "<python.exe>" --wheel-dir "<wheel dir>" --no-download --json
```

> **Upgrades & uninstalls**: In-place upgrades preserve `config/`, `data/`, `users/`, `logs/`, and healthy `runtime/` environments. Uninstall checks for active processes under the install root and only removes client registrations and skill/style assets verified to belong to this installation (`config\installer-agent-owners.json`). Indexes and logs are kept by default unless you choose to delete them.

### Option 2: Run from Source (Dev Machine)

Requires Python 3.11+ (`uv` recommended):

```bash
uv sync --locked

# 1) Discover local HALCON 20.11+ and write config (--home defaults to project root)
python -m halcon_mcp.cli.main --home <root> init

# 2) Build or incrementally update the local FTS5 index
python -m halcon_mcp.cli.main --home <root> index update

# 3) Run read-only diagnostics
python -m halcon_mcp.cli.main --home <root> doctor

# 4) Start the read-only knowledge MCP over stdio
python -m halcon_mcp.cli.main --home <root> serve
```

To enable the optional **Runtime MCP**, let bootstrap create a separate Runtime venv and select the matching official binding wheel:

```bash
python -m halcon_mcp.cli.main --home <install-root> runtime bootstrap \
    --halcon-root "<HALCON install dir>" --python "<python.exe>" --json

python -m halcon_mcp.cli.main --home <install-root> runtime serve \
    --allow-root "<your-script-dir>"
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

The installer also writes exact ready-to-copy commands into `<install-root>\client-commands.txt`. To refresh managed guidance blocks or bundled Skills after an upgrade:

```powershell
"D:\Tools\HALCON-MCP\halcon-mcp.exe" guidance install --client codex                  # codex | claude | dsh | antigravity
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle skills-sync --client codex --json
```

### DeepSeek Harness (DSH)

DSH connects via the official `@deepseek-ai/dsh-mcp-client` over stdio (**no `dsh-mcp-manager` needed**). The wizard offers independent checkboxes for `web`, `desktop`, `headless`, and `dsh-tui` profiles, and also syncs bundled Skills to `~/.dsh/skills`. To sync or clean manually (example for `web`; for `desktop`, launch Desktop once to initialize its profile and exit completely first):

```powershell
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle dsh-sync --dsh-profile web --runtime-python "D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe" --json
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle skills-sync --client dsh --json
dsh --profile web --dump-config
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle dsh-remove --json
```

### Antigravity

Select **Antigravity** in Setup. The current desktop App and `agy` CLI share `%USERPROFILE%\.gemini\config\mcp_config.json`, `%USERPROFILE%\.gemini\AGENTS.md`, and `%USERPROFILE%\.gemini\config\skills`; CLI installation is not required for the App. Close both clients before synchronization. Setup preserves unrelated entries and legacy configurations. If Runtime is unavailable, omit its Python argument to register Knowledge only. For managed manual retry (run in the original user's environment with write access to the installation root):

```powershell
& "D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle sync --client antigravity --runtime-python "D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe"
& "D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle skills-sync --client antigravity
& "D:\Tools\HALCON-MCP\halcon-mcp.exe" guidance install --client antigravity
```

Native CLI alternatives (manual registrations are not installer-managed until adopted by `lifecycle sync`):

```powershell
agy mcp add halcon "D:\Tools\HALCON-MCP\halcon-mcp.exe" serve
agy mcp add --env "HALCON_MCP_RUNTIME_PYTHON=D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe" halcon-runtime "D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime serve
```

Managed uninstall uses `lifecycle remove --client antigravity` with the same explicit installation root. Older independent configuration layouts are not migrated automatically. Actual App/CLI compatibility and installation behavior are pending owner verification.

### WebCodex & Other MCP Clients

Any client that supports local stdio MCP servers works with the same executable command and `HALCON_MCP_RUNTIME_PYTHON` environment variable; in WebCodex, add the servers through its MCP configuration UI.

---

<a id="usage-example"></a>
## Usage Example: End-to-End Dot-Matrix OCR in Claude Code

Once `halcon`, `halcon-runtime`, and the bundled Skills are connected, you do not have to call MCP tools manually—just describe the vision task and constraints. Below is a real workflow distilled from an end-to-end Claude Code session (**deepseek-v4.1-flash-1017**, **high** reasoning effort) building a pure traditional HALCON dot-matrix character recognition pipeline (tested baseline 24.11.1.0):

From 0.5.0, the style workflow in stages 3–5 requires the user to explicitly invoke or request `halcon-style-develop`; the prompt below includes that request.

### 1. Prompt the Agent

```text
Write a pure traditional HALCON HDevelop OCR pipeline (tested baseline 24.11.1.0) (no Deep OCR or dl_* operators)
to batch-recognize the two-line dot-matrix batch code and expiry date on packaging images
in D:\work\pack-ocr\input (mixed JPG/TIFF).
Save all scripts, trained traditional OCR classifier, CSV outputs, and character overlays
under D:\work\pack-ocr, and verify everything on real HALCON before delivery.
Explicitly run halcon-style-develop for the full pre-review and independent style acceptance workflow.
```

### 2. How HALCON MCP Drives the Loop

| Stage | Tools & Commands (style workflow requires explicit user request) | What Happened in Real Execution |
| --- | --- | --- |
| **1. Lookup official patterns & signatures** | `search_examples("dot print OCR")` · `read_example("dotprt" / "simple_training" / "gen_training_file" / "select_characters")` · `get_operator(batch=["dots_image", "segment_characters", "create_ocr_class_mlp", "trainf_ocr_class_mlp", "do_ocr_multi_class_mlp", "write_ocr_trainf", ...])` | Grounded the approach in official dot-matrix examples from the tested 24.11.1.0 baseline and verified every operator signature in batches instead of guessing parameters. |
| **2. Probe segmentation on real images** | `edit_hdevelop_code(mode="create", path="probe/seg_probe.hdev", ...)` · `run_hdevelop(..., outputs=["CountB", "ClassB", "ConfB", ...], observe={"image": "Gray", "regions": "Chars", "metrics": ["count", "bbox"], "preview": true})` | Ran quick isolated probes (`seg_probe`, `line_probe`, `date_probe`, `clf_probe`) to tune `mean_image` + `dyn_threshold` + `closing_rectangle1` line localization and `segment_characters('local_auto_shape', ...)` character splitting with live bbox counts and overlay previews. |
| **3. Load style standard & author deliverable `.hdev`** | User-requested `halcon-style-develop` Skill · `halcon-mcp style use default --dest .` · `edit_hdevelop_code(mode="create", dry_run=true → false)` | Applied the project coding standard and generated two clean native HDevelop scripts: `train_digit_ocr.hdev` (trains a 11-class `B`+`0–9` MLP `model/pack_digit.omc` from 684 augmented character samples, training error `0.0413`) and the main batch OCR script combining the trained MLP with built-in `DotPrint` classifiers. |
| **4. Validate, scan & batch-run** | `validate_hdevelop(validation_level="body", expected_sha256=...)` · `halcon-mcp style scan . --format json` · `run_hdevelop` | Parsed both final `.hdev` files cleanly with HDevEngine, passed deterministic `style scan` (exit `0`, zero forbidden operators), and executed the full 36-image batch at **10.6 ms/image** on average (e.g., `sample_01.jpg` → batch `B2803050309`, expiry `2029.03.05`, min confidence `0.9949`). |
| **5. Independent read-only review & delivery** | Read-only reviewer subagent + `evidence/review_session.json` | Audited final file SHA-256 hashes, native batch-operator usage, resource cleanup (`clear_ocr_class_mlp` / `close_file`), and reproducible evidence before finalizing the character CSVs and overlays (shown in [Showcase #1](#showcase)). |

---

## Engineering Principles We Stick To

- **Non-disruptive index updates**: Windows locks open SQLite files, so `index update` builds into a staging file, runs `PRAGMA integrity_check`, publishes to `data/versions/knowledge-<timestamp>-<sha8>.db`, and atomically swaps `data/current.json`. Active clients stay uninterrupted; unchanged sources are a no-op.
- **No pretending static checks mean "it works"**: `hdev check` proves XML structure, `validate_hdevelop(validation_level="body")` proves HDevEngine can parse reachable code without execution, and `style scan` proves deterministic style compliance—none of them claim algorithm correctness until `run_hdevelop` actually runs with verified outputs and independent Golden evaluation.
- **Source files stay untouched unless explicitly committed**: constant sweeps edit isolated copies; protected-source edits only replace the original via a Windows file transaction after re-protection, re-open verification, real execution check, and full plaintext cleanup.
- **Honest boundaries**: unknown operators return `unavailable`; truncated responses declare budget metadata; unrendered headless `dev_*` calls emit `display_not_rendered` warnings; non-PNG-native images (`real`, 2-ch, 4-ch) disclose their display mapping instead of pretending to be lossless.

---

## Handy CLI Commands

Add the installation directory to the terminal's `PATH`, then invoke `halcon-mcp style ...` directly, or use the executable's full path. Style stdout/stderr use UTF-8, including redirected output.

The hard rule `R09-TUPLE-FIND` detects direct counting/indexing of unchecked `tuple_find` results. It uses the existing `checks[].rule_id/source/file/procedure/body_line/location/confidence/severity/verdict/message` fields and per-file `enforced_files[].checks`. `get_operator(..., parameter="orientation", detail="compact")` retrieves the selected result section with unit attention; formal parameter names are supported too.

```bash
# Index maintenance
halcon-mcp index status
halcon-mcp index verify
halcon-mcp index cleanup

# Read-only coding-style scan and global profile library
halcon-mcp style scan "D:\\work\\hdevelop" --format json
halcon-mcp style scan . --format table --max-files 200 --forbid-operator create_deep_ocr
halcon-mcp style scan . --format csv --no-compact
halcon-mcp style scan "D:\work\references" --samples --format json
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

### Editing with project conventions

Before creating or editing a program, read the project's existing `halcon-mcp/HALCON_CODING_STANDARDS.md`. Its confirmed conventions take precedence over the examples in the common instructions, Runtime, `edit_hdevelop_code` and `halcon_usage_guide(topic="generating")`. Both style skills require an explicit request. Ordinary edits do not start a scan, extract a profile or launch an independent review.

Plan non-overlapping edits against one snapshot. Check the full preview for omitted comments and blank lines, including when replacing a mixed selection with statements alone. Submit the same inputs with `dry_run=false`. A compact receipt may contain only `diff_summary`. Read back using `expected_sha256` set to `new_file_sha256` (creation uses `file_sha256`). Check line types, exact spacing, comments, blank lines and neighbors. Stop on discrepancies. Validate the body on that SHA, then explicitly run and verify the executed SHA and outputs. See the [isolated client comparison](scripts/acceptance_108.md) for coverage and reproduction steps.

### Reading a schema 3 style scan

`style scan` looks up the nearest project for each file, stopping at the Git root or a project with only a prose standard. Top-level `r02`, `policy_source` and `forbidden_operators` describe the scan entry point. When a file belongs to another project, use the corresponding fields on its `enforced_files[]` or `skipped_exempt[]` entry. This also applies to `--samples`.

`halcon-mcp/metadata.json` lists SHA-256 hashes in `files`, including the optional `r02.json`. For example, `{"schema_version":1,"confirmed":{"indent_width":2}}` confirms two spaces per level. Each project setting overrides explicitly inherited snapshots. Copying a template alone enables no rules. Inspect `r02.rules` for missing versions, unresolved legacy inheritance, undeclared values or conflicts. These need review. Damaged assets, including a missing manifest or required snapshot in a composed project, return exit code 3.

With default v6, tabs in indentation, incorrect four-space nesting, misaligned branches or closing lines, and definite violations of call, comma, assignment or comment spacing fail the scan (exit 1). Ten consecutive statements prompt a layout review. Ten or more statements without a substantive comment prompt a comment review. These `REVIEW` findings leave the exit code unchanged. A skipped required file or an empty scope yields `UNVERIFIED` (2) unless a hard failure takes priority.

For each Procedure, `comment_lines = blank_lines + comments`. A trimmed empty or star-only comment node is blank. `*text` counts as a comment and fails v6 spacing. `statement_lines` counts statements separately. `typography` reports the ten most frequent widths or spacing patterns, `other`, `total`, `evaluated` and `passed`. Both compact and full output omit source bodies. Only `--samples` selects raw R02 observations with `passed: null`. Keep all readable samples, including outliers. Other rules, exemptions and coverage checks still apply. See the [parameter and output examples](src/halcon_mcp/assets/skills/halcon-style-author/references/profile-layout.md).

Profile metadata stays at schema 2 and schema 1 remains readable. The installer records the global default's directory digest in `config/installer-agent-owners.json`, including the parameter file and template. Scanning and upgrading leave existing project copies intact. Explicitly applying `style use` with authorized `--force` retains a `.bak` copy.

### Confirming a personal style

Explicitly invoke `halcon-style-author` to compare `--samples` distributions with source readback. Review counts, denominators, confidence and conflicting styles for each layout and comment rule. Only confirmed scanner parameters enter `r02.json`. The profile records unresolved items separately. Copying the installed default template records `template_source` without inheriting its four-space indent. Review stage boundaries and comment purpose manually.

You can approve the rules without saving any examples. Review each redacted snippet **and its source description** separately. Prefer 3–5 snippets of 5–20 lines each (300 lines total at most). Only approved snippets appear in the indexed, hashed `examples.md`. With zero approvals, the profile records the reason and omits that file. After applying, check the project scan against the confirmed parameters and the receipt against the actual files.

For an isolated comparison in a source checkout, run the following in Bash with the project environment active. Use fresh directories. The fixture simulates confirmation for two-space indentation, spacing around assignments and after commas, a blank line between stages and a purpose comment before each stage. Both commands leave your personal library untouched.

```bash
PYTHONPATH=src python scripts/style_author_fixture.py --dest tmp/style-107
HALCON_MCP_STYLE_HOME=tmp/style-107 PYTHONPATH=src python -m halcon_mcp.cli.main style use two-space --dest tmp/project-107 --json
```

The generator writes a UTF-8 JSON receipt to stdout, including when piped or redirected. It publishes the library only after assembly succeeds. If `--dest` already exists, it exits with an error and preserves that path. Use a new directory to generate another copy.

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
    --installer dist/HALCON-MCP-0.7.0-Setup.exe \
    --out dist/release-manifest.json
```

The build script only writes under `build/` and `dist/`; it never runs the installer or changes system settings.

---

<a id="limitations"></a>
## Honest Limitations & Current Boundaries

Version `0.7.0` supports HALCON releases with official Python bindings (20.11 and newer); tested baseline: 24.11.1.0. A few things to know upfront before you rely on it:

- **Platform & version**: Windows x64 + HDevelop; Runtime supports releases with official Python bindings, from HALCON 20.11 onward. The tested baseline is 24.11.1.0; other releases follow the runtime identity checks and local documentation compatibility warnings.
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
