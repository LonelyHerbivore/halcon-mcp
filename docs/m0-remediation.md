# M0 第一轮验收退回整改报告

> **历史文档（2026-10-23 标注）**：其中 ACL/跨账户/G0 相关内容**已永久作废**；当前安全范围见 [decisions.md](decisions.md)。

- 整改日期：2026-10-21
- 触发来源：独立验收 `task_9e387667c572` 的 FAIL 结论（证据：P0 `run_probe` 无条件对调用者路径递归 `icacls /T` + `shutil.rmtree`；P1 `bootstrap.sh` 未应用 `uv.lock`）
- 范围：仅 M0 缺陷修复，不扩展到 M1；未修改 `F:\Halcon24\...`、未安装全局程序、未创建系统账户、未变更项目外 ACL、未写 C 盘（见 §5）
- 结论：**P0 与 P1 均已修复并有回归测试；`bash scripts/check.sh` 全绿；不影响历史的 G0 判定仍为「单账户通过、双账户未验证」**

---

## 1. 缺陷 P0：`run_probe(root)` 的破坏性路径处理

### 1.1 原缺陷（历史记录，保持原样）

整改前 `run_probe` 的实现为：

```python
root = root.resolve()
if root.exists():
    _restore_owner_control(root)          # icacls <root> /grant ... /T /C /Q（递归）
    shutil.rmtree(root, ignore_errors=False)
root.mkdir(parents=True)
```

问题：

1. `resolve()` 只消除符号链接，**不是安全边界**：传项目根、用户目录、盘符根都会照删。
2. `icacls /T` 递归修改 DACL，会跟随 junction/重解析点把权限授予扩散到目标树。
3. 已存在的任意目录被无条件清空，无「是否本探针创建」的证明。
4. `resolve()` 后再用，等于把「项目内路径」和「符号链接目标」混为一谈。

### 1.2 修复方案（fail closed + 唯一工作目录）

新增安全边界（`src/halcon_mcp/security/probe.py`）：

| 机制 | 说明 |
| --- | --- |
| 唯一允许子树 | `<项目根>/tmp/m0-probe/`，由 `probe_subtree_root()` 计算；目标必须是它的**直接子目录** |
| 纯词法校验 | 先 `os.path.abspath`（不 `resolve`），拒绝相对路径、项目根、`tmp` 根、项目父目录、盘符根、家目录 |
| 危险名拒绝 | 拒绝含 `:`（NTFS ADS）、首尾空格/点等可被系统重解释的目录名 |
| 重解析点 | 目标本身 + 从卷根到 `m0-probe` 的**整条祖先链**逐项 `lstat` 检查 `FILE_ATTRIBUTE_REPARSE_POINT` / `S_ISLNK` |
| 创建标记 | 探针自建目录写入 `.halcon-m0-probe.json`（magic=`halcon-m0-probe`、run_id、user_sid、created_at） |
| 已有目录校验 | 必须：是普通目录、标记文件存在且可解析、magic 匹配、**所有者 == 当前用户 SID**；否则抛 `ProbePathError` |
| 树内重解析点 | 递归 `icacls` / `rmtree` 之前 `_assert_tree_has_no_reparse()` 逐层 `os.scandir` + `lstat`（不跟随）检查 |
| 删除前复查 | `remove_probe_dir()` 删除前重新校验标记与重解析点 |
| 默认行为 | `run_probe()` 无参数：新建 `tmp/m0-probe/run-<UTC时间>-<uuid>/`，**运行结束自动删除**；调用者提供路径：**永不自动删除**（`cleanup="kept"`） |
| 失败即中止 | 任何校验失败抛 `ProbePathError`，**不创建、不删除、不改 ACL** |

关键点：`run_probe(root)` 不再接受「任意已有目录」。若传入已存在目录，只接受本探针此前创建并打标记者；复用时会先检查树内重解析点，再清空内容重建。

### 1.3 残余局限（如实记录，不宣称绝对安全）

- **TOCTOU**：校验与 `rmtree` 之间存在窗口。Windows 无 `openat` 语义，彻底消除需 `NtCreateFile` + `FILE_FLAG_OPEN_REPARSE_POINT` + 句柄相对删除；M0 未实现，已写入 `docs/m0-report.md` 的未验证项，M4 再评估。
- 本机实测：Windows junction 在 Python 中 `is_symlink()` 返回 **False**、`is_dir()` 返回 **True**（只有 `lstat().st_file_attributes` 能识别），因此所有判定都基于 `lstat` 属性位，不依赖 `is_symlink()`。
- `shutil.rmtree(junction)` 在 Python 3.12.10 会抛 `Cannot call rmtree on a symbolic link`（本机实测，目标内容未受影响）——这是第二道防线，不是第一道。

### 1.4 P0 回归测试（`tests/test_probe_path_safety.py`，第一轮 18 项；第二轮补丁后 20 项，全部无破坏性）

| 用例 | 断言 |
| --- | --- |
| `test_rejects_dangerous_targets_without_touching`（7 参数） | 项目根 / tmp 根 / 项目父目录 / 盘符根 / 家目录 / `src` / 旧 `tmp/acl-probe` 均抛 `ProbePathError` |
| `test_rejects_external_absolute_path_without_creating_anything` | 项目外（C 盘）路径被拒且**未被创建**（测试自身不写 C 盘） |
| `test_rejects_unmarked_existing_dir_inside_probe_subtree` | 子树内未标记目录被拒，**哨兵文件仍在** |
| `test_rejects_similar_prefix_path` | `m0-probe-evil`、`m0-probe-evil` 变体均被拒 |
| `test_rejects_nested_path_below_probe_run_dir` | 两级嵌套路径被拒 |
| `test_rejects_relative_path` | 相对路径被拒 |
| `test_rejects_marked_dir_whose_marker_is_tampered` | 篡改标记 → 拒绝 |
| `test_rejects_symlinked_probe_dir_and_keeps_target` | junction 指向真实目录 → 拒绝，**目标哨兵完好** |
| `test_rejects_reparse_point_inside_ancestor_chain` | `tmp/m0-probe` 被替换为 junction → 拒绝，哨兵完好 |
| `test_rejects_marked_dir_containing_nested_junction` | 已标记目录**内部**藏 junction → 拒绝（阻止递归 icacls/rmtree） |
| `test_run_probe_accepts_its_own_marked_dir` | 自建标记目录可复用，`cleanup=kept` |
| `test_absent_child_under_subtree_is_created_and_kept` | 子树内新名字可创建、打标记、不自动删除 |

所有用例的清理都只删除**本测试自己创建**的文件/链接，不测试性删除任何真实目录；`_remove_link()` 用 `rd` 删 junction，**不跟随**目标。

### 1.5 既有 ACL 12 项探针保持

`tests/test_security_probe.py::test_probe_report_all_checks_pass` 断言 `len(report.checks) == 12` 且全 PASS，`cleanup == "removed"` 且目录已消失。12 项内容与整改前完全一致（共享区读/写拒绝 3 项、私有目录 4 项、有效权限、抢占检测、SQLite 只读 2 项、共享可读）。

---

## 2. 缺陷 P1：`bootstrap.sh` 未应用 `uv.lock`

### 2.1 原缺陷

```bash
uv pip install --python ".venv/Scripts/python.exe" -e ".[dev]"
```

`uv pip install` 是 **pip 兼容层**：它接受 `pyproject.toml` 的约束后**重新求解**，完全无视 `uv.lock`。结果：

- 锁文件形同虚设，无法复现构建；
- 传递依赖可能漂移到未锁定的新版本；
- venv 中可能残留锁文件外的包（本机旧 venv 就残留 `pyinstaller 6.22.3`、`altgraph`、`pefile`、`setuptools`）。

### 2.2 修复

```bash
PYTHON_VERSION="${HALCON_MCP_PYTHON:-3.12}"
uv sync --locked --extra dev --python "$PYTHON_VERSION"
```

| 语义 | 说明 |
| --- | --- |
| `--locked` | 断言 `uv.lock` 不需要更新；不一致直接失败，**绝不重新求解** |
| `--extra dev` | 安装 `[project.optional-dependencies].dev` |
| `--python 3.12` | 显式解释器版本，与 M0 基线一致；可用 `HALCON_MCP_PYTHON` 覆盖 |
| 项目本地 `.venv` | `uv sync` 默认在项目根创建/使用 `.venv`（`UV_PROJECT_ENVIRONMENT` 未设置） |
| 清理多余包 | 同步语义：移除锁文件外的包（实测卸载了旧 venv 中 7 个 PyInstaller 相关包） |

`pyproject.toml` 的 `requires-python = ">=3.11"` **未改动**（不擅自收紧或放宽官方需求）；`target-version`/`python_version` 仍为 3.11，但开发与自检以 3.12 为基线。

### 2.3 实际执行结果

```bash
$ uv --version
uv 0.11.3 (45da18ac3 2026-04-01 x86_64-pc-windows-msvc)      # 任务要求的 0.11.3，命令可用

$ uv lock --check --offline
Resolved 43 packages in 1ms
rc=0

$ bash scripts/bootstrap.sh
Resolved 43 packages in 1ms
   Building halcon-mcp @ file:///D:/Halcon%20MCP
Uninstalled 7 packages in 271ms
Installed 1 package in 7ms
 - altgraph==0.17.5  - pefile==2024.8.26  - pyinstaller==6.22.3
 - pyinstaller-hooks-contrib==2026.9  - pywin32-ctypes==0.2.3  - setuptools==84.2.1
rc=0
```

在项目 `tmp/` 下的小型副本上验证「确实能创建项目本地 `.venv`」：

```bash
$ uv sync --locked --extra dev --python 3.12      # tmp/bootstrap-verify（已删除）
Creating virtual environment at: .venv
... rc=0
$ uv pip list | grep -E "^(mcp|pytest|ruff|mypy) "
mcp 2.3.0 / mypy 1.19.0 / pytest 8.4.2 / ruff 0.14.5     # 与 uv.lock 一致
$ sha256sum uv.lock（副本 vs 仓库） → 完全相同（锁文件未被改写）
```

### 2.4 P1 回归测试（`tests/test_lock_sync.py`，7 项，真实执行命令）

| 用例 | 断言 |
| --- | --- |
| `test_lockfile_is_up_to_date_with_pyproject` | `uv lock --check --offline` rc=0 |
| `test_venv_is_synchronized_with_lockfile_and_dev_extra` | `uv sync --locked --extra dev --check --offline` rc=0 且输出 `Would make no changes` |
| `test_negative_dependency_drift_is_detected` | 副本中把 `ruff==0.14.5` 改为 `0.14.4` → `uv lock --check` rc≠0，`uv sync --locked --dry-run` rc≠0 |
| `test_negative_version_drift_is_detected` | 副本中把项目版本改为 `0.1.1` → `--check` rc≠0 |
| `test_negative_missing_lockfile_fails_locked_sync` | 删除副本 `uv.lock` → `--locked` rc≠0 且提示 lockfile |
| `test_negative_corrupted_lockfile_is_rejected` | 写入非法锁文件 → `--locked` rc≠0 |
| `test_bootstrap_uses_locked_sync` | 只扫描可执行语句：必须有 `uv sync --locked`、`--extra dev`；不得有 `uv pip install`；不得含 `pyinstaller` |

这些是**行为断言**，不是文本存在性断言（唯一文本断言 `test_bootstrap_uses_locked_sync` 检查的是脚本自身使用哪条命令，且已排除注释行）。

所有负例副本建在 `tmp/pytest-*/` 下，测试结束由 pytest 清理；全程 `--offline`，未访问网络（首次联网验证仅用于 §2.3 的副本 `.venv` 创建，已删除）。

### 2.5 PyInstaller 的归属（澄清）

`pyinstaller==6.22.3` **不在** `pyproject.toml` 中，也不在 `uv.lock` 里，仅作为 M0 打包可行性试验在旧 venv 手工安装过。本次 `uv sync` 已把它从 venv 移除——这是**预期行为**：

- PyInstaller 是**构建期工具**，不是产品运行依赖；
- M5 冻结方案定型后再决定是否加入独立 `[dependency-groups].build` 或独立 requirements，不混入产品 `dependencies`；
- 冻结产物仍存在（`build/pyinstaller/dist/`），§3 的冻结探针可复现。

---

## 3. 验证记录（实际执行命令与结果）

所有命令均先 `source scripts/env.sh`（或由脚本内部 source），工作目录 `D:/Halcon MCP`，未写项目外目录。

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（ruff / mypy / pytest 58 项 / acl-probe 12 项 / mcp-sdk / cli） |
| 2 | `.venv/Scripts/ruff.exe check src tests scripts packaging` | `All checks passed!` |
| 3 | `.venv/Scripts/mypy.exe` | `Success: no issues found in 10 source files` |
| 4 | `.venv/Scripts/python.exe -m pytest -q` | `58 passed in 3.47s` |
| 5 | `.venv/Scripts/python.exe -m halcon_mcp.security.probe` | 12 项全 PASS，`cleanup=removed`，目录已自动删除 |
| 6 | `.venv/Scripts/python.exe scripts/probe_mcp_sdk.py` | `MCP_SDK_STDIO_PROBE: PASS` |
| 7 | `.venv/Scripts/python.exe scripts/probe_frozen_server.py` | `FROZEN_STDIO_PROBE: PASS`（产物 `build/pyinstaller/dist/halcon-mcp-serve-probe/halcon-mcp-serve-probe.exe` 存在） |
| 8 | `uv lock --check --offline` | rc=0，43 包 |
| 9 | `uv sync --locked --extra dev --check --offline` | rc=0，`Would make no changes` |
| 10 | `bash scripts/bootstrap.sh` | rc=0，venv 与锁文件同步 |

测试分布（58 项）：

```text
test_cli.py                 6
test_env_isolation.py       6   (原 3 → 新增 3)
test_lock_sync.py           7   新增
test_mcp_sdk.py             3
test_packaging_paths.py     5
test_probe_path_safety.py  18   新增
test_security_probe.py      7   (原 7，改为无参数调用)
test_sqlite_fts5.py         3
test_sqlite_readonly_acl.py 3
```

### 未验证 / 未运行

- **双账户跨用户 ACL**：仍为未验证阻塞项（无法创建系统账户），G0 判定不变。
- **TOCTOU 窗口**：未消除，已记录。
- **`--onefile` 打包、杀软误报、清洁机运行**：M5 范围，未做。
- `tmp/acl-probe/`（整改前的旧布局目录）仍在磁盘上，被 .gitignore 排除；新探针会**拒绝**它（无标记），旧目录未删除也未复用——如需清理应由人工确认后删除。

---

## 4. 受影响文件清单

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `src/halcon_mcp/security/probe.py` | 修改 | P0：路径约束、标记、重解析点检查、唯一工作目录、自动清理 |
| `scripts/bootstrap.sh` | 修改 | P1：`uv pip install` → `uv sync --locked --extra dev --python 3.12` |
| `scripts/check.sh` | 修改 | acl-probe 改为无参数调用（自建唯一目录并自动清理） |
| `tests/test_probe_path_safety.py` | 新增 | 18 项 P0 无破坏回归 |
| `tests/test_lock_sync.py` | 新增 | 7 项 P1 锁同步正/负例 |
| `tests/test_security_probe.py` | 修改 | 适配无参数 `run_probe()`，增加 12 项与自动清理断言 |
| `tests/test_env_isolation.py` | 修改 | 新增：Windows 路径格式、真实临时文件落盘、`uv cache dir` 位置 |
| `docs/m0-remediation.md` | 新增 | 本文件 |
| `docs/m0-report.md` | 修改 | 更新状态与指向本文件；**保留原 FAIL 记录与历史结论** |

未改动：`pyproject.toml`、`uv.lock`、`AGENTS.md`、`docs/implementation-plan.md`、其他 `docs/*`、`packaging/*`、`src/halcon_mcp/cli|discovery|knowledge|readers|server/*`。

---

## 5. C 盘与环境隔离的透明度说明

- 本轮整改**未执行任何项目外写操作**：没有 `pip`/`uv` 的裸调用，所有命令都经 `scripts/env.sh` 或显式 `UV_CACHE_DIR`/`TEMP`。
- 唯一一次「项目外路径」出现在测试中：`test_rejects_external_absolute_path_without_creating_anything` 用**不存在的** `C:\halcon-m0-probe-should-not-exist` 作为「应被拒绝的外部路径」样本，并断言它**仍不存在**——没有创建、没有删除、没有改 ACL。
- junction 测试全部在 `D:\Halcon MCP\tmp\m0-probe\` 内创建，用 `mklink /J`，用 `rd` 删除链接本身（不跟随目标）。
- **历史事实保持**：M0 第一轮曾在 `C:\Users\asus\AppData\Local\pip\cache\` 写入约 63 KB（根因：未 source `env.sh` 就运行 `python -m pip index versions mcp`），已在 `docs/m0-report.md` §5 如实记录，本轮**不修改、不淡化**该段历史。
- 说明：`tmp/uv-*.lock` 是 uv 在 `TEMP`（已指向项目 `tmp/`）下创建的进程锁文件，uv 退出后不会自行删除。它们全部落在项目内，不属于越界写入；不影响安全结论，由 `tmp/` 的整体清理一并处理。
- 本轮新增的自动化断言（`tests/test_env_isolation.py`）把「看似项目内」升级为「真实落盘在项目内」：真实创建临时文件并检查物理路径、调用 `uv cache dir` 检查 uv 缓存位置、并验证导出值是 Windows 绝对路径（`X:\...`）而非 MSYS 路径（`/d/...`）。

---

## 6. 已知风险与遗留

| # | 项 | 状态 |
| --- | --- | --- |
| 1 | 双账户跨用户 ACL | **未验证**（G0 阻塞项，M4 补齐） |
| 2 | 探针删除的 TOCTOU 窗口 | 未消除，已记录；M4 评估句柄删除 |
| 3 | `tmp/acl-probe/` 旧目录残留 | 被忽略、被新探针拒绝；需人工确认后清理 |
| 4 | 首次联网 `uv sync` 会访问 PyPI | 正常行为；离线时需预热缓存（`UV_OFFLINE=1` 会导致缺包失败） |
| 5 | PyInstaller 未纳入锁文件 | 有意为之（构建期工具），M5 定型 |

---

## 7. 第二轮补丁（2026-10-21）：门禁不允许关键依赖缺失/skip

### 7.1 触发来源与现象

独立复验 `task_3e0e09ac88c7`（报告：`tmp/m0-acceptance-round2.md`，结论 CONDITIONAL）
判定 §3 门禁 **FAIL**，阻断项 **P2**：

- 在 `uv` 不在 PATH 的环境下执行 `bash scripts/check.sh` → `50 passed, 8 skipped`，
  pytest 退出码 0，`check.sh` 打印 **ALL CHECKS PASSED** 并返回 0。
- 8 个 skip = `tests/test_lock_sync.py` 全部 7 项 + `tests/test_env_isolation.py::test_uv_cache_dir_resolves_inside_project`，
  原因均为 `shutil.which("uv") is None`。
- 根因：`check.sh` 只看各命令退出码，而 pytest 对「有 skip」返回 0；且 `check.sh`
  自身从未强制校验 `uv.lock`。
- 该报告同时列出的其它项（P0-A 悬空 junction、P0-B 裸异常/测试顺序、P1-A 锁内哈希、
  P1-B `UV_PYTHON_INSTALL_DIR`/`UV_TOOL_DIR`、P1-C 离线负例理由、P3 `ruff format`、P4 冻结探针）
  经核对**均不造成门禁假绿**，不属于本轮阻断项，未在本轮修改（见 §7.6）。

### 7.2 修复：两道互相独立的闸门

| 闸门 | 文件 | 行为 |
| --- | --- | --- |
| 前置依赖门禁 | `scripts/check_deps.sh`（新增） | 有 uv 才继续；**无 uv 立即非 0 退出**并打印可操作诊断（已查找位置、PATH 修法、`HALCON_MCP_UV` 覆盖、官方安装地址、M0 基线 0.11.3）。有 uv 时显式执行 `uv lock --check --offline` 与 `uv sync --locked --extra dev --check --offline` |
| pytest 严格 skip 模式 | `tests/conftest.py` + `scripts/check.sh` | `check.sh` 导出 `HALCON_MCP_STRICT_SKIPS=1`；conftest 的 `pytest_runtest_makereport` 把 `test_lock_sync.py` / `test_env_isolation.py` 的 skip 改写为 **failed**。即使有人绕过 check_deps.sh 直接跑 pytest，关键证据也不会静默跳过 |

`check.sh` 的执行顺序变为：
`deps → ruff → mypy → gate-self-test → pytest(严格) → acl-probe → mcp-sdk → cli`。

### 7.3 PATH 差异的处理（Claude Code 终端 vs WebCodex run_process）

复验中指出的环境差异是真实的：`uv` 由用户级安装（`~/.local/bin/uv.exe`），
并非所有运行器都继承同一份 PATH。处理方式为**只读发现**，不下载、不安装、不写 C 盘：

- `scripts/env.sh` 新增 `ensure_uv_on_path()`：仅当 `command -v uv` 失败时，依次探测
  `$HALCON_MCP_UV`、`~/.local/bin/{uv,uv.exe}`、`~/.cargo/bin/{uv,uv.exe}`、
  `%LOCALAPPDATA%\Microsoft\WinGet\Links\uv.exe`、`%LOCALAPPDATA%\Programs\uv\uv.exe`，
  找到则前插其目录到 PATH（用 `cygpath -u` 转成 MSYS 形式，否则 `C:\...` 会被 `:` 切断）。
- 置 `HALCON_MCP_UV_DISCOVERY=off` 可关闭自动发现，用于**真实复现「没装 uv」**的门禁行为。
- 探测失败不抛错，交由 `check_deps.sh` 统一报错，避免两个地方各说一套。

**实现要点（易踩坑）**：`env.sh` 启用 `set -e`，早期版本用
`[ "$X" = off ] && return 1` 关闭发现；条件为假时整条 AND 列表返回 1，会直接终止
调用脚本，导致发现逻辑永远走不到。已改为 `if` 语句。

### 7.4 复验报告点名的两项可复现边缘问题（已纳入本任务）

主 Agent 在范围内明确要求一并修掉第二轮复验指出的 P0-A、P0-B。两者都不是「假绿」，
但都是可复现的缺陷，且修复面很小：

**P0-A 悬空 junction 祖先漏检**（`probe.py::_check_no_reparse_ancestors`）

```python
# 旧：悬空 junction 的 exists() 与 is_symlink() 都是 False，于是被跳过
if (item.exists() or item.is_symlink()) and _is_reparse_point(item): ...
# 新：直接看 lstat 属性位（_is_reparse_point 对不存在的普通路径返回 False）
if _is_reparse_point(item): ...
```

本机实测（`tmp/` 内构造悬空 junction）：`lexists=True / exists=False / is_symlink=False`，
而 `lstat` 的 `FILE_ATTRIBUTE_REPARSE_POINT` 为 True——只有属性位能识别。
新增回归 `test_rejects_dangling_junction_ancestor`：先断言前置条件（junction 悬空），
再要求 `_check_no_reparse_ancestors` 与 `run_probe` 都抛 `ProbePathError`。

**P0-B 子树缺失时的裸异常 + 用例顺序依赖**（`probe.py::run_probe`）

```python
# 旧：tmp/m0-probe 不存在时抛裸 FileNotFoundError，栈迹直达 stderr
root.mkdir()
# 新：建出父级，并把 OSError 统一包装成 ProbePathError
try:
    root.mkdir(parents=True)
    _write_probe_marker(root, root.name)
except OSError as exc:
    raise ProbePathError(f"unable to create probe dir {root}: {exc}") from exc
```

回归：
- `test_absent_child_under_subtree_is_created_and_kept` 显式 `subtree.mkdir(parents=True, exist_ok=True)`，
  不再依赖其它用例先建子树；
- 新增 `test_absent_subtree_is_created_for_explicit_target`：子树完全不存在时显式路径也能创建成功。

实测：先删除 `tmp/m0-probe`，再**单跑**上述两个用例 → `2 passed`（修复前该场景 1 failed）。

附带修正测试辅助函数 `_make_junction` / `_remove_link`：原来用
`link.exists() or link.is_symlink()` 判断链接是否存在，对悬空 junction 同样失效
（`_make_junction` 会认为「已存在」而返回 False）。改为 `os.path.lexists`。

### 7.5 门禁自测（`tests/test_check_gate.py`，新增 8 项）

| 用例 | 断言 |
| --- | --- |
| `test_uv_must_be_installed_for_g0` | 找不到 uv 时**失败**而非 skip（防止「关键依赖缺失」被跳过） |
| `test_dependency_gate_fails_loudly_without_uv` | 移除 PATH 中 uv 目录 + 关闭发现 → rc≠0、`DEPENDENCY GATE FAILED`、诊断含 `uv --version`/`PATH`/官方地址 |
| `test_dependency_gate_passes_when_uv_available` | uv 可用 → rc=0，且两条锁命令都真实执行 |
| `test_installed_but_missing_from_path_is_discovered` | uv 不在 PATH 但已安装（`HALCON_MCP_UV`）→ 门禁通过 |
| `test_strict_mode_turns_critical_skips_into_failure` | 同一批用例：默认模式 skip→rc0（旧漏洞可复现），严格模式 skip→rc≠0 |
| `test_check_sh_end_to_end_fails_without_uv_and_still_runs_static_checks` | `check.sh` rc≠0、无 `ALL CHECKS PASSED`、`[FAIL] deps`+`[FAIL] pytest`，但 `ruff`/`mypy` 仍 `[PASS]`（失败可归因于 uv） |
| `test_critical_suites_run_without_skip_when_uv_available` | uv 可用时两条关键用例链 **13 passed、0 skipped** |
| `test_check_sh_uses_strict_skip_mode` | 结构断言：`check.sh` 必须含 `HALCON_MCP_STRICT_SKIPS=1` 与 `check_deps.sh` |

**防递归**：本文件会端到端调用 `check.sh`，而 `check.sh` 又会跑 pytest。约定
`HALCON_MCP_GATE_INNER=1`：`check.sh` 在 `gate-self-test` 之后的 pytest 中置位，
`tests/conftest.py::pytest_collection_modifyitems` 据此**在收集阶段剔除**本文件
（deselect，不是 skip，故不会在门禁输出里制造「被跳过」的假象）。测试自身调用
`check.sh` 时也会置位该变量，截断递归。

### 7.6 实测记录（2026-10-21，本机）

| # | 命令 / 场景 | 结果 |
| --- | --- | --- |
| 1 | `bash scripts/check.sh`（uv 在 PATH） | `deps PASS / ruff PASS / mypy PASS / gate-self-test 8 passed / pytest 60 passed / acl-probe PASS / mcp-sdk PASS / cli PASS` → **ALL CHECKS PASSED**，rc=0 |
| 2 | 同命令，PATH 去掉 `~/.local/bin`（uv 已安装但不在 PATH） | `[info] uv=.../uv 0.11.3` → 自动发现，同上全绿，rc=0 |
| 3 | 同命令，PATH 去掉 `~/.local/bin` **且** `HALCON_MCP_UV_DISCOVERY=off` | `[FAIL] deps`（诊断完整）、`[FAIL] gate-self-test`、`[FAIL] pytest`（跳过被改写为 failed/error）、ruff/mypy 仍 PASS → **CHECKS FAILED**，rc=1 |
| 4 | `pytest tests/test_check_gate.py` | 8 passed |
| 5 | `pytest`（全量，含门禁自测） | 68 passed |
| 6 | `env -u TEMP -u TMP pytest -q`（未隔离环境直接跑测试） | 68 passed，C 盘无 `pytest-of-asus` 产生 |
| 7 | 删除 `tmp/m0-probe` 后**单跑**两项「子树缺失」用例 | 2 passed（修复前 1 failed） |
| 8 | `uv lock --check --offline` / `uv sync --locked --extra dev --check --offline` | 均 rc=0；`Would make no changes` |

> 注：`pytest 60 passed` 是门禁内部那一次运行的数字（`check.sh` 用
> `HALCON_MCP_GATE_INNER=1` 剔除了 8 项门禁自测，故 68-8=60）；`gate-self-test`
> 自己跑的那 8 项独立计算。

### 7.7 本轮未修改的复验建议项（如实记录）

| 项 | 为什么不阻断 | 处置 |
| --- | --- | --- |
| P1-A `--check`/`--dry-run` 不校验锁内哈希 | 真实安装时才拒绝（已被实测拦住） | 记录 |
| P1-B `UV_PYTHON_INSTALL_DIR`/`UV_TOOL_DIR` 未隔离 | 本轮未发生实际写入 | 记录，M1 前补齐 |
| P1-C 离线负例失败理由不精确 | 检测能力不受影响 | 记录 |
| P3 `ruff format --check` 未入门禁 | 与「依赖缺失」无关；纳入会一次性要求格式化 6 个既有文件 | 记录，另行决策 |
| P4 冻结探针未入门禁 | 属 M5 范围 | 记录 |

> P0-A（悬空 junction 祖先漏检）与 P0-B（子树缺失时的裸 `FileNotFoundError`）
> 已在本轮修复，见 §7.4。

### 7.8 顺带修掉的隔离缺口（验证过程中实测发现）

在验证第 3 种场景时顺带发现：**不 source `scripts/env.sh` 直接跑 `pytest`**，
临时文件会落到 `C:\Users\asus\AppData\Local\Temp\pytest-of-asus\`。

- 根因 1：pytest 在 `pytest_configure` 之前就确定 `tmp_path` 的基准目录，此时
  conftest 还没机会改 `TEMP`；`%TEMP%`（未隔离时）指向 C 盘。
- 根因 2：`tempfile.gettempdir()` 会把首次结果缓存到 `tempfile.tempdir`，之后
  只改环境变量不再生效，`tests/test_env_isolation.py::test_temp_write_actually_lands_inside_project`
  因此真实失败（这也说明该断言确实在**测行为**而不是测变量值）。

修复：

| 位置 | 改动 |
| --- | --- |
| `pyproject.toml` | `addopts` 增加 `--basetemp=.cache/pytest-basetemp`（相对项目根，早于 conftest 生效） |
| `tests/conftest.py` | `pytest_configure` 中同时设置 `tempfile.tempdir = TMP_ROOT`，不再只改 `TEMP`/`TMP` |
| `tests/test_env_isolation.py` | 增加 `tempfile.gettempdir()` 落点的显式断言 |

实测：`env -u TEMP -u TMP .venv/Scripts/python.exe -m pytest -q` → **66 passed**，
且 `C:\Users\asus\AppData\Local\Temp\pytest-of-asus` **不再产生**。
本轮验证过程中由该缺口产生的 C 盘临时目录已全部删除。

### 7.9 本轮受影响文件

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `scripts/check_deps.sh` | 新增 | uv 可用性 + `uv lock --check` + `uv sync --locked --check` |
| `scripts/check.sh` | 修改 | 增加 deps 与 gate-self-test 两项；pytest 严格 skip 模式；防递归标记 |
| `scripts/env.sh` | 修改 | `ensure_uv_on_path()`：只读发现已安装的 uv |
| `tests/conftest.py` | 修改 | 严格 skip 模式（关键模块 skip→failed）；门禁内部剔除自测；`tempfile.tempdir` 重定向 |
| `tests/test_check_gate.py` | 新增 | 8 项门禁回归 |
| `tests/test_lock_sync.py` | 修改 | skip 文案指向 `check_deps.sh` 诊断（行为不变） |
| `tests/test_env_isolation.py` | 修改 | 同上；并增加 `tempfile.gettempdir()` 落点断言 |
| `src/halcon_mcp/security/probe.py` | 修改 | 悬空 junction 祖先识别；子树缺失时 `mkdir(parents=True)` + `OSError`→`ProbePathError` |
| `tests/test_probe_path_safety.py` | 修改 | 新增 2 项（悬空 junction 祖先、子树缺失）；`_make_junction`/`_remove_link` 改用 `os.path.lexists` |
| `pyproject.toml` | 修改 | 仅 pytest `addopts` 增加 `--basetemp`（依赖与版本未动） |
| `docs/m0-report.md` | 修改 | §2.2 增加第二轮补丁标注，历史内容未改动 |

未改动：`uv.lock`、`packaging/**`、其它 `docs/*`；
未创建/修改系统账户、未改动 `F:\Halcon24\...`、未改动任何项目外 ACL。
C 盘写入情况：仅有本轮验证中因上述缺口产生的 pytest 临时目录，**已删除**；
uv/pip 缓存目录经 `find -newermt` 复查在本次会话窗口内 **0 个新文件**。

---

## 8. 第四轮安全收口（2026-10-21）：删除白名单 / 并发隔离 / 异常清理

- 触发来源：第三轮独立验收 `tmp/m0-acceptance-round3.md`（HEAD `19c3287`）。
  总判定无「漏检/假绿」阻断项，但列出 2 项 P2、3 项 P3 缺口；本轮按主 Agent 指示
  全部纳入收口，**不进入 M1**。
- 基线：`19c3287`；本轮 commit 记录见 §8.6。

### 8.1 P1 安全：`remove_probe_dir` 缺删除白名单

**缺陷（第三轮 §5.2 / §6.3 实测确认）**：旧实现首行只做
`if not path.exists() and not path.is_symlink(): return`，随后仅校验 marker 与所有者。
于是 `tmp/acc3-remove-neg` 这类**白名单外**目录（带合法 marker、属当前用户）会被
递归 `icacls /T` + `rmtree`。实测 `remove_probe_dir RETURNED -> deleted: True | sentinel alive: False`。

**修复**（`src/halcon_mcp/security/probe.py`）：

| 机制 | 说明 |
| --- | --- |
| 首行白名单校验 | `target = _validate_probe_target(Path(path))`，与 `run_probe` 完全同一套规则 |
| 绝对路径 | 相对路径直接 `ProbePathError`（不做任何 CWD 解析） |
| 唯一允许根 | 必须是 `tmp/m0-probe` 的**直接子目录**；项目根 / tmp 根 / 项目父 / 盘符根 / 家目录 / `src` / 旧 `tmp/acl-probe` / 相似前缀（`m0-probe-evil`）全部拒绝 |
| 祖先链 reparse | `_check_no_reparse_ancestors` 用 `os.lstat` 属性位检查整条链，悬空 junction 同样识别 |
| 目标 reparse | `_is_reparse_point(target)` 拒绝 junction / symlink（含悬空） |
| 防标记伪造 | marker 的 `run_id` 必须等于目录名；marker 必须是**非硬链接**的普通文件；magic 匹配；目录所有者 == 当前用户 SID |
| 悬空处理 | 用 `os.path.lexists` 判存在性（旧版 `exists() or is_symlink()` 对悬空 junction 双双为 False，会静默跳过） |
| fail closed | 任一校验失败立即抛错，**不执行 `icacls`、不删除** |

`run_probe()` 自身创建路径（`create_probe_workdir()`）本就是白名单内的直接子目录，
因此不受影响；调用者传入的目录也已在进函数前通过同一校验。

**回归**（`tests/test_probe_path_safety.py` 新增 7 项，全部只在项目 `tmp/` 内构造）：

| 用例 | 断言 |
| --- | --- |
| `test_remove_probe_dir_rejects_non_whitelisted_path` | `tmp/acc4-remove-neg`（合法 marker + 当前用户）→ 抛错，**哨兵与 marker 完好** |
| `test_remove_probe_dir_rejects_dangerous_targets`（7 参数） | 项目根 / tmp 根 / 项目父 / 家目录 / `src` / 旧 `acl-probe` / `m0-probe-evil` 全部抛错且未删除 |
| `test_remove_probe_dir_rejects_relative_path` | 相对路径抛错 |
| `test_remove_probe_dir_rejects_forged_marker_run_id` | marker 的 `run_id` 与目录名不符 → 抛错，哨兵完好 |
| `test_remove_probe_dir_rejects_unmarked_dir_in_subtree` | 白名单子树内但无标记 → 抛错，哨兵完好 |
| `test_remove_probe_dir_silently_ignores_absent_whitelisted_path` | 白名单内不存在 → 不算错误（探针正常清理后的常见态） |

手工复现第三轮负例（项目 `tmp/` 内）：

```text
RESULT: rejected -> probe path must be a direct child of D:\Halcon MCP\tmp\m0-probe,
                    got D:\Halcon MCP\tmp\acc4-remove-neg-manual
sentinel alive: True | dir exists: True
```

### 8.2 P2 稳定性：固定 `--basetemp` 导致并发 pytest 互删

**缺陷（第三轮 §6.1 实测）**：`pyproject.toml` 的
`--basetemp=.cache/pytest-basetemp` 是**固定**路径；pytest 在每个会话首次取
`tmp_path` 时执行 `rm_rf(basetemp)`（见 `.venv/Lib/site-packages/_pytest/tmpdir.py:148-153`），
两个并发会话因此互相删除对方的 `tmp_path`，复现为 `1 failed + 1 error`。

**修复**：

| 位置 | 改动 |
| --- | --- |
| `pyproject.toml` | **删除** `--basetemp`（addopts 仅保留 `-ra --strict-markers --timeout=120`） |
| `tests/conftest.py` | `pytest_configure`（`tryfirst=True`）按 `PID + uuid4[:8]` 算出会话唯一根：`tmp/pytest/session-<pid>-<uuid>` 与 `.cache/pytest-basetemp/run-<pid>-<uuid>`，并写回 `config.option.basetemp` |
| `tests/conftest.py` | 同步设置 `TEMP/TMP/TMPDIR` 与 `tempfile.tempdir` 到会话 `tmp`（保持第三轮「不写 C 盘」成果） |
| `tests/conftest.py` | 会话级 autouse fixture `isolate_probe_root`：把探针 `_PROJECT_ROOT` 指向 `SESSION_TMP/probe-sandbox`，避免并发会话争抢同一个 `tmp/m0-probe`（不改变 CLI 的边界） |
| `tests/conftest.py` | `atexit` 清理自己的两个会话根；`HALCON_MCP_PRINT_TMP_ROOTS=1` 时打印实际根，供回归核对 |
| `tests/test_pytest_isolation.py` | 新增 5 项并发回归（见下） |

`tryfirst` 是必需的：`_pytest.tmpdir` 的同名 hook 会立刻用
`config.option.basetemp` 构造并缓存 `TempPathFactory`，晚于它的修改不生效。

**回归**（`tests/test_pytest_isolation.py`，5 项）：

| 用例 | 断言 |
| --- | --- |
| `test_pyproject_has_no_fixed_basetemp` | `addopts` 中不得出现 `--basetemp`（结构回归，防止改回去） |
| `test_session_roots_are_unique_and_inside_project` | conftest 含 `os.getpid()` + `uuid.uuid4()`；子进程报告的根在项目内且不带父进程 PID |
| `test_fixed_basetemp_is_wiped_at_session_start` | **机制负例**：显式给 `--basetemp` 时，子会话会删掉该目录里的既有文件（用最小 sandbox + 真正使用 `tmp_path`） |
| `test_concurrent_sessions_do_not_delete_each_other` | **真实并发正例**：两个独立 pytest 同时跑 `test_lock_sync.py`（正/负例）+ `test_probe_path_safety.py` + `test_sqlite_fts5.py`，两边 rc=0、无 `failed`/`FileExistsError`/`FileNotFoundError`/`ProbePathError`，且两边的 `tmp` 与 `basetemp` 互不相同 |
| `test_running_from_other_cwd_keeps_roots_in_project` | 从项目外目录调用时，两个会话根仍在 `D:\Halcon MCP` 内 |

并发实测（`HALCON_MCP_GATE_INNER=1`，每轮两个进程同时跑全量）。最终形态（全部
89 项用例就位后）连续多轮：

```text
A rc=0  81 passed in 9.60s | B rc=0  81 passed in 9.59s
A rc=0  81 passed in 9.66s | B rc=0  81 passed in 9.66s
round 1: A rc=0 79 passed | B rc=0 79 passed   ← 用例补全前的早期轮次
round 2: A rc=0 79 passed | B rc=0 79 passed
round 3: A rc=0 79 passed | B rc=0 79 passed
[session-tmp] D:\Halcon MCP\tmp\pytest\session-23528-1e5d6ef5
[session-basetemp] D:\Halcon MCP\.cache\pytest-basetemp\run-23528-1e5d6ef5
[session-tmp] D:\Halcon MCP\tmp\pytest\session-5668-01b64f26
[session-basetemp] D:\Halcon MCP\.cache\pytest-basetemp\run-5668-01b64f26
```

（81 = 全量 89 − 8 项门禁自测；两个进程的 `[session-tmp]` / `[session-basetemp]`
均不同，运行后 `tmp/pytest` 与 `.cache/pytest-basetemp` 均为 0 项。）

### 8.3 P3 完整性：`run_probe` 异常路径不清理工作目录

**缺陷（第三轮 §6.4）**：`run_probe()` 原实现没有 `try/finally`；注入
`_grant_users_read_only` 抛错后，`tmp/m0-probe/run-…/` 完整遗留，进而让
`test_absent_subtree_is_created_for_explicit_target` 因「子树非空」而 skip，
**整套检查仍然 rc=0**——证据凭空消失但门禁不变色（第三轮 §5.3）。

**修复**：

| 机制 | 说明 |
| --- | --- |
| 拆分 | 12 项检查移入 `_run_probe_checks(root)`；`run_probe` 只负责创建 / 调用 / 清理 |
| `try/except BaseException` | 异常时若 `created_here and not keep`，调用 `remove_probe_dir(work_root)` 清理**本轮自建**目录后再原样抛出 |
| 不越权 | 调用者提供的目录（`created_here=False`）异常时**原样保留**，不做任何删除 |
| 清理失败即报错 | 清理本身失败时抛 `ProbeError`，消息含原始异常与清理异常，目录留作证据（不静默吞掉） |
| 成功路径不变 | 正常结束仍按 `created_here and not keep` 决定 `cleanup=removed/kept` |

**回归**（`tests/test_probe_path_safety.py` 新增 2 项）：

- `test_run_probe_cleans_up_own_workdir_on_exception`：monkeypatch
  `_grant_users_read_only` 抛 `ProbeError`，断言异常后 `tmp/m0-probe` 下**没有**
  新增 `run-*` 目录。手工复核：`leftovers: []  before==after: True`。
- `test_run_probe_keeps_callers_dir_when_exception`：调用者提供的目录在异常后
  仍然存在且 marker 完好（不越权删除）。

### 8.4 顺带：消除关键用例的 skip 漏检

`test_absent_subtree_is_created_for_explicit_target` 原实现「子树非空就 skip」，
而该用例不在 `CRITICAL_TEST_MODULES` 中，因此严格模式管不到它。两处改动：

1. **测试改为永不 skip**：用 `monkeypatch` 把探针 `_PROJECT_ROOT` 指向
   `tmp_path/fake-project`，真实构造「子树不存在」前提，不移动、不删除其它用例数据；
2. **纳入严格模式**：`tests/conftest.py` 新增 `CRITICAL_TESTS`
   （按 nodeid 匹配），该用例的 skip 同样会被判为 FAIL。

### 8.5 `env.sh` 在 HOME / LOCALAPPDATA 缺失时崩溃

**缺陷（第三轮 §6.2）**：`env -u LOCALAPPDATA … bash scripts/check_deps.sh` →
`scripts/env.sh:41: LOCALAPPDATA: unbound variable`，rc=1。方向 fail-closed，
但恰好把「缺 uv 该怎么装」的诊断吞掉了。

**修复**（`scripts/env.sh`）：

- `HOME` 用 `${HOME:-}`，缺失时回退 `${USERPROFILE:-}`；
- `LOCALAPPDATA` 用 `${LOCALAPPDATA:-}`，缺失且已知家目录时回退 `<home>/AppData/Local`；
- 两者都缺失时向 stderr 打印诊断（`HOME 与 USERPROFILE 均未设置，跳过用户级 uv 探测`），
  继续执行而不是中止；
- 候选列表用 `${home_dir:+...}` / `${localappdata_dir:+...}` 展开，空值不会产生 `/..` 之类的伪路径。

**回归**（`tests/test_env_isolation.py` 新增 2 项）：把 `HOME/LOCALAPPDATA/USERPROFILE`
与 uv 目录一起从环境中移除后 `source scripts/env.sh`，断言 rc=0、
`unbound variable` 不出现、且诊断文本可见；同时断言七个隔离变量仍全部导出。

实测（`env -u HOME -u LOCALAPPDATA -u USERPROFILE … check_deps.sh`）：
不再出现 `unbound variable`，`[FAIL] 未找到 uv …` 的完整安装指引正常打印。

### 8.6 验证记录（2026-10-21，本机）

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `bash scripts/check.sh` | `deps PASS / ruff PASS / mypy PASS / gate-self-test 8 passed / pytest 81 passed / acl-probe 12/12 PASS / mcp-sdk PASS / cli PASS` → **ALL CHECKS PASSED**，rc=0 |
| 2 | `pytest -q`（全量，含门禁自测） | **89 passed**（89 − 8 = 门禁内层 81） |
| 3 | 两个并发 `pytest -q`（`GATE_INNER=1`）×3 轮 | 每轮两个进程均 rc=0、`79 passed`，无互删错误 |
| 4 | `pytest tests/test_pytest_isolation.py` | 5 passed |
| 5 | `pytest tests/test_probe_path_safety.py` | 34 passed |
| 6 | 缺 uv（去 PATH + `HALCON_MCP_UV_DISCOVERY=off`） | `CHECKS FAILED`、rc=1；ruff/mypy 仍 PASS |
| 7 | `python -m halcon_mcp.security.probe` | 12/12 PASS，`cleanup=removed`，`tmp/m0-probe` 运行后为空 |
| 8 | `python scripts/probe_mcp_sdk.py` | `MCP_SDK_STDIO_PROBE: PASS` |
| 9 | `python scripts/probe_frozen_server.py` | `FROZEN_STDIO_PROBE: PASS` |
| 10 | 会话目录残留 | `tmp/pytest`、`.cache/pytest-basetemp` 运行后均为 0 项 |

**用例数演进**：第三轮 68 → 第四轮 **89**（+7 删除白名单、+2 异常清理、
+5 并发隔离、+2 env 缺失诊断、+2 环境隔离相关等；门禁内部运行 81 项）。

### 8.7 本轮受影响文件

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `src/halcon_mcp/security/probe.py` | 修改 | `remove_probe_dir` 白名单校验 + `lexists`；marker 增加 `run_id`/硬链接校验；`run_probe` 异常清理；检查逻辑拆入 `_run_probe_checks` |
| `tests/conftest.py` | 修改 | 会话唯一 basetemp/tmp（PID+uuid）；探针根沙箱化；关键用例精确严格 skip；会话根打印与清理 |
| `tests/test_pytest_isolation.py` | 新增 | 5 项并发/隔离回归（含机制负例与真实双进程正例） |
| `tests/test_probe_path_safety.py` | 修改 | 新增 7 项删除白名单 + 2 项异常清理；子树用例改为沙箱、永不 skip |
| `tests/test_env_isolation.py` | 修改 | 新增 2 项 HOME/LOCALAPPDATA 缺失回归 |
| `tests/test_check_gate.py` | 修改 | 去掉写死的用例条数（改为「全部通过且无 skip」） |
| `pyproject.toml` | 修改 | 移除固定 `--basetemp` |
| `scripts/env.sh` | 修改 | HOME/LOCALAPPDATA 安全默认与诊断 |
| `docs/m0-remediation.md` | 修改 | 本节（§8）增量说明，保留 §1–§7 全部历史 |
| `docs/m0-report.md` | 修改 | 订正陈旧的用例数（内层 81 / 全量 89） |

未改动：`uv.lock`、`src/**` 其它模块、`packaging/**`、其它 `docs/*`；
未创建 Windows 账户、未修改系统权限、未触碰 `F:\Halcon24\...` 或 C 盘目录。
**双账户跨用户 ACL 仍为 UNVERIFIED**，G0 判定不变，不由本轮自行升级。

---

## 9. 第五轮修复（2026-10-22）：测试固定共享路径导致的并发假红

- 基线：`ee4aec7`（第四轮）。触发来源：第四轮独立复验
  `tmp/m0-acceptance-round4.md`，唯一阻断项 **B′**：并发执行
  `bash scripts/check.sh` 会随机 `CHECKS FAILED`（实测 3/12 进程失败）。
- 定性：**只假红、不漏检**；`remove_probe_dir` 的安全不变量未受影响，
  第四轮的 `probe.py` 改动不回滚。

### 9.1 缺陷

`tests/test_probe_path_safety.py::test_remove_probe_dir_rejects_non_whitelisted_path`
使用**固定共享目录** `PROJECT_ROOT/tmp/acc4-remove-neg`：

```python
outside = PROJECT_ROOT / "tmp" / "acc4-remove-neg"   # 进程间共享
outside.mkdir(parents=True, exist_ok=True)
marker.write_text(...); sentinel = _make_sentinel(outside)
...
finally:
    marker.unlink(missing_ok=True); sentinel.unlink(missing_ok=True); outside.rmdir()
```

第四轮的「会话唯一 basetemp」只覆盖 `tmp_path`/`tempfile`，**覆盖不到模块常量
`PROJECT_ROOT`**。两个并发 pytest 进程因此共用同一目录：A 在 `finally` 删除时，
B 正在写 marker/sentinel，于是出现 `assert marker.is_file()` / `assert sentinel.is_file()`
失败，或 `PermissionError` 在 `finally` 再次抛出。

### 9.2 修复

| 位置 | 改动 | 说明 |
| --- | --- | --- |
| `tests/test_probe_path_safety.py` | `outside` 改为 `tmp_path / "acc4-remove-neg"` | `tmp_path` 随会话唯一 basetemp（PID+uuid）变化，天然按进程隔离；**仍位于项目 `D:\Halcon MCP` 内**，保持「白名单外、同所有者、带合法 marker」的被测语义 |
| 同上 | 增加前置断言 `probe_subtree_root() not in outside.parents` | 防止改动后用例变成「测白名单内路径」，弱化被测语义 |
| 同上 | 保留 `assert sentinel.is_file()` / `assert marker.is_file()` / `assert outside.is_dir()` | **未弱化任何白名单拒绝与哨兵完整性断言**，并补了「目录仍在」 |
| 同上 | 清理改为 `shutil.rmtree(outside, ignore_errors=True)` | 避免 `finally` 内 `PermissionError` 二次抛出（该路径从未被 ACL 修改，可安全递归删除） |
| 同上 | `test_absent_child_under_subtree_is_created_and_kept` 的目标名加 `uuid4()[:8]` 后缀 | 原实现「名字被占用就 skip」，并发时会让这条证据静默消失；现在永不 skip |
| `scripts/probe_mcp_sdk.py` | 工作目录改为 `tmp/mcp-probe/run-<pid>-<uuid>/`，退出时删除 | 原固定 `tmp/mcp-probe/probe_server.py`：并发两个 MCP stdio 探针会互相覆盖脚本（实测 3 进程并发虽通过，但存在写-读竞态），现已结构性消除 |
| `tests/test_pytest_isolation.py` | 新增 2 项结构回归（见 9.3） | 防止同类固定共享写入路径再次出现 |

验证「未被修弱」：把目录换到 `tmp_path` 后，白名单拒绝仍然生效（`ProbePathError`），
哨兵与 marker 在拒绝后**都存在**；`remove_probe_dir` 的 `_validate_probe_target`
首行校验保持不变。

### 9.3 同类固定共享路径的复查结论

| 位置 | 用法 | 结论 |
| --- | --- | --- |
| `tests/test_probe_path_safety.py:57/62/347/351` | `PROJECT_ROOT / "tmp"`、`tmp/acl-probe` 作为**被拒绝目标** | **只读**（`remove_probe_dir`/`run_probe` 直接抛错），不写，无竞态风险，保留 |
| `tests/test_probe_path_safety.py` 的 `run-*` 名字 | 均在会话沙箱 `SESSION_TMP/probe-sandbox/tmp/m0-probe` 内 | 第四轮 `isolate_probe_root` 已按会话隔离；本次再加 uuid 后缀消除同会话内残留争用 |
| `tests/test_lock_sync.py` 的副本 | 建在 `workdir`（= `tmp_path`） | 已隔离 |
| `tests/test_security_probe.py` / `test_sqlite_*` 的 `workdir` | 同上 | 已隔离 |
| `tests/test_pytest_isolation.py` 的 sandbox | 用 `tmp_path` | 已隔离 |
| `scripts/probe_mcp_sdk.py` | 原固定 `tmp/mcp-probe` | **已修复**（见 9.2） |
| `scripts/check.sh` 的 `acl-probe` | 探针自建 `run-<时间>-<uuid>` 唯一目录 | 已唯一；实测并发 2 进程 × 3 轮均 `cleanup=removed`、无残留 |

为把这类问题变成**可自动发现**的回归，`tests/test_pytest_isolation.py` 新增：

- `test_no_fixed_shared_write_paths_in_tests`：扫描全部 `tests/test_*.py`，
  对「由 `PROJECT_ROOT / "tmp" / ...` 派生的变量（含二次派生）执行
  `mkdir/write_text/write_bytes/touch/rmtree/unlink`」报错；
- `test_scanner_detects_known_regression`：扫描器**自身的正例**——用一份最小样本
  确认它确实能抓到旧写法（同时不误报只读断言），避免扫描器永远返回空而假绿。

### 9.4 验证记录（2026-10-22，本机）

按第四轮复验 §G.4 建议的并发口径执行（不再以单轮串行结案）：

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | **2 × `bash scripts/check.sh` 连续 3 轮** | 6/6 进程全部 `ALL CHECKS PASSED`、rc=0；每轮各自 `pytest 83 passed` |
| 2 | 2 × `pytest tests/test_probe_path_safety.py` 连续 5 轮 | 10/10 进程 `34 passed`、rc=0 |
| 3 | 3 × `pytest tests/test_probe_path_safety.py` 连续 5 轮 | 15/15 进程 `34 passed`、rc=0（第四轮该形态失败率 3/15） |
| 4 | 3 × `python scripts/probe_mcp_sdk.py` 并发 | 3/3 `MCP_SDK_STDIO_PROBE: PASS`，`tmp/mcp-probe` 运行后为空 |
| 5 | 2 × `python -m halcon_mcp.security.probe` 连续 3 轮 | 6/6 12 项全 PASS、`cleanup=removed`，`tmp/m0-probe` 为空 |
| 6 | `bash scripts/check.sh`（串行） | **ALL CHECKS PASSED**，rc=0；`deps / ruff / mypy / gate-self-test 8 / pytest 83 / acl-probe / mcp-sdk / cli` |
| 7 | `pytest -q`（全量） | **91 passed** |
| 8 | 缺 uv（去 PATH + `HALCON_MCP_UV_DISCOVERY=off`） | `CHECKS FAILED`、rc=1；`[FAIL] deps / [FAIL] pytest`，ruff/mypy 仍 PASS |
| 9 | 冻结探针 | `FROZEN_STDIO_PROBE: PASS` |
| 10 | 残留 | `tmp/m0-probe`、`tmp/pytest`、`.cache/pytest-basetemp`、`tmp/mcp-probe` 均为 0 项 |
| 11 | 项目外 | 未创建账户、未改系统 ACL；C 盘 `%TEMP%\pytest-*` 未产生 |

**用例数演进**：第三轮 68 → 第四轮 89 → 第五轮 **91**
（+2 固定共享路径扫描与扫描器自测；门禁内部运行 83 项，91 − 8）。

### 9.5 本轮受影响文件

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `tests/test_probe_path_safety.py` | 修改 | 非白名单目录改用 `tmp_path`；`run-explicit-new` 加 uuid 后缀；清理改 `rmtree(ignore_errors=True)` |
| `tests/test_pytest_isolation.py` | 修改 | 新增固定共享写入路径扫描 + 扫描器自测 |
| `scripts/probe_mcp_sdk.py` | 修改 | 工作目录按 PID+uuid 唯一并在退出时删除 |
| `docs/m0-remediation.md` | 修改 | 本节（§9）增量说明，保留 §1–§8 全部历史 |
| `docs/m0-report.md` | 修改 | 用例数订正为「门禁内层 83 / 全量 91」 |

未改动：`src/halcon_mcp/security/probe.py`（第四轮安全逻辑保持不变）、`pyproject.toml`、
`uv.lock`、`scripts/check.sh`、`scripts/env.sh`、其它 `docs/*`。
未创建/修改 Windows 账户与系统 ACL，未触碰 `F:\Halcon24\...`、C 盘目录或 Agent 配置，
**未做任何远端推送**。双账户跨用户 ACL 与 TOCTOU 窗口仍为 **UNVERIFIED**，
本轮不自评 M0 通过，不进入 M1。

---

## 10. 第六轮整改（2026-10-22）：G0 跨账户工具独立审查缺陷闭环

- 基线：`09c5c5f`（第五轮 + G0 工具首版）。触发来源：独立审查报告
  `tmp/m0-g0-cross-user-review.md`（只审不改），总判定 **FAIL**，
  阻断项为 C（可输出假绿）与 D（真实双账户跨用户检查不可达）。
- 定性：**验证工具本身的判定逻辑不可信**，而非产品代码缺陷。修复范围严格限制在
  开发期验收工具（`cross_user.py` / `scripts/g0_cross_user.py` / 其测试与文档）。

### 10.1 缺陷与修复对照

| # | 审查项 | 缺陷 | 修复 |
| --- | --- | --- | --- |
| 1 | C / P0 | `evaluate` 从不读取本账户结果的 `checks`/`sid`/`sandbox_id`/`role`；`result_sha256` 写入但从不校验 → 本账户实测 FAIL 时仍可 `VERIFIED` | 新增 `_own_payload_checks`：重算摘要、校验 stage/sandbox_id/sid/role/elevated/provenance、必需项覆盖、无 FAIL、除跨用户项外无 NOT-RUN |
| 2 | 追加-3 / P0 | 单账户 `as-user` 全 PASS 即可 `verified`、退出码 0 | `run_as_user` 结论恒有上限：`_cap_single_session_verdict` 把 `VERIFIED` 降为 `UNVERIFIED`，只有 `evaluate` 可能 `VERIFIED` |
| 3 | D / 追加-1 / P0 | `_peer_private_dirs` 用 `iterdir()` 枚举 `users` 根，但 ACL 只有 `Users:(WD,AD,X)`（无 ListDirectory）→ 真实双账户恒 NOT_RUN | 删除枚举函数，改用**已知对端 SID** 直访 `users/<peer_sid>`（`manifest.creator_sid` / 对端结果 `sid`）；`lstat` 失败区分 `absent`/`denied`/`undetermined` |
| 4 | 追加-2 / P1 | 任何失败都算「拒绝」：`FileNotFoundError` 被计为 PASS；`winerror` 在 py3.12 上常为 `None` | 新增 `AccessAttempt` + `_winerror_of`（winerror 缺失时按 errno 回退）；**只有 `ERROR_ACCESS_DENIED(5)` 算拒绝**，缺文件/路径错误 → NOT_RUN（跨用户）或 FAIL（共享区布局错误），其它 → NOT_RUN |
| 5 | 追加-4 / P1 | 对端结果可手改；`peer_checks_all_pass` 接受 1 条伪造 pass；无来源标注 | 严格 `_load_result`（缺 `result_sha256`/sid/sandbox_id/role 即不可用）；新增 `peer_result_integrity`、`peer_result_covers_required_checks`（16 项）、`peer_cross_user_checks_present`；对端结果一律标注 `operator-transcribed` 并在 notes 披露信任边界；提供了文件但解析失败 → FAIL（不再是 UNVERIFIED） |
| 6 | 追加-5 / P1 | 沙箱由普通用户 A 拥有，owner 保留 `WRITE_DAC` → 与 Per-Machine 安装模型不等价 | 明确区分 `ownership_model`（`standard-user-owned` / `admin-owned`）；新增 `prepare --admin-owned`（**默认关闭、需提权、需用户授权**，用 `/setowner` + `/grant:r`，**不用 `/T`**）模拟 Per-Machine；默认模式在 prepare/as-user 报告中固定输出 `capability-boundary` 说明 |
| 7 | 追加-6 / P1 | `CheckTokenMembership` 只看过滤令牌 → 管理员账户（未提权）被判为标准用户 | 新增 `IdentityInfo`：令牌级 + `TokenLinkedToken(19)` 账号级；取不到链接令牌 → fail closed；`identity_is_standard_user` detail 记录两者与探针方式 |
| 8 | E.1 / P2 | 「不泄漏他人日志」测试是空转（走 NOT_RUN，读取从未发生） | 改为直接驱动 `_peer_access_checks`：目录可读时**真实读取成功** → 断言 FAIL，且 detail 不含密钥串 |
| 9 | E.2 / P2 | `prepare` 在 ACL 收紧**之前**写 `stage=prepared` | 改为 `preparing` → ACL 成功 → `_finalize_stage("prepared")`；失败路径恢复所有者控制后回收目录。新增 `_finalize_stage`：只对 **marker 单文件**恢复所有者/系统/管理员权限（不放宽任何共享业务路径），否则 ACL 收紧后连所有者都写不了 marker |
| 10 | E.3 / P3 | 库层 `prepare_sandbox` 不校验标准用户（只在 CLI） | 校验移入库函数；CLI 仅做提前拒绝与提示 |
| 11 | P3 | marker 缺 `st_nlink == 1` 检查 | `_read_marker` 增加硬链接检查 |

附带加固（同源）：

- 管理员账户演练必须显式 `--allow-admin-account`；沙箱写入
  `non_evidential_reason`，prepare/as-user/evaluate 均输出
  `sandbox_evidence_eligible = NOT-RUN`，**整条链路永不 VERIFIED**；
- `as-user --export <项目内绝对路径>`：生成与原件逐字节相同的副本供对方 evaluate；
  拒绝相对路径、项目外路径与沙箱内路径（不写 C 盘、不越权写共享区）。

### 10.2 判定语义（当前实现）

| 场景 | 结论 |
| --- | --- |
| 单账户 `as-user` 全 PASS | `UNVERIFIED`（上限，绝不会 `VERIFIED`） |
| 本账户是管理员账号（含未提权） | `as-user` → `FAILED`；`prepare` → 拒绝（退出码 3） |
| 缺对端结果（未提供文件） | `UNVERIFIED` |
| 提供对端文件但结构残缺/摘要不符 | `FAILED`（坏输入，不退回 UNVERIFIED） |
| 对端结果只含 1 条 pass / 缺跨用户项 | `FAILED` |
| 对端目录不存在 | 跨用户项 `NOT_RUN` → `UNVERIFIED` |
| 对端目录存在但日志文件缺失 | `NOT_RUN`（不是权限证据） |
| A 真实读取/写入 B 的私有目录成功 | `FAILED`（隔离失效） |
| 两侧证据齐全 + A 侧真实 AccessDenied | `VERIFIED`（但仍不自行签 G0 PASS） |

### 10.3 本机实测（2026-10-22，当前用户 `asus`，账号属于 Administrators）

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `identity_info()` | `elevated=False token_admin=False account_admin=True probe=linked-token` → `is_standard_user=False` |
| 2 | `python scripts/g0_cross_user.py prepare` | **拒绝**，`[refuse] ... --allow-admin-account ...`，退出码 **3** |
| 3 | `... prepare --allow-admin-account` | 3 PASS + 1 NOT-RUN（`sandbox_evidence_eligible`），`verdict=unverified`，退出码 2 |
| 4 | `... as-user --role A` | 15 PASS / 1 FAIL（`identity_is_standard_user`）/ 3 NOT-RUN，`verdict=failed`，退出码 1 |
| 5 | `... evaluate` | `own_result_integrity` PASS、`own_result_no_failed_checks` FAIL、`peer_result_present` NOT-RUN → `verdict=failed` |
| 6 | `... cleanup` | `removed=true`、`restored_acl_entries=8`，无残留 |
| 7 | `pytest tests/test_g0_cross_user.py -q` | **76 passed** |
| 8 | `pytest -q`（全量） | **167 passed** |
| 9 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（deps/ruff/mypy/gate-self-test 8/pytest 159/acl-probe 12/mcp-sdk/cli） |

**用例数演进**：第五轮 91 → 本轮 **167**（G0 工具测试 42 → 76）。

### 10.4 本轮受影响文件

| 文件 | 说明 |
| --- | --- |
| `src/halcon_mcp/security/cross_user.py` | 身份（账号级）、`AccessAttempt`、非枚举跨用户探测、prepare 阶段顺序与 `admin_owned`、evaluate 双侧校验、provenance |
| `scripts/g0_cross_user.py` | `prepare --admin-owned` / `--allow-admin-account`、`as-user --export` |
| `tests/test_g0_cross_user.py` | 42 → 76 项；新增假绿/伪造/坏输入/身份/枚举禁止/非证据沙箱等回归 |
| `docs/g0-cross-user-verification.md` | 能力边界（§1.2）、身份判定（§1.1）、非枚举说明、准确转写步骤与信任边界披露 |
| `docs/m0-remediation.md` | 本节（§10），保留 §1–§9 |
| `docs/m0-report.md` | §10 增量状态，保留 §1–§9 |

未改动：`src/halcon_mcp/security/probe.py`（ACL 模型与探针安全逻辑不变）、
`pyproject.toml`、`uv.lock`、`scripts/check.sh`、`scripts/env.sh`。

未创建账户、未使用 `runas`、未提权、未修改任何真实系统 ACL、未触碰
`F:\Halcon24\...`、C 盘目录或项目外路径、未启用后台任务、未做远端推送。
**G0 双账户跨用户仍为 UNVERIFIED**，本轮不自评 M0 通过，不进入 M1。

---

## 11. 第九轮整改（2026-10-22）：单账户假绿与重解析点写穿（审查第八轮）

- 基线：`4843183`（第七轮）。触发来源：`tmp/m0-g0-cross-user-review-round8.md`
  （独立复验，`outcome=failed`），阻断项为 **P1 新-1**（junction 写穿）与
  **P0 新-2**（单账户伪造 `VERIFIED`）。上一轮 11 项缺陷在第八轮被确认全部修复。
- 定性：仍是**验证工具自身**的判定缺陷，不涉及产品代码；范围限于
  `cross_user.py` / `tests/test_g0_cross_user.py` / 相关文档。

### 11.1 缺陷与修复对照

| # | 审查项 | 缺陷 | 修复 |
| --- | --- | --- | --- |
| 1 | 新-1 / P1 | `_peer_access_checks` 只在 `state == "absent"` 时跳过；`undetermined`（含已识别的 junction）仍执行读/写，实测写穿到 junction 目标 | `_PEER_BLOCKED_STATES` 覆盖全部非 `present` 状态，**一律零 I/O**；写探针改 `PROBE_WRITE_PREFIX` + `uuid4` + `O_EXCL`（`_try_create_exclusive`），绝不打开既有文件；`logs/` 与日志文件本身先做重解析点检查；探测前后复核状态，期间变化判 `toctou:*` FAIL |
| 2 | 新-2 根因-1 / P0 | 第七轮改用直访后，丢失了第六轮的「目录所有者 == 目录名 SID」校验 | `_peer_dir_state(peer_dir, peer_sid)` 增加 `probe.file_owner_sid` 校验 → `owner-mismatch`；再加 `lookup_account_sid`（`LookupAccountSidW` + `SidTypeUser`）→ `not-a-real-account`。两者都是 **FAIL 且零 I/O** |
| 3 | 新-2 根因-2 / P0 | `evaluate` 不重新校验本会话身份；`sandbox_evidence_eligible` 只读 manifest 字段，而该字段无保护 | 新增 `evaluate_identity_is_standard_user`（每次实时 `identity_info()`）；`sandbox_evidence_eligible` 改为「实时身份 + 实时所有者组成员 + digest 自洽」联合判定；新增 `_local_administrators()`（`NetLocalGroupGetMembers`）与 `sandbox_creator_not_administrator` |
| 4 | 新-2 建议-3 / P0 | manifest 无摘要，所有者可改写 `non_evidential_reason` 而不被发现 | `_build_manifest` 写入 `manifest_sha256`（`_manifest_digest`，排除自身）；`_load_manifest` 返回 `(data, digest_ok)`；新增 `manifest_integrity` 与 `manifest_creator_matches_owner`。**文档明确：摘要只是自洽性，不是认证** |
| 5 | 新-2 建议-4 / P0 | `prepare` 可写任意 SID 名目录；私有目录无「名字 == 当前 SID」校验 | `_create_private_dir`：在写结果前绑死「名字 == 实际所有者 == 当前会话 SID」，并在改 ACL 前先核验所有者；`users/<SID>` 增加 `Users:(RC)`（只读安全描述符）让对端能核实所有者 |
| 6 | 新-2 建议-5 / P1 | 对端 SID 无真实性校验 | `_peer_payload_checks` 新增 `peer_sid_is_real_account` |
| 7 | 补充 / P1 | 会话持有 `SeRestore`/`SeTakeOwnership`/`SeBackup`/`SeSecurity` 时可伪造所有者或绕过 DACL，但仍被当标准用户 | `IdentityInfo.bypass_privileges` + `_risky_privileges()`（读 `TokenPrivileges`）；非空即 `is_standard_user=False` |

> **信任边界（明确写进代码与文档）**：`result_sha256` / `manifest_sha256`
> 都不能抵抗「拥有写权限的人」——沙箱所有者保留 `WRITE_DAC`，可以改内容再重算。
> 因此本工具的所有判定都**不依赖**可被所有者改写的字段。

### 11.2 本机实测（2026-10-22，单账户）

| # | 场景 | 结果 |
| --- | --- | --- |
| 1 | 自建 `users/<虚构 SID>` + deny ACE + 伪造 16+2 项 peer JSON | `evaluate → FAILED`，`peer_sid_is_real_account` FAIL、两条 `cross_user_private_*` FAIL，退出码 1 |
| 2 | 对端目录 = junction（目标含 `victim.txt` 哨兵） | 状态 `undetermined`；目标文件列表前后一致、内容未变；零 I/O |
| 3 | 所有者清空 `non_evidential_reason` 并重算摘要 | `manifest_integrity` PASS；`sandbox_evidence_eligible` 仍 **NOT-RUN**；非 VERIFIED |
| 4 | 假装标准用户（替换 `identity_info`）跑完整链路 + 伪造 peer | **FAILED** |
| 5 | `icacls /setowner *S-1-5-32-545`（未提权） | **1307** 拒绝 |
| 6 | `LookupAccountSidW` 虚构 SID / `BUILTIN\Users` | 1332 失败 / `SID_NAME_USE=4`（非用户） |
| 7 | `pytest tests/test_g0_cross_user.py -q` | **89 passed**（76 → 89） |
| 8 | `pytest -q`（全量） | **180 passed** |
| 9 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（deps / ruff / mypy / gate-self-test 8 / pytest 172 / acl-probe 12 / mcp-sdk / cli） |

### 11.3 新增回归（13 项）

`test_peer_access_never_touches_junction_target`、
`test_peer_dir_state_rejects_fake_sid_directory`、
`test_peer_dir_state_uses_os_owner_not_directory_name`、
`test_peer_dir_state_rejects_unresolvable_sid`、
`test_run_as_user_refuses_private_dir_named_for_another_sid`、
`test_probe_write_uses_random_exclusive_name`、
`test_peer_read_refuses_reparse_log_file`、
`test_manifest_digest_detects_owner_rewrite`、
`test_evaluate_identity_uses_live_probe_not_manifest`、
`test_evaluate_never_verified_for_single_account_forgery`、
`test_single_standard_user_session_cannot_forge_verified`、
`test_identity_info_fails_closed_with_bypass_privileges`、
`test_uac_admin_account_cannot_prepare_evidence_sandbox`。

另有两项既有用例因判定收紧而调整（用 test-double 驱动原分支）：
`test_as_user_detail_never_leaks_peer_content`、
`test_peer_access_missing_log_is_not_permission_evidence`。

### 11.4 受影响文件

| 文件 | 说明 |
| --- | --- |
| `src/halcon_mcp/security/cross_user.py` | 对端目录身份核验、零 I/O 门禁、独占写探针、manifest 摘要、实时身份/所有者检查、绕过特权检测、私有目录身份绑定 |
| `tests/test_g0_cross_user.py` | 76 → 89 项；新增第八轮两条漏洞的专项回归 |
| `docs/g0-cross-user-verification.md` | 新增 §9（整改与实测）、检查项与安全约束表更新 |
| `docs/m0-remediation.md` | 本节（§11），保留 §1–§10 |
| `docs/m0-report.md` | §11 增量状态，保留 §1–§10 |

未改动：`probe.py`（ACL 模型与探针安全逻辑）、`scripts/g0_cross_user.py`、
`pyproject.toml`、`uv.lock`、`scripts/check.sh`、`scripts/env.sh`。

**G0 仍为 UNVERIFIED**（无真实第二标准账户）；本轮未创建账户、未用 `runas`、
未提权、未改系统 ACL、未触碰项目外目录、未推送远端。不进入 M1。

---

## 12. 第十轮整改（2026-10-22）：让 G0 工具对真实标准用户可达

- 基线：`fce7995`（第九轮）。触发来源：`tmp/m0-g0-cross-user-review-round9.md`
  （独立复验，`outcome=failed`）。
- 关键定性：第九轮的两项阻断（第八轮 P0 新-2 单账户伪造、P1 新-1 junction 写穿）
  已被确认修复，但本轮暴露的是**验证工具不可达**问题——按旧判据真实标准用户恒被
  判成非标准用户，G0 永远不可能 `VERIFIED`。这不是产品代码缺陷，范围仍限于
  开发期验收工具。

### 12.1 缺陷与修复对照

| # | 审查项 | 缺陷 | 修复 |
| --- | --- | --- | --- |
| 1 | 新-3 / **P0** | `_account_in_administrators()` 只用 `TokenLinkedToken`；真实标准用户令牌不是 UAC 拆分令牌 → 取不到链接令牌 → `None` → `is_standard_user=False` → `prepare` 拒绝（rc=3）、`as-user` FAIL、`evaluate` NOT-RUN。**两个真实标准账户也不会有 VERIFIED。** | 改为三个独立 OS 事实：`TokenElevationType`（`_elevation_type`）+ 令牌 `TokenGroups` 中 Administrators 形态（`_admin_group_in_token`）+ 本机组直接成员（`_local_administrators`）与含间接组的用户→组反查（`_local_groups_of_current_user`，`NetUserGetLocalGroups(LG_INCLUDE_INDIRECT)`）。明确区分 `standard-user` / `uac-filtered-admin` / `elevated-admin` / `admin-account` / `unknown`；`unknown` 与两事实冲突一律 fail closed。`IdentityInfo.detail()` 输出 `elevation_type`/`admin_membership`/`class`/`sid` 供人工复核 |
| 2 | 新-4 / **P1** | `--admin-owned` 根属 Administrators，`evaluate` 需提权代表所有者 → 提权会话恒非标准用户 → 该路径永不可能 VERIFIED，且文档曾称其「与 Per-Machine 同构」 | 明确降级并**硬性**阻断误报：`prepare` 写入 `non_evidential_reason="admin-owned-sandbox: per-machine ACL drill only …"`；`evaluate` 见根所有者是 Administrators 时追加 `admin_owned_not_g0_evidence = NOT-RUN`；CLI `--admin-owned` 帮助与提示写明「仅 ACL 形态演练、结论恒 UNVERIFIED、G0 证据必须来自两个真实标准用户」 |
| 3 | 新-5 / P2 | 写探针会真的建文件（随机名 + `O_EXCL`），TOCTOU 窗口内仍可写到 junction 目标 | 读写探针都改为 `CreateFileW` **访问权检查**（`FILE_READ_DATA` / `FILE_ADD_FILE`），带 `FILE_FLAG_OPEN_REPARSE_POINT` 且用 `FileAttributeTagInfo` 复核 `ReparseTag`；**整条跨用户路径不再有任何写盘操作**，也不读内容。`_peer_write_check` 不再产生 `g0-probe-*` 残留 |
| 4 | 新-6 / P3 | `as-user` 的 `capability-boundary` 披露读 `manifest.ownership_model`，所有者改写该字段即可静默掉披露 | 披露改由 `probe.file_owner_sid(root)` 实时判断；字段与实时所有者不一致时额外输出 `manifest-ownership-model` note，判定始终以实时所有者为准 |
| 5 | 新-7 / P3 | `manifest.files` 为空时 `manifest_matches_files` 报「0 files unchanged = PASS」（空真） | `_manifest_check` 先要求 `REQUIRED_SHARED_FILES` 三个条目全部在册，缺一即 FAIL 并列出缺项 |

### 12.2 行为不变量（本轮新增/维持）

| 不变量 | 证据 |
| --- | --- |
| 真实标准用户必须被识别为 `standard-user` | `test_standard_user_token_without_linked_token_is_accepted`（按 OS 形状驱动真实 `identity_info()`，并端到端 `prepare` 得到 `sandbox_evidence_eligible=PASS`） |
| UAC 未提权管理员不能冒充标准用户 | `test_uac_filtered_admin_is_not_standard_even_without_linked_token`、`test_uac_admin_account_cannot_prepare_evidence_sandbox` |
| 未知/冲突 → fail closed | `test_unknown_group_query_is_fail_closed`、`test_membership_conflict_is_fail_closed`、身份矩阵参数化用例 |
| 经间接组进入 Administrators 也识别 | `test_indirect_admin_group_membership_is_detected` |
| 跨用户探针零写盘 | `test_probe_write_never_creates_files`（插桩 `_try_create_exclusive`，断言从未被调用） |
| 访问检查 = 真实 DACL 判定 | `test_access_check_reports_real_access_denied`（deny ACE → `winerror=5`，且日志内容未被读取/回显） |
| `FILE_FLAG_OPEN_REPARSE_POINT` 不跟随 | `test_access_check_refuses_reparse_point_without_following`（junction 目标文件列表与哨兵不变） |
| admin-owned 恒非 G0 证据 | `test_admin_owned_sandbox_is_hardcoded_non_evidence` |
| manifest 空真已消除 | `test_manifest_files_empty_is_not_vacuous_pass` |
| 披露不依赖 manifest 字段 | `test_capability_boundary_uses_live_owner_not_manifest` |

### 12.3 本机实测（2026-10-22，`asus`，`class=uac-filtered-admin`）

| # | 场景 | 结果 |
| --- | --- | --- |
| 1 | `identity_info()` 真实探测 | `elevation_type=3 admin_membership=deny-only class=uac-filtered-admin` → `is_standard_user=False` |
| 2 | `_local_groups_of_current_user()` | `['S-1-5-32-544']`（间接组反查可用） |
| 3 | 标准用户形状（monkeypatch OS 查询） | `class=standard-user`、`is_standard_user=True`；`prepare` 成功、`sandbox_evidence_eligible=PASS`、`non_evidential_reason=""` |
| 4 | 标准用户形状下 `as-user --role A` | `verdict=unverified`（单会话上限），`identity_is_standard_user=PASS` |
| 5 | 伪造「真实存在的另一账户 SID」目录 + 伪造 16+2 项 JSON | `owner-mismatch` → 两条跨用户项 FAIL、`verdict=failed`；目录内无任何 `g0-probe-*` |
| 6 | 自建目录 + 对自己 deny ACE | `CreateFileW(err=5)` → `denied=True` → 两条检查 PASS |
| 7 | 对端目录 = junction | 状态 `undetermined` → 零 I/O；`_access_check` 单独调用亦返回「拒绝采信: 目标是重解析点」，目标不变 |
| 8 | `pytest tests/test_g0_cross_user.py -q` | **106 passed**（89 → 106） |
| 9 | `pytest -q`（全量） | **197 passed** |
| 10 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（deps / ruff / mypy / gate-self-test 8 / pytest 189 / acl-probe 12 / mcp-sdk / cli） |
| 11 | `python scripts/g0_cross_user.py prepare` | **拒绝**，退出码 **3**，提示含 `class=uac-filtered-admin` |

### 12.4 受影响文件

| 文件 | 说明 |
| --- | --- |
| `src/halcon_mcp/security/cross_user.py` | 身份判定重写（三事实 + 间接组）、admin-owned 硬性降级、零写盘访问检查、manifest 空真防护、披露改用实时所有者 |
| `scripts/g0_cross_user.py` | `prepare` 拒绝/提示文案与 `--admin-owned` 帮助改为按 `class` 说明并写明「永非 G0 证据」 |
| `tests/test_g0_cross_user.py` | 89 → 106 项；新增身份矩阵、标准用户可达性、零写盘、重解析点、admin-owned、manifest 空真等回归 |
| `docs/g0-cross-user-verification.md` | §1.1 身份判定重写、§5/§6 表格更新、新增 §10（本轮整改与实测） |
| `docs/m0-remediation.md` | 本节（§12），保留 §1–§11 |
| `docs/m0-report.md` | §12 增量状态，保留 §1–§11 |

未改动：`probe.py`（ACL 模型与探针安全逻辑）、`pyproject.toml`、`uv.lock`、
`scripts/check.sh`、`scripts/env.sh`。

本轮未创建账户、未用 `runas`、未提权、未改真实系统 ACL、未触碰
`F:\Halcon24\...`、C 盘或项目外路径、未启用后台任务、未推送远端。
**真实双标准用户测试仍未运行 → G0 = UNVERIFIED，M0 未放行，M1 不得启动。**

---

## 13. 第十一轮加固（2026-10-22）：本地化 / 域账户 / 属性自洽性

- 基线：`46515f7`（第十轮）。触发来源：`tmp/m0-g0-cross-user-review-round10.md`
  （独立复验，`outcome=succeeded`，**PASS、无阻断**）。
- 范围：只处理该报告 §2 的 4 项非阻断建议（2×P2 可达性、2×P3 硬化），
  不新增功能、不改判定口径。

### 13.1 缺陷与修复对照

| # | 审查项 | 风险 | 修复 |
| --- | --- | --- | --- |
| 1 | 新-10-B / **P2** | `NetLocalGroupGetMembers` 硬编码英文 `"Administrators"`；德/法/中文本地化系统上该名不存在 → 组枚举失败 → `admin_membership=unknown` → 标准用户永久 fail closed（不会假绿，但工具不可达） | 先 `LookupAccountSidW(S-1-5-32-544)` 取**本机本地化组名**再查询；要求 `SID_NAME_USE ∈ {SidTypeAlias(4), SidTypeWellKnownGroup(5)}`；解析/查询失败返回 `None`（不可判定），**绝不回退英文名**。组名与查询拆为 `_account_name_for_sid` / `_net_local_group_members` 两个可注入函数 |
| 2 | 新-10-C / **P2** | `_local_groups_of_current_user` 优先用 `USERNAME` 环境变量，且假定本机 SAM 用户名；域登录标准用户会得到 2221 → `None` → 永久 fail closed | 账户名改由**令牌 SID** 解析（`TokenUser` → `LookupAccountSidW`，见 `_current_user_account_name`）；`DOMAIN\user` 失败时才回退裸名，**且必须先证明裸名解析回同一 SID**；任一环节失败返回 `None` → `class=unknown` → 显式 UNVERIFIED |
| 3 | 新-10-A / **P3** | `is_standard_user` 只看 `admin_membership`/`elevation_type`，不校验 `elevated`/`token_in_administrators`；构造矛盾输入会返回 True（真实 API 下不可达） | 属性自身 fail closed：`bypass_privileges` / `elevated` / `token_in_administrators` / `account_in_administrators is True` 任一成立即 False |
| 4 | 新-10-D / **P3** | `_access_check` 在 `GetFileInformationByHandleEx` 失败时落到 `ok=True`，被下游映射为「隔离失效 FAIL」，语义应为「不可判定」 | 抽出纯函数 `_tag_query_verdict(ok, attributes, tag)`：查询失败 → `AccessAttempt(False, None, "不可判定: …")` → `undetermined` → `NOT_RUN`；仍保证**只有 winerror==5 才是拒绝 PASS** |

### 13.2 新增回归（23 项，129 − 106）

| 类别 | 用例 |
| --- | --- |
| 属性自洽（P3-A） | `test_identity_property_fails_closed_on_contradictory_input`（4 组矛盾输入）、`test_identity_property_accepts_only_fully_consistent_standard_shape` |
| 本地化组名（P2-A） | `test_local_administrators_uses_localized_group_name_from_sid`、`test_local_administrators_never_falls_back_to_english_name`、`test_local_administrators_returns_none_when_group_name_unresolvable`、`test_local_administrators_rejects_non_alias_sid_name_use` |
| 环境变量污染（P2-B） | `test_current_user_account_name_ignores_poisoned_username_env`、`test_local_groups_ignores_poisoned_username_env`、`test_identity_info_cannot_be_downgraded_by_username_env`（4 种污染取值） |
| 域账户 / 间接组 | `test_local_groups_is_none_when_token_identity_unresolvable`、`test_local_groups_none_when_group_name_has_no_sid`、`test_local_groups_none_when_group_query_fails`、`test_local_groups_bare_name_fallback_requires_same_sid`、`test_local_groups_uses_administrators_sid_from_localized_name`、`test_domain_user_with_unreachable_groups_is_fail_closed` |
| 标签查询语义（P3-B） | `test_access_check_reports_undetermined_when_tag_query_fails`、`test_tag_query_verdict_semantics`（4 组参数） |

既有跨账户防伪 / junction / zero-write 回归**全部保留并通过**
（伪造 SID 目录、真实 SID 目录命名攻击、junction 零 I/O、随机名不写盘、
deny ACE 真实拒绝、TOCTOU 复核、manifest 空真、admin-owned 硬性非证据）。

### 13.3 本机实测（2026-10-22，`asus`，中文系统、非域）

| # | 场景 | 结果 |
| --- | --- | --- |
| 1 | `NetLocalGroupGetMembers("Administrators")` / `("管理员")` | `rc=0` / `rc=2220` → 证明硬编码英文名在本地化系统上不可靠 |
| 2 | `_local_administrators()`（修复后真实路径） | 2 名成员（`…-500`、`…-1001`），组名来自 SID 解析 |
| 3 | `_current_user_account_name()` | `LAPTOP-OSP6QTKR\asus`（令牌 SID） |
| 4 | `USERNAME` 设为 `no-such-user-xyz` / `DefaultAccount` / `Guest` / 空 | `admin_membership` 与 `is_standard_user` 全部不变 |
| 5 | `identity_info()` | `class=uac-filtered-admin`、`is_standard_user=False` |
| 6 | `pytest tests/test_g0_cross_user.py -q` | **129 passed**（106 → 129） |
| 7 | `pytest -q`（全量） | **220 passed** |
| 8 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（deps / ruff / mypy / gate-self-test 8 / pytest 212 / acl-probe 12 / mcp-sdk / cli） |

### 13.4 受影响文件

| 文件 | 说明 |
| --- | --- |
| `src/halcon_mcp/security/cross_user.py` | 本地化组名解析、令牌 SID 账户名、裸名回退 SID 校验、`is_standard_user` 自洽性、`_tag_query_verdict` |
| `tests/test_g0_cross_user.py` | 106 → 129 项；新增本地化/域账户/环境变量污染/属性自洽/标签查询回归 |
| `docs/g0-cross-user-verification.md` | §1.1 判定来源、§5/§6 表格、新增 §11 |
| `docs/m0-remediation.md` | 本节（§13），保留 §1–§12 |
| `docs/m0-report.md` | §13 增量状态，保留 §1–§12 |

未改动：`probe.py`、`scripts/g0_cross_user.py`、`pyproject.toml`、`uv.lock`、
`scripts/check.sh`、`scripts/env.sh`。

本轮未创建账户、未用 `runas`、未提权、未改真实系统 ACL、未触碰
`F:\Halcon24\...`、C 盘或项目外路径、未启用后台任务、未推送远端。
**真实双标准用户测试仍未运行 → G0 = UNVERIFIED，M0 未放行，M1 不得启动。**
