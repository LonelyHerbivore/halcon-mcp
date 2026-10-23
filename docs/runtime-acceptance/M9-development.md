# M9 开发与自测报告：真实脚本执行和结果采集

- 阶段：M9（P0）
- 依据：`docs/agent-runtime-development-plan-v0.2.md` §1「M9 — P0：真实脚本执行和结果采集」
- 范围：`validate_hdevelop` / `run_hdevelop` / `get_run_variables` 三个契约、Worker 子进程、
  超时/取消/重启/清理、Tuple 采样、隔离副本常量改写；**不含** M10 Inspector、M11 Viewport
- 日期：2026-10-24
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 /
  HALCON 24.11.1.0（`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/
  `mvtec-halcon==24111.0.0`（`.venv-runtime`）
- 结论：**T9-1 / T9-2 / T9-3 / T9-4 全部取得真实 HALCON 证据，G9 达成**；
  本机 `scripts/e2e_m9_runtime.py` 得到 **PASS 20 / FAIL 0 / SKIP 0**。
- 角色声明：本文由实现方（Worker）撰写，是自测报告，**不是**独立验收结论；
  独立验收另见 `docs/runtime-acceptance/M9-acceptance.md`（由验收方撰写）。

---

## 1. 这次做了什么

### 1.1 新增源码

| 文件 | 作用 |
|---|---|
| `src/halcon_mcp/runtime/contract.py` | 纯逻辑契约：状态/退出码、失败归因（含 N2 的 `cwd_dependent_path`）、HALCON 错误行 → body 节点/物理行映射、Tuple 摘要/分页/截断、`HHandle`/NaN 编码、常量改写的内存实现、输入文件 SHA-256、请求校验、运行记录模型 |
| `src/halcon_mcp/runtime/worker.py` | Worker 子进程：HDevEngine 真实执行、17 个 `dev_*` 全量实现（`dev_close_window` 真关）、成功后才读 iconic、作业结果原子落盘 |
| `src/halcon_mcp/runtime/controller.py` | 父进程控制器：拉起 Worker、超时/取消杀整棵进程树、被杀后自动重启、运行记录落盘、`close()` 无残留、`get_run_variables` 的记录读取与重采样、授权工作目录边界 |
| `src/halcon_mcp/runtime/tools.py` | 三个工具的语义层（被 Runtime MCP 与 CLI 共用）；未启用时统一 `runtime_disabled` |
| `src/halcon_mcp/server/runtime_mcp_server.py` | 独立 Runtime MCP（`halcon-runtime`，三工具），与知识 MCP 进程/权限分离 |
| `src/halcon_mcp/cli/main.py` | 新增 `runtime serve\|validate\|run\|variables` 子命令（既有命令未改） |
| `src/halcon_mcp/runtime/__init__.py` | 模块说明更新（M8 事实采集 → M9 执行服务） |
| `scripts/e2e_m9_runtime.py` | T9-1..T9-4 的真实 HALCON 端到端验证（可复现命令，写 JSON 证据） |
| `scripts/probe_m9_n1_window.py` | M8 N1 的三臂对照探针（keep / close / handle，各自独立子进程） |
| `docs/runtime-mcp-interface.md` | M9 接口契约（状态、退出码、失败归因、错误位置语义、清理语义） |

### 1.2 新增测试

| 文件 | 项数 | 覆盖 |
|---|---|---|
| `tests/test_runtime_contract.py` | 69 | 归因规则（含 N2）、行号映射、采样/分页/截断、常量改写、输入哈希、请求校验、运行记录回读 |
| `tests/test_runtime_controller.py` | 26 | 用**真子进程假 Worker** 验证：超时 124 / 取消 130 / 崩溃 -1 可区分、`taskkill /T` 连孙进程一起收掉、杀后重启、`close()` 无残留、隔离副本、源文件哈希、授权目录边界 |
| `tests/test_runtime_tools.py` | 24 | 工具层参数透传/夹取/拒绝、未启用拒绝、Runtime MCP schema 与 `initialize→tools/list→tools/call` 真子进程、stdout 纯协议、知识 MCP 仍恰七工具 |
| `tests/test_runtime_worker.py` | 15 | N1（`dev_close_window` 真关 + 重复 open 回收）、D2（17 个 `dev_*` 覆盖）、作业协议、坏作业与缺绑定降级 |
| `tests/test_runtime_halcon.py` | 12 | 真实 HALCON：合法/非法脚本、五类失败可区分、DynOffset 12/5、面积与中心、Procedure 路径（有绑定才跑，否则整体 SKIP） |

总量：`487 passed, 4 skipped`（知识 MCP 的 `.venv`，无 `halcon`）／
`502 passed`（`PYTHONPATH=.venv-runtime/Lib/site-packages`）。

### 1.3 未改动

`pyproject.toml`、`uv.lock`、知识 MCP 的七个工具与 `serve` 行为、安装器、HALCON 安装目录、
`halcon test/` 原始资料、系统环境变量、ACL/SID、Setup。`git diff` 显示改动仅限上述新增
文件与被点名的三个文档/CLI 接入点。

---

## 2. 可复现命令

```sh
# 1) 真实 HALCON 端到端（T9-0..T9-4），写 JSON 证据
.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py \
    --workdir tmp/m9-e2e-logs/work --json tmp/m9-e2e-logs/e2e.json
#   -> exit=0，PASS 20 / FAIL 0 / SKIP 0
#   入库证据：docs/runtime-acceptance/M9-e2e-log.txt / M9-e2e-evidence.json

# 2) N1 三臂对照（dev_close_window 真关）
.venv-runtime/Scripts/python.exe scripts/probe_m9_n1_window.py --windows 50 --size 800 \
    --json tmp/m9-n1/n1.json
#   -> keep 手臂 +252832 KB / close 手臂 +40 KB / handle 报 #2454
#   入库证据：docs/runtime-acceptance/M9-n1-window-log.txt / -evidence.json

# 3) 全量回归
bash scripts/check.sh                       # ALL CHECKS PASSED
.venv/Scripts/python.exe -m pytest -q       # 487 passed, 4 skipped
PYTHONPATH=".venv-runtime/Lib/site-packages" \
    .venv/Scripts/python.exe -m pytest -q   # 502 passed（含真实 HALCON 用例）

# 4) CLI 冒烟
.venv/Scripts/python.exe -m halcon_mcp.cli.main runtime run \
    "halcon test/detect_coins.hdev" --constant DynOffset=12 --output CoinCount --json
```

---

## 3. 关键设计决定（都有实测依据）

### 3.1 错误行号：`body_line` = body 节点序号（含注释）

HALCON 报的 `line: N` 既不是 `<l>` 序号，也不是文件物理行号。本机实测：

| 场景 | XML 节点 | HALCON 报错 |
|---|---|---|
| `detect_coins.hdev` 循环内 `set_tposition` | 第 64 个 body 子节点 | `in procedure: 'main' line: 64` |
| 3 条语句前加 1 条注释，第 4 个节点语法错 | 第 4 个节点 | `invalid program line: 4` |
| 2 条注释 + 语法错 | 第 4 个节点 | `invalid program line: 4` |
| `if` 分支里的运行期失败 | 第 3 个节点 | `line: 3` |

因此 `failure` 同时给 `body_line`（节点序号）与 `physical_line`（XML 文件行），
后者用于直接按行打开源文件。二者不互相冒充。

### 3.2 失败归因：N2 的 CWD 边界（M8 遗留）

M8 验收 N2 指出：`classify_failure` 把「CWD 漂移」与「文件不存在」归到同一个 kind。
M9 在 `classify_runtime_error` 里新增 `cwd_dependent_path`：

```python
if "Unable to open file" in message:
    if relative_path_used or cwd_changed:
        return KIND_CWD_DEPENDENT_PATH, "...请改用绝对路径..."
    return KIND_PROGRAM_MISSING, "...不存在或不可读..."
```

`relative_path_used` / `cwd_changed` 由 Worker 侧观测后传入（调用前后 `os.getcwd()`），
纯逻辑单测覆盖三种组合。**Worker 自身一律 `resolve()` 成绝对路径执行**，因此这条归因
主要服务「调用方传了相对路径」的诊断。

### 3.3 N1 的修复：`dev_close_window` 必须真关

M8 的 `RecordingDevOperators` 只记录不关闭。M9 的 `SilentDevOperators` 调
`halcon.close_window` 并置空，同时在 `close()` 兜底、重复 `dev_open_window` 时先关旧的。

三臂对照（各自独立子进程，50 个 800×800 窗口）：

| 手臂 | 行为 | working set 增量 |
|---|---|---|
| `keep` | 只记录并保留引用（M8 形态） | **+252832 KB** |
| `close` | M9 真关 | **+40 KB** |
| `handle` | 真关后访问句柄 | `#2454 HALCON handle was already cleared` |

另做一个 200 窗口序列：`10→50→100→200` 窗口时内存恒为 50808 KB（不随窗口数增长）。

### 3.4 超时/取消/清理

- Worker 以 `CREATE_NEW_PROCESS_GROUP` 启动；超时/取消用 `taskkill /F /T` 结束
  **整棵**进程树。测试用真子进程验证「孙进程也被收掉」。
- 被杀后句柄立即丢弃，`restarts` 累加；下一次运行拉起新进程。
- `RuntimeController.close()` 先关 stdin 等自然退出（5 s），超时才杀树；测试核对
  PID 不再存活。

### 3.5 参数化优先级与隔离副本

- `.hdvp` / 显式 `procedure` → `HDevProcedureCall`：`parameters`（控制）+ `iconic_inputs`
  （图标，worker 内 `read_image` 后设置）。
- `main` 程序 → `HDevProgramCall`。此时 `constants` 触发「隔离副本」：
  `<run_dir>/<name>.hdev`，只改右侧为纯字面量的首次 `Name := ...`；
  执行前后核对原文件 SHA-256。
- 给 `main` 传 `parameters` 时结果带 `notes[]` 说明「被忽略」，不静默丢弃。

### 3.6 一个被自己抓到的真实缺陷：相对路径 → 文件写进用户目录

第一次联调时 Worker 的结果文件落到了 `D:\Halcon MCP\halcon test\`。根因：HALCON 在
`HDevProgram` 构造时把进程 CWD 改到脚本所在目录，而当时 `runs_dir` 是相对路径。
修复：`resolved_runs_dir()` / `resolved_work_dir()` 一律 `os.path.abspath`，且给 Worker
的所有路径都绝对化。修复后 `halcon test/` 目录恢复为原始 4 个文件（无残留）。

---

## 4. 逐项验收（自测）

### T9-1 正常与非法脚本、失败归因、源文件哈希 —— PASS

| 场景 | 真实结果 |
|---|---|
| 合法 `detect_coins.hdev` 加载 | `status=ok`，`halcon_version=24.11.1.0`，耗时约 1.3 s（含 HALCON 首次加载） |
| 纯文本改名 `.hdev` | `kind=program_format`，`error_code=4`，消息 `The file is not a valid XML file` |
| 语法错（`B := )(`） | `kind=program_syntax`，`body_line=4`，`physical_line=9`，`statement="B := )("` |
| 缺图片（`read_image` 路径不存在） | `kind=input_missing`，`error_code=5200`，`physical_line=6` |
| 缺变量（`NotAVariable`） | 执行 `ok`，`CoinCount=[16]`，`variable_errors` 含该名字与 `no ctrl variable` |
| 空 Tuple（`Values := []`） | `length=0`、`items=[]`、`note="空 Tuple..."` |
| 源文件哈希 | 脚本 `0176a170…` / 图片 `e18532cf…` 全程未变（含常量改写运行） |

### T9-2 超时/取消/重启/无残留 —— PASS

| 项 | 结果 |
|---|---|
| 超时 | `status=timeout`、`exit=124`、3.14 s 内返回；被杀 PID `tasklist` 查不到 |
| 超时后重启 | 下一次运行 `status=ok`、`CoinCount=[16]`、`worker.pid` 与旧的不同、`restarts=1` |
| 取消 | `status=cancelled`、`exit=130`、`worker.cancel=true`、PID 已消失 |
| 取消后重启 | `status=ok`、`restarts=2` |
| 无残留 | `close()` 后 PID 不再存活；控制器整个会话期间只保留 1 个 Worker |
| 进程树 | 假 Worker 拉起的孙进程也被 `taskkill /T` 收掉（单测断言 PID 消失） |
| Worker 崩溃 | 假 Worker `os._exit(3)` → `status=worker_crashed`、`exit=-1`，与失败/超时可区分 |

### T9-3 DynOffset 12→5、面积与中心 —— PASS

| DynOffset | CoinCount | 面积范围 | 首个中心 (Row, Column) |
|---|---|---|---|
| 12 | **5** | 1564–1702 | (49.5735, 90.9853) |
| 5 | **16** | 1592–1740 | (49.3560, 90.7928) |

- 16 枚的面积与中心与 M8 探针（`Area` 16 项 / `Row`/`Column`）逐项一致；
  面积范围 `1592–1740` 与 v0.2 计划 §M10 的预期范围吻合。
- `constants_applied` 记录 `previous_literal='5'`、`new_literal='12'`、`body_index=23`；
  原始脚本 SHA-256 不变，执行文件 SHA-256 为隔离副本。
- 同时验证 Procedure 路径：`.hdvp` + `parameters={MinArea:900, Offset:12/5}` +
  `iconic_inputs={Image: ...}` → `Count=[5]/[16]`，`mode=procedure`。

### T9-4 Runtime MCP 与 stdout 纯协议 —— PASS

- 真子进程 `initialize → tools/list → tools/call`：
  `tools=['get_run_variables','run_hdevelop','validate_hdevelop']`,
  `server=halcon-runtime`；`run_hdevelop` 返回 `status=ok`、`CoinCount=[16]`。
- 同一次会话收到的 3 行 stdout **全部**可 `json.loads`；诊断
  （`[halcon-runtime] ...`）只出现在 stderr。
- 未启用执行时（`HALCON_MCP_RUNTIME_PYTHON` 指向不存在的解释器）：服务仍能启动，
  `tools/call` 返回 `error.code=runtime_disabled`，stdout 仍纯协议（见
  `tests/test_runtime_tools.py::test_runtime_stdio_stdout_contains_only_protocol`）。
- 知识 MCP 回归：仍恰好七个工具，schema 未变（`tests/test_mcp_stdio_server.py` 全绿）。

### G9 —— 达成

> 「Agent 不依赖 FastCtx 就能拿到真正执行的控制变量数值和错误原因。」

支撑：MCP `tools/call` 直接返回 `CoinCount=[16]`、`Area` 16 项、`Row`/`Column` 16 项；
失败时返回 `kind` + `body_line` + `physical_line` + 原始消息。全部经协议层往返，不依赖
任何外部工具。

### 回归

| 项 | 结果 |
|---|---|
| `bash scripts/check.sh` | `ALL CHECKS PASSED`（deps/ruff/mypy/gate-self-test/pytest/mcp-sdk/cli） |
| `pytest -q`（无绑定） | `487 passed, 4 skipped` |
| `pytest -q`（带绑定） | `502 passed` |
| `ruff check src tests scripts packaging` | `All checks passed!` |
| `mypy` | `Success: no issues found in 34 source files` |
| 原始资料 | `detect_coins.hdev` / `test img.png` SHA-256 不变；`halcon test/` 无新增文件 |

---

## 5. 已知风险与边界（不掩饰）

1. **既有的偶发失败**：`tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`
   在本机约 1/20 概率失败（`legacy` 文件刚写入时 mtime 与 `min_age_seconds=0` 的判定竞态）。
   **与本阶段改动无关**：`git status` 显示 `src/halcon_mcp/knowledge/` 与 `tests/test_index_publish.py`
   均与 HEAD 一致；单独复跑 20 次 19 通过。为遵守「只提示不修改范围外问题」的约定，
   本次未改它，已记录在 §7。
2. **未验证**：多 Worker 并发执行（HDevEngine 是进程级 singleton，当前串行）、
   非 24.11 的 HALCON、非 Windows 平台、真实授权失败样本。这些沿用 M8 的 UNVERIFIED 口径。
3. **不是强沙箱**：`--allow-root` 只是路径边界；Worker 以当前用户身份运行，能读到的
   文件它都能读。文档没有、也不得声称这是安全隔离。
4. **常量改写只覆盖字面量赋值**：`Name := 表达式`、循环内重复赋值不自动改写，
   会在 `constants_skipped` 里说明原因。这是有意为之（静默改语义比不改更危险）。
5. **`inputs[]` 是 best-effort**：只静态发现 `read_image` 的字面量路径；路径来自变量时
   不会出现在列表里，结果里已显式标注。
6. **执行耗时**：首次运行约 1.3–1.6 s（HALCON 加载），同进程后续约 10–50 ms。
   超时上限 600 s，默认 60 s。

---

## 6. 文件清单

新增源码 5 个（`runtime/contract.py`、`runtime/worker.py`、`runtime/controller.py`、
`runtime/tools.py`、`server/runtime_mcp_server.py`）、新增测试 5 个、新增脚本 2 个、
新增文档 1 个（`docs/runtime-mcp-interface.md`）、修改 5 个
（`cli/main.py` 加 `runtime` 子命令、`runtime/__init__.py` 说明、README、CHANGELOG、
AGENTS.md、docs/decisions.md）。

入库证据（`docs/runtime-acceptance/`）：
`M9-e2e-log.txt`、`M9-e2e-evidence.json`、`M9-n1-window-log.txt`、
`M9-n1-window-evidence.json`、`M9-pytest.txt`、`M9-pytest-with-halcon.txt`、
`M9-ruff.txt`、`M9-mypy.txt`。

---

## 7. 遗留建议（下一阶段）

1. 修掉 `test_cleanup_keeps_live_temp_but_reports_dead_ones` 的时序竞态（把「静置判定」
   与「刚创建」区分开：例如要求 mtime 与创建时间至少差 1 s，或改用 PID 判定为主）。
   这是 M4 的既有问题，不属于 M9 范围。
2. M10 的 Inspector 可直接复用本阶段的 `run_id` / 运行记录目录结构：把 iconic 对象
   的引用与元数据写进同一条 `run.json`，避免另起一套生命周期。
3. 若要支持并发执行，需要**每会话一个 Worker 进程**并显式管理配额；当前串行实现
   已把「进程级 singleton」这条约束写进契约，扩展时不要绕过它。
