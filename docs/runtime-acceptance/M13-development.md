# M13 开发报告：知识查询精简与来源核验

- 报告日期：2026-10-27（本机 UTC+08:00，`2026-10-27T19:02:50+08:00`）
- 分支：`LonelyHerbivore/local-loop-m13`（基线 `implement/local-loop-m12` = `154cc39`）
- HALCON：24.11.1.0（`F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady`，只读使用）
- 范围：仅 Knowledge MCP 的查询接口与索引；未触碰 Runtime 执行、Setup、ACL、客户端配置

> 本报告中的 PASS 只证明**被点名的度量与断言**通过。没有真实客户端会话的地方一律
> 标 UNVERIFIED，不把函数级测量当成 Agent 端到端结论。

## 项目最终状态（2026-10-28）

项目负责人正式宣布 **M13：PASS**。本节记录项目级状态决策；报告正文保留真实
Agent token/费用测量的 `UNVERIFIED` 边界，作为后续 M14 风险与补充验证项。

## 1. 问题基线（来自既有复盘，不是本轮编造）

`D:\Halcon MCP\halcon test\ClaudeCode第一次会话分析\会话统计.json` 记录第一轮受控任务：

| 指标 | 基线值 |
| --- | --- |
| 工具调用总数 | 57 |
| `get_operator` 调用次数 | 32 |
| 其中有效 / unavailable | 28 / 4 |
| 终态 | `error_max_turns`（num_turns=23，cost=$1.758613） |

32 个名称按调用顺序提取自 `第一轮_原始完整会话.jsonl`，本轮脚本原样复用
（`scripts/e2e_m13_knowledge_efficiency.py::HISTORY_NAMES`）。4 个 unavailable 名称经
本轮真实索引复核为：`estimate_background_illumination`、`dev_resize_window_fit_image`、
`disp_message`、`dev_update_off`。

## 2. 设计（最小改动，七工具不变）

冻结条款（`docs/decisions.md` M7/M9）与三条回归测试都要求知识 MCP **恰好七个工具**，
因此批量能力落在既有 `get_operator` 上，而不是新增第八个工具：

1. `detail="full"|"compact"`：compact 去掉 `description`（单条可达 4000 字符）与
   `params[]`，保留 `name/kind/status/signature/one_liner/version/source`。
   `source` 即官方帮助页绝对路径，来源追溯不受影响。
2. `batch=[...]`：单次最多 **10** 个名称，按请求顺序返回并保留重复项；超出上限
   返回 `invalid_argument` 并说明上限；空名称进 `invalid_entries[]`。
3. 未收录名称不再只有一句「不存在」：索引新增 `procedures` 表（`<root>/procedures`
   下 `.hdvp`/`.hdpl` 的 `<procedure>` 与 `<interface><par>`），未命中且确属官方
   procedure 时返回 `kind="procedure"` + `call_form`；否则 `kind="unknown"` +
   `next_steps[]`。**两条路径都不产出算子签名**。
4. `halcon_usage_guide(topic="workflow")` 改为「先批量核对必要算子 → 落地可加载初稿
   → 再补细节」，并明确 procedure/unknown 的处理差异。
5. 单名旧调用（不给 `batch`、不给 `detail`）的输出字段逐字不变；工具清单仍为七个，
   `docs/decisions.md` 的冻结结论未改。

### 架构影响

| 层 | 改动 |
| --- | --- |
| `discovery` | `ResourceLayout` 增加 `procedures_dir`（缺失不影响发现） |
| `readers/procedures.py`（新） | 解析 `.hdvp`/`.hdpl` 的 procedure 名、参数表与开头注释 |
| `knowledge/schema.py` | 新增 `procedures` 表与索引 |
| `knowledge/build.py` | `_index_procedures`；`BuildStats.procedures`；内容指纹加入 procedures |
| `knowledge/query.py` | `procedure()`；`counts()` 增加 procedures |
| `server/tools.py` | `get_operator` 的 batch/detail；未收录归因；workflow 指南 |
| `server/mcp_server.py` | 同一工具的 schema 暴露 `batch`/`detail` |

## 3. 测量口径（可复现）

- **度量单位**：MCP 响应序列化后的**字符数**与 **UTF-8 字节数**，以及 `tools/call`
  次数。字符/字节由脚本对同一 payload 现算，不采信估算。
- **任务固定**：复盘会话的 32 个真实名称，顺序不变。
- **对照形态**：基线 = 32 次单名 `get_operator`（full）；新 = 4 次
  `get_operator(batch=8, detail=compact)`（10 上限下 32 个名称的最少批次数）。
- **协议级复核**：同一比较在真实 stdio MCP 子进程（`halcon-mcp serve`）里用
  `tools/call` 复算一次，统计客户端真正拿到的 `content[].text` 字符数。
- **目标**：调用次数下降，且字符数降到基线的 50% 以下（脚本内断言）。
- **不测**：真实客户端 token、费用、模型侧上下文压缩——本环境没有授权会话。

## 4. 结果（2026-10-27，HALCON 24.11.1.0）

`python scripts/e2e_m13_knowledge_efficiency.py --json docs/...`（证据见
`M13-e2e-evidence.json`）：

| 项 | 基线 | M13 | 变化 |
| --- | --- | --- | --- |
| `tools/call` 次数 | 32 | 4 | **-87.5%** |
| 响应字符（函数级） | 109 460 | 15 713 | **-85.64%** |
| 响应字节（函数级） | 110 390 | 16 317 | -85.22% |
| 响应字符（真实 stdio） | 109 460 | 15 713 | **-85.64%** |
| 服务端耗时（同一进程） | 6.3 ms | 3.1 ms | 约 -51% |

单条全量响应在 515–8 000 字符之间（`select_shape` 最长 7 450 字符量级已计入），
差异全部来自被 compact 省略的正文与参数表。

逐项判定（脚本输出原文）：

| 项 | 结果 | 说明 |
| --- | --- | --- |
| E13-0 资源发现 | PASS | HALCON 24.11.1.0，`procedures/` 已定位 |
| E13-1 索引构建 | PASS | operators=2387 examples=1002 guides=1599 procedures=444（去重后库内 432） |
| E13-2 计数与算子语义分离 | PASS | operators=2387 / procedures=432 |
| T13-4 同任务前后对照 | PASS | 32→4 次调用，字符 -85.64% |
| T13-1 批量签名与单查一致 | PASS | 32 个名称逐一比对 signature/version/source，差异 0 |
| T13-2 未收录名称归因 | PASS | 4 个未收录与基线完全一致，均无 `signature` |
| T13-2b procedure/unknown 区分 | PASS | `disp_message`、`dev_update_off` → `kind="procedure"` |
| T13-4b 真实 stdio 往返 | PASS | tools/call 32→4，content 字符 109460→15713 |
| T13-1b 协议 schema 向后兼容 | PASS | `get_operator` schema = `["batch","detail","name"]`，仍是七个工具之一 |
| T13-5 固定任务查询面 | PASS | 28 个算子页 + 4 个非算子名，与基线一致 |
| T13-3 read_example 边界 | PASS | 真实示例 3 行全部带 `physical_line`，`source_format=hdevelop_xml` |
| E13-3 来源核验 | PASS | 28/28 帮助页存在；签名 token 0 不符；procedure 参数 0 不符 |
| E13-4 真实 Agent token/费用对照 | **UNVERIFIED** | 无授权客户端会话，不虚构数据 |

### 4.1 索引规模与成本

- 首次全量：44.4 s（含 2387 个算子页、1002 个示例、1599 条指南、63 个 procedure 文件）。
- 幂等复跑：6.1–7.9 s（reused=3388，parsed=1），内容指纹未变时不产生新版本。
- 索引文件 22 999 040 字节，与 M12 基线（22 749 184 字节 + procedures 表）同一量级。
- 构建期 `failed=1`：为官方示例目录中一个既有的不可解析条目，与 M12 基线一致，
  本阶段未处理（范围外）。

## 5. 真实 HALCON 链路核验（知识 → 生成 → 执行）

1. `get_operator(batch=[10 个名称], detail="compact")` 取得真实签名，例如
   `area_center(Regions : : : Area, Row, Column)`、`count_obj(Objects : : : Number)`。
2. 用 `halcon_mcp.writers.hdevelop.render_program` 生成
   `tmp/m13-e2e/hdev/m13_knowledge_to_hdev.hdev`（语句参数名与顺序直接取自上述签名）。
3. `halcon-mcp hdev check --require-main`：结构检查 PASS（body_lines=14）。
4. `hrun.exe -b -P` 真实加载：**退出码 0**（HALCON 24.11.1.0）。
5. `hrun.exe -b -P --dump=CoinCount`：真实执行，输出 `CoinCount: 57`。

`CoinCount=57` 只是这次阈值（128–255 全局阈值）下的真实返回，**不构成算法正确性结论**，
也与目标 16 枚无关；本条只证明「批量查询得到的签名足以支撑可加载、可执行的原生脚本」。
测试图 `test img.png` SHA-256 =
`e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506`（未修改）。

## 6. 测试与静态检查

| 项 | 命令 | 结果 |
| --- | --- | --- |
| 单元/集成（无官方绑定） | `.venv/Scripts/python.exe -m pytest -q --ignore=tests/test_check_gate.py` | **1011 passed, 11 skipped** |
| 静态检查 | `ruff check src tests scripts packaging` | PASS |
| 类型检查 | `mypy`（strict，44 files） | PASS |
| 工程门禁 | `bash scripts/check.sh` | **ALL CHECKS PASSED** |
| M13 真实 e2e | `scripts/e2e_m13_knowledge_efficiency.py` | 12 PASS / 0 FAIL / 0 SKIP / 1 UNVERIFIED |

依赖官方绑定的 11 条用例按既有约定 skip（`could not import 'halcon'`、缺少硬币夹具等），
本阶段**没有**把它们计为通过。知识 MCP 仍不导入 `halcon`。

新增/改写的回归覆盖（均在 `tests/test_mcp_tools.py`、`tests/test_knowledge_index.py`）：

- 批量顺序与重复项保留、compact 不含 `description`/`params`、超 10 个名称拒绝、空列表拒绝；
- procedure 与 unknown 归因、两者都无 `signature`、procedure 记录带来源与库名；
- 单名 compact、未知 `detail` 拒绝、workflow 指南要求批量优先且不得出现第八个工具名；
- `procedures` 计数与算子计数分离（`counts()["operators"] == 2` 不受 procedure 影响）。

## 7. 兼容性与边界

- **七工具不变**：`tests/test_runtime_tools.py`、`tests/test_runtime_viewport.py`、
  `tests/test_mcp_stdio_server.py` 的工具清单断言全部保持通过；协议 schema 只多两个
  可选参数。
- **只读与分离**：知识进程不导入 `halcon`、不执行 `.hdev`；procedure 索引只读官方
  `procedures/` 目录，不写安装内容。
- **stdout 纯净**：真实 stdio 往返期间 stdout 仅 JSON-RPC（既有三条协议测试通过）。
- **离线退化**：无索引时 `get_operator` 仍返回 `unavailable`；无 `procedures/` 时这类
  名称退回 `kind="unknown"`，算子查询不受影响。
- **版本与来源**：所有 compact 结果都带 `version` 与官方帮助页 `source`；E13-3 逐名
  核对了签名 token 出现在官方页面内。

## 8. 已知限制与后续

1. **T13-5 的真实 Agent 侧无结论**：没有授权的真实客户端/模型会话，token、费用与
   工具序列无法测。M14 必须用同一硬币任务复测，并保留 `会话统计.json` 同格式证据。
2. **E13-4 为 UNVERIFIED**，不得在任何材料中当成「端到端已省 85% token」——85.64%
   是**响应文本字符数**，与 tokenizer 计数不是同一口径。
3. procedure 索引只覆盖随安装提供的 `procedures/`；用户自建 procedure 不在只读知识范围。
4. 构建期 1 条示例解析失败为既有问题，未在本阶段修复。

## 9. 复查返修（2026-10-27/28，分支 `LonelyHerbivore/local-loop-m13-fix`）

独立复查（另一个只读复核会话）在 M13 初版上确认了 5 个真实缺陷，本轮全部修复并
补回归测试。所有判断都先在真实 24.11 资源上复现过，不靠推断。

| # | 缺陷 | 真实证据 | 修复 |
| --- | --- | --- | --- |
| 1 | `procedures` 以 `name` 为主键 + `INSERT OR REPLACE`，同名 definition 被静默覆盖 | 444 个 occurrence / 432 个名字；12 个重名，其中 6 个参数表不同（如 `compute_top_k_error` 两种签名） | 主键改 `(name, rel_path)`；`KnowledgeBase.procedures()` 返回全部候选；工具层有歧义时给 `ambiguous=true` + `candidates[]` |
| 2 | 新增 `procedures` 表但 `SCHEMA_VERSION` 仍为 1，M12 旧索引通过校验后在 `counts()`/`procedure()` 抛 `KnowledgeError` 并穿透成堆栈 | 复制真实索引删表后：`validate_schema` 通过，`get_operator` 抛 `查询失败: no such table: procedures` | `SCHEMA_VERSION=2`；`validate_schema` 提供可读迁移指引；`schema_problem()` 供 doctor/verify/安装自检在版本层面报原因；`counts()`/`procedures()` 对缺表做结构化降级 |
| 3 | call_form 只读 `<ic>/<oc>`，对象参数被丢弃，且按算子式 `In : Out` 拼装 | 真实 `dev_resize_window_fit_image` 官方调用是 `(Image, 0, 0, -1, -1)`，工具给出 `(Row, Column, WidthLimit, HeightLimit : )`；66 个含 `<io>`、47 个含 `<oo>` | reader 按 `<interface>` 文档顺序保留全部四组参数，call_form 改为 HDevelop 的平铺形式；E13-3 增加顺序/个数逐位核对 |
| 4 | summary 取 body 开头注释，body 首节点非注释时取到实现细节 | 62 个 procedure 的 body 首节点不是 `<c>`；`read_dl_dataset_ocr_recognition` 拿到 `Make sure, ImageDir ends with a '/'` | 优先取官方 `<docu><short>`/`<abstract>`（444/444 都有 docu，334 个有 abstract），仅缺失时回退 body 注释 |
| 5 | `library` 用目录名冒充官方库名 | 真实 `<docu><library>`：443 个 `MVTec Standard Procedures`、1 个 `MVTec Procedure Templates` | 新增 `official_library` 列与字段；`library` 明确标注为安装目录名 |

顺带修复的两处同源问题：`_index_procedures` 的读文件异常不再拖垮整次构建；
`batch` 中单名查询失败只降级该条，不吞掉整批结果。

### 验证结果（2026-10-28，HALCON 24.11.1.0）

- `pytest -q --ignore=tests/test_check_gate.py --ignore=tests/test_lock_sync.py --ignore=tests/test_pytest_isolation.py`：
  **1002 passed, 11 skipped**（skip 均为缺 `halcon` 绑定或硬币夹具，未计为通过）。
- `ruff check src tests scripts packaging`：PASS；`mypy --strict`：44 源文件无问题。
- `scripts/e2e_m13_knowledge_efficiency.py`（真实 24.11）：
  **13 PASS / 0 FAIL / 0 SKIP / 1 UNVERIFIED**；其中 E13-5「procedure 重名与计数」
  PASS（occurrences=444、names=432、重名 12，索引覆盖全部 occurrence）。
- 索引重建（含 M12→schema 2 升级路径）：`procedures=444(names=432,multi_definition=12)`，
  指针 `schema_version=2`；同名查询 `compute_top_k_error` 返回 2 个候选。

### 仍未解决

- `test_lock_sync` / `test_pytest_isolation` 在**工作树**环境失败：工作树没有自己的
  `.venv`，且这些用例按 `PROJECT_ROOT` 解析会话根；在主仓库同样失败，属环境限制，
  与本轮改动无关。未把它们计为通过。
- E13-4（真实 Agent token/费用）仍为 UNVERIFIED。
