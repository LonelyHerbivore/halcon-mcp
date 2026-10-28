# M8 修复后独立复验报告 R2（Worker B，第二轮 · 全新会话）

- 阶段：M8 — P0「Python HDevEngine 可行性探针」修复轮复验
- 被验收提交：`4850b9f`（`M8 修复: D1 路径归因、D2 dev_clear_window 覆盖、D3 措辞、D4 计数`）
- 基线对照：`a1bf5eb`（首版）+ `docs/runtime-acceptance/M8-acceptance.md`（一轮验收，提出 D1–D5）
- 参照但不采信：`docs/runtime-acceptance/M8-development.md`（修复方自述，v2）
- 复验日期：2026-10-24
- 复验人：Worker B（独立 Claude Code 会话，未参与实现，未复用上一轮脚本）
- 证据目录：`tmp/m8-qa-logs-r2/`（`tmp/` 已被 `.gitignore` 忽略，不随提交入库）
- 执行环境：`D:\Halcon MCP\.venv-runtime\Scripts\python.exe`（Python 3.12.10）+ 本机 HALCON 24.11.1.0
- 红线遵守：未修改任何产品源码 / 测试 / 脚本 / 配置 / venv / HALCON；写入范围仅本报告与 `tmp/m8-qa-logs-r2/`

---

## 0. 结论摘要

| 复验项 | 结论 | 关键独立证据 |
|---|---|---|
| **D1** 路径归因 | **已关闭（带 1 条 P3 落差）** | 四象限逐条取证：相对路径 CWD 正确→成功、CWD 切走→`#4`、绝对路径任意 CWD→成功、路径不存在→`#4`；补测证明 `HDevProgram(相对路径)` 会把进程 CWD 改到程序目录 |
| **D2** `dev_*` 覆盖 | **已关闭** | 基类声明 17 个方法，`DEV_OPERATOR_NAMES` 与基类**逐一相等**（missing/unexpected 均为空）；17 个方法逐条实测全部进入替代实现且无 `#5`；官方示例 B 自选 17/17 成功、被验收方清单 12/12 成功，两组均无 `#5`；漏实现反证得到 `TypeError` 与 `#5` |
| **D3** 失败后读 iconic 措辞 | **已关闭** | 独立子进程：`execute` 失败 `#1201` → 连续两次读 iconic 均为 `OSError: access violation` → 同进程 `read_image`(300×300)/`threshold`(1)/新建 engine 全部正常，`process_survives=true` |
| **D4** procedure 计数 | **已关闭** | 两个独立干净进程均 `424 → 425`、`delta=1`，可复现 |
| **T8-1** Procedure（Image+控制输入→Region/数值） | **PASS** | 自建 `.hdvp`：Offset 5→16 枚、12→5 枚；Area/Row/Col 三路输出与 `area_center` 重算**逐元素相等** |
| **T8-2** 直接执行 `detect_coins.hdev` | **PASS** | `CoinCount=[16]`、`Area` 16 项（1592–1740）、`SelectedRegions` 16 个 `region`；Region 重算与三路数值全部相等；控制变量 18 / iconic 9；越界索引 `#4` |
| **T8-2b** 未注册 / 已注册 `dev_*` | **PASS** | 未注册→`#1201` @ `set_tposition` line 64；注册后 9 次 dev 调用、`CoinCount` 仍 `[16]` |
| **T8-3** 8 类失败归因 | **PASS** | 错误码 4/4/4/4/21060/4/4/1303，`classify_failure` 全部归到正确 kind |
| **T8-3b** 缺包 / 缺 DLL / 版本不匹配 | **PASS（版本不匹配为受控模拟）** | 三种场景真实新进程 rc=1，消息可归因；模拟开关 `_MVTEC_HALCON_PACKAGE_MOCK_VERSION` 确认存在于 `ffi.py` |
| **T8-3c** 授权异常归因 | **UNVERIFIED（维持）** | 4 种尝试（基线 / 空 HALCONROOT / 伪造 license server / 清空 LM_LICENSE_FILE）全部仍成功，本机无失败样本 |
| **T8-4** 进程级 singleton / 隔离 | **PASS** | 同进程两 engine 共享配置与 procedure 集合、`unload_all_procedures` 对两者同时生效；跨进程复位为 `0`/`57786`；运行上下文不共享；5 个 PID 互异 |
| **全量回归** | **PASS** | `354 passed, 2 skipped`(78.75s) / `ruff All checks passed` / `mypy 29 files no issues` |
| **七工具 + stdout 回归** | **PASS** | 45 passed；B 自建 stdio 子进程实测工具恰为 7 个且 schema 属性未变，stdout 仅含 JSON-RPC |
| **只产生验收证据** | **PASS** | `git diff` 为空；`git status` 无任何已跟踪文件改动 |
| **新增观察 N1**（`dev_close_window` 只记录不真关） | **P2，不影响 M8 结论** | 8 臂独立进程矩阵：保留引用时 800×800 每窗 **+5057 KB**、64×64 每窗 **+78 KB**；真关对照 +56 KB / +248 KB。「已关闭」窗口抽样 5/5 仍可访问 |
| **G8 主路线** | **达成** | 控制变量与 Iconic Object 均真实取到，且有独立重算互证 |
| **M8 放行 M9** | **无条件放行** | D1–D4 全部关闭、无 FAIL；3 条非阻塞事项见 §10 |

汇总（B 独立判定）：**PASS 14 / FAIL 0 / SKIP 0 / UNVERIFIED 1（授权）**
（14 = D1–D4 四项闭环 + T8-1/T8-2/T8-2b/T8-3/T8-3b/T8-4 六项 + 全量回归 + 七工具/stdout + 只产生验收证据 + G8）。
一轮的 5 项问题中 D1–D4 关闭，D5（受控模拟）按设计保持不变；本轮新增 3 条非阻塞观察（§10）。

---

## 1. 复验环境（本轮独立采集）

```bash
git rev-parse HEAD                       # 4850b9f4c90fe4700176b02a96a9a819c4ca22e3
.venv-runtime/Scripts/python.exe -V      # Python 3.12.10
.venv/Scripts/python.exe -V              # Python 3.12.10（产品 venv，无 halcon）
```

| 项 | 实测值 |
|---|---|
| `halcon.__file__` | `D:\Halcon MCP\.venv-runtime\Lib\site-packages\halcon\__init__.py` |
| `get_system_s('file_version')` | `24.11.1.0` |
| `halcon.meta.halcon_version` / `halcon_compat_version` | `24.11.1` / `24.11.1` |
| `get_system_s('license')` | `''`（空串） |
| 官方示例库 | `F:\Halcon24\MVTec\AppData\HALCON-24.11-Progress-Steady\examples\hdevelop` |

被验收方探针 B 亲自复跑（不改参数、只改 workdir）：

```bash
.venv-runtime/Scripts/python.exe scripts/probe_m8_hdevengine.py \
    --workdir tmp/m8-qa-logs-r2/probe-work --json tmp/m8-qa-logs-r2/probe.json
# -> PASS 11 / UNVERIFIED 1，exit=0
```

与入库证据 `M8-hdevengine-evidence.json` 做**逐字段深度比对**：12 条结果状态完全一致；
差异只有 `workdir` 路径、子进程 PID、以及跨进程 stdout 里的 PID——无任何结论性差异。
B 不以该脚本的自判为证据，下文各项均由 B 另写的探针重新取证
（`qa_r2_sections.py` / `qa_r2_worker.py` / `qa_r2_drift.py` / `qa_r2_runner.py` /
`qa_r2_close_repro.py` / `qa_r2_license.py` / `qa_r2_negative.py`），
procedure 与 driver 均是 B 手写的 XML，未调用被验收方的生成器。

---

## 2. D1 路径归因 — **已关闭（附 1 条 P3 落差）**

### 2.1 四象限（B 自建触发，每条用例互不污染）

| 象限 | 目录/程序 | 结果 |
|---|---|---|
| 相对 procedure 目录 + CWD=项目根 | `tmp\m8-qa-logs-r2\assets\procs` | **成功** |
| 相对程序路径 + CWD=项目根 | `halcon test\detect_coins.hdev` | **成功**（CWD 变为 `D:\Halcon MCP\halcon test`） |
| 同一相对目录 + CWD 切到 `tmp\...\cwd-sub` | 同上 | **失败 `#4 No external procedure 'qa_r2_coin_stats' found`** |
| 同一相对程序 + CWD 切走 | 同上 | **失败 `#4 Unable to open file '…/cwd-sub/halcon test/detect_coins.hdev'`** |
| 绝对路径（目录 / 程序）+ CWD 在子目录 | 绝对路径 | **均成功** |
| 路径不存在（相对 / 绝对，目录 / 程序） | `tmp/__r2_absent__/…` | **均失败 `#4`** |

`verdict`：`relative_works_at_right_cwd=true`、`relative_breaks_at_wrong_cwd=true`、
`absolute_works_at_wrong_cwd=true`、`missing_is_separate_cause=true`、
`wrong_cwd_failure_is_code_4=true`。

### 2.2 根因补测（B 额外做的一步，被验收方探针未覆盖）

被验收方 `run_path_resolution_probe` 的每条用例前都会 `os.chdir(directory)` 复位，
因此它自己没把「同一相对路径因 CWD 被改而失效」单独取证。B 关掉复位后重测：

| 步骤 | 结果 | CWD |
|---|---|---|
| s1 相对目录 + 基线 CWD | 成功 | `D:\Halcon MCP` |
| s2 `HDevProgram('halcon test\detect_coins.hdev')` | 成功 | **`D:\Halcon MCP\halcon test`（被 HALCON 改掉）** |
| s3 不复位，**同一条**相对目录再加载 | **失败** | `…\halcon test` |
| s4 复位 CWD 后再加载同一条路径 | **成功** | `D:\Halcon MCP` |
| s5 不复位，改用绝对路径 | **成功** | `…\halcon test` |

即：**只要构造 `HDevProgram` 用的是相对路径，CWD 就会被改到程序所在目录**（不需要 `execute`）。
这坐实了 v2 文档的根因描述，也说明「相对路径不可用」确属错误归因。文档 §4.4 修正准确。

### 2.3 落差（P3，不阻塞）

`M8-development.md` §4.4 / §8 / §9 三处写「把『路径不存在』与『CWD 依赖』**拆成两条独立归因**」
（并点名 `path_missing` 与 `cwd_dependent_path`），但 `probes.classify_failure` 里**没有**
`cwd_dependent_path` 这个 kind：

```text
KIND_* 共 13 个，无任何 CWD 相关分类
CWD 被切走 → kind='param_not_found'  detail='按名称加载的 procedure 不存在'
路径真不存在 → kind='param_not_found'  detail='按名称加载的 procedure 不存在'   # 与上一行完全相同
```

另外探针的自检字段名有过度声明：
`missing_path_is_separate_cause` 的实现只断言「相对/绝对两条缺失路径都失败」，
并未与 CWD 依赖做对照，因此它证明不了「分离」，只能证明「缺失路径会失败」。
真实结论（现象已分开取证）是成立的，只是「两条独立归因」这句话目前只停留在
**探针证据字段 + 文档措辞**层面，没有落到**运行期分类器**。M9 若真要在错误消息里区分
`path_missing` 与 `cwd_dependent_path`，仍需另写判断（例如比较 `Path(path).is_absolute()`
与调用前后 `Path.cwd()`）。

---

## 3. D2 `dev_*` 覆盖 — **已关闭**

### 3.1 静态覆盖（与绑定基类逐一对齐）

```text
HDevOperatorBase 声明: 17 个 dev_*（B 直接 dir() 绑定基类取得）
DEV_OPERATOR_NAMES  : 17 个，missing=[] unexpected=[] covered=true
make_dev_operator_impl 漏项反证 → TypeError: RecordingDevOperators 缺少 dev_* 实现: ['dev_clear_window']
```

### 3.2 逐方法实测（B 自写 17 份单算子 `.hdev`，独立子进程 + 90s 硬超时）

| 结果 | 方法 |
|---|---|
| **17/17 全部执行成功，且都记录到自己那一次调用** | `dev_clear_window`、`dev_close_window`、`dev_disp_text`、`dev_display`、`dev_get_window`（前置开窗）、`dev_open_window`、`dev_set_color`、`dev_set_colored`、`dev_set_contour_style`、`dev_set_draw`、`dev_set_line_width`、`dev_set_lut`、`dev_set_paint`、`dev_set_part`、`dev_set_shape`、`dev_set_window`、`dev_set_window_extents` |
| 附加反例（不在 17 个内） | 无活动窗口时直接 `dev_get_window` → `#1501 User defined error`（recorder 返回 `None`，HDevelop 语义本就要求有活动窗口）。**不是** `not implemented` |

### 3.3 官方示例（两组，互不依赖对方清单）

| 组 | 清单来源 | 结果 | 实际调用 `dev_clear_window` | `#5` |
|---|---|---|---|---|
| A | 被验收方 `OFFICIAL_DEV_EXAMPLES`（12 个） | **12/12 ok** | 12/12 | **0** |
| B | B 自选 17 个（与 A 仅 1 个重合，另含 `Development/…`、`XLD/…`、`Tools/Geometry/…` 等） | **17/17 ok** | 17/17 | **0** |

- `Develop/dev_clear_window.hdev` 单文件记录到 208 次 `dev_clear_window`，无异常。
- 反证：绕过 `make_dev_operator_impl` 的校验、用只实现 16 个方法的类执行同一文件 →
  **`#5` @ line 7 `dev_clear_window`**，与一轮 D2 的现象一致，证明 v2 的修复确实是因果所在。
- 覆盖面事实复核：整个 `examples` 树 **1011 个 `.hdev`，其中 371 个含 `dev_clear_window`**
  （与 v2 文档的「371 / 1011」完全一致）；`examples/hdevelop` 子树上 916 个 / 327 个。
  另：**740 / 916** 个官方示例含 `dev_close_window`（见 §10 N1 的关联性）。

### 3.4 方法说明（B 自己的取样偏差，披露）

B 首轮挑的 15 个示例里有 2 个（`zoom_region.hdev`、`gen_region_polygon.hdev`）以 `#5143` 失败，
原因是它们分别调用 `draw_region` / `get_mbutton` —— **交互式采集**，在 HDevEngine 下必然失败，
与 `dev_*` 无关。另有 1 个（`measure_plant.hdev`）因 3D 可视化 + `stop()` 在 90s 内未返回，
被超时机制排除。最终清单只保留「含 `dev_clear_window` 且不依赖交互」的 17 个，
这也是 A 组 12 个清单的设计前提，B 认可该前提。

---

## 4. D3 失败后读 iconic — **已关闭**

在**独立子进程**里（避免被同进程其他用例污染）：

| 步骤 | 实测 |
|---|---|
| `execute()`（故意不注册 `dev_*`） | 失败 `HDevEngineError #1201` @ `set_tposition` line 64 |
| 第 1 次 `get_iconic_var_by_name('Image')` | `OSError: exception: access violation reading 0x0000000000000000` |
| 第 2 次同上 | 同为 access violation（稳定可复现） |
| 失败后读控制变量 | `[]`（正常返回，不是崩溃） |
| 进程存活验证 | `read_image` → `[300, 300]`；`threshold`+`count_obj` → `1`；新建 `HDevEngine().get_attribute('debug_port')` → `57786` |
| `process_survives` | **true**；子进程 `returncode=0` |

结论与修正后的措辞（「禁止读 iconic（原生访问违例），但进程不会崩」）一致。一轮 D3 关闭。

---

## 5. D4 procedure 计数 — **已关闭**

两个**独立干净子进程**（B 自写 `counter` 角色，不调用被验收方 `worker_probe.py`）：

| 进程 | `loaded_before` | 加载 1 个后 | `delta` | 新名字出现 |
|---|---|---|---|---|
| #1 | **424** | **425** | **1** | 是 |
| #2（重启） | **424** | **425** | **1** | 是 |

可复现，纠正后的 424/425 成立。被验收方探针的 `procedure_count`（pid 30740）同样是 424/425/1。

---

## 6. T8-1 / T8-2 复验（B 独立重算）

### 6.1 T8-1 Procedure — **PASS**

B 手写 `qa_r2_coin_stats.hdvp`（接口 `Image`/`MinArea`,`Offset` → `Coins`/`Count`,`Areas`,`Rows`,`Cols`），
输入 `halcon test/test img.png`（300×300, `byte`）。

| 输入 | `Count`（类型/值） | `Coins`（类型/对象数） | `Areas`（类型/长度/范围） |
|---|---|---|---|
| `MinArea=900, Offset=5` | `list` / `[16]` | `HObject` / 16（全 `region`） | `list` / 16 / 1592–1740 |
| `MinArea=900, Offset=12` | `list` / `[5]` | `HObject` / 5 | `list` / 5 / 1564–1702 |

独立重算（把输出的 `Coins` 再交给 `area_center`，而非比对 procedure 返回值）：

| 检查 | Offset=5 | Offset=12 |
|---|---|---|
| `Areas` 逐元素相等 | ✅ | ✅ |
| `Rows` 逐元素相等 | ✅ | ✅ |
| `Cols` 逐元素相等 | ✅ | ✅ |

与 v1 报告 §4.1 的数值（16/5 枚、1592–1740 / 1564–1702）完全一致。

### 6.2 T8-2 直接执行 `detect_coins.hdev` — **PASS**

`halcon test/detect_coins.hdev` 原文件未被触碰（B 未造副本、未改 `<l>`）。

| 变量 | 类型 | 长度 | 值 |
|---|---|---|---|
| `CoinCount` | `list` | 1 | `[16]` |
| `Area` | `list` | 16 | `[1646, 1714, 1690, 1636, 1740, 1624, 1695, 1674, 1740, 1601, 1634, 1673, 1641, 1592, 1697, 1650]` |
| `Row` / `Column` | `list` | 16 / 16 | 与 `Area` 同序中心坐标 |
| `Message` / `DynOffset` | `list` | 1 / 1 | `['Coins: 16']` / `[5]` |
| `SelectedRegions` | `HObject` | 16 对象 | class 全为 `region` |
| `Image` | `HObject` | 1 对象 | class 为 `image` |

- 与入库证据 `M8-hdevengine-evidence.json` 的 `Area` 数组**逐项完全相等**。
- **独立重算**：对 `SelectedRegions` 调 `area_center`，面积/行/列与程序输出的
  `Area`/`Row`/`Column` 三路**全部逐元素相等**。
- 索引计数（循环探测，不信任报告数字）：**控制变量 18、iconic 变量 9**；
  `ctrl_1 = ['D:/Halcon MCP/halcon test/test img.png']`；
  `get_iconic_var_by_index(99)` → `HDevEngineError #4: … index of iconic variable out of range: idx=99`。
- 观测到的 9 次 `dev_*` 调用：`dev_close_window, dev_open_window, dev_display, dev_set_draw,
  dev_set_line_width, dev_set_color, dev_display, dev_set_color, dev_set_color`。

### 6.3 T8-2b 未注册 / 已注册 `dev_*` — **PASS**

- 不注册（B 自建脚本直接执行）：`HDevEngineError #1201`，`in procedure: 'main' line: 64,
  set_tposition: Wrong type of control parameter 1`。
- 注册后被验收方实现：完整执行，`CoinCount` 仍 `[16]`，`dev_calls` 与上表一致。
- 覆盖度另见 §3。

---

## 7. T8-3 / T8-3b / T8-3c 复验

### 7.1 8 类失败归因 — **PASS**

B 自建触发方式（procedure 名 `qa_r2_*`，与 A 的 `m8_*` 不同），逐条经 `classify_failure` 归因：

| 触发方式 | 异常类型 | `error_code` | `classify_failure` kind |
|---|---|---|---|
| 读不存在的控制变量 | `HDevEngineError` | 4 | `variable_not_found` |
| 读不存在的 iconic 变量 | `HDevEngineError` | 4 | `variable_not_found` |
| `HDevProgram` 指向不存在文件 | `HDevEngineError` | 4 | `program_missing` |
| 纯文本改名 `.hdev` | `HDevEngineError` | 4 | `program_format` |
| 未设输入 Image 就执行 | `HDevEngineError` | **21060** | `input_not_initialized` |
| 加载不存在的 procedure | `HDevEngineError` | 4 | `param_not_found` |
| 设置不存在的参数名 | `HDevEngineError` | 4 | `param_not_found` |
| `MinArea` 传字符串 | `HDevEngineError` | **1303** | `operator_param` |

8/8 与 v1 报告及 v2 文档逐条吻合；B 的 procedure/驱动名与 A 完全不同，说明归因不是对样本字符串硬编码。

### 7.2 安装 / 版本类 — **PASS（版本不匹配为受控模拟）**

| 场景 | 实测 | 退出码 |
|---|---|---|
| 缺包（系统 Python 312，无绑定） | `ModuleNotFoundError: No module named 'halcon'` | 1 |
| 缺 DLL（`PATH=C:\Windows\system32;C:\Windows`，`HALCONROOT` 仍在） | `HError: Unable to find any HALCON library.` + `set PATH=%HALCONROOT%/bin/x64-win64;%PATH%` | 1 |
| 版本不匹配（`_MVTEC_HALCON_PACKAGE_MOCK_VERSION=25.11.0`） | `HError: Incompatible HALCON library versions. Expected version 25.11.0 but found: 24.11.1.` | 1 |

B 确认 `_MVTEC_HALCON_PACKAGE_MOCK_VERSION` 确实存在于 `.venv-runtime/.../halcon/ffi.py`，
走的是 `_halcon_version_check` 真实校验路径，但**不是**「装错版本的真实环境」，沿用受控模拟标注（D5 不变）。

### 7.3 授权 — **UNVERIFIED（维持，不得写成 PASS）**

本轮 B 再增 4 种尝试（全部独立子进程）：

| 尝试 | `import halcon` | `read_image` |
|---|---|---|
| 基线 | ok | `[300, 300]` |
| `HALCONROOT` 指向只含空 `license/` 的假根目录 | ok | `[300, 300]` |
| `LM_LICENSE_FILE` / `MVTEC_LICENSE_FILE` 指向 `29999@127.0.0.1` | ok | `[300, 300]` |
| 清空两个 license 环境变量 | ok | `[300, 300]` |

`license/` 目录只有 `license.txt`，`find F:/Halcon24 -iname "license*.dat"` 无结果，
`get_system_s('license') == ''`。**本机客观上无法制造授权失败样本**，
`KIND_LICENSE`（错误码 2106 / 消息含 license）从未被真实异常触发。维持 UNVERIFIED。

---

## 8. T8-4 Worker 隔离 — **PASS**

B 自建 5 个子进程（`setter` ×1、`observer` ×2、`counter` ×2），不复用被验收方 `worker_isolation` 判定：

| 检查 | 实测 | 判定 |
|---|---|---|
| 两个 `HDevEngine()` 是不同对象 | 是 | ✅ |
| 同进程配置共享 | `first` 设 `ignore_invalid_lines=1`、`debug_port=60000` → `second` 读到 `1` / `60000` | ✅ |
| procedure 搜索路径与已加载集合同进程共享 | 只给 `first` 设路径并 `load_external` → `second` 也可见 | ✅ |
| `unload_all_procedures()` 影响所有 engine | 两者都变为不可见 | ✅ |
| 复位后回默认 | `0` / `57786` | ✅ |
| 跨进程配置不共享 | `setter` 观测 `1`/`60000`；`observer` 观测 `0`/`57786` | ✅ |
| 重启即复位 | 第二个 `observer` 同样 `0`/`57786` | ✅ |
| 运行上下文不共享 | `setter` `CoinCount=[16]`；`observer` 新建 call 未执行时读到 `[]` | ✅ |
| 5 个 PID 互异 | 是 | ✅ |
| procedure 计数（D4） | 两个干净进程 `424 → 425`，`delta=1` | ✅ |

**M9 设计约束成立**：多建 engine 对象无法隔离会话，隔离只能做在进程级；
`unload_all_procedures()` 会连带清掉 424 个官方 procedure，M9 需谨慎。

---

## 9. 回归、工程隔离与证据一致性

| 检查 | 命令 | 结果 |
|---|---|---|
| 全量测试 | `.venv/Scripts/python.exe -m pytest -q` | **354 passed, 2 skipped**（78.75s，exit 0） |
| M8 单测（无绑定） | `… -m pytest tests/test_runtime_probes.py -q` | **29 passed, 2 skipped** |
| M8 单测（借 Runtime site-packages） | `PYTHONPATH=".venv-runtime/Lib/site-packages" …` | **31 passed** |
| 静态检查 | `.venv/Scripts/ruff.exe check src tests scripts packaging` | `All checks passed!`（exit 0） |
| 类型检查 | `.venv/Scripts/mypy.exe` | `Success: no issues found in 29 source files`（exit 0） |
| 七工具契约 | `… -m pytest tests/test_mcp_stdio_server.py tests/test_mcp_tools.py -q` | **45 passed** |
| stdout 纯净性（B 自建） | 真实 stdio 子进程 `initialize` + `tools/list` | 工具恰为 `get_guide_links, get_operator, halcon_usage_guide, read_example, read_guide_section, search_examples, search_knowledge`（7 个）；stdout 仅 2 行 JSON-RPC，无杂讯 |
| 依赖锁 | `uv lock --check` | exit 0 |
| 产品 venv 不装执行依赖 | `.venv/Scripts/python.exe -c "import halcon"` | `ModuleNotFoundError` |
| 无 DLL 夹带 | `find .venv-runtime -iname "*.dll"` | 0 |
| 产品未接线 | `grep -rn "halcon_mcp.runtime" src/ --include=*.py`（排除 runtime 自身） | 无引用 |
| 工作区 | `git status --short` / `git diff` | 已跟踪文件 0 改动；未跟踪项均为会话前已存在或本轮新增的验收证据 |

**证据一致性**：B 复跑得到的 `probe.json` 与入库 `M8-hdevengine-evidence.json` 做深度字段比对，
12 条结果状态 100% 一致，差异仅限 workdir 路径 / PID / 子进程 stdout 中的 PID。

---

## 10. 本轮新增观察（均非阻塞）

| 编号 | 级别 | 事项 | 证据 | 建议 |
|---|---|---|---|---|
| **N1** | P2 | `RecordingDevOperators.dev_close_window` **只记录、不真正关闭窗口**，HALCON 窗口要等 `HHandle.__del__` 才释放。语义上「已关闭」的窗口仍可被 `get_window_extents` 访问；只要 recorder（及其 `_window`）仍被引用，窗口资源就一直占着 | `section-dev-close-window-matrix.json`（8 个独立进程臂，先预热再取基线，2 次重复一致）：<br>· **不保留引用**（recorder 用完即被回收，`__del__` 兜底）：64×64 `400 次 → +96 KB`；800×800 `200 次 → +5.1 MB（25.5 KB/窗）`；真关对照 800×800 为 `+52 KB`<br>· **保留引用**（M9 缓存 call 对象的形态）：64×64 `200 个 → +15.7 MB（78 KB/窗）`；800×800 `50 个 → +253 MB（5057 KB/窗）`；真关对照分别为 `+248 KB` 与 `+56 KB`<br>· 抽样 5/5 个「已关闭」窗口仍可 `get_window_extents` 访问成功<br>· 句柄数在保持 `_window` 引用时 +2（HALCON 内部句柄池），主要成本是 HALCON 侧的窗口帧缓冲 | M9 Worker 应在 `dev_close_window` 里调用 `halcon.close_window(self._window)` 并置空，而不是只记录。`HHandle.__del__` 只是兜底：只要 call/recorder 对象被缓存，窗口既不真关也回收不了。**740/916 个官方示例含 `dev_close_window`**，一旦按「缓存 recorder」实现就会线性累积 |
| **N2** | P3 | D1 的「两条独立归因」只落在文档 + 探针证据字段，运行期 `classify_failure` **没有** `cwd_dependent_path`，CWD 漂移与路径不存在归到同一个 `param_not_found` | §2.3：两种场景 `kind` / `detail` 完全相同 | M9 若要给出可读错误，需在调用侧补判断（`Path.is_absolute()` + 调用前后 `Path.cwd()`），或显式收敛文档措辞 |
| **N3** | P3 | T8-3b 的版本不匹配仍是受控模拟（D5 顺延） | §7.2 | 保持标注，M9 验收不得当作「装错版本已验」 |

> N1 是本轮唯一的新增实质发现，属**潜在资源管理缺陷**，不推翻 M8 的可行性结论：
> M8 的目标是「验证 HDevEngine 可作主路线」，该目标不受影响。但 M9 的执行 Worker
> 若直接沿用这份「记录式」窗口实现，长时间运行会持续占用句柄与内存，应在 M9 开工首日修掉。

---

## 11. G8 与 M8 放行判定

**G8 —— 达成**

> 「Python 真实取到控制变量和 Iconic Object 才确认 HDevEngine 为主路线。」

支撑：§6.1（Procedure 三路输出 + 独立 `area_center` 重算逐元素一致）、
§6.2（Program 按名读到 `CoinCount=[16]`、`Area` 16 项、`SelectedRegions` 16 个 `region`，
且 Region 重算与三路数值闭环）。两条都是 B 独立复算，不是引用修复方的 `matches_recomputed` 字段。

**M8 —— 无条件放行 M9**

理由：

1. 一轮提出的 D1–D4 **全部关闭**，每项均由 B 独立重跑取证，不是引用修复方文档；
2. 四个验收项（T8-1/2/3/4）在真实 HALCON 24.11.1.0 上全部取得独立证据，**FAIL = 0**；
3. 唯一 UNVERIFIED（授权）是本机客观缺样本，已如实标注，不阻塞 M9 的 P0 目标；
4. 工程隔离干净：依赖锁未改、产品路径未接线、无 DLL 夹带、七工具与 stdout 契约未破；
5. 新增 N1–N3 均不改变「HDevEngine 可作主路线」的结论；N1 属 M9 开工首日的实现修缮，
   不构成 M8 的放行条件（M8 交付物是探针与事实，不是执行 Worker）。

**放行后仍应带进 M9 的约束（沿用 v2 §5，B 复核全部成立）**：

- 失败后禁止读 iconic（会触发原生访问违例），失败路径只读控制变量/错误信息；进程不必重启；
- 控制变量一律 `list`，Iconic 是 `HObject`，多对象禁用 `*_s` 算子；
- `dev_*` 必须覆盖基类声明的全部 17 个方法，并保留 `dev_operator_coverage().missing == []` 启动自检；
- 路径一律传绝对路径（理由是可复现性，不是「HALCON 不解析相对路径」）；
- 授权异常在 M9 环境验收时必须重新取证，**不得继承 UNVERIFIED 为 PASS**；
- **新增（本次复验）**：`dev_close_window` 要真正调用 `halcon.close_window`（N1）。

---

## 12. 证据清单（`tmp/m8-qa-logs-r2/`，均被 `.gitignore` 忽略）

| 文件 | 内容 |
|---|---|
| `probe.json` / `probe.log` | 被验收方探针 B 亲自复跑：PASS 11 / UNVERIFIED 1，exit 0 |
| `section-t8_1.json` / `section-t8_2.json` | B 自建：Procedure 调用与 Program 执行 + 独立重算 |
| `section-t8_3.json` / `section-t8_3b.json` / `section-t8_3c.json` | 8 类失败归因、安装/版本类、授权 4 次尝试 |
| `section-t8_2d.json` / `section-t8_2d-drift.json` | 路径四象限 + CWD 漂移根因补测 |
| `section-t8_2e.json` | 失败后读 iconic（独立子进程） |
| `section-t8_4.json` | 5 个子进程的 singleton / 隔离 / procedure 计数证据 |
| `section-t8_2c-negative.json` | D2 反证：漏实现 → `TypeError` + `#5` |
| `qa-r2-devcases.json` | 17 个 `dev_*` 逐方法 + 1 个无窗口反例（独立子进程，90s 硬超时） |
| `qa-r2-examples-vendor12.json` | 被验收方 12 个官方示例：12/12 ok，无 `#5` |
| `qa-r2-examples-b17.json` | B 自选 17 个官方示例：17/17 ok，无 `#5` |
| `qa-r2-examples.json` | 最近一次运行的原始输出（归档前的临时文件） |
| `section-dev-close-window.json` / `-repro.json` / `-extra.json` / `-attrib.json` / **`-matrix.json`** | N1：窗口句柄/内存累积。`-matrix.json` 是最终采用的 8 臂独立进程矩阵（含保留/不保留引用 × 64/800 × recorder/真关） |
| `pytest.log` / `ruff.log` / `mypy.log` / `seven-tools.log` / `runtime-probes.log` | 全量回归原始输出与退出码 |
| `qa_r2_*.py` | B 本轮全部探针脚本（可复跑，`qa_r2_common.py` 内有手写 XML 资产） |

---

## 13. 未做与边界

- 未修改任何产品源码、测试、脚本、配置、venv、HALCON 安装或 `halcon test/` 原始资料；
  仅新增本报告与 `tmp/m8-qa-logs-r2/`。
- 未实现、未设计任何 M9+ 内容（`run_hdevelop` / Inspector / Viewport），未新增 MCP 工具。
- 未在 Python 3.11 / 其他 3.12 小版本 / 其他 HALCON 版本 / 非 Windows 平台复验（沿用既有 UNVERIFIED 边界）。
- N1 的绝对数值随窗口尺寸与进程状态变化，但**趋势可重复**（同臂两次运行结果一致：
  800×800 keep=0 均为 `+5104 KB`、keep=1 均为 `+252.8 MB`）。结论为定性结论：
  「`dev_close_window` 只记录不真关 → 只要引用还在，窗口内存就不会回收」。
- B 在探索 N1 时曾用「同进程连续多组实验」得到互相干扰的读数（前一组残留的大窗口
  污染后一组基线），已废弃该批数字，改用**每个臂一个独立进程 + 先预热**的矩阵实验
  （`section-dev-close-window-matrix.json`）。报告只引用后者。
- B 首轮自拟的示例清单中有 2 个交互式示例（`draw_region` / `get_mbutton`）以 `#5143` 失败、
  1 个 3D 可视化示例（含 `stop()`）超时，均已剔除并在 §3.4 披露，**未计入 `dev_*` 失败**。
- 复核过一次「B 自己探针的方法错误」并已修正：第一次跑 8 类失败归因时误用
  `HDevProcedureCall.get_control_var_by_name`（该方法不存在），得到 `AttributeError`；
  修正为 `HDevProgramCall` 后才取得真实 `#4`。记录在此以免后续把探针自身缺陷当产品缺陷。
