# M7 修复后独立复验报告（Worker B，第二轮 · 全新会话）

- 阶段：M7 — P0「合法 .hdev 模板与生成规范」的修复复验
- 被验收提交：`67174de`（`M7 修复: 修正 .hdvp 验证指引、空注释误报与重名落盘`）
- 基线对照：`4976f3e`（首版）+ `docs/runtime-acceptance/M7-acceptance.md`（一轮验收，发现 D1/D2/D3）
- 参照但不采信：`docs/runtime-acceptance/M7-development.md` §5.5（修复方自述）
- 复验日期：2026-10-24
- 复验人：Worker B（独立 Claude Code 会话，未参与实现，未复用上一轮脚本）
- 证据目录：`tmp/m7-qa-logs-r2/`（`tmp/` 已在 `.gitignore` 第 24 行）

---

## 0. 结论摘要

| 复验项 | 结论 | 关键证据 |
|---|---|---|
| **D1** 空 / 纯空白 / 自闭合 `<c>` 不再误报 | **PASS** | 5 种空形态 `hdev check` exit 0 且 `hrun` exit 0；非空无星号仍 exit 1 且 `hrun` 失败 |
| **D1** 官方示例无假阳性 | **PASS** | 916 个官方 `.hdev`：`error_files=0`，**全量诊断 0 条**；整树 1011 个同样 0 |
| **D2** `.hdvp` 不再提示直接 `hrun` | **PASS** | `hdev new` / `hdev check` 文本与 `--json` 均无 `hrun ... lib.hdvp`；明确写「不能被直接运行」 |
| **D2** `--verify-driver` 产出可执行 driver | **PASS** | driver 含 `import` + 真实调用，`hrun` exit 0；库直接运行 exit 127 / 0xFFFFFFFF |
| **D3** 重名 procedure 写盘前拒绝、不留文件 | **PASS** | 4 组用例均 exit 1 且目标文件不存在；`--overwrite` 下已存在文件 sha256 不变 |
| **T7-1** 生成器与 CLI 单测 | **PASS** | 61 passed（生成器 45 + CLI 16），D1/D2/D3 回归 13 条逐条 PASSED |
| **T7-2** 真实 HALCON 24.11.1.0 严格加载 | **PASS** | `scripts/e2e_m7_hdev.py` 7/7 PASS；另做 4 组自建端到端全部符合预期 |
| **T7-3** 七工具契约回归 | **PASS** | 77 passed；自建 stdio 子进程 34 项断言 0 FAIL；AST 静态 diff 参数零变化 |
| **全量 pytest / ruff / mypy** | **PASS** | 325 passed (73.48s)；`All checks passed!`；`Success: 25 source files` |
| **只产生验收证据** | **PASS** | `git diff` 为空；`git status` 仅本轮新增报告与 `tmp/`（已忽略） |
| **G7** | **达成** | 见 §7 |
| **M7 是否可放行 M8** | **可放行** | 三个必修缺陷全部关闭；新增 3 条非阻塞观察项（§8） |

> 与上一轮的关键差别：上一轮是「条件性通过（PASS with required fixes）」，本轮 D1/D2/D3 经**独立重跑**确认关闭，无遗留必修项。

---

## 1. 复验环境（本轮独立采集）

```bash
git rev-parse HEAD                       # 67174de73ea9b617f406544867e5eb25c2221fa5
git log --oneline -2                     # 67174de / 4976f3e
.venv/Scripts/python.exe -V              # Python 3.12.10
.venv/Scripts/python.exe -m pytest --version   # pytest 8.4.2
cat "$HALCONROOT/version.txt"            # 24.11.1.0
echo "$HALCONROOT"                       # F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady
echo "$HALCONEXAMPLES"                   # F:\Halcon24\MVTec\AppData\HALCON-24.11-Progress-Steady\examples
```

`hrun.exe`：`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/bin/x64-win64/hrun.exe`（存在，非 SKIP 路径）。

环境注意：本机控制台默认代码页 cp950 会让中文输出抛 `UnicodeEncodeError`。**本轮所有命令都以
`PYTHONIOENCODING=utf-8` 运行**；这与 README / `scripts/env.sh` 的口径一致，日志里出现的编码异常
均来自未设该变量的试探性首跑，已在正式证据中重跑修正（见 §9 注 1）。

修复范围静态核对（`git diff 4976f3e 67174de --stat`，12 个文件 / +564 −73）：
`writers/validate.py`（11 行）、`writers/hdevelop.py`（+48）、`cli/main.py`（+112）、
`server/tools.py`（+25）、`scripts/e2e_m7_hdev.py`（+57）、三份测试（+163）、四份文档（+221）。
**未触碰**：`server/mcp_server.py`（本次提交零改动）、安装器、HALCON 安装目录、用户原始图像、ACL/SID。

---

## 2. D1 复验：空注释误报（原 P2）

### 2.1 五种空形态 + 对照（自建，`tmp/m7-qa-logs-r2/d1/`）

同一个 `<hdevelop>` 骨架，只替换 `<c>` 片段，逐项跑 `hdev check` 与真实 `hrun -b -P --dump=A`：

| 用例 | `<c>` 内容 | `hdev check` exit | 诊断 | `hrun` exit | 判定 |
|---|---|---|---|---|---|
| empty_c | `<c></c>` | **0** | 无 | **0** | PASS |
| space_c | `<c>   </c>` | **0** | 无 | **0** | PASS |
| selfclose_c | `<c/>` | **0** | 无 | **0** | PASS |
| newline_c | `<c>\n      </c>` | **0** | 无 | **0** | PASS |
| tab_c | `<c>\t</c>` | **0** | 无 | **0** | PASS |
| star_c（对照） | `<c>* 正常注释</c>` | 0 | 无 | 0 | PASS |
| nonempty_nostar_c | `<c>无星号注释</c>` | **1** | `comment_without_star`（body_line=1 physical_line=6） | **4294967295** | PASS（仍报错） |
| star_then_nostar | 有星号行 + 无星号行 | **1** | 仅第 2 行（body_line=2 physical_line=7） | **4294967295** | PASS（只报真问题） |

日志：`d1/d1-evidence.log`。补测 `d1-edge.log`：

```
lead_space_nostar : check_exit=1  hrun_exit=4294967295   ← 前导空格后仍无星号，正确报错
space_before_star : check_exit=0  hrun_exit=0            ← 星号前有空格，HALCON 接受，放行正确
```

`.hdvp` 内（`procedure name="lib"`）行为一致（`d1-edge.log` 追加段）：
`<c></c>` / `<c>  </c>` / `<c/>` 均 `ok=True`，`<c>无星号</c>` 仍 `comment_without_star`。

### 2.2 官方示例假阳性全量复扫（不复用修复方脚本）

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe tmp/m7-qa-logs-r2/d1/scan_official.py
```

```
scope=F:\Halcon24\MVTec\AppData\HALCON-24.11-Progress-Steady\examples\hdevelop
files=916 error_files=0
diagnostics by code={}
diagnostics by severity={}
whole_tree_files=1011 whole_tree_error_files=0
```

注意：`diagnostics by code={}` 意味着**不止没有 error，连 warning 都是 0 条**——官方文件本身完整，
`missing_interface` 等 warning 也不会误触。这与修复方自述的 `error_files=0` 一致，但本轮是独立重算。

### 2.3 反证：旧规则确实会误杀这 916 个文件

为避免「扫出 0 是因为扫描器根本没生效」，用**修复前规则**独立重算：

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe tmp/m7-qa-logs-r2/d1/old_rule_sim.py
# files=916
# empty_or_blank_c_nodes=450  files_with_them=90
# nonempty_c_without_star=0
# 旧规则下会被判 error 的文件数 = 90
```

即：90 个文件 / 450 个节点正是上一轮报告的误报面，而官方示例里**不存在**任何真正缺星号的非空注释
（`nonempty_c_without_star=0`）。这证明 D1 修复既消除了全部误报，又没有放过真问题。

### 2.4 真实 HALCON 抽样复核（含上一轮点名的文件）

| 文件 | `hdev check` | `hrun -b -P` | 说明 |
|---|---|---|---|
| `Identification/Data-Code/ecc200_direct_mark_quality_semi_t10.hdev`（上一轮典型误杀） | 0 | **0** | 假阳性已消除 |
| `System/Multithreading/get_current_hthread_id.hdev` | 0 | 0 | |
| `Regions/Transformations/remove_noise_region.hdev` | 0 | 0 | |
| `Tuple/String-Operations/tuple_ord_chr.hdev` | 0 | 0 | |
| `File/Access/fread_bytes.hdev` | 0 | 127 | 运行期缺输入文件（`Error #5215 … open_file`），**非格式问题**；符合「check ≠ 能跑」的设计边界 |

日志：`d1/d1-official-sample-real.log`。

**D1 结论：PASS。**

---

## 3. D2 复验：`.hdvp` 验证指引（原 P1）

### 3.1 不加 `--verify-driver` 时不再给出必然失败的命令

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m halcon_mcp.cli.main hdev new lib.hdvp --procedure lib
```

stderr（`d2/d2-evidence.log`）：

```
[halcon-mcp] 已生成: lib.hdvp（HALCON 24.11.1.0，360 字节）
[halcon-mcp] 这是 .hdvp 库文件，**不能被 hrun 直接运行**（会报 `file 'lib.hdvp'`，exit 127）。验证方式：
  1) 重新生成时加 --verify-driver，自动产出 lib_verify.hdev；
  2) 或在 .hdev 的 main 里 `import 'lib.hdvp'` 后调用 `lib ()`，再运行那个 .hdev。
未真实运行过就不要声称脚本已通过验证。
```

程序化断言 `FOUND_BAD_HINT=NO`（`grep 'hrun.exe -b -P "lib.hdvp"'` 无命中）。
`--json` 输出中 `verification_command: null`、`driver_path: null`、`verification_note` 说明原因——
不会让脚本消费方误取一个空/错的命令。

### 3.2 `--verify-driver` 产出的 driver 真实可执行

```bash
... hdev new count_dark.hdvp --procedure count_dark --verify-driver --json
```

生成物 `count_dark_verify.hdev`：

```xml
<l>import 'count_dark.hdvp'</l>
<l>count_dark ()</l>
```

- `hdev check count_dark_verify.hdev --require-main` → exit 0（`has_main=True`）
- `hrun -b -P count_dark_verify.hdev` → **exit 0**
- `hrun -b -P count_dark.hdvp`（库直接运行）→ **exit 127**（bash）/ **0xFFFFFFFF**（Python，即 Windows 的 −1）

### 3.3 带参数库的真实计算（证明 driver 不只「能加载」）

自建 `count_dark(Image, Threshold : : DarkCount)`，手工 driver 造 40×30 常值 128 图后 `import` 并调用
`count_dark (Image, 200, Count)`：

```
driver_exit=0   dump: Count : 1
```

同时证明本地库的两条事实成立：

| 用例 | 结果 | 含义 |
|---|---|---|
| 只 `import 'badlib.hdvp'`（库内含 `this_is_not_an_operator ()`） | exit **0** | import **不解析**库内 body |
| `import` + `badlib ()` | **0xFFFFFFFF**，`unresolved procedure call: 1: this_is_not_an_operator` | 必须真实调用才暴露 |
| `hdev check count_dark.hdvp`（文本模式提示） | exit 0，提示指向 `count_dark_verify.hdev` | 无 `hrun ... .hdvp` 字样（`BAD_HINT_PRESENT=False`） |

### 3.4 stem 语义复核（修复方新增结论是否成立）

`hdev new other.hdvp --procedure othername --verify-driver`：

- 生成时给出提示：「HALCON 的外部调用名取文件主名 `other`，不是 `<procedure name="othername">`」
- driver 调用的是 `other ()` → `hrun` **exit 0**
- 另一份 driver 改调 `othername ()` → **exit 127 / unresolved procedure call: 2: othername**

结论：修复方关于「调用名取 stem」的判断在本机成立，driver 生成逻辑与之一致。

**D2 结论：PASS。**

---

## 4. D3 复验：重名 procedure 先落盘（原 P3）

全部在 `tmp/m7-qa-logs-r2/d3/` 内执行，逐组检查退出码**与文件是否产生**：

| 用例 | exit | 提示 | 目标文件 | 判定 |
|---|---|---|---|---|
| `--procedure helper --procedure helper` | 1 | `procedure 重名: helper … [helper]` | **不存在** | PASS |
| `--procedure main`（与内置 main 冲突） | 1 | `procedure 重名: main` | **不存在** | PASS |
| `--procedure x --procedure y --procedure x` | 1 | `procedure 重名: x` | **不存在** | PASS |
| 先建文件，再 `--overwrite` + 重名 | 1 | 同上 | **sha256 不变**（`386659e2…`） | PASS |

库级（不经 CLI）：

```
render((spec, spec)) -> HDevelopWriteError: procedure 重名: same；同一个文件内 procedure 名必须唯一
                        location=same
```

异常在**字符串拼接之前**抛出（`render()` 开头查重），调用方拿不到半成品文本。

**D3 结论：PASS。**

---

## 5. T7-1 单测复跑

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m pytest -q \
  tests/test_writers_hdevelop.py tests/test_cli_hdev.py
# 61 passed in 0.38s        exit 0
```

构成（`--collect-only` 实数）：生成器 **45** + CLI **16**。
D1/D2/D3 相关回归**逐条实际执行并 PASSED**（`t7-1-d123-regressions.log`）：

```
test_validate_accepts_empty_or_blank_comment[<c></c>]                        PASSED
test_validate_accepts_empty_or_blank_comment[<c>   </c>]                     PASSED
test_validate_accepts_empty_or_blank_comment[<c/>]                           PASSED
test_validate_accepts_empty_or_blank_comment[<c>\n  </c>]                    PASSED
test_validate_still_flags_non_empty_comment_without_star_after_blank_one     PASSED
test_duplicate_procedure_is_rejected_before_rendering                        PASSED
test_duplicate_main_from_render_program_extra_is_rejected                    PASSED
test_verification_driver_imports_and_calls_library                           PASSED
test_verification_driver_works_with_full_path_and_case                       PASSED
test_new_hdvp_never_suggests_running_library_directly                        PASSED
test_new_hdvp_with_verify_driver_emits_runnable_driver                       PASSED
test_check_hdvp_suggests_driver_not_direct_run                               PASSED
test_new_rejects_duplicate_procedure_without_writing_file                    PASSED
```

上一轮 48 项 + 本轮新增 13 项 = 61，与修复方自述数量一致。

**T7-1 结论：PASS。**

---

## 6. T7-2 真实 HALCON 24.11.1.0 + T7-3 七工具回归

### 6.1 T7-2 作者脚本独立复跑（不是引用自述日志）

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe scripts/e2e_m7_hdev.py --keep
# exit 0
```

```
[PASS] 生成最小脚本 + hrun -b -P — exit=0 file=minimal.hdev
[PASS] 中文/尖括号/& 转义 + --dump 取值 — exit=0 dump=42
[PASS] 生成的 .hdvp 被 main 调用（exit 0，Count=1） — exit=0
[PASS] 纯文本假 .hdev 被拒绝且指向格式问题 — exit=4294967295 xml_error=True
[PASS] 空/纯空白 <c> 真实可加载且静态检查放行 — hrun_exit=0 static_ok=True
[PASS] .hdvp 直接运行为非 0，driver（import+调用）为 0 — direct_exit=4294967295 driver_exit=0
[PASS] 重复生成字节一致 — sha256_equal=True
M7_REAL_HALCON: PASS
```

7 项全 PASS，后两项为本次修复新增用例，与修复方自述逐行一致（伪造风险排除）。
另验 SKIP 分支仍诚实：

```bash
HALCONROOT="" PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe scripts/e2e_m7_hdev.py \
  --halcon-root "D:/nonexistent-halcon"
# SKIP: 未找到 HALCON 24.11 的 hrun.exe，T7-2 真实加载未验证（这不是 PASS…）
# exit 0
```

### 6.2 T7-3 既有回归

```bash
.venv/Scripts/python.exe -m pytest -q tests/test_mcp_tools.py \
  tests/test_mcp_stdio_server.py tests/test_readers_hdevelop.py tests/test_cli.py
# 77 passed in 12.18s   exit 0
```

### 6.3 T7-3 自建 stdio 子进程往返（不复用测试夹具）

自建合成 HALCON 树 + 独立索引 home，真实子进程完成 `initialize → tools/list → tools/call`：

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe tmp/m7-qa-logs-r2/r2_stdio.py
# 34 PASS / 0 FAIL, R2_STDIO_FAILS=0, exit 0
```

覆盖：`serverInfo=halcon-knowledge 0.1.0`；`tools/list` 恰好 7 个且名称集合与旧契约一致；
七个工具的 `input_schema.properties` 逐项与预期一致；`generating` 指南含 14 个必需要素
（`<hdevelop`、`procedure name="main"`、`<c>*`、`<l>`、`hrun.exe -b -P`、`--dump=`、
`halcon-mcp hdev new`、`未真实运行`、`not a valid XML file`、`--verify-driver`、
`不能直接当脚本执行`、`非空注释`、`空/纯空白`、`必须真实调用一次`）且**不含**把
`hrun -b -P "lib.hdvp"` 当可用命令的写法；`read_example` 的 `source_format` /
`code_view` / `raw_xml_note` / 双行号契约（`procedure_body_flattened` + `xml_file_line`）未变；
`examples` 主题仍提醒「展开代码 ≠ 原始 XML」；`get_operator` / `search_knowledge` /
`search_examples` / `get_guide_links` 均正常返回。

> 说明：本轮首次运行该脚本时出现 6 条 FAIL，经诊断为**我的断言写法错误**（对 `json.dumps`
> 后的转义文本做匹配），修正为在反序列化内容上匹配后全绿；同一批断言也确认了
> `read_guide_section` 的真实参数是 `guide_id / section_or_page / max_chars`（M7 之前即如此）。
> 此处如实记录，不掩盖中途失败。

### 6.4 工具签名静态 diff（M7 前后）

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe tmp/m7-qa-logs-r2/sig_diff.py
# pre tools = 7 / post tools = 7 / 名称集合相同 = True
# ALL_PARAMS_UNCHANGED=True
# 仅 halcon_usage_guide desc_same=False（描述文本新增 generating 主题）
```

`mcp_server.py` 在 `4976f3e→67174de` 之间**零改动**。

### 6.5 全量回归与静态检查

```bash
.venv/Scripts/python.exe -m pytest -q                        # 325 passed in 73.48s, exit 0
.venv/Scripts/ruff.exe check src tests scripts packaging      # All checks passed!, exit 0
.venv/Scripts/mypy.exe                                       # Success: no issues found in 25 source files, exit 0
```

**T7-2 / T7-3 结论：均 PASS。**

---

## 7. G7 判定

> **G7：Agent 无须人工 XML 修复即可生成一份可以严格加载的 .hdev。**

本轮独立重跑的证据链：

1. `halcon-mcp hdev new out.hdev` 一条命令产出脚本，无需手写 XML；
2. 该脚本 `hrun.exe -b -P` **exit 0**（真实 HALCON 24.11.1.0，本轮复跑）；
3. 中文注释 + `<`/`>`/`&` 转义同样 exit 0，`--dump=Answer` 取回 `42`；
4. 生成的 `.hdvp` 被 `import` + 真实调用成功（`Count=1`；另用带参库自建 driver 得 `Count=1`）；
5. 反向证据：纯文本假 `.hdev` 必失败（0xFFFFFFFF），报错指向 XML 格式；
6. 重复生成逐字节一致（`sha256` 相同）；
7. **辅助路径成立**：手工/官方文件的 `hdev check` 不再对合法文件误报（916 个官方示例 0 条诊断），
   这正是一轮验收中削弱「无须人工 XML 修复」的那一环，本轮已闭合。

**G7：达成（主路径 + 辅助路径）。**

---

## 8. 本轮新增观察项（非阻塞，不影响放行）

以下三条为本轮独立复验**新发现**，均不在必修清单内，建议在 M8 期间顺带处理或写入已知限制。

### O1（P3，假阴性边界）Unicode 空白与 HALCON 判定不一致

D1 的修复使用 Python `str.strip()` 判定「空注释」，而 `str.strip()` 把 **NBSP(U+00A0)**、
**全角空格(U+3000)** 也算空白；HALCON 只接受 ASCII 空白。实测（`d1/d1-unicode-space.log`）：

| `<c>` 内容 | `hdev check` | `hrun` | 是否一致 |
|---|---|---|---|
| `\u00a0`（NBSP） | ok=True | **0xFFFFFFFF**（invalid program line） | **不一致（假阴性）** |
| `\u3000`（全角空格） | ok=True | **0xFFFFFFFF** | **不一致（假阴性）** |
| `\u00a0\u00a0` | ok=True | **0xFFFFFFFF** | **不一致** |
| `' \u00a0'` | ok=True | **0xFFFFFFFF** | **不一致** |
| `'   '`（ASCII 空格） | ok=True | 0 | 一致 |
| `\u00a0* 注释` | ok=True | **0xFFFFFFFF** | **不一致**（NBSP 在星号前也不被 HALCON 接受） |
| `\t* 注释` / `'  * 注释'` / `'\n    * 注释'` | ok=True | 0 | 一致 |

影响面：全量扫官方 916 个示例，此类节点 **0 个**（`d1-unicode-space.log` 末行 `count= 0`），
因此不影响官方文件与真实使用；只在「从网页/富文本粘贴注释」时可能出现静态检查放行、
`hrun` 却失败。不构成阶段阻塞，但**说明 `hdev check` 的静默假阴性边界比文档描述的略宽**。
建议修复方向：把空判定改为只认 ASCII 空白（`content.strip(" \t\r\n")`），或在 warning 中提示。

### O2（P3，可用性）自动 driver 对「后来加了参数的库」会失败且报错不直观

`render_verification_driver` 生成的是无参调用 `<stem> ()`（源码 docstring 已注明「有参数时请自行补实参」）。
自建带参库实测（`d2/d2-param-limitation.log`）：

```
param_driver_exit=4294967295
Error loading withparam_verify.hdev: Error(s) in procedure 'main':
there is an invalid program line: 5
```

CLI 生成的骨架库本身无参数，因此 `hdev new ... --verify-driver` 当场可用；但 Agent 后续给库加参数后，
**旧 driver 会以 `invalid program line` 失败**（而不是「参数个数不符」），容易被误读为「库坏了」。
建议在 driver 注释或 CLI 提示里写明「库签名改变后需重新生成 driver」。

### O3（P3，一致性）`--verify-driver` 在 driver 写盘失败时会留下已写好的库文件

`hdev new q.hdvp --procedure q --verify-driver`，当 `q_verify.hdev` 已存在而未加 `--overwrite`：

```
regen_exit=1
生成失败: 目标文件已存在: q_verify.hdev（需要覆盖请显式指定）
q.hdvp_exists= True   q_verify_exists= True
q.hdvp check_exit= 0  -> 库本身完整可用
```

即整体返回 1，但库文件已落盘（内容合法、可加载）。这和 D3「重名不留文件」不同——D3 是渲染期拒绝，
此处是第二个文件写盘时的覆盖保护触发。风险很低（残留的是**合法**文件，且 stderr 明确说明原因），
但若要求「命令失败即无副作用」，应在写盘前先统一检查两个目标是否存在。

---

## 9. 未验证项与风险（如实标注）

1. **UNVERIFIED：无 HALCON 物理机器上的完整安装态端到端**。本轮只验证了 SKIP 分支（`HALCONROOT=""` +
   假 root）会诚实降级并返回 0，不等于在无 HALCON 机器上装包跑通。
2. **UNVERIFIED：HALCON 24.11.1.0 之外的版本**。所有格式结论仍只来自本机 24.11.1.0。
3. **设计边界（非缺陷）**：`hdev check` 不判定算子合法性、不判定算法正确性。
   本轮 `fread_bytes.hdev`（check 0 / hrun 127，缺输入文件）与 `two_stmt_one_l` 类用例继续印证这一点。
   `multiline_statement` 仍是 warning（静态无法区分「折行」与「两条语句」），**不能作为唯一门禁**。
4. **O1 的假阴性**（Unicode 空白）属于同一类边界：静态检查通过 ≠ HALCON 可加载。
5. **未触碰**：ACL/SID、安装器、HALCON 安装目录、用户原始图像（`halcon test/test img.png` 等）、
   Codex/Claude Code 配置——按任务边界全程未访问或修改。

> 注 1（编码问题如实记录）：本机控制台默认 cp950，未设 `PYTHONIOENCODING=utf-8` 时，
   `python -m halcon_mcp.cli.main --help`、`scripts/e2e_m7_hdev.py` 的 SKIP 分支、以及我自建脚本的打印
   都曾抛 `UnicodeEncodeError`（cp950 无法编码中文）。这与代码逻辑无关，属于环境编码；
   本轮正式证据一律带 `PYTHONIOENCODING=utf-8` 重跑。任何复现者若不设该变量，会看到同类异常。

---

## 10. 产品源码未被本轮修改（自证）

```bash
git diff --stat                                            # 空
git diff --name-only -- src tests scripts README.md AGENTS.md docs packaging | wc -l   # 0
git status --porcelain
# ?? docs/agent-runtime-development-plan-v0.2.md   （验收前已存在）
# ?? docs/agent-runtime-development-plan.md        （验收前已存在）
# ?? docs/orca-codex-runtime-coordinator-prompt.md （验收前已存在）
# ?? docs/runtime-acceptance/M7-acceptance.md      （一轮验收报告，已存在）
# ?? docs/runtime-acceptance/M7-acceptance-r2.md   （本轮新增，本报告）
# ?? "halcon test/"                                （用户原始材料，未动）
ls *.hdev *.hdvp                                           # 根目录无残留
git rev-parse --short HEAD                                 # 67174de（与验收对象一致）
```

本轮写入仅两处：本报告 `docs/runtime-acceptance/M7-acceptance-r2.md`、
证据目录 `tmp/m7-qa-logs-r2/**`（124 个文件，`tmp/` 已被 `.gitignore` 第 24 行忽略）。

---

## 11. 证据文件索引（`tmp/m7-qa-logs-r2/`）

| 文件 | 内容 |
|---|---|
| `d1/d1-evidence.log` | D1 八种 `<c>` 形态：check exit + 真实 hrun exit 逐项对照 |
| `d1/d1-edge.log` | D1 前导空格/星号前空格/`.hdvp` 内空注释 |
| `d1/d1-official-sweep.log` | 官方 916 / 整树 1011 全量复扫（0 诊断） |
| `d1/d1-old-rule-counterproof.log` | 旧规则下 90 文件 / 450 节点会被误杀的反证 |
| `d1/d1-official-sample-real.log` | 4 个含空注释官方示例的真实 hrun 复核 |
| `d1/d1-unicode-space.log`、`d1-star-only.log` | O1 Unicode 空白 / 裸星号边界 |
| `d2/d2-evidence.log` | D2：无 driver 提示、`--verify-driver` 生成、driver/库真实运行 |
| `d2/d2b-evidence.log` | D2：带参库真实计算（Count=1）、坏库 import vs 调用、`hdev check` 提示 |
| `d2/d2-param-limitation.log` | O2 带参库 driver 失败形态 |
| `d2/d2-partial-write.log` | O3 部分落盘观察 |
| `d2/d2-exitcode-bridge.log` | exit 127（bash）↔ 0xFFFFFFFF（Python）映射 |
| `d3/d3-evidence.log` | D3 五组重名用例（含 `--overwrite` 下 sha256 不变） |
| `t7-1-pytest.log` / `t7-1-verbose.log` / `t7-1-collect.log` | T7-1：61 passed（45+16）与逐条用例名 |
| `t7-1-d123-regressions.log` | D1/D2/D3 回归用例 13 条逐条 PASSED |
| `t7-2-e2e.log` | T7-2 真实 HALCON 7/7 PASS |
| `t7-2-skip-branch.log` | SKIP 分支诚实降级 |
| `t7-3-regression.log` | T7-3 既有 77 passed |
| `t7-3-stdio-independent.log` / `r2_stdio.py` | 自建 stdio 往返 34 项断言 0 FAIL |
| `t7-3-signature-diff.log` / `sig_diff.py` | AST 静态签名 diff（参数零变化） |
| `full-pytest.log` / `ruff.log` / `mypy.log` | 全量 325 passed / All checks passed / 25 files clean |
| `edge-evidence.log` | `.hdev` 加 `--verify-driver` 无副作用、stem 语义反证 |
| `stdio-home/`、`partial/`、`d1/…hdev` 等 | 本轮自建测试输入与合成安装树 |

---

## 12. 阶段门禁结论

### 逐项判定

| 项 | 结论 |
|---|---|
| D1 空注释误报 | **PASS**（5 种空形态放行；非空无星号仍报错；官方 916 示例 0 假阳性；旧规则反证 90 文件） |
| D2 `.hdvp` 指引 | **PASS**（不再给直接运行命令；`--verify-driver` 可执行；库直跑必失败；stem 语义验证） |
| D3 重名落盘 | **PASS**（渲染期拒绝；4 组用例无残留；`--overwrite` 下原文件不变） |
| T7-1 | **PASS**（61 passed） |
| T7-2 | **PASS**（真实 HALCON 24.11.1.0，无 SKIP） |
| T7-3 | **PASS**（77 passed + 自建 34 项 + 静态签名 diff） |
| 全量 pytest / ruff / mypy | **PASS**（325 / clean / clean） |
| 工作树只含验收证据 | **PASS** |

### 是否允许进入 M8：**允许（无条件）**

理由：

1. 一轮验收列出的三项必修缺陷（D1 P2、D2 P1、D3 P3）**全部经独立重跑确认关闭**，且每项都有
   「正向可用 + 反向仍拦」的双向证据，不是只把告警降级；
2. M7 的核心纪律（「未真实运行不得称 PASS」与「工具给的验证命令必须真的能跑」）在真实 HALCON 上闭合：
   本轮所有推荐的验证命令都逐条实际执行并得到预期退出码；
3. 旧七工具契约零退化（77 回归 + 34 项自建 stdio + AST 参数 diff 全绿），未新增 MCP 工具，
   没有越过 M7 的范围进入 M8 的执行能力；
4. 全量 325 项测试、ruff、mypy 干净。

**建议（非前置条件）**：M8 开工后顺带处理 O1（Unicode 空白假阴性）、O2（driver 参数提示）、
O3（双文件写盘无副作用），并把三条写入「已知限制」章节。

**不得**：因 D1 修复而宣称 `hdev check` 等于可加载性——O1 与 `multiline_statement` 都仍是静默假阴性边界，
门禁仍必须以 `hrun` 退出码为准。
