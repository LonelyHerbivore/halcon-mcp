# HALCON Knowledge MCP v1 — 开发实施计划

> 状态：**M0 已完成；M1–M3 功能实现完成（2026-10-23），M4–M6 未开始**。更新日期：2026-10-23。此文档是开发执行顺序与阶段验收依据；产品决策以 [decisions.md](decisions.md) 和根目录 `AGENTS.md` 为准。

## 1. 目标、边界和完成定义

- 产品：供其他 HALCON 开发者自行安装、手动接入任意兼容 stdio MCP 的 Agent 的独立 Windows x64 工具。
- v1 只服务 HALCON 24.11.x 的 **HDevelop** 官方知识：算子签名、官方 .hdev/.hdvp 示例、官方技术指南。
- Python 实现 MCP Server；SQLite 结构化索引 + FTS5；本地离线可查，按需提供可核实的 MVTec 官方链接。
- 发布 Setup.exe；管理员安装至用户自选的**一个安装根目录**，所有 Windows 账户共享程序和只读知识库，运行数据按账户隔离。
- 不执行/调试 HALCON 程序，不扫描私人项目，不使用向量数据库，不自动检测或修改 Codex、Claude Code、WebCodex 配置，不打包 MVTec 商业文件。
- **完成定义**：标准 MCP 客户端可初始化并调用 7 个工具；官方来源与版本可追溯；离线查询可用；安装、升级、卸载、多用户 ACL 测试通过；安装包不要求目标用户预装 Python。

## 2. 固定路径与目录规划

开发根：`D:\Halcon MCP`；项目控制的源码、虚拟环境、缓存、构建中间文件、日志、测试数据和发行制品不得散落到其他盘或 C 盘。

```text
D:\Halcon MCP\
├─ AGENTS.md                  # AI 开发强制约束（已存在）
├─ README.md                  # 用户安装与手动接入指南（已存在）
├─ docs\                      # 决策、架构、协议、安全与本计划（已存在）
├─ pyproject.toml             # M0 创建：工程与工具配置
├─ <dependency lockfile>      # M0 创建：锁定 Python 依赖
├─ src\halcon_mcp\
│  ├─ cli\                   # init / doctor / index update / serve
│  ├─ discovery\             # HALCON 安装和官方资源发现
│  ├─ knowledge\             # schema / import / FTS / 只读查询
│  ├─ readers\               # HDevelop / Operator HTML / PDF
│  ├─ server\                # stdio MCP 与 7 个工具
│  └─ security\              # 路径校验、账户隔离、只读发布协作
├─ tests\                    # 单测、协议、集成、安全回归
├─ packaging\                # Inno Setup .iss、打包与安装验证脚本
├─ scripts\                  # 本机开发与离线诊断
├─ .venv\                    # 项目独立 Python 环境
├─ .cache\ tmp\ logs\        # 构建/测试临时输出
├─ build\                    # 打包中间产物
└─ dist\                     # Setup.exe 与发布清单
```

其中未存在的目录均为**计划结构**，不得据此声称已经创建。实际发布的目录结构见 [installer-security.md](installer-security.md)，与开发目录不同。开发机 HALCON 参考路径 `F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady` 和编译器 `F:\Inno Setup 6\ISCC.exe` 均不得硬编码进发行产品。

### 构建环境约束
- 优先 Git Bash/POSIX Bash，Python 使用项目本地虚拟环境；不要全局安装开发依赖。
- 显式指定构建和测试临时路径（如 `TEMP`、`TMP`、`PIP_CACHE_DIR`、`PYTHONPYCACHEPREFIX`、pytest 缓存）到项目目录；审计打包工具是否仍使用系统临时目录。
- Windows 本身或第三方安装器的系统级临时行为需单独核验；不得在未验证前宣称“整个安装过程绝不写 C 盘”。
- Git 仓库尚未建立；M0 在本目录初始化并增加 `.gitignore`（排除虚拟环境、缓存、索引、日志、打包文件及可能受限的官方资料）。不执行远端推送。

## 3. 架构及入口

```text
Agent（用户手动配置）
   └─ stdio → halcon-mcp.exe serve（普通用户、只读）
                 ├─ MCP Tool Router / Server Instructions
                 ├─ Operator 精确查找与 FTS5 检索
                 ├─ Example / Guide 元数据检索
                 ├─ 安全按需 Reader（官方目录内）
                 └─ SQLite 只读知识库（机器共享）
管理员 CLI：init / index update → 发现官方资料 → 离线构建新索引 → 校验 → 受控发布
独立 CLI：doctor → 只读检查配置、版本、目录权限和索引有效性
```

- 原始官方资源只读；索引优先存来源指针、经授权的元数据/必要检索词，不复制原始官方文件供重新分发。
- 精确 HDevelop 算子名命中优先；无确证签名时返回 unavailable，而不是猜测。
- 不依赖 MCP Resources/Prompts 一定被 Agent 转发；关键使用指导通过 Tool 描述、Server Instructions 和 `halcon_usage_guide` 同时提供。
- `serve` 的 stdout 只能包含协议消息；错误、诊断日志走 stderr/隔离日志。

## 4. 分阶段任务及验收门禁

### M0 — 工程底座与两个高风险技术验证（先做）
**任务**：补齐 Git、pyproject/锁定依赖、模块空骨架、pytest/静态检查入口、开发缓存路径约束；在真实 Windows/NTFS 环境验证“共用只读根目录 + 首次创建 SID 私有目录”的 ACL 方案；确认本机 SQLite FTS5、MCP Python SDK、Python 打包方案的最低可行性。

**交付**：可重复的工程自检命令；ACL 设计试验记录；依赖与打包工具选择记录；`tests/` 基础回归框架。

**早期开发策略**：M0 先完成工程基础、路径边界、stdio、依赖锁定、SQLite FTS5 与基本安全回归。G0 双账户权限证据保留为发布验收要求，当前缺少两个真实普通账户时标记为**未验证**，并允许继续 M1、M2、M3 的功能开发。若单根目录 ACL 模型不可行，需在 M4/M5 报告冲突，不擅自改成 AppData/ProgramData。

### M1 — HALCON 官方资源发现与格式探针
**任务**：实现路径优先级（明确配置 → 环境变量候选 → 可证明的本机安装 → 提示手动指定）；严格辨别 HALCON 24.11.x；清点 help、Operator HTML/元数据、examples、procedures、PDF/HTML guides；研究实际 .hdev/.hdvp 编码/结构并建立少量合法测试样例。

**交付**：`discover` 功能、`doctor` 初版、资源清单和分类缺失报告、格式解析测试素材的来源记录。

**门禁 G1**：能辨别 17.x、24.11.x、其他版本及环境变量错配；缺少示例或指南不阻断算子能力；不全盘扫描、不改变 HALCON 安装内容。

### M2 — 官方知识索引、检索和安全 Reader
**任务**：设计 `sources/operators/examples/guides` 结构化表和 FTS5；实现官方算子签名/参数解析、示例依赖索引、指南章节定位；按需读取官方示例行段与指南章节；构建哈希/mtime/版本检查与增量索引；查询结果限制大小/分页；建立中文术语到官方英文算子/主题的可维护映射表。

**交付**：建库/更新流程、实际索引统计、查询/Reader API、兼容编码样例和单元测试。

**门禁 G2**：对 `threshold` 等真实官方算子返回与 HALCON 24.11 文档一致的签名；示例可按 ID 和行号读取；中文查询通过人工术语映射可命中预期文档；失效文件、越界 ID/路径、巨量输出均安全失败。**不能假设 FTS5 自带充分的中文分词或语义理解。**

### M3 — stdio MCP Server 与七个工具
**任务**：固定工具的 JSON Schema、输入上限、分页与错误结构；实现 `search_knowledge`、`get_operator`、`search_examples`、`read_example`、`get_guide_links`、`read_guide_section`、`halcon_usage_guide`；提供 Server Instructions、工具级用途描述、人工接入说明。

**交付**：`halcon-mcp serve`、官方 MCP 客户端协议冒烟脚本、Tool 契约测试及查询示例。

**门禁 G3**：initialize → tools/list → tools/call 连续成功；stdout 无其他文本；不运行 .hdev、不修改客户端配置；离线和部分官方资料缺失时均有清晰降级。

### M4 — 多用户权限、只读发布与恢复
**任务**：实现安全的 SID 私有运行目录初始化、跨用户 ACL 验证、管理员专属 `index update`；以离线新库 `integrity_check` 验证后受控切换共享只读索引；验证数据库占用、Windows 文件锁、升级/恢复、版本变化与重复运行的幂等性。

**交付**：安装目录 ACL 执行与审计方法、多账户测试记录、并发更新/回退方案。

**门禁 G4（发布前）**：管理员 + 至少两个普通 Windows 用户的真权限测试，互不读取/修改私有运行数据；普通用户不能篡改 exe/config/db；索引更新时查询不中断或可明确恢复；Windows 锁定文件时不得强制删除和损坏索引。M0 的 ACL 探针在此完成全面回归。G0 证据在此阶段补齐。

### M5 — Windows Setup.exe 安装与升级
**任务**：冻结 Python 应用（实际验证后再选择打包器），Inno Setup 6 脚本编译；支持用户自定义单根目录、管理员安装、HALCON 资源发现与路径提示、知识索引初始化；明确升级/卸载的数据保留策略；打印 Codex/Claude Code 等的**手动**接入示例。

**交付**：`dist\HALCON-MCP-v1-Setup.exe`（目标命名，实际以构建制品为准）、`packaging\` 脚本、依赖/制品清单、SHA-256 与安装日志。

**门禁 G5**：目标机无需预装 Python；Setup/升级/卸载后 ACL 保持正确；不自动注册任何 Agent，不夹带 HALCON DLL/受限官方文件，不将开发机 D/F 盘路径写入发行配置。

### M6 — 完整回归与发布
**任务**：在清洁 Windows x64 环境验证全新安装、手动指定非默认 HALCON 路径、缺失资料、错误版本、离线查询；使用真实 MCP 客户端手动接入并测试 7 个工具；复验 ACL、升级/卸载和回滚；完成 README 用户手册、已知问题、发布清单。

**交付**：发布包、测试结果、版本与授权说明、手动接入指令、未通过项清单。

**门禁 G6**：以 [acceptance.md](acceptance.md) 的功能/安全矩阵为最终验收依据；任何未跑的真实机器或双账户测试必须标注“未验证”，不得视为通过。

## 5. 公共 Tool 契约

| 工具 | 核心用途 |
| --- | --- |
| `search_knowledge` | 全部官方知识按类别检索 |
| `get_operator` | 精确查询 HDevelop 算子签名与参数 |
| `search_examples` | 通过关键词/算子找到官方示例 |
| `read_example` | 按示例 ID、行段查看原始 HDevelop 内容 |
| `get_guide_links` | 获取官方指南、章节及可信来源链接 |
| `read_guide_section` | 有本地资源时读取指定章节/页，受长度约束 |
| `halcon_usage_guide` | 让 Agent 学会按需调用本 MCP |

详细参数和输出契约由 [mcp-interface.md](mcp-interface.md) 维护。未通过真实官方资料验证的签名、页码、URL 不得输出为事实。

## 6. 三个优先风险及应对

1. **单根目录 × 多用户隔离**：Windows ACL、继承、目录抢占、reparse point 与普通用户创建 SID 子目录同时成立很难；在 M0 先构造最小安全试验，M4 再验证真实多账户。
2. **SQLite 只读共享与管理员发布**：只读客户端不得依赖在受保护目录写 WAL/SHM；Windows 文件占用导致替换失败时，必须采用可回退的受控发布策略，不假定 POSIX rename 语义。
3. **官方数据准确性与许可**：HALCON 本地元数据、示例格式和版本可能不一致；分离“已验证 24.11 签名”和“仅供参考的链接”，不复制受版权限制的原始材料进 Setup。

其他风险包括：中文检索召回不足（用人工同义词集和 Top-5/10 标注集衡量）、PDF 图表不可提取（返回明确限制）、第三方 Python 冻结工具体积/杀软问题（M0 预演后定型）。

## 7. 工作方式与阶段交付规范

- 按 **M0 基础 → M1 资源发现 → M2 索引/Reader → M3 七工具 → M4 多用户与发布 → M5 Setup → M6 回归发布** 推进。M0 的基本安全回归是早期质量要求；G0 双账户验证属于 M4/M5/M6 发布门禁，不阻断 M1-M3 的功能开发。
- 每一阶段提交：变更路径清单、可复现运行命令、实际通过/失败/未运行的测试、风险与剩余工作；不同阶段不得凭空称已完成。
- 接口变更同步维护 `docs/mcp-interface.md`；架构决策变更先记录 `docs/decisions.md`；安装/权限变更同步维护 `docs/installer-security.md`。
- v1 不提供自动接入；用户自行按 README 配置对应 Agent。不要写入其他项目、HALCON 安装目录或 C 盘。
- **本轮工作只制定计划；M0 创建工程骨架和运行测试是下一轮实施任务。**

## 8. 当前优先级变更（2026-10-23）

用户明确将“可用 HALCON MCP 功能”置于 Windows 多用户权限隔离之前。开发 Agent 应优先交付：

1. HALCON 24.11 官方资源发现与版本识别；
2. HDevelop 算子签名解析与准确来源追踪；
3. SQLite 结构化表与 FTS5 索引、增量更新和受控 Reader；
4. 可查询官方算子与示例的端到端 MCP；
5. 七个工具的 stdio 协议、输入限制、分页和错误契约。

多用户 ACL、双账户跨用户读写验证、安装器权限和升级恢复仍属于 v1 必需项，统一安排在 M4-M6 发布验收阶段。开发期间保留基本路径安全、只读源目录、stdout 纯协议、重解析点防护和未验证状态披露。

## 9. M1–M3 实现记录（2026-10-23）

已实现并通过 `bash scripts/check.sh`（309 项 pytest 全绿）与真实本机端到端核对
（`python scripts/e2e_real_halcon.py`，`REAL_HALCON_E2E: PASS`）：

| 阶段 | 实现 | 关键文件 |
| --- | --- | --- |
| M1 资源发现 | 显式配置 → `HALCONROOT` → 候选；`version.txt` 严格 24.11.x；示例根单独确认 | `src/halcon_mcp/discovery/__init__.py` |
| M2 索引/Reader | 算子 HTML（仅 HDevelop）、.hdev/.hdvp、指南索引 → SQLite + FTS5；sha256 增量、临时库 + `integrity_check` 后原子替换 | `knowledge/{schema,build,query}.py`、`readers/{html,operators,hdevelop,guides}.py` |
| M3 七工具 | stdio MCP，7 工具 + Server Instructions + 使用指南；统一分页/截断/结构化错误 | `server/{tools,mcp_server}.py` |
| CLI | `init` / `doctor` / `index update|verify` / `serve` | `cli/main.py` |

真实资源实测规模（开发机 24.11.1.0）：算子 2387、官方示例 1002、指南条目 1599、
参数 9818；全量建库约 23 秒、增量重建约 6 秒。目录下另有 325 个 Class 页/导航页
（无 HDevelop 调用形式）被明确跳过，不当作算子。

未覆盖或未验证（不得据此宣称完成）：
- 真实两个 Windows 标准账户的跨用户 ACL 证据仍未采集（G0 = UNVERIFIED，属 M4–M6）；
- 未做 Setup.exe、未做升级/卸载回归、未在清洁机器验证无 Python 安装；
- 索引共享只读发布、管理员受控更新与并发读者回归尚未实现（M4）；
- 指南仅提取文本，PDF 图表/公式不可提取；中文检索依赖人工维护的同义词表。

### 9.1 验收整改（2026-10-23，第二轮）

针对独立验收报告 `tmp/m1-m3-acceptance.md` 的两个 P1 缺陷修复：

| 缺陷 | 根因 | 修复 |
| --- | --- | --- |
| 234 个 `(input_control, state is modified)` 参数被整条丢弃 | 参数种类按 `"(input_control)"` 全等匹配，带修饰写法不命中 | `readers/operators.py` 改为解析括号组首个词元（`_param_kind`），类型字段从括号组结束位置截取 |
| `get_guide_links` 的 `total` 恒等于本页条数、无 `offset` | 工具层直接 `len(results)` 且未暴露偏移 | `knowledge/query.py` 的 `guides_for_topic` 返回库内真实 `count` 并支持 `offset`；工具与 MCP schema 增加 `offset`、`has_more`、`next_offset` |

修复后真实索引：`params=10052`（原 9818），全库「签名参数名 ⊆ 参数表」不一致 0 处；
指南 `matching` 主题 `total=8, has_more=true`（原 `total=1`）。回归命令：
`HALCON_MCP_STRICT_SKIPS=1 pytest -q` → 325 passed；`bash scripts/check.sh` →
ALL CHECKS PASSED；`python scripts/e2e_real_halcon.py` → REAL_HALCON_E2E: PASS。
`scripts/e2e_real_halcon.py` 增加两项断言：签名参数必须都在参数表内、指南 `total`
必须大于单页条数且 `has_more=true`。

### 9.2 验收整改第二轮（2026-10-23）：P2/P3 健壮性

| 级别 | 缺陷 | 修复 |
| --- | --- | --- |
| P2 | 显式 `--halcon-root` 失败后被 `HALCONROOT` 静默顶替 | `discover()` 把显式根当作硬边界：给出显式根时不再追加环境变量/额外候选；CLI `index update` 因此返回 2 而不是悄悄建库 |
| P2 | 0 算子索引仍返回 rc=0 | `build_index()` 在 `operators == 0` 时抛 `BuildError` 并删除临时库；CLI 返回 1 |
| P2 | 坏库使 `index verify` / `serve` 打堆栈 | `connect_readonly()` 打开后先探测一次 `PRAGMA schema_version`，把 `sqlite3.DatabaseError` 转成 `KnowledgeError`；`counts()` 走统一 `_rows()`；`_verify_index` 捕获 `sqlite3.Error` 给结构化原因 |
| P2 | `get_operator` 无输出上限（最长 320 KB） | `description` 截断到 4000 字符，附 `description_truncated`/`description_total_chars`/`truncated` 与 `help_path` 指引 |
| P3 | `index update` 遇占用残留 `.build*` 临时库 | 替换失败与建库中途异常都先关闭连接再删除临时库，统一抛 `BuildError`，旧库保持原样 |
| P3 | `search_examples` 同时给 query+operator 时忽略 query | 新增 `examples_matching()`：FTS 命中与算子过滤在同一 SQL 内叠加；结果带 `filters` |
| P3 | HTML 指南忽略 `section_or_page` | `read_html_section(section=...)` 支持 1 起始序号或标题子串，返回 `section`/`section_count`/`section_titles`；找不到时 `read_failed` 并列出可用章节 |
| P3 | 行号方案与 `acceptance.md` 字面不符 | 每行增加 `physical_line`（原始 XML 物理行号，`physical_line_scheme=xml_file_line`），并同步修订 `acceptance.md` 第 5 条 |

验证：`HALCON_MCP_STRICT_SKIPS=1 pytest -q` → 344 passed；`bash scripts/check.sh` →
ALL CHECKS PASSED；`python scripts/e2e_real_halcon.py` → REAL_HALCON_E2E: PASS
（新增断言：最大算子响应 < 50 KB 且被标注截断、HTML 指南按章节读取、query+operator
组合过滤生效）。**版权口径（验收 P2-5）仍为待决策项，本轮不改实现。**
