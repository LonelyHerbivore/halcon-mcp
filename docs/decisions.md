# HALCON Knowledge MCP v1 — 已确认决策（冻结基线）

最后确认日期：2026-10-21。用户明确选择的方案优先于一般工程建议。

| 维度 | 决定 |
| --- | --- |
| 核心用途 | 为 AI 提供 HALCON 官方知识，而非代码执行 |
| 形态 | 通用独立本地 MCP，面向其他用户发行 |
| 技术栈 | Python MCP Server，SQLite FTS5 |
| 支持 HALCON | 24.11.x |
| 算法接口语言 | 仅 HDevelop |
| 知识范围 | MVTec 官方 Operators、HDevelop 示例、官方技术指南 |
| 资料检索 | 本地优先；官方在线链接/查询按需补充 |
| Embedding | 明确不需要 |
| MCP 传输 | stdio |
| Agent 指导 | 服务使用说明 + Tool descriptions + 可查使用指南 |
| 客户端集成 | 安装向导按用户勾选的 Agent 注册全局 Knowledge/Runtime MCP；未勾选 Agent 不修改 |
| 发行 | Windows Setup.exe，Inno Setup 6 |
| 安装位置 | 用户自由选取单一根目录，所有文件归其子目录 |
| 安装范围 | 管理员执行安装；多用户隔离的自动化验证**已永久移除**（2026-10-23） |
| 知识库 | 只读索引，管理员更新 |
| 运行数据 | 用户目录按约定分开，但**不做** SID/ACL 自动化验收（见下方 2026-10-23 决策） |
| 第一版禁止 | HDevelop 执行器、自动调试、个人项目扫描、WebCodex 专属适配 |

## 已做的环境观察（仅开发机，不作为通用路径）
- `D:\Halcon MCP`：可访问；作为开发根目录。
- `F:\Inno Setup 6\ISCC.exe`：存在。
- `F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`：当前 HALCONROOT。
- 已观察到 Operator HTML、本地 help、PDF 文档、官方 HDevelop examples；安装器仍必须在每台用户电脑上重新检测。

## 决策带来的实施约束
- 共享索引由管理员更新；更新时**不能破坏**正在进行的只读会话（见 M4 的版本指针发布）。
- 文档准确性必须与 HALCON 24.11 本机实际资源匹配。在线更新只作补充，不可覆盖本机版本事实。
- 安装位置权限属部署环境责任；程序遇到不可写/不可读时给明确错误而非静默失败，但不自行修改系统 ACL。

## 2026-10-23 决策变更：永久移除 Windows 多用户 / SID / ACL 验收

**用户决策（本条覆盖上一条优先级调整中「G0 仍是发布前必须完成项」的部分）**：

1. 永久移除 Windows 多用户 / SID / ACL 测试，以及所有相关的**阻塞门禁**（含原 G0 双账户门禁）。这些内容不再出现在计划、实现或验收矩阵中。
2. 相应代码与测试已删除：`security/acl.py`、`security/probe.py`、`security/cross_user.py`、`scripts/g0_cross_user.py`、`tests/test_g0_cross_user.py`、`tests/test_security_probe.py`、`tests/test_probe_path_safety.py`、`tests/test_sqlite_readonly_acl.py`、`docs/g0-cross-user-verification.md`，以及 `scripts/check.sh` 的 `acl-probe` 步骤。
3. v1 的安全范围收缩为用户可接受的最小集合：基本文件/路径安全（官方源根边界、拒绝路径穿越与重解析点）、官方源目录只读、stdio stdout 纯协议、请求大小/页数/超时上限、准确的状态披露与结构化错误。
4. **未经真实验证的安全能力必须明确标注 UNVERIFIED**。删除测试不等于获得安全证明；不得在任何文档、README 或提交说明中声称多用户隔离、ACL 保护或跨用户隐私「已验证/已通过」。
5. 该决策不改变其余冻结范围（HALCON 24.11.x / HDevelop、MVTec 官方资料、SQLite FTS5、stdio、单安装根）。安装器仍可按管理员安装发布，但安装后的权限模型属于部署环境责任，不在本项目自动化验收内。

## 2026-10-27 决策变更：按 Agent 选择全局 MCP 注册

用户要求安装时选择要注册的 Agent。安装向导提供 Codex 与 Claude Code 的多选项；
对每个选中的 Agent 注册两个全局条目：

- `halcon` → `<安装根>\halcon-mcp.exe serve`
- `halcon-runtime` → `<安装根>\halcon-mcp.exe runtime serve`

Codex 使用默认用户级 `mcp add` 配置，Claude Code 使用 `--scope user`。
注册在原始用户上下文执行；命令失败只记录安装结果，不阻断程序文件安装。
安装包同时保存四条命令到 `client-commands.txt`，便于复核或手动重试。

## 2026-11-03 决策变更：所选 Agent 默认安装全局指导区块

在安装向导中勾选 Codex 或 Claude Code 后，除了注册 `halcon` 与 `halcon-runtime`，还默认更新对应用户级全局 `AGENTS.md` / `CLAUDE.md`，无需对指导再次选择。Agent 勾选框的默认未选状态保持不变，未选 Agent 与静默安装不修改相关客户端文件。

指导由 `<!-- halcon-mcp:begin -->` / `<!-- halcon-mcp:end -->` 标记管理。若已有完整区块，**无条件以当前安装包的新内容覆盖区块内旧文**；其他用户内容保留；损坏、重复、缺失半个标记时拒绝写入并报告。升级必须幂等，卸载时经客户端清理确认只移除本项目区块。参考 `docs/specs/halcon-mcp-global-agent-registration.md`。

## 2026-10-23 优先级调整（历史记录，部分被上条覆盖）

用户曾要求优先获得可用的 HALCON MCP 查询能力，允许在 G0 证据完成前推进 M1–M3。该调整的阶段阻断含义已被上条决策取代；其中「保持基本路径安全、只读资源边界、stdio 输出纯净、请求限额和状态披露」仍然有效。

## 非阻塞实现假设（可以在测试中调整）
- Python 冻结/打包工具可在实现阶段通过实际兼容性试验选择；不把构建工具偶然选择固化为产品要求。
- Index schema、具体 Tool 参数可在 docs/mcp-interface.md 的契约下细化，但不可背离上述产品边界。

## 2026-10-24 决策变更：M7 合法 .hdev 生成规范（Runtime 路线第一步）

背景：`halcon test/ClaudeCode会话分析/03_复盘与改进建议.md` 记录的直接根因是——Agent
能查到算子签名，却把纯文本 HDevelop 语句保存成 `.hdev`，`hrun.exe` 报
`The file is not a valid XML file`，任务因此无法闭环。

1. **新增 Python 原生生成器**（`src/halcon_mcp/writers/`）：只生成 HALCON 24.11 的
   原生 HDevelop XML，代码进 `<l>`、注释进 `<c>`，按 XML 规则转义；同时提供静态
   结构校验与错误定位。**禁止**把纯文本改名成 `.hdev`，也不提供这条旁路。
2. **旧的只读知识 MCP 契约不变**：仍为七个工具、只读、不执行 `.hdev`。M7 不新增
   MCP 工具；生成与校验只经 CLI（`halcon-mcp hdev new|check`）或库调用。生成指南
   通过既有工具 `halcon_usage_guide(topic="generating")` 暴露。
3. **`read_example` 语义澄清**：返回的 `lines[]` 是从 XML 节点取出的**纯文本代码行**，
   不是可直接保存的源文件；结果新增 `source_format` / `code_view` / `raw_xml_note`
   三个字段，避免被误当成完整 `.hdev`。
4. **验证纪律**：结构检查（`hdev check`）只覆盖 XML 与节点结构，不覆盖算子调用
   合法性，更不覆盖算法正确性。没有 `hrun.exe -b -P` 退出码 0 与变量输出，就不得
   在任何文档或报告里称该脚本「已通过/PASS」，只能写「未在 HALCON 运行过」。
   HALCON 不可用时统一标 SKIP/UNVERIFIED。
5. **执行能力仍不在本阶段**：M7 不实现 HDevEngine、不运行脚本、不做对象观察；
   这些属于 M8 及之后，且届时须为独立的可选 Runtime MCP 契约
   （`docs/runtime-mcp-interface.md`），与只读知识 MCP 进程/权限分离。
6. 冻结范围不变：HALCON 24.11.x / HDevelop、MVTec 官方资料、SQLite FTS5、stdio、
   单安装根、手动接入；不修改 HALCON 安装目录与用户原始图像。

## 2026-10-24 决策变更：M9 真实执行与结果采集（Runtime 可选服务）

背景：M8 证明 HDevEngine 可作主路线（能真实取到控制变量与 Iconic Object），
M9 据此实现执行服务。以下为本次确定的边界，后续阶段不得擅自扩大。

1. **执行是独立可选服务**：`halcon-mcp runtime serve` 启动 `halcon-runtime`
   MCP（三工具 `validate_hdevelop` / `run_hdevelop` / `get_run_variables`）。
   旧知识 MCP（`halcon-mcp serve`）仍是七工具、只读、不导入 `halcon`、不执行脚本。
   两者必须分开启动、分开授权；不存在「装上就自动获得执行能力」的路径。
2. **执行环境独立**：Worker 必须用装了官方绑定 `mvtec-halcon` 的解释器
   （默认项目内 `.venv-runtime`）。绑定不进 `pyproject.toml`、不进发行包、不入库。
3. **原始文件只读**：用户 `.hdev` / `.hdvp` / PNG 一律不改。需要改常量时，只在
   `<run_dir>` 的隔离副本里改**字面量赋值**，执行前后核对 SHA-256；表达式右侧、
   重复赋值一律拒绝并说明原因。
4. **参数化优先级**：Procedure 输入参数（含图标输入）优先；没有输入参数的
   `main` 程序只能用 `constants`（隔离副本）。传了但不生效必须在结果里明确说明，
   不得静默忽略。
5. **超时/取消/清理是硬要求**：超时 124、取消 130、Worker 崩溃 -1 必须互相可区分；
   超时/取消必须结束**整棵**进程树，被杀后下一次运行自动重启；控制器关闭后不得
   残留子进程。HDevEngine 是进程级 singleton，因此单会话串行执行。
6. **错误位置语义固定**：`body_line` 是 procedure body 直接子节点的序号（从 1 起，
   含 `<c>`），与 HALCON 自己的 `line:` 一致；`physical_line` 是 XML 文件行号。
   两者必须同时给出，且不得互相冒充。
7. **不改 M7/M8 的既有契约**：`hdev new|check`、`read_example` 的语义、七工具的
   输入输出与 stdio 纯净性均保持不变。
8. **不做**：任意 Python 表达式执行、多 Worker 并发、强沙箱承诺、多用户/ACL 测试。
   执行能力不等于安全隔离；文档与结果里不得暗示相反结论。

本机实测依据（2026-10-24，HALCON 24.11.1.0，`hrun.exe -b -P`）：
- 生成的最小脚本退出码 0；中文注释与 `&lt;`/`&amp;`/`&gt;` 转义后可加载并可 `--dump` 取值；
- 生成的 `.hdvp` 被 `import` 后调用成功；
- 纯文本改名 `.hdev` 退出码 127 且报 `not a valid XML file`；
- **非空** `<c>` 文本不带 `*` 会导致 `invalid program line`；**空 / 纯空白 / 自闭合 `<c>`
  可加载**（HDevelop 自己保存的官方示例里就有这类节点）；`<l>` 内单语句折行会被当作
  空白，两条语句写进同一 `<l>` 才会报错；
- 执行入口是 `main`；`.hdvp` 不能直接当脚本运行（`hrun -b -P lib.hdvp` 必失败）；
- 外部调用名取库文件**主文件名（stem）**，不是文件内 `<procedure name>`；只 `import`
  不解析库内 body，必须真实调用一次才能暴露库内语句错误。

## 2026-10-24 决策变更：M10 统一对象检查与 M10.1 灰度统计

背景：M9 已能真实执行并取控制变量；M10 要让 Agent **只传 run_id/object_ref 与指标名**
就拿到 HTuple/Image/Region/XLD 的原始属性与 Region×Image 灰度统计，不再自己写检查脚本。

1. **引用只活在 Worker 进程内**：`run_hdevelop` 的 `capture_iconic` / `capture_control`
   显式声明要留哪些对象；不声明就不留（引用占内存，不能默认全留）。`run.json` 只记
   「有哪些引用 + 属于哪个 worker epoch」，不落盘对象本身。Worker 重启、LRU 逐出、
   显式释放后，旧引用一律 `object_expired` 并给出 `reason`，绝不悄悄重跑脚本。
2. **统一入口，不按指标加工具**：`inspect_runtime` 一个工具覆盖对象检查与统计两种模式，
   用 `object_ref` / `region_ref` 区分；不再为每个属性开新 MCP 工具。
3. **不编造指标**：请求不适用于该对象类型的指标时，返回 `allowed_metrics`，并在
   `unsupported_metrics` 里列出被忽略项；不允许静默跳过或返回 0。
4. **Domain 必须显式处理**：HALCON 的 `intensity` / `min_max_gray` / `gray_histo` /
   `entropy_gray` 都忽略 Image Domain（官方 Notes）。`domain_policy=intersection`
   由本工具显式做 `intersection(Region, get_domain(Image))`；`region_only` 按 Region
   本身统计并在结果里声明策略。空区域不把 HALCON 的 `0.0` 当真实均值。
5. **方差/标准差定义固定**：`stddev` = HALCON `intensity` 的 Deviation（**总体标准差，
   除以 N**）；`variance = stddev²`；N=1 时 HALCON 规定 Deviation=0.0。
6. **多通道不隐式混色**：图像通道数 >1 时必须显式给 `channel` 或 `channel='all'`；
   缺省直接 `channel_required`，绝不默认把 RGB 当灰度。
7. **量化与类型限制如实披露**：`gray_histo` 对 real/uint2/int2/int4 量化到 256 档，
   结果标 `quantized=true`；`entropy_gray` 对 uint2/real 报 `#9001` 时按对象返回
   结构化错误，其余指标照常返回。
8. **预算优先于完整性**：分页（对象索引 / Tuple 元素）受 `limit`/`offset` 约束，
   结果 JSON 受 `max_bytes` 约束，昂贵指标受 `time_budget_ms` 约束；任何裁剪都显式
   写进 `budget`（`bytes_truncated` / `trimmed` / `dropped_for_budget`），不静默截断。
9. **M9 验收 P2 一并修复**：D1——MCP 的 `run_hdevelop` 增加 `iconic_inputs`、CLI 增加
   `--iconic NAME=PATH`，Procedure 图像输入能力与文档一致；D2——`runtime serve` 用
   `try/finally` 关闭 `RuntimeController`，正常退出即回收 Worker 进程树。
10. **不做**：任意表达式/脚本注入、把对象引用持久化到磁盘、跨进程共享引用、并发执行、
    强沙箱。上述边界与 M9 一致，不得扩大。

## 2026-10-27 决策变更：M13 知识查询精简与来源核验

背景：2026-10-24 复盘记录里，一轮受控任务用了 32 次 `get_operator` 单查（其中 4 个
名称其实不是算子），累计把 109460 个字符的响应塞进上下文。M13 的目标是减少重复
往返与上下文，同时不牺牲签名正确性与来源追溯。

1. **工具数仍是七**：批量与精简通过既有 `get_operator` 的可选参数实现
   （`batch: list[str]`、`detail: "full"|"compact"`），不新增第八个知识工具，
   也不改七工具冻结条款。单名**算子命中**输出字段保持兼容；未收录名分支在 M13
   起按 `kind` 细分并附 `next_steps`（procedure 命中时还有 `call_form`），
   属声明过的契约扩展。
2. **批量上限 10 个名称**：超过即 `invalid_argument`；结果按请求顺序返回、重复项保留，
   便于调用方把「这一批算子」与自己的代码顺序对齐。
3. **紧凑模式只砍正文，不砍来源**：`detail="compact"` 去掉 `description` 与
   `params[]`，保留 `signature`、`version`、`source`（官方帮助页绝对路径）。
   需要参数细节时对单个算子再查 `detail="full"`。
4. **算子与 Procedure 严格区分**：官方 `procedures/` 下的 `.hdvp`/`.hdpl` 单独索引到
   `procedures` 表，与 `operators` 分开计数。`get_operator` 未命中且确属官方
   procedure 时返回 `kind="procedure"` 与 `call_form`（取自库文件 `<interface>`，
   **不是**算子签名），否则返回 `kind="unknown"` 与检索指引。两类都不产出算子签名。
4a. **每个 occurrence 都保留，重名必须披露**（2026-10-27 M13 复查）：`procedures`
   主键为 `(name, rel_path)`，同名不同库文件不静默覆盖；查询返回全部候选，
   有歧义时附 `ambiguous=true` 与 `candidates[]`，不得只给一条唯一 `call_form`。
   `call_form` 按 `<interface>` 文档顺序平铺，包含 `<io>`/`<oo>` 对象参数。
4b. **schema 版本随表结构升级**：M13 复查把 `SCHEMA_VERSION` 升到 2；schema 1 的
   旧索引整体判不可用并给出 `index update` 指引，不做半可用降级。
5. **标准化验证口径**：`scripts/e2e_m13_knowledge_efficiency.py` 固定使用复盘会话的
   32 个真实名称，比较调用次数与响应字符/字节；同时经真实 stdio MCP 子进程复算。
   真实客户端的 token 与费用在没有授权会话时一律标 UNVERIFIED，不编造。
6. **冻结边界不变**：执行仍在独立 Runtime MCP；知识进程只读、不导入 `halcon`、
   stdout 仅协议消息；索引只来自本机官方 24.11 资源，不做跨版本替代。
