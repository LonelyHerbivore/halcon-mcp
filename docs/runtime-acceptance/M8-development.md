# M8 开发与验收报告：Python HDevEngine 可行性探针

- 阶段：M8（P0，技术前置门禁）
- 依据：`docs/agent-runtime-development-plan-v0.2.md` §1「M8 — Python HDevEngine 可行性探针（技术前置门禁）」
- 范围：仅 T8-1 / T8-2 / T8-3 / T8-4 与 **G8**；不实现 M9+ 的执行服务、Inspector、Viewport
- 日期：2026-10-24
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12.10 / HALCON 24.11.1.0
  （`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`，`bin\x64-win64` 在 PATH 中）
- 结论：**T8-1 / T8-2 / T8-4 通过，T8-3 的 8 类失败归因通过、授权一项 UNVERIFIED，
  G8 达成**——Python 真实取到控制变量与 Iconic Object，HDevEngine 可以作主路线。
  另有两条会直接影响 M9 设计的实测事实（失败后读 iconic 会触发原生访问违例、dev_*
  必须全量注册替代实现）写在 §5。
- 修订：**v2（2026-10-24，M8 修复轮）**。独立验收（`M8-acceptance.md`）提出 D1–D4，
  本轮逐条修复并补齐可复现证据，见 §9。

---

## 1. 本次做了什么

M8 的产出只有三类：**探针代码**、**纯逻辑单测**、**真实 HALCON 日志与证据**。没有任何
执行服务、没有新增 MCP 工具、知识 MCP 仍是七工具只读。

### 1.1 新增代码

| 文件 | 作用 |
|---|---|
| `src/halcon_mcp/runtime/__init__.py` | Runtime 包说明：与只读知识 MCP 进程/权限分离；M8 只做事实采集，不做执行服务 |
| `src/halcon_mcp/runtime/probes.py` | 探针主体：状态词汇表（PASS/FAIL/SKIP/UNVERIFIED）、失败归因 `classify_failure`、绑定信息采集、由 M7 生成器产出的探针资产、Procedure 调用探针、Program 调用探针、8 类失败探针、`dev_*` 替代实现（17 个方法全覆盖）、官方示例回归、路径解析探针 |
| `src/halcon_mcp/runtime/worker_isolation.py` | T8-4：同进程 singleton 取证、跨进程 Worker 取证与结论判定；D3 原生崩溃语义、D4 procedure 计数 |
| `src/halcon_mcp/runtime/worker_probe.py` | Worker 子进程入口（`set` / `observe` / `count` / `post_failure` 四种角色），可人工复现 |
| `scripts/probe_m8_hdevengine.py` | 可复现的探针入口：逐项打印 PASS/FAIL/SKIP/UNVERIFIED，写 JSON 证据，退出码 0/1 |

### 1.2 新增测试

| 文件 | 作用 |
|---|---|
| `tests/test_runtime_probes.py` | 31 项（29 纯逻辑 + 2 需 HALCON 自动跳过）：状态词汇表、`ProbeResult` 契约、18 条归因规则（每条对应一条本机实测错误消息，新增 #5 `dev_clear_window`）、缺包时必须抛 `ProbeUnavailable`（→ SKIP 而非崩溃）、探针资产必须由 M7 生成器产出且接口签名正确、"错误 HDevelop 程序"必须真的是纯文本、**`dev_*` 静态覆盖完整（D2）**、官方示例清单非空且唯一 |

### 1.3 只改了一处工程配置

- `.gitignore`：新增 `.venv-runtime/`。该环境装第三方轮子，绝不入库。
- **未改动**：`pyproject.toml`、`uv.lock`、知识 MCP 七工具、HALCON 安装目录、用户原始图像、
  系统环境变量、ACL/SID、Setup、Codex/Claude 配置。探针产物全部落在 `tmp/`（已忽略）。

### 1.4 与「独立 Runtime 虚拟环境」的落地方式

```text
D:\Halcon MCP\.venv-runtime\        # 项目内、被 .gitignore 忽略、21 MB
    Scripts\python.exe              # Python 3.12.10
    Lib\site-packages\halcon\       # mvtec-halcon==24111.0.0（纯 Python 绑定，无 DLL）
D:\Halcon MCP\.venv\                # 知识 MCP 开发环境，未安装 halcon
```

- 绑定版本与 HALCON 匹配：包内 `halcon/meta.py` 声明 `halcon_version = '24.11.1'`，
  运行期 `get_system_s('file_version')` 返回 `24.11.1.0`，两者一致。
- **未向项目夹带 MVTec DLL**：`find .venv-runtime -iname "*.dll"` 无结果；轮子本身 500 KB
  纯 Python，DLL 一律从本机 HALCON 安装目录的 PATH 解析。
- 知识 MCP 的 `uv.lock` / `pyproject.toml` 完全未改（`git status` 无这两项，`uv lock --check`
  通过）。

---

## 2. 可复现命令与退出码

所有命令在 `D:\Halcon MCP` 下、Git Bash 中执行。

```sh
# 0) 一次性准备（已完成，记录以备复现）
python -m venv .venv-runtime
.venv-runtime/Scripts/python.exe -m pip install --no-input "mvtec-halcon==24111.0.0"
#   -> Successfully installed mvtec-halcon-24111.0.0

# 1) 真实 HALCON 探针（必须用装了绑定的 Runtime venv）
.venv-runtime/Scripts/python.exe scripts/probe_m8_hdevengine.py \
    --workdir "tmp/m8" --json "tmp/m8/m8-probe.json"
#   -> exit=0，PASS 11 / UNVERIFIED 1（v2 新增 T8-2c/2d/2e 三项回归）
#   入库证据（v2 已刷新）：docs/runtime-acceptance/M8-hdevengine-probe-log.txt
#                          docs/runtime-acceptance/M8-hdevengine-evidence.json

# 2) 缺绑定时的降级行为（系统 Python 未装 mvtec-halcon）
"C:/Users/asus/AppData/Local/Programs/Python/Python312/python.exe" \
    scripts/probe_m8_hdevengine.py --workdir "tmp/m8/skipcheck"
#   -> [SKIP] T8-0 绑定可用性；exit=0（SKIP 不算失败，也绝不冒充 PASS）

# 3) 纯逻辑单测（知识 MCP 开发环境，不需要 HALCON）
.venv/Scripts/python.exe -m pytest tests/test_runtime_probes.py -q      # -> 29 passed, 2 skipped
.venv/Scripts/python.exe -m pytest -q                                  # -> 354 passed, 2 skipped
.venv/Scripts/ruff.exe check src tests scripts packaging               # -> All checks passed!
.venv/Scripts/mypy.exe                                                 # -> no issues in 29 files

# 4) 让那 2 条需要绑定的用例真的跑起来（不新增依赖，只借用 Runtime 的 site-packages）
PYTHONPATH=".venv-runtime/Lib/site-packages" \
    .venv/Scripts/python.exe -m pytest tests/test_runtime_probes.py -q  # -> 31 passed
```

`uv lock --check` 通过；`uv sync --locked --extra dev --check --offline` 返回 `Would make no changes`。

---

## 3. 环境事实（T8-0）

| 项 | 实测值 | 说明 |
|---|---|---|
| Python | 3.12.10 | 官方轮子 `Requires-Python: >=3.8`，3.12 可用 |
| 绑定 | `mvtec-halcon==24111.0.0` | `pip show` 确认安装在 `.venv-runtime` |
| 绑定的 HALCON 版本声明 | `24.11.1` / compat `24.11.1` | `halcon/meta.py` |
| 运行期 HALCON | `version=24.11`，`file_version=24.11.1.0` | `get_system_s` |
| 安装根 | `F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`（edition `steady`） | `get_system_s('halcon_dir')` |
| `get_system_s('license')` | `''`（空串） | 见 §4.3，**不足以断言授权状态** |
| 库解析方式 | 只走 `PATH`，**不认 HALCONROOT** | 见 §4.4 |

---

## 4. 逐项验收

### 4.1 T8-1 Procedure：Image 输入 + 控制输入 → Region / HTuple 输出 —— **PASS**

探针 procedure 由 M7 生成器产出（`m8_coin_stats.hdvp`，procedure 名 = 文件 stem），
接口为 `Image(iconic in)`、`MinArea/Offset(ctrl in)`、`Coins(iconic out)`、
`Count/Areas(ctrl out)`。`HDevProcedure.load_external` 加载，`HDevProcedureCall` 执行。

| 输入 | `Count`（Python 类型/值） | `Coins`（类型/对象数） | `Areas`（类型/长度/范围） |
|---|---|---|---|
| `MinArea=900, Offset=5` | `list` → `[16]` | `HObject` / 16，class=`region` | `list` / 16 / 1592–1740 |
| `MinArea=900, Offset=12` | `list` → `[5]` | `HObject` / 5 | `list` / 5 / 1564–1702 |

- **输出不是"看起来像"的占位值**：用独立算子路径重算 `area_center(Coins)`，得到的
  16 个面积与 procedure 输出的 `Areas` **逐元素完全相等**（`matches_recomputed=True`）。
- **控制输入真的生效**：`Offset` 从 5 改到 12，`Count` 从 16 变 5，与 v0.2 计划
  §M9 的 T9-3 预期（"初始 DynOffset=12 检出 5，最终 DynOffset=5 检出 16"）方向一致。
  这里只证明"参数确实传进了 procedure 并改变结果"，**不替 M9 验收 T9-3**。
- `dev_*` 完全不参与：本 procedure 只用算子，不依赖图形窗口。

### 4.2 T8-2 Program：直接执行 `detect_coins.hdev` 并按名读变量 —— **PASS**

`halcon test/detect_coins.hdev` **原文件未做任何修改**（未造副本、未改 `<l>`），
`HDevProgram` + `HDevProgramCall` 直接执行成功。

| 变量 | Python 类型 | 长度 | 值（真实） |
|---|---|---|---|
| `CoinCount` | `list` | 1 | `[16]` |
| `Area` | `list` | 16 | `[1646, 1714, 1690, 1636, 1740, 1624, 1695, 1674, 1740, 1601, 1634, 1673, 1641, 1592, 1697, 1650]` |
| `Row` | `list` | 16 | `[49.35601458080195, 56.35180863477246, 93.77988165680473, 96.24449877750611, …]` |
| `Column` | `list` | 16 | `[90.79283110571082, 212.89789964994165, 167.36863905325444, 110.6742053789731, …]` |
| `Message` | `list` | 1 | `['Coins: 16']` |
| `DynOffset` | `list` | 1 | `[5]` |
| `SelectedRegions` | `HObject` | 16 对象 | class 全为 `region` |
| `Image` | `HObject` | 1 对象 | class 为 `image` |

- `get_control_var_by_name` 与 `get_iconic_var_by_name` **在本机绑定上确实可用**（这是
  v0.2 计划 §0 点名要证明的点）。
- `Area` 16 项与 §4.1 Procedure 输出**逐项相同**，两套接口互证。
- 变量计数（用于 M9 的索引访问边界）：按名读之外，`get_control_var_by_index` 1 起、
  实际共 **18** 个控制变量；iconic 共 **9** 个对象变量；越界读取抛
  `HDevEngine error #4: … index of iconic variable out of range`（不会返回空值）。
- 未决语义（已记录，M9 需按此假设做兼容）：**从未执行过**的 `HDevProgramCall` 上按名读
  已声明变量返回**空 `list`**（`[]`），不是异常——见 §4.4 的跨进程证据。

### 4.3 T8-2b `dev_*`、License、Python 3.12、singleton —— 逐项

**(a) `dev_*` 在 HDevEngine 下不是"等价于 HDevelop 图形窗口"（PASS，有明确失败样本）**

未注册任何替代实现时，直接执行 `detect_coins.hdev`：

```text
HDevEngineError: HALCON error #1201: HALCON operator error
  in procedure: 'main' line: 64, set_tposition:
  Wrong type of control parameter 1
```

即 `dev_open_window` 返回的窗口句柄在 engine 里**不是可用的 HALCON 窗口**，随后
`set_tposition(WindowHandle, …)` 报参数类型错误；`dev_display`/`dev_set_color` 之类
不校验句柄的调用则会"静默成功"。注册 `HDevOperatorBase` 子类把 `dev_*` 映射到
"记录调用 + 不可见窗口"后，同一份文件**完整执行成功**，`CoinCount==16` 不变，
并记录到 9 次 dev 调用（`dev_close_window`、`dev_open_window(300,300)`、`dev_display`、
`dev_set_draw('margin')`、`dev_set_line_width(2)`、`dev_set_color('green')`、
`dev_display`、两次 `dev_set_color('yellow')`）。

**v2 修正（D2）：替代实现必须是"全量"的。** 初版 `RecordingDevOperators` 只实现了
16 个 `dev_*`，漏掉 `dev_clear_window`；基类按设计抛 `Exception('... not implemented')`，
HALCON 把它包成 **#5 `User defined error during execution`**。实测（本机 HALCON
官方示例库）含 `dev_clear_window` 的 `.hdev` 有 **371 / 1011** 个，风险面很大。

| 场景 | v1 实测 | v2 实测 |
|---|---|---|
| `Develop/dev_clear_window.hdev` | `#5`，第 7 行失败 | **执行成功**，记录到 2 次 `dev_clear_window` |
| 12 个官方示例（全部含 `dev_clear_window`） | 全部 `#5` | **12/12 执行成功**，无 `#5` |
| `HDevOperatorBase` 声明的 17 个方法 | 覆盖 16/17 | **覆盖 17/17**（`dev_operator_coverage().missing == []`） |

证据：`M8-hdevengine-evidence.json` → `T8-2b dev_* 行为.coverage` 与
`T8-2c 官方示例 dev_* 覆盖.results`（逐文件、逐错误码）。

结论：**M9 的执行 Worker 必须注册 `HDevOperatorBase` 实现，且必须覆盖基类声明的
全部 `dev_*`**，否则 Agent 交付的、带显示语句的 HDevelop 程序会在首个未覆盖算子上
失败；而 `dev_*` 的显示效果依然不能宣称等价于 HDevelop 图形窗口——Viewport 必须另做（M11）。

**(b) License —— UNVERIFIED（不是 PASS，也不是 FAIL）**

- 本机 `get_system_s('license')` 返回空串；`F:\…\license\` 里只有占位说明 `license.txt`，
  全盘搜索无 `license_*.dat`，`C:\ProgramData\MVTec\HALCON-24.11\` 为空目录，
  也没有 MVTec license 服务。
- 与此同时，本报告里**所有**算子调用（`read_image`、`mean_image`、`dyn_threshold`、
  `select_shape`、`area_center`、HDevEngine 全流程）都成功。
- 因此：**没有拿到任何"授权失败"的真实样本**，无法验证授权异常的归因规则。按验证纪律
  记 UNVERIFIED，不写 PASS。M9 必须在有真实授权故障的环境里补这一条（或改为
  "启动自检 → 明确报错"的可测形态），不得凭本报告推断"授权异常已处理"。

**(c) Python 3.12 —— 可用（PASS 的一部分）**

3.12.10 下导入、执行 HDevEngine、读写 HTuple/HObject 全部正常；官方轮子声明
`>=3.8`。未在 3.11 或其他 3.12 小版本上复验。

**(d) singleton 限制 —— 见 §4.4，结论为"同进程共享、跨进程隔离"**

**(e) 绑定返回类型（M9/M10 必须按此实现）**

- 控制变量统一返回 **Python `list`**，单值也是长度 1 的 list（没有 HTuple 包装类）。
- Iconic 返回 **`HObject`**；`count_obj` / `get_obj_class` 可直接用。
- **`*_s` 系列算子在多对象上会抛异常**：`area_center_s(SelectedRegions)` →
  `HTupleConversionError: Invalid tuple length: 16, expected single value`。
  多对象统计必须用非 `_s` 版本（`area_center`），返回 `tuple[list, list, list]`。
- `get_param_info(name, 'short')` / `get_info('short')` 在**参数级**一律报
  `access to unknown param docu slot`，即使 XML 里写了 `<parameter id="X"><short>…`；
  procedure 级 `get_info('short')` 返回 `['']`。`get_input_control_param_info(idx, 'sem_type')`
  可用（返回 `['']`）。**M9 不得依赖参数文档槽位做类型推导**，类型仍以实际
  `set_input_control_param_by_name` + 执行结果为准。

### 4.4 T8-3 失败探针：每种失败明确归因 —— 8 类 **PASS**，授权 **UNVERIFIED**

`classify_failure()` 的每条规则都来自下面这些真实异常（`error_code` 是绑定给出的
结构化字段，不是从字符串里猜的）：

| 触发方式 | 真实异常 | `error_code` | 归因 kind |
|---|---|---|---|
| 读不存在的控制变量 `M8_NotAVariable` | `HDevEngineError` | 4 | `variable_not_found` |
| 读不存在的 iconic 变量 `M8_NoImage` | `HDevEngineError` | 4 | `variable_not_found` |
| `HDevProgram` 指向不存在的文件 | `HDevEngineError` | 4 | `program_missing` |
| 纯文本改名 `.hdev` | `HDevEngineError` | 4 | `program_format` |
| Procedure 未设置输入 Image 就执行 | `HDevEngineError` | **21060** | `input_not_initialized` |
| `load_external('m8_no_such_procedure')` | `HDevEngineError` | 4 | `param_not_found`（procedure 不存在） |
| `set_input_control_param_by_name('M8_Nope', 1)` | `HDevEngineError` | 4 | `param_not_found`（参数不存在） |
| `MinArea` 传字符串 `'not-a-number'` | `HDevEngineError` | **1303** | `operator_param` |
| 按序号越界读 iconic（idx=99） | `HDevEngineError` | 4 | `variable_not_found` |

真实消息原文（供 M9 直接复用判断）：

```text
#4   In program 'm8_driver' no ctrl variable with name='M8_NotAVariable' in main procedure found
#4   In program 'm8_driver' no iconic variable with name='M8_NoImage' in main procedure found
#4   Unable to open file '…/m8_missing.hdev' for reading
#4   Reading of file '…/m8_not_xml.hdev' failed:
     The file is not a valid XML file.
     Parser error: Start tag expected, '<' not found
#21060 Iconic variable is not instantiated  in procedure: 'main' line: 1, m8_coin_stats:
       Iconic variable 'Image' is not instantiated (no value)
#4   No external procedure 'm8_no_such_procedure' found
#4   In procedure 'm8_coin_stats' access to unknown control input parameter: 'M8_Nope'
#1303 HALCON operator error  in procedure: 'm8_coin_stats' line: 8, select_shape:
      Wrong value of control parameter 3
```

安装/版本类失败（在**新进程**里触发，避免污染探针进程）：

| 场景 | 结果 | 退出码 |
|---|---|---|
| 缺包（系统 Python 无 `mvtec-halcon`） | `ModuleNotFoundError: No module named 'halcon'` | 1 |
| 缺 DLL（PATH 无 HALCON，`HALCONROOT` 仍设着） | `halcon.ffi.HError: Unable to find any HALCON library.` + 给出 `set PATH=%HALCONROOT%/bin/x64-win64;%PATH%` | 1 |
| 版本不匹配 | `halcon.ffi.HError: Incompatible HALCON library versions. Expected version 25.11.0 but found: 24.11.1.` + 给出应安装的 `mvtec-halcon==24111` | 1 |

> **版本不匹配这一条是"受控模拟"**：本机只有 24.11 一套完整安装（`F:\Halcon22` 下只有
> `DeepLearningTools`），因此用绑定自带的官方测试开关
> `_MVTEC_HALCON_PACKAGE_MOCK_VERSION=25.11.0` 让"包期望版本 ≠ 库实际版本"成立。
> 走的是绑定真实的版本校验代码路径（`ffi._halcon_version_check`），但不是"装错版本的
> 真实环境"。报告按此标注，不写成"已用错误的安装验证"。

补充事实（M9 需要的边界）：

- **库只从 PATH 解析，不认 `HALCONROOT`**：只设 `HALCONROOT`、PATH 里没有
  `…\bin\x64-win64` 时，导入直接失败。Worker 启动必须自己拼 PATH 或要求调用方传入，
  不能只依赖环境变量。
- **相对路径按进程 CWD 解析，可成功但不可靠（v2 修正 D1）**。初版写成"相对路径不可用"，
  这是错误归因。实测四象限（证据见 `T8-2d 路径解析边界`）：

  | 条件 | 结果 |
  |---|---|
  | 相对路径 + 目录存在 + CWD = 项目根 | **成功**（`set_procedure_path('tmp/m8/assets')` → `load_external` OK） |
  | 相对程序路径 + CWD = 项目根 | **成功**（`HDevProgram('halcon test/detect_coins.hdev')`） |
  | 同一相对路径，CWD 换到 `tmp/m8/cwd-probe` | **失败** `#4 No external procedure` |
  | 绝对路径，任意 CWD | **成功** |
  | 路径不存在（相对 / 绝对） | **都失败** `#4`，与"是否相对"无关 |

  **根因**：HALCON 在执行/装载 `.hdev` 时会**改变进程 CWD**（实测调用后
  `Path.cwd()` 从 `D:\Halcon MCP` 变成 `D:\Halcon MCP\halcon test`）。所以"先用
  相对路径装载了一个程序，再用相对路径加载 procedure"时，第二条必然失败——这正是
  初版看到的假象。归因必须拆成两条：`path_missing`（路径不存在）与
  `cwd_dependent_path`（相对路径受 CWD 影响），不能合并成"相对路径不可用"。
  M9 仍然**一律传绝对路径**，但理由是可复现性，而不是"HALCON 不解析相对路径"。

### 4.5 T8-4 Worker 重启配置复位、跨 Worker 不共享运行上下文 —— **PASS**

**(a) 同进程：多个 `HDevEngine` 对象共享同一份可变状态**

| 检查 | 结果 |
|---|---|
| 两个 `HDevEngine()` 是不同 Python 对象 | `True` |
| `first.set_attribute('ignore_invalid_lines','true')` 后 `second` 读到 | `1`（看到了） |
| `second.set_attribute('debug_port',60000)` 后 `first` 读到 | `60000`（看到了） |
| 复位后两者都回默认（`0` / `57786`） | 是 |
| **procedure 路径与已加载集合也共享**：清空 → 只给 `first` 设路径 → 加载 → `second` 也可见 → `first.unload_all_procedures()` → 两者都不可见 | `loaded_before_any_load={first:False, second:False}` → `after_load={True, True}` → `after_unload={False, False}` |

结论：**不能靠"多建一个 `HDevEngine` 对象"隔离会话**。会话隔离只能在进程级做（与
v0.2 计划"M9 初期单会话、进程级隔离"一致）。

**procedure 计数（v2 修正 D4）**：初版写"默认就有 **425** 个外部 procedure 已加载"，
数字错误——那是在同一进程里已经 `load_external` 过一次之后的观测值。干净进程实测：
**默认 424**，再加载 1 个变成 **425**（`T8-4 Worker 隔离.procedure_count`：
`loaded_before=424`、`loaded_after_load_external=425`、`delta=1`）。
`unload_all_procedures()` 会把 424 个官方 procedure 一并清掉，M9 要谨慎使用。

**(b) 跨进程：配置复位、运行上下文不共享**

| 证据 | Worker `set`（PID 31248 类） | Worker `observe`（另一 PID） |
|---|---|---|
| `ignore_invalid_lines` | `1` | `0`（默认） |
| `debug_port` | `60000` | `57786`（默认） |
| 执行 `detect_coins.hdev` 后的 `CoinCount` | `[16]` | 新建的 `HDevProgramCall` 未执行，读 `CoinCount` 得 **`[]`**（空，不是 `[16]`） |

判据 `cross_process_config_independent=True`、`restart_resets_config=True`、
`cross_process_context_shared=False`（即"上下文不共享"成立）。第二次 `observe`
（等同 Worker 重启）同样读到默认配置，证明**重启即复位**。

### 4.6 G8 判定 —— **PASS**

> 「Python 真实取到控制变量和 Iconic Object 才确认 HDevEngine 为主路线。」

支撑证据：§4.1（Procedure 三路输出 + 独立重算一致）、§4.2（Program 按名读到
`CoinCount=16`、`Area` 16 项、`SelectedRegions` 16 个 `region` 对象）。
因此 **HDevEngine 作为主路线成立**，`hrun` 数值模式保留为严格校验与故障退路，
无需修订对象观察路线。

---

## 5. 会改变 M9 设计的四条硬约束（必读）

1. **失败后禁止读 iconic（会触发原生访问违例），但进程不会崩**。`execute()` 抛异常
   之后（或 `call.reset()` 之后），对该 `HDevProgramCall` 调 `get_iconic_var_by_name`
   不是抛 `HDevEngineError`，而是 `OSError: exception: access violation reading
   0x0000000000000000`。**v2 修正 D3**：初版标题写"会崩进程"言过其实——实测抛出该
   异常后进程仍存活，`read_image` / `threshold` / 新建 `HDevEngine` 全部正常
   （`T8-2e 失败后读 iconic`，独立子进程取证，`process_survives=true`）。
   → M9 **必须在 execute 成功后立即抽取所需 iconic 引用**，失败路径只读控制变量/
   错误信息，绝不触碰 iconic；但不需要为此重启 Worker 进程。
2. **控制变量一律是 `list`**，单值也是长度 1 的 list；Iconic 是 `HObject`；
   多对象统计禁用 `*_s` 算子。
3. **`dev_*` 必须注册 `HDevOperatorBase` 实现，并覆盖基类声明的全部 17 个方法**，
   否则带显示语句的程序会在 `set_tposition`（#1201）或首个未覆盖算子（#5）处失败；
   注册后 `dev_*` 只是"被记录"，不等价于图形窗口，Viewport 仍需 M11 单独实现。
4. **DLL 只从 PATH 解析；路径一律传绝对路径**（理由是可复现性：HALCON 会改进程 CWD，
   相对路径时好时坏，见 §4.4 D1）。Worker 启动要做显式的环境自检（缺 DLL → 结构化报错），
   不要假设 `HALCONROOT` 足够。

---

## 6. 状态汇总

| 项 | 状态 | 证据位置 |
|---|---|---|
| T8-0 绑定可用性 | PASS | `M8-hdevengine-evidence.json` → `T8-0 绑定可用性` |
| T8-1 Procedure（Image/控制输入/Region/数值输出） | PASS | 同上 `T8-1 Procedure 调用`，含 `matches_recomputed: true` |
| T8-2 Program（CoinCount=16 / Area 16 / SelectedRegions 16） | PASS | 同上 `T8-2 Program 调用` |
| T8-2b `dev_*` 行为 | PASS | 同上 `T8-2b dev_* 行为`（含 `coverage.missing == []`） |
| T8-2c 官方示例 `dev_*` 覆盖（v2 新增） | PASS | 同上 `T8-2c 官方示例 dev_* 覆盖`（12/12，无 #5） |
| T8-2d 路径解析边界（v2 新增） | PASS | 同上 `T8-2d 路径解析边界` |
| T8-2e 失败后读 iconic（v2 新增） | PASS | 同上 `T8-2e 失败后读 iconic` |
| T8-3 失败归因（8 类） | PASS | 同上 `T8-3 失败归因` |
| T8-3b 缺包 / 缺 DLL / 版本不匹配 | PASS（版本不匹配为受控模拟） | 同上 `T8-3b 安装/版本类失败` |
| T8-3c 授权异常归因 | **UNVERIFIED** | 同上 `T8-3c 授权状态` |
| T8-4 Worker 隔离 | PASS | 同上 `T8-4 Worker 隔离`（含 procedure 路径共享证据） |
| G8 主路线 | PASS | 同上 `G8 主路线判定` |
| Python 3.12 兼容 | PASS（限本机 3.12.10） | 同 T8-0 |
| procedure 默认已加载数（D4） | PASS（424 → 加载 1 个后 425） | 同上 `T8-4 Worker 隔离` → `procedure_count` |
| 多版本/多平台 | **UNVERIFIED** | 只测了本机 24.11.1.0 / Windows x64 |

汇总（v2）：**PASS 11 / FAIL 0 / SKIP 0 / UNVERIFIED 1**（授权）。
v1 为 PASS 8 / UNVERIFIED 1；v2 新增的三项（T8-2c/2d/2e）全部 PASS。

---

## 7. 未做与不越界

- 未实现 M9 的 `run_hdevelop` / run_id / 对象引用 / 超时取消 / 子进程清理，也未新增
  任何 MCP 工具（知识 MCP 仍七工具、只读、不执行 `.hdev`）。
- 未实现 Inspector（M10）与 Viewport（M11），没有生成任何预览 PNG。
- 未修改 HALCON 安装目录、`halcon test/` 下的原始图像、系统环境变量、ACL/SID、
  Setup 工程、Codex/Claude 配置。
- 未把 `mvtec-halcon` 加进 `pyproject.toml` 依赖，也未改 `uv.lock`；`.venv-runtime`
  被 `.gitignore` 忽略。
- 探针中间产物（生成的 `.hdvp`、错误样例、`m8-probe.json`）都在 `tmp/m8/`，已被忽略；
  `docs/runtime-acceptance/` 只保留日志与证据两份可复现文件。

## 8. 建议（不在本次范围，留给 M9）

1. 用 `.venv-runtime` 做 M9 Worker 的**唯一**执行环境；知识 MCP 继续不装 `halcon`。
2. M9 的 Worker 启动自检固定为五步：导入绑定 → 校验 `file_version` 与包版本 →
   校验 PATH 可加载 DLL → 注册 `dev_*` 实现 → **核对 `dev_operator_coverage().missing == []`**。
3. 把 §5 第 1 条（失败后不读 iconic）写进 M9 的实现约束与测试，避免阶段后期才踩到原生崩溃。
4. Worker 内所有路径先 `Path.resolve()`；若调用方传相对路径，记录为
   `cwd_dependent_path` 而不是 `path_missing`。

---

## 9. 修复轮记录（v2，2026-10-24）

独立验收 `docs/runtime-acceptance/M8-acceptance.md` 给出 D1–D4 四项，本轮逐条修复：

| 编号 | 问题 | 修复 | 证据 |
|---|---|---|---|
| **D1** | 断言"相对路径不可用"，把「CWD 被 HALCON 改变」误归因为「不解析相对路径」 | 改文档为「相对路径按进程 CWD 解析，可成功但不可靠；Worker 一律传绝对路径」；新增 `run_path_resolution_probe`，把「路径不存在」与「CWD 依赖」拆成两条独立归因 | `T8-2d 路径解析边界`：`relative_at_original_cwd.ok=true`、`relative_after_chdir.error_code=4`、`relative_after_relative_program_load.error_code=4`、`cwd_changed_by_halcon=true`、`missing_dir_absolute.ok=false` |
| **D2** | `RecordingDevOperators` 漏实现 `dev_clear_window`（16/17），HALCON #5 | 补齐 `dev_clear_window`；把覆盖清单收敛为常量 `DEV_OPERATOR_NAMES`（17 项），`make_dev_operator_impl` 编译期校验漏项即 `TypeError`；新增 `dev_operator_coverage()` 运行期对照基类 | `T8-2b.coverage.missing=[]`；`T8-2c`：12 个含 `dev_clear_window` 的官方示例 **12/12 成功、无 #5**；单测 `test_recording_dev_operators_cover_every_declared_name` |
| **D3** | §5 标题"失败后读 iconic 会崩进程"言过其实 | 改为「失败后禁止读 iconic（会触发原生访问违例），但进程不会崩」；新增独立子进程探针证明进程存活 | `T8-2e 失败后读 iconic`：`all_reads_access_violation=true`、`process_survives=true`、`alive_threshold_count=1` |
| **D4** | "默认 425 个外部 procedure" 计数错误 | 改为 424（加载 1 个后 425）；新增干净子进程计数探针 | `T8-4.procedure_count`：`loaded_before=424`、`loaded_after_load_external=425`、`delta=1` |

**未改动**：七工具只读知识 MCP、`pyproject.toml`、`uv.lock`、HALCON 安装、`halcon test/` 原始资料、
ACL/SID/Setup/系统环境变量；未新增 MCP 工具，未实现任何 M9 执行服务。
