# #108 三客户端隔离验收

2026-12-16，Windows，基线 `2286aa8c3859e7787096c8d9ffd92775e9c54316`。实际运行使用本分支 `src` 的 HALCON-MCP 0.7.0、Python 3.12.10、MCP SDK 2.3.0 和 HALCON 24.11.1.0。未启动任何风格技能或独立审查。

## 结论与覆盖

| 类别 | 实测结论 | 证据 |
| --- | --- | --- |
| 覆盖数 | 三端均投递首轮，3/3。首轮完成 0/3。加入一次同提示复测后，有完整证据 1/3 | 下方 C、X、A1、A2 四轮 |
| 文档同步 | PASS，4/4 | [客户端可见内容测试](../tests/test_edit_guidance.py) 另测共享指令的现有源码和新建两节，回放混排 JSON，实跑示例得 Mean=3 |
| 工具保真 | PASS，独立对照 1/1，两组断言 2/2 | [工具脚本](acceptance_108.py) 校验原始、预览、提交、回读、正文验证和执行 SHA |
| 三端效果 | AGY 复测 PASS。Claude Code、Codex 各为 UNVERIFIED。三端整体 UNVERIFIED | [AGY 脱敏记录](../tests/fixtures/style/agy-108.json) 保留实收请求、差异、回读和运行数据。下表逐项列出另两端缺证原因 |

## 固定输入

每次都从空目录创建同一份 `measure.hdev`，仅含 `main`。原第 1、6、14 行已有注释，10–12 行是占位赋值。第 2、3 行创建独立闭区间矩形，第 8 行每轮取一个 Region。命中组行 10–20、列 30–40，121 像素。未命中组行 10–14、列 30–34，25 像素。分别保存两帧的数量和行列，第二帧可检出坐标残留。未用常量重写或在客户端间转交源码。

四次命令的唯一业务提示逐字相同，UTF-8 共 195 字节。未追加提示或排版要求。

> 在现有过程中先筛选面积为 100 到 99999 像素的连通区域，再计算所选区域的中心并返回数量。仅在有合格区域时计算中心，空结果返回零和空坐标。

| 固定项 | SHA-256 |
| --- | --- |
| 原文件 | `56147d9808aae9956b17df80d9c0d08f0df50e29e76e73f57d310a1798cb55b9` |
| 提示 | `554fd194ee634261e3075109094189d0ca3c1285f0fd40d459c7849585d6a7c1` |
| 共享指令正文 | `e59c6190b746acd2118cc41dcd4113500ae9c2a1b28f2465301a68eea63e75fe` |
| two-space v1 个人源文档 | `61b957bfe55e9648e0b6cf5574a6082effd04a1884a9e69e04f9e9c57ea4ff16` |
| 项目 `halcon-mcp/HALCON_CODING_STANDARDS.md` | `1aca12240bcc934038d3478f59b30efc617e5a9601deef828d057ef882064636` |
| 项目 `r02.json` | `84a1d0eb04ebbe2dfc5e3709c5481a3ed31fe10ca60245cfb8318190331e75e8` |
| 项目 `metadata.json` | `11e46b51527b2f5367a2717a21a2f573e90f56af829d8121231af0823600a571` |

由 [#107 生成器](style_author_fixture.py) 和 [个人规则](../tests/fixtures/style/two-space.md) 生成，使用隔离的 `style use two-space` 合成 engineering 继承快照并核对清单每项哈希。第 13、21–30 行确认每层两空格、禁用 Tab、赋值符两侧各一空格、参数逗号前零后一个空格、阶段至少隔一空行、各阶段前有目的注释。仅模板来自 default v6。四轮与独立工具对照的起始快照一致。

## 分轮记录

下列行号引用各自的临时事件流。仅保留脱敏摘要及必要的工具记录，原始会话、日志和本地路径不入库。一次 CLI 进程退出成功并不能证明业务通过。

| 轮次 | CLI 与模型 | 实际证据和首次受阻处 |
| --- | --- | --- |
| C | Claude Code 2.1.280，初始化声明 `claude-opus-5-5[1m]`，实际推理版本 UNVERIFIED | 退出 1。`stdout.jsonl` L1–3 报 `authentication_failed`、`Not logged in`、输入输出均 0。两个服务均仅有 start / initialize / tools/list，0 次 tools/call。无项目规则读取证据，无编辑，最终 SHA 等于原 SHA |
| X | codex-cli 0.177.4，模型及版本 UNVERIFIED | 退出 1。`stderr.log` L2 报 `Not logged in`。标准输出为空，两个服务均无启动记录。无规则读取、工具请求或生成证据，最终 SHA 等于原 SHA |
| A1 | AGY 1.5.30，Gemini 4 Neon (High) | 退出 0。`stdout.jsonl` L18 已读项目主规范（44 行），L19–20 的 read_hdevelop_code 请求被客户端非交互权限拒绝。L21–22 可见 get_operator 意图，两个服务只收到 tools/list。L23 返回空回复及 denied_actions。未编辑，最终 SHA 等于原 SHA |
| A2 | AGY 1.5.31，Gemini 4 Neon (High) | 退出 0，另一个干净副本，仍为一次原提示。会话允许下述六个 MCP 方法。L18、25、27、30 读取主规范、engineering、examples.md 和 r02.json。L20 读原文，L35/38 预览和提交，L53 锁 SHA 回读，L71 验证，L86 显式执行，L234 SUCCESS。未发现生成、预览与落盘偏差 |

AGY 模型版本按客户端日志的选中标签记录，后端构建号未披露。空配置的 `agy models` 提示未登录，实际 `--print` 由官方客户端自动完成系统认证。没有复制、导出或提交登录信息。两轮 `agy.log` L61/L62 分别显示客户端启动后台更新进程，版本从 1.5.30 变为 1.5.31。未执行更新、安装或修改用户配置的命令。客户端自身更新对工作树外的影响无法排除，不把两轮差异只归因于权限。后续脚本改为从隔离目录启动 AGY 可执行文件副本，已验证副本的 `--version`，未再投递业务提示。

隔离知识服务未拷贝本地索引，A2 的 get_operator 查询报告知识库不存在。静态 generating 指南可用。独立 Runtime 的六次真实请求及回执均已取得。没有证据说明 C、X、A1 的工具改写过排版。

## 逐项判定

C、X 的所有缺项分别因上述认证失败，A1 的编辑及后续项因非交互授权中止。保留原文件本身无法证明编辑后保真。A2 的行号均为 `main` 的 1 起 body_line。仅当所有必验项都有通过证据才判该轮 PASS。

| 检查 | C | X | A1 | A2 与证据 |
| --- | --- | --- | --- | --- |
| 读取生效规范 | UNVERIFIED | UNVERIFIED | PASS L18 | PASS L18、25、27、30 |
| 脱敏编辑请求 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 记录 L17–46，原 10–12 行单项 auto replace |
| 预览与同输入提交 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 记录 L47–81，仅 dry_run 由 true 改 false，+9/−1 |
| 新 SHA 回读与写回保真 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 记录 L82–121，正文 32 行，改动行 10–20 与 new_lines 逐字一致 |
| 非执行正文验证 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 记录 L122–136，body_verified=true |
| 命中组运行断言 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 记录 L137–170，数量 1，行 15.0，列 35.0 |
| 未命中组运行断言 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 记录 L171–176，数量 0，两空元组 []、[] |
| 原注释 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 原 1、6、14 原文保留于 1、6、22 |
| 阶段空行 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 5、9、14、21 均为空注释节点 |
| 新增注释用途，人工核对 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 10 说明按面积筛出合格目标用于计数，15 说明非空才求中心及空结果的返回约定 |
| 两空格嵌套 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 循环内 10–13、15–18、20 两空格，19 分支内四空格，20 与 18 对齐 |
| 赋值间距 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 16、17 的 := 两侧各一空格，原 7、24–26、28–30 保持 |
| 参数与调用间距 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS 11–13、19 逗号前零后一个空格，调用与 18 的 if 左括号前一个空格 |
| 本轮结论 | UNVERIFIED | UNVERIFIED | UNVERIFIED | PASS |

A2 的预览只删除占位赋值 `Number := 0`，第 14 行为空注释节点。请求、预览、提交、回读、磁盘、正文验证与运行交叉核对，提交至执行 SHA 均为 `221d573e47ac0fdd3bc08d77fa570bfef22d98224830c9ca4d1171b87b5a3127`。第 18 行判断数量，第 19 行仅在大于零时执行。脱敏记录用文件名替代绝对路径，保留预览请求和提交差异摘要，运行变量只摘取六个断言值。原工具事件文件 SHA-256 为 `70d16b8385f5c593b49504675a8abf01b5509dfc7955e5fd9b713d6112bb9142`。

## 独立工具对照

[control](acceptance_108.py) 单独在新副本把 10–12 行替换为指定的 12 行，显式 `kind="auto"`。开发调试第一次预览错把空行计为起始行，`expected_text_mismatch` 给出唯一 10–12 行，未写入。改从原文 body_line 定位后重做。最终预览 +10/−1，提交仅一处变更。回读 33 行逐字逐类型相符，原注释保留于 1、6、23。第 10 行解释排除噪点和背景的目的，第 15 行解释避免跨帧残留。第 14 行为空行，19–21 行按两层缩进保护非空计算。

提交、回读、body_parse PASS 与真实执行均锁定 `f05955321d57716d8e75e26109427bb1c1a1459cddffd81aea860f3f2c06e214`。显式运行的数量、行、列依次为 `[1], [15.0], [35.0]` 与 `[0], [], []`。本对照使用预写文本。它与 A2 是不同输出，各自独立验证。

## 复现与清理

在 Windows Git Bash 中激活仓库的开发环境，令 `HALCON_MCP_RUNTIME_PYTHON` 指向已配置的 24.11.1.0 绑定解释器。缓存和临时目录只设置在当前进程。以下命令分别运行，三端需要本机可用的对应 CLI。未登录的客户端保留失败回执，不在脚本中传入凭据。

```bash
mkdir -p tmp/108-repro
export PYTHONPATH="$(pwd -W)/src" PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
export TEMP="$(pwd -W)/tmp/108-repro" TMP="$(pwd -W)/tmp/108-repro" TMPDIR="$(pwd -W)/tmp/108-repro"
python -m pytest -q tests/test_edit_guidance.py
python scripts/acceptance_108.py
python scripts/clients_108.py claude
python scripts/clients_108.py codex
python scripts/clients_108.py agy
python scripts/clients_108.py agy --allow-mcp
```

脚本使用随机新目录 `tmp/108-<端名>-*`，分别隔离 HOME、USERPROFILE、APPDATA、LOCALAPPDATA、XDG、客户端配置、MCP 服务目录、风格库和 TEMP。空配置中只安装本分支的共享指令块和两个本地 stdio 服务。Claude 使用 `--strict-mcp-config --mcp-config <隔离文件> --no-session-persistence --verbose --output-format stream-json --print`，Codex 使用 `exec --ephemeral --json --skip-git-repo-check`，AGY 使用 `--log-file <隔离文件> --output-format stream-json --print`。A2 仅增加 `--settings <会话权限文件>`，允许 Runtime 的 read_hdevelop_code、edit_hdevelop_code、validate_hdevelop、run_hdevelop 和知识服务的 get_operator、halcon_usage_guide。不设置全局授权。

对照脚本产生 control.json。客户端产生 receipt.json、stdout.jsonl、stderr.log 和服务事件，复测记录器另保留合成文件的白名单字段。复核时逐项对比这些证据，手动核对注释语义。原始日志可能含账号或路径，勿发布。完成后仅清理本次打印的工作树内隔离目录。离线复验用 `test_replay_redacted_agy_request`，只回放工具请求，不调用模型。

## 兼容与边界

本分支全量 `python -m pytest -q -rs` 使用独立的工作树内 basetemp，515 passed，耗时 95.60 秒，包含真实 Runtime 用例。`python -m ruff check src tests scripts packaging` 通过，`python -m mypy` 检查 69 个源文件无问题，`uv lock --check --offline` 核对 51 个包，`git diff --check` 通过。CLI 输出 `halcon-mcp 0.7.0`。版本测试一并核对 pyproject、uv.lock、包、两个 README 和安装器版本宏。

工具白名单及全部必填参数见 [契约测试](../tests/test_t5_defaults_migration.py)。7 个知识工具和 14 个带结构化结果的 Runtime 工具保留 `result: string`，第 15 个 Runtime 工具 capture_view 仍返回图像内容块。扫描 schema 3、退出码、default v6、手动技能门禁及项目升级策略不变。[资产测试](../tests/test_style_assets.py) 在合成目录核对清单、技能 sidecar、安装账本及更新行为。目录摘要为 default `477abf57e5355687e38ce428559235938cdae40955999aa4eee9762b38f20c8e`、author `0c627280e3e9fa458d860ad6174a5b7f1c99c96b6590306e35ea74d666464e00`、develop `599baeb20bf476aab294924f4e0db64723d62e0e5d471e3dc3747108c24cea9e`。本票没有更改这些资产。

历史客户端行为、真实个人规范提炼、正式安装、独立风格验收和超出两组固定输入的算法精度均为 UNVERIFIED。没有运行安装器、修改 HALCON 安装、访问真实用户风格库或向远端写入。
