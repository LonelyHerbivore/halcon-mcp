# M0 — 工程底座与高风险技术验证报告

> **历史文档（2026-10-23 标注）**：其中 ACL/跨账户/G0 相关内容**已永久作废**，对应代码、测试与 `docs/g0-cross-user-verification.md` 已删除。保留本文仅为记录当时结论，不得据此重新引入多用户门禁；当前安全范围见 [decisions.md](decisions.md) 与 [acceptance.md](acceptance.md)。

> **状态更新（2026-10-21，第二轮整改后）**：独立验收 `task_9e387667c572` 对本报告对应的第一轮实现给出 **FAIL**（P0：`run_probe` 会对调用者路径递归 `icacls /T` + `rmtree`；P1：`bootstrap.sh` 未应用 `uv.lock`）。缺陷已修复，详见 [m0-remediation.md](m0-remediation.md)。
> 本文件保留第一轮的原始结论、FAIL 证据与历史记录，**不做涂改**；仅在下文补充「整改后变化」标注。
> 当前结论：P0/P1 已修复并通过回归；G0 的**双账户跨用户**部分**仍为未验证阻塞项**，判定不变。

- 执行日期：2026-10-21（第一轮）
- 执行身份：普通用户 `LAPTOP-OSP6QTKR\asus`（SID `S-1-5-21-2622453969-3100184439-853847845-1001`），**未提权**（Medium 完整性级别）
- 工作根目录：`D:\Halcon MCP`（唯一可写目录）
- 主机：Windows 11 Pro 10.0.22631 / NTFS，Python 3.12.10，SQLite 3.49.1
- 结论摘要：G0 的**单账户**部分全部通过；**双账户跨用户**部分**未验证**，按门禁要求标记为阻塞项，不宣称多用户安全已通过。

---

## 1. 完成内容

### 1.1 Git 与工程结构

| 改动路径 | 说明 |
| --- | --- |
| `.git/` | 本地仓库初始化（`main` 分支），未配置远端、未推送 |
| `.gitignore` | 排除 `.venv/`、`.cache/`、`tmp/`、`logs/`、`build/`、`dist/`、`*.db*`、`*.hdev`、`*.hdvp`、`*.pdf`、`probe/` 等 |
| `pyproject.toml` | hatchling 构建；`mcp==2.3.0` 精确锁定；dev 组 pytest / pytest-timeout / ruff / mypy 精确锁定 |
| `uv.lock` | 43 个包的完整锁定（含 sha256），可复现安装 |
| `src/halcon_mcp/` | 模块空骨架：`cli/`、`discovery/`、`knowledge/`、`readers/`、`server/`、`security/` |
| `src/halcon_mcp/cli/main.py` | 可执行 CLI 骨架：`init`/`doctor`/`serve`/`index update`；未实现时向 **stderr** 报错并返回 2，stdout 保持空 |
| `src/halcon_mcp/security/acl.py` | Win32 API 封装：`current_user_sid()`、`effective_rights()`（`GetEffectiveRightsFromAclW`） |
| `src/halcon_mcp/security/probe.py` | 可重复的 ACL/只读/SQLite 探针，输出 JSON 报告 |
| `scripts/env.sh` | 将 `TEMP`/`TMP`/`TMPDIR`/`PIP_CACHE_DIR`/`UV_CACHE_DIR`/`PYTHONPYCACHEPREFIX`/`PYINSTALLER_CONFIG_DIR` 全部指向项目内 |
| `scripts/bootstrap.sh` | 项目内 `.venv` 创建 + 依赖安装 |
| `scripts/check.sh` | 工程自检入口（ruff + mypy + pytest + ACL 探针 + MCP SDK 探针 + CLI） |
| `scripts/probe_mcp_sdk.py` | MCP Python SDK stdio 服务器/客户端往返探针 |
| `scripts/probe_frozen_server.py` | PyInstaller 冻结产物的 MCP stdio 往返探针 |
| `packaging/entry_halcon_mcp.py` | 冻结入口（产品 CLI） |
| `packaging/entry_probe_server.py` | 冻结入口（M0 探针专用，不属产品） |
| `tests/` | 30 项回归测试，6 个文件（新增 `test_env_isolation.py`、`test_sqlite_readonly_acl.py`）<br>整改后：58 项 / 9 个文件（新增 `test_probe_path_safety.py`、`test_lock_sync.py`） |
| `docs/m0-report.md` | 本报告 |

Git 提交：`23ce285 M0: 工程底座、依赖锁定、模块骨架与技术可行性探针`（另有一次补充 `tests/test_sqlite_readonly_acl.py` 的提交）。

### 1.2 目录规划落地情况

已创建且**被 .gitignore 排除**：`.venv/`、`.cache/`、`tmp/`、`logs/`、`build/`、`dist/`。
`packaging/`、`scripts/`、`tests/`、`src/` 为受版本控制的源码目录。
未创建 `data/`、`users/`、`index/`（属于安装产物，不应出现在开发仓库）。

---

## 2. 可复现命令与结果

### 2.1 一次性初始化

```bash
cd "D:/Halcon MCP"
bash scripts/bootstrap.sh      # 第一轮：uv venv .venv --python 3.12 && uv pip install -e ".[dev]"
                               # 整改后：uv sync --locked --extra dev --python 3.12
```

实际结果：创建 `.venv`（Python 3.12.10），安装成功；`uv lock` 解析 43 个包。

### 2.2 工程自检（推荐的一键入口）

```bash
bash scripts/check.sh
```

实际输出（2026-10-21 17:33 本机，第一轮历史记录）：

```text
=== ruff ===     All checks passed!                                   [PASS]
=== mypy ===     Success: no issues found in 10 source files          [PASS]
=== pytest ===   30 passed in 1.58s                                   [PASS]
=== acl-probe === 12 项检查全部 PASS                                   [PASS]
=== mcp-sdk ===  MCP_SDK_STDIO_PROBE: PASS                            [PASS]
=== cli ===      halcon-mcp 0.1.0                                     [PASS]
ALL CHECKS PASSED
```

整改后同一入口（2026-10-21 18:48 本机）：`pytest 58 passed`，其余各项仍全
PASS，`ALL CHECKS PASSED`；`acl-probe` 改为无参数调用（自建唯一目录并自动清理）。

> **第二轮补丁（2026-10-21）**：第二轮独立复验发现 `check.sh` 在缺 uv 的环境下
> 会因 8 项测试 skip 而误报 `ALL CHECKS PASSED`（P2，阻断）。现已加入前置依赖门禁
> `scripts/check_deps.sh`（缺 uv 必定非 0）与 pytest 严格 skip 模式
> （关键模块 skip→FAIL）。同日实测：`deps / ruff / mypy / gate-self-test(8) /
> pytest(58) / acl-probe / mcp-sdk / cli` 全 PASS，`ALL CHECKS PASSED`；
> 关闭 uv 发现后同一入口返回 1 且 `CHECKS FAILED`。详见
> [m0-remediation.md](m0-remediation.md) §7。
>
> **第四轮安全收口（2026-10-21）**：第三轮独立验收另指出 `remove_probe_dir`
> 缺删除白名单、固定 `--basetemp` 导致并发 pytest 互删、`run_probe` 异常路径
> 不清理工作目录、`env.sh` 在缺 `HOME`/`LOCALAPPDATA` 时 `unbound variable`。
> 四项均已修复并配回归。**当前用例数：全量 89 项，门禁内层 81 项**
> （上文的 58 是第二轮补丁时的历史数字，保留不改）。同日实测
> `bash scripts/check.sh` → `ALL CHECKS PASSED`，两个并发 pytest 各 79 passed。
> 详见 [m0-remediation.md](m0-remediation.md) §8。
>
> **第五轮修复（2026-10-22）**：第四轮复验发现测试里仍有固定共享路径
> （`PROJECT_ROOT/tmp/acc4-remove-neg`），并发 `check.sh` 会随机 `CHECKS FAILED`
> （只假红、不漏检）。已改用会话唯一的 `tmp_path`、为 MCP stdio 探针加
> PID+uuid 工作目录，并新增「固定共享写入路径」扫描回归。
> **当前用例数：全量 91 项，门禁内层 83 项**；2 × `check.sh` 连续 3 轮、
> 2 ×/3 × 探针套件连续 5 轮并发全部通过。安全逻辑未改动，
> 详见 [m0-remediation.md](m0-remediation.md) §9。

### 2.3 分项命令

```bash
source scripts/env.sh
.venv/Scripts/ruff.exe check src tests scripts packaging
.venv/Scripts/mypy.exe
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m halcon_mcp.security.probe "D:/Halcon MCP/tmp/acl-probe"   # 第一轮
.venv/Scripts/python.exe -m halcon_mcp.security.probe                                 # 整改后：自建唯一目录并自动清理
.venv/Scripts/python.exe scripts/probe_mcp_sdk.py
```

---

## 3. 技术验证结果

### 3.1 SQLite FTS5 与只读共享索引（**结论：可行，但有硬约束**）

| 项目 | 实测结果 |
| --- | --- |
| SQLite 版本 | 3.49.1（Python 3.12.10 自带） |
| FTS5 | 可用：可 `CREATE VIRTUAL TABLE ... USING fts5(...)`，`MATCH` 命中中英文混合文本 |
| 外部内容表 | `content=''` 写法在本机行为与预期不一致（查询返回 `None`），M2 应使用普通 FTS5 表或 `content='表名'` 并补测试 |
| 只读连接（`mode=ro`） | 在 ACL 收紧为 `Users:(OI)(CI)RX` 的目录内可正常查询 |
| 旁路文件 | `journal_mode=DELETE` 下重复打开 5 次，目录内容无任何新增（无 `-journal`/`-wal`/`-shm`） |
| 写入防护 | 只读连接执行 `INSERT` 抛 `sqlite3.OperationalError` |

**硬约束（新发现，影响 M2/M4 设计）**：
`journal_mode=WAL` 的数据库放在只读 ACL 目录里，行为**不确定**——
曾观察到同一路径下 `mode=ro` 一次可打开、一次报 `unable to open database file`（取决于 `-shm` 是否已存在、关闭时是否完成 checkpoint）。
因此：

1. 共享索引**必须以 `journal_mode=DELETE` 发布**，禁止 WAL；
2. 管理员构建期与只读发布期必须显式设置并校验 `journal_mode`；
3. 索引热切换（M4）不能依赖 WAL 的读者不阻塞语义，需自行实现「新库离线构建 → 校验 → 替换」并由读者重开连接。

（`immutable=1` 可绕过 `-shm`，但要求库文件永不变化，与「管理员可更新索引」冲突，不作为方案。）

### 3.2 MCP Python SDK（**结论：可行，但 2.x API 与旧资料不同**）

| 项目 | 实测结果 |
| --- | --- |
| 包版本 | `mcp==2.3.0`（2.x 系列） |
| 服务器 API | `mcp.server.mcpserver.MCPServer`（**2.x 中 FastMCP 已更名为 MCPServer**，`mcp.server.fastmcp` 导入会抛 `ModuleNotFoundError` 并附迁移提示） |
| 启动方式 | `server.run()`（同步）或 `await server.run_stdio_async()`（异步） |
| 工具注册 | `@server.tool(description=...)`，Python 类型注解自动生成 JSON Schema |
| 客户端 API | `mcp.client.stdio.stdio_client` + `mcp.ClientSession` |
| 字段命名 | 2.x 为 snake_case：`tool.input_schema`、`result.is_error`（旧版为 `inputSchema`/`isError`） |
| 协商协议版本 | `2025-11-25` |

stdio 往返实测（`scripts/probe_mcp_sdk.py`）：

```text
initialize  -> server_name=halcon-mcp-probe, protocol_version=2025-11-25
tools/list  -> ["echo"]，inputSchema 为 {"type":"object","properties":{"text":{"type":"string"}},"required":["text"]}
tools/call  -> ["echo:阈值 threshold"]，is_error=false
MCP_SDK_STDIO_PROBE: PASS
```

Agent 侧 stderr 与 stdout 分离验证：工具内的 `print(..., file=sys.stderr)` 未污染协议流。

### 3.3 Python 打包（**结论：PyInstaller 可行，M5 前仍需体积/杀软评估**）

| 项目 | 实测结果 |
| --- | --- |
| PyInstaller | 6.22.3，`--onedir` 构建成功 |
| 纯 CLI 产物 | 19 MB（`build/pyinstaller/dist/halcon-mcp-probe`），`--version` 正常输出 |
| 含 MCP Server 产物 | 45 MB（`halcon-mcp-serve-probe`） |
| 冻结后 MCP 往返 | **PASS**：`initialize` → `tools/list` → `tools/call` 全部成功，返回 `frozen:frozen` |
| 构建中间物位置 | `--workpath`/`--distpath`/`--specpath` 全部指向 `build/pyinstaller/` |

未验证：`--onefile` 启动延迟、杀软误报、无 Python 环境的清洁机运行、Inno Setup 集成体积。
`--onedir` 45 MB 若加上 Inno Setup 压缩预计可控制在合理范围，但需 M5 实测后定型。

### 3.4 Windows ACL 与单根目录多用户模型（**单账户 PASS，双账户未验证**）

探针在 `tmp/acl-probe/` 下建立与目标布局等价的目录树（`app/ runtime/ config/ data/ users/`），
用 `icacls` 设置真实 DACL，然后用**真实文件读写**验证（不是只看 Python 路径检查）。
（整改后：探针默认在 `tmp/m0-probe/run-<UTC>-<uuid>/` 下建立同样的目录树，结束后自动删除；
`tmp/acl-probe/` 是整改前的旧布局，新探针会拒绝复用。见 [m0-remediation.md](m0-remediation.md)。）

12 项检查全部 PASS：

| 检查 | 预期 | 实测 |
| --- | --- | --- |
| `shared_area_readable` | 普通用户可读程序与配置 | PASS |
| `shared_program_write_denied` | 不能在 `app/` 新建文件 | PASS（PermissionError） |
| `shared_index_write_denied` | 不能在 `data/` 新建索引 | PASS（PermissionError） |
| `shared_executable_modify_denied` | 不能追加篡改已安装 exe | PASS（PermissionError） |
| `private_dir_creation` | 普通用户可在 `users/` 下创建自己的 SID 目录 | PASS |
| `private_dir_writable` | 本人可写自己的私有目录 | PASS |
| `private_dir_not_shared` | Users / Authenticated Users 对私有目录无可写权限 | PASS（mask=0x00000000） |
| `private_dir_owner` | 目录所有者 == 当前用户 SID | PASS |
| `users_effective_rights_on_shared` | Users 组在 `data/` 上可读不可写 | PASS（mask=0x001200A9） |
| `preemption_detection` | 已存在目录所有者不符时拒绝复用 | PASS（检测到 `owned by <other SID>` 并抛 `ProbeError`） |
| `sqlite_fts5_readonly_query` | 只读 FTS5 查询命中且 journal_mode=delete | PASS |
| `sqlite_readonly_no_sidecar_write` | 只读连接不新增旁路文件 | PASS |

**关键设计结论：`users/` 根的 ACL 方案**

```text
users/  NT AUTHORITY\SYSTEM:(OI)(CI)F
        BUILTIN\Administrators:(OI)(CI)F
        BUILTIN\Users:(WD,AD,X)              # 仅作用于 users 根本身，不继承
        CREATOR OWNER:(OI)(CI)(IO)F          # 新建子目录的所有者自动获得完全控制
```

- 初次尝试只给 `Users:(OI)(CI)RX` 是不够的：新建的 SID 子目录会**继承**父目录 DACL，结果是新目录里连创建者自己都没有写权限，`icacls /grant:r` 也因无 `WRITE_DAC` 而失败（实测错误码 5）。
- 正确做法是让 `Users` 的创建权限**不继承**（`WD,AD,X` 无 `(OI)(CI)`），由 **CREATOR OWNER** 的 `(OI)(CI)F` 继承 ACE 保障「首次创建者即所有者」。
- `Users` 在 `users/` 根上不授予 `ListDirectory`（只给 `X` 遍历），减少枚举他人 SID 目录名的可能；但 ACL 安全**不依赖**这一点。
- 应用侧仍必须做所有者校验（`create_private_dir` 在复用已存在目录前比对 owner SID），因为 DACL 无法阻止管理员预置目录。

**未验证阻塞项（G0 未完全通过）**：

1. **第二个 Windows 标准用户**的真实登录测试（跨用户读取/修改对方私有目录、同时读取同一知识库）；
2. 域账户 / 组策略 / 强制配置文件环境下的行为；
3. 非 NTFS（FAT32/exFAT）、SMB 网络共享、压缩/加密目录上的 ACL 语义；
4. 安装根目录落在 `Program Files`、根目录盘、用户可写盘时的差异；
5. 升级/卸载过程中 ACL 的保持，以及 Installer 自身创建 `users/` 时的继承语义（是否与探针一致）。

按 `docs/implementation-plan.md` G0 门禁，**上述第 1 项必须在 M4 用两台真实账户补齐，否则不得宣称多用户安全通过。**

---

## 4. 依赖清单

运行时（`pyproject.toml` → `uv.lock`，共 43 包，全部带 sha256）：

```
mcp==2.3.0          （含 mcp-types 2.3.0、pydantic 2.14.1、anyio、httpx、starlette、uvicorn 等传递依赖）
```

开发依赖：

```
pytest==8.4.2  pytest-timeout==2.4.0  ruff==0.14.5  mypy==1.19.0
构建（未写入 pyproject，M0 验证后决定）：pyinstaller==6.22.3
```

工具链：`uv 0.11.3`、`git 2.48.1.windows.1`、Python 3.12.10（系统解释器，仅用于创建 venv）。

---

## 5. 缓存与临时目录审计（C 盘）

`scripts/env.sh` 导出后，实际落盘位置：

| 类别 | 位置 | 说明 |
| --- | --- | --- |
| uv 缓存 | `.cache/uv`（159 MB） | 项目内 |
| pip 缓存 | `.cache/pip`（0 MB） | 项目内（uv 未使用） |
| Python 字节码 | `.cache/pycache` | 项目内 |
| pytest 临时目录 | `tmp/pytest-of-<user>/` | 项目内（`conftest.py` 强制改写 `TEMP`/`TMP`） |
| PyInstaller 构建 | `build/pyinstaller/{work,dist}` | 项目内 |
| Inno Setup | 未执行 | — |

**发现的越界写入（如实记录，含根因与清理状态）**：

| 项目 | 详情 |
| --- | --- |
| 发生位置 | `C:\Users\asus\AppData\Local\pip\cache\http-v2\` 下 4 个文件（2 个索引头 + 2 个 `.body`），另 `pip\cache\selfcheck\` 1 个文件 |
| 触发命令 | `python -m pip index versions mcp`（仅用于探测 PyPI 最新版本），时间约 17:19 |
| 体积 | 约 63 KB（`38580 + 20432 + 1873 + 1899 + 142` 字节） |
| 根因 | 该命令**未** `source scripts/env.sh`，`PIP_CACHE_DIR` 未指向项目内，pip 回落到默认 `%LOCALAPPDATA%\pip\cache` |
| 清理状态 | **已删除**上述 4 个 http-v2 文件（selfcheck 文件为 pip 版本自检时间戳，非本项目产物，保留未动）；复查显示该路径 0 字节新增 |
| 无法核查的痕迹 | ① NTFS 上已删除文件的原始簇可能残留，无法从用户态确认；② `pip\cache\selfcheck` 的时间戳已被本次访问刷新，无法回滚；③ 系统 Temp 中若有 pip 的中间文件已随进程退出删除，无法确认 |
| 后续约束 | 此后所有 Python / uv / pip / pytest / PyInstaller 调用均先 `source scripts/env.sh`（或显式设置同等变量），`UV_CACHE_DIR` 已指向 `.cache/uv`（159 MB 全在项目内） |

- `C:\Users\asus\AppData\Local\Temp\` 中 17:15–17:31 的若干 `.tmp` 文件，经 `file`/内容检查为
  **PNG/JPEG 图像**，来源为 IDE/编辑器，与本项目工具链无关；本项目测试与探针未新建系统临时文件
  （对照应用 `conftest.py` 强制改写 `TEMP`/`TMP` 到 `tmp/pytest-of-<user>/`）。
- PyInstaller 未写入 `%APPDATA%` 或 `%LOCALAPPDATA%`（已核查这两个目录下无 pyinstaller 目录）。
- 协调者指示：不再编辑或清理 C 盘及其他非项目目录；目录外仅作只读检查。本报告记录后即停止一切目录外写操作。

**自动化防回归**：`tests/test_env_isolation.py` 会实际执行 `scripts/env.sh`，
断言 `TEMP/TMP/TMPDIR/PYTHONPYCACHEPREFIX/PIP_CACHE_DIR/UV_CACHE_DIR/PYINSTALLER_CONFIG_DIR`
全部解析到项目根内，并检查 pytest 运行期 `TEMP`/`TMP` 确实被改写到项目目录。
`scripts/env.sh` 使用 `cygpath -w` 转换路径——此前直接传 MSYS 路径（`/d/Halcon MCP/tmp`）
给 `python.exe`/`uv.exe` 会被解析成 `D:\d\Halcon MCP\tmp`，这是本次修正的第二个缺陷。

**未验证**：Windows 自身、Git、杀软、Inno Setup 运行期的系统级临时行为；
不得据此宣称「整个安装过程绝不写 C 盘」。

---

## 6. 风险与待办

| # | 风险 / 待办 | 影响 | 计划 |
| --- | --- | --- | --- |
| 1 | **双账户跨用户 ACL 未验证** | G0 未完全通过，M4 前无法宣称多用户安全 | M4 用两个真实标准用户补齐；M0 代码已预留 `run_probe` 可重复执行 |
| 2 | WAL 在只读目录行为不确定 | 若 M2 误用 WAL，线上会出现随机的 "unable to open database file" | 已写入测试注释与本节结论；M2 建库必须 `journal_mode=DELETE` 并加断言 |
| 3 | MCP SDK 2.x API（FastMCP→MCPServer、snake_case 字段）与网络资料不一致 | M3 若照抄旧示例会大面积返工 | 已锁定 `mcp==2.3.0`，M3 以本报告的 API 实测为准 |
| 4 | FTS5 `content=''` 外部内容表行为异常 | M2 schema 设计需调整 | M2 优先使用独立 FTS5 表 + 显式 `rowid` 关联，并补中英文混排测试 |
| 5 | PyInstaller 45 MB（含 MCP）、杀软误报、启动延迟 | 影响 M5 发布体积与用户体验 | M5 前实测 `--onefile` 与 `--onedir` 对比、清洁机验证、必要时裁剪依赖 |
| 6 | Inno Setup 创建 `users/` 时的继承语义未验证 | 可能导致实机 ACL 与探针不一致 | M5 用真实 Setup 在测试目录验证，并与 `probe.py` 的 ACL 结果对齐 |
| 7 | `icacls` 输出为本地化编码（本机中文 GBK） | 解析 ACL 文本不可靠 | 已改用 Win32 API（`GetNamedSecurityInfoW`）评估，不解析命令行文本 |
| 8 | 未实现任何 v1 功能（M1–M6 全部待做） | — | 按计划推进 |
| 9 | **（整改后新增）探针删除的 TOCTOU 窗口** | 校验与 `rmtree` 之间理论上可被并发替换为 junction | 已 fail closed 并阻止树内重解析点；彻底消除需句柄删除，M4 评估 |
| 10 | **（整改后新增）旧 `tmp/acl-probe/` 目录残留** | 无安全影响（被 .gitignore 排除、新探针拒绝复用） | 需人工确认后清理；不由自动化删除 |

---

## 7. 门禁 G0 判定

| G0 条件 | 状态 | 依据 |
| --- | --- | --- |
| 普通用户可读取公共库 | ✅ 已验证（单账户） | `shared_area_readable`、`sqlite_fts5_readonly_query` |
| 无法修改程序/库 | ✅ 已验证（单账户） | 3 项 write-denied 检查 |
| 无法越权访问其他用户运行目录 | ⚠️ **未验证** | 需第二个真实账户；仅有 ACL 静态评估与 CREATOR OWNER 继承设计 |
| 单根目录 ACL 模型是否可行 | ✅ 最小可行（单账户） | 12 项探针全 PASS |

**G0 结论：单账户场景通过；多用户场景标记为「未验证阻塞项」**，不宣称已证明多用户安全。
ACL 模型本身未发现需要推翻单根目录方案的反证，因此**不触发**「改为 AppData/ProgramData」的冲突升级。

> 整改后补充：上述 G0 判定**未改变**。第一轮验收的 FAIL 属于工程缺陷（探针路径安全、依赖锁定），不是 ACL 模型的否定证据。缺陷修复与回归证据见 [m0-remediation.md](m0-remediation.md)。

---

## 8. 需要协调者决策的问题

1. **M4 的双账户测试如何获得**：是否需要创建一个本地测试用标准用户（需要管理员权限）？
   本次任务明确禁止「新增系统账户」，因此 M0 无法自行执行；M4 前需要授权或提供测试账户。
2. **PyInstaller 作为冻结方案是否需要对比试验**（如 Nuitka / cx_Freeze）后再定型，
   还是以 45 MB `--onedir` 为基线直接推进 M5？

（两项均为非阻塞，可并行推进 M1/M2。）

---

## 9. 阶段状态补充（2026-10-22，第六轮）：G0 跨账户验证工具已就绪，判定仍 UNVERIFIED

本节只**追加**状态，不改写 §1–§8 的任何历史结论与证据。

### 9.1 本轮交付

| 交付物 | 说明 |
| --- | --- |
| `src/halcon_mcp/security/cross_user.py` | 分阶段（`prepare` / `as-user` / `evaluate` / `cleanup`）的 G0 跨账户 ACL 验证实现；复用 M0 探针的路径校验、marker、ACL 授予与 SQLite 布局 |
| `scripts/g0_cross_user.py` | 命令行入口（仅开发期验收辅助，**不进产品 CLI、不随安装包发布**） |
| `tests/test_g0_cross_user.py` | 42 项安全单测（单账户 + 路径/标记/判定负例，**不模拟跨账户**） |
| `docs/g0-cross-user-verification.md` | 两个真实标准用户的操作步骤、PASS/FAIL/UNVERIFIED 判据、安全约束与用户需同意的操作 |

### 9.2 本机实测（当前用户，单账户）

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `pytest tests/test_g0_cross_user.py -q` | **42 passed**，`tmp/m0-probe` 运行后 0 项 |
| 2 | `pytest -q`（全量） | **133 passed**（原 91 + 42） |
| 3 | `python scripts/g0_cross_user.py prepare` | 3 项全 pass，`verdict=unverified`，**退出码 2**（符合预期：尚无第二账户） |
| 4 | `... as-user --role A` | 16 pass / 0 fail / **2 not-run**（跨用户检查因对端目录不存在），`verdict=unverified` |
| 5 | `... evaluate` | `peer_result_present` = NOT-RUN → **`verdict=unverified`**，退出码 2 |
| 6 | `... cleanup` | `removed=true`、`verdict=verified`，`restored_acl_entries=8`，沙箱已删除 |
| 7 | 提权门禁 | `prepare` 在 Administrators 会话下拒绝执行并返回用法错误（单测覆盖） |

### 9.3 G0 判定：**不变，仍为 UNVERIFIED**

| G0 条件 | 状态 | 说明 |
| --- | --- | --- |
| 普通用户可读取公共库 | 已验证（单账户） | 不变 |
| 无法修改程序/库 | 已验证（单账户） | 不变 |
| 无法越权访问其他用户运行目录 | **UNVERIFIED** | 工具与指南已就绪，但**尚未在两个真实标准用户下执行**；本轮未创建任何账户 |
| 单根目录 ACL 模型可行性 | 最小可行（单账户） | 不变 |

**本轮不宣称 G0 通过，不进入 M1。** 双账户验收需用户提供/授权两个既有标准用户，
并按 [g0-cross-user-verification.md](g0-cross-user-verification.md) §4 执行；
工具产出的 `VERIFIED` 也只覆盖其所列检查项，最终 G0 结论仍由独立验收与主 Agent 判定。

---

## 10. 阶段状态补充（2026-10-22，第七轮）：G0 工具审查缺陷已整改，判定仍 UNVERIFIED

本节只**追加**状态，不改写 §1–§9 的任何历史结论与证据。

### 10.1 触发事件

独立审查 `tmp/m0-g0-cross-user-review.md` 对第六轮交付的跨账户工具给出 **FAIL**，
两项 P0：`evaluate` 可用伪造 JSON 或本账户自身结果输出**假绿**；
真实双账户下跨用户检查因「枚举 `users` 根但无 ListDirectory」而**恒不可达**。
另有 P1（架构/身份/证据可信度）与 P2（空转测试、阶段顺序）若干。

### 10.2 本轮整改

| 关键改动 | 效果 |
| --- | --- |
| `as-user` 结论上限 = `UNVERIFIED` | 单账户会话不可能再输出 `VERIFIED` / 退出码 0 |
| `evaluate` 校验**本账户**结果（摘要/字段/覆盖/无 FAIL） | 本账户实测失败时不可能被忽略 |
| 对端结果校验：摘要重算 + 16 项必需覆盖 + 跨用户项存在 | 1 条伪造 pass 无法通过 |
| 跨用户探测改为**已知 SID 直访**，不枚举 `users` 根 | 真实双账户下可真实执行，且不放宽任何 ACL |
| 仅 `ERROR_ACCESS_DENIED(5)` 算拒绝；errno 回退 | 缺文件/路径错误不再冒充权限拒绝 |
| 账号级管理员判定（`TokenLinkedToken`），不可判定即 fail closed | 「管理员未提权」不再被当标准用户 |
| `prepare --admin-owned`（默认拒绝、需提权） | 可模拟 Per-Machine 安装根；默认模式显式声明能力边界 |
| `prepare` 终态写入顺序修正 + marker 单文件授权 | ACL 失败不再留下「自称 prepared」的残骸 |

### 10.3 本机实测（单账户，当前用户 `asus`）

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `pytest tests/test_g0_cross_user.py -q` | **76 passed**（上一轮 42） |
| 2 | `pytest -q`（全量） | **167 passed**（上一轮 133） |
| 3 | `python scripts/g0_cross_user.py prepare` | **拒绝**（当前账户属于 Administrators），退出码 3 |
| 4 | `... prepare --allow-admin-account` | `verdict=unverified`（`sandbox_evidence_eligible` NOT-RUN），退出码 2 |
| 5 | `... as-user --role A` | `verdict=failed`（身份项 FAIL）＋ 跨用户项 NOT-RUN |
| 6 | `... evaluate` | `own_result_integrity` PASS、`own_result_no_failed_checks` FAIL → `failed` |
| 7 | `... cleanup` | `removed=true`、`restored_acl_entries=8`，无残留 |
| 8 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（pytest 159；acl-probe 12 项全 PASS） |

### 10.4 G0 判定：**不变，仍为 UNVERIFIED**

| G0 条件 | 状态 |
| --- | --- |
| 普通用户可读取公共库 | 已验证（单账户） |
| 无法修改程序/库 | 已验证（单账户，且仅限「未主动改 DACL」的 IO 层面） |
| 无法越权访问其他用户运行目录 | **UNVERIFIED**（工具已可在双账户下真实执行，但尚未在两个真实标准用户下运行） |
| 单根目录 ACL 模型可行性 | 最小可行（单账户） |

**能力边界不变**：默认沙箱由普通用户拥有（owner 保留 `WRITE_DAC`），
因此 `shared_*_denied` 只证明「不主动改 DACL 时的普通 IO 隔离」。
要覆盖 Per-Machine 安装模型（安装根归管理员），需用户**明确授权**后运行
`prepare --admin-owned`（提权，仅改本项目沙箱 ACL，不用 `/T`）。

本轮未创建账户、未用 `runas`、未提权、未改真实系统 ACL、未触碰项目外目录或
`F:\Halcon24\...`。**不宣称 G0 通过，不进入 M1。**

---

## 11. 阶段状态补充（2026-10-22，第九轮）：单账户假绿与 junction 写穿已封堵，判定仍 UNVERIFIED

本节只**追加**状态，不改写 §1–§10 的任何历史结论与证据。

### 11.1 触发事件

第八轮独立复验（`tmp/m0-g0-cross-user-review-round8.md`）对第七轮交付给出
**FAIL**：上一轮 11 项缺陷全部确认修复，但发现两条**新**阻断项——

- **P1 新-1**：对端目录被识别为 junction/undetermined 后**仍继续读/写**，
  实测沿 junction 把 `g0-intrusion.txt` 写穿到目标目录；
- **P0 新-2**：`users/` 下自建「虚构 SID 名 + deny ACE」目录 + 伪造 peer JSON，
  单账户即可让 `evaluate` 输出 **VERIFIED + 退出码 0**；且 manifest 的
  `non_evidential_reason` 可被沙箱所有者改写（静态哈希不防篡改）。

### 11.2 本轮整改（只改验证工具，不扩产品范围）

| 关键改动 | 效果 |
| --- | --- |
| `_peer_dir_state` 增加 **实际所有者 == 声称 SID** 与 `LookupAccountSid` 真实用户校验 | 「目录名不是身份」；伪造目录判 FAIL 且**零 I/O** |
| 非 `present` 状态一律跳过 I/O；写探针改随机名 + `O_EXCL` | junction 目标不再被写，既有文件不再被打开 |
| 探测前后状态复核（TOCTOU） | 期间目录被替换 → 整体 FAIL |
| `evaluate` 新增实时 `evaluate_identity_is_standard_user` | 不再依赖 manifest 的非证据字段 |
| 新增 `manifest_integrity` + `manifest_creator_matches_owner` + `sandbox_creator_not_administrator` | 用 OS 事实（`NetLocalGroupGetMembers`）核验，而不是可改写文本 |
| `sandbox_evidence_eligible` 改为实时身份 + 实时所有者组成 + digest 联合判定 | 所有者清空字段并重算摘要也无法变绿 |
| 对端结果新增 `peer_sid_is_real_account` | 虚构 SID 直接 FAIL |
| `_create_private_dir` 绑死「名字 == 所有者 == 当前会话 SID」，并加 `Users:(RC)` | 单账户不能自造对端目录名；对端仍能核实真实所有者 |
| `IdentityInfo` 增加绕过特权检测（`SeRestore`/`SeTakeOwnership`/`SeBackup`/`SeSecurity`） | 能伪造所有者的会话不被当作标准用户 |

### 11.3 本机实测（单账户，`asus`，账号属于 Administrators）

| # | 场景 | 结果 |
| --- | --- | --- |
| 1 | 自建 `users/<虚构 SID>` + deny ACE + 伪造 16+2 项 peer JSON | `evaluate` → **FAILED**（`peer_sid_is_real_account` + 两条跨用户项 FAIL），退出码 1 |
| 2 | 对端目录 = junction（目标放 `victim.txt` 哨兵） | 状态 `undetermined`，**目标目录文件列表前后一致**，哨兵内容未变 |
| 3 | 所有者清空 `non_evidential_reason` 并重算 `manifest_sha256` | `manifest_integrity` PASS（自洽），`sandbox_evidence_eligible` 仍 **NOT-RUN**，非 VERIFIED |
| 4 | 假装标准用户走完 prepare/as-user/evaluate + 伪造 peer | **FAILED**（不是 UNVERIFIED，更不是 VERIFIED） |
| 5 | `icacls /setowner *S-1-5-32-545`（非提权） | **1307** 拒绝 → 普通用户无法伪造他人所有者 |
| 6 | `pytest tests/test_g0_cross_user.py -q` | **89 passed**（76 → 89） |
| 7 | `pytest -q`（全量） | **180 passed** |
| 8 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（deps / ruff / mypy / gate-self-test 8 / pytest 172 / acl-probe 12 / mcp-sdk / cli） |

### 11.4 G0 判定：**不变，仍为 UNVERIFIED**

第八轮的复验口径（pytest 通过也不代表 G0 通过）在本轮被遵守：整改只让「假绿」
不可能发生，**没有**产生任何新的跨账户证据。

| G0 条件 | 状态 |
| --- | --- |
| 普通用户可读取公共库 | 已验证（单账户） |
| 无法修改程序/库 | 已验证（单账户，且仅限「未主动改 DACL」的 IO 层面） |
| 无法越权访问其他用户运行目录 | **UNVERIFIED**（工具已 fail-closed，仍需两个真实标准用户各自会话的证据） |
| 单根目录 ACL 模型可行性 | 最小可行（单账户） |

真实双普通用户测试**仍未运行**（无第二账户、无授权）→ **G0 = UNVERIFIED，
M0 未放行，M1 不得启动**。默认模式「所有者保留 `WRITE_DAC`」的架构限制依旧存在，
本轮只保证判定**不依赖**可被所有者改写的字段。

本轮未创建账户、未用 `runas`、未提权、未改真实系统 ACL、未触碰项目外目录、
`F:\Halcon24\...` 或 C 盘；未启用后台任务；未推送远端。

---

## 12. 阶段状态补充（2026-10-22，第十轮）：G0 工具对真实标准用户可达，判定仍 UNVERIFIED

本节只**追加**状态，不改写 §1–§11 的任何历史结论与证据。

### 12.1 触发事件

第九轮独立复验（`tmp/m0-g0-cross-user-review-round9.md`）确认第八轮两项阻断已修复，
但发现**新的 P0 可达性缺陷**：`_account_in_administrators()` 依赖
`TokenLinkedToken`，而真实标准用户令牌不是 UAC 拆分令牌 → 取不到链接令牌 →
被判为非标准用户 → `prepare` 直接拒绝。即：**即使提供两个真实标准账户，工具也
不可能给出 `VERIFIED`**。另有 P1（`--admin-owned` 判定死锁）与三项 P2/P3。

### 12.2 本轮整改

| 关键改动 | 效果 |
| --- | --- |
| 身份判定改为 `TokenElevationType` + `TokenGroups` 形态 + 本机组直接/间接成员三事实 | 真实标准用户被正确识别（`class=standard-user`）；UAC 过滤管理员、提权管理员、UAC 关闭管理员分别归类；`unknown`/冲突一律 fail closed |
| `--admin-owned` 明确降级为 Per-Machine **ACL 形态演练** | manifest 标记 + `evaluate` 硬性追加 `admin_owned_not_g0_evidence=NOT-RUN`；结论恒 UNVERIFIED，不再与文档冲突 |
| 跨用户读写探针改为 `CreateFileW` 访问检查（`FILE_FLAG_OPEN_REPARSE_POINT`） | **零写盘**：不存在 junction 写穿，也不存在 TOCTOU 窗口写入任意路径 |
| `capability-boundary` 披露改用实时所有者 | manifest 字段被改写也不会静默掉披露 |
| `manifest.files` 强制三个必需条目 | 消除「0 files unchanged = PASS」的空真 |

### 12.3 本机实测（单账户）

| # | 场景 | 结果 |
| --- | --- | --- |
| 1 | `identity_info()` | `elevation_type=3 admin_membership=deny-only class=uac-filtered-admin` → 非标准用户（正确） |
| 2 | 标准用户形状（monkeypatch OS 查询）走完整 prepare/as-user | `prepare` 成功且 `sandbox_evidence_eligible=PASS`；`as-user` 的 `identity_is_standard_user=PASS`，结论仍 `unverified`（单会话上限） |
| 3 | 伪造真实存在的另一账户 SID 目录 + 伪造完整 peer JSON | `owner-mismatch` → 两条跨用户项 FAIL、`verdict=failed`；无 `g0-probe-*` 残留 |
| 4 | deny ACE 下访问检查 | `CreateFileW(err=5)` → `denied=True` → 两条检查 PASS |
| 5 | `pytest tests/test_g0_cross_user.py -q` | **106 passed**（89 → 106） |
| 6 | `pytest -q`（全量） | **197 passed** |
| 7 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（deps / ruff / mypy / gate-self-test 8 / pytest 189 / acl-probe 12 / mcp-sdk / cli） |

### 12.4 G0 判定：**不变，仍为 UNVERIFIED**

| G0 条件 | 状态 |
| --- | --- |
| 普通用户可读取公共库 | 已验证（单账户） |
| 无法修改程序/库 | 已验证（单账户，且仅限「未主动改 DACL」的 IO 层面） |
| 无法越权访问其他用户运行目录 | **UNVERIFIED**（工具已可达且 fail-closed，仍需两个真实标准用户各自会话的证据） |
| 单根目录 ACL 模型可行性 | 最小可行（单账户） |

**本轮最重要的未验证项**：真实标准用户会话下的 `TokenElevationType=1` 分支
目前是由 OS 语义 + monkeypatch 查询函数验证的（本机没有第二个账户可真实登录）。
它必须在获得授权后由真实标准账户复核，这一点已写入
`docs/g0-cross-user-verification.md` §10.7。

真实双普通用户测试**仍未运行**（无第二账户、无授权）→ **G0 = UNVERIFIED，
M0 未放行，M1 不得启动**。默认模式「所有者保留 `WRITE_DAC`」的架构限制依旧存在。
本轮未创建账户、未用 `runas`、未提权、未改系统 ACL、未触碰项目外目录、
`F:\Halcon24\...` 或 C 盘；未启用后台任务；未推送远端。

---

## 13. 阶段状态补充（2026-10-22，第十一轮）：Windows 兼容性与判定可靠性加固

本节只**追加**状态，不改写 §1–§12 的任何历史结论与证据。

### 13.1 触发事件

第十轮独立复验（`tmp/m0-g0-cross-user-review-round10.md`）对 `46515f7` 给出
**PASS（`outcome=succeeded`）**，无阻断项；只提出 4 项非阻断建议：

- **P2 可达性**：`NetLocalGroupGetMembers` 硬编码英文 `"Administrators"`
  （本地化 Windows 上组名不同 → 组枚举失败 → 标准用户永久 fail closed）；
- **P2 可达性**：`_local_groups_of_current_user` 用 `USERNAME` 环境变量 +
  本机 SAM 反查（域登录标准用户 → 2221 → 永久 fail closed）；
- **P3 硬化**：`is_standard_user` 不校验 `elevated`/`token_in_administrators`；
- **P3 语义**：`_access_check` 在标签查询失败时返回 `ok=True`（应为不可判定）。

### 13.2 本轮整改

| 关键改动 | 效果 |
| --- | --- |
| Administrators 组名由 `LookupAccountSidW(S-1-5-32-544)` 解析 | 德/法/中文等本地化 Windows 可用；解析失败即不可判定，**不回退英文名** |
| 账户身份来自令牌 SID（`TokenUser` → `LookupAccountSidW`） | `USERNAME` 被污染不改变判定；域账户用 `DOMAIN\user` 查询，裸名回退需先证明同一 SID |
| `is_standard_user` 自校验 `elevated`/`token_in_administrators`/`account_in_administrators` | 矛盾输入 fail closed，不依赖「上游一定自洽」 |
| `_tag_query_verdict` 把标签查询失败映射为「不可判定」 | 不再是 `ok=True`；语义与「缺证据 → NOT_RUN」一致，且仍只有 winerror 5 才是拒绝 |

### 13.3 本机实测（单账户，中文系统、非域）

| # | 场景 | 结果 |
| --- | --- | --- |
| 1 | 组名本地化对照 | `("Administrators") rc=0` vs `("管理员") rc=2220`（中文系统） |
| 2 | 修复后 `_local_administrators()` | 2 名成员，组名来自 SID 解析 |
| 3 | `USERNAME` 污染 4 种取值 | `admin_membership`/`is_standard_user` 不变 |
| 4 | `pytest tests/test_g0_cross_user.py -q` | **129 passed**（106 → 129） |
| 5 | `pytest -q`（全量） | **220 passed** |
| 6 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（deps / ruff / mypy / gate-self-test 8 / pytest 212 / acl-probe 12 / mcp-sdk / cli） |

### 13.4 G0 判定：**不变，仍为 UNVERIFIED**

| G0 条件 | 状态 |
| --- | --- |
| 普通用户可读取公共库 | 已验证（单账户） |
| 无法修改程序/库 | 已验证（单账户，且仅限「未主动改 DACL」的 IO 层面） |
| 无法越权访问其他用户运行目录 | **UNVERIFIED**（工具已可达且 fail-closed，仍需两个真实标准用户各自会话的证据） |
| 单根目录 ACL 模型可行性 | 最小可行（单账户） |

本地化组名与域账户分支由**模拟**覆盖（本机为中文系统、非域、且不创建账户）；
真机验证需在对应语言/域环境中由真实账户各跑一次。若域控制器不可达导致组查询
失败，工具显式判 `unknown` → `UNVERIFIED`（保守，不假绿）。

真实双普通用户测试**仍未运行**（无第二账户、无授权）→ **G0 = UNVERIFIED，
M0 未放行，M1 不得启动**。本轮未创建账户、未用 `runas`、未提权、未改系统 ACL、
未触碰项目外目录、`F:\Halcon24\...` 或 C 盘；未启用后台任务；未推送远端。
