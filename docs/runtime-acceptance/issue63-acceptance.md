# Issue #63：多 Procedure 工程 Agent 全链路开发验收

- 日期：2026-11-25。
- 基线：本地 `main` / `4f1bae7ffb3b5bc98bed81fc65503d55215e467a`，包含 #59–#62。
- 工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/issue63-dev-20261125`。
- 环境：Windows 11、开发与 Runtime Python 3.12.10、MCP 2.3.0、真实 **HALCON 24.11.1.0**。
- 证据根：`D:/Halcon MCP/tmp/i63-dev-20261125/evidence/`；完整报告：同级 `../developer-report.md`。
- 本报告对应源码开发验收；正式产品打包、签名、发布和目标机安装另行验收。

## 1. 结论与范围

**功能验收 PASS；AC7 的“整个过程口令绝不落盘”纪律门禁 FAIL，已纠正且最终凭据扫描 PASS。**
早轮临时客户端曾将一次随机生成的错误密码参数写入本票轨迹；发现后立即原地脱敏，并统一登记所有密码参数再脱敏。
该值为负例随机输入，正确测试密码由进程内生成；最终正负验收在密码仍在内存时扫描本票文件，均无命中。
历史过程偏差如实保留；最终证据安全状态与历史纪律结论分别报告。业务图像算法精度为 **UNVERIFIED**。

| AC | 结论 | 直接证据 |
| --- | --- | --- |
| AC1 WeiHuaAOI/AlgVar | PASS | `results.json` → `AC1-WeiHuaAOI`：真实六条错误、精确来源 SHA、修复及输出断言、兄弟过程字节保真 |
| AC2 无密码库与保护三格式 | PASS | `AC2-unprotected-crud`、`AC2-protected-hdev/hdvp/hdpl`；`supplement-results.json` 补删除后最终 body/driver；官方复保、原密码重开、独立 hrun |
| AC3 全部指定失败路径 | PASS（分层） | `failure-results.json`、`cache-probe.json`；复保故障注入与真实断言失败分列 |
| AC4 自有源码 stdio / 层级 | PASS | `*.session.json`、`*.stdout.json`、`*.trace.json`、`regression-results.json` |
| AC5 描述 / 指南 / 受管区块 | PASS | Runtime instructions、tool descriptions、Knowledge generating、README、`GUIDANCE_TEXT`；隔离 pytest |
| AC6 回归 / 安装版只读差异 | PASS（限定所列断言） | `regression-results.json`、`knowledge-seven.txt`、`installed-readonly-diff.json` |
| AC7 SHA / 官方证据 / 脱敏 | 最终证据 PASS；历史过程纪律 FAIL | `credential-audit-positive/negative.json`、`cleanup.json`、`evidence-manifest.json`；过程偏差见上文 |
| AC8 报告 / 支持矩阵 | PASS | 本报告、`issue63-support-matrix.md`、外部完整开发报告 |

## 2. 本轮最小修改

- `guidance.py::GUIDANCE_TEXT`：补齐 `.hdpl` Procedure CRUD、确切 SHA 的 body 验证、跨文件定位、保护转换及关闭顺序；沿用原有区块更新机制。
- Runtime Server instructions / read / convert 描述：说明 read → edit → validate → run、unprotect/reprotect/discard、保护粒度及关闭 stdio 的 Worker 回收。
- Knowledge `halcon_usage_guide(topic="generating")` 与 README：同步全链路和结构/加载/正文/执行/质量分层。
- `probe_frozen_runtime.py`：补齐 `convert_hdevelop_source` 工具名，探针预期与当前真实 15 工具相符。
- Runtime/Knowledge 工具参数签名、CLI、安装器注册实现均与基线保持一致；未改保护转换产品逻辑。

## 3. 真实 HALCON 证据

### 3.1 Main → WeiHuaAOI.hdpl → AlgVar

自建无客户内容夹具：AlgVar 第 3–8 行各含错误参数数量的 `tuple_sum` 调用。
真实 `validate_hdevelop(body)` 返回六条 invalid program line；`errors[]` 保留 HALCON 顺序，集合为 `{3,4,5,6,7,8}`，XML 行为 `{13,14,15,16,17,18}`，均 `resolved=true`。

- 故障库 SHA：`41ee272b121008e60132caf562e50b12ef530d27d62d8e3366a5cd9b617f1e59`。
- 修复库 SHA：`5f234dea357177388309f4595e18a782e5b53f254d23567529df80ce56c102d4`。
- `Untouched` 原始区段 SHA：`a74922c6343c4a3ad5cd7707a345b8879b44a29718b0aa34a390e74f0103ea11`，修改前后相同。
- 只更新 AlgVar 正文，最终 SHA body 验证通过，再显式运行 Main，得到 `Answer=[42]`、`Check=[1]`。

### 3.2 无密码库 / 受保护三格式

无密码库完成新增 Added、修改正文与完整参数接口、文档修改、真实调用 `Added(6,7,Answer)` 得到 42、删除及重读确认。
保护样本由官方 hdevelop 生成，密码使用进程内 `secrets` 随机值；库包含 Public→Private 和未授权兄弟过程。
三格式均通过独立候选解锁、read/edit、指定正文验证、官方 protect、原密码 unprotect 重开、元数据及未授权正文核对、独立 hrun 调用，以及 Windows 文件事务发布。

保护 `.hdev` 的直接加密执行回执为 `check_verified=false`：其 `main` 退出码 0 已取证，原密码重开后的独立执行为 `check_verified=true`。
`.hdvp/.hdpl` 的加密库和重开副本两次调用均断言为真。上述证据分别保存在 `execution` 与 `reopened_execution`，算法质量均 `UNVERIFIED`。

## 4. 失败、校验和兼容性

| 场景 | 观察结果 |
| --- | --- |
| 错误密码 | `wrong_password`；原件 SHA 保持 |
| 缺失依赖 / 同名目录库 | `dependency_missing` / `dependency_ambiguous`；候选与原件身份可追溯 |
| 错误代码 | HALCON 真实六条无效行；执行覆盖保持 UNVERIFIED |
| 旧缓存 | 真实 HDevEngine 持有旧外部 Procedure 后修改磁盘；旧代码报缺图，定位 `runtime_binding_unconfirmed`、`resolved=false`，语句隐藏 |
| 超时 / 取消 | 124 / cancelled；客户端取消通过 `get_experiment_status` 读取终态，`tree_stopped=true`，随后新 Worker 正常输出 42 |
| 并发编辑 | 使用旧 SHA 返回 `file_changed`；已提交的新版本 SHA 保持 |
| 复保断言失败 | 独立真实 hrun 断言失败返回 `validation_failed`；原件未变、候选回收 |
| 官方 protect 失败 | 在 protect 边界注入 `reprotect_failed`；解锁及候选验证仍用真实 HALCON；原件未变、候选回收 |
| 放弃编辑 | discard 删除登记候选，保留未登记用户哨兵 |

真实 stdio 分别启动当前工作树源码、显式开发解释器和 D 盘 Runtime Python；home、runs、work、TEMP、profile、缓存均在本票目录。
读取、结构检查、正文解析、执行和算法精度各自判定；无 HALCON 的创建预览只返回 `validation.status=UNVERIFIED`。
旧 `.hdev/.hdvp` 创建/参数调用、对象捕获释放及变量读取通过；变量读取沿用 `status/variables` 返回形状。
Knowledge 仍为七工具；真实官方索引包含 2387 算子、1002 示例、1599 指南、444 Procedure 定义；一条官方示例索引指向缺失文件，日志如实保留。
安装版仅做文件存在、SHA 和客户端命令白名单读取；缺少本轮新增的 validation/source_location/protection 等 Worker 模块，未启动安装版或 Setup。

## 5. 指导区块、门禁与清理

- 定向 pytest：**20 passed**。覆盖五组编码/换行、用户区块外字节、安装/卸载幂等、三客户端 CLI 隔离、标记冲突拒写、保护布局拒绝、无 HALCON 的静态 UNVERIFIED，以及冻结探针工具清单。
- `ruff check src`：**PASS**；`mypy src`：**PASS，61 source files**；基线到最终提交的 `git diff --check` 另保留命令回执。
- 最终自有 stdio：正向 33 次工具调用 / 35 条 stdout 消息，负向 16 / 17，旧格式回归 11 / 12；另有客户端取消通知及直接真实 HALCON 缓存探针。
- 三会话 stdout 全部为 JSON-RPC 2.0，非协议行 0；服务退出后三个服务 PID 均为 `dead`，回收证据见 `protocol-audit.json`。补证会话的原始协议和工具轨迹另存 `supplement.stdout.json` / `supplement.trace.json`。
- `cleanup.json` 主轮记录回收 2466 个临时文件，补证轮另按已回收根目录记录：测试脚本、`.hdev/.hdvp/.hdpl` 夹具、转换明文、Worker 快照、临时索引、profile 和缓存全部清零。验收结束只保留脱敏 JSON、日志与报告。
- `source-fingerprints.json` 保存交付源码 SHA；`evidence-manifest.json` 保存证据文件 SHA/大小；临时脚本及夹具 SHA 保存在清理清单。
- `supplement-results.json` 单独保存原始 code 4 六条无效行失败、已执行字节相等断言的成对 SHA、`get_experiment_status` 查询终态、三客户端前后非管理字节 SHA/隔离路径、删除后最终版本 body 与 driver、discard 候选不存在及哨兵保留；`credential-audit-supplement.json` 为该轮内存口令扫描。
- 未修改真实 `~/.codex`、`~/.claude` 或客户端配置；未运行共享/安装 Runtime MCP；未运行 Setup、未写 HALCON 官方参考目录、未 push 或操作 Issue。

## 6. 未验证项与后续

- 业务图像算法质量、跨机台安装/升级/卸载、实际安装版的新能力、正式产品包及签名发布保留 **UNVERIFIED**。
- 真实旧缓存试验只验证结构化保守归因；普通运行自动刷新旧缓存保留 **UNVERIFIED**。
- `reprotect_failed` 为明确标记的故障注入证据；真实官方随机故障、断电和文件系统事务能力缺失现场保留 **UNVERIFIED**。
- AC7 历史纪律偏差已纠正，仍需协调者据实处理验收结果；本报告保留该 FAIL。
- 独立只读代码复审通过；证据覆盖复审结果在完整开发报告中记录。
