# Ticket #41 独立审查报告：HDevelop 精准编辑

- 日期：2026-11-06。
- 角色：#41 独立 Reviewer（Orca 派单 `task_49fb9770699d` / `ctx_bfa35e96f092`）。
- 被审实现：`3692bb5fc40f740dea8f67b0761552c20c4a38ae`（Developer 提交）。
- 基线：`833284c`（main），#40 review_passed 基线 `33c4f19`。
- 审查工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/HDevelop41-Reviewer`。
- 修复提交（仅本审查工作树）：`137cd67fbfdbea8b2c6e9e6660608084c59c5379`（第一轮）、
  `84497e9`、`89eaa43`（第二轮：自闭合节点与缩进）。
- 环境：Windows 11 Pro；HALCON 24.11.1.0（`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady`）；
  项目 `.venv`（Python 3.12.10，含 pytest/mcp，无 `halcon`）；
  `.venv-runtime`（含 `mvtec-halcon`）。

## 1. 审查结论

原始实现 `3692bb5` **存在 6 项阻断缺陷**，其中 2 项会让 `edit_hdevelop_code`
产出无法被 HALCON 加载的文件，1 项会把未捕获异常抛到 MCP 协议层。修复提交
`137cd67` 逐项修复并补回回归测试；第二轮独立复审判出 4 项缩进/自闭合节点
缺陷，由 `84497e9`、`89eaa43` 修复并取得 `review_passed`。修复后真实 HALCON
24.11 非执行加载与真 MCP stdio 端到端均通过。**建议接受修复提交，原始提交
`3692bb5` 不可直接合并。**

## 2. 阻断缺陷（均已修复）

| # | 缺陷 | 位置 | 复现证据 |
| --- | --- | --- | --- |
| 1 | 多行 `replace` 把新文本当裸正文写入 `<body>`，丢掉 `<l>`/`<c>` 标签；`<body>` 出现游离文本，HDevelop 语义错误 | `readers/edit.py:316-323`（原） | `new_lines=["A := 9","B := 9"]` 后 `<body>` 内出现 `A := 9` 纯文本；`read_code` 报 `代码体包含游离文本` |
| 2 | 同一位置的两次编辑走 `sorted((start,end,edit))`，Python 比较两个 dict 抛 `TypeError`，异常冒出 MCP 工具层 | `readers/edit.py:301-304`（原） | 两个 `insert` 同 `start_line` → `TypeError: '<' not supported between instances of 'dict' and 'dict'` |
| 3 | 空元素 `<c/>` 的 `EndElement` 偏移取自 expat `CurrentByteIndex`，落在下一个标签上；删除共享行上的空注释会连带删掉兄弟节点 | `readers/edit.py:114-128`（原） | `<c>* a</c><c/>` 删除第 2 行后 `<c>* a</c>` 一并消失（整行删除）+ 边界错误导致 XML 破损 |
| 4 | 预校验器 `validator` 参数在 Runtime 层从未接线：`runtime/tools.py` 不传 `validator`，`edit_hdevelop_code` 永远只报 `structure/UNVERIFIED`，与「可选非执行 HDevEngine 加载」的工具描述不一致 | `runtime/tools.py:276-292`（原） | 带真实 HALCON 解释器编辑错误语句仍返回 `ok=true`，只标 `structure` |
| 5 | 空 body（`<body/>` 或 `<body>\n  </body>`）插入报 `Procedure 不存在`，无法向空 Procedure 写入第一条语句 | `readers/edit.py:247-249, 271-272`（原） | `<body/>` + `insert` → `invalid_edit: Procedure 不存在: main` |
| 6 | 双字节编码源码（UTF-16，`read_hdevelop_code` 明确支持）按 `utf-16` 直接分段编码，写入时每段带 BOM、`_gt` 找 `>` 失败，得到 `XML 标签未闭合` 或破损文件 | `readers/edit.py:68-73, 161, 290`（原） | UTF-16 声明文件编辑 → `XML 标签未闭合`；utf-16-be 甚至「成功」但内容错位 |

### 2.1 第二轮复审判出的阻断项（已修复）

独立复审在 `137cd67` 上再跑一轮，发现 4 项缩进/自闭合节点缺陷，均由 `84497e9`、`89eaa43` 修复：

| # | 缺陷 | 触发场景 | 复现证据 |
| --- | --- | --- | --- |
| 7 | 自闭合空节点 `<c/>` / `<l/>` 的 `replace` 写入 text 区间，产出 `<c/>* note` | 对空注释行写内容 | 重解析后 comment 仍为空、新文本成 body 游离字符；`parse_source` 不报错，属静默内容丢失 |
| 8 | `insert` 的 before/after 分支都叠加兄弟缩进 | 4 空格缩进的 body | 插入行变成 8 空格；连续插入缩进逐次累积（3 次后 24 空格） |
| 9 | `_closing_indent` 用 `rfind` 返回值直接切片，把换行符算进缩进 | 空 body 插入 | 产物出现 `\n\n` 空行，闭合标签缩进错位 |
| 10 | 多节点 `replace` 的区间从标签开始，首行再补一次缩进 | 4 空格缩进 body 的 2 行替换 | 首行 8 空格、后续行 4 空格 |

## 3. 应当修复（已修复）

- 单节点替换未校验节点类型：`<c>` 可被就地写成不带 `*` 的 `<c>`、`<l>` 可被写成 `* ...`，产出非法代码行。现改为拒绝并要求 `delete + insert`。
- `statement` 允许空串写入 `<l></l>`；`new_lines` 不校验 `kind`。现统一走 `_validate_node_text`。
- 空 body 插入缩进重复、行尾多出空行。现按兄弟节点/闭合标签缩进重建。
- Runtime 工具清单预期值与接口文档计数未随第 14 个工具更新（3 处测试 + 1 处文档）。

## 4. 修复后验证证据

最终被测代码：`89eaa43`（本工作树 HEAD 的代码提交；其上的 `b37a8ff`/后续 docs 提交不含源代码改动）。

| 项目 | 结果 | 命令/证据 |
| --- | --- | --- |
| 定向 pytest（edit/read/runtime tools/controller/viewport/evidence/#38 stdio） | `295 passed` | `.venv` + `PYTHONPATH=src` |
| 全量 pytest | `1169 passed, 10 failed, 12 skipped` | 10 项失败与 main 基线一致（缺 `.venv`/`uv` 的环境门禁用例），非本次改动引入 |
| ruff（src/tests/scripts/packaging） | `All checks passed!` | |
| mypy | 仅剩基线 `installer/lifecycle.py:261` | 该文件不在本次改动范围 |
| `git -c core.whitespace=cr-at-eol diff --check` | exit 0 | CRLF 项目空格检查 |
| 真实 HALCON 24.11 非执行加载 | PASS / FAIL 均真实 | 正确语句 → `validation.status=PASS, validation_level=hdevengine_load, executed=false, loaded=true`；`gen_circle (` → `program_syntax`，`candidate_sha256 == new_file_sha256`，原文件 bytes 不变 |
| 真 MCP stdio 端到端 | 通过 | 14 工具；`read` → `dry_run`（文件未变）→ `edit`（2 处）→ 重新 `read`（`['Value := 0','Value := 1','Value := 2','* added note']`）→ `validate_hdevelop`（`loaded=true`，`script_sha256` 与磁盘一致）；陈旧 SHA 返回 `file_changed` 且文件稳定 |
| 官方保存源字节保真 | 通过 | `examples/hdevelop/Image/Acquisition/file.hdev`、`procedures/general/calculate_lines_gauss_parameters.hdvp`、`disp_message.hdvp`：插入 2 行注释 + 真实加载校验全 PASS，difflib 仅报告这 2 行新增 |
| 第二轮独立复审 | `review_passed` | 独立子代理对 `84497e9` 出结论：自闭合 5 种写法全判定 True、CRLF/空缩进/连续插入稳定、pytest 与 ruff 通过 |
| 第三轮独立复审 | `review_passed` | 另一独立子代理对 `89eaa43` 增量出结论：LF/CRLF 空 body 缩进、Tab/无缩进/同物理行多节点 replace 均无重复缩进，`31 passed`、ruff 通过；父提交上两个新用例 failed |
| 官方示例解析扫描 | `1034` 个文件，`1024` 无警告 | 10 个含未知行为属性（如 `as_id`），读取标记 `incomplete_semantic_view`、编辑拒绝，符合规格 5 |

## 5. 未验证（如实保留）

- 本机 `tests/test_runtime_halcon.py` 等需硬币夹具 `halcon test/detect_coins.hdev` 的用例未运行（工作树无该夹具），与 #41 无关。
- HDevelop GUI 编辑器显示行号与 `body_line` 的逐行对齐未做 GUI 复核，保持 UNVERIFIED（#40 已记录）。
- Windows 多用户/SID/ACL 不在范围内。

## 6. 修复后仍存在的已知限制（非阻断）

- `.hdvp` 的候选加载校验依赖原文件名（HDevelop 按文件主名解析 procedure 名）；已改为在临时子目录保留原文件名，临时目录会清扫。
- `dry_run=true` 只做 XML 结构校验，不启动 HDevEngine（有意为之：dry_run 是只读快速路径，工具描述已说明）。
- 共享物理行的删除只移除目标节点，不再重排兄弟节点；产物是合法 XML，但同行的两个节点会保持同行。
- 多行开标签（如跨行的 `<c\n  />`）在替换重建时会压缩成单行；内容与语义不变，纯格式归并。
- 编辑只保证单字节兼容编码（UTF-8/ASCII/UTF-8-BOM）的字节保真；UTF-16 源码由 `read_hdevelop_code` 支持读取，`edit_hdevelop_code` 明确返回 `unsupported_encoding`。
- `replace` 传 `new_lines=[]` 会把选中区间清空（原 `137cd67` 起即有行为，非本轮引入）；需要删行请用 `operation="delete"`。
