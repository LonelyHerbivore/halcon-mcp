# Ticket #2 开发报告：Golden 审核状态与证据校验

- 票号：GitHub Issue #2「Golden 审核状态与证据校验」（仓库 LonelyHerbivore/halcon-mcp）
- 集成分支：`implement/local-loop-m12`
- 源码基线（base_sha）：`d62f19eac1162682b3b5dd7471314d90d1f22697`
- 本票提交：`72c04f1`（主体）、`88a5e0e`（Spec 返修）、`2e4b1d9`（Standards 返修）、`1a4afbb`（第二轮双轴返修）、`b45d718` + 本次报告提交（仅文档）
- 已验证的产品代码 HEAD：`b45d718`；之后的提交只改本报告，不改产品代码，因此 §8 的门禁与回归证据对当前 HEAD 仍然成立
- 开发者：**一个全新的 Claude Code 开发会话**（Orca dispatch `ctx_7af63da29234`），
  审查由该会话内部 `implement` 技能触发的 **Standards + Spec 两个并行审查 subagent** 完成；
  证据结算走 Codex。**没有独立的 Orca B 验收 Worker**，本票也不等待 B。
- 报告更新时间（带时区）：2026-10-25T06:12:00+08:00（Asia/Shanghai）
- 覆盖范围：R2、K1、ADR-0005、父规格 T05

> 关于 AC6 的历史表述：Issue #2 原文写的是「新的 A 开发、结算后新的独立 B 验收」，
> 那是**旧编排方案**。按用户最新授权，本轮改为「一个全新 Claude Code 开发会话 +
> `implement` 内部双轴并行审查 + Codex 证据结算」，不再另起 Orca B Worker。
> 本报告的 AC6 一节按新方案如实记录，不沿用旧的 A/B 措辞。

---

## 1. 结论摘要

| 项 | 状态 | 说明 |
|---|---|---|
| #2 验收条件 AC1–AC5 | **PASS** | 逐条证据见 §6；另有 AC4b（本票边界内的图像身份门禁） |
| AC6 交付与编排方式 | **按新方案已落实** | 一个全新 Claude Code 会话开发 + 内部双轴并行审查 + Codex 证据结算；无独立 B，不等待 B（见页首说明与 §6 AC6） |
| R2（verified 宽松解析） | **PASS** | 字符串 `"false"` 不再被读成真；实现当时的真实 RED 见 §5.1（一手），根因复现见 §5.2（二手） |
| K1（Golden 缺独立人工审核） | **PARTIAL / UNVERIFIED** | 证据链与门禁已实现；**真实逐枚人工审核仍由用户承担，未代签** |
| 正式精度验收结论 | **UNVERIFIED** | 本票不含真实人工审核记录；报告不声称任何「精度 PASS」 |
| 静态检查 / 全量测试 | **PASS** | `scripts/check.sh` exit 0，ALL CHECKS PASSED |
| 真实 HALCON 回归 | **PASS** | HALCON 24.11.1.0；M9/M10/M11/M12 e2e 全绿 |
| 真实 MCP stdio 验收 | **PASS** | 11/11 断言通过（含图像身份 matched/conflict 两探针），命令与落盘证据见 §7 |

**一句话**：审核字段、严格类型、审核证据链、三种用途披露与公开 sweep/compare 的落盘一致性已实现并有真实 HALCON + 真实 MCP 客户端证据；**唯一未闭环的是用户本人尚未执行的逐枚人工审核**，因此本票不产出精度 PASS 结论。

---

## 2. 源码基线与环境

| 项 | 值 |
|---|---|
| git HEAD（工作起点） | `d62f19eac1162682b3b5dd7471314d90d1f22697` |
| 分支 | `implement/local-loop-m12` |
| Python（工程/测试） | `.venv/Scripts/python.exe` |
| Python（HALCON 执行 Worker） | `.venv-runtime/Scripts/python.exe`（mvtec-halcon 绑定） |
| HALCON 版本 | 24.11（`halcon.get_system('version')` → 24.11；绑定 24.11.1.0） |
| 原图 SHA-256 | `e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506` |
| 原脚本 SHA-256 | `0176a170654156600113f84526c6b40a2e40ed85ca5259ff7ec0b0501cebfdca` |
| 工作区脏文件快照 | `tmp/local-loop/ticket-02/baseline-status.txt`（23 项，全部保留、未收入本票提交） |

脏文件处理：`AGENTS.md`（已修改）、`GLOSSARY.md`、`docs/adr/`、`docs/agents/`、`docs/specs/`、
`docs/tickets/`、`halcon test/` 及多份验收材料本票**未改动、未 `git add`、未回滚**。

---

## 3. Skill 调用证据（启动门禁）

| Skill | 实际路径 | 可用性 | 证据 |
|---|---|---|---|
| `implement` | `C:/Users/asus/.claude/skills/implement/SKILL.md`（junction → `C:/Users/asus/.agents/skills/implement`） | 可用 | Skill 工具实际加载；内容 git blob `bd49e472`，与上游 `mattpocock/skills` HEAD `5beb35b0` 逐字节一致 |
| `code-review` | `C:/Users/asus/.claude/skills/code-review/SKILL.md`（同 junction 方式） | 可用 | 实际调用；内容 blob `373a4f26`，与上游一致 |
| `tdd` | `C:/Users/asus/.claude/skills/tdd`（junction → `C:/Users/asus/.agents/skills/tdd`） | **启动时不可用；协调者的补装尝试返回 `Destination already exists`（未覆盖），随后技能可用并实际加载成功** | 首次 `Skill(tdd)`（03:15:49 +08:00）返回 `Unknown skill: tdd`；经注入 `ask` 上报后，协调者补装器在目标已存在时返回 `Destination already exists` 且**没有覆盖**任何文件；此后再调用 `Skill(tdd)`（03:19:51 +08:00）返回 `Launching skill: tdd`，可发现性恢复。`.skill-lock.json` 记录的 `installedAt 2026-10-24T19:18:51.835Z` 是**磁盘上既有文件的时间**，不等于「协调者本轮安装完成」；目录 mtime 与之同秒，也未观察到覆盖写入。四个文件（SKILL.md / tests.md / mocking.md / agents/openai.yaml）与上游 `mattpocock/skills` HEAD blob 逐一 MATCH |

阻断与解除的经过以原始消息正文留证：`tmp/local-loop/ticket-02/orca-messages-ticket02.md`
（其中 `msg_c560290aba2c` 明确写着「协调者补装器因此返回 Destination already exists，未覆盖」；
该条在转录中被截断，截断处已标注）。**不宣称协调者完成了安装**——只能说技能在补装尝试
之后处于可用状态，且可发现性已实际加载验证。补装尝试期间产品源码保持只读。

---

## 4. 修改清单

| 文件 | 变更性质 | 要点 |
|---|---|---|
| `src/halcon_mcp/runtime/experiment_contract.py` | 契约层 | `ExperimentError` 增加 `field/expected/actual`；`GOLDEN_SCHEMA_VERSION=2` 且保留 v1 可读；新增 `GoldenReview`、`purpose`、`Golden.evidence_block()`、`annotation_fingerprint()`、`review_from_dict()`、`_strict_bool()`、`_image_identity()`；`Verdict` 新增 `acceptance` / `missing_review_fields` / `golden_purpose` / `image_identity`；`evaluate_against_golden` 按用途、证据与图像身份分支 |
| `src/halcon_mcp/runtime/tools.py` | 工具层 | `_error` 支持字段级诊断键；新增 `_error_from_exception`（保留 `actual=null`）；`build_golden` 增加 `purpose`/`review` 参数与写入门禁 `_verify_review_completeness`；`_verification_note` 按用途给结论条件 |
| `src/halcon_mcp/runtime/sweep.py` | 编排 | 新增 `_selection_story()`（分支顺序与判定层一致，含 candidate 与条目层降级汇总）；`golden` 证据块统一用 `Golden.evidence_block()`；sweep/compare 的 `entries`/`verdicts`/`summary`/`selection` 披露 `acceptance` 与 `image_identity` |
| `src/halcon_mcp/server/runtime_mcp_server.py` | MCP 适配 | `build_golden` 工具暴露 `purpose`/`review`；默认值引用契约常量；tool description 与 server instructions 补充审核严格校验说明 |
| `src/halcon_mcp/cli/main.py` | CLI | `runtime golden` 新增 `--purpose` / `--review-json`（枚举直接来自契约层）；终端摘要披露 `purpose` / `acceptance` / `verification_note` |
| `tests/test_runtime_experiment.py` | 测试 | 严格布尔、审核块、指纹冲突、时区、用途、acceptance 分支、图像身份三分支、sweep/compare 披露、指纹独立复算 |
| `tests/test_runtime_tools.py` | 测试 | 写入门禁（拒绝且不落盘 / 证据齐全落盘）、公开 MCP sweep/compare、`golden_path` 字段级诊断、CLI `--review-json` 处理 |
| `tests/test_cli.py` | 测试 | `--purpose` 默认值与枚举来自契约层，非法值退出码 2 |
| `tests/test_runtime_experiment_halcon.py` | 测试 | 机制测试 Golden 显式标 `purpose=mechanism_test` |
| `scripts/e2e_m12_experiment.py` | 脚本 | 同上，e2e 机制 Golden 标用途 |
| `docs/runtime-mcp-interface.md` | 接口文档 | 新增「Golden 审核字段与兼容策略」表、`acceptance` 表、`image_identity` 表、build_golden 门禁与 CLI 示例 |

未改动：Knowledge 七工具、只读知识服务、Runtime 可选分离、HALCON 安装内容、`halcon test/` 原始脚本与图像。

---

## 5. TDD（RED → GREEN）

本票有**两类不同性质的 RED 证据**，分开记录，不互相替代：

| 类别 | 是什么 | 可信度 |
|---|---|---|
| **5.1 实现当时的真实 RED** | 开发过程中「先写测试 → 跑 → 真的失败」的原始输出，取自本会话转录的 tool_result | 一手证据，带原始时间戳 |
| **5.2 事后基线复现** | 实现完成后用 `git show d62f19e:...` 把旧契约代码取出来跑探针 | 二手证据，只说明「旧版本确实有缺陷」，不能证明当时是先写测试 |

### 5.1 实现当时的真实 RED（一手）

完整原文（命令 + 输出 + 每次的会话时间戳，共 19 次失败运行）存
`tmp/local-loop/ticket-02/red-live/red-live-extract.md`，由转录
`C:/Users/asus/.claude/projects/D--Halcon-MCP/d80842bb-8b18-4b66-92e6-06f529dbfef4.jsonl`
中「命令含 `pytest` 的 tool_use」与「含 `FAILED` 的 tool_result」配对提取，未改写。

| 切片 | 测试 | 首次真实 RED（+08:00） | 原始现象 |
|---|---|---|---|
| S1 严格布尔 | `test_verified_accepts_only_strict_booleans` | 2026-10-25T03:50:18 | `Failed: DID NOT RAISE ExperimentError`（字符串 `"false"` 被读成真） |
| S2 审核证据块 | `test_golden_review_block_roundtrips_with_fingerprint` 等 4 项 | 2026-10-25T03:52:48 | 4 failed：`DID NOT RAISE` / 无 `purpose`·`review` 概念 |
| S3 判定分支 | `test_bare_verified_true_without_review_is_unverified` 等 3 项 | 2026-10-25T03:54:05 | `AttributeError: 'Verdict' object has no attribute 'acceptance'` |
| S4 写入门禁 | `test_build_golden_mark_verified_without_review_is_rejected` 等 | 2026-10-25T04:00:41 | `TypeError: build_golden() got an unexpected keyword argument 'purpose'` |
| S5 回执披露 | `test_sweep_discloses_golden_purpose_and_review` 等 3 项 | 2026-10-25T04:02:32 | `KeyError: 'golden'` |
| S6 公开 MCP | `test_mcp_sweep_*` / `test_mcp_compare_*` | 2026-10-25T04:10:56 → 04:11:05 | `ModuleNotFoundError: halcon_mcp.mcp`（测试自身笔误）→ 修正后 `KeyError: 'field'`（字段级诊断缺失） |
| S7 图像身份 | `test_precision_requires_same_source_image` 等 3 项 | 2026-10-25T04:47:43 | `assert 'unverified' == 'precision'`（未核同图就给 precision） |

同一次全量运行还暴露过 `test_check_gate.py` 的 mypy 断言失败（04:06:06），属实现引入的
真实回归，已修。另有若干次失败是测试自身写错（导入路径、fixture SHA 不一致），也在上表
如实保留，没有只挑「好看的」失败。

### 5.2 事后基线复现（二手，仅作根因说明）

用 `git show d62f19e:src/halcon_mcp/runtime/experiment_contract.py` 复现，输出存
`tmp/local-loop/ticket-02/red-baseline/red-probe.txt`（生成于 04:12–04:13，**在实现期间**
作为规格自查使用）：

```
BASELINE d62f19e (RED evidence, documented as needed by ticket #2)
  string 'false' -> parsed verified = True
  verdict = pass | has acceptance field: False
  bare true (no review evidence) verdict = pass | has acceptance field: False
  has GOLDEN_PURPOSE constants: False
  has GoldenReview: False
  has annotation_fingerprint: False
```

这是 R2 的根因说明：`bool(raw.get("verified", False))` 把字符串 `"false"` 读成 `True`，
并直接参与 `pass` 判定。它是**复现脚本的结论**，不是「当时先写测试」的记录——后者见 5.1。

### 5.3 关于「每个切片一个测试」

5.1 的 RED 是分批推进的（每批 1–4 个测试后即跑），不是「先写完所有测试再实现」；
但也不是严格的一次仅一个测试。这一点如实记录，不宣称更细的粒度。

---

## 6. 验收条件逐条对照（Issue #2）

### AC1 审核字段与兼容策略；verified 严格布尔，各类型逐项回执

- 字段：`verified`（严格布尔）、`purpose`、`review.{reviewer, reviewed_at, method, annotation_sha256, record?}`；schema v2，v1 仍可读。
- 逐项回执（契约层表驱动测试 `test_verified_accepts_only_strict_booleans`）：

| 输入 | 结果 |
|---|---|
| `true` / `false` | 原值，正常解析 |
| 缺字段 | `False`（等价未审核，兼容旧文件） |
| `"false"` / `"true"` | `golden_invalid`，`field=verified`，`expected=boolean` |
| `null` | 同上（显式 null 不当作缺字段） |
| `0` / `1` / `0.0` | 同上 |
| `[]` / `{...}` | 同上 |

状态：**PASS**

### AC2 独立审核人、带时区时间、方法、实际标注指纹及关联核验

- `reviewed_at` 用 `datetime.fromisoformat` 解析并要求 `tzinfo is not None`；无时区 → `golden_invalid`（`field=review.reviewed_at`）。
- `annotation_sha256` 由 `annotation_fingerprint(shapes)` 对**实际标注**（index/area/质心/bbox/游程/是否降级）排序后规范化 JSON 取 SHA-256；与声明不符 → `golden_review_mismatch`（`field=review.annotation_sha256`，`expected=` 实际指纹）。
- `review.record` 可选；正式精度要求有记录关联（写入时由 `_verification_note` 与文档说明）。
- 测试：`test_golden_review_block_roundtrips_with_fingerprint`、`test_golden_rejects_review_fingerprint_mismatch`、`test_golden_rejects_review_time_without_timezone`。

状态：**PASS**（机制与门禁）；**真实人工审核记录 UNVERIFIED**（由用户执行）。

### AC3 缺证据 UNVERIFIED、类型错误结构化、字符串 false 与审核人缺失的既有探针得到正确处理

- 缺证据（`verified=true` 但 review 不全）：`verdict=not_evaluated`、`acceptance=unverified`、`selection_basis=unverified`，并逐项列出 `missing_review_fields`；空间比较结果**保留**（不假装没比较过）。
- 类型错误：`golden_invalid` + `field/expected/actual`。
- 既有探针：字符串 `"false"` → 结构化错误（不再 pass）；`build_golden(mark_verified=true)` 缺审核人 → `golden_review_incomplete` 且**不落盘**。
- 真实 MCP 证据：S5 / S6 / S2（§7）。

状态：**PASS**

### AC4 候选 / 机制测试 / 正式验收分别披露来源、用途与结论条件；布尔 true 单独出现也核验证据

- `purpose ∈ {candidate, mechanism_test, formal_review}`；`acceptance ∈ {precision, mechanism_test, unverified, exploration}`，与 `verdict` 解耦；`image_identity ∈ {matched, unverified, conflict}` 独立披露。
- 三种用途在 `golden` 证据块、`entries[].acceptance`、`selection.acceptance` 与 `sweep.json` 落盘处一致披露。
- `verified=true` 单独出现（无 review）→ `unverified`，而非 pass。
- `purpose=candidate` 即使带齐审核证据也只给 `exploration`；sweep 的整体结论与逐条判定同序分支，不会比条目标更宽松。
- 测试：`test_mechanism_test_golden_reports_mechanism_acceptance`、`test_bare_verified_true_without_review_is_unverified`、`test_sweep_discloses_golden_purpose_and_review`、`test_golden_with_candidate_purpose_never_yields_precision`、`test_sweep_with_candidate_purpose_stays_exploration`。

状态：**PASS**

### AC4b 正式精度必须同图（ADR-0005 决策 1，本票只守「未知/冲突不升级」）

- `_image_identity()` 比对运行 `image_sha256` 与 Golden `source_image_sha256`：任一侧为空 → `unverified`；两侧都有但不同 → `conflict`；一致 → `matched`。
- 非机制用途下 `identity != matched` → `verdict=not_evaluated`、`acceptance=unverified`，几何比较结果仍保留。
- `entries[].image_identity` 与 `Verdict.image_identity` 同步落盘；`selection.acceptance` 不高于条目层。
- 测试：`test_precision_requires_same_source_image`、`test_missing_image_identity_degrades_precision_to_unverified`、`test_conflicting_image_identity_degrades_precision`、`test_sweep_degrades_overall_acceptance_when_image_identity_missing`；真实 MCP 探针 S4b / S4c。

状态：**PASS**（#3 的完整身份映射与多图输入仍留待后续票，本票不声称覆盖）

### AC5 公开 MCP sweep/compare 验证序列化、请求校验、评价与落盘证据；真实 HALCON 回归留证

- 真实 MCP stdio 客户端 11 条断言全 PASS（§7），含「回执与 `sweep.json` 落盘一致」比对。
- 真实 HALCON 回归：pytest HALCON 子集 95 项、`e2e_m9/m10/m11/m12` 全绿（§8）。

状态：**PASS**

### AC6 交付与编排方式（按用户最新授权，非旧 A/B 方案）

实际发生的安排，逐项可证：

1. **一个全新的 Claude Code 开发会话**完成全部产品实现、测试与提交
   （Orca dispatch `ctx_7af63da29234`，2026-10-25）。
2. **`implement` 技能内部触发 `code-review`**，并行发起 **Standards + Spec 两个审查
   subagent**（同一轮内相隔 5–9 s 同时启动，各自独立上下文），共两轮；真实 subagent ID、
   起止时间、比较提交与原文见 `tmp/local-loop/ticket-02/review-invocation-index.md`。
3. **证据结算走 Codex**：本票以真实 MCP stdio、HALCON e2e、`check.sh` 落盘证据结算，
   不另起 Orca B Worker，也**不等待 B**。
4. 审查发现项由本会话负责返修并复验（`88a5e0e` → `2e4b1d9` → `1a4afbb`），
   返修后重跑全部门禁与真实回归（§8、§10.3）。

状态：**按新方案已落实**。旧的「结算后新的独立 B 验收」不再适用，本报告不代任何
第三方作验收结论；真实人工 Golden 审核仍由用户本人执行（K1 保持 UNVERIFIED）。

---

## 7. 真实 MCP stdio 验收（主入口）

脚本：`tmp/local-loop/ticket-02/mcp_stdio_acceptance.py`（走公开 MCP 客户端，不调内部函数）

```sh
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe \
    tmp/local-loop/ticket-02/mcp_stdio_acceptance.py \
    --workdir tmp/local-loop/ticket-02/stdio-final \
    --json tmp/local-loop/ticket-02/stdio-final/stdio-acceptance.json
```

- 退出码：`0`；`source_commit=b45d7182930414493b407f535a636af3f317a84c`
- 起止：`2026-10-25T05:49:22+08:00` → `2026-10-25T05:49:26+08:00`
- 服务端进程：`python -m halcon_mcp.cli.main --home <workdir>/home runtime serve --allow-root "D:/Halcon MCP" --runtime-python .venv-runtime/Scripts/python.exe --runs-dir <workdir>/runs`
- HALCON：24.11；原图 SHA-256 `e18532cf…d54506`，脚本 SHA-256 `0176a170…bfdca`（与 §2 一致）

| 断言 | 结果 | 关键证据 |
|---|---|---|
| S0 initialize / S0b 十一工具 | PASS | `server=halcon-runtime version=0.1.0`，工具名 11 个 |
| S1 build_golden 候选 | PASS | `count=16 verified=False purpose=candidate`，落盘 sha `db9c12463c4a…` |
| S2 mark_verified 缺证据 | PASS | `golden_review_incomplete`，`missing_review_fields=[reviewer, reviewed_at, method, annotation_sha256]`，目标文件**不存在** |
| S3 指纹不符 | PASS | `golden_review_mismatch`，`field=review.annotation_sha256`，目标文件**不存在** |
| S4 sweep + 正式审核 Golden | PASS | `verdict=pass acceptance=precision`，`disk_consistent=True` |
| S4b 同图身份核对 | PASS | `entries[0].image_identity=matched`，`sweep.json` 落盘同为 `matched` |
| S4c 来源原图冲突 | PASS | `image_identity=conflict`，`acceptance=unverified`，`selection.acceptance=unverified`，`geometry` 仍在 |
| S5 bare verified=true | PASS | `verdict=not_evaluated acceptance=unverified`，`geometry` 仍在 |
| S6 verified="false" | PASS | `golden_invalid field=verified expected=boolean actual='false'`，证据目录**未创建** |
| S7 compare_runs | PASS | `summary.acceptance=precision`，两个 run 均 `acceptance=precision` |

汇总：`PASS 11 / FAIL 0`。

产物：`tmp/local-loop/ticket-02/stdio-final/`（`candidate.json`、`formal.json`、
`review.json`、`other_source.json`、`mcp-calls.json`（全部请求/响应）、
`sweep/…/sweep.json`、`sweep-conflict/…/sweep.json`、`runs/…`）。

> 说明：S4 的「正式审核」块是**机制演示**（reviewer 标注为 `acceptance-probe（机制演示，非人工审核）`），
> 用于验证证据链与判定联动；它**不是**用户的人工审核，也不构成任何精度验收结论。

---

## 8. 命令、退出码与真实 HALCON 回归

| 命令 | 退出码 | 结果 |
|---|---|---|
| `bash scripts/check.sh`（最终 HEAD=`b45d718`） | 0 | `ALL CHECKS PASSED`（deps / ruff / mypy / gate-self-test / pytest / mcp-sdk / cli）；其中 pytest 段 `664 passed, 6 skipped`，另有 gate-self-test 单独跑 `test_check_gate.py` 的 8 项 |
| `.venv/Scripts/python.exe -m pytest -q` | 0 | `672 passed, 6 skipped`（6 skip 均为 HALCON 缺失时跳过；672 = 664 + gate 的 8 项） |
| `PYTHONPATH=.venv-runtime/Lib/site-packages pytest tests/test_runtime_experiment_halcon.py tests/test_runtime_halcon.py tests/test_runtime_viewport_halcon.py tests/test_runtime_worker.py tests/test_runtime_probes.py` | 0 | `95 passed` |
| `.venv-runtime ... scripts/e2e_m12_experiment.py` | 0 | `PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1`（UNVERIFIED 即「Golden 独立审核」） |
| `.venv-runtime ... scripts/e2e_m11_viewport.py` | 0 | `PASS 38 / FAIL 0 / UNVERIFIED 1`（与基线相同的 T11-V8 项） |
| `.venv-runtime ... scripts/e2e_m10_inspector.py` | 0 | `PASS 51 / FAIL 0` |
| `.venv-runtime ... scripts/e2e_m9_runtime.py` | 0 | `PASS 20 / FAIL 0` |
| CLI `runtime golden … --mark-verified`（无 review） | 1 | `golden_review_incomplete`，`missing_review_fields` 含 `record`；目标文件**不存在** |
| CLI `runtime golden … --output`（候选） | 0 | `verified=false purpose=candidate`，`verification_note` 说明只能作探索依据 |
| CLI `runtime golden … --purpose formal_review --mark-verified --review-json …` | 0 | `verified=true purpose=formal_review`，审核块完整写回 |

日志：`tmp/local-loop/ticket-02/{check-sh-r3.txt, pytest-full-r3.txt, pytest-halcon-r3.txt, e2e-m12-r3-log.txt, regress-r3-m9_runtime.txt, regress-r3-m10_inspector.txt, regress-r3-m11_viewport.txt, cli-candidate.json, cli-reject.json, cli-formal.json}`。

原图/脚本只读性：`e2e_m12` 的 `T12-4b/c/d` 断言整轮前后 SHA-256 逐字节不变（PASS）。

---

## 9. 失败路径覆盖（逐项）

| 路径 | 输入 | 期望 | 覆盖位置 |
|---|---|---|---|
| 字符串 `"false"` | `verified="false"` | `golden_invalid` + `field/expected/actual` | 契约测试 + MCP S6 |
| 字符串 `"true"` | 同上 | 同上 | 契约测试 |
| `null` | `verified=null` | 同上（不当作缺字段） | 契约测试 |
| 数值/容器 | `0/1/0.0/[]/{}` | 同上 | 契约测试 |
| 缺字段 | 无 `verified` | `False`，走 exploration | 契约测试 |
| 缺审核证据（读取） | `verified=true` 无 `review` | `unverified` + `missing_review_fields` | 契约 + MCP S5 |
| 缺审核证据（写入） | `mark_verified=true` 无 review | `golden_review_incomplete`，不落盘 | 工具测试 + MCP S2 |
| 审核人缺失（部分证据） | 有 time/method 无 reviewer | 同上，`missing_review_fields=[reviewer]` | 工具测试 |
| 指纹冲突 | `annotation_sha256` 不匹配 | `golden_review_mismatch`，不落盘 | 契约 + MCP S3 |
| 时间无时区 | `reviewed_at` 无 tz | `golden_invalid`，`field=review.reviewed_at` | 契约测试 |
| 未知用途 | `purpose="looks-good"` | `golden_invalid`，`field=purpose` | 契约测试 |
| 证据类型错误 | `review.reviewer` 非字符串 | `golden_invalid`，`field=review.reviewer` | 契约测试 |
| 审核证据块类型错误 | `review=[]` | `golden_invalid`，`field=review` | 实现路径（`review_from_dict` / `build_golden`） |
| schema 版本不支持 | `schema_version=3` | `golden_invalid`，`field=schema_version`，`expected="1/2"`，`actual=3` | 契约测试 |
| 图像身份缺失 | Golden 无 `source_image_sha256` | `image_identity=unverified`，`acceptance=unverified` | 契约 + sweep 测试 + MCP |
| 图像身份冲突 | 两侧 SHA-256 不同 | `image_identity=conflict`，`acceptance=unverified`，`verdict=not_evaluated` | 契约测试 + MCP S4c |
| `verified: null` 的诊断保留 | `verified=null` | 结构化错误中 `actual` 字段为 `null`（不被当作缺字段） | 契约 + `_error_from_exception` 单测 |
| `verified_by` 与审核人冲突（读取） | 手工编辑的文件 | `golden_invalid`，`field=verified_by` | 契约测试 |
| schema_version 类型错误 | `"2"` / `2.0` / `null` / `true` / 容器 | `golden_invalid`，`field=schema_version`，`expected="integer"` | 契约测试（参数化） |
| 多图输入归属不明 | 运行有 2 个输入哈希 | `image_sha256=""` → `image_identity=unverified` | 契约 + sweep 测试 |
| 运行失败（无计数） | status=timeout，count=null | `not_evaluated`，仍披露真实 `golden_purpose`，`image_identity=not_applicable` | 契约测试 |
| 整批全部失败 | 正式审核 Golden + 全 timeout | `selection.acceptance=exploration`（不是 precision） | sweep 测试 |
| 同批身份混合 | 一个候选匹配、一个缺哈希 | 整批 `selection.acceptance=unverified` | sweep 测试 |

---

## 10. 双轴内部审查（/code-review）

- 固定比较点：`d62f19eac1162682b3b5dd7471314d90d1f22697...HEAD`（三点 diff）
- 调用：`Skill(code-review)` 于 **2026-10-25T04:31:15 (+08:00)** 实际加载，参数为
  `d62f19eac1162682b3b5dd7471314d90d1f22697`；随后按技能定义**并行**发起两个审查 subagent。
- 两轮共 4 个 subagent，真实 ID 与生命周期：

| 轮次 | 轴 | 发起（+08:00） | 返回（+08:00） | agentId | 审查时 HEAD |
|---|---|---|---|---|---|
| 一 | Standards | 04:31:36 | 04:46:25 | `adf4202040acb3c10` | `72c04f1` |
| 一 | Spec | 04:31:36 | 04:36:41 | `ab6dedad9161558c8` | `72c04f1` |
| 二 | Standards | 05:13:37 | 05:24:43 | `abfbd11204295890a` | `2e4b1d9` |
| 二 | Spec | 05:13:46 | 05:19:47 | `ab53900d440cc140a` | `2e4b1d9` |

- **第二轮没有再调用 `Skill(code-review)`**，而是沿用同一技能的双轴口径直接并行发起两个
  `Agent`；此处如实记录，不宣称调用过两次技能。
- 原始报告（**逐字原文**，含 hand-back 外层框）：
  `tmp/local-loop/ticket-02/review-raw/r1-standards-adf4202040acb3c10.md`、
  `r1-spec-ab6dedad9161558c8.md`、`r2-standards-abfbd11204295890a.md`、
  `r2-spec-ab53900d440cc140a.md`
- 本 Worker 的人工归纳（早前生成，时间字段曾为占位）：`review-standards-r2.md`、`review-spec-r2.md`；
  真实时间以上表与 `review-invocation-index.md` 为准。

### 10.1 Standards 轴（第一轮 → 第二轮）

| 一审发现 | 处理 |
|---|---|
| `evaluate_against_golden` 不比对图像身份却给 `precision` | 已加 `_image_identity` 门禁 + `Verdict.image_identity` 披露 |
| `_error_from_exception` 丢弃 `actual=None` | 已改用 `"actual" in vars(exc)`，显式 null 不再被当缺字段 |
| schema_version 报错文案与实际接受范围不符 | 文案改为「接受 1/2」并带 `field/expected/actual` |
| `_selection_story` 与判定层分支不一致（candidate） | 已补 candidate 分支；二轮又改为按条目层结论汇总 |
| `compare_runs` 中 `if not loaded` 死代码 | 已删除 |
| 三处 `"candidate"` 字面量 | 改为引用契约常量（tools / server 默认值、CLI choices） |
| 同义反复断言（用被测函数算期望） | 新增手写规范 JSON 复算指纹的独立测试 |
| 文档 CLI 示例多余反斜杠 | 已修正；二轮又补上缺失的 `record` |

第二轮新增发现与返修（全部已修并复验）：

| 二轮发现 | 返修 |
|---|---|
| `image_sha256` 取 `inputs[]` 第一项，多图脚本会比对错图 | 新增 `_single_input_sha()`：唯一输入才取，多个则置空并降级 `unverified` |
| ADR-0005 决策 4（冲突返回明确错误）被实现为降级、文档未回写 | 在 `docs/runtime-mcp-interface.md` 明确标注本票只守「不升级为 precision」，强语义属 #3 |
| `count` 为空早退时 `golden_purpose` 回落 candidate | 已改为披露真实用途，并加测试 |
| HEAD 仍 `int(version)`，null/字符串抛 TypeError | 严格整数校验（拒绝 `true`/字符串/浮点/null/容器），参数化测试覆盖 |
| `_selection_story` 只认 unverified，漏条目层 exploration | 改为「任一条目 unverified → 整批 unverified；无 precision 条目 → exploration」，加两个测试 |
| CLI 两个包装函数属 Middle Man | 合并为 `_golden_purpose_choices()` 一个函数 |
| `_verification_note(golden: Any)` 绕 mypy | 改为 `Golden` 类型 + `TYPE_CHECKING` 导入 |
| 文档称「`acceptance` 与 `basis` 同值域」不实 | 改为说明二者非一一对应，并写清整批汇总规则 |
| `docs/agents/domain.md` 要求术语一致，GLOSSARY 缺新术语 | **未改**：`GLOSSARY.md` 是他人未跟踪材料，任务书禁止收入本票提交，已在风险项与协调者消息中提示 |

### 10.2 Spec 轴（第二轮）

| 发现 | 处理 |
|---|---|
| 父规格「保存实际使用的 Golden」只做一半：证据块无文件路径/指纹 | 新增 `golden_source={path,sha256}`（内联为 `null`），sweep/compare 一致落盘，加 2 个测试 |
| `verified_by` 与 `review.reviewer` 冲突仅写入侧校验 | 读取侧 `golden_from_dict` 同样报 `golden_invalid`（`field=verified_by`），加测试 |
| `purpose=mechanism_test` 跳过审核门禁但 evidence_block 仍列四项缺失，自相矛盾 | `required_review_fields` 对机制用途返回空；证据块与 `acceptance` 一致，加测试 |
| 无 Golden/无几何的 `Verdict` 报 `image_identity="unverified"`，易误读为核验失败 | 新增 `IDENTITY_NOT_APPLICABLE`（无 Golden / 未审核 / 无几何 / 候选用途），加测试 |
| `schema_version` 类型不设防 | 同 Standards 二轮第 4 项，已修 |
| 图像身份三态属父规格 T04/#3，疑为范围蔓延 | **保留但收敛边界**：本票只做「未知/冲突不升级为 precision」，完整映射与冲突错误留给 #3；报告与文档均已标注。判定理由：不做这一步，#2 的 `precision` 会直接违背 ADR-0005 决策 1 |
| 「独立审核人」只是自由文本，缺独立性核验 | **未改**（不在 #2 AC 内；独立性由用户本人担任审核人与 ADR-0005 的规则约束，本票不虚构核验机制），列入风险 |
| AC5 真实证据在未跟踪的 `tmp/` 下，未进提交 | **按任务书保留**：`tmp/` 被 `.gitignore` 排除，且禁止把验收材料混入本票提交；证据路径在报告 §12 索引 |

### 10.3 返修后复验

| 项 | 结果 |
|---|---|
| `bash scripts/check.sh`（HEAD=`b45d718`） | exit 0，`ALL CHECKS PASSED`（`tmp/local-loop/ticket-02/check-sh-final.txt`） |
| 全量 pytest | `672 passed, 6 skipped`；check.sh 内为 `664 passed`（不含 gate 文件） |
| HALCON pytest 子集 | `95 passed`（`pytest-halcon-final.txt`，HEAD=`b45d718`） |
| 真实 MCP stdio 验收 | `PASS 11 / FAIL 0`（`stdio-final`，`source_commit=b45d718`） |
| e2e M9/M10/M11/M12 | 20 / 51 / 38 / 32 PASS，0 FAIL |

---

## 11. 风险与遗留

1. **真实人工审核未做**：`review` 的真实内容只能由用户逐枚核对后填写；本票任何位置都没有代签或伪造审核。K1 因此保持 UNVERIFIED。
2. **`acceptance` 是新增公开字段**：已在 `docs/runtime-mcp-interface.md` 记录；旧客户端忽略未知字段即可兼容，`verdict` 语义未变（`pass` / `geometry_failed` / `not_evaluated` 仍是原三值）。
3. **`selection.basis` 新增取值 `unverified`**：旧调用方若做穷举判断需兼容；已在文档表中列出。
4. **schema v2 写入、v1 读取**：写出的 Golden 带 `schema_version: 2`；仍读 v1（兼容），不写回 v1。
5. **`annotation_fingerprint` 口径**：含游程与 `reduced` 标志，因此「同一几何但游程被截断」会得到不同指纹——这是有意的（降级几何不是同一份标注）。
6. **图像身份门禁只在本票边界内**：本票只保证「缺身份 / 身份冲突不升级为 precision」；完整的身份映射、多图输入与冲突错误回执属 #3，未在本次实现范围内，也不声称覆盖。
7. **项目外只读浅克隆已不存在**：为核验上游 `tdd` 来源，曾在 Git Bash 的 `/tmp/matt-skills-probe`
   （`cygpath -w /tmp` = `C:\Users\asus\AppData\Local\Temp`）做过 `git clone --depth 1 --filter=blob:none
   --no-checkout`，属项目外落盘偏离。本轮核验（2026-10-25T06:03 +08:00）该目录与
   `C:/tmp/matt-skills-probe` 均**已不存在**；不是本 Worker 本轮删除的，**未观察到谁清理**（UNVERIFIED）。
   前一轮报告写的「保留待确认后清理」已过期，此处更正。

---

## 12. 证据索引

| 内容 | 路径 |
|---|---|
| 脏文件基线快照 | `tmp/local-loop/ticket-02/baseline-status.txt` |
| RED 基线复现 | `tmp/local-loop/ticket-02/red-baseline/red-probe.txt` |
| 真实 MCP stdio 验收（最终 HEAD=`b45d718`） | `tmp/local-loop/ticket-02/stdio-final/`、`stdio-final-log.txt`（历史：`stdio-r4/`、`stdio-r3/`） |
| 真实 MCP stdio 验收（历史轮次） | `tmp/local-loop/ticket-02/stdio/`、`stdio-post-commit/`、`stdio-fix/` |
| 全量门禁（最终） | `tmp/local-loop/ticket-02/check-sh-final.txt`（历史：`check-sh-r4.txt` / `check-sh-r3.txt`） |
| 全量 pytest（最终） | 见 `check-sh-final.txt` 的 pytest 段；历史 `pytest-full-r3.txt` / `pytest-full-r4.txt` |
| HALCON pytest 子集（最终） | `tmp/local-loop/ticket-02/pytest-halcon-final.txt`（历史：`pytest-halcon-r4.txt` 等） |
| M9/M10/M11/M12 回归（最终） | `tmp/local-loop/ticket-02/regress-final-m9_runtime.txt` / `regress-final-m10_inspector.txt` / `regress-final-m11_viewport.txt` / `e2e-m12-final.txt` |
| CLI 证据 | `tmp/local-loop/ticket-02/cli-candidate.json` / `cli-reject.json` / `cli-formal.json` |
| 实现当时的真实 RED（一手） | `tmp/local-loop/ticket-02/red-live/red-live-extract.md` |
| 事后基线复现（二手） | `tmp/local-loop/ticket-02/red-baseline/red-probe.txt` |
| 双轴审查：调用与返修索引 | `tmp/local-loop/ticket-02/review-invocation-index.md` |
| 双轴审查：四份逐字原文 | `tmp/local-loop/ticket-02/review-raw/{r1-standards-adf4202040acb3c10, r1-spec-ab6dedad9161558c8, r2-standards-abfbd11204295890a, r2-spec-ab53900d440cc140a}.md` |
| 双轴审查：人工归纳（占位时间已补真实来源） | `tmp/local-loop/ticket-02/review-standards-r2.md` / `review-spec-r2.md` |
| 协调者消息原文（自转录恢复，含截断标注） | `tmp/local-loop/ticket-02/orca-messages-ticket02.md` |
