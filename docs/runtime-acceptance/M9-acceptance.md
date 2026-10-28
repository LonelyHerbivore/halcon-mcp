# M9 独立验收报告（真实 HALCON 24.11.1.0）

- 阶段：M9 — P0「真实脚本执行和结果采集」
- 被验收提交：`14e7686`（`M9: 真实脚本执行与结果采集（Runtime Worker/CLI/MCP）`，task_fb51ce8fcef5）
- 依据：`docs/agent-runtime-development-plan-v0.2.md` §M9 的 T9-1 / T9-2 / T9-3 / T9-4 / G9
- 参照但不采信：`docs/runtime-acceptance/M9-development.md`（实现方自测）、
  `docs/runtime-acceptance/M9-e2e-log.txt` / `M9-e2e-evidence.json`
- 验收日期：2026-10-24
- 验收人：独立验收 Worker（`task_0d1763f9cef7`，未参与 M9 实现，未复用开发方脚本的结论）
- 证据目录：`tmp/m9-qa-logs/`（`tmp/` 已被 `.gitignore` 忽略，不入库）
- 执行环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 /
  HALCON **24.11.1.0**（`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`）/
  `.venv-runtime` 内 `halcon` 绑定 24.11.1
- 红线遵守：未修改产品源码、测试、脚本、配置、venv、HALCON 安装、系统环境、ACL、用户资料；
  未运行 Setup；未做多用户/SID/ACL 测试；写入范围仅本报告与 `tmp/m9-qa-logs/`

---

## 0. 结论摘要

| 验收项 | 结论 | 关键独立证据 |
|---|---|---|
| **T9-1** 正常/非法脚本、执行异常、缺图片/变量、空 Tuple 可区分；源文件哈希未变 | **PASS** | 六类结果互不混淆（`ok` / `program_format` / `program_syntax` / `input_missing` / `variable_not_found` / `input_not_initialized` / `operator_param`）；`.hdev`/`PNG` SHA-256 全程未变 |
| **T9-2** 超时/取消/Worker 被杀后重启成功、无遗留进程 | **PASS** | 超时 3.34 s 返回 `exit=124`、取消 3.13 s 返回 `exit=130`、外部杀 Worker 返回 `worker_crashed/-1`；三种之后下一次运行均 `ok` 且 PID 变化；`taskkill /T` 连孙进程一并收掉；`close()` 后整棵进程树消失 |
| **T9-3** DynOffset=12→5 枚、=5→16 枚，面积/中心与独立重算一致 | **PASS** | 5 枚 / 16 枚；`Area`、`Row`、`Column` 三路与**绕过产品代码**的独立 HALCON 重算**逐元素完全相等** |
| **T9-4** Runtime MCP `initialize→tools/list→tools/call`、stdout 纯协议、旧七工具只读 | **PASS** | 自建 stdio 客户端：3 工具、6 行 stdout 全部可 `json.loads`；诊断只在 stderr；知识 MCP 恰 7 工具、无执行工具、stdout 3/3 行纯 JSON |
| **G9** 不依赖 FastCtx 即可拿到真实控制变量与错误原因 | **PASS** | `tools/call` 直接返回 `CoinCount=[5]`/`Area` 5 项；失败返回 `kind` + `body_line` + `physical_line` + 原始消息 |
| 隔离副本常量改写、源文件只读 | **PASS** | 改写落在 `<run_dir>/<name>.hdev`，`script_sha256` 不变、`executed_script_sha256` 不同；表达式右侧与重复赋值被拒并说明原因 |
| Tuple 摘要/分页/截断 | **PASS** | 1000 元素 `summary limit=5` → `truncated=true, next_offset=5`；`items` 分页与越界披露（`available_from_record=false`）正确 |
| N1 复核（`dev_close_window` 真关） | **PASS（M9 声称修复成立）** | 三臂复跑：keep **+252752 KB** / close **+36 KB** / handle `#2454`；60 次连续执行内存仅 +596 KB |
| 全量回归（pytest / ruff / mypy / check.sh） | **PASS** | `487 passed, 4 skipped`（无绑定）/ `502 passed`（带绑定）；ruff、mypy、`scripts/check.sh` 全绿；开发方提到的偶发失败**未复现** |
| 只产生验收证据 | **PASS** | `git diff` 为空；`git status` 无新增已跟踪改动；`halcon test/` 三个原始文件哈希不变 |
| 知识库内容检索 | **UNVERIFIED（环境）** | 本机无 `data/knowledge.db`，`search_knowledge` 等返回 `unavailable`；属既有环境状态，与 M9 无关 |

**汇总（本验收方判定）：PASS 10 / FAIL 0 / SKIP 0 / UNVERIFIED 1（知识库内容，非 M9 范围）。**
**放行结论：M9 放行 M10。** 附 2 条 P2 + 5 条 P3 非阻塞缺陷/文档落差，见 §6。

---

## 1. 被验收内容与源码核对

```
git rev-parse HEAD  ->  14e768636f2dbc9f4339cf1ce3c3667433ea654b
```

`git show --stat 14e7686` 与开发方自述一致：新增 5 个运行时代码文件
（`runtime/contract.py`、`runtime/worker.py`、`runtime/controller.py`、
`runtime/tools.py`、`server/runtime_mcp_server.py`）、5 个测试、2 个脚本、
`docs/runtime-mcp-interface.md`，并修改 `cli/main.py`、`runtime/__init__.py`、
`packaging/halcon-mcp.spec`、README/CHANGELOG/AGENTS/decisions。

独立核对的关键事实：

| 核对点 | 实测 |
|---|---|
| 旧七工具是否被改动 | `git diff 4850b9f 14e7686 -- src/halcon_mcp/server/mcp_server.py src/halcon_mcp/server/tools.py src/halcon_mcp/knowledge` **为空** |
| 知识 MCP 是否导入 `halcon` | `import halcon_mcp.server.mcp_server` 后 `'halcon' in sys.modules` 为 **False**；`import halcon_mcp.cli.main` 同样为 False |
| 执行能力是否默认获得 | Runtime 工具仅在 `runtime serve` / `runtime run` 路径存在；知识 MCP 的 `tools/list` 恰 7 个，不含三工具 |
| 冻结包是否夹带绑定 | `packaging/halcon-mcp.spec` 的 `excludes` 增加 `"halcon"` |
| 进程级 singleton 约束 | `RuntimeController` 文档与实现均为单 Worker 串行（M8 T8-4 结论沿用） |
| Worker 侧 17 个 `dev_*` | `DEV_OPERATOR_NAMES` 长度 17，与 M8 基线一致 |

---

## 2. 验收环境（本轮独立采集）

```bash
.venv-runtime/Scripts/python.exe -V           # Python 3.12.10
.venv/Scripts/python.exe -V                   # Python 3.12.10（产品 venv，无 halcon）
.venv-runtime/Scripts/python.exe -c "import halcon; print(halcon.__file__); print(halcon.get_system_s('file_version'), halcon.meta.halcon_version)"
# D:\Halcon MCP\.venv-runtime\Lib\site-packages\halcon\__init__.py
# 24.11.1.0 24.11.1
```

原始资料基线哈希（验收开始 / 结束两次采集一致）：

| 文件 | SHA-256 |
|---|---|
| `halcon test/detect_coins.hdev` | `0176a170654156600113f84526c6b40a2e40ed85ca5259ff7ec0b0501cebfdca` |
| `halcon test/test img.png` | `e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506` |
| `halcon test/detect_coins_result.png` | `8ffec712ac949df05421f6ed4ed01aa8d87070b4c8fad624fc3518d0b435f9d5` |

所有验证均使用 `--runs-dir tmp/m9-qa-logs/runs*`，不写 `users/runtime`、不写用户目录。

---

## 3. 逐项验收

### 3.1 T9-1 正常与非法脚本、失败归因、源文件哈希 —— PASS

全部通过**产品 CLI**（`halcon-mcp runtime validate|run --json`）真实执行取得：

| 场景 | 实测结果 |
|---|---|
| 合法 `detect_coins.hdev` 加载 | `status=ok`、`exit_status=0`、`halcon_version=24.11.1.0`、`duration_ms≈1314–1514`、`control_var_names` 18 个 |
| 纯文本改名 `.hdev` | `failed`、`failure.kind=program_format`、`error_code=4`、`loaded=false`、`procedures=[]` |
| 语法错（`B := )(`，body 前有 2 条注释） | `program_syntax`、`body_line=4`、`physical_line=9`、`statement="B := )("` |
| 缺图片（`read_image` 指向不存在文件） | `input_missing`、`error_code=5200`、`body_line=2`、`physical_line=7`、`inputs[0].exists=false` |
| 执行期异常（`C := A / B`，B=0） | `operator_param`、`error_code=1301`、`operator=assign`、`body_line=4`、`physical_line=9` |
| 缺变量（`NotAVariable`） | 执行 `ok`，`CoinCount=[16]`，`variable_errors` 含该名字与 `no ctrl variable` |
| 空 Tuple（`Values := []`） | `length=0`、`items=[]`、`truncated=false`、`note="空 Tuple：..."`（与 `NonNull=[1,2,3]` 对比明确可区分） |
| `validate` 不执行语句 | 对「运行期会除零」和「缺图片」的脚本 `validate` 均 `ok`，证明只加载不执行 |
| 源文件哈希 | `detect_coins.hdev` / `test img.png` / `detect_coins_result.png` 验收前后哈希一致 |

**错误位置语义独立复核**：我用自建夹具（2 条 `<c>` + 2 条 `<l>`）验证——
HALCON 报 `invalid program line: 4`，产品给 `body_line=4`（body 直接子节点序号，含注释）
与 `physical_line=9`（XML 物理行），与 `docs/runtime-mcp-interface.md` §4 的定义一致，
两者没有互相冒充。

**失败归因可区分性**：一次批量对照中 `program_format` / `program_syntax` /
`input_missing` / `variable_not_found` / `operator_param` / `input_not_initialized`
六类互不混淆，且都带 `error_code` 与可选位置字段。

### 3.2 T9-2 超时/取消/重启/无残留 —— PASS

用产品 `RuntimeController` 直接驱动真实 HALCON Worker（脚本见
`tmp/m9-qa-logs/qa_t92_lifecycle.py`、`qa_t92b_crash.py`、`qa_t92c_tree.py`），
PID 存活用 `tasklist` 独立判定：

| 项 | 实测 |
|---|---|
| 超时（3 s，脚本需 ≈20 s） | `status=timeout`、`exit_status=124`、**3.34 s** 返回；`worker.kill.taskkill=true`；被杀 PID `tasklist` 查不到（0 s 与 1 s 后均为 False） |
| 超时后重启 | 下一次 `status=ok`、`CoinCount=[16]`、PID `31616 → 12516`（变化）、`restarts=1` |
| 取消（`cancel_event` 3 s 后置位） | `status=cancelled`、`exit_status=130`、3.13 s；`worker.cancel=true`；PID 已消失 |
| 取消后重启 | `status=ok`、`CoinCount=[16]`、`restarts=2` |
| Worker 被外部强杀 | `status=worker_crashed`、`exit_status=-1`、`worker.exit_code=1`；与超时/取消/普通失败三者可区分 |
| 被杀后恢复 | 下一次 `status=ok`、`CoinCount=[16]`、PID `26016 → 13264`、`restarts=1` |
| 进程树（孙进程） | 自建「父→孙」两进程探针：`taskkill /T` 后父子**双双消失**（`alive_after={parent:false, grandchild:false}`） |
| `close()` 无残留 | 60 次运行后 `close()`，该 Worker 的两个进程（shim + 真实解释器）在 1.5 s 后均不存在 |
| 会话内 Worker 数量 | 全程只保留 1 个 Worker；超时/取消/崩溃后立即丢弃句柄，不重复累积 |
| 全机残留扫描 | 全流程结束后 `wmic` 匹配 `halcon_mcp.runtime.worker` 的命令行结果为空；`tasklist python.exe` 无相关进程 |

**进程树结构（本轮新发现的事实，供后续参考）**：项目内
`.venv-runtime/Scripts/python.exe` 是一个启动器 shim，它会再拉起
`C:\...\Python312\python.exe -m halcon_mcp.runtime.worker` 子进程，
**真正加载 HALCON 的是孙进程**；`controller` 返回的 `worker.pid` 是 shim。
这解释了为什么 `tasklist` 对 shim 的 Mem Usage 恒定 3.8 MB —— 内存要看叶子进程。
`taskkill /T` 覆盖整棵树，因此清理仍然正确（已实测）。

### 3.3 T9-3 DynOffset 12→5 枚、5→16 枚、面积与中心 —— PASS

**独立重算**（`tmp/m9-qa-logs/independent_recompute.py`，只 `import halcon`，
**不 import 任何 `halcon_mcp`**，按脚本里的算子序列自己搭流水线）：

| DynOffset | 枚数 | 面积范围 | 首枚中心 (Row, Column) |
|---|---|---|---|
| 12 | **5** | 1564–1702 | (49.5735294117647, 90.98529411764706) |
| 5 | **16** | 1592–1740 | (49.35601458080195, 90.79283110571082) |

产品结果 `t93-run-12.json` / `t93-run-5.json` 与独立重算的**逐元素比对全部相等**：

```
T9-3 比对（compare_t93.py）
  DynOffset=12: count/area/row/column 四路 equal = true，长度 5
  DynOffset=5 : count/area/row/column 四路 equal = true，长度 16
  all_equal = true
```

- 全部数值来自 HALCON 真实返回（`area_center` 输出），不是目测或截图推断。
- 常量改写：`constants_applied.DynOffset = {previous_literal: '5', new_literal: '12'}`；
  `isolated_copy=true`；`script_sha256=0176a1706541`（原文件不变）而
  `executed_script_sha256=2c30aa8e8a6e`（隔离副本），`isolated_copy` 文件位于
  `<run_dir>/detect_coins.hdev`，**不在** `halcon test/`。
- Procedure 路径独立复核：用产品 writer 生成 `.hdvp`（`Image` iconic 输入 +
  `DynOffset` 控制输入 → `Count/Areas/Rows/Cols`），经 `RuntimeController.run`
  传 `parameters` + `iconic_inputs`，得 `Count=[5]` / `Areas` 5 项 / `Rows`、`Cols`
  与独立重算一致；`mode=procedure`、`applied_parameters={"DynOffset":12}`。
- 纯控制参数的 Procedure（无图标输入）走 **CLI** 也验证通过：
  `--param DynOffset=21` → `Doubled=[42]`、`Seq=[1,2,3]`。

### 3.4 T9-4 Runtime MCP 三工具、stdout 纯协议、旧七工具只读 —— PASS

自建最小 stdio JSON-RPC 客户端（`tmp/m9-qa-logs/qa_t94_runtime_mcp.py`），
**不复用**项目测试代码：

| 项 | 实测 |
|---|---|
| `initialize` | `serverInfo={name:"halcon-runtime", version:"0.1.0"}`，`protocolVersion=2025-06-18`，instructions 正常 |
| `tools/list` | 恰 3 个：`validate_hdevelop`(必填 path)、`run_hdevelop`(必填 path)、`get_run_variables`(必填 run_id) |
| `tools/call` validate | `status=ok`、`halcon_version=24.11.1.0`、`script_sha256` 与原文件一致 |
| `tools/call` run（`constants={DynOffset:12}`） | `ok=true`、`isolated_copy=true`、`source_unchanged=true`、`CoinCount=[5]`、`Area` 5 项 |
| `tools/call` get_run_variables（分页） | `limit=2, offset=1` → `items=[1673,1702]`、`truncated=true`、`available_from_record=true`、`source="run_record"` |
| stdout 纯协议 | 整段会话 **6 行 stdout，全部可 `json.loads`**，非 JSON 行 = `[]`；诊断 `[halcon-runtime] ...` 只在 stderr |
| 未启用执行 | `HALCON_MCP_RUNTIME_PYTHON` 指向不存在的解释器：服务仍启动，3 个工具均 `ok=false, error.code="runtime_disabled"`，stdout **5/5 行纯 JSON** |
| 授权工作目录 | 根设为 `halcon test`：根内脚本 `ok`，根外脚本 `invalid_argument`「脚本不在授权工作目录内」 |
| 旧七工具只读 | 知识 MCP `tools/list` 恰 7 个（`search_knowledge`、`get_operator`、`search_examples`、`read_example`、`get_guide_links`、`read_guide_section`、`halcon_usage_guide`），无任何 runtime 工具；stdout 3/3 行纯 JSON |
| 服务退出后清理 | 关闭 stdin 让 Runtime MCP 自然退出（rc=0），2 s 与 7 s 后 Worker 进程树均已不存在 |

知识库内容检索在本机返回 `unavailable`（`data/knowledge.db` 不存在，需 `index update`）——
这是**环境状态**，不是 M9 改动导致；`halcon_usage_guide` 这类内置内容工具仍正常返回。

### 3.5 G9 —— 达成

`tools/call` 一次往返即得到：真实控制变量数值（`CoinCount=[5]`、`Area`/`Row`/`Column`
逐项）、`run_id`、`halcon_version`、脚本与输入 SHA-256、`duration_ms`；
失败时得到 `kind` + `body_line`/`physical_line` + HALCON 原始消息。
全程不依赖 FastCtx，也不依赖任何外部知识工具。

---

## 4. 补充核对（范围外但影响可用性）

### 4.1 常量改写边界（隔离副本）

自建 `const_edges.hdev`（`Loop := 1` 首次赋值、循环内 `Loop := 7` 再赋值、
`Ratio := 0.5`、`Label := 'abc'`、`Flag := false`）：

| 输入 | 实测 |
|---|---|
| `Loop=99` | 只改首次（`body_index=7`），循环内保留 7 → 最终 `Loop=[7]`；`skipped` 说明「已改写首次赋值，后续同名赋值保持不变」 |
| `Ratio=0.25` | 改写成功 → `Ratio=[0.25]` |
| `Label=xyz` | 渲染为 `'xyz'` → `Label=['xyz']` |
| `Flag=true` | **拒绝**：`skipped={"Flag": "右侧不是字面量，拒绝改写: false"}` |
| 源文件 | `source_unchanged=true`，原件字节不变 |

`Flag` 的行为是**有意的保守设计**（HDevelop 布尔以 `true/false` 表示，当前
`_literal_looks_typed` 只认数字/字符串），但拒绝原因写成「右侧不是字面量」在语义上
不准确（`false` 确实是字面量），属于 P3 措辞问题，见 §6。

### 4.2 Tuple 摘要/分页/截断

| 场景 | 实测 |
|---|---|
| `Big := [1:1000]`，`summary limit=5` | `length=1000`、`returned=5`、`items=[1..5]`、`truncated=true`、`next_offset=5` |
| 同上 `items offset=14 limit=4`（16 元素） | `returned=2`、`items=[1697,1650]`、`truncated=false` |
| `items offset=16 limit=4` | `returned=0`、`items=[]`、`available_from_record=true` |
| `get_run_variables offset=99` | `returned=0`、`truncated=false`、**`available_from_record=false`** + note「本 run 只保存了 16 个采样值…请重新运行并提高 sample.limit」 |
| `limit` 上限 | `summarize_values(limit=1000)` 夹取到 **500**（`MAX_SAMPLE_LIMIT`） |
| 请求不存在的变量名 | `variables={}`、`missing=["NotRequested"]` + `missing_note` |
| 未知 run_id | `ok=false, error.code="not_found"` |

**注意（P3）**：`mode=summary` 时 `offset` 被忽略（`summarize_values` 用 `values[:limit]`
而非 `values[offset:offset+limit]`），但 `get_run_variables` 的 `_resample` 在 summary 模式下
同样忽略 `offset` 却仍把它回显在 `offset` 字段里 —— 即「传了 offset 但不生效」。
本次只作为观察记录，未判 FAIL（默认 mode 与文档都不引导这种用法），见 §6。

### 4.3 N1 复核（`dev_close_window` 真关）

复跑开发方探针（`scripts/probe_m9_n1_window.py`，只改 `--json` 输出路径）：

```
[PASS] keep  手臂（只记录）: delta=252752 KB
[PASS] close 手臂（真关）  : delta=36 KB closed=51
[PASS] handle 手臂          : HALCON error #2454: HALCON handle was already cleared
```

另做**独立**内存测量（`qa_window_mem2.py`，按 Worker 叶子进程计）：
连续 60 次真实执行 `detect_coins`，叶子进程工作集
`267524 KB → 268120 KB`（**+596 KB，60 次**，每次 `dev_closed_windows=1`），
不随执行次数线性增长。M8 验收提出的 N1（P2）**确认已修复**。

### 4.4 失败后读 iconic 的行为

`detect_coins` 失败路径与 `read_image` 失败路径的 `failure.process_alive` 均为 `true`，
且失败后 Worker 仍可继续服务下一个作业（本报告所有 T9-1 失败用例与后续成功用例
在**同一个 Worker 会话**内交错完成）。未出现 M8 记录过的 `access violation`。

---

## 5. 回归与静态检查（本轮实际执行）

| 项 | 命令 | 结果 |
|---|---|---|
| 全量自检 | `bash scripts/check.sh` | `ALL CHECKS PASSED`（deps / ruff / mypy / gate-self-test / pytest / mcp-sdk / cli），`CHECK_EXIT=0` |
| pytest（无绑定） | `.venv/Scripts/python.exe -m pytest -q` | **487 passed, 4 skipped**（4 项 skip 均因 `No module named 'halcon'`） |
| pytest（带绑定） | `PYTHONPATH=.venv-runtime/Lib/site-packages .venv/Scripts/python.exe -m pytest -q` | **502 passed** |
| ruff | `.venv/Scripts/ruff.exe check src tests scripts packaging` | `All checks passed!` |
| mypy | `.venv/Scripts/mypy.exe` | `Success: no issues found in 34 source files` |
| 开发方 e2e 复跑 | `.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py --workdir tmp/m9-qa-logs/e2e-work --json tmp/m9-qa-logs/e2e-repro.json` | **PASS 20 / FAIL 0 / SKIP 0**，`EXIT=0`（仅换 workdir，未改参数） |

**关于开发方记录的偶发失败**：`M9-development.md` §5 提到
`tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`
约 1/20 概率失败。本轮全量跑 3 次（check.sh 内 1 次、无绑定 1 次、带绑定 1 次）
外加单独循环 10 次，**均通过，未复现**。该用例与 M9 改动无关（`git diff` 显示
`src/halcon_mcp/knowledge/` 与 `tests/test_index_publish.py` 与 HEAD 一致），
**不阻塞放行**；但其时序竞态是既有隐患，建议 M10 前修掉。

---

## 6. 风险与缺陷清单（非阻塞）

| # | 级别 | 位置 | 问题 | 影响 | 建议 |
|---|---|---|---|---|---|
| D1 | **P2** | `server/runtime_mcp_server.py:118` `run_hdevelop` 签名 | **MCP 侧没有 `iconic_inputs` 参数**，但 `docs/runtime-mcp-interface.md` §2.2 明确列出该输入，并称「`iconic_inputs` 直接送入 `HDevProcedureCall`」 | 纯 MCP 客户端无法给 Procedure 传图；实测 `.hdvp` 走 MCP 必然 `input_not_initialized (#21060)`。CLI 也没有对应开关（`--param` 只覆盖控制参数）。**AGENT 通过 MCP 无法使用带 Image 输入的 Procedure**，只能靠 `main` 程序 | 二选一：把 `iconic_inputs` 加进 MCP schema + CLI（`--iconic NAME=PATH`），或把文档改成「仅 Python API 可用」。当前文档与实现不一致必须消除 |
| D2 | **P2** | `server/runtime_mcp_server.py:172` `serve()` | `create_server(ctx).run("stdio")` 之后**没有 `ctx.controller.close()`**；正常退出时依赖进程终止回收 | 实测正常退出/关闭 stdin 时 Worker 树确实消失（rc=0，2 s/7 s 后均无进程）；但「服务被单独强杀（不加 `/T`）」时，Worker 会在**作业跑完前一直存活**（实测 t+10 s 仍在，t+25 s 作业结束后自行退出）。作业本身有时限，故不会永久泄漏；仍属资源回收不严谨 | `serve()` 用 `try/finally` 关闭 controller；或让 Worker 感知 stdin EOF 后主动退出 |
| D3 | P3 | `runtime/contract.py:496-518` `rewrite_constants` | `applied[...]["body_index"] = position + 1` 实际是**XML 物理行号**（`detect_coins.hdev` 得 23，而该行是第 18 个 body 节点） | 与 `failure.body_line`（body 节点序号）语义不同却同名 `body`，容易混淆；开发方自测报告也把它当作 body 索引记录 | 改名为 `xml_line` / `physical_line`，或按 `body_nodes()` 换算成节点序号 |
| D4 | P3 | `runtime/contract.py:350` `summarize_values` | `mode=summary` 忽略 `offset`，但 `get_run_variables._resample` 在 summary 下仍回显传入的 `offset` | 「传了但不生效」的静默行为；分页语义在两种 mode 下不一致 | summary 忽略 offset 时在结果里显式 `"offset_ignored": true`，或统一为 `values[offset:offset+limit]` |
| D5 | P3 | `runtime/contract.py:458` `_literal_looks_typed` | HDevelop 布尔字面量 `true/false` 被判为「不是字面量」 | `--constant Flag=true` 被拒绝，提示语「右侧不是字面量，拒绝改写: false」不准确 | 把 `true|false` 纳入字面量判定，或改成「仅支持数字/字符串字面量」 |
| D6 | P3 | `validate_hdevelop` 输出 | 失败时顶层 `kind` 恒为 `null`（`kind` 只在成功路径填 `hdev/hdvp`），失败归因只在 `failure.kind` | 顶层 `kind` 在成功/失败时语义不同；Agent 若只看顶层会漏掉文件类型 | 失败时也填 `kind`（文件类型），或重命名为 `file_kind` 并在文档中说明 |
| D7 | P3 | `runtime/controller.py:645` | 超时/取消时把 `worker_info["partial_result_keys"]` 写进结果，但 `result` 未被消费 | 纯诊断字段，无功能影响 | 可保留；若要暴露应写进 `run.json` 供事后分析 |

**无 FAIL 项。** D1/D2 为 P2：D1 是**文档与实现的接口契约不一致**（影响 MCP 客户端的
Procedure 能力），D2 是**非常规终止路径的资源回收**（作业结束会自愈）。两者都不改变
T9-1～T9-4 与 G9 的结论，但建议在 M10 开工前修掉 D1（会阻塞 M10 的 Region×Image 关联统计
场景——那同样需要给 Procedure 传 Image）。

**已知边界（沿用开发方声明，本轮未反驳）**：非 24.11 HALCON、非 Windows 平台、
真实授权失败样本、多 Worker 并发（进程级 singleton，当前串行）——均为 **UNVERIFIED**，
本轮未扩大验证范围。`--allow-root` 是路径边界而非安全沙箱（Worker 以当前用户身份运行）。
`inputs[]` 为 best-effort 静态发现（路径来自变量时不会列出）。这些边界在
`docs/runtime-mcp-interface.md` 与 `docs/decisions.md` 中已如实声明，**未发现夸大**。

---

## 7. 证据索引（`tmp/m9-qa-logs/`）

| 文件 | 内容 |
|---|---|
| `t91-validate-ok.json` / `t91-validate-fake.json` / `t91-validate-syntax.json` | T9-1 三态加载 |
| `t91-run-missing-image.json` / `t91-run-empty.json` / `t91-runtime-error.json` | T9-1 缺图片、空 Tuple + 缺变量、执行期异常 |
| `t92-lifecycle.json` | 超时 124 / 取消 130 / 两次重启 / close 无残留 |
| `t92b-crash.json` | 进程树孙进程杀灭、外部杀 Worker → `worker_crashed/-1`、恢复 |
| `t92c-tree.json` | 超时/取消后立即的全机 Worker 扫描（均为空） |
| `t92d-server-exit.json` | Runtime MCP 自然退出后 Worker 清理 |
| `t92e-orphan.json` / `t92f-orphan.json` / `t92g-orphan.json` | 服务进程被强杀时的孤儿窗口取证（D2） |
| `t93-run-12.json` / `t93-run-5.json` / `t93-compare.json` | T9-3 产品结果与独立重算逐元素比对 |
| `independent-recompute.json` / `independent_recompute.py` | **不 import 产品代码**的 HALCON 独立重算 |
| `t93-procedure3.json` / `t93-const-edges.json` / `t93-runvars.json` / `t93-get-run-variables.json` | Procedure 路径、常量改写边界、Tuple 分页 |
| `t94-runtime-mcp.json` / `t94-runtime-stdout.raw` | T9-4 三工具全链路 + stdout 原文（逐行可解析） |
| `t94b-compat.json` / `t94-iconic-contract.json` / `t94-noallowroot.json` | runtime_disabled、授权根边界、旧七工具只读、`iconic_inputs` 契约落差（D1） |
| `t9-n1-window-mem.json` / `n1-repro.log` / `n1-repro.json` | N1 三臂复跑与 60 次内存曲线 |
| `check-sh.txt` / `pytest-plain.txt` / `pytest-with-halcon.txt` / `ruff.txt` / `mypy.txt` | 回归与静态检查原始输出 |
| `e2e-repro.log` / `e2e-repro.json` | 开发方 e2e 脚本独立复跑（PASS 20/FAIL 0/SKIP 0） |
| `final-hashes.json` | 验收结束时的原始资料哈希 |

所有探针脚本（`qa_*.py`、`compare_t93.py`、`independent_recompute.py`、
`make_hdvp_fixture.py`）均由本验收方新写，**未修改**产品源码/测试/脚本/配置。

---

## 8. 放行结论

**M9 通过独立验收，放行 M10。**

- T9-1 / T9-2 / T9-3 / T9-4 与 G9 全部取得真实 HALCON 24.11.1.0 证据，
  且 T9-3 的数值经**绕过产品代码的独立重算**逐元素确认。
- 接口契约、stdout 纯协议、旧七工具只读、原始文件哈希不变均独立验证通过。
- 无 FAIL。D1（MCP 缺 `iconic_inputs`，文档却声称支持）与 D2（服务强杀时的
  资源回收窗口）建议在 M10 动工前处理；D1 尤其会直接影响 M10 的
  Region × Image 关联统计能力。其余 5 条为 P3 措辞/命名/一致性改进。
- 开发方自测报告 `M9-development.md` 与入库证据
  （`M9-e2e-log.txt`、`M9-e2e-evidence.json`）在关键数值与结论上**与本次独立结果一致**，
  未发现夸大或遗漏失败项；其标记为 UNVERIFIED 的边界（授权失败、非 Windows、
  并发）本验收方**同样无法验证**，维持 UNVERIFIED。

