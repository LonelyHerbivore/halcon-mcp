# HALCON Knowledge MCP

面向 HALCON 开发者的本地知识型 MCP 服务，帮助 AI 按需查阅 MVTec HALCON 24.11 的 HDevelop 算子、官方范例、官方技术指南。

> 公开仓库仅包含程序源码和构建工具；设计文档、测试套件、现场数据和本地 Agent 指导文件由维护者单独保存。

> **项目状态（2026-10-23）：M1–M6 已实现**——资源发现、算子签名解析、SQLite FTS5 索引、官方示例/指南读取、七个 MCP 工具的 stdio 服务、索引的版本化发布/并发读取/失败回滚/幂等更新，以及 **Setup.exe 安装、升级、卸载与安装后自动初始化**（无需预装 Python）。M6 完成了真实 HALCON 24.11.1 的七工具回归、许可证审计与发行清单（发行核对记录保存在维护者本地）；**清洁机实际安装/升级/卸载、数字签名、杀软行为与客户端 UI 接入仍为 UNVERIFIED**，不得视为已验证。
>
> **安全范围说明**：项目已按用户决策**永久移除** Windows 多用户 / SID / ACL 测试及其门禁。下述安全能力均标注 **UNVERIFIED**，不得视为已验证：多用户隔离、安装目录 ACL 保护、跨用户数据防护。程序自身保证的是：官方资源根边界、拒绝路径穿越与重解析点、只读官方源目录、请求限额、stdio stdout 纯协议。

## 快速开始（开发机 / 已有 Python 环境）

```bash
# 1) 发现本机 HALCON 24.11 并写入配置（安装根默认取项目目录，可用 --home 指定）
python -m halcon_mcp.cli.main --home <安装根> init

# 2) 建立索引（官方资料多时约 20–40 秒；重复执行是增量重建）
python -m halcon_mcp.cli.main --home <安装根> index update

# 3) 只读诊断（配置/资源/索引是否可用）
python -m halcon_mcp.cli.main --home <安装根> doctor

# 4) 查看索引发布状态（当前版本、版本清单、哈希一致性、残留临时文件）
python -m halcon_mcp.cli.main --home <安装根> index status

# 5) 以 stdio 启动 MCP 服务（stdout 只有协议消息，日志走 stderr）
python -m halcon_mcp.cli.main --home <安装根> serve
```

### 索引更新与并发查询

索引不是单个被覆盖的文件。`index update` 会：

1. 在 `data/.build-*` 建新库并 `PRAGMA integrity_check`；
2. 发布为 `data/versions/knowledge-<时间戳>-<sha8>.db`（只新增，不触碰旧文件）；
3. 原子切换 `data/current.json` 指针。

因此**正在查询的客户端不会被打断**（Windows 不允许替换被打开的文件，旧版本
继续被已有连接持有），新连接自动读新版本。指针切换失败会回滚，旧索引保持可用。
源文件没变时重复更新不产生新版本（幂等）。

其他命令：`index verify`（完整性/哈希校验）、`index cleanup`（删除旧版本与残渣；
被占用的只报告不强删）、`index update --keep N`（保留版本数，默认 2）。

本机验证命令：`bash scripts/check.sh`（依赖锁、ruff、mypy、pytest、
MCP SDK 冒烟、CLI）；真实 HALCON 端到端：`python scripts/e2e_real_halcon.py`；
知识查询效率对照：`python scripts/e2e_m13_knowledge_efficiency.py`。

### 一次核对多个算子（M13，仍是七个工具）

`get_operator` 增加两个**可选**参数，单名旧调用行为不变：

```python
get_operator(batch=["threshold", "connection", "area_center"], detail="compact")
```

- `batch` 最多 10 个名称，按请求顺序返回，来源与版本照常给出；
- `detail="compact"` 只返回 `signature/one_liner/version/source`，不返回最长 4000
  字符的 `description` 与整张参数表；
- 名称查不到时看 `kind`：`procedure` 表示它是官方 procedure 库成员（如
  `disp_message`），`unknown` 才需要换关键词检索；两者都**不会**给出算子签名。
  procedure 的 `call_form` 是平铺参数列表（含对象参数）；同名 definition 出现在
  多个库文件时会带 `ambiguous=true` 与 `candidates[]`，必须按候选选库文件。

### 生成可加载的 .hdev（M7）

HALCON 24.11 的 `.hdev` / `.hdvp` 是 **UTF-8 XML**，把纯文本代码改名成 `.hdev`
会被 `hrun.exe` 拒绝（`The file is not a valid XML file`）。CLI 提供生成与校验：

```bash
# 生成最小可加载脚本（含 main：注释 + dev_update_off/on）
python -m halcon_mcp.cli.main hdev new coins.hdev

# 生成 procedure 库骨架（.hdvp 只能被 import，不能直接当脚本执行）
# 文件名须与 procedure 名一致：HALCON 的外部调用名取文件主名（stem）
python -m halcon_mcp.cli.main hdev new lib.hdvp --procedure lib

# 同时生成验证 driver（lib_verify.hdev：import lib.hdvp 后真实调用 lib ()）
python -m halcon_mcp.cli.main hdev new lib.hdvp --procedure lib --verify-driver

# 在脚本里再带一个 procedure 骨架
python -m halcon_mcp.cli.main hdev new coins.hdev --procedure helper

# 校验已有文件：给出 XML 物理行 + body 展平行定位
python -m halcon_mcp.cli.main hdev check coins.hdev --require-main
```

生成后**必须先真实加载**再接算法：

```bash
hrun.exe -b -P "coins.hdev"                  # 退出码 0 = 严格加载通过
hrun.exe -b -P --dump=CoinCount "coins.hdev" # 需要变量值

# .hdvp 不能被直接运行（exit 127）；用 driver 验证：
hrun.exe -b -P "lib_verify.hdev"             # import 只登记文件、不解析 body，
                                             # 必须真实调用一次才能暴露库内错误
```

`hdev check` 只证明 XML 与节点结构没问题，**不证明**算子调用合法，更不证明算法
结果正确；没有 `hrun` 退出码 0 与变量输出，就应如实标注"未在 HALCON 运行过"。
真实 HALCON 覆盖：`python scripts/e2e_m7_hdev.py`（无 HALCON 时打印 SKIP，不伪造 PASS）。

### 真实执行 HDevelop 脚本（M9，可选 Runtime）

执行是**独立可选服务**，与上面的只读知识 MCP 进程/权限分离：知识 MCP 仍然只有
七个工具、不执行 `.hdev`。执行需要本机 HALCON 24.11 + 官方 Python 绑定
（`mvtec-halcon`），装在独立 Runtime 环境里：

```bash
# 1) 一次性准备（不入库；.venv-runtime/ 已在 .gitignore）
python -m venv .venv-runtime
.venv-runtime/Scripts/python.exe -m pip install --no-input "mvtec-halcon==24111.0.0"

# 2) CLI 直接跑（诊断走 stderr；--json 时 stdout 只有结果 JSON）
python -m halcon_mcp.cli.main runtime validate "halcon test/detect_coins.hdev"
python -m halcon_mcp.cli.main runtime run "halcon test/detect_coins.hdev" \
    --constant DynOffset=12 --output CoinCount --output Area --mode items --json
python -m halcon_mcp.cli.main runtime variables <run_id> --name Area --limit 4

# 3) M10：执行后在同一会话里检查对象与灰度统计（引用不跨进程，故用 --script）
python -m halcon_mcp.cli.main runtime inspect --script "halcon test/detect_coins.hdev" \
    --object SelectedRegions --metric count --metric area --detail items --limit 4 --json
python -m halcon_mcp.cli.main runtime inspect --script "halcon test/detect_coins.hdev" \
    --region SelectedRegions --image Image \
    --metric mean --metric stddev --metric variance --limit 3 --json

# 4) 启动 Runtime MCP（M10 起五工具：validate_hdevelop / run_hdevelop /
#    get_run_variables / inspect_runtime / release_runtime_objects）
python -m halcon_mcp.cli.main runtime serve \
    --allow-root "<脚本目录>" \
    --runtime-python "<Runtime Python 路径>"
```

Runtime 执行与检查要点：

- 返回 `run_id`、`exit_status`、HALCON 版本、脚本/输入 SHA-256、错误位置
  （`body_line` = body 节点序号、`physical_line` = 文件行）、耗时和变量数值摘要；
- Tuple 默认摘要，按 `limit`/`offset`/`mode=items` 取真实元素，永远带 `truncated`；
- 参数化**优先** Procedure 输入参数；老程序的内部 `:=` 常量只能在**隔离目录的
  临时 XML 副本**里改写，用户原始 `.hdev` / PNG 字节不变（执行后复核 SHA-256）；
- 超时（124）/取消（130）会强制结束**整棵 Worker 进程树**，下一次运行自动重启；
- **M10**：`run_hdevelop` 的 `capture_iconic` / `capture_control` 把原始对象留在
  Worker 里，`inspect_runtime` 按 `object_ref`（HTuple/Image/Region/XLD）或
  `region_ref`+`image_ref`（灰度统计）取属性；引用只在 Worker 进程内有效，
  重启/释放/逐出后返回 `object_expired` 并说明原因；
- 真实验证：`.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py --workdir tmp/m9`，
  M10：`.venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py --workdir tmp/m10`

### 读取与精确编辑原生 Procedure Library（#59）

Runtime 的 `read_hdevelop_code` 支持已保存 `.hdev/.hdvp/.hdpl`，返回文件 SHA、
Procedure 清单、Public/Private、有序四类参数和文本文档；位置使用 Procedure 内
1 起 `body_line`。CLI 可用 `hdev show library.hdpl --procedure helper --json`。
受保护源码返回 `password_required`、原件 SHA 和 `protection_scope`；特殊或未知内容标明 `incomplete_semantic_view`。

`edit_hdevelop_code(mode="edit", path=..., expected_sha256=..., edits=[...])` 保留
原有 `insert/replace/delete` 行编辑；`edits[]` 另支持以下 Procedure 操作：

- `create_procedure`：在已有原生 `.hdpl` 中新增唯一 `procedure`，提供纯代码 `code`。
- `update_procedure`：对唯一 `procedure` 指定 `code`（完整正文）、`parameters`
  （完整接口列表）、`visibility="public"|"private"` 或 `documentation`。
- `delete_procedure`：删除指定 `procedure`；可用 `expected_text` 断言完整旧正文。

接口参数沿用 `name/base_type/direction/dimension`；文档使用
`{"fields":[{"field":"abstract","language":"en_US","text":"说明"}],"parameters":[]}`，
参数文档项为 `{"name":"Value","fields":[...]}`。先 `dry_run=true` 审查代码 diff，
再提交同一 SHA 快照。所有未选中区段保留原始字节；目标语义有疑义时拒绝修改。

`.hdpl` 提交的可选加载检查仅加载引用库的 import 声明，回执明确
`body_verified=false`；库内正文仍须用独立 `.hdev` driver import 后实际调用验证。
运行继续经显式 `run_hdevelop` 请求。新文件创建的 `.hdev/.hdvp` 旧调用保持可用。

### 多 Procedure 工程的 Agent 工作流（#63）

按顺序完成以下闭环，并保留各阶段的源码 SHA 和结构化回执：

1. `read_hdevelop_code` 读取 `.hdev/.hdvp/.hdpl` 清单与目标过程；以 `source_file/procedure/body_line` 定位 `failure.errors[]`，逐条检查 `resolved`。
2. 无密码库直接 `edit_hdevelop_code`，先 dry-run 再提交同一 SHA；已有原生 `.hdpl` 支持新增、正文修改、删除、接口/可见性/文档修改。接口变更后同步调用方，再验证可达调用链。
3. 收到 `password_required` 时取得本次密码授权，以 `convert_hdevelop_source(action="unprotect")` 解锁候选；对候选执行 read/edit/validate。复保用 `action="reprotect"`，携带两份 SHA、授权过程和显式调用断言；放弃时用 `action="discard"` 回收明文。
4. `validate_hdevelop(validation_level="body", procedure=..., expected_sha256=...)` 验证最终版本的正文及依赖；再显式 `run_hdevelop`，检查输出与断言。库通过精确 import 的 `.hdev` driver 实际调用。
5. 结束时 discard 未提交候选、`release_runtime_objects` 释放捕获引用，然后关闭 MCP stdio 连接；服务退出负责 `RuntimeController.close()` 回收 Worker。

`structure`、声明 `load`、正文 `body`、实际执行和算法质量分别取证；查看 `coverage` 和真实变量。无 HALCON 的静态检查保留执行与算法质量 `UNVERIFIED`；算法精度使用独立 Golden 验收。受保护格式的粒度和限制见下文 #62；`unlock` 对应实际 API 的 `action="unprotect"`。

### 按确切文件与 Procedure 验证（#60）

`validate_hdevelop(path=..., procedure="Probe", validation_level="body", expected_sha256=...)`
支持 `.hdev/.hdvp/.hdpl`；旧 `path` 调用继续可用（`.hdev` 默认 `main`，库默认文件主名）。
CLI 对应 `runtime validate library.hdpl --procedure Probe --validation-level body --json`。
`expected_sha256` 可省略；提供时须与已保存目标快照一致。

- `structure` 使用共用源码模型检查结构；该层无需启动 HALCON Worker。
- `load` 对库只加载精确 import 声明，目标正文与真实目标加载保持 `UNVERIFIED`。
- 默认 `body` 生成带目标调用语句的 driver，由真实 HDevEngine 非执行加载解析目标及原生可达过程。
  `.hdev` 的指定本地过程通过程序文件绑定后加载，仍受整程序加载要求约束。
- 回执分别提供 `coverage.structure/target_load/dependencies/body_parse/execution/algorithm_accuracy`；
  `body_verified` 仅表示本次正文解析证据。执行与算法精度保持 `UNVERIFIED`，运行须显式请求 `run_hdevelop`。

每次 HALCON 验证使用独占新 Worker，结束即回收，既有运行 Worker 的对象引用保持原生命周期。派发前登记 Worker 身份，最终记录写失败仍保留保护；身份登记或退出状态未知时继续保守保留证据。CLI 清理若部分记录受保护而跳过，返回退出码 1 与 `error.kind=cleanup_partial`。
目标与可达显式 import 清单复制到保留相对布局的独立快照；绝对路径和环境变量 import 定点重定位到该快照。
快照按目标 Procedure 及静态可识别调用的可达过程收集，`dependency_inventory_scope` 披露为 `target_and_reachable_procedure_imports`；每个调用按所在过程和行序解析 import，原生 used names 再核对该调用的来源绑定。
目标或可达过程中的未知路径表达式、保护或未知行为语义仍可能使验证准备返回 `UNSUPPORTED`，这类情形保留未验证结论；无关兄弟过程会从候选快照裁剪。
回执包含原文件/候选文件 SHA、import 来源、原生 used names 和实际 HALCON/Python 环境；
依赖条目明确为快照候选；import 仅在所在过程的声明以下生效，后续声明可覆盖同名来源。`dependency_bindings` 保留调用位置及来源 SHA；同一调用仍有多个文件候选时返回 `dependency_ambiguous`，保留候选且停止通过判定。
仅支持可可靠解释的常量路径 import 与 UTF-8 源码；不可见目标、未知表达式、未知行为语义和保护限制返回结构化结果。
缺失或空 import 声明保留 `UNVERIFIED`，原生目标调用确实依赖该缺失来源时返回 `dependency_missing`。
库的 driver 使用同接口局部 wrapper，支持 iconic/control 输入输出与向量接口，加载过程始终保持零执行。
原件及依赖在准备后、验证后复核；变更返回 `stale_source`。此入口只验证已保存文件。

### 跨文件错误来源（#61）

`run_hdevelop` 与 `validate_hdevelop` 的 `failure.errors[]` 按 HALCON 原序逐条返回
`source_file/source_sha256/procedure/body_line/physical_line/statement/resolved/reason`；旧标量字段取首条错误。
定位复用静态 import 调用来源和只读文件版本核验，最多保留 16 条错误，每条语句最多 200 字符。
隔离验证或常量改写另给 `executed_source_file/executed_source_sha256/executed_physical_line/executed_statement`，分别描述原件与实际加载版本。

同名多来源、已加载的外部过程缓存、来源变更、未知语义或缺失行号返回 `resolved=false` 与具体 `reason`；来源候选按限额返回 `candidate_sources` 和截断说明。
受保护正文及 HALCON 的 `--protected--` 标记保留公开原始错误，语句、物理位置与推断算子保持隐藏；定位流程只读取已保存源码，额外算法执行次数为零。

### 授权编辑受保护源码（#62）

Agent 收到 `password_required` 后向用户询问本次密码。密码可能出现在对话、终端执行记录和本机进程列表；工具回执省略密码，产品不额外写入凭据文件。

Runtime `convert_hdevelop_source` 通过 HALCON 24.11 官方 `hdevelop.exe -unprotect:<密码> -convert` 生成普通独立副本，后续复用 `read_hdevelop_code`、`edit_hdevelop_code` 和 `validate_hdevelop`。工作目录选用户授权的 D 盘目录，原件 SHA 使用读取回执，`protection_scope` 明确列出原件全部受保护 Procedure。

1. `action="unprotect"` 提供 `path/expected_sha256/work_dir/protection_scope/password`，获取 `candidate_path/candidate_sha256`。
2. 在候选上读取、预览、精准编辑和指定 Procedure 验证。保存新的候选 SHA；Private 正文通过可达的 Public 入口验证。
3. 明确授权实际验证代码后调用 `action="reprotect"`，追加候选路径/SHA、授权正文 `procedures`、`verification_check`；库还须提供 `verification_code`，工具自动添加精确候选 import 后执行。`.hdev` 直接执行 main，检查其输出断言。官方复保、原密码独立重开、元数据/未授权正文核验及实际调用均成功，且明文清理完成后，才按原件 SHA 原子替换。
4. 放弃编辑时 `action="discard"` 显式清理候选，无需密码；复保失败也清理本次候选。失败回执区分密码、布局、转换、验证、并发变化、超时、取消与清理故障。

明文工作目录还保存同盘静态可解析依赖的相对布局，依赖版本变化会拒绝提交。明文及验证快照按具体文件登记回收，仅移除清空的目录，保留未登记的其他文件；外部候选按显式路径清理。清理与 fsync 结束后再次检查取消和截止时间。正式发布使用 Windows 本地文件事务，在同一事务内核对原件及受保护候选 SHA 并原子提交；文件系统缺少事务能力时返回 `capability_unavailable`，原件保持原样。

#58 实测支持整 `.hdev`、单 `.hdvp`、整库全保护同密码 `.hdpl`。部分/混合保护及多密码布局返回 `unsupported_protection_layout/capability_unavailable`。复保保留全部接口、文档、可见性和未授权正文；原保护文件的加密字节可因官方保存而变化。临时文件独立于 HDevelop GUI，没有凭据会话或常驻解锁进程。

CLI 提供同一流程：`hdev convert <path> --action unprotect --expected-sha256 <sha> --work-dir <D盘目录> --protection-scope <Procedure> --password-stdin --json`。`--protection-scope`、`--procedure` 可重复，`--password-stdin` 从 stdin 读取本次密码，官方转换子进程的命令行仍可见密码。实际调用成功与算法精度分别披露，算法精度需独立验收。

## v1 范围
- Windows x64，HALCON 24.11.x，HDevelop
- 本地 stdio MCP Server；官方知识本地优先，MVTec 官方在线来源补充
- 官方算子 + 官方 HDevelop 示例 + 官方技术指南
- SQLite FTS5，无 Embedding，不运行 HDevelop 代码
- Setup.exe 机器级安装；全部安装内容在用户选定的一个根目录中；索引只读、由管理员更新

## 安装流程（M5）
1. 运行 HALCON-MCP Setup.exe（管理员权限），选择安装根目录与 HALCON 24.11 安装根。
   知识 MCP 使用安装包内已冻结的 Python 运行时，目标机器无须预装 Python。
2. 安装器准备专用的 <安装根>\runtime\.venv：优先复用目标机器现有的 64 位
   Python 3.11/3.12 作为基础解释器；如未找到，会联网下载官方 CPython 3.12.10
   NuGet 发行包至 <安装根>\runtime\python。**不会向系统 Python 安装依赖。**
3. 根据 HALCON 的 version.txt 安装精确匹配的 mvtec-halcon 绑定，真实执行
   HDevelop 验证脚本。HALCON 本体及许可由目标机独立安装；MVTec 专有绑定
   从 PyPI 在目标机安装，Setup.exe 不随包分发。
4. 仅在 Runtime 验收通过时注册 halcon-runtime。失败时保留知识 MCP 接入，
   并在 <安装根>\runtime\bootstrap-result.json 和 agent-registration.txt
   报告原因。安装器按向导选中的 Codex / Claude Code / DeepSeek Harness（DSH）分别注册受管 MCP，并更新相应全局指导区块。
5. 安装器随后完成知识索引初始化，并生成 client-commands.txt。静默安装跳过
   自动注册和 Runtime 引导，可通过 CLI 手动执行。**新机器首次部署 Runtime
   需要网络；离线使用需准备兼容 Python 和匹配的 MVTec wheel。**

Runtime 引导手动重试示例（程序位置按实际安装根修改）：

```powershell
"D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime bootstrap --halcon-root "<HALCON 安装根>" --json
```

离线安装可追加 --python、--wheel-dir 和 --no-download 参数。Runtime 成功后的解释器统一位于
<安装根>\runtime\.venv\Scripts\python.exe。

### 升级与卸载的数据处理
- 升级保留 config、data、users、logs 及 runtime 环境；Runtime 引导会核对
  已安装绑定版本，健康时复用，版本发生变化时自动升级匹配绑定。
- 卸载时先检查本安装根下的 `halcon-mcp.exe` 与 Runtime Python 进程；运行中要求关闭、重查或经确认后仅终止匹配的进程。默认清理已登记且归属可核验的 Codex / Claude Code / DSH MCP 接入和指导区块；DSH 官方 MCP Client、其它用户插件及异项目同名配置保留。静默卸载如仍有活跃进程则中止，配置清理仍进行。卸载回执默认保留在 <安装根>\logs\uninstall-registration.txt；删除程序时清理安装期生成的 runtime 目录。知识库和日志按卸载向导选项决定是否保留。
### 接入命令示例

假设安装于 D:\Tools\HALCON-MCP，并且 Runtime 验收通过：

```powershell
codex mcp add halcon -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" serve
codex mcp add halcon-runtime --env "HALCON_MCP_RUNTIME_PYTHON=D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe" -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime serve
```

Claude Code 同样使用安装根内的 Runtime Python；安装器会生成实际注册命令，
WebCodex 的 MCP 注册需要通过其界面单独配置。知识服务可独立使用。

受管理的全局指导由 `src/halcon_mcp/guidance.py::GUIDANCE_TEXT` 统一生成，安装器与 CLI 共用 `update_guidance`；更新仅替换 `<!-- halcon-mcp:begin -->` 至 `<!-- halcon-mcp:end -->`，其余用户文字及编码/换行保留。升级已有安装时，可在用户授权后运行 `halcon-mcp guidance install --client codex|claude|dsh` 刷新指导。验证更新逻辑时，须将 `USERPROFILE`、`CODEX_HOME`、`CLAUDE_CONFIG_DIR`、`DSH_HOME` 全部指向测试目录；`--home` 只指定产品安装根，指导路径由客户端环境变量单独解析。

升级时安装器先核对同名 MCP 的可执行文件路径与参数：属于当前安装根的条目会自动迁移到 <安装根>\runtime\.venv\Scripts\python.exe；其他项目拥有的同名条目保留并报告冲突。注册归属信息保存在 <安装根>\config\installer-agent-owners.json；仅归属记录可验证的条目会在卸载时自动清理。默认安装到 Program Files 时使用已核对的管理员账户写入安装根；若提权账户与启动安装的用户不同，会跳过自动注册并报告。
### DeepSeek Harness（DSH）官方 MCP Client 接入

DSH 使用官方 `@deepseek-ai/dsh-mcp-client`，与 FastCtx 一样通过 stdio MCP 接入。安装器提供 `web`、`desktop`、`headless`、`dsh-tui` 四个 Profile 的独立复选框；每个所选且已初始化的 Profile 分别生成专属受管 Bundle，并使用 `dsh plugin --profile <Profile> add <Bundle>` 注册 `halcon` 与 `halcon-runtime`。只有一个 Profile 时自动勾选，有多个时需要明确选择。**无需安装 `dsh-mcp-manager`**。全局 `~/.dsh/AGENTS.md` 只更新一次，并在卸载最后一个受管 Profile 后清理 HALCON 标记区块。

下面以 Web 为例手动重试；将 `web` 改为 `headless` 或 `dsh-tui` 即可安装到相应已初始化的 Profile。Desktop 必须由桌面端内置的 `dsh.cmd` 管理，需先启动一次桌面应用初始化 Profile，再完全退出后安装；Desktop 配置不支持通过普通 CLI `--dump-config` 验证。运行时使用实际 DSH Home 和已验证的 Runtime Python：

```powershell
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle dsh-sync --dsh-profile web --runtime-python "D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe" --json
dsh --profile web --dump-config
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle dsh-remove --json
```

**验收状态**：Web 隔离 DSH Host 已实际调用 `get_operator`、`validate_hdevelop`、`run_hdevelop`。四种 Profile 的独立归属与卸载可通过合成测试验证；Desktop、headless、dsh-tui 的真实 Host 工具调用及新机台 Setup.exe 生命周期仍需单独验收。详细接入规格和实测记录保存在维护者本地。

### 从源码构建安装包（开发机）
```bash
# 需要 Inno Setup 6；编译器路径可用 HALCON_MCP_ISCC 覆盖
uv sync --locked --extra dev --extra packaging
bash packaging/build_installer.sh          # 冻结 → 审计 → 编译 → 输出 SHA-256
bash packaging/build_installer.sh --frozen-only   # 只冻结，不编译安装包
```
构建脚本**不运行** Setup.exe、不安装软件、不改系统设置。

### 发行核对
```bash
# 运行时依赖许可证审计（拒绝强著佐权与未知许可证）
python -m halcon_mcp.packaging licenses

# 生成发行清单：冻结产物逐文件 SHA-256 + 安装包 SHA-256 + 签名状态
python -m halcon_mcp.packaging manifest \
  --frozen build/pyinstaller/dist/halcon-mcp \
  --installer dist/HALCON-MCP-0.1.0-Setup.exe \
  --out dist/release-manifest.json
```
发布前还需完成目标机安装、升级、卸载和客户端接入验证。

## 开发与资料
- 项目源码和构建脚本在本仓库；完整测试套件、内部文档和开发 Agent 指导仅在维护者本地提供。
- 构建 Windows 安装包需要 Inno Setup 6；通过 `HALCON_MCP_ISCC` 指定编译器位置。
- 原始 HALCON 文档、示例等属于 MVTec 官方资源，不预装或重新分发。
