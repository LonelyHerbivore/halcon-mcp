# M7 开发与验收报告：合法 .hdev 模板与生成规范

- 阶段：M7（P0，HALCON Agent Runtime v0.2 的第一个阶段）
- 依据：`docs/agent-runtime-development-plan-v0.2.md` §1「M7 — P0：合法 .hdev 模板与生成规范」
- 日期：2026-10-24
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12 / HALCON 24.11.1.0
  （`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`，`hrun.exe` 位于 `bin\x64-win64`）
- 结论：**T7-1 / T7-2 / T7-3 全部通过，G7 达成**。旧七工具契约无退化，知识 MCP 仍只读。

---

## 1. 背景与目标

`halcon test/ClaudeCode会话分析/03_复盘与改进建议.md` 记录的直接根因：Agent 查得到算子
签名，却把**纯文本** HDevelop 语句保存成 `.hdev`，`hrun.exe` 报
`The file is not a valid XML file`，交付因此不闭环，且没有任何工具告诉它正确形态。

M7 的目标不是「让 Agent 会写 HALCON 算法」，而是补齐**格式这一层地基**：

1. 给出经本机 HALCON 24.11 实测过的 `.hdev` / `.hdvp` XML 骨架与生成器；
2. 让 Agent 能用一条 CLI 命令产出**可严格加载**的脚本，再逐步扩展算法；
3. 用工具结果明确区分「解析出的代码行」与「磁盘上的原始 XML 文件」；
4. 立下纪律：**没跑过 `hrun` 就不能写 PASS**。

---

## 2. 交付物清单

### 2.1 新增代码

| 文件 | 作用 |
|---|---|
| `src/halcon_mcp/writers/__init__.py` | 生成器包说明（与 `readers` 对称，只生成不执行） |
| `src/halcon_mcp/writers/hdevelop.py` | Python 原生 HDevelop XML 生成器：主程序与 procedure 骨架、`Parameter` / `BodyItem` / `ProcedureSpec` 模型、XML 转义、确定性输出、写盘 |
| `src/halcon_mcp/writers/validate.py` | 静态结构校验与错误定位：`validate_text` / `validate_file`，输出 `code/message/severity/procedure/body_line/physical_line` |

### 2.2 修改代码

| 文件 | 改动 |
|---|---|
| `src/halcon_mcp/cli/main.py` | 新增 `hdev new` / `hdev check` 子命令；`COMMANDS` 增加 `hdev`；生成时优先取本机安装版本 |
| `src/halcon_mcp/server/tools.py` | `halcon_usage_guide` 新增 `generating` 主题（XML 模板 + 规则 + 真实验证命令 + 未运行不称 PASS）；`examples` 主题补充「展开代码行 ≠ 原始 XML」；`workflow` 增加落地步骤；`read_example` 新增 `source_format` / `code_view` / `raw_xml_note` |
| `src/halcon_mcp/server/mcp_server.py` | `halcon_usage_guide` 工具描述补充 `generating` 主题 |
| `README.md` | 新增「生成可加载的 .hdev（M7）」章节 |
| `AGENTS.md` | 更新优先级到 M7 完成 / 下一步 M8；新增「M7 生成规范（强制）」 |
| `docs/decisions.md` | 新增 2026-10-24 决策：M7 生成规范、旧 MCP 契约不变、验证纪律、执行能力仍不在本阶段 |

### 2.3 新增测试与验证脚本

| 文件 | 作用 |
|---|---|
| `tests/test_writers_hdevelop.py` | T7-1 单测（36 项）：中文注释、尖括号/`&` 转义、换行、空输入、错误 XML、重复生成、参数分组、写盘编码等 |
| `tests/test_cli_hdev.py` | CLI 契约（12 项）：生成/拒绝覆盖/幂等/`--procedure`、`check` 的物理行与 body 行定位、`--require-main` |
| `tests/test_mcp_tools.py`（扩充） | T7-3：`generating` 指南内容断言、`read_example` 原始 XML 字段断言 |
| `scripts/e2e_m7_hdev.py` | T7-2 真实 HALCON 验证（无 HALCON 时打印 SKIP，返回 0，绝不伪造 PASS） |

**未修改**：HALCON 安装目录、用户原始图像（`halcon test/test img.png`、`detect_coins_result.png`）、
Windows ACL/SID 相关、安装器、Codex/Claude Code 配置。未新增任何 MCP 工具（仍为七个）。

---

## 3. 本机 HALCON 实测得到的格式事实

以下每条都用 `hrun.exe -b -P` 在本机 HALCON 24.11.1.0 上验证过，是生成器与指南的依据。

| # | 事实 | 证据 |
|---|---|---|
| 1 | `.hdev` 是 UTF-8 XML，根为 `<hdevelop file_version="1.2" halcon_version="24.11.1.0">` | 生成的最小脚本 `exit=0` |
| 2 | 语句进 `<l>`，注释进 `<c>`；官方 916 个示例的 `<body>` 子元素只有 `l` / `c`（46545 / 25474 个） | 全量统计 `F:\...\examples\hdevelop` |
| 3 | **`<c>` 文本必须以 `*` 开头**，否则 `invalid program line` | `<c>无星号注释</c>` → exit 127 |
| 4 | 文本必须按 XML 转义；转义后中文注释/尖括号/`&` 可加载并可 `--dump` 取值 | `Answer := 40 + 2` → `--dump=Answer` 得 42 |
| 5 | 执行入口是名为 `main` 的 procedure | 只有 `my_proc` 的 `.hdev` 不执行 body（exit 0 但没有任何效果） |
| 6 | `.hdvp` 不能直接当脚本运行（缺 `main`） | `hrun -b -P proc.hdvp` → exit 127 |
| 7 | `.hdvp` 可被 `import 'x.hdvp'` 或 `-p <目录>` 引用；`-p` 目录下**文件名须与 procedure 名一致** | 改名后调用 → `unresolved procedure call` |
| 8 | 同一 `.hdev` 可含多个 procedure（先 `main` 后其它） | `main + helper` 生成物 exit 0 |
| 9 | procedure 调用签名顺序恒为 `io → oo → ic → oc`，与 `<interface>` 中段的书写顺序无关 | 打乱段序仍按此顺序传参 |
| 10 | 单条语句折行可加载（换行当空白），但两条语句塞进同一 `<l>` 报 `invalid program line` | `a := 1 +\n2` 得 3；`a :=1\nb :=2` exit 127 |
| 11 | 纯文本改名 `.hdev` 一律失败 | `not a valid XML file`，exit 127 |
| 12 | `-d Count` 是**短选项但需要 ` ` 粘着变量名的语法陷阱**；`--dump=Count` 稳定可用 | `-d Count` 被当成文件名：`Unable to open file '...\Count'` |
| 13 | BOM、CRLF、无 XML 声明三种变体 HALCON 均可加载 | 三种各 exit 0 |
| 14 | 缺 `<docu>`、缺 `<interface>`、`<body>` 自闭合、未知 body 子元素、缺 `halcon_version`：HALCON 都能加载（只是不规范） | 逐项 exit 0 |

> 结论应用：生成器输出**完整规范形态**（含 `interface` / `docu` / `<parameters />`），
> 而不是「HALCON 恰好能读的最小怪形态」；校验器把「HALCON 能加载但不规范」的项
> 降为 warning（如缺 `interface`），把真正会失败的项（`<c>` 无星号、重名 procedure、
> 缺 `main`）判为 error。

---

## 4. 设计要点

### 4.1 生成器（`writers/hdevelop.py`）

- **模型化输入**：`Parameter(name, base_type, direction, dimension)`、
  `BodyItem(kind, text)`、`ProcedureSpec(name, parameters, body)`；构造时即校验标识符、
  `base_type`（仅 `ctrl`/`iconic`）、`direction`、重名参数，非法输入不产出文件。
- **两个入口**：`render_program()`（主程序，可直接 `hrun`）与 `render_procedure()`
  （`.hdvp` 库，拒绝命名为 `main`）。
- **注释规范化**：调用方写不写 `*`、写几个 `*` 都统一成 `* 文本`；空注释行渲染成
  裸 `*`；多行注释拆成多个 `<c>`（官方示例的 `<c>` 内含换行数为 0）。
- **语句拒绝换行**：无法从字符串区分「一条语句折行」与「两条语句」，因此显式拒绝，
  保证产出必可加载，并带 `location`（`<procedure> 第 N 行`）供 CLI 直接报给用户。
- **确定性**：无时间戳、无随机顺序、固定缩进与 LF 行尾；同样输入逐字节相同
  （`test_repeated_generation_is_byte_identical`）。
- **转义**：文本节点转 `& < >`；属性值额外转 `"`。生成物可被项目既有
  `readers/hdevelop.py` 原样读回（读写两侧对齐测试）。

### 4.2 校验器（`writers/validate.py`）

输出**两套行号**，解决「HDevelop 报错该往哪看」：

- `physical_line`：节点在 `.hdev` 文件中的物理行（可直接按行打开）；
- `body_line`：procedure body 展平后的行号（与 `readers` 的
  `procedure_body_flattened` 一致）。

诊断码：`empty_source` / `not_xml` / `xml_parse_error` / `wrong_root` /
`missing_procedure_name` / `invalid_procedure_name` / `duplicate_procedure` /
`missing_body` / `missing_interface`(warn) / `unknown_body_element`(warn) /
`comment_without_star` / `empty_statement`(warn) / `multiline_statement`(warn) /
`no_procedures` / `missing_main` / `unreadable` / `not_utf8`。

编码处理：读文件用 `utf-8-sig`（HALCON 实测接受 BOM），非 UTF-8 明确报 `not_utf8`
而不猜测编码。

### 4.3 CLI

```
halcon-mcp hdev new   <out.hdev|out.hdvp> [--procedure NAME]... [--halcon-version V]
                                          [--overwrite] [--json]
halcon-mcp hdev check <file> [--require-main] [--json]
```

- `new` 成功后打印**下一步真实验证命令**与「未真实运行过就不要声称通过」提示；
  默认拒绝覆盖已有文件（保护 Agent 手写的脚本）。
- `--halcon-version` 缺省时读本机安装的 `version.txt`，读不到才用 `24.11.1.0`（不臆造）。
- 退出码：成功 0；生成/校验失败 1；用法错误 2。诊断一律走 stderr，`--json` 走 stdout。

### 4.4 MCP 工具变更（仅文档性，不新增工具）

- `halcon_usage_guide` 新增 `topic="generating"`：XML 模板、12 条实测规则、CLI 用法、
  `hrun` 验证命令、「未真实运行不得称 PASS」。
- `halcon_usage_guide(topic="examples")` 增加「展开的代码行 ≠ 磁盘上的原始 XML 文件」。
- `read_example` 新增三个字段：`source_format="hdevelop_xml"`、
  `code_view="flattened_procedure_body"`、`raw_xml_note`。
- **七工具名称、参数与其余字段完全未变**（stdio 契约测试通过）。

---

## 5. 验收结果

### 5.1 T7-1 单测：结构与稳定性

命令（项目根，POSIX）：

```bash
.venv/Scripts/python.exe -m pytest -q tests/test_writers_hdevelop.py tests/test_cli_hdev.py
```

结果：`48 passed`（生成器 36 + CLI 12）。日志：`tmp/m7-logs/t7-1-t7-3-pytest.log`
（该日志含 T7-3 回归，共 125 项通过）。

覆盖矩阵：

| 场景 | 用例 |
|---|---|
| 中文注释 | `test_chinese_comment_round_trips_through_parser`、`test_comment_star_is_normalized_and_not_doubled` |
| 尖括号 / `&` | `test_angle_brackets_and_ampersand_are_escaped` |
| 换行 | `test_multiline_comment_becomes_multiple_c_nodes`、`test_statement_with_newline_is_rejected`、`test_validate_warns_on_multiline_statement` |
| 空输入 | `test_empty_input_is_rejected`、`test_empty_statement_is_rejected`、`test_empty_body_still_renders_valid_xml` |
| 错误 XML | `test_validate_rejects_plain_text_with_actionable_message`、`test_validate_reports_xml_physical_line`、`test_validate_file_reports_missing_file_and_bad_encoding` |
| 重复生成 | `test_repeated_generation_is_byte_identical`、`test_new_repeated_generation_is_byte_identical` |
| 输出结构/签名稳定 | `test_minimal_program_has_required_structure`、`test_statement_goes_into_l_and_comment_into_c`、`test_procedure_parameters_are_grouped_in_hdevelop_order`、`test_generated_file_is_readable_by_existing_reader` |

### 5.2 T7-2 真实 HALCON：严格加载

命令：

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe scripts/e2e_m7_hdev.py --keep \
  > tmp/m7-logs/t7-2-e2e.log 2>&1
```

结果（`tmp/m7-logs/t7-2-e2e.log`，退出码 0）：

```
[info] hrun: F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady\bin\x64-win64\hrun.exe
[PASS] 生成最小脚本 + hrun -b -P — exit=0 file=minimal.hdev
[PASS] 中文/尖括号/& 转义 + --dump 取值 — exit=0 dump=42
[PASS] 生成的 .hdvp 被 main 调用（exit 0，Count=1） — exit=0
[PASS] 纯文本假 .hdev 被拒绝且指向格式问题 — exit=4294967295 xml_error=True
[PASS] 重复生成字节一致 — sha256_equal=True
M7_REAL_HALCON: PASS
```

说明：

- 第五项 `exit=4294967295` 即 Windows 的 `-1`（`hrun` 在加载失败时的退出码形态）；
  **它就是失败证据**，`xml_error=True` 表示报错文本含 `not a valid XML file`/`XML`。
- `.hdvp` 用例先 `gen_image_const` + `gen_image_proto` 造 20×20 常值图，再调用生成的
  `count_dark`，`--dump=Count` 得 `1`，证明 procedure 骨架的接口、body、docu 与调用
  签名顺序都对。
- 脚本无 HALCON 时打印
  `SKIP: 未找到 HALCON 24.11 的 hrun.exe，T7-2 真实加载未验证（这不是 PASS…）`
  并返回 0；文档与报告据此类输出必须标 SKIP/UNVERIFIED。

### 5.3 T7-3 旧七工具契约回归 + 生成指南内容

命令：

```bash
.venv/Scripts/python.exe -m pytest -q \
  tests/test_mcp_tools.py tests/test_mcp_stdio_server.py tests/test_readers_hdevelop.py \
  tests/test_cli.py
```

结果：全部通过（含 stdio `initialize → tools/list → tools/call` 真实子进程往返）。

- `tools/list` 仍为**七个**工具，`get_operator` / `read_example` / `get_guide_links`
  的 JSON Schema 未变。
- `read_example` 仍为 `procedure_body_flattened` + `physical_line`，新增的三个字段
  只增不改。
- 新增断言：
  - `test_usage_guide_generating_has_template_and_verification_command`：模板含
    `<hdevelop` / `<procedure name="main">` / `<c>*` / `<l>`；含 `hrun.exe -b -P`、
    `--dump=`、`halcon-mcp hdev new`、「未真实运行不得称 PASS」、明确否定纯文本改名。
  - `test_usage_guide_examples_warns_flattened_code_is_not_raw_xml`：含
    「展开的代码行 ≠ 磁盘上的原始 XML 文件」与 `not a valid XML file`。
  - `test_read_example_distinguishes_flattened_code_from_raw_xml`。

### 5.4 全量回归

命令与结果：

```bash
.venv/Scripts/python.exe -m pytest -q          # 312 passed in 81.91s
.venv/Scripts/ruff.exe check src tests scripts packaging   # All checks passed!
.venv/Scripts/mypy.exe                          # Success: no issues found in 25 source files
```

日志：`tmp/m7-logs/full-pytest.log`。

> 一次中途运行时 `tests/test_check_gate.py::test_check_sh_end_to_end_fails_without_uv_and_still_runs_static_checks`
> 失败，原因是当时 `cli/main.py` 有 mypy 类型错误（`_procedure_skeleton` 返回 `object`），
> 导致 `check.sh` 里 `[PASS] mypy` 断言不成立。修正注解后 mypy 干净、该用例独立复跑 8 项全过，
> 最终全量 312 项通过。这里如实记录，不掩盖中途失败。

---

## 6. G7 判定

> **G7：Agent 无须人工 XML 修复即可生成一份可以严格加载的 .hdev。**

达成，证据链：

1. `halcon-mcp hdev new out.hdev` 一条命令产出脚本（无需手写 XML）；
2. 该脚本 `hrun.exe -b -P` 退出码 0（真实 HALCON 24.11.1.0）；
3. 生成物含中文注释与转义字符时同样 exit 0，且 `--dump` 能取回变量；
4. 生成的 `.hdvp` 能被 `import` 并调用成功；
5. 反向证据：纯文本假 `.hdev` 必失败，错误文本指向 XML 格式；
6. 重复生成逐字节一致，可复现。

---

## 7. 已知限制与未验证项（UNVERIFIED）

1. **不验证算子调用合法性**：`hdev check` 与生成器只保证 XML 结构；语句里写错算子
   或参数只有 HALCON 能判定。
2. **不验证算法正确性**：本阶段没有执行、没有对象观察；金币数是否为 16 与 M7 无关
   （属于 M9/M12）。
3. **未测 HALCON 之外的版本**：所有格式结论来自本机 24.11.1.0，不支持也不猜测其它版本。
4. **未在无 HALCON 机器上端到端跑过**：`scripts/e2e_m7_hdev.py` 的 SKIP 分支逻辑经过
   代码审查与参数推导，但**没有在物理无 HALCON 的机器上真实执行**——标注 UNVERIFIED。
5. **未实现执行能力**：HDevEngine / hrun 适配、对象检查、Viewport 全部属于 M8+；
   本阶段不新增 Runtime MCP，旧知识 MCP 仍只读。
6. **`<c>` 星号要求**是硬约束，生成器自动补；但手工编辑的文件若去掉星号仍会失败，
   校验器会报 `comment_without_star`（含 body_line 与 physical_line）。
7. **`.hdvp` 文件名必须与 procedure 名一致**（`-p` 目录方式加载时）。生成器不强制文件名，
   因为 `import` 方式不受此限；这一点写在生成指南与 `docs/decisions.md` 里。

---

## 8. 复现命令汇总（POSIX）

```bash
cd "D:/Halcon MCP"

# 依赖与静态检查
.venv/Scripts/ruff.exe check src tests scripts packaging
.venv/Scripts/mypy.exe

# T7-1 单测
.venv/Scripts/python.exe -m pytest -q tests/test_writers_hdevelop.py tests/test_cli_hdev.py

# T7-3 七工具契约回归
.venv/Scripts/python.exe -m pytest -q \
  tests/test_mcp_tools.py tests/test_mcp_stdio_server.py tests/test_readers_hdevelop.py tests/test_cli.py

# 全量回归
.venv/Scripts/python.exe -m pytest -q

# T7-2 真实 HALCON（需要本机 HALCON 24.11；否则打印 SKIP）
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe scripts/e2e_m7_hdev.py --keep \
  > tmp/m7-logs/t7-2-e2e.log 2>&1

# 手工核对生成物
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m halcon_mcp.cli.main hdev new tmp/demo.hdev --overwrite
"F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/bin/x64-win64/hrun.exe" -b -P tmp/demo.hdev
echo "exit=$?"
```

日志目录 `tmp/m7-logs/`（`tmp/` 已在 `.gitignore` 中，日志不入库）。

---

## 9. 与 v0.2 计划的对应

| 计划要求 | 落地情况 |
|---|---|
| 1. Python 原生 HDevelop XML 生成器，主程序与 Procedure 两种骨架，代码进 `l`、注释进 `c`，XML 转义，不把纯文本改名 | `writers/hdevelop.py`：`render_program` / `render_procedure` / `minimal_program`；`HDevelopWriteError` 拒绝纯文本形态输入（含换行语句） |
| 2. `halcon_usage_guide` 新增生成、验证指南；`read_example` 明确「展开的代码行不等于磁盘原始 XML」 | `topic="generating"`；`examples` 主题补充；`read_example` 三个新字段 |
| 3. CLI 生成最小脚本、解析错误定位 | `hdev new` / `hdev check`，双行号定位 |
| T7-1 单测（中文注释、尖括号、换行、空输入、错误 XML、重复生成、结构与签名稳定） | 36 项生成器 + 12 项 CLI |
| T7-2 真实 HALCON `hrun -b -P` 返回 0；纯文本假 `.hdev` 明确失败 | `scripts/e2e_m7_hdev.py` 五项全 PASS（日志见 §5.2） |
| T7-3 七工具契约回归 + 指南含可执行模板/真实验证命令/未运行不称 PASS | 全量回归通过；新增断言见 §5.3 |
| G7 | 达成（§6） |
| 不实现 M8+ | 未实现 HDevEngine、hrun 适配、对象检查、Viewport；未新增 MCP 工具 |
