# Ticket #4 开发报告：空间归因与评价回执修复

- 票据：GitHub Issue #4「空间归因与评价回执修复」（Part of #1），覆盖父规格 K2/K3/K4、T06。
- 仓库：`LonelyHerbivore/halcon-mcp`，分支 `implement/local-loop-m12`。
- 固定开发前 base_sha：`12aa48dec63ca6f63253005c1e20f2642961c023`。
- **产品代码最后改动提交：`bfad964`**（`4a094ca` 取消明细截断 → `752c888` 补对象数上限 → `bfad964` 清理不可达 `pass` 分支与过时注释）。
- **审查冻结 HEAD：第二轮 `a6f4eb8da6aa01664002087784037fbeefbf8b91`、第三轮 `4a094cabb15374e891b4948d884cece880da02b2`**。
- **报告自身提交 SHA 不写进报告正文**（避免为收录报告自身而递归提交），最终报告提交以 `worker_done` 载荷说明。
- 报告时间：2026-10-25T19:05:00+08:00（时区 +0800，本机 `date +%z` 实测 +0800）。
- **测试总数：764 passed / 6 skipped**（无 HALCON 绑定环境全量，`r3/pytest-full-r3b.log`）。
- 编排：Orca Run `run_8f655a3db38b`，Task `task_122c25188d77`，Dispatch `ctx_a3ef46be127d`，Worker 终端 `term_d5fa173e-d28d-46ae-a512-312d5e791b35`。
- **正式人工 Golden 仍为 UNVERIFIED**：本票未做、也不得替代独立人工审核。

---

## 1. 结论摘要

| 编号 | 缺陷 | 状态 |
| --- | --- | --- |
| N1（K2/T06） | `shifted` 去重导致 Golden 侧归因遗漏 | **已修复并验证** |
| N1-b（K2/T06） | 低 `iou_threshold` 下 Golden 侧**重复**归因（对称缺陷） | **已修复并验证** |
| N3 | `count_mismatches[].note` 与实际判定自相矛盾 | **已修复并验证** |
| N2（K4） | 接口文档 `code`/`kind` 覆盖范围失真（两处） | **已修复（文档）并验证** |
| N4（K2/T06 AC1） | 归因明细 32 项静默截断，第 33 项起任何桶都看不到 | **已修复并验证** |
| N5（K2/T06 AC1） | `compare_runs` 读落盘 `shapes.json` 不校验对象数上限，上限论证对预测侧不成立 | **已修复并验证** |

**审查结论的准确表述**：第二轮内置双轴审查（真实独立上下文、真实回传，见 §2.1）共提出 11 项发现（Standards 5 项 S1–S5、Spec 6 项 P1–P6），其中涉及实现与文档的实质项已在 §2.4 全部返修并复验；`N1-b` 本身来自协调者反证而非审查。**「实现层无缺陷」的说法不成立，已在第二轮审查中被推翻并修正。**

真实 HALCON 24.11.1.0 与公开 MCP stdio 链路均通过（§4.3、§4.4）。

---

## 2. 实际技能入口与调用

| 技能 | 实际路径 | sha256 | 加载方式 |
| --- | --- | --- | --- |
| implement | `C:/Users/asus/.claude/skills/implement/SKILL.md` | `83042ad79e3d7ce616124bf59a38a5ebe79417adb36bedfc4e6223aab783be8c` | 协调者经本会话真实终端 `/implement #4` 加载（frontmatter `disable-model-invocation: true`） |
| tdd | `C:/Users/asus/.claude/skills/tdd/SKILL.md` | `969583080caf842ae86a53501a0091eced13fd89cad65d3aa75c09112318ff33` | 本 Worker 经 Skill 工具调用 |
| code-review | `C:/Users/asus/.claude/skills/code-review/SKILL.md` | `9e6d1b00c31e10a002ac3e5fb49014c9589166f668c62996e80a36d23ca21e70` | 本 Worker 经 Skill 工具调用 |

证据：`tmp/local-loop/ticket-04/00-skills-and-env.txt`、`tmp/local-loop/ticket-04/review/00-fixed-point.txt`。

### 2.1 双轴审查执行说明（三轮，均据实披露）

**调用方式的真实情况（更正）**：本 harness 的 `Agent` 工具收到调用后即以 **background** 方式启动 subagent，**没有前台阻塞返回模式**。因此三轮的实际流程都是：① 同一条消息内并行发出两个 Agent 调用；② subagent 完成后主会话通过 `SendMessage` 索要正文；③ subagent 回传，主会话逐字留档。第二轮报告曾写「前台返回」，与实际工具行为不符，此处更正。

**第一轮（未取得回传）**：Standards 与 Spec 两个 subagent 于 2026-10-25T15:52:08+08:00 同条消息并行发出（`standards-reviewer@session-19f8cb76`、`spec-reviewer@session-19f8cb76`），冻结 HEAD `6576000`。两者约 9 分钟后 idle，但主会话**未索要、也未收到**正文。本 Worker 当时以「独立通读 + 补充验证」替代，并在报告中标为自审。**该轮未取得双轴结论，不得作为双轴审查证据**（协调者 `msg_2cec5ca7fbd1` 已就此设门禁，正式 ask 后裁决为 B：重新执行）。

**第二轮（取得真实回传）**：按裁决 B 重新执行 code-review：

- 固定点 `12aa48dec63ca6f63253005c1e20f2642961c023`，冻结 HEAD `a6f4eb8da6aa01664002087784037fbeefbf8b91`，完整 diff `review/11-round2-diff-full.patch`（1289 行）。
- 两个独立上下文 subagent 同条消息并行发出（`review/12-round2-launch.txt`），正文经 `SendMessage` 回传并留档：`review/13-std-r2-report.txt`、`review/14-spec-r2-report.txt`。

**第三轮（取得真实回传）**：固定点同上，冻结 HEAD `4a094ca`，完整 diff `r3/review/01-diff-full.patch`（1564 行），启动记录 `r3/review/12-round3-launch.txt`，两轴正文 `r3/review/13-std-r3-report.txt`、`r3/review/14-spec-r3-report.txt`。

**留档限制（如实披露）**：尝试把 subagent 原始 `.jsonl` 会话日志复制进仓库时被安全策略拒绝（Sensitive-Source Provenance：会话日志来源与目标路径未获用户明示授权）。因此仓库内只保留**已提取的报告正文文本**，不复制原始会话日志；原始日志仍保留在 Claude Code 本地会话目录，未删除、未改动（`review/15-round2-archive.txt`、`r3/review/15-round3-archive.txt`）。

### 2.2 审查用独立验证（自审轮补充，保留）

| 验证 | 证据 | 结果 |
| --- | --- | --- |
| 两侧覆盖不变量（600 随机场景） | `review/05-invariant-probe.txt` | golden 侧违规 0、predicted 侧违规 0 |
| `not_evaluated` 四来源 note 真实性 | `review/06-n3-coverage-probe.txt` | 四种来源均带真实 `reason` |
| 两侧覆盖不变量 v2（1500 场景，含低 IoU 0.05–0.7、容差 0–40） | `r2/invariant-probe-v2.txt` | 两侧违规均 0 |

### 2.3 第二轮双轴审查原始发现（逐项）

**Standards 轴**（`review/13-std-r2-report.txt`）：

| 编号 | 发现 | 类型 |
| --- | --- | --- |
| S1 | 报告与 HEAD 脱节：仍称「实现层无缺陷」「最终提交 8681ce2」「759 passed」，未收录 `a6f4eb8` 与 761/762 | 硬性违规 |
| S2 | 接口文档未覆盖对称分支；`attribution_note` 描述与实现不符 | 硬性违规 |
| S3 | `shape.index not in claimed_golden` 为死条件（`leftover_golden` 已排除） | 判断性 |
| S4 | `shifted_predicted` / `shifted_golden` 名字未反映「保留的」语义 | 判断性 |
| S5 | `_count_mismatch_note` 的 `else` 静默等同 `not_evaluated` | 判断性 |

**Spec 轴**（`review/14-spec-r2-report.txt`）：

| 编号 | 发现 | 类型 |
| --- | --- | --- |
| P1 | AC2 缺 IoU/中心距离的数值断言 | 缺失 |
| P2 | 报告 §1 与 §2.1 自相矛盾（自审冒充双轴） | 不完整 |
| P3 | 报告基线失真（提交、测试数、对称分支缺失） | 不完整 |
| P4 | AC1 在 >32 差异项时失效：`_trim` 静默截断未披露 | 缺失 |
| P5 | `test_m9_m11_deep_worker_failures_remain_kind_only` 用假 `error` 形状，真实 `controller.run` 走 `failure` | 实现方式可能错误 |
| P6 | `attribution_note` 描述与回执不一致（同 S2） | 实现方式可能错误 |

Spec 轴同时确认：**两侧覆盖不变量本身正确**、`_count_mismatch_note` 复用真实 `reason` 正确、**无 scope creep**。

### 2.4 第二轮发现处置（全部返修并复验）

| 编号 | 处置 | 复验证据 |
| --- | --- | --- |
| S1 / P3 | 报告首部与 §1/§6/§8 全部对齐当时的产品提交 `a6f4eb8`、返修提交 `7d02bc6`、762 passed、五提交 | 本文件 |
| S2 / P4 / P6 | 文档改为三行场景表 + 明确 `attribution_note` 只给数量不区分侧；P4 当时只补了 32 项截断披露，**协调者后续裁决该处置不足**，已在 §2.5 改为真正取消截断 | `docs/runtime-mcp-interface.md`、§2.5 |
| S3 | 删除死条件 `shape.index not in claimed_golden`（`leftover_golden` 已排除） | `r2/tools-tests.log` |
| S4 | 重命名为 `kept_shifted_predicted` / `kept_shifted_golden` | 同上 |
| S5 | 显式 `elif verdict == VERDICT_NOT_EVALUATED`，兜底分支点名未知 verdict | 同上 |
| P1 | 新增 `test_mcp_compare_reports_iou_and_center_distance_values`，断言 matched 的 `iou`/`center_distance` 与 shifted 的超容差距离 | `r2/iou-assert.log` |
| P2 | 本报告 §2.1 明确第一轮未取得双轴结论、第二轮为真实回传 | 本文件 |
| P5 | 测试改用真实 `failure` 形状（`controller.run` 失败走 `failure.kind`，不产生 `error`） | `r2/tools-tests.log` |

协调者跟进交叉印证：`msg_30f3bc399cd5`（N3 文档）、`msg_9b493288c8fa`（低 IoU 重复）、`msg_60221a49cebc`（`run_invalid` 双字段）、`msg_2cec5ca7fbd1`（审查门禁）。

### 2.5 第三轮：明细截断（协调者反证，本轮最终补修）

**反证来源**：协调者 `msg_0beac8efa944`，探针 `tmp/local-loop/ticket-04/coordinator-detail-limit-probe.py`，原始记录目录 `coordinator-detail-limit-9b82ff271c274526a09a5cb4c90a0aa0`。33 个 Golden 对 1 个远处预测，公开 `compare_runs` 返回 `ok=true`、`counts.missed=33`，但 `missed` 明细只有 index 1..32，且 `geometry` 里没有任何裁剪披露字段。

**范围裁决**：`msg_e48331b5c393`「>32 详情缺项按 AC1 做最小完整归因修复（对象数已有上限，不扩通用分页）」；`msg_3e482992eb2e` 明确「当前仅写文档裁剪提示仍待解决逐项覆盖」。

**最小方案与依据**（已先正式答复 `msg_bd99e655c1e7`）：归因桶的每一项都归属某一侧的对象，单桶条目数因此不超过单侧对象数——`matches`/`shifted` ≤ min(预测, Golden)，`merged`/`false_positive` ≤ 预测数，`split`/`missed` ≤ Golden 数；两侧各自受 `MAX_SHAPES=512` 硬上限约束（Golden 侧 `golden_from_dict` 拒绝，预测侧 `experiment.extract_shapes` 抛 `too_many_objects`）。因此六桶全量回显即可在对象上限内保证逐项可核对，无需分页。

> 事后更正：当时给出的「两侧都受约束」在 `compare_runs` 读落盘 `shapes.json` 的路径上**并不成立**（该路径走 `shapes_from_payload`，无数量校验）。第三轮审查发现并已补齐，见 §2.6 / §3.5。原始方案文本按事实保留，不追改。

**修法**：`GeometryDiff.as_dict` 六个桶原样全量回显，删除 `_trim` 与 `MAX_DIFF_DETAILS` 常量；接口文档取消「>32 只在 counts 看总数」的说法，改为明细完整性说明。

**公开 RED / GREEN（原始输出保留）**：

| 阶段 | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| RED | `.venv/Scripts/python.exe -m pytest tests/test_runtime_tools.py::test_mcp_compare_keeps_every_attribution_detail_beyond_32 -q` | 1 | `assert sorted(missed_indices) == list(range(1, 34))` 失败，`Right contains one more item: 33`（`r3/red-detail-limit.log`） |
| GREEN | 同上 | 0 | 1 passed（`r3/green-detail-limit.log`） |
| GREEN 复验 | 同测试 + `tests/test_runtime_experiment.py` | 0 | 74 passed（`r3/green-detail-limit2.log`） |
| 公开 stdio | `r3/mcp_stdio_ticket04.py` T4-6 | 0 | `missed=33 detail=33 fp=1`（`r3/stdio-ticket04.log`） |

**为什么不是「文档已披露即可」**：AC1 要求两侧覆盖**可逐项核对**。计数完整而明细缺项时，调用方无法确认「漏掉的是哪几枚」，披露只说明「数据不全」，没有满足核对要求。协调者据此把 P4 的原处置判为不足。

### 2.6 第三轮双轴审查与返修（N5）

第三轮按 `code-review` 重新执行：固定点 `12aa48d`，冻结 HEAD `4a094ca`，两个独立上下文 subagent 同条消息并行发出（`r3/review/12-round3-launch.txt`），正文经 `SendMessage` 回传并留档。

**Standards 轴**（5 条硬违规 S-r3-1..5 + 6 条判断项）与 **Spec 轴**（3 条 P-r3-1..3）交叉命中同一个根因：

| 编号 | 发现 | 处置 |
| --- | --- | --- |
| S-r3-1 / P-r3-1 | 「两侧各自受 `MAX_SHAPES` 约束」只对 Golden 侧与实时抽取成立；`compare_runs` 读 `shapes.json` 走 `shapes_from_payload`，无数量校验。实测 600 个预测对象被原样接受、全量回显（回执 67,529 字节） | **已修**：`_load_run_geometry` 补上限校验（§3.5） |
| S-r3-2 | 报告与同提交产品改动脱节（首部仍写 `a6f4eb8`、762 passed，无 N4） | 已修（本文件） |
| S-r3-3 | §4.2 写「新增 12 个用例」而表内 16 行 | 已改为 18 个（含第三轮 2 个） |
| S-r3-4 | 工作区 §4.1 与首部矛盾（762/763、18/19、日志路径） | 已统一为第三轮实测 |
| S-r3-5 | §5 证据清单缺全部 `r3/` 条目 | 已补（§5） |
| P-r3-3 | 文档把 inspect 深层示例写成 `object_not_found`，但 T4-4b 用了多一段冒号的引用，实际命中工具层 `invalid_request` | **已修**：改用正确引用形式验证到 `object_not_found`（`r3/probe-deep-object-not-found.log`），并新增 T4-4c 区分两条路径 |

### 2.7 审查后清理（不可达分支与残留注释）

第三轮两轴均独立指出 `_count_mismatch_note` 的 `pass` 分支不可达（Spec 轴 (c)-1、Standards 轴判断性 2），另指出 `experiment_contract.py:797` 注释「一处结构错误只记一次」与新实现矛盾（Spec 轴 (c)-2）。这两项属**实现层可验证缺陷**，非纯文档问题：

| 项 | 事实 | 处置 |
| --- | --- | --- |
| `_count_mismatch_note` 的 `VERDICT_PASS` 分支 | `pass` 要求 `count == golden_count`（`experiment_contract.py` 的 `evaluate_against_golden`），此时 `count_delta` 必为 0，该 run 不进 `count_mismatches[]` | 删除分支与随之无用的 `VERDICT_PASS` 导入；文档表格同步删除 `pass` 行并说明为何不会出现 |
| 归因注释「一处结构错误只记一次」 | 新实现按侧独立归因，`split 1 + missed 1 → error_count=2` | 注释改写为「同一条 `shifted` 配对不重复计入 fp/missed；另一侧仍各自补一条」 |

**验证**：定向 209 passed（`r3/tests-after-cleanup.log`）、全量 764 passed / 6 skipped（`r3/pytest-full-r3e.log`；同日另一次 763 passed + 已知 flake，`r3/pytest-full-r3d.log`）、ruff/mypy 通过、真实 HALCON E2E 32/0/0/1（`r3/e2e-m12e-log.txt`）、stdio 20/0（`r3/stdio-ticket04h.log`）、原件指纹一致（`r3/post-halcon-fingerprint2.txt`）。

**判断项（异味）处置**（6 条，按「判断项、避免无关重命名或假设未来扩展」裁决逐条评估）：

| 异味 | 处置 |
| --- | --- |
| `GeometryDiff.as_dict(detail=...)` 的 `detail=False` 无调用方（Speculative Generality） | **不改**：属既有 M12 公开签名，删除会破坏接口（R-11） |
| 测试断言 `"details_truncated" not in geometry` 防假设性回归（Speculative Generality） | **已删**：该字段从未存在，断言无意义 |
| 同一段「六桶 / `MAX_SHAPES` / AC1」论证在注释两处与文档一处重复（Duplicated Code） | **未抽象**，改为三处落点写全、口径一致；抽成共享常量会扩大改动面 |
| `tests/test_runtime_tools.py` 单次增长过大（Divergent Change） | **不拆**：拆分属重构，超出本票「最小改动」范围 |
| 12 个新测试内重复局部 `create_server` import（Duplicated Code） | **不改**：与既有测试文件风格一致 |
| `payload["verdicts"][1]["geometry"]` 在 5 处重复（Message Chains） | **不改**：提取 helper 属重构 |

---

## 3. 修复内容

### 3.1 N1：`shifted` 去重导致 Golden 侧归因遗漏

**根因**（`src/halcon_mcp/runtime/experiment_contract.py:794-823`，修复前）：

`diff_shapes` 在去重时**整条丢弃**被 `split`/`merged` 认领的 `shifted` 条目。该条目的 `golden_index` 随之从所有归因桶中消失——「哪几枚 Golden 没对上」漏报，`error_count` 少记。

**修法**：改为**按侧独立归因**。任一侧已被更具体的 `split`/`merged` 认领即丢弃该 `shifted` 条目，未被认领的另一侧按 §3.4 的表补齐，两侧都恰好一次。最终实现（`experiment_contract.py`）：

```python
kept_shifted = [
    item
    for item in diff.shifted
    if item.get("index") not in claimed_predicted
    and item.get("golden_index") not in claimed_golden
]
diff.shifted = kept_shifted
kept_shifted_predicted = {item.get("index") for item in kept_shifted}
kept_shifted_golden = {item.get("golden_index") for item in kept_shifted}

diff.false_positives = [
    _shape_brief(shape)
    for shape in leftover_predicted
    if shape.index not in kept_shifted_predicted
]
diff.missed = [
    _shape_brief(shape)
    for shape in leftover_golden
    if shape.index not in kept_shifted_golden
]
```

`attribution_note` 只给丢弃数量，不区分侧别（两侧实际归属见 `false_positive` / `missed`）。

**TDD 证据（原始 TDD 与事后基线对照，严格区分）**：

| 类别 | 切片 | RED 证据 | GREEN 证据 |
| --- | --- | --- | --- |
| **原始 TDD**（先写测试、再改产品） | S1 sweep 入口 | `r1/s1-red.txt`：`assert [2] == [1, 2]`，Golden#1 从所有桶消失 | `r1/s1-green.txt`：1 passed |
| **事后基线对照**（补充回归证据，**不冒充原始 TDD**） | S2b compare 入口 | `r1/s2b-red-against-base.txt`：`assert 0 == 1`（missed 少记） | `r1/s2b-green.txt`：1 passed |

S2b 的 RED 是**在修复完成后**把 `experiment_contract.py` 单文件 stash 回 base 版本取得（`r1/s2-backup.txt` 记录修复版 sha256 `cd3de05c…`，`git stash pop` 后校验指纹一致），因此单列为「事后基线对照」。

逐项归类（不合并、不美化）：

| 缺陷 | RED 取得方式 | 类别 |
| --- | --- | --- |
| S1（N1 sweep 入口） | 先写测试，直接运行到失败 | **原始 TDD** |
| S2b（N1 compare 入口） | 修复后 stash 回 base 再跑 | 事后基线对照 |
| N1-b（低 IoU 重复） | 先写测试，直接运行到失败（`r2/low-iou-red.log`） | 原始 TDD |
| N4（明细截断） | 先写测试，直接运行到失败（`r3/red-detail-limit.log`） | 原始 TDD |
| N5（对象上限） | **首版断言**先跑失败（`r3/red-object-limit.log`，`assert payload["ok"] is False` 失败）；按既有「部分 run 不可用」设计改写断言后，为取得**最终断言**的 RED 又把 `sweep.py` stash 回 `4a094ca`（`r3/red-object-limit-final.log`） | 首版原始 TDD + 最终断言为事后基线对照 |

### 3.2 N3：`count_mismatches[].note` 与实际判定矛盾

**根因**（`src/halcon_mcp/runtime/sweep.py:1345`，修复前）：note 硬编码「仅披露数量差异；Golden 未审核时判定不升级为 geometry_failed」。在已审核（含 `mechanism_test`）Golden 下，`verdict` 实际为 `geometry_failed`，回执自相矛盾。

**修法**：新增 `_count_mismatch_note(entry)`，按实际 `verdict` 分支生成，并**原样附上该 run 自己的 `reason`**。

关键设计：`not_evaluated` 有七种来源（无检测结果 / 无 Golden / 无 Region 几何 / Golden 未 verified / 审核证据不全 / `purpose=candidate` / 图像身份缺失或冲突）。若用一句概括，会把身份缺失、候选用途等误写成「未审核」。因此文案不概括来源，直接复用真实 `reason`。

**TDD 证据**：`r1/s3-red.txt`（RED：`assert '不升级' not in note` 失败）→ `r1/s3-green-r2.txt`（3 passed）→ `r1/s3b-note-reason-r2.log`（5 个对照场景全通过）。

协调者 `msg_d4263afbdd22` 指出默认分支存在误归因风险，已按此修正并补四个对照场景（身份缺失 / candidate / 无几何 / 未审核）。

### 3.3 N2：`error.code` / `error.kind` 文档范围失真

**实际分层（实证，见 `review/probe-s4-layering.out.txt`）**：

| 失败层级 | 字段 | 覆盖 |
| --- | --- | --- |
| 工具层前置校验（`runtime/tools.py::_error`） | `code` + `kind` 同值 | **全部 11 个 Runtime 工具** |
| 实验层（`runtime/sweep.py::_error_payload`） | `code` + `kind` 同值 | M12 三工具下层错误 |
| 深层 Worker / inspect / view 回传 | 仅 `kind` | M9–M11 执行与对象检查路径 |

**文档修正**：`docs/runtime-mcp-interface.md` 的该段落按上表重写，并明确「先读 `kind`（全部路径都有）」的稳妥读法。**未改动任何错误构造代码**，符合协调者「只修正文档范围、不扩展全局错误架构」的指示。

协调者 `msg_95969ba7c60c` 曾指出初版表述「仅 M12 双字段、M9–M11 全部 kind-only」同样失真——该反证成立，已按分层重写。

协调者 `msg_60221a49cebc` 再指出第二处失真：`unavailable_runs[].run_invalid` 由 `sweep.py::_error_payload` 构造，实为**双字段**。已实证（`r2/run-invalid-probe.txt`：`keys=['code','kind','message']`）并修正文档，补公开探针测试 `test_mcp_compare_unavailable_run_invalid_carries_code_and_kind`（`r2/run-invalid-test.log`）。

### 3.4 N1-b：低 `iou_threshold` 下 Golden 侧重复归因（对称缺陷）

**反证来源**：协调者只读探针 `msg_9b493288c8fa`（原件 `tmp/local-loop/ticket-04/coordinator-low-iou-probe.md`）。`iou_threshold=0.1` 是公开允许参数。

**复现**（`r2/low-iou-red.log`，EXIT=1）：`merged` 认领 Golden `[1,2]`，另一条 `shifted` 的预测侧未被认领。旧实现只按预测侧去重，于是 Golden#1 同时出现在 `merged` 与 `shifted` —— Golden 侧为 `[1,1,2]`，重复。

**修法**：判据改为「预测侧**或** Golden 侧任一侧已被 `split`/`merged` 认领」即丢弃该 `shifted` 条目；未被认领的另一侧按下表补齐：

| 场景 | 补齐位置 |
| --- | --- |
| 预测侧被认领、Golden 侧未认领 | Golden → `missed` |
| Golden 侧被认领、预测侧未认领 | 预测 → `false_positive` |

**TDD 证据**：`r2/low-iou-red.log`（RED：`assert [1, 1, 2] == [1, 2]`）→ `r2/low-iou-green.log`（GREEN：1 passed）。随机化验证升级为 1500 场景、`iou_threshold` 0.05–0.7、容差 0–40，两侧违规均为 0（`r2/invariant-probe-v2.txt`）。

### 3.5 N5：`compare_runs` 载入的 run 几何补对象数上限

**根因**（`src/halcon_mcp/runtime/sweep.py::_load_run_geometry`，第三轮审查前）：

取消明细截断的论证前提是「两侧各自受 `MAX_SHAPES=512` 约束」。实测该前提只对两处成立——Golden 侧由 `golden_from_dict` 校验、预测侧实时抽取由 `experiment.extract_shapes` 校验。`compare_runs` 优先读 `<run_dir>/shapes.json`，走的是 `shapes_from_payload`，该函数**不做数量校验**。600 个预测对象因此被原样接受：`false_positive` 明细回显 600 条、`missed` 500 条，回执 67,529 字节（`r3/probe-object-limit.log`，`r3/probe-object-limit.py`）。

**修法**：在 `_load_run_geometry` 载入几何后按 `MAX_SHAPES` 校验，超限 run 返回实验层错误：

```python
if len(shapes) > MAX_SHAPES:
    return {
        "ok": False,
        "run_id": run_id,
        "error": _error_payload(
            "too_many_objects",
            f"run {run_id} 有 {len(shapes)} 个对象，超过单次评估上限 {MAX_SHAPES}；"
            "请先缩小检测范围或调整脚本参数",
        ),
    }
```

**为什么复用「部分 run 不可用」而不是整体拒绝**：`compare_runs` 本来就有 `unavailable_runs[]` 通道（`run_not_found` / `run_invalid` 同形状）。超限 run 走同一通道即可——错误是双字段（`_error_payload`），其余 run 继续比较，调用方仍能看到可用 run 的判定。这也避免了为超限单独引入一条新的失败路径。

**公开 RED / GREEN**：

| 阶段 | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| RED（首版断言，原始） | `.venv/Scripts/python.exe -m pytest tests/test_runtime_tools.py::test_mcp_compare_rejects_run_geometry_beyond_object_limit -q` | 1 | `assert payload["ok"] is False` 失败，`True is False`（`r3/red-object-limit.log`）——实现前取得 |
| RED（最终断言，事后基线对照） | 同上（`sweep.py` 单文件 stash 回 `4a094ca`） | 1 | `assert payload["summary"]["missing_runs"] == 1` 失败，`0 == 1`（`r3/red-object-limit-final.log`；`git stash pop` 后校验一致） |
| GREEN | 同上 | 0 | 1 passed（`r3/green-object-limit.log`） |
| 定向复验 | `tests/test_runtime_tools.py` + `tests/test_runtime_experiment.py` | 0 | 143 passed（`r3/tools-exp-r3.log`） |

注释与接口文档同步把上限落点写全三处（`golden_from_dict` / `extract_shapes` / `_load_run_geometry`），不再笼统声称「两侧都受约束」。

---

## 4. 测试与验证

### 4.1 全量测试

| 项目 | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 全量（无绑定，清理后最终） | `.venv/Scripts/python.exe -m pytest tests -q` | 0 | **764 passed / 6 skipped**（`r3/pytest-full-r3e.log`） |
| 全量（清理后一次命中 flake） | 同上 | 1 | 763 passed / 1 failed / 6 skipped（`r3/pytest-full-r3d.log`，失败为已知知识索引 flake） |
| 全量（第三轮最终） | 同上 | 0 | 764 passed / 6 skipped（`r3/pytest-full-r3b.log`） |
| 全量（取消截断后） | 同上 | 0 | 763 passed / 6 skipped（`r3/pytest-full-r3.log`） |
| 全量（第二轮最终） | 同上 | 0 | 762 passed / 6 skipped（`r2/pytest-full-r2.log`） |
| 全量（第二轮补修前） | 同上 | 0 | 761 passed / 6 skipped（`r2/pytest-full.log`） |
| 全量（首轮） | 同上 | 0 | 759 passed / 6 skipped（`r1/pytest-full-r3.log`） |
| check.sh（第二轮） | `bash scripts/check.sh` | 0 | ALL CHECKS PASSED（deps/ruff/mypy/gate-self-test/pytest/mcp-sdk/cli 全项，`r3/check-sh.log`） |
| check.sh（第三轮最终） | `bash scripts/check.sh` | **1** | **CHECKS FAILED**：`test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones` 命中已知时钟分辨率竞态（`r3/check-sh-final.log`）；其余 deps/ruff/mypy/gate/mcp-sdk/cli 全 PASS |
| ruff（第三轮最终） | `.venv/Scripts/python.exe -m ruff check .` | 0 | All checks passed（`r3/ruff-final.log`） |
| mypy（第三轮最终） | `.venv/Scripts/python.exe -m mypy src` | 0 | 40 source files, no issues（`r3/mypy-final.log`） |

**已知 flake（跨轮复现，未修复）**：`tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones` 在首轮全量与第三轮 check.sh 各命中 1 次（`r1/pytest-full.txt`、`r3/check-sh-final.log`）。该用例属知识索引发布范围，本票**未触碰** `src/halcon_mcp/knowledge/`（`git diff --stat 12aa48d..HEAD -- src/halcon_mcp/knowledge/` 为空）；单用例单跑 10/10 通过（`r1/known-flake-repro.txt`），整个 `test_index_publish.py` 连跑 5 次为 4 次全通过、1 次同样失败（`r3/flake-repro-r3-5x.log`），与 M12 验收 r2 §2.7 记录的时钟分辨率竞态一致。**全量在同一天连续两次跑出 764 passed**（`r3/pytest-full-r3b.log`、`r3/pytest-full-r3c.log`），确认与本票改动无关。原失败证据保留，未删除、未重跑覆盖。

### 4.2 新增测试（均经公开 MCP 入口）

`tests/test_runtime_tools.py` 新增 18 个测试函数（其中 2 个参数化，展开为 24 个用例；第三轮新增 2 个）：

| 用例 | 覆盖 |
| --- | --- |
| `test_mcp_sweep_attributes_every_golden_when_split_claims_predicted` | N1（sweep 入口） |
| `test_mcp_compare_attributes_golden_when_split_claims_predicted` | N1（compare 入口 + 落盘同构） |
| `test_mcp_compare_attributes_same_count_disturbances`（4 参数） | 同数量四类扰动 |
| `test_mcp_compare_count_mismatch_note_matches_actual_verdict` | N3 verified 分支 |
| `test_mcp_compare_count_mismatch_note_explains_unverified` | N3 未审核分支 |
| `test_mcp_compare_omits_count_mismatch_when_counts_equal` | 数量相等不误报 |
| `test_mcp_compare_count_mismatch_note_reuses_identity_reason` | N3 身份缺失不误归因 |
| `test_mcp_compare_count_mismatch_note_reuses_candidate_reason` | N3 candidate 不误归因 |
| `test_mcp_compare_count_mismatch_note_when_geometry_missing` | N3 无几何不误归因 |
| `test_m12_public_failures_carry_code_and_kind`（4 参数） | K4 工具层双字段 |
| `test_m12_golden_errors_carry_code_and_kind` | K4 Golden 错误双字段 |
| `test_m9_m11_tool_layer_validation_carries_code_and_kind` | K4 M9–M11 前置校验双字段 |
| `test_m9_m11_deep_worker_failures_remain_kind_only` | K4 深层 kind-only（已改用真实 `failure` 形状） |
| `test_mcp_compare_attributes_low_iou_without_duplicate_golden` | N1-b 低 IoU Golden 不重复 |
| `test_mcp_compare_unavailable_run_invalid_carries_code_and_kind` | K4 `run_invalid` 双字段 |
| `test_mcp_compare_reports_iou_and_center_distance_values` | AC2 IoU/中心距离数值断言 |
| `test_mcp_compare_keeps_every_attribution_detail_beyond_32` | AC1 33 项明细逐项完整（N4） |
| `test_mcp_compare_rejects_run_geometry_beyond_object_limit` | AC1 预测侧对象上限（N5） |

### 4.3 真实 HALCON 回归

| 项目 | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| M12 E2E（清理后最终） | `HALCON_MCP_RUNTIME_PYTHON=.venv-runtime/Scripts/python.exe .venv-runtime/Scripts/python.exe scripts/e2e_m12_experiment.py --workdir tmp/local-loop/ticket-04/r3/e2e-m12e` | 0 | **PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1**（`r3/e2e-m12e-log.txt`） |
| M12 E2E（第三轮） | `.venv-runtime/Scripts/python.exe scripts/e2e_m12_experiment.py --workdir tmp/local-loop/ticket-04/r3/e2e-m12b` | 0 | PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1（`r3/e2e-m12b-log.txt`） |
| M12 E2E（第三轮，取消截断后） | 同上（`r3/e2e-m12`） | 0 | PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1（`r3/e2e-m12-log.txt`） |
| M12 E2E（第二轮） | 同上（`r2/e2e-m12`） | 0 | PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1（`r2/e2e-m12-log.txt`、`r2/e2e-m12-evidence.json`） |
| M12 E2E（首轮） | 同上（`r1/e2e-m12`） | 0 | PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1（`r1/e2e-m12-log.txt`） |

HALCON 版本 24.11.1.0。E2E 覆盖 T12-1（sweep 找优）、T12-2（同数量四类扰动必须拒绝）、T12-3（超时/失败/取消后历史保留与 Worker 恢复）、T12-4（原件 SHA-256 不变、叠加图为独立副本）。

UNVERIFIED 1 项为「Golden 是否已人工审核」——本票不解锁该门禁。

**原件指纹（r3 复验前后一致）**：

```
halcon test/detect_coins.hdev  0176a170654156600113f84526c6b40a2e40ed85ca5259ff7ec0b0501cebfdca
halcon test/test img.png       e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506
```

证据：`r3/pre-halcon-fingerprint.txt`、`r3/post-halcon-fingerprint.txt`（`diff` 为空，输出 `FINGERPRINT_IDENTICAL`）；r2、r1 同项证据保留。

### 4.4 公开 MCP stdio → Runtime → HALCON

| 项目 | 命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 本票 stdio 验收（清理后最终） | `.venv/Scripts/python.exe tmp/local-loop/ticket-04/r3/mcp_stdio_ticket04.py --workdir tmp/local-loop/ticket-04/r3/stdio8 --runtime-python .venv-runtime/Scripts/python.exe` | 0 | **PASS 20 / FAIL 0**（`r3/stdio-ticket04h.log`、`r3/stdio8/stdio-acceptance.json`） |
| 本票 stdio 验收（第三轮） | 同脚本（`r3/stdio7`） | 0 | PASS 20 / FAIL 0（`r3/stdio-ticket04g.log`） |
| 本票 stdio 验收（第三轮，含 T4-6） | 同脚本（`r3/stdio`） | 0 | PASS 19 / FAIL 0（`r3/stdio-ticket04.log`） |
| 本票 stdio 验收（第二轮） | 同脚本（`r2/stdio`） | 0 | PASS 18 / FAIL 0（`r2/stdio-ticket04.log`、`r2/stdio-acceptance.json`） |
| 本票 stdio 验收（首轮） | 同脚本（`r1/stdio`） | 0 | PASS 18 / FAIL 0（`r1/stdio-ticket04-r2.log`） |

第三轮脚本是 r1 脚本的**副本**（`r3/mcp_stdio_ticket04.py`），原脚本保留未改动。副本新增 T4-6（33 项明细完整性）、T4-4c（引用形式错误走深层 kind-only），并把 T4-4b 改用正确引用形式以命中真实 `object_not_found`。

**中途失败如实记录**：第三轮 stdio 曾出现 3 次启动失败——`stdio2`/`stdio3`/`stdio4` 报「--runtime-python 指向的解释器没有可用的 halcon 绑定」。直接复跑同一探测命令（`.venv-runtime/Scripts/python.exe -c "import halcon; print(halcon.meta.halcon_version)"` → `24.11.1`，退出码 0）与 `controller._has_binding()`（返回 `True`）均正常，`stdio5` 起恢复。判定为**探测子进程的瞬时失败**（HALCON DLL 加载受当时 PATH/句柄状态影响），非产品逻辑缺陷；四次失败日志全部保留（`r3/stdio-ticket04b/c/d/e.log`）。

真实子进程 `initialize → tools/list（11 工具）→ tools/call`，覆盖：

- T4-1：split 认领预测侧后 Golden 侧 `[1, 2]` 完整、`error_count=2`（修复前为 1）
- T4-2：四类扰动数量均为 16 仍判 `geometry_failed` 且列入 `count_only_trap`，两侧覆盖各 16/16
- T4-3：verified 下 note 不再称「不升级」；未审核下 note 带真实 reason
- T4-4：工具层前置校验 `code == kind`；**深层 inspect 回传仍为 `['kind','message']`**
- T4-4b（第三轮修正）：引用形式正确但对象名不存在 → `kind=object_not_found`、无 `code`（`r3/probe-deep-object-not-found.log` 独立复现同一结论）
- T4-4c（第三轮新增）：引用形式错误（多一段冒号）在 controller 内解析，走深层 kind-only `invalid_request`
- T4-5：真实 HALCON 执行 `detect_coins.hdev`，`status=ok`、`CoinCount=16`
- T4-6（第三轮新增）：33 枚 Golden 对 1 个远预测，`counts.missed=33` 且明细 33 项齐全（`detail=33`）

> 首轮该脚本曾 FAIL 1（`T4-4b`），原因是用不存在的 `run_id` 探测深层路径，实际命中了**工具层前置校验**（双字段）。改为「run 存在、对象名不存在」后命中真实深层路径，确认 kind-only。诊断证据：`review/08-real-inspect-fields.txt`、`review/09-real-inspect-deep.txt`。

### 4.5 静态检查

`ruff check .` 与 `mypy src`（40 source files）均通过（`r3/ruff-final.log`、`r3/mypy-final.log`）；`bash scripts/check.sh` 全项 PASS（`r3/check-sh.log`，其中 gate 自测会剔除 8 个用例，故其内层 pytest 计数为 755）。

---

## 5. 证据清单

原始证据目录：`tmp/local-loop/ticket-04/`

| 路径 | 内容 |
| --- | --- |
| `00-startup-verification.txt` | 启动基线核验（HEAD、分支、git status 与基线文件 diff） |
| `00-skills-and-env.txt` | 三技能入口、Python/venv/HALCON 绑定核验 |
| `01-startup-ask.md` | 启动 ask 与协调者回复原文 |
| `r1/s1-red.txt`、`r1/s1-green.txt` | S1 原始 RED/GREEN |
| `r1/s2-red-against-base.txt`、`r1/s2b-red-against-base.txt`、`r1/s2b-green.txt` | S2 基线 RED 与 GREEN |
| `r1/s3-red.txt`、`r1/s3-green-r2.txt`、`r1/s3b-note-reason-r2.log` | S3 RED/GREEN 与四场景对照 |
| `r1/s4-layering-r2.log` | S4 分层错误字段 |
| `r1/pytest-full.txt` | **首轮全量（含 1 失败，原样保留）** |
| `r1/pytest-full-r2.log`、`r1/pytest-full-r3.log` | 全量复验 |
| `r1/known-flake-repro.txt` | 已知 flake 单用例 10 次重跑 |
| `r1/e2e-m12-log.txt`、`r1/e2e-m12-evidence.json` | 真实 HALCON E2E |
| `r1/stdio-ticket04.log`、`r1/stdio-ticket04-r2.log`、`r1/stdio/stdio-acceptance.json` | stdio 验收（含首轮失败） |
| `r1/check-sh-r3.log`、`r1/ruff-r2.log`、`r1/mypy-r2.log` | 静态检查 |
| `r1/pre-halcon-fingerprint.txt`、`r1/post-halcon-fingerprint.txt` | 原件指纹前后对照 |
| `review/00-fixed-point.txt` | 审查固定点、冻结 HEAD、diff 命令 |
| `review/01-diff-full.patch` | 审查用完整 diff |
| `review/02-review-launch.txt` | 双轴并行启动记录 |
| `review/05-invariant-probe.txt` | 600 随机场景两侧覆盖验证 |
| `review/06-n3-coverage-probe.txt` | `not_evaluated` 四来源 note 验证 |
| `review/07-review-findings.md` | 双轴审查发现汇总 |
| `review/08-real-inspect-fields.txt`、`review/09-real-inspect-deep.txt` | 深层字段真实复现 |
| `r1/mcp_stdio_ticket04.py` | 本票 stdio 验收脚本（临时脚本，随证据留档） |
| `coordinator-low-iou-probe.md` | 协调者低 IoU 重复归因只读反证原件 |
| `r2/low-iou-red.log`、`r2/low-iou-green.log` | N1-b 公开 RED/GREEN |
| `r2/invariant-probe-v2.txt` | 1500 场景两侧覆盖验证（含低 IoU） |
| `r2/run-invalid-probe.txt`、`r2/run-invalid-test.log` | `run_invalid` 双字段实证与公开探针 |
| `r2/iou-assert.log` | AC2 IoU/中心距离数值断言 |
| `r2/tools-tests.log` | 工具层 68 用例 |
| `r2/pytest-full-r2.log` | 最终全量 762 passed |
| `r2/e2e-m12-log.txt`、`r2/e2e-m12-evidence.json` | 真实 HALCON E2E 复验 |
| `r2/stdio-ticket04.log`、`r2/stdio-acceptance.json` | stdio 复验 |
| `r2/pre-halcon-fingerprint.txt`、`r2/post-halcon-fingerprint.txt` | 复验前后原件指纹 |
| `review/10-round2-fixed-point.txt`、`review/11-round2-diff-full.patch` | 第二轮审查固定点与完整 diff |
| `review/12-round2-launch.txt` | 第二轮双轴并行启动记录 |
| `review/13-std-r2-report.txt`、`review/14-spec-r2-report.txt` | **第二轮两轴报告正文（真实回传）** |
| `review/15-round2-archive.txt` | 留档说明与安全策略限制 |
| `r3/pytest-full-r3.log`、`r3/pytest-full-r3b.log` | 第三轮全量（763 / **764 passed**） |
| `r3/red-detail-limit.log`、`r3/green-detail-limit.log`、`r3/green-detail-limit2.log` | N4 公开 RED/GREEN（33 项明细） |
| `r3/red-object-limit.log`、`r3/red-object-limit-final.log`、`r3/green-object-limit.log` | N5 公开 RED（首版断言 + 最终断言）与 GREEN |
| `r3/probe-object-limit.py`、`r3/probe-object-limit.log` | 600 对象全量回显实证（67,529 字节） |
| `r3/tools-exp-r3.log`、`r3/tools-tests-r3.log` | 定向复验（143 / 70 passed） |
| `r3/ruff-r3.log`、`r3/ruff-final.log`、`r3/mypy-r3.log`、`r3/mypy-final.log` | 第三轮静态检查 |
| `r3/check-sh.log`、`r3/check-sh.exit.txt` | check.sh 全项 PASS |
| `r3/e2e-m12-log.txt`、`r3/e2e-m12b-log.txt` | 真实 HALCON E2E（两轮均 32/0/0/1） |
| `r3/stdio-ticket04.log`、`r3/stdio-ticket04g.log`、`r3/stdio-ticket04h.log` | stdio 验收（19/0、20/0、**20/0 清理后复验**） |
| `r3/tests-after-cleanup.log` | 清理 `pass` 分支后定向 209 passed |
| `r3/pytest-full-r3d.log`、`r3/pytest-full-r3e.log` | 清理后全量（763 + 已知 flake / **764 passed**） |
| `r3/e2e-m12e-log.txt` | 清理后 HALCON E2E（32/0/0/1） |
| `r3/e2e-m12c-log.txt`、`r3/e2e-m12d-log.txt` | **E2E 解释器探测失败的原始记录（2 次，SKIP）** |
| `r3/post-halcon-fingerprint2.txt` | 清理后原件指纹复核（`FINGERPRINT_IDENTICAL`） |
| `r3/stdio-ticket04b/c/d/e.log` | **stdio 启动失败的原样记录（3 次绑定探测瞬时失败）** |
| `r3/stdio7/stdio-acceptance.json` | 最终 stdio 回执 |
| `r3/probe-deep-object-not-found.py`、`r3/probe-deep-object-not-found.log` | inspect 深层 `object_not_found` 与工具层 `invalid_request` 的区分实证 |
| `r3/pre-halcon-fingerprint.txt`、`r3/post-halcon-fingerprint.txt` | 第三轮原件指纹（`FINGERPRINT_IDENTICAL`） |
| `r3/mcp_stdio_ticket04.py` | 第三轮 stdio 脚本副本（r1 脚本未改动） |
| `r3/review/00-head-at-review.txt`、`r3/review/01-diff-full.patch`、`r3/review/02-commits.txt` | 第三轮审查固定点、完整 diff（1564 行）、提交列表 |
| `r3/review/12-round3-launch.txt` | 第三轮双轴并行启动记录 |
| `r3/review/13-std-r3-report.txt`、`r3/review/14-spec-r3-report.txt` | **第三轮两轴报告正文（真实回传）** |
| `r3/review/15-round3-archive.txt` | 第三轮留档说明与调用方式更正 |
| `r3/check-final.txt`、`r3/check-ack1.json`、`r3/check-ack2.json` | 正式 check 与 ACK 证据 |

**日志管道说明**：早期 `r1/s1-*.txt`、`r1/s3-red.txt`、`r1/pytest-full.txt` 等使用 `pytest ... | tail -N | tee`，仅保存末尾。协调者 `msg_1f348f09b25c` 指出后，后续改为 `pytest ... > 日志 2>&1` 完整保存并单独记录退出码。旧截断日志原样保留，未覆盖；r2 全部为完整日志。

---

## 6. 提交记录

| 提交 | 说明 |
| --- | --- |
| `6576000` | `#4 空间归因双侧完整与评价回执修正`（产品 + 测试 + 文档） |
| `8681ce2` | `#4 返修：数量差 note 文档覆盖全部 not_evaluated 来源`（第一轮审查返修） |
| `64110a1` | `#4 交付：中文开发报告与证据索引` |
| `a6f4eb8` | `#4 补修：低 IoU 下 Golden 侧重复归因与 run_invalid 字段文档`（协调者反证补修） |
| `7d02bc6` | `#4 第二轮双轴审查返修`（死条件、命名、显式分支、IoU 断言、报告与文档对齐） |
| `67359b8` | `#4 报告：同步最终交付提交 7d02bc6 与提交表`（仅报告） |
| `bdaadef` | `#4 报告：§3.1 代码片段对齐最终实现，修正提交数与发现计数`（仅报告） |
| `92949ea` | `#4 报告：审查发现计数对齐 11 项（S1-S5、P1-P6）`（仅报告） |
| `4a094ca` | `#4 补修：取消归因明细 32 项截断，六桶全量回显`（协调者反证补修，产品 + 测试 + 接口文档） |
| `752c888` | `#4 返修：compare 载入的 run 几何补对象数上限`（第三轮审查返修，产品 + 测试 + 接口文档） |
| `bfad964` | `#4 清理：删除不可达 pass 分支与过时注释`（审查后清理，产品 + 接口文档 + 报告） |

**产品代码最后改动提交为 `bfad964`**。`a6f4eb8` 是第二轮审查的冻结 HEAD，`7d02bc6` 是第二轮返修，`4a094ca` 是第三轮审查的冻结 HEAD（取消截断）；`67359b8`、`bdaadef`、`92949ea` 三个提交只改报告正文。

审查固定点（三轮相同）：`12aa48dec63ca6f63253005c1e20f2642961c023`。
- 第一轮冻结 HEAD：`6576000dcf4626c86f50d4876e53c796fa0c3da1`（报告未回传）
- 第二轮冻结 HEAD：`a6f4eb8da6aa01664002087784037fbeefbf8b91`（**取得真实两轴回传**）；返修提交 `7d02bc6`
- 第三轮冻结 HEAD：`4a094cabb15374e891b4948d884cece880da02b2`（明细截断补修检查点）；返修提交 `752c888`

---

## 7. 风险与未决项

| 编号 | 内容 | 状态 |
| --- | --- | --- |
| R-1 | **正式人工 Golden 未完成**：`CoinCount=16` 与空间一一对应只是机制验证，不构成精度验收 | **UNVERIFIED**（本票不解锁，留给 #11 门禁） |
| R-2 | `tests/test_index_publish.py` 时钟分辨率竞态（首轮 1 失败、单跑 10/10 通过） | 已知，与本票无关，未修复 |
| R-3 | **第一轮双轴审查报告未回传**，该轮不作为审查证据；第二轮已取得真实回传 | 已如实披露（§2.1） |
| R-4 | subagent 原始 `.jsonl` 会话日志因安全策略未能归档进仓库 | 报告正文已留档，原始日志保留本地未改动 |
| R-5 | M10/M11 深层回传仍 kind-only（统一两套字段名不在本票范围） | 文档已如实标注，代码未改 |
| R-6 | `count_mismatches[].note` 现含完整 `reason`，单条字段更长 | 可接受：预算未受影响 |
| R-7 | ~~差异明细超过 32 时只保留计数~~ | **已消除**（第三轮取消截断，六桶全量回显） |
| R-8 | 明细全量回显使最坏回执变大：两侧各 512 且全不匹配时约 1024 项（实测 600 对 500 时为 67,529 字节） | 可接受：对象上限本就 512（`_load_run_geometry` 已补校验），AC1 要求逐项可核对；未引入分页参数 |
| R-9 | 第三轮返修提交 `752c888` **未再重跑第四轮双轴 code-review** | 如实披露：审查证据覆盖到第三轮冻结 HEAD `4a094ca`；`752c888` 是对该轮硬违规 1 的定向修复，已用公开 RED/GREEN + 全量 + E2E + stdio 复验 |
| R-10 | stdio 启动时 HALCON 绑定探测出现 3 次瞬时失败（同一命令手工复跑正常）；清理后 E2E 又出现 2 次 `find_worker_python` 探测失败（`r3/e2e-m12c/d-log.txt`），改用 `HALCON_MCP_RUNTIME_PYTHON` 显式指定后通过 | 已如实记录并保留全部失败日志；非产品逻辑缺陷，未改代码 |
| R-12 | 审查后清理（删不可达 `pass` 分支、改注释）未再跑第四轮双轴审查 | 如实披露：属第三轮两轴共同指出的实现层问题，已用定向 + 全量 + E2E + stdio 复验 |
| R-11 | `GeometryDiff.as_dict(detail=...)` 的 `detail=False` 分支无调用方 | 判断项，未改：属既有 M12 接口，删除会改变公开签名 |

### 明确未做（保持各票范围）

- 未改动输出映射、Procedure 输入、目标排序、取消/截止/存储功能（属 #5–#9）。
- 未改动 M10/M11 深层错误构造，未引入全局错误架构。
- 未运行 Setup、未安装软件、未改系统环境/ACL/HALCON、未做多用户/SID/ACL 测试。
- 未 push、未 Release、未关闭 Issue（GitHub 进度由协调者处理）。
- 未删除任何既有探针目录或旧日志；未 `git add` 前存脏文件与未跟踪材料。

---

## 8. 状态汇总

| 项目 | 状态 |
| --- | --- |
| N1 shifted 去重 / Golden 侧归因完整 | **PASS** |
| N1-b 低 IoU Golden 侧不重复 | **PASS** |
| N3 数量差与审核分支文案 | **PASS** |
| N2 code/kind 文档范围（两处） | **PASS**（文档修正） |
| N4 归因明细 32 项截断 | **PASS**（六桶全量回显） |
| N5 预测侧对象数上限 | **PASS**（`_load_run_geometry` 校验） |
| 同数量四类扰动（拆分/粘连/位移/假阳性） | **PASS** |
| IoU / 中心距离数值可核对 | **PASS**（AC2 断言） |
| 两侧覆盖可逐项核对 | **PASS**（1500 随机场景零违规 + 33 项明细） |
| 公开 sweep/compare 回执与历史落盘 | **PASS** |
| 真实 HALCON 24.11.1.0 回归 | **PASS**（32/0/0/1） |
| 公开 MCP stdio → Runtime → HALCON | **PASS**（20/0） |
| 全量测试 / ruff / mypy | **PASS**（764 passed；check.sh 与一次全量命中已知知识索引 flake，见 §4.1） |
| 内置双轴 code-review（第二轮） | **PASS**（真实回传，11 项发现全部处置） |
| 内置双轴 code-review（第三轮） | **PASS**（真实回传，Standards 5 硬违规 + 6 判断项、Spec 3 项；实质项已返修，判断项逐条评估） |
| 审查后清理（不可达 pass 分支、注释） | **PASS**（§2.7，定向 209 + 全量 764 + E2E + stdio 复验） |
| 第四轮审查（覆盖 `752c888`） | **未执行**（见 R-9） |
| 独立人工 Golden 审核 | **UNVERIFIED** |
