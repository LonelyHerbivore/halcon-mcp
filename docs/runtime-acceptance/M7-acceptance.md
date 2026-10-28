# M7 独立验收报告（Worker B，全新会话）

- 阶段：M7 — P0「合法 .hdev 模板与生成规范」
- 被验收提交：`4976f3e`（`M7: 合法 .hdev 模板与生成规范`）
- 参照但不采信：`docs/runtime-acceptance/M7-development.md`（Worker A 交付报告）
- 验收日期：2026-10-24
- 验收人：Worker B（独立 Claude Code 会话，未参与实现）
- 证据目录：`tmp/m7-qa-logs/`（`tmp/` 已在 `.gitignore`，日志不随提交入库）

---

## 0. 结论摘要

| 验收项 | 结论 | 关键证据 |
|---|---|---|
| **T7-1** 生成器与 CLI 单测 | **PASS** | 既有 48 项全过；B 追加 23 项独立用例全过 |
| **T7-2** 真实 HALCON 24.11.1.0 严格加载 | **PASS** | `minimal` / 中文转义 / `.hdvp` import / 假 `.hdev` 反证 全部符合预期，exit code 与报告一致 |
| **T7-3** 旧七工具契约回归 | **PASS** | 真实 stdio 子进程往返：7 工具、参数集合逐项未变 |
| **G7** Agent 无须人工 XML 修复即可生成可严格加载的 .hdev | **达成（主路径）** | 一条 CLI 命令 → `hrun -b -P` exit 0 |
| **缺陷 D1** `hdev check` 对空/空白 `<c>` 误报 error | **P2 未修复** | 官方 916 示例中 90 个（9.8%）被误判 |
| **缺陷 D2** `.hdvp` 的验证指引给出必然失败的命令 | **P1 未修复** | CLI 提示的 `hrun -b -P lib.hdvp` 实测 exit 127 |
| **缺陷 D3** CLI 生成重名 procedure 不拦截 | **P3 未修复** | 写出 `duplicate_procedure` 文件后才返回 1 |
| **阶段门禁** | **条件性通过（PASS with required fixes）** | 真实 HALCON 全通过；D1/D2 须在 M8 开工前修复 |

> 任务规定的硬性红线——「真实 HALCON 未通过则 FAIL 或 UNVERIFIED，不得放行」——**本次真实 HALCON 全部通过**，因此不构成 FAIL。但 D1/D2 是影响 M7 核心纪律的实际缺陷，故不放行为「无条件通过」。

---

## 1. 复验环境（B 独立采集，非引用 A）

```bash
cd "D:/Halcon MCP"
git rev-parse --short HEAD          # 4976f3e
.venv/Scripts/python.exe -V         # Python 3.12.10
.venv/Scripts/python.exe -m pytest --version   # pytest 8.4.2
cat "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/version.txt"   # 24.11.1.0
echo "$HALCONROOT"   # F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady
echo "$HALCONEXAMPLES"  # F:\Halcon24\MVTec\AppData\HALCON-24.11-Progress-Steady\examples
```
`hrun.exe`：`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/bin/x64-win64/hrun.exe`（存在，非 SKIP 路径）。

---

## 2. T7-1 生成器与 CLI 单测 — PASS

### 2.1 既有测试（B 亲自执行，非引用 A 日志）

```bash
.venv/Scripts/python.exe -m pytest -q tests/test_writers_hdevelop.py tests/test_cli_hdev.py
# 48 passed in 0.24s   → exit 0
```
日志：`tmp/m7-qa-logs/t7-1-pytest.log`

测试构成（B 逐条核对测试体，非只看名字）：生成器 36 项、CLI 12 项。覆盖矩阵与任务要求对齐：

| 任务要求场景 | 覆盖用例（实测存在且断言有效） |
|---|---|
| 中文注释 | `test_chinese_comment_round_trips_through_parser`、`test_comment_star_is_normalized_and_not_doubled` |
| 尖括号 / `&` | `test_angle_brackets_and_ampersand_are_escaped`（同时校验转义后 XML 可解析回原文） |
| 换行 | `test_multiline_comment_becomes_multiple_c_nodes`、`test_statement_with_newline_is_rejected`、`test_empty_comment_line_renders_as_bare_star` |
| 空输入 | `test_empty_input_is_rejected`、`test_empty_statement_is_rejected`、`test_empty_body_still_renders_valid_xml` |
| 错误 XML | `test_validate_rejects_plain_text_with_actionable_message`、`test_validate_reports_xml_physical_line` |
| 重复生成 | `test_repeated_generation_is_byte_identical`、`test_new_repeated_generation_is_byte_identical` |
| 结构/签名稳定 | `test_procedure_parameters_are_grouped_in_hdevelop_order`、`test_minimal_program_has_required_structure` |

### 2.2 B 追加独立用例（不使用 A 的 `scripts/e2e_m7_hdev.py`）

自写脚本 `tmp/m7-qa-logs/b-independent/b_verify.py`，直接调用 `halcon_mcp.writers` 库与 CLI：

```bash
cd "D:/Halcon MCP/tmp/m7-qa-logs/b-independent"
PYTHONIOENCODING=utf-8 "D:/Halcon MCP/.venv/Scripts/python.exe" b_verify.py
# PASS=23 FAIL=0 TOTAL=23  → exit 0
```
日志：`tmp/m7-qa-logs/b-independent/b-verify.log`

逐项结果（摘录）：

```
[PASS] 中文注释+尖括号&转义 -> hrun exit 0 且 dump 值正确 — exit=0 has42=True has126=True
       raw out: Answer : 42 | Answer2 : 126
[PASS] 生成器补星号规范（全部以 * 开头）
       ['<c>* 无星号</c>', '<c>* 双星号</c>', '<c>* 单星号</c>', '<c>*</c>']
[PASS] 换行语句被生成器拒绝 — location=main 第 1 行
[PASS] 多行注释拆为多个 <c> — c_count=3
[PASS] 空 procedure 列表被拒 — 至少需要一个 procedure
[PASS] 空 body 仍渲染为合法 XML — ok=True body_lines=0
[PASS] 空白语句被拒绝 — 语句不能为空
[PASS] 纯文本 .hdev -> not_xml 诊断
[PASS] 坏 XML 报物理行 — code=xml_parse_error physical_line=6
[PASS] CLI hdev check 对纯文本返回 1
[PASS] 库级重复生成逐字节一致
[PASS] CLI 重复生成逐字节一致 — h1=386659e24e9691aa h2=386659e24e9691aa
[PASS] CLI 默认拒绝覆盖已有文件 (exit 1)
[PASS] 写出为 UTF-8 无 BOM + 纯 LF
```

`minimal_program()` 的 sha256 基线：`386659e24e9691aa0cd9d03e2aff1f6a`（两次运行一致，可作后续回归基线）。

### 2.3 边界与健康度（B 追加，`b_edge.py`）

日志：`tmp/m7-qa-logs/b-independent/b-edge.log`

```
[PASS] CRLF 文件静态校验通过 / 真实 HALCON 可加载 (exit 0)
[PASS] CRLF 下 comment_without_star 定位到物理行 7 — physical=7 body=2   ← 双行号在 CRLF 下仍准确
[PASS] BOM 文件真实 HALCON 可加载 (exit 0)，静态校验通过
[PASS] GBK 编码被明确拒绝为 not_utf8（不猜测编码）
[PASS] 目录路径返回 unreadable 诊断且不崩溃
[PASS] 含 DOCTYPE 实体的文件：静态校验不崩溃
[PASS] 9KB 长字符串语句可加载 (exit 0)
[PASS] main+helper 双 procedure 生成物可加载 (exit 0)
```

**T7-1 结论：PASS。**

---

## 3. T7-2 真实 HALCON 严格加载 — PASS

HALCON 可用（`hrun.exe` 存在），因此**不是 SKIP/UNVERIFIED**。

### 3.1 A 提供的 e2e 脚本 — B 亲自复跑（不是引用 A 的日志）

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe scripts/e2e_m7_hdev.py --keep \
  > tmp/m7-qa-logs/t7-2-e2e-author-script.log 2>&1
# exit 0
```
日志：`tmp/m7-qa-logs/t7-2-e2e-author-script.log`

```
[PASS] 生成最小脚本 + hrun -b -P — exit=0 file=minimal.hdev
[PASS] 中文/尖括号/& 转义 + --dump 取值 — exit=0 dump=42
[PASS] 生成的 .hdvp 被 main 调用（exit 0，Count=1） — exit=0
[PASS] 纯文本假 .hdev 被拒绝且指向格式问题 — exit=4294967295 xml_error=True
[PASS] 重复生成字节一致 — sha256_equal=True
M7_REAL_HALCON: PASS
```
与 A 报告 §5.2 逐行一致，**伪造风险排除**。

### 3.2 B 自建端到端（不复用 A 脚本）

`b_verify.py` 内自造 4 类真实验证，全部通过：

| 用例 | 命令 | 结果 |
|---|---|---|
| CLI 生成最小脚本 | `hdev new min.hdev` → `hrun -b -P min.hdev` | gen exit 0 / hrun **exit 0** |
| 中文 + 转义 + 双 dump | `hrun -b -P --dump=Answer --dump=Answer2 cn_escape.hdev` | **exit 0**，`Answer: 42`、`Answer2: 126` |
| 生成 `.hdvp` 被 main import 调用 | `hrun -b -P -p lib2 --dump=Count driver2.hdev` | **exit 0**，`Count=1` |
| 纯文本假 `.hdev` | `hrun -b -P fake.hdev` | **exit 4294967295**，报 `The file is not a valid XML file.` |
| `.hdvp` 直接当脚本 | `hrun -b -P count_bright.hdvp` | **exit 4294967295**（符合预期，应为库文件） |

### 3.3 SKIP 分支真实性核验（A 报告标为 UNVERIFIED 的项，B 已补验）

A 报告 §7.4 承认「SKIP 分支未在物理无 HALCON 环境真实执行」。B 用不存在的 root 强制走 SKIP 分支：

```bash
HALCONROOT="" .venv/Scripts/python.exe scripts/e2e_m7_hdev.py --halcon-root "D:/nonexistent-halcon"
# SKIP: 未找到 HALCON 24.11 的 hrun.exe，T7-2 真实加载未验证（这不是 PASS，产物中必须标注 UNVERIFIED）
# exit 0
```
日志：`tmp/m7-qa-logs/t7-2-skip-branch.log`

结论：SKIP 分支真实可用，且**不会伪造 PASS**。A 报告该项由 UNVERIFIED 提升为 **VERIFIED**。
（仍需说明：这只验证「无 HALCON 时正确降级」，不等于在无 HALCON 机器上完整跑通。）

### 3.4 B 复核 A 报告 §3 的 14 条「实测格式事实」

不采信、全部重跑，结论如下：

| # | 事实 | B 复验结果 |
|---|---|---|
| 2 | 官方 916 示例 `<body>` 子元素只有 `l`/`c` | **成立**，但统计口径需补注（见 D4） |
| 3 | `<c>` 必须以 `*` 开头 | **部分成立**——空/空白 `<c>` 是例外，见 **D1** |
| 5 | 入口是 `main`；只有 `my_proc` 的 .hdev 不执行 | **成立**（`--dump=A` 返回 `no ctrl variable found (error #4)`，exit 0） |
| 6 | `.hdvp` 不能直接运行 | **成立**（exit 4294967295） |
| 7 | `-p` 目录下文件名须与 procedure 名一致 | **成立**（改名后 `unresolved procedure call`） |
| 10 | 单语句折行可加载；两条语句同一 `<l>` 报错 | **成立**（折行 `A := 1 +\n2` → 3；两语句 → exit 127） |
| 12 | `-d Count` 陷阱；`--dump=` 稳定 | **成立**（`-d Count` → `Unable to open file '.../Count'`；`--dump=Count` 正常） |
| 13 | BOM / CRLF / 无声明均可加载 | **成立**（各 exit 0） |
| 14 | 缺 docu/interface 等仍可加载 | **成立**（exit 0） |

**T7-2 结论：PASS。**

---

## 4. T7-3 旧七工具契约回归 — PASS

### 4.1 既有回归

```bash
.venv/Scripts/python.exe -m pytest -q \
  tests/test_mcp_tools.py tests/test_mcp_stdio_server.py \
  tests/test_readers_hdevelop.py tests/test_cli.py
# 77 passed in 12.17s  → exit 0
```
日志：`tmp/m7-qa-logs/t7-3-regression.log`

全量回归（B 独立跑）：
```bash
.venv/Scripts/python.exe -m pytest -q      # 312 passed in 74.46s, exit 0
.venv/Scripts/ruff.exe check src tests scripts packaging   # All checks passed! exit 0
.venv/Scripts/mypy.exe                     # Success: no issues found in 25 source files, exit 0
```
日志：`tmp/m7-qa-logs/full-pytest.log`、`ruff.log`、`mypy.log`

### 4.2 真实 stdio 子进程往返（B 自建，不复用测试夹具）

用合成 HALCON 目录 + 自建索引 home，启动真实子进程逐条 JSON-RPC 往返：

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe \
  tmp/m7-qa-logs/b-independent/b_t73_stdio.py
# PASS, exit 0
```
日志：`tmp/m7-qa-logs/b-independent/b-t73-stdio.log`

```
[PASS] stdout 每行都是 JSON-RPC — 非 JSON=[]
[PASS] initialize serverInfo — halcon-knowledge 0.1.0
[PASS] tools/list 恰好 7 个工具 — count=7
[PASS] 工具名集合与旧契约一致
       ['get_guide_links','get_operator','halcon_usage_guide','read_example',
        'read_guide_section','search_examples','search_knowledge']
[PASS] search_knowledge 参数未变 — ['kind','limit','offset','query']
[PASS] get_operator 参数未变 — ['name']
[PASS] search_examples 参数未变 — ['limit','offset','operator','query']
[PASS] read_example 参数未变 — ['example_id','max_lines','start_line']
[PASS] get_guide_links 参数未变 — ['limit','offset','topic']
[PASS] halcon_usage_guide 参数未变 — ['topic']
[PASS] generating 指南含 <hdevelop 模板 / procedure name=main / <c>* / <l> / hrun.exe -b -P /
       --dump= / halcon-mcp hdev new / 未真实运行不得称 PASS / 否定纯文本改名
[PASS] read_example source_format=hdevelop_xml
[PASS] read_example code_view=flattened_procedure_body
[PASS] read_example raw_xml_note 说明原始文件是 XML
[PASS] get_operator 返回 status=ok 且有签名 — threshold(...)
[PASS] examples 主题提醒展开代码 != 原始 XML
```

### 4.3 工具签名逐项 diff（静态，git 层面）

对比 `49cc3b7`（M7 前）与 `4976f3e` 的 `create_server()` 工具定义：

```
pre tools  = 7 个
post tools = 7 个
名称集合相同 = True | 数量 = 7
  get_guide_links        signature_same=True
  get_operator           signature_same=True
  halcon_usage_guide     signature_same=True
  read_example           signature_same=True
  read_guide_section     signature_same=True
  search_examples        signature_same=True
  search_knowledge       signature_same=True
```
`mcp_server.py` 在 M7 的 diff 只有 `halcon_usage_guide` 的 **description 文本**（新增 `generating` 字样），无签名/参数变更。与 A 报告 §4.4「仅文档性」一致。

**T7-3 结论：PASS。**

---

## 5. G7 判定 — 主路径达成

> G7：Agent 无须人工 XML 修复即可生成一份可以严格加载的 .hdev。

B 认可的完整证据链（全部亲自复跑）：

1. `halcon-mcp hdev new out.hdev` 一条命令产出脚本 → 无需手写 XML；
2. 该脚本 `hrun.exe -b -P` **exit 0**（真实 HALCON 24.11.1.0）；
3. 含中文注释 + `<`/`>&` 转义同样 **exit 0**，`--dump` 取回 `42 / 126`；
4. 生成的 `.hdvp` 被 `import` + `main` 调用成功（`Count=1`）；
5. 反向证据：纯文本假 `.hdev` 必失败，报错指向 XML 格式；
6. 重复生成逐字节一致（`sha256` 相同）。

**G7 主路径：达成。** 但「无须人工 XML 修复」这一目标在**手工编辑 + `hdev check`** 的辅助路径上被 D1 削弱（见 §6）。

---

## 6. 发现的问题

### D1（P2，未修复）`hdev check` 对空/纯空白 `<c>` 误报 error

**现象**：`validate.py` 判定 `<c>` 内容不以 `*` 开头即报 `comment_without_star`（error），但对空内容未做例外处理。

**真实 HALCON 反证**（`tmp/m7-qa-logs/b-independent/d1-d2/d1-d2-evidence.log`）：

```
--- empty_c : hdev check ---
[comment_without_star] ... (内容: '')  (procedure=main body_line=2 physical_line=7)
check_exit=1
--- empty_c : hrun ---
A : 1
B : 1
hrun_exit=0                      ← HALCON 接受

--- space_c : hdev check ---
[comment_without_star] ... (内容: '   ')
check_exit=1
--- space_c : hrun ---
hrun_exit=0                      ← HALCON 同样接受
```
补充：`<c/>`、`<c>\n</c>` 亦经实测 exit 0（`b-independent/ctest/`）。

**影响面（B 全量扫官方示例，`fp-full-sweep.log`、`fp-scope.log`）**：

| 范围 | 文件数 | 被误判 error | 比例 | 诊断条数 |
|---|---|---|---|---|
| `examples/hdevelop`（A 报告引用范围） | 916 | **90** | **9.8%** | 450 |
| `examples` 全树 | 1011 | **96** | **9.5%** | 461 |

被杀掉的全部是空/纯空白 `<c>`（`fp-confirm.log`：`{'空/纯空白 <c>': 461}`，`非空 <c>（真问题）: 0`）。
典型官方文件：`ecc200_direct_mark_quality_semi_t10.hdev`（`hrun` exit **0**，`hdev check` 判 **error**）。

**根因**：`validate.py:262-273` 的 `content.lstrip().startswith("*")` 未排除空内容；而 `writers/hdevelop.py` 生成空注释时会渲染成裸 `*`，所以**生成器路径不触发**——问题只在 `hdev check` 面对 HDevelop 自己保存的文件/官方示例时暴露。

**风险**：`hdev check` 是 M7 交付的一部分。Agent 若用它对合法文件做预检，会得到 error 并可能去「修」一个本来能加载的文件——正是 M7 要消除的「人工 XML 修复」反模式。同时 A 报告 §3 事实 3「`<c>` 文本必须以 `*` 开头」是过度概括，未记录空注释例外。

**建议修复**：空/纯空白 `<c>` 应为 warning 或直接放行；同时修正报告 §3 事实 3 的措辞。

### D2（P1，未修复）`.hdvp` 的验证指引给出必然失败的命令

**现象**：生成 `.hdvp` 后，CLI 与 `hdev check` 都输出 `hrun.exe -b -P "<x>.hdvp"` 作为「下一步验证命令」，但 `.hdvp` 直接运行必然失败。

**证据**（`tmp/m7-qa-logs/b-independent/d1d2/d1-d2-evidence.log`）：

```
$ halcon-mcp hdev new lib.hdvp --procedure foo
[halcon-mcp] 已生成: lib.hdvp（HALCON 24.11.1.0，360 字节）
[halcon-mcp] 下一步：先用 HALCON 严格加载确认退出码 0，再扩展算法：
  hrun.exe -b -P "lib.hdvp"
未真实运行过就不要声称脚本已通过验证。
gen_exit=0

$ hrun.exe -b -P lib.hdvp
  Error loading lib.hdvp: file 'D:/.../lib.hdvp'
hrun_exit=127                    ← CLI 给的命令本身不可能成功
```

`hdev check lib.hdvp`（exit 0）同样提示「请…运行 `hrun.exe -b -P "lib.hdvp"` 并核对退出码为 0」。

**矛盾点**：A 报告 §3 事实 6 与 `docs/decisions.md` 都明确写「`.hdvp` 不能直接当脚本运行」，且 `scripts/e2e_m7_hdev.py` 自己用的是正确方式（`-p` 目录 + `import`）。**文档正确，实现提示错误**——CLI 的 `verification_command`（`cli/main.py:673`）对 `.hdvp` 分支未做区分。

**风险**：这直接违背 M7 的核心纪律「未真实运行不得称 PASS」的另一面——工具给出的验证命令自身不可执行。Agent 照做会得到 exit 127，可能误判「生成器坏了」进而手工改 XML，复现 M7 要修复的原始故障模式。这是本次验收中**唯一被判 P1 的缺陷**。

**建议修复**：`.hdvp` 分支应输出 `-p <目录>` + 一个 `import` 它的 driver 示例，或明确提示「`.hdvp` 不能被 `hrun` 直接运行，请通过 `import`/`-p` 引用后验证」。

### D3（P3，未修复）CLI 不拦截重名 procedure，先落盘再报错

```
$ halcon-mcp hdev new dup2.hdev --procedure helper --procedure helper --overwrite
[halcon-mcp] 已生成: dup2.hdev（...，919 字节）      ← 先写盘
exit=1                                                ← 随后因 duplicate_procedure 返回 1
[duplicate_procedure] dup2.hdev: procedure 重名: helper  (physical_line=24)
```
`hdev new out.hdev --procedure main` 同理（产出两个 `main`）。
`render()` 只校验参数重名，不校验 procedure 重名；CLI 在写盘后才用 `validate_text` 发现。

补充实测：重复 `main` 的 `.hdev` 被真实 HALCON **接受（exit 0，取第一个）**，所以产物并非不可加载，只是不符合校验契约。影响面小（需要用户显式传入重复 `--procedure`）。

### D4（P3，文档精度）报告 §3 事实 2 的统计口径未注明

| 口径 | `l` | `c` |
|---|---|---|
| 全部 procedure 的 body | 78601 | 35566 |
| **仅 `main` procedure 的 body** | **46545** | **25474** |
| 全部 `.hdev`（含 `c#`/`extension_package` 等） | 85861 | 38258 |

A 报告的 `46545 / 25474` 只能在「仅 main body」口径下复现（B 已复现，`report-facts-check.log`），但报告未注明口径，易被误读为全部 body 统计。不影响结论。

### D5（P3，路径描述）示例统计的实际根目录

报告写「全量统计 `F:\...\examples\hdevelop`」。真实 `HALCONEXAMPLES` 为 `F:\Halcon24\MVTec\AppData\HALCON-24.11-Progress-Steady\examples`，其下确有 `hdevelop` 子目录（916 个 `.hdev`，B 已核对）。仅路径省略，无事实错误。

### 观察项（非缺陷，设计已知限制）

- **`multiline_statement` 只给 warning**：两条语句写进同一 `<l>` 时，`hdev check` 放行（warning）而 `hrun` **exit 127**。这是设计取舍（无法静态区分「折行」与「两条语句」），A 报告 §4.1/§7 与 warning 文案均已说明。但需注意：**手工编辑场景下静态检查存在假阴性**，不能作为唯一门禁。
- **生成器 `strip` 语句首尾空格**：`"  A := 1  "` → `<l>A := 1</l>`。行为合理，仅记录。
- **`render_program` 固定先注释后语句**：接口决定，非缺陷。

---

## 7. 风险与未验证项

1. **D2 的误导风险最高**：Agent 是主要使用者，错误指引会直接诱发「手工改 XML」。**必须在 M8 前修**。
2. **D1 削弱 `hdev check` 的可信度**：9.8% 假阳性率。生成器路径不受影响，但「校验官方/手工文件」场景不可靠。
3. **静态检查不等于执行验证**（设计如此，A 已声明）：`hdev check` 不覆盖算子合法性、不覆盖算法正确性。本次 B 的 `two_stmt_one_l` 用例实证了静态假阴性。
4. **仍未验证**：无 HALCON 物理机器上的完整安装态端到端（B 仅验证 SKIP 分支逻辑）；非 24.11 版本；E2E 脚本依赖 `HALCONROOT`/发现逻辑的跨机器可移植性。
5. **未触碰**：ACL/SID、安装器、HALCON 安装目录、用户原始图像——按任务边界全程未执行。

---

## 8. 产品源码未被 B 修改（自证）

```bash
git status --porcelain
# ?? docs/agent-runtime-development-plan-v0.2.md        （验收前已存在）
# ?? docs/agent-runtime-development-plan.md             （验收前已存在）
# ?? docs/orca-codex-runtime-coordinator-prompt.md      （验收前已存在）
# ?? "halcon test/"                                     （用户原始材料，未动）

git diff --name-only -- src tests scripts README.md AGENTS.md docs/decisions.md packaging | wc -l
# 0
git diff --stat          # 空
git rev-parse --short HEAD   # 4976f3e（与验收对象一致）
ls *.hdev *.hdvp         # 根目录无残留
```
B 的全部写入仅为：本报告 + `tmp/m7-qa-logs/**`（`tmp/` 已被 `.gitignore` 忽略）。

---

## 9. 阶段门禁结论

### 结论：**条件性通过（PASS with required fixes）**

逐项判定：

- T7-1：**PASS**
- T7-2：**PASS**（真实 HALCON 24.11.1.0 全通过，无 SKIP）
- T7-3：**PASS**
- G7：**达成（主路径）**

### 是否允许进入 M8：**允许，但附前置条件**

允许的依据：M7 的核心目标（Agent 一条命令产出可严格加载的 `.hdev`，无需人工 XML 修复）在真实 HALCON 上被完整证明；旧七工具契约零退化；无实现范围越界（未新增 MCP 工具、未实现执行能力）。

**前置条件（须在 M8 开工前完成，均为小改）**：

| 编号 | 缺陷 | 要求 |
|---|---|---|
| **D2** | `.hdvp` 验证指引错误（P1） | 必须修正 CLI/`hdev check` 对 `.hdvp` 输出的验证命令；否则违背「未真实运行不得称 PASS」纪律 |
| **D1** | 空/空白 `<c>` 误报 error（P2） | 必须把空注释排除出 error；并修正 A 报告 §3 事实 3 与 `docs/decisions.md` 相应措辞 |
| D3 | 重名 procedure 先落盘 | 建议在写盘前拦截；可与 D1/D2 同批 |
| D4/D5 | 文档口径 | 建议补注统计口径 |

**不得**：在 D1/D2 未修复的情况下宣称「M7 的 `hdev check` 可安全用于任意官方/手工 `.hdev` 预检」。

---

## 10. 复现命令汇总（POSIX，B 全部实际执行过）

```bash
cd "D:/Halcon MCP"
PY=.venv/Scripts/python.exe
HRUN="F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/bin/x64-win64/hrun.exe"
mkdir -p tmp/m7-qa-logs

# T7-1
$PY -m pytest -q tests/test_writers_hdevelop.py tests/test_cli_hdev.py \
  > tmp/m7-qa-logs/t7-1-pytest.log 2>&1                       # 48 passed

# T7-2（A 提供的 e2e，B 复跑）
PYTHONIOENCODING=utf-8 $PY scripts/e2e_m7_hdev.py --keep \
  > tmp/m7-qa-logs/t7-2-e2e-author-script.log 2>&1            # M7_REAL_HALCON: PASS

# T7-2 SKIP 分支
HALCONROOT="" $PY scripts/e2e_m7_hdev.py --halcon-root "D:/nonexistent-halcon" \
  > tmp/m7-qa-logs/t7-2-skip-branch.log 2>&1                  # SKIP, exit 0

# T7-3
$PY -m pytest -q tests/test_mcp_tools.py tests/test_mcp_stdio_server.py \
  tests/test_readers_hdevelop.py tests/test_cli.py \
  > tmp/m7-qa-logs/t7-3-regression.log 2>&1                   # 77 passed
$PY -m pytest -q > tmp/m7-qa-logs/full-pytest.log 2>&1        # 312 passed
.venv/Scripts/ruff.exe check src tests scripts packaging       # All checks passed!
.venv/Scripts/mypy.exe                                         # Success: 25 source files

# B 自建独立用例
cd tmp/m7-qa-logs/b-independent
PYTHONIOENCODING=utf-8 "$OLDPWD/.venv/Scripts/python.exe" b_verify.py      # 23/23 PASS
PYTHONIOENCODING=utf-8 "$OLDPWD/.venv/Scripts/python.exe" b_t73_stdio.py   # PASS
PYTHONIOENCODING=utf-8 "$OLDPWD/.venv/Scripts/python.exe" b_edge.py        # 设计限制已记录
cd "$OLDPWD"

# D1 复现：空 <c> 静态误报 vs HALCON 接受
cd tmp/m7-qa-logs/b-independent/d1d2
$PY -m halcon_mcp.cli.main hdev check empty_c.hdev   # exit 1 (comment_without_star)
"$HRUN" -b -P --dump=A --dump=B empty_c.hdev         # exit 0

# D2 复现：.hdvp 验证指引不可执行
$PY -m halcon_mcp.cli.main hdev new lib.hdvp --procedure foo   # 提示 hrun -b -P lib.hdvp
"$HRUN" -b -P lib.hdvp                                          # exit 127
```

---

## 11. 证据文件索引

| 文件 | 内容 |
|---|---|
| `tmp/m7-qa-logs/t7-1-pytest.log` | T7-1 既有 48 项 |
| `tmp/m7-qa-logs/t7-2-e2e-author-script.log` | T7-2 A 脚本复跑 |
| `tmp/m7-qa-logs/t7-2-skip-branch.log` | SKIP 分支真实性 |
| `tmp/m7-qa-logs/t7-3-regression.log` | T7-3 回归 77 项 |
| `tmp/m7-qa-logs/full-pytest.log` / `ruff.log` / `mypy.log` | 全量回归与静态检查 |
| `tmp/m7-qa-logs/b-independent/b-verify.log` | B 独立 23 项 |
| `tmp/m7-qa-logs/b-independent/b-t73-stdio.log` | B 独立 stdio 往返 |
| `tmp/m7-qa-logs/b-independent/b-edge.log` | B 边界/健壮性 |
| `tmp/m7-qa-logs/b-independent/d1d2/d1-d2-evidence.log` | **D1/D2 缺陷实证** |
| `tmp/m7-qa-logs/b-independent/fp-full-sweep.log` / `fp-scope.log` / `fp-confirm.log` | D1 假阳性全量与定性 |
| `tmp/m7-qa-logs/b-independent/report-facts-check.log` | A 报告 §3 事实 2 口径复现 |
| `tmp/m7-qa-logs/b-independent/b_verify.py` / `b_t73_stdio.py` / `b_edge.py` / `b_official_examples.py` | 可复现脚本（`tmp/` 不入库） |
