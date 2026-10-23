# M7 开发与验收报告：合法 .hdev 模板与生成规范

- 阶段：M7（P0，HALCON Agent Runtime v0.2 的第一个阶段）
- 依据：`docs/agent-runtime-development-plan-v0.2.md` §1「M7 — P0：合法 .hdev 模板与生成规范」
- 日期：2026-10-24（初版提交 `4976f3e`；同日按独立验收报告完成 D1/D2/D3 修复）
- 本机环境：Windows 11 Pro 10.0.22631 / Python 3.12 / HALCON 24.11.1.0
  （`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`，`hrun.exe` 位于 `bin\x64-win64`）
- 结论：**T7-1 / T7-2 / T7-3 全部通过，G7 达成**；独立验收报告的 D1（P2）、D2（P1）、
  D3（P3）已全部修复并有回归测试，D4/D5 文档口径已补正（见 §5.5）。
  旧七工具契约无退化，知识 MCP 仍只读。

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
| `src/halcon_mcp/writers/hdevelop.py` | Python 原生 HDevelop XML 生成器：主程序与 procedure 骨架、`Parameter` / `BodyItem` / `ProcedureSpec` 模型、XML 转义、确定性输出、写盘；**重名 procedure 渲染期拒绝**；`render_verification_driver` 生成 `.hdvp` 的验证 driver |
| `src/halcon_mcp/writers/validate.py` | 静态结构校验与错误定位：`validate_text` / `validate_file`，输出 `code/message/severity/procedure/body_line/physical_line`；空/纯空白 `<c>` 放行 |

### 2.2 修改代码

| 文件 | 改动 |
|---|---|
| `src/halcon_mcp/cli/main.py` | 新增 `hdev new` / `hdev check` 子命令（`new` 支持 `--verify-driver`）；`COMMANDS` 增加 `hdev`；生成时优先取本机安装版本；**`.hdvp` 的验证提示不再给出必然失败的 `hrun ... lib.hdvp`** |
| `src/halcon_mcp/server/tools.py` | `halcon_usage_guide` 新增 `generating` 主题（XML 模板 + 规则 + 真实验证命令 + 未运行不称 PASS）；`examples` 主题补充「展开代码行 ≠ 原始 XML」；`workflow` 增加落地步骤；`read_example` 新增 `source_format` / `code_view` / `raw_xml_note` |
| `src/halcon_mcp/server/mcp_server.py` | `halcon_usage_guide` 工具描述补充 `generating` 主题 |
| `README.md` | 新增「生成可加载的 .hdev（M7）」章节 |
| `AGENTS.md` | 更新优先级到 M7 完成 / 下一步 M8；新增「M7 生成规范（强制）」 |
| `docs/decisions.md` | 新增 2026-10-24 决策：M7 生成规范、旧 MCP 契约不变、验证纪律、执行能力仍不在本阶段 |

### 2.3 新增测试与验证脚本

| 文件 | 作用 |
|---|---|
| `tests/test_writers_hdevelop.py` | T7-1 单测（45 项）：中文注释、尖括号/`&` 转义、换行、空输入、错误 XML、重复生成、参数分组、写盘编码；含 D1（空注释放行）与 D3（重名拒绝）回归 |
| `tests/test_cli_hdev.py` | CLI 契约（16 项）：生成/拒绝覆盖/幂等/`--procedure`、`--verify-driver`、`check` 的物理行与 body 行定位、`--require-main`；含 D2（`.hdvp` 不给直接运行命令）与 D3（失败不落盘）回归 |
| `tests/test_mcp_tools.py`（扩充） | T7-3：`generating` 指南内容断言（含 driver 验证与「非空注释」措辞）、`read_example` 原始 XML 字段断言 |
| `scripts/e2e_m7_hdev.py` | T7-2 真实 HALCON 验证（7 项，含 D1 空注释与 D2 driver 用例；无 HALCON 时打印 SKIP，返回 0，绝不伪造 PASS） |

**未修改**：HALCON 安装目录、用户原始图像（`halcon test/test img.png`、`detect_coins_result.png`）、
Windows ACL/SID 相关、安装器、Codex/Claude Code 配置。未新增任何 MCP 工具（仍为七个）。

---

## 3. 本机 HALCON 实测得到的格式事实

以下每条都用 `hrun.exe -b -P` 在本机 HALCON 24.11.1.0 上验证过，是生成器与指南的依据。

| # | 事实 | 证据 |
|---|---|---|
| 1 | `.hdev` 是 UTF-8 XML，根为 `<hdevelop file_version="1.2" halcon_version="24.11.1.0">` | 生成的最小脚本 `exit=0` |
| 2 | 语句进 `<l>`，注释进 `<c>`；官方 916 个示例的 `<body>` 子元素只有 `l` / `c`（**仅 main procedure 的 body** 计：46545 / 25474 个；全部 procedure 的 body 为 78601 / 35566 个） | 全量统计 `F:\Halcon24\MVTec\AppData\...\examples\hdevelop`（`HALCONEXAMPLES` 下），按两种口径分别统计 |
| 3 | **非空 `<c>` 文本必须以 `*` 开头**，否则 `invalid program line`；**空 / 纯空白 / 自闭合 `<c>` 可加载** | `<c>无星号注释</c>` → exit 127；`<c></c>`、`<c>   </c>`、`<c/>` → exit 0 |
| 4 | 文本必须按 XML 转义；转义后中文注释/尖括号/`&` 可加载并可 `--dump` 取值 | `Answer := 40 + 2` → `--dump=Answer` 得 42 |
| 5 | 执行入口是名为 `main` 的 procedure | 只有 `my_proc` 的 `.hdev` 不执行 body（exit 0 但没有任何效果） |
| 6 | `.hdvp` 不能直接当脚本运行（缺 `main`） | `hrun -b -P proc.hdvp` → exit 127 |
| 7 | `.hdvp` 可被 `import 'x.hdvp'` 或 `-p <目录>` 引用；**外部调用名取库文件主文件名（stem），不是文件内的 `<procedure name>`** | `zzz.hdvp` 内含 `procedure name="foo"`：调用 `zzz ()` → exit 0 且 body 生效（`Out=141`）；调用 `foo ()` → `unresolved procedure call` |
| 7b | 只 `import` **不会解析库内 body**：库里有非法语句时 import 仍 exit 0，必须真实调用一次才报错 | 非法语句库 + 仅 import → exit 0；加一行调用 → `unresolved procedure call`，exit 127 |
| 8 | 同一 `.hdev` 可含多个 procedure（先 `main` 后其它） | `main + helper` 生成物 exit 0 |
| 9 | procedure 调用签名顺序恒为 `io → oo → ic → oc`，与 `<interface>` 中段的书写顺序无关 | 打乱段序仍按此顺序传参 |
| 10 | 单条语句折行可加载（换行当空白），但两条语句塞进同一 `<l>` 报 `invalid program line` | `a := 1 +\n2` 得 3；`a :=1\nb :=2` exit 127 |
| 11 | 纯文本改名 `.hdev` 一律失败 | `not a valid XML file`，exit 127 |
| 12 | `-d Count` 是**短选项但需要 ` ` 粘着变量名的语法陷阱**；`--dump=Count` 稳定可用 | `-d Count` 被当成文件名：`Unable to open file '...\Count'` |
| 13 | BOM、CRLF、无 XML 声明三种变体 HALCON 均可加载 | 三种各 exit 0 |
| 14 | 缺 `<docu>`、缺 `<interface>`、`<body>` 自闭合、未知 body 子元素、缺 `halcon_version`：HALCON 都能加载（只是不规范） | 逐项 exit 0 |

> 结论应用：生成器输出**完整规范形态**（含 `interface` / `docu` / `<parameters />`），
> 而不是「HALCON 恰好能读的最小怪形态」；校验器把「HALCON 能加载但不规范」的项
> 降为 warning（如缺 `interface`），把真正会失败的项（**非空** `<c>` 无星号、重名
> procedure、缺 `main`）判为 error；**空 / 纯空白 `<c>` 放行**（HALCON 实测接受）。

---

## 4. 设计要点

### 4.1 生成器（`writers/hdevelop.py`）

- **模型化输入**：`Parameter(name, base_type, direction, dimension)`、
  `BodyItem(kind, text)`、`ProcedureSpec(name, parameters, body)`；构造时即校验标识符、
  `base_type`（仅 `ctrl`/`iconic`）、`direction`、重名参数，非法输入不产出文件。
- **两个入口**：`render_program()`（主程序，可直接 `hrun`）与 `render_procedure()`
  （`.hdvp` 库，拒绝命名为 `main`）；另有 `render_verification_driver()` 生成验证
  `.hdvp` 的 driver（`import` + 真实调用），见 §5.5 D2。
- **重名 procedure 渲染期拒绝**：`render()` 先查重再拼接，保证调用方拿不到半成品文本，
  写盘路径也就不会留下结构错误的文件（§5.5 D3）。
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

`comment_without_star` 只针对**非空且不以 `*` 开头**的注释：空 / 纯空白 / 自闭合 `<c>`
经 HALCON 24.11 实测可加载，校验器放行（§5.5 D1）。

编码处理：读文件用 `utf-8-sig`（HALCON 实测接受 BOM），非 UTF-8 明确报 `not_utf8`
而不猜测编码。

### 4.3 CLI

```
halcon-mcp hdev new   <out.hdev|out.hdvp> [--procedure NAME]... [--halcon-version V]
                                          [--overwrite] [--verify-driver] [--json]
halcon-mcp hdev check <file> [--require-main] [--json]
```

- `new` 成功后打印**下一步可执行的验证命令**与「未真实运行过就不要声称通过」提示；
  默认拒绝覆盖已有文件（保护 Agent 手写的脚本）。
- **`.hdvp` 永远不会把 `hrun -b -P "lib.hdvp"` 当验证命令**（M7 修复 D2）：库文件
  直接运行必然 exit 127。加 `--verify-driver` 会同时生成 `lib_verify.hdev`
  （`import 'lib.hdvp'` + 真实调用 `lib ()`），验证命令指向该 driver。
- **重名 procedure 在写盘前拒绝**（M7 修复 D3）：渲染阶段就抛 `HDevelopWriteError`，
  不会留下半成品文件。
- `--halcon-version` 缺省时读本机安装的 `version.txt`，读不到才用 `24.11.1.0`（不臆造）。
- 退出码：成功 0；生成/校验失败 1；用法错误 2。诊断一律走 stderr，`--json` 走 stdout。

### 4.4 MCP 工具变更（仅文档性，不新增工具）

- `halcon_usage_guide` 新增 `topic="generating"`：XML 模板、实测规则（含 `.hdvp`
  与 driver 验证、非空注释星号）、CLI 用法、`hrun` 验证命令、「未真实运行不得称 PASS」。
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

结果：`61 passed`（生成器 45 + CLI 16）。日志：`tmp/m7-logs/m7-fix-t7-1-t7-3.log`。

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
| **D1 空注释**（修复后新增） | `test_validate_accepts_empty_or_blank_comment`（4 参数化）、`test_validate_still_flags_non_empty_comment_without_star_after_blank_one` |
| **D2 .hdvp 验证**（修复后新增） | `test_verification_driver_imports_and_calls_library`、`test_verification_driver_works_with_full_path_and_case`、`test_new_hdvp_never_suggests_running_library_directly`、`test_new_hdvp_with_verify_driver_emits_runnable_driver`、`test_check_hdvp_suggests_driver_not_direct_run` |
| **D3 重名拦截**（修复后新增） | `test_duplicate_procedure_is_rejected_before_rendering`、`test_duplicate_main_from_render_program_extra_is_rejected`、`test_new_rejects_duplicate_procedure_without_writing_file` |

### 5.2 T7-2 真实 HALCON：严格加载

命令：

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe scripts/e2e_m7_hdev.py --keep \
  > tmp/m7-logs/t7-2-e2e.log 2>&1
```

结果（`tmp/m7-logs/m7-fix-t7-2-e2e.log`，退出码 0）：

```
[info] hrun: F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady\bin\x64-win64\hrun.exe
[PASS] 生成最小脚本 + hrun -b -P — exit=0 file=minimal.hdev
[PASS] 中文/尖括号/& 转义 + --dump 取值 — exit=0 dump=42
[PASS] 生成的 .hdvp 被 main 调用（exit 0，Count=1） — exit=0
[PASS] 纯文本假 .hdev 被拒绝且指向格式问题 — exit=4294967295 xml_error=True
[PASS] 空/纯空白 <c> 真实可加载且静态检查放行 — hrun_exit=0 static_ok=True
[PASS] .hdvp 直接运行为非 0，driver（import+调用）为 0 — direct_exit=4294967295 driver_exit=0
[PASS] 重复生成字节一致 — sha256_equal=True
M7_REAL_HALCON: PASS
```

说明：

- `exit=4294967295` 即 Windows 的 `-1`（`hrun` 在加载失败时的退出码形态）；
  **它就是失败证据**，`xml_error=True` 表示报错文本含 `not a valid XML file`/`XML`。
- `.hdvp` 用例先 `gen_image_const` + `gen_image_proto` 造 20×20 常值图，再调用生成的
  `count_dark`，`--dump=Count` 得 `1`，证明 procedure 骨架的接口、body、docu 与调用
  签名顺序都对。
- 后两项为 M7 修复新增：D1（空 `<c>` 真实可加载且静态检查放行）与 D2（`.hdvp` 直接
  运行非 0、driver 为 0）。
- 脚本无 HALCON 时打印
  `SKIP: 未找到 HALCON 24.11 的 hrun.exe，T7-2 真实加载未验证（这不是 PASS…）`
  并返回 0；文档与报告据此类输出必须标 SKIP/UNVERIFIED。
- **官方示例假阳性全量复扫**（修复后）：`examples/hdevelop` 下 916 个 `.hdev` 全部
  `validate_file` 通过，`error_files=0`（修复前为 90 个文件 / 450 条误报，
  见验收报告 D1）。

```bash
# 复扫命令（只读本机官方示例，不修改任何文件）
.venv/Scripts/python.exe - <<'EOF'
import sys, pathlib; sys.path.insert(0,"src")
from halcon_mcp.writers.validate import validate_file
ex = pathlib.Path("F:/Halcon24/MVTec/AppData/HALCON-24.11-Progress-Steady/examples/hdevelop")
bad = [p.name for p in ex.rglob("*.hdev") if not validate_file(p).ok]
print(len(bad), bad[:5])
EOF
# 输出：0 []
```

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
- M7 修复后追加断言：`generating` 指南必须含「不能被直接运行」「--verify-driver」
  `hrun.exe -b -P "lib_verify.hdev"`「非空注释的文本必须以 * 开头」「空/纯空白 <c> 实测可加载」。

### 5.4 全量回归

命令与结果（M7 修复后重新执行）：

```bash
.venv/Scripts/python.exe -m pytest -q          # 325 passed in 73.54s
.venv/Scripts/ruff.exe check src tests scripts packaging   # All checks passed!
.venv/Scripts/mypy.exe                          # Success: no issues found in 25 source files
```

日志：`tmp/m7-logs/m7-fix-full-pytest.log`。

> 历史记录：首版实现期间一次中途运行时
> `tests/test_check_gate.py::test_check_sh_end_to_end_fails_without_uv_and_still_runs_static_checks`
> 失败，原因是当时 `cli/main.py` 有 mypy 类型错误（`_procedure_skeleton` 返回 `object`），
> 导致 `check.sh` 里 `[PASS] mypy` 断言不成立。修正注解后 mypy 干净、该用例独立复跑 8 项全过。
> 这里如实记录，不掩盖中途失败。

---

## 5.5 M7 修复记录（针对独立验收报告 D1 / D2 / D3）

来源：`docs/runtime-acceptance/M7-acceptance.md`（Worker B 独立验收，对提交 `4976f3e`）。
本次修复**只改 M7 相关 Python 源码、测试与指南/报告**；旧七工具契约、HALCON 安装目录、
用户原始图像、ACL/SID、安装器与客户端配置均未触碰；未实现 M8+。

### D1（原 P2）空 / 纯空白 `<c>` 被误判 error — 已修复

- 复现（修复前）：`<c></c>`、`<c>   </c>`、`<c/>` 被 `validate.py` 判 `comment_without_star`
  error；而真实 HALCON 对这三种形态均 **exit 0**。
- 修复：`writers/validate.py` 的判定改为 `content.strip() and not content.lstrip().startswith("*")`，
  即**只对非空且不以 `*` 开头的注释报错**；空/纯空白/自闭合 `<c>` 放行（连 warning 都不给，
  因为 HALCON 完全接受它们）。
- 同时修正文档事实措辞：`halcon_usage_guide(topic="generating")`、`read_example.raw_xml_note`、
  `README`、`AGENTS.md`、`docs/decisions.md`、本报告 §3 事实 3 全部改为「**非空**注释必须以
  `*` 开头；空/纯空白 `<c>` 可加载」。
- 回归：新增 `test_validate_accepts_empty_or_blank_comment`（4 种形态参数化）与
  `test_validate_still_flags_non_empty_comment_without_star_after_blank_one`（防止放行过头）。
- **假阳性量化**：修复后重扫本机 `examples/hdevelop` 916 个官方 `.hdev`，
  `error_files=0`（修复前 90 个文件 / 450 条误报）。

### D2（原 P1）`.hdvp` 的验证指引给出必然失败的命令 — 已修复

- 复现（修复前）：`hdev new lib.hdvp --procedure foo` 与 `hdev check lib.hdvp` 都提示
  `hrun.exe -b -P "lib.hdvp"`；实测 **exit 127**。
- 根因补充（本次新测出的两条事实，已写入 §3 事实 7/7b）：
  1. 外部调用名取**库文件主名（stem）**，不是文件内 `<procedure name>`；
  2. 只 `import` **不解析库内 body**——坏库 import 仍 exit 0，必须真实调用一次才报错。
- 修复：
  - 新增 `writers.hdevelop.render_verification_driver(library_filename)`：生成
    `import '<lib>.hdvp'` + `<stem> ()` 的 driver，并附注释说明「import 不解析 body」。
  - CLI `hdev new` 新增 `--verify-driver`：为 `.hdvp` 同时产出 `<stem>_verify.hdev`；
    `verification_command` 指向该 driver（`driver_path` / `verification_note` 同步进 `--json`）。
  - 未加 `--verify-driver` 时，提示明确写「**不能被 hrun 直接运行**」并给出生成 driver 的
    完整命令，**不再输出任何不可能成功的 `hrun ... lib.hdvp`**。
  - `hdev check` 对 `.hdvp` 同样改为提示 driver 路径（`_verification_hint()` 统一处理）。
  - `halcon_usage_guide(topic="generating")` 增补 driver 验证命令与「只 import 不够」的说明。
- 回归：`test_verification_driver_imports_and_calls_library`、
  `test_verification_driver_works_with_full_path_and_case`、
  `test_new_hdvp_never_suggests_running_library_directly`、
  `test_new_hdvp_with_verify_driver_emits_runnable_driver`、
  `test_check_hdvp_suggests_driver_not_direct_run`；
  T7-2 增加真实用例「`.hdvp` 直接运行为非 0，driver 为 0」。

### D3（原 P3）重名 procedure 先落盘再报错 — 已修复

- 修复：`writers/hdevelop.py` 的 `render()` 在渲染阶段（**写盘之前**）检查 procedure 重名，
  重复即抛 `HDevelopWriteError("procedure 重名: ...")`。`render_program()` 的 `main` 与
  `extra_procedures` 冲突也被覆盖（`--procedure main` 即属此类）。
- 回归：`test_duplicate_procedure_is_rejected_before_rendering`、
  `test_duplicate_main_from_render_program_extra_is_rejected`、
  `test_new_rejects_duplicate_procedure_without_writing_file`（断言文件**不存在**）。
- 实测：`hdev new dup.hdev --procedure helper --procedure helper` → exit 1、无文件产生。

### D4 / D5（文档口径）— 已补正

- §3 事实 2 补注统计口径：`46545 / 25474` 为**仅 main procedure 的 body**；
  全部 procedure 的 body 为 `78601 / 35566`。
- §3 事实 2 的路径改为 `F:\Halcon24\MVTec\AppData\HALCON-24.11-Progress-Steady\examples\hdevelop`
  （即 `HALCONEXAMPLES` 下），不再写成 `F:\...\examples\hdevelop` 的省略形式。

### 修复未涉及（保持原状）

- `multiline_statement` 仍是 warning（静态无法区分「折行」与「两条语句」，已在文案说明）。
- 生成器仍会 `strip` 语句首尾空格；`render_program` 仍固定先注释后语句。
- `.hdvp` 的 `--procedure` 与文件名不一致时**只提示不拒绝**（保留既有 CLI 行为，验收报告
  D3 未要求拒绝；提示中说明 HALCON 按 stem 调用）。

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
6. **非空 `<c>` 的星号要求**是硬约束，生成器自动补；手工编辑时若删掉非空注释的星号
   仍会失败，校验器报 `comment_without_star`（含 body_line 与 physical_line）。
   **空 / 纯空白 `<c>` 不需要星号**（HALCON 实测接受，校验器放行）。
7. **`.hdvp` 的外部调用名取文件主名（stem）**，与文件内 `<procedure name>` 无关：
   二者不一致时，按 stem 调用能通过、按内部名调用会 `unresolved`。生成器不强制
   文件名一致（M7 修复时保留既有 CLI 行为，仅在 `--procedure` 与文件名不一致时给出
   提示），但指南要求二者一致。
8. **验证 `.hdvp` 必须用 driver**：库文件不能被 `hrun` 直接运行；且只 `import`
   不会解析库内 body，必须真实调用一次。CLI `--verify-driver` 会生成这样的 driver。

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
  > tmp/m7-logs/m7-fix-t7-2-e2e.log 2>&1

# 手工核对生成物
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m halcon_mcp.cli.main hdev new tmp/demo.hdev --overwrite
"F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/bin/x64-win64/hrun.exe" -b -P tmp/demo.hdev
echo "exit=$?"

# M7 修复验证：D1 空注释 / D2 .hdvp driver / D3 重名拦截
$PY -m halcon_mcp.cli.main hdev new tmp/lib.hdvp --procedure lib --verify-driver --overwrite
"F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/bin/x64-win64/hrun.exe" -b -P tmp/lib_verify.hdev
echo "driver_exit=$?"   # 期望 0
"F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/bin/x64-win64/hrun.exe" -b -P tmp/lib.hdvp
echo "direct_exit=$?"   # 期望非 0（库文件不能被直接运行）
$PY -m halcon_mcp.cli.main hdev new tmp/dup.hdev --procedure helper --procedure helper
echo "dup_exit=$?"; ls tmp/dup.hdev 2>&1   # 期望 exit 1 且文件不存在
```

日志目录 `tmp/m7-logs/`（`tmp/` 已在 `.gitignore` 中，日志不入库）。

---

## 9. 与 v0.2 计划的对应

| 计划要求 | 落地情况 |
|---|---|
| 1. Python 原生 HDevelop XML 生成器，主程序与 Procedure 两种骨架，代码进 `l`、注释进 `c`，XML 转义，不把纯文本改名 | `writers/hdevelop.py`：`render_program` / `render_procedure` / `minimal_program` / `render_verification_driver`；`HDevelopWriteError` 拒绝纯文本形态输入（含换行语句）与重名 procedure |
| 2. `halcon_usage_guide` 新增生成、验证指南；`read_example` 明确「展开的代码行不等于磁盘原始 XML」 | `topic="generating"`；`examples` 主题补充；`read_example` 三个新字段 |
| 3. CLI 生成最小脚本、解析错误定位 | `hdev new`（含 `--verify-driver`）/ `hdev check`，双行号定位 |
| T7-1 单测（中文注释、尖括号、换行、空输入、错误 XML、重复生成、结构与签名稳定） | 45 项生成器 + 16 项 CLI（含 D1/D2/D3 回归） |
| T7-2 真实 HALCON `hrun -b -P` 返回 0；纯文本假 `.hdev` 明确失败 | `scripts/e2e_m7_hdev.py` 七项全 PASS（日志见 §5.2） |
| T7-3 七工具契约回归 + 指南含可执行模板/真实验证命令/未运行不称 PASS | 全量回归通过；新增断言见 §5.3 |
| G7 | 达成（§6） |
| 不实现 M8+ | 未实现 HDevEngine、hrun 适配、对象检查、Viewport；未新增 MCP 工具 |
