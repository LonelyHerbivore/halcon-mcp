# M0 第一轮验收退回整改报告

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

### 1.4 P0 回归测试（`tests/test_probe_path_safety.py`，18 项，全部无破坏性）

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
