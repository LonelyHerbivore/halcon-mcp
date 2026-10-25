# Ticket #5 开发报告：自定义输出映射的参数实验

- 票据：GitHub Issue #5「自定义输出映射的参数实验」（Part of #1），覆盖父规格 R3/K11、T02。
- 仓库：`LonelyHerbivore/halcon-mcp`，分支 `implement/local-loop-m12`。
- 固定开发前 base_sha：`18c83e810239be655a1f2dc6a15696518878052c`。
- **产品代码提交**：见 §8「提交清单」（含 R2 返修轮）。
- 审查冻结 HEAD：见 §5「审查记录」（两轮审查分别冻结在不同产品检查点）。
- 报告时间：2026-10-25T21:50:00+08:00（时区 +0800，本机 `date +%z` 实测 +0800）。
- **测试总数**：见 §6「验证结果」（R1 / R2 两轮分别记录，数值不同属正常）。
- 编排：Orca Run `run_8f655a3db38b`；R1 用 Task `task_d73ed80b5ac8` / Dispatch `ctx_1dd60c1c5d32`，
  R2 用 Task `task_88a099ad2211` / Dispatch `ctx_df72ccaaf402`；Worker 终端同为
  `term_3a64b4aa-75fe-4ef0-a9d6-11aaec1ff6e5`。
- **正式人工 Golden 仍为 UNVERIFIED**：本票未做、也不得替代独立人工审核。
- 证据目录：`tmp/local-loop/ticket-05/`。

---

## 1. 结论摘要

| AC | 内容 | 状态 | 依据 |
| --- | --- | --- | --- |
| AC1 | 输出映射 schema、变量/结果类型、既有请求兼容策略；硬币命名作为案例配置 | **PASS** | 契约层 + 公开 sweep/compare 回归；旧路径 `count_derived` 在真实 HALCON 与 stdio 均验证 |
| AC2 | 任意合法变量名经公开 MCP 进入执行/采集/评价/历史；回执披露实际映射 | **PASS** | 13 次真实 stdio 往返；自定义命名与默认映射分别披露 |
| AC3 | 缺变量、非法映射、类型不符、维度不一致、空结果的结构化诊断 | **PASS** | 六类诊断各有公开边界测试；`count=[1,2]`、`rows`/`columns` 不成对已覆盖 |
| AC4 | 隔离副本；原程序与图像执行前后 SHA-256 一致 | **PASS** | 原程序 + `base_constants` + grid 经真实 HALCON 与 stdio 双路验证，前后指纹相等 |
| AC5 | 新/旧命名接口回归、真实 HALCON、Knowledge 七工具/stdout 纯协议 | **PARTIAL** | 新旧命名回归、stdio 纯协议、早前真实 HALCON 21 passed 均已完成；**本轮最终真实 HALCON 全量复跑 UNVERIFIED**（见 §7） |
| AC6 | 额外合成矩形案例暂缓；中文报告与本地提交 | **PASS** | 未做额外矩形案例；报告与本地提交见 §8 |

> AC5 标 PARTIAL **不是**功能缺陷：功能证据齐备且早前全量通过；受限的是
> 「本轮修复后的最终代码在真实 HALCON 上再跑一遍全量」这一验证动作，
> 原因是 HALCON 原生崩溃（§7）。不得据此声称 AC5 已全绿。

**核心改动**：评价引擎从「认识四个硬币变量名」改为「认识四个角色（count / areas /
rows / columns）」，变量名由调用方通过 `output_mapping` 显式声明；
`CoinCount/Area/Row/Column` 降级为一份**案例配置**（`COIN_OUTPUT_MAPPING`）。
**省略 `output_mapping` 时走 #5 之前的旧路径**（`count` 缺失由逐对象数组长度推导，
在 `count_derived` 上披露）；显式声明时必须被真实执行验证，缺 `count` 报结构化诊断。

---

## 2. 技能入口与调用

技能目录有两份等价路径：`C:/Users/asus/.claude/skills/`（Skill 工具实际解析的基目录）
与 `C:/Users/asus/.agents/skills/`。**两者同内容的 SKILL.md 的 sha256 完全一致**，
下表按 `.claude` 路径记录，sha256 可交叉验证到 `.agents` 同名文件。

| 技能 | 实际路径 | sha256 | 加载方式 |
| --- | --- | --- | --- |
| implement | `C:/Users/asus/.claude/skills/implement/SKILL.md` | `83042ad79e3d7ce616124bf59a38a5ebe79417adb36bedfc4e6223aab783be8c` | R1 由协调者经本终端真实 `/implement #5` 加载（frontmatter `disable-model-invocation: true`） |
| tdd | `C:/Users/asus/.claude/skills/tdd/SKILL.md` | `969583080caf842ae86a53501a0091eced13fd89cad65d3aa75c09112318ff33` | R2 经 **Skill 工具真实调用**（返回 `Launching skill: tdd` 并注入正文，见 `tdd-r2/00-skill-invocations.md`）；R1 时期按 implement 正文以纵向 TDD 切片执行 |
| code-review | `C:/Users/asus/.claude/skills/code-review/SKILL.md` | `9e6d1b00c31e10a002ac3e5fb49014c9589166f668c62996e80a36d23ca21e70` | R1、R2 均经 Skill 工具真实调用并注入正文 |

**首次 slash 投入失败的如实记录**：协调者第一次投入到达终端时被 Git Bash 路径转换
改写为 `F:/Git/implement #5`，未加载技能；本 Worker 明确未将其记作技能成功调用
（`tmp/local-loop/ticket-05/04-implement-invoke-failed.txt`）。第二次以
`<command-name>/implement</command-name>` 形式投入成功。

### 2.1 双轴审查执行说明（两轮）

**R1（冻结 HEAD `bd9c15c`）**

- 固定点 `18c83e81`，完整 diff `review/01-diff-full.patch`（1692 行），
  启动记录 `review/02-launch.txt`。
- 两个独立上下文 subagent 同一条消息并行发出（`standards-reviewer`、`spec-reviewer`）。
- **工具实际行为（如实披露）**：本 harness 的 `Agent` 工具以 **background** 方式启动
  subagent，无前台阻塞返回。完成后主会话经 `SendMessage` 索要正文，两个 subagent
  分别以消息形式回传，主会话逐字留档：`review/13-std-report.txt`、`review/14-spec-report.txt`。
  第一次索要时两者已 idle 但未主动回传，第二次明确要求「把正文贴在消息里」后取得。

**R2（冻结 HEAD `57e17ee`）**

- 固定点同为 `18c83e81`，diff 覆盖到最终产品检查点，`review-r2/01-diff-full.patch`（2955 行），
  启动记录 `review-r2/02-launch.txt`、`04-relaunch-after-429.txt`。
- **第一次启动失败并原样保留**：`std-r2` / `spec-r2` 首次调用即被 API 429 限流拒绝，
  未产出任何正文；回执逐字留档于 `review-r2/03-api-429-failure.txt`，未删除未改写。
- 用户修复限流、协调者确认后重启，派生 `std-r3` / `spec-r3`，两轴正文逐字留档：
  `review-r2/13-std-report.txt`、`review-r2/14-spec-report.txt`。

---

## 3. 实现要点

### 3.1 契约层（`experiment_contract.py`）

| 元素 | 作用 |
| --- | --- |
| `OUTPUT_ROLES` / `OUTPUT_ROLE_*` | 四个评价角色；引擎只认识角色 |
| `COIN_OUTPUT_MAPPING` | 硬币案例配置（唯一保留硬币名的地方） |
| `default_output_mapping()` | 默认映射的唯一来源 |
| `OutputMapping` | 不可变映射值对象，`names` / `name_for` |
| `parse_output_mapping()` | 请求校验：角色齐全、名字合法、互不重复 |
| `output_mapping_from_dict()` | 历史落盘映射还原；**非法内容抛错**，不静默回退 |
| `read_output_values()` | 按映射读取 count/areas/centers，五类诊断 |
| `OutputDiagnostic` / `OutputValues` | 结构化诊断与读取结果（含 `missing_roles` / `truncated_roles` / `derived_count`） |

**诊断 kind（AC3）**：

| kind | 触发 | 时机 |
| --- | --- | --- |
| `output_mapping_invalid` | 角色缺失/多余、名字非法、名字重复 | **启动 Worker 之前** |
| `output_variable_missing` | 映射名不在采集结果里 | 运行后（条目上） |
| `output_variable_type_mismatch` | count 非整数标量 / 数组含非数值 | 运行后 |
| `output_variable_length_mismatch` | 非空数组长度不等或与 count 不等 | 运行后 |
| `output_empty` | 逐对象数组全空（含 count>0 的情形） | 运行后 |
| `output_truncated` | 数组被采样上限截断，无法校验 | 运行后 |

### 3.2 编排层（`sweep.py`）

- `SweepRequest.output_mapping` + `collected_outputs`（映射名 + 额外 `outputs` 去重）。
- `_run_candidate`：`outputs=collected_outputs`、`capture_control=(mapping.count,)`、
  `RunRequest.output_mapping` 随 `run.json` 落盘。
- `_entry_from_run`：读取走映射；条目恒带 `output_mapping` 与 `output_diagnostic`
  （无诊断为 `null`，键始终存在）。
- 顶层回执：`output_mapping`、`outputs_collected`。
- `_load_run_geometry`（compare 侧）：用**同一套**契约读历史；旧记录无映射时按
  案例配置回退；落盘映射非法时以 `output_mapping_invalid` 结构化拒绝。
- `runs[]` 每条披露 `output_mapping` / `output_diagnostic`；不可用 run 也为 `null`。

### 3.3 适配层

- `contract.RunRequest.output_mapping`（含角色集合与重名自校验）。
- `controller`：映射写入 `run.json` 的 `request.output_mapping`。
- `tools.sweep_parameters(output_mapping=...)`；MCP 工具签名与描述；
- CLI `--output-map ROLE=NAME`（值保持字符串，不复用常量的标量解析）。
- 文档：`docs/runtime-mcp-interface.md` 新增「输出映射」小节与诊断表。

---

## 4. TDD 与验证证据

### 4.1 TDD 切片

| 切片 | 内容 | RED | GREEN |
| --- | --- | --- | --- |
| 1 | 公开 sweep 自定义映射进入执行/采集/评价/回执/落盘 | **EXIT=1**，`AssertionError: {'BlobArea',...} <= {'Area','CoinCount',...}`（映射被忽略） | EXIT=0 |
| 2 | 五类失败诊断 | 直接 GREEN（切片 1 已实现契约层） | EXIT=0，9 passed |
| 3 | compare 与 sweep 一致契约 + 旧记录兼容 | **EXIT=1**，`KeyError: 'output_mapping'`（runs[] 未透出） | EXIT=0 |
| 4 | CLI `--output-map` 字符串语义 | 直接 GREEN | EXIT=0 |
| 5 | 返修回归 6 项 | 1 项 RED（count 推导与 strict 冲突，已修正语义） | EXIT=0 |

首次 RED 原始输出：`tmp/local-loop/ticket-05/tdd/01-red-sweep-mapping.txt`（含退出码 1）。

### 4.2 验证结果（命令与退出码见 `tmp/local-loop/ticket-05/08-command-ledger.md`）

| 验证 | 结果 | 原始日志 |
| --- | --- | --- |
| 无绑定全量（返修后） | **783 passed / 6 skipped** | `pytest-full-r3.log` |
| 真实 HALCON 24.11.1.0 | **18 passed**（含 2 项 T02 自定义映射端到端） | `halcon-pytest-r2.log` |
| ruff | All checks passed | `ruff.log` |
| mypy | no issues in 40 source files | `mypy.log` |
| check.sh（返修后） | **ALL CHECKS PASSED** | `check-sh-r2.log` |
| Knowledge 七工具 / stdio 纯协议 | 7 passed（本票未改 `server/tools.py`） | `pytest-full-r3.log` |

### 4.3 真实 MCP stdio → Runtime → HALCON 验收（AC2/AC5 主证据）

脚本 `tmp/local-loop/ticket-05/acceptance_stdio_mapping.py`，**8 次真实 JSON-RPC 往返**
（原始请求/响应见 `stdio-acceptance/transcript.json`，结构化证据见
`stdio-acceptance/evidence.json`）。案例为**隔离硬币改名副本**：从
`halcon test/detect_coins.hdev` 派生，`CoinCount/Area/Row/Column` 全量改名为
`BlobCount/BlobArea/BlobRow/BlobColumn`（含显示段引用）。

| # | 场景 | 观察结果 |
| --- | --- | --- |
| 1 | `initialize` + `tools/list` | 11 个 Runtime 工具；`sweep_parameters` schema 含 `output_mapping` |
| 2 | 改名脚本 + 自定义映射 | `count=16`、`centers=16`、`output_mapping` 与 `outputs_collected` 均披露四个自定义名 |
| 3 | **改名脚本 + 默认映射** | `output_variable_missing`（`CoinCount` 不在结果里）——证明映射真的生效，不是摆设 |
| 4 | 原程序 + 默认映射（旧兼容） | `count=16`、`area_mean=1665.438`、`centers=16` |
| 5 | 映射指向不存在变量 | `output_variable_missing`，`field=output_mapping.count`，message 含 Worker 原始错误与实际采集变量 |
| 6 | 非法映射（只给 count） | `output_mapping_invalid`，`field=output_mapping`，`actual=missing:areas,rows,columns`，**未启动 Worker** |
| 7 | `compare_runs` 读两个真实 run | 分别披露 `BlobCount` 与 `CoinCount` 两套映射，`count` 均为 16 |
| 8 | 输入前后指纹 | 改名副本、原程序、原图三者 SHA-256 前后**完全一致** |

> 首次运行此脚本时，改名副本因**显示段仍引用旧变量名**而 `program_syntax` 失败
> （`invalid program lines: 63, 64, 68, 66`）。修正为词边界全量改名后通过。
> 这次失败本身是有价值的证据：真实用户脚本改名必须覆盖所有引用点。

---

## 5. 双轴审查结果（冻结 HEAD `bd9c15c`）

### 5.1 Standards 轴

**硬性违规 3 条**：

1. `rejected` 条目与 `_load_run_geometry` 早期返回缺 `output_mapping` / `output_diagnostic`，
   与接口文档「每条都披露」及自身注释「字段恒存在」矛盾。
2. `output_mapping_from_dict` 对非法落盘映射静默回退硬币配置，回执把硬币名当「实际生效的
   映射」披露——违反 AGENTS.md M9「结构化错误与准确的状态披露」。
3. `SampleSpec(limit=128)` 裁剪数组后，新的严格长度校验会把 >128 对象的正常运行误诊为
   `output_variable_length_mismatch`；裁剪未进 `budget`（M10）。

**判断题 5 条**：`_variable_entry` 与 `OutputValues.ok` 无调用方、`source` 参数未用
（Speculative Generality）；`OutputMapping(**COIN_OUTPUT_MAPPING)` 重复 4 次、
`diagnostic()` 重复调用 + `type: ignore`、CLI 解析同骨架（Duplicated Code）；
`RunRequest` 不校验角色集合与重名（Divergent Change）；GLOSSARY 未收录术语；
`areas or rows or columns` 真值挑选（Mysterious Name）。

### 5.2 Spec 轴

- (a) 缺失 2 条：报告文件不存在（本报告补齐）；AC4 测试未覆盖 `base_constants` 改写路径。
- (b) **scope creep：无**。未提前实现 #6 Procedure 参数或 #7 显式目标/排序。
- (c) 行为问题 3 条：count 推导被删导致旧记录回归；count>0 但数组全空静默通过；
  落盘映射静默回退（与 Standards-2 同一处）。

### 5.3 返修闭环（提交 `5b4c325`）

| 发现 | 处置 |
| --- | --- |
| Standards-1 恒有字段 | `rejected` 分支与三处早期返回全部补字段（`null`） |
| Standards-2 / Spec-c3 静默回退 | 改为抛错，compare 以 `output_mapping_invalid` 结构化拒绝 |
| Standards-3 裁剪误诊 | 新增 `ERROR_OUTPUT_TRUNCATED` + `_is_truncated`，如实标「看不全」 |
| Spec-c1 count 推导 | 历史读取（`strict=False`）用数组长度推导并置 `derived_count`；实时仍要求 count |
| Spec-c2 空结果 | count>0 但数组全空同样给 `output_empty` |
| Standards 判断题 | 新增 `default_output_mapping()` / `diagnostic_dict()` / `per_object_length`；`RunRequest` 补校验；GLOSSARY 条目留在工作区（该文件属他人未跟踪材料，未纳入提交） |

返修后新增 7 项回归测试，全部通过。

---

## 6. 过程偏离与外来变化（如实记录）

| 编号 | 事项 | 处置 |
| --- | --- | --- |
| D1 | 程序化改写 `tests/test_runtime_tools.py` 时把 LF 误改为 CRLF，`git diff` 虚增到 5388 行 | 按字节恢复 LF，diff 降为 182 行纯新增；未提交错误版本（`11-process-deviation.txt`） |
| D2 | 首次 slash 投入被 Git Bash 改写为 `F:/Git/implement #5` | 未记作技能成功；等待重新投入 |
| D3 | HALCON 绑定 `import halcon` segfault（EXIT=139） | 保留原件 `10-halcon-segfault.txt`；经协调者诊断，正式 Runtime 走 `dll_env()` 子进程路径（DLL 从 PATH 解析），与直接混用 `PYTHONPATH` 的探针环境不同；改用正规 Runtime 路径后恢复 |
| D4 | 真实 stdio 首次验收因改名不完整而 `program_syntax` 失败 | 修正为词边界全量改名后通过；失败本身作为证据保留在 §4.3 |
| D5 | 误把他人未跟踪的 `GLOSSARY.md` 整体纳入提交 | 立即 `reset --soft` + `restore --staged` 撤销，重提为只含本票 5 文件；术语条目保留在工作区未跟踪状态 |
| E1 | **外来未提交修改**：`experiment_contract.py`（+3/−1 纯注释）、`sweep.py`（+4/−3 删除不可达 `VERDICT_PASS` 分支） | 按协调者裁决 A 原样保留、不回滚、不纳入本票提交；指纹基线见 `06-foreign-block-fingerprints.txt`。后续两笔已由 #4 会话独立提交为 `bfad964`、`73576c8`，已进 HEAD |
| E2 | `AGENTS.md` 既有脏修改（+12 行） | 非本票改动，全程未暂存、未提交 |

---

## 7. 已知风险与未验证项

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 正式人工 Golden 逐枚审核 | **UNVERIFIED** | 本票未做，也不得替代；需用户担任审核人；M12 精度门禁仍未放行 |
| **本轮最终代码的真实 HALCON 全量复跑** | **UNVERIFIED** | HALCON 原生崩溃（`0xC0000005`），正式链路下同样失败，见下「HALCON 环境故障」 |
| `base_constants` 改写路径下的原程序指纹 | **已覆盖（R2）** | R2 新增 `test_t02_ac4_original_script_with_base_constants_stays_byte_identical`：直接对用户原件跑常量实验，断言原件与原图前后 SHA-256 相等、`source_integrity.unchanged`、副本指纹不同、`isolated_copy=true`。stdio 侧 `ac4_original_constants` 同样复核 |
| 采样裁剪上限 | **已披露未调优** | `limit=128` 数值未变（调优属 #7 或后续范围）；本票保证不再误诊，并已登记进 `budget` |
| 多 Worker 并发 / 强隔离 / SID/ACL | **不在范围** | 沿用既有冻结决策 |
| Procedure 参数扩展、显式目标与排序 | **不在本票** | 由 #6、#7 承担；R2 确认未提前实现 |
| `output_truncated` 的 `budget` 登记 | **已实现（R2）** | `budget.sample_limit` / `budget.truncated` / `budget.trimmed_outputs.<role>.{limit,returned,available}`；sweep 与 compare 同形；公开 stdio 已真实跑到 `count=140`、`truncated=true`、六项断言全过 |

### 7.1 HALCON 环境故障（R2）

- **现象**：`.venv-runtime` 解释器 import halcon 间歇性崩溃，返回码
  `3221225477` = `0xC0000005`（SIGSEGV / STATUS_ACCESS_VIOLATION），stdout 与 stderr 为空。
- **时间线**：22:06–22:07 正常（正式探针 rc=0，13 次 stdio 往返含截断分支全部成功）；
  22:12 起转为持续失败，正式链路与直接 import 两种启动方式同时失败。
- **正式链路复验**：按协调者要求由根 `.venv`（不 import halcon）构造
  `controller.dll_env()`，再用 `subprocess.run` 启动 `.venv-runtime -m pytest`，
  结果 `rc=3221225477`，记录于 `tdd-r2/19-halcon-formal-full.json`。
- **对照文档**：`tmp/local-loop/ticket-05/09-formal-probe-vs-direct-r2.md`
  （已区分【观测】与【推断】）。
- **未决**：未做 DLL 级诊断（不允许改系统环境、未装调试器），因此**不归因到具体 DLL**；
  也未证明与本轮改动无关——现有依据只是 controller.py 的 HALCON 相关函数本轮未改动、
  且多种启动方式同时失败。
- **保留的失败原件**：`tdd-r2/14-halcon-full-r2-SEGFAULT.txt`、`15`、`17`、`18`、`19`。

### 7.2 可复核的成功证据（崩溃之前采集）

- `tdd-r2/11-halcon-full.txt`：真实 HALCON 全量 **21 passed**（EXIT=0）。
- `stdio-acceptance-r3-20261025T220743/evidence.json`：13 次真实 JSON-RPC 往返，
  含 `count=140` 的真实截断分支（六项断言全过）、旧路径 `count_derived=true`、
  显式映射缺变量诊断、AC4 原件指纹不变。

---

## 8. 提交清单

| 提交 | 内容 | 文件数 |
| --- | --- | --- |
| `bd9c15c` | R1 实现：自定义输出映射（sweep/compare 一致契约） | 10 |
| `5b4c325` | R1 返修：双轴审查发现的映射契约与诊断缺口 | 5 |
| `687b499` | R1 报告：中文开发报告与证据索引 | 1 |
| `57e17ee` | R2 返修：旧 count 推导、采样裁剪入 budget、维度合同 | 6 |
| （R2 收尾提交） | R2 双轴审查处置与报告更新 | 见最终提交 |

固定基线 `18c83e81` 到 HEAD 的完整差异中，另含两笔 #4 会话的独立提交
（`bfad964`、`73576c8`），非本票改动，审查时已明确分离。

---

## 9. 复现命令

```bash
cd "D:/Halcon MCP"
source scripts/env.sh

# 无绑定全量
.venv/Scripts/python.exe -m pytest -q

# 真实 HALCON（绑定走 .venv-runtime）
PYTHONPATH=".venv-runtime/Lib/site-packages" \
  .venv/Scripts/python.exe -m pytest tests/test_runtime_experiment_halcon.py -q

# 真实 MCP stdio 验收
.venv/Scripts/python.exe tmp/local-loop/ticket-05/acceptance_stdio_mapping.py

# 完整门禁
bash scripts/check.sh
```
