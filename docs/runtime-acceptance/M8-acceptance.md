# M8 独立验收报告（Worker B，全新会话）

- 阶段：M8 — P0「Python HDevEngine 可行性探针（技术前置门禁）」
- 被验收提交：`a1bf5eb`（`M8: Python HDevEngine 可行性探针与证据`）
- 参照但不采信：`docs/runtime-acceptance/M8-development.md`（Worker A 交付报告）
- 验收日期：2026-10-24
- 验收人：Worker B（独立 Claude Code 会话，未参与实现）
- 证据目录：`tmp/m8-qa-logs/`（`tmp/` 已被 `.gitignore` 忽略，证据不随提交入库）
- 执行环境：`D:\Halcon MCP\.venv-runtime\Scripts\python.exe`（Python 3.12.10）+ 本机 HALCON 24.11.1.0
- 红线遵守：未修改产品源码、测试源码、Runtime venv、HALCON 安装、`halcon test/` 原始资料；
  写入范围仅 `docs/runtime-acceptance/M8-acceptance.md` 与 `tmp/m8-qa-logs/`

---

## 0. 结论摘要

| 验收项 | 结论 | 独立证据 |
|---|---|---|
| **T8-0** 绑定/版本/环境 | **PASS** | 绑定 `24111.0.0`，运行库 `24.11.1.0`，包声明 `24.11.1`，三者一致 |
| **T8-1** Procedure（Image + 控制输入 → Region/数值） | **PASS** | B 自建 procedure：Offset 5→16 枚、12→5 枚；Area/Row/Col 三路输出与独立重算**逐元素相等** |
| **T8-2** 直接执行 detect_coins.hdev | **PASS** | `CoinCount=[16]`、`Area` 16 项（1592–1740）、`SelectedRegions` 16 个 `region`；面积/中心与重算一致 |
| **T8-2b** `dev_*` 行为 | **PASS（带限定）** | 未注册实现时在 `set_tposition` 处以 #1201 失败；注册替代实现后完整执行。**但替代实现本身覆盖不全**（见 D2） |
| **T8-3** 8 类失败归因 | **PASS** | 8 类真实异常，错误码 4/4/4/4/21060/4/4/1303，与报告逐条一致 |
| **T8-3b** 缺包 / 缺 DLL / 版本不匹配 | **PASS（版本不匹配为受控模拟）** | 三类均以真实新进程取证，退出码 1，消息可归因 |
| **T8-3c** 授权异常归因 | **UNVERIFIED** | 无授权失败样本；B 额外尝试清空 license 目录与伪造 LM_LICENSE_FILE，HALCON 仍全部可用 |
| **T8-4** 同进程 singleton / 跨进程隔离 | **PASS** | 同进程属性与 procedure 集合共享；跨进程配置复位为 `0`/`57786`，新 call 读到 `[]` 而非 `[16]` |
| **G8** HDevEngine 主路线 | **PASS** | 控制变量与 Iconic Object 均真实取到，且有独立重算互证 |
| **Python 3.12 兼容** | **PASS** | 3.12.10 实测通过（仅本机版本） |
| **旧七工具 / stdout 回归** | **PASS** | 真实 stdio 子进程：工具集合与 schema 逐项未变，stdout 纯净 |
| **全量回归** | **PASS** | `pytest 350 passed`、`ruff All checks passed`、`mypy 29 files no issues` |
| **工程隔离** | **PASS** | `pyproject.toml` / `uv.lock` 未改（`uv lock --check` 通过）；`.venv-runtime` 内 0 个 DLL |
| **M8 放行 M9** | **条件性放行** | 可行性结论成立；D1/D2 须作为 M9 开工约束修正，不推翻 G8 |

汇总（B 独立判定）：**PASS 11 / FAIL 0 / SKIP 0 / UNVERIFIED 1（授权）**，与 A 报告结论一致，
但发现 2 项中等问题与 3 项轻微偏差（§5）。

---

## 1. 复验环境（B 独立采集，非引用 A）

```bash
cd "D:/Halcon MCP"
git rev-parse --short HEAD                      # a1bf5eb
.venv-runtime/Scripts/python.exe -V             # Python 3.12.10
.venv/Scripts/python.exe -V                     # Python 3.12.10（产品 venv，无 halcon）
.venv/Scripts/python.exe -c "import halcon"     # ModuleNotFoundError（符合预期）
.venv-runtime/Scripts/python.exe -m pip show mvtec-halcon
#   Name: mvtec-halcon  Version: 24111.0.0  Location: D:\Halcon MCP\.venv-runtime\...
find .venv-runtime -iname "*.dll" | wc -l       # 0
du -sh .venv-runtime                            # 21M
```

HALCON 侧（由绑定自报，非环境变量推断）：

| 项 | 实测值 |
|---|---|
| `get_system_s('file_version')` | `24.11.1.0` |
| `get_system_s('halcon_dir')` | `F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady` |
| `halcon.meta.halcon_version` / `halcon_compat_version` | `24.11.1` / `24.11.1` |
| `get_system_s('license')` | `''`（空串） |

探针入口（`scripts/probe_m8_hdevengine.py`）B 亲自复跑：

```bash
.venv-runtime/Scripts/python.exe scripts/probe_m8_hdevengine.py \
    --workdir tmp/m8-qa-logs/probe-work --json tmp/m8-qa-logs/probe.json
# -> PASS 8 / UNVERIFIED 1，exit=0（与 A 的 8/1 完全一致）
```

**B 未直接采信该脚本的自判结论**：下文 T8-1/T8-2/T8-3/T8-4 均由 B 另写的独立探针
（`tmp/m8-qa-logs/qa_b_independent.py`、`qa_b_independent_env.py`）重新取证，
不复用被验收方的 `classify_failure` / `matches_recomputed` / `worker_isolation`。

---

## 2. T8-1 Procedure：Image 输入 + 控制输入 → Region / 数值输出 — **PASS**

B 用产品 M7 生成器（只读调用 `render_procedure` / `write_source`）自建 `qa_b_coin_stats.hdvp`，
接口 `Image(iconic in)`、`MinArea/Offset(ctrl in)`、`Coins(iconic out)`、`Count/Areas/Rows/Cols(ctrl out)`。
输入图 `halcon test/test img.png`：`300×300`、类型 `byte`。

| 输入 | `Count`（类型/值） | `Coins`（类型/对象数） | `Areas`（类型/长度/范围） |
|---|---|---|---|
| `MinArea=900, Offset=5` | `list` / `[16]` | `HObject` / 16 | `list` / 16 / 1592–1740 |
| `MinArea=900, Offset=12` | `list` / `[5]` | `HObject` / 5 | `list` / 5 / 1564–1702 |

独立重算（B 自己把输出的 `Coins` 交给 `area_center` 再算一遍，而不是比对 procedure 返回值）：

| 检查 | Offset=5 | Offset=12 |
|---|---|---|
| `Areas` 与重算 `area_center` 逐元素相等 | ✅ | ✅ |
| `Rows` 逐元素相等 | ✅ | ✅ |
| `Cols` 逐元素相等 | ✅ | ✅ |

- 数值与 A 报告 §4.1 表格完全一致（16/5 枚、1592–1740 / 1564–1702）。
- 控制输入确实生效（`Offset` 改变结果），但**这不等于验收 M9 的 T9-3**——该结论仅说明参数能穿透到 procedure。
- `Coins` 为 16 个 `region` 对象；`*_s` 多对象算子不可用的限制 B 另行复现（见 §5 D-附）。

## 3. T8-2 直接执行 `detect_coins.hdev` — **PASS**

`halcon test/detect_coins.hdev` 原文件**未做任何改动**（B 未造副本、未改 `<l>`）。

| 变量 | 类型 | 长度 | 值 |
|---|---|---|---|
| `CoinCount` | `list` | 1 | `[16]` |
| `Area` | `list` | 16 | `[1646, 1714, 1690, 1636, 1740, 1624, 1695, 1674, 1740, 1601, 1634, 1673, 1641, 1592, 1697, 1650]` |
| `Row` / `Column` | `list` | 16 / 16 | 与 `Area` 同序中心坐标 |
| `Message` | `list` | 1 | `['Coins: 16']` |
| `DynOffset` | `list` | 1 | `[5]` |
| `SelectedRegions` | `HObject` | 16 对象 | class 全为 `region` |
| `Image` | `HObject` | 1 对象 | class 为 `image` |

- 与提交内证据 `M8-hdevengine-evidence.json` 的 `Area` 数组**逐项完全相等**（B 逐元素比对）。
- **独立重算**：对 `SelectedRegions` 调 `area_center`，得到的面积/行/列与程序的 `Area`/`Row`/`Column`
  三路**全部逐元素相等**（`recomputed_equals_area/row/col = true`）。这一条是 A 报告没有做的额外交叉验证，
  用于排除"程序输出的数值与实际 Region 不对应"。
- 变量计数（B 循环索引实测）：**控制变量 18 个、iconic 变量 9 个**（与 A 报告一致）；
  索引访问 1 起（`ctrl_1 = ['D:/Halcon MCP/halcon test/test img.png']`）；
  越界 `get_iconic_var_by_index(99)` 抛 `HDevEngine error #4: … index of iconic variable out of range: idx=99`。
- 未执行过的 `HDevProgramCall` 上按名读已声明变量返回 `[]`（见 §7 跨进程证据），B 复现一致。

## 4. T8-2b `dev_*` 在 HDevEngine 下的真实行为 — **PASS（带限定）**

**(a) 不注册替代实现 → 按报告描述失败**

B 独立执行（自建 `HDevOperatorBase` 子类，不复用 A 的实现）：

```text
HDevEngineError: HALCON error #1201: HALCON operator error
  in procedure: 'main' line: 64, set_tposition: Wrong type of control parameter 1
```

`error_code=1201`，触发点与行号与报告一致。

**(b) 注册替代实现 → 完整执行，`CoinCount` 不变**

B 自建的实现记录到 9 次 dev 调用：
`dev_close_window, dev_open_window, dev_display, dev_set_draw, dev_set_line_width,
dev_set_color, dev_display, dev_set_color, dev_set_color` — 与报告 §4.3(a) 完全相同，
`CoinCount` 仍为 `[16]`。

**(c) 限定：A 的替代实现并非"全量"** —— 见 §5 D2。B 用被验收方的
`RecordingDevOperators` + `make_dev_operator_impl` 实测：

| `dev_*` 算子 | 结果 |
|---|---|
| `dev_open_window` / `dev_close_window` / `dev_set_window` / `dev_get_window` | OK |
| `dev_display_obj` 系列（`dev_display`） | OK（detect_coins 场景） |
| `dev_set_draw` / `dev_set_color` / `dev_set_line_width` / `dev_set_part` | OK |
| `dev_set_lut` / `dev_disp_text` / `dev_set_paint` / `dev_set_shape` / `dev_set_colored` / `dev_set_contour_style` / `dev_set_window_extents` | OK |
| **`dev_clear_window`** | **FAIL**（`User defined error … #5: Operator failed`） |

`HDevOperatorBase` 声明了 `dev_clear_window`，而 `RecordingDevOperators` 未实现它，
基类按设计抛 `Exception('dev_clear_window is not implemented')` → HALCON 包成 #5。
本机官方示例库中包含 `dev_clear_window` 的 `.hdev` 有 **371 个**，覆盖面风险不低。

## 5. T8-3 失败归因 — **8 类 PASS，授权 UNVERIFIED**

B 独立触发（每个用例独立捕获，异常类型与 `error_code` 由绑定给出，不从字符串猜测）：

| 触发方式 | 异常类型 | `error_code` | 消息要点（B 实测原文摘要） |
|---|---|---|---|
| 读不存在的控制变量 | `halcon.hdevengine.HDevEngineError` | 4 | `no ctrl variable with name='QA_B_NotHere' in main procedure found` |
| 读不存在的 iconic 变量 | `HDevEngineError` | 4 | `no iconic variable with name='QA_B_NoImage'` |
| `HDevProgram` 指向不存在文件 | `HDevEngineError` | 4 | `Unable to open file '…/qa_b_absent.hdev' for reading` |
| 纯文本改名 `.hdev` | `HDevEngineError` | 4 | `The file is not a valid XML file. Parser error: Start tag expected, '<' not found` |
| Procedure 未设输入 Image | `HDevEngineError` | **21060** | `Iconic variable 'Image' is not instantiated (no value)` |
| 加载不存在的 procedure | `HDevEngineError` | 4 | `No external procedure 'qa_b_no_such_procedure' found` |
| 设置不存在的参数名 | `HDevEngineError` | 4 | `access to unknown control input parameter: 'QA_B_Nope'` |
| `MinArea` 传字符串 | `HDevEngineError` | **1303** | `HALCON operator error … select_shape: Wrong value of control parameter 3` |

8/8 与 `M8-development.md` §4.4 的错误码和归因逐条吻合；B 的 procedure 名/驱动名与 A 不同
（`qa_b_*` vs `m8_*`），说明归因规则不是对单一样本字符串的硬编码。

安装/版本类（新进程取证，B 独立找解释器，不采信 A 的路径）：

| 场景 | 实测 | 退出码 |
|---|---|---|
| 缺包（`C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe`，无绑定） | `ModuleNotFoundError: No module named 'halcon'` | 1 |
| 缺 DLL（PATH 置为 `C:\Windows\system32;C:\Windows`，`HALCONROOT` 仍在） | `halcon.ffi.HError: Unable to find any HALCON library.` + `set PATH=%HALCONROOT%/bin/x64-win64;%PATH%` | 1 |
| 版本不匹配（`_MVTEC_HALCON_PACKAGE_MOCK_VERSION=25.11.0`） | `halcon.ffi.HError: Incompatible HALCON library versions. Expected version 25.11.0 but found: 24.11.1.` + 建议 `mvtec-halcon==24111` | 1 |

版本不匹配一条**确认为受控模拟**：该开关存在于绑定源码
`.venv-runtime/Lib/site-packages/halcon/ffi.py:498`（`_MVTEC_HALCON_PACKAGE_MOCK_VERSION`），
走的确实是 `ffi._halcon_version_check` 真实校验路径，但不是"装错版本的真实环境"。
报告已如实标注，B 认可该标注方式。

**T8-3c 授权 —— UNVERIFIED（B 追加两次尝试仍无法取得失败样本）**

- `get_system_s('license')` 返回 `''`；`F:\…\HALCON-24.11-Progress-Steady\license\` 只有占位
  `license.txt`；`find F:/Halcon24 -iname "license*.dat"` 无结果。
- B 额外尝试两种"制造授权失败"的途径，均**未能**让 HALCON 失败：
  1. `HALCONROOT` 指向只含空 `license/` 的空根目录 → `read_image` 仍返回 `(300, 300)`；
  2. `LM_LICENSE_FILE=29999@127.0.0.1` + `MVTEC_LICENSE_FILE` 指向不存在的服务器 → 仍成功。
- 结论：本机**客观上不存在**授权失败样本，`KIND_LICENSE` 归因规则（错误码 2106 / 消息含 license）
  只是按官方语义写的，未被任何真实异常触发过。**维持 UNVERIFIED，不得写成 PASS**。
  M9 必须在能制造授权故障的环境补测，或把授权检查改为"启动自检 + 明确报错"的可测形态。

## 6. T8-4 Worker：进程级 singleton 与隔离 — **PASS**

B 自建三进程证据链（`setter` → `observer` → `observer` 重启），不复用 `worker_isolation`：

| 检查 | 实测 | 判定 |
|---|---|---|
| 两个 `HDevEngine()` 是不同 Python 对象 | `distinct: true` | ✅ |
| `first` 设 `ignore_invalid_lines=true` 后 `second` 读到 | `1` | ✅ 共享 |
| `second` 设 `debug_port=60000` 后 `first` 读到 | `60000` | ✅ 共享 |
| procedure 搜索路径与已加载集合同进程共享 | 只给 `first` 设路径并加载 → 两者都可见（`a_loaded/b_loaded = true`） | ✅ |
| 复位后回到默认 | `0` / `57786` | ✅ |
| 跨进程配置 | `setter` 观测 `ignore=1, port=60000`；`observer` 观测 `0, 57786` | ✅ 不共享 |
| 重启即复位 | 第二次 `observer`（PID 19916）同样 `0, 57786` | ✅ |
| 跨进程运行上下文 | `setter` `CoinCount=[16]`；`observer` 新建 call 读 `CoinCount=[]`（不是 `[16]`） | ✅ 不共享 |

- 默认已加载 procedure 数：B 实测新进程 **424**，加载 1 个后 **425**（见 §7 D4 的偏差说明）。
- **M9 设计约束成立**：多建 engine 对象无法隔离会话，隔离只能在进程级做。
  `unload_all_procedures()` 会把 424 个官方 procedure 一并清掉，M9 需谨慎。

## 7. 附加事实复核（A 报告 §5 的四条硬约束）

| A 的断言 | B 独立复核 | 结论 |
|---|---|---|
| 失败后读 iconic 会原生崩溃（access violation） | 失败 `execute()` 后 `get_iconic_var_by_name` 抛 `OSError: exception: access violation reading 0x0000000000000000`，连续两次同样；同一时刻读**控制变量**返回 `[]` | 现象**成立**；但"崩进程"表述不准（见 D3） |
| 控制变量一律 `list`，Iconic 是 `HObject` | `CoinCount=[16]`(list)、`Area`(list)、`SelectedRegions`(HObject) | ✅ |
| 多对象禁用 `*_s` 算子 | `area_center_s(57 个对象)` → `HTupleConversionError: Invalid tuple length: 57, expected single value` | ✅ |
| 参数文档槽位不可依赖 | `get_param_info('MinArea','short')` → `access to unknown param docu slot`；`get_info('short')` → `['']`；`get_input_control_param_info(1,'sem_type')` → `['']`（1 起） | ✅ |
| DLL 只从 PATH 解析、不认 `HALCONROOT` | 只设 `HALCONROOT`、PATH 无 `bin\x64-win64` → `Unable to find any HALCON library` | ✅ |
| 相对路径不可用 | **未复现**：`set_procedure_path('tmp/m8/assets')` 与 `HDevProgram('halcon test/detect_coins.hdev')` 在 CWD=`D:\Halcon MCP` 下**均成功**（另从 `tmp/` 子目录以 `m8-qa-logs/reltest/procs` 也成功） | ❌ 断言错误（见 D1） |

---

## 8. 回归与工程隔离

| 检查 | 命令 | 结果 |
|---|---|---|
| 全量测试 | `.venv/Scripts/python.exe -m pytest -q` | **350 passed in 72.98s**（exit 0，0 skip） |
| M8 单测 | `… -m pytest tests/test_runtime_probes.py -q` | **25 passed**（与报告一致） |
| 静态检查 | `.venv/Scripts/ruff.exe check src tests scripts packaging` | `All checks passed!` |
| 类型检查 | `.venv/Scripts/mypy.exe` | `Success: no issues found in 29 source files` |
| 七工具契约 + stdout | `… -m pytest tests/test_mcp_stdio_server.py tests/test_mcp_tools.py -q` | **45 passed**；工具集合恰为 `get_guide_links, get_operator, halcon_usage_guide, read_example, read_guide_section, search_examples, search_knowledge`（7 个，schema 逐项未变） |
| 依赖锁 | `uv lock --check` / `uv sync --locked --extra dev --check --offline` | 通过 / `Would make no changes` |
| 产品 venv 不装执行依赖 | `.venv/Scripts/python.exe -c "import halcon"` | `ModuleNotFoundError`（符合"知识 MCP 只读"） |
| 无 DLL 夹带 | `find .venv-runtime -iname "*.dll"` | 0 个 |
| 产品接线 | `grep -rn "halcon_mcp.runtime" src/ --include=*.py`（排除 runtime 自身） | 无引用——探针未接入产品路径 |

**工作区核对**：`git status --porcelain` 无任何已跟踪文件改动；未跟踪项为
`docs/agent-runtime-development-plan*.md`、`docs/orca-codex-runtime-coordinator-prompt.md`、
`docs/runtime-acceptance/M7-acceptance*.md`、`halcon test/`（均为**本次会话开始前已存在**的
协调方/前序产物，B 未触碰），以及 B 本次新增的 `docs/runtime-acceptance/M8-acceptance.md`。
`tmp/m8-qa-logs/` 被 `.gitignore` 的 `tmp/` 规则忽略，不会入库。

**范围披露**：B 清理了自己为复现相对路径断言而临时创建的 `tmp/m8/assets/`（A 探针曾在
`tmp/m8/` 生成同名的可再生产物，`scripts/probe_m8_hdevengine.py` 一条命令即可重建）。
除此之外，B 未删除或改动任何既有文件。

---

## 9. 发现的问题

| 编号 | 级别 | 问题 | 证据 | 影响 |
|---|---|---|---|---|
| **D1** | P2 | `M8-development.md` §4.4 断言"相对路径不可用：`set_procedure_path('tmp/m8/assets')` 会导致 `load_external` 报 No external procedure"。B 用完全相同的相对路径与同名目录复现，**加载成功**；`HDevProgram('halcon test/detect_coins.hdev')` 也成功。真实失败原因是**目录/文件当时不存在**，被误归因为"相对路径不解析"。 | `tmp/m8-qa-logs/`：`EXACT_CLAIM_REPRO: relative path LOAD OK ['MinArea','Offset']`、`relative HDevProgram OK`；从 `tmp/` 子目录也成功 | 会误导 M9 采用不必要的路径改写逻辑；"路径不存在"与"路径相对"两类错误被混为一谈，归因质量下降。**建议改为**："相对路径按进程 CWD 解析，可成功但不可靠；Worker 一律传绝对路径" |
| **D2** | P2 | `RecordingDevOperators` 未实现 `dev_clear_window`，基类按设计抛 `not implemented` → HALCON #5。报告 §4.3(a) 称"注册 `HDevOperatorBase` 实现（哪怕只是记录 + 空实现）后，同一份文件完整执行成功"，对 `detect_coins.hdev` 成立，但**不是通用结论**。 | B 用被验收方的 `make_dev_operator_impl` 逐项跑 20 个 `dev_*`：19 OK，`dev_clear_window` FAIL(`#5: Operator failed`)；`hasattr(RecordingDevOperators,'dev_clear_window') == False`。本机官方示例中含该算子的 `.hdev` 有 371 个 | M9 若照搬该实现，Agent 交付的大部分带 `dev_clear_window` 的程序会在第 2 行失败。**必须在 M9 补齐全量 `dev_*` 覆盖或以白名单方式显式拒绝并给出可读错误** |
| **D3** | P3 | 报告 §5 第 1 条标题"失败后读 iconic **会崩进程**"言过其实。 | 实测抛 `OSError(access violation)` 后，**进程仍存活**：继续 `read_image`、`threshold`、新建 `HDevEngine`、再 `get_control_var_by_name` 全部正常；连续两次读 iconic 都只是抛异常 | 正文描述准确（"原生崩溃级别"），标题会让人以为需要进程级重启。**建议改为**："失败后禁止读 iconic（会触发原生访问违例），失败路径只读控制变量/错误信息" |
| **D4** | P3 | §4.5 "默认就有 **425** 个外部 procedure 处于已加载状态" | B 实测新进程 424，`load_external` 加载 1 个后 425 | 纯数字偏差，不影响结论 |
| **D5** | P3 | T8-3b 的版本不匹配为 `_MVTEC_HALCON_PACKAGE_MOCK_VERSION` 受控模拟 | 开关确认存在于 `halcon/ffi.py:498` | 报告已标注，**不需要修复**，但 M9 验收时不得把它当作"已用错误安装验证" |

> 无产品功能缺陷（FAIL）级问题：D1/D2 是文档准确性与实现覆盖面问题，不推翻 M8 的可行性证据。

---

## 10. G8 与 M8 放行判定

**G8 —— PASS（达成）**

> 「Python 真实取到控制变量和 Iconic Object 才确认 HDevEngine 为主路线。」

支撑：§2（Procedure 三路输出 + 独立 `area_center` 重算逐元素一致）、§3（Program 按名读到
`CoinCount=[16]`、`Area` 16 项、`SelectedRegions` 16 个 `region`，且 Region 重算与数值闭环）。
两者都是 B 独立复算，不是引用 A 的 `matches_recomputed` 字段。

**M8 —— 条件性放行 M9（PASS with required fixes）**

放行理由：

1. M8 的四个验收项在真实 HALCON 24.11.1.0 上全部取得独立证据，无 FAIL；
2. 唯一 UNVERIFIED（授权）是本机客观缺样本，已如实标注，不阻塞 M9 的 P0 目标；
3. 工程隔离干净：依赖锁未改、产品路径未接线、无 DLL 夹带、七工具与 stdout 契约未破。

放行条件（必须在 M9 开工前或开工首日修正）：

- **D2 为硬性条件**：M9 的执行 Worker 必须先补齐 `dev_*` 全量实现（含 `dev_clear_window`），
  否则 Agent 交付的常见 HDevelop 程序会大面积失败；
- **D1 为文档修正**：把"相对路径不可用"改成"CWD 相对可解析但不可靠，必须传绝对路径"，
  并把"路径不存在"与"路径相对"拆成两条独立归因；
- **D3/D4 为文档修正**：标题与计数对齐实测；
- 授权异常（T8-3c）在 M9 环境验收时必须重新取证，**不得继承 UNVERIFIED 为 PASS**。

---

## 11. 证据清单（`tmp/m8-qa-logs/`，均被 `.gitignore` 忽略）

| 文件 | 内容 |
|---|---|
| `probe.json` / `probe-rerun.log` | 被验收方探针 B 亲自复跑：PASS 8 / UNVERIFIED 1，exit 0 |
| `qa_b_independent.py` / `.json` / `qa-b-independent.log` | B 自建探针：T8-1、T8-2、8 类失败归因、索引边界 |
| `qa_b_independent_env.py` / `.json` / `qa-b-env.log` | B 自建探针：缺包/缺 DLL/版本模拟、授权两次尝试、原生崩溃、T8-4 三进程 |
| `devcov2/` | 20 个 `dev_*` 算子逐项覆盖测试的 `.hdev`（D2 证据） |
| `reltest/` | 相对路径复现资产（D1 证据），**为验证 D1 新建**，验证后保留在 tmp 内 |
| `pytest.log` / `ruff.log` / `mypy.log` | 全量回归原始输出与退出码 |
| `skipcheck.log` | 用系统 Python（无绑定）跑探针 → `[SKIP] T8-0`，exit 0，未伪造 PASS |

## 12. 未做与边界

- 未实现、未设计任何 M9+ 内容（`run_hdevelop` / Inspector / Viewport），未新增 MCP 工具。
- 未在 Python 3.11 / 其他 3.12 小版本 / 其他 HALCON 版本 / 非 Windows 平台复验（沿用 A 的
  UNVERIFIED 边界）。
- 未修改任何已有文件；仅新增本报告。
