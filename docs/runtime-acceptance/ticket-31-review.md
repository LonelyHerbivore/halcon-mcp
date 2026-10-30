# Issue #31 独立审查报告

- 票号：GitHub Issue #31（父规格 #17）
- 审查分支：`LonelyHerbivore/halcon-issue17-31-reviewer`
- 被审 HEAD：`e66a1c7967c688baa7e4e7b9b19a1220e48ecff9`
- Developer 交付 HEAD：`7e67c5f10b85a3d9a213c4301a784f8e0e0f8136`
- 角色：独立 Claude Code Reviewer（不复用 Developer 会话，不修改 Developer / 集成工作树，不 merge / push / 关闭 Issue）
- 结论：**PASS（review_passed）**

---

## 1. 结论与依据

Issue #31 的全部验收条款均以可重复的真实证据通过。最终判定建立在三重独立证据之上：

| 证据来源 | 内容 | 结果 |
| --- | --- | --- |
| Reviewer 本人独立复核 | 全票 AC 逐条复现、官方 HALCON 24.11 原文比对、真实索引与真实 stdio | 全部 PASS |
| 全新上下文独立 subagent `independent-review-31e` | 对 HEAD `2486306` 的 29 项逐条独立复核 | **PASS** |
| 全新上下文独立 subagent `independent-review-31f` | 对最终 HEAD `e66a1c7` 的 16 项逐条独立复核 | **PASS** |

`independent-review-31f` 是本票最终放行依据：它在全新会话、只读约束下自行统计全部数据、直读官方页面、实跑聚焦用例与两套真实端到端脚本，未采信开发报告的任何自述数字。

---

## 2. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 用 #18 冻结清单与 12 分片研究覆盖证据做集合对账；无缺片、重叠、重复算子名、未处理名称或无来源记录；无批处理事实的算子不生成无意义 batching/status | **PASS** | 2387 唯一算子名、12 分片（199×11 + 198）、`total ops 2387 unique 2387 dups []`；跨片登记 0 条、清单外登记 0 条；`audit_coverage()` 恒等式 `2387 = 918 + 1469` 成立；918 条记录零 `status`/`verified`/`unknown` 占位字段 |
| 合并为唯一版本化数据源；冲突/版本不一致/参数广播/案例误标经官方文档复核；有案例才存实际官方代码与出处，不补造例句 | **PASS**（含 3 处纠错） | 918/918 `source_url` 指向自身 MVTec 24.11 页面；165/165 `example` 逐字来自官方 `Example (HDevelop)` 段；81 条 `control_tuple_broadcast` 逐条对照官方正文，78 条有依据、3 条语义纠错（`set_profile_sheet_of_light`、`set_value_matrix`、`read_image`） |
| SQLite 单一版本化数据源：内容指纹、重复/无变化/变更/失败回滚、发布前后实际版本、不可变已发布数据 | **PASS** | 真实 `index update`：`batching=918 records=918 unmatched=[]`；重复运行 `new_version=False`（幂等）；改数据 `new_version=True` 且 `content_sha` 变化；诱导失败 `failed_cleanly=True pointer_unchanged=True`（旧版本指针保留）；复原后重新发布成功 |
| 真实公共 stdio MCP 的 compact/full/batch≤10 顺序与重复项、unknown、procedure | **PASS** | 25 项真实 stdio E2E 全 PASS，含七工具、compact 仅 mode/benefit/example、full 携带 input/output/parallel/limits/source、batch 顺序与重复项保留（`['gen_circle','area_center','select_shape','gen_circle']`）、`kind=procedure`、`status=unavailable kind=unknown` |
| 七个工具、Runtime 分离、workflow 提醒仅限一处 | **PASS** | stdio 实测工具集恰为 7 个；`halcon_usage_guide(workflow)` 批量优先提醒存在、允许合法 `for`、未扩散；本票未改动 `src/halcon_mcp/server/` |
| 上下文体积、无 instructions 污染 | **PASS** | `stdio-compact-smaller-than-full — 577 vs 5046`；Server Instructions 与 Tool 描述未被改写 |
| pytest 聚焦/全量、ruff、mypy、manifest 精确匹配、真实 HALCON→SQLite→MCP E2E | **PASS** | 全量 `1191 passed, 10 skipped, 0 failed in 454.42s`（EXIT=0）；`ruff check src tests scripts packaging` → `All checks passed!`；`mypy` → `Success: no issues found in 45 source files`；`--check` 8 项 PASS 含 `manifest=2387 install=2387` |
| 核验报告原始命令、diff、SHA 与全部 PASS/FAIL/UNVERIFIED | **PASS** | `ticket-31-development.md` 记录完整；本报告 §5 补齐 Reviewer 侧命令与实测值 |
| D 盘临时文件安全清理 | **PASS** | 所有临时产物位于 gitignored `tmp/`；基线对照 worktree 已 `git worktree remove`；审查结束时 `git status --porcelain` 为空 |

---

## 3. Reviewer 独立发现并修复的缺陷

审查过程中发现 Developer 交付未识别的 3 类真实问题，均已在 Reviewer 隔离 worktree 修复并由全新独立 subagent 复核。

### 3.1 端到端门禁用例的 subprocess 超时（真实回归，阻断）

- **现象**：`tests/test_check_gate.py::test_check_sh_end_to_end_fails_without_uv_and_still_runs_static_checks` 在全量套件中失败。
- **根因**：`_run()` 的 `subprocess.run(timeout=300)` 与 pytest 的 `@pytest.mark.timeout(...)` 是两个独立上限。`check.sh` 内部还会再跑一遍整套 pytest（实测 223s），加上 deps/ruff/mypy/probe/cli 已越过 300s，subprocess 先抛 `TimeoutExpired`。只放宽 pytest 标记无效。
- **修复**：端到端用例显式传 `timeout=END_TO_END_TIMEOUT`（600s），断言体一字未改，门禁强度未被削弱。
- **验证**：单跑该用例 `225.83s → 1 passed`；独立 subagent 复跑 `219.26s → 1 passed`。

### 3.2 `set_value_matrix` 广播语义误标（数据错误，阻断）

- **现象**：标为 `control_tuple_broadcast`。
- **依据**：官方原文仅 "The number of values of Value must match the number of elements of Row and Column."，全文无 broadcast / length 1 / used for all 字样。三个元组必须等长，属逐项对应。
- **修复**：改判 `control_tuple`，并在 `limits` 写明「官方未声明长度 1 的广播规则」。

### 3.3 `read_image` 广播语义误标（数据错误，阻断）

- **现象**：标为 `control_tuple_broadcast`，是 79 条中**唯一**只靠测试宽模式 `one or more` 蒙混通过的记录。
- **依据**：官方原文只有 "One or more file names can be passed in FileName. If more than one file name is passed, an image object tuple with the corresponding number of image objects is returned."，属多文件名逐项等长对应，与本票已收紧的判定口径自相矛盾。
- **修复**：改判 `control_tuple`，`limits` 补写官方未声明长度 1 广播；同时从测试正则中移除宽模式 `one or more`，防止同类误标再次蒙混通过。分布变为 `control_tuple 369 / control_tuple_broadcast 78`。

### 3.4 配套的测试与脚本同步

- `tests/test_batching_shard10.py`：广播代表算子由 `set_value_matrix` 换成 `set_operator_timeout`（官方原文确属「1 或 N」广播）。
- `scripts/e2e_issue28_batching.py`：`BROADCAST` 同步替换，避免本票数据纠错把 #28 归档脚本打成 FAIL。
- `tests/test_batching_reconcile.py`：给依赖 `real_context` 的两条真实索引用例加 `@pytest.mark.timeout(600)`——`build_index` 真实跑 2387 算子页 + 1002 示例 + 1599 指南，单次 setup 约 123–128s，已超过 pyproject 全局 `--timeout=120`。

---

## 4. 已知非阻断项（不构成本票阻断，建议后续处理）

### 4.1 报告文字陈旧计数（文档措辞）

- `docs/runtime-acceptance/ticket-31-development.md:13` 仍写「只做**两处**有官方证据支撑的最小修正」，实际为 3 处广播语义改判 + 5 处 `source_section` 层级修正（§1 表格本身已列出 shard-05 / shard-10 / shard-09 三行）。
- 同文件 `:115` 仍写「**2 条**判定为语义错误并已纠错」，其下实际列出 3 条。
- 判定：数据、分布与结论本身正确，仅文字未随最终修复同步。**不阻断**。

### 4.2 多层级并行披露口径跨分片不一致（继承自已接受分片）

- 136 条记录的官方页面同时声明 ≥2 个并行层级，而 `parallel` 受控词表只有三档，只能取一档；其中 117 条 `limits` 未提及其余层级，仅 shard-11 的 18 条全部写了「共 N 层并行」。
- `tests/test_batching_shard11.py::test_multi_tier_parallelism_is_disclosed` 只遍历 shard-11。
- 判定：`parallel` 字段本身 909/909 与官方 Execution Information 一致；「其余层级未披露」属 shard-11 自设的更严口径，#31 AC 未作此要求，且 #31 明确不改写已接受分片内容。**不阻断**，建议后续统一口径工单。

---

## 5. Reviewer 实测证据

### 5.1 全量 pytest（最终一次）

```
1191 passed, 10 skipped in 454.42s (0:07:34)
FULL_EXIT=0 FULL_WALL=459s
```

10 项 skip 全部为 `could not import 'halcon'` 的 Runtime 用例与「真实证据不在本机」，与本票无关。

### 5.2 聚焦用例

```
pytest -q tests/test_batching_reconcile.py -k "not real"   → 20 passed, 2 deselected
pytest -q tests/test_batching_shard10.py                   → 11 passed
pytest -q tests/test_check_gate.py::test_check_sh_end_to_end_fails_without_uv_and_still_runs_static_checks
                                                            → 1 passed, 225.83s
```

### 5.3 静态检查与清单

```
ruff check src tests scripts packaging  → All checks passed!
mypy                                    → Success: no issues found in 45 source files
build_batching_manifest.py --check-only → 7 项全 PASS（manifest-self-consistent / shard-count-12 /
                                          no-duplicates total=2387 / sorted / balanced 198..199 /
                                          shard-files-exist / operator-count-matches 2387=2387）
```

### 5.4 真实端到端

- `scripts/e2e_issue31_integration.py`：25 项全 PASS，EXIT=0（独立 subagent 31f 复跑 88.1s 同样 25 项全 PASS）
- `scripts/e2e_issue28_batching.py`：15 项全 PASS，EXIT=0

### 5.5 数据实测分布

```
mode: iconic_object_array 427 / control_tuple 369 / control_tuple_broadcast 78 /
      intra_operator_parallel 32 / mixed 12
parallel: not_parallelized 494 / tuple_level 304 / internal_data_level 111 / 缺省 9
records: 918   operators: 2387   shards: 12 (199×11 + 198)
manifest: 76948 bytes  sha256 4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60
shard-09: 5f55a46a76c019d0 / 57307    shard-10: 072cb2bbecd9af83 / 96509
```

### 5.6 独立 subagent 复核

| subagent | 复核对象 HEAD | 结论 | 报告 |
| --- | --- | --- | --- |
| `independent-review-31e` | `2486306` | PASS（29 项，2 条观察项） | `tmp/independent-review-31e-report.md` |
| `independent-review-31f` | `e66a1c7` | PASS（16 项，3 条非阻断项） | `tmp/independent-review-31f-report.md` |

31f 独立确认：`_run` 显式 timeout 属修根因（断言体未改，未削弱门禁）；`read_image` 改判成立且 `limits` 三条陈述逐句可证；移除 `one or more` 后 78 条广播记录无一误杀、依赖宽模式才通过的记录为 0 条；`set_operator_timeout` 合成 HTML 与官方逐字一致；`e2e_issue28_batching.py` 15 项全 PASS。

---

## 6. UNVERIFIED 事项（如实标注，不冒充已核验）

| 事项 | 原因 |
| --- | --- |
| 918 条收录 / 1469 条不收录的划分是否最优 | 需对 1469 条未记录算子做全量二次研究，超出本票 AC 范围；本票只核验「已收录者是否确有官方依据」 |
| `content_sha` 具体哈希值跨会话可复现性 | `_content_fingerprint` 把 `sources.path` 计入摘要，各 worktree 的 `--home` 绝对路径不同，哈希必然不同；**发布语义（幂等 / 变化发布 / 失败保留旧版）已独立复现并全部 PASS** |
| 合并与最终代码审查 | 属编排职责，不在 Reviewer 权限内 |

---

## 7. 结论

Issue #31 全部验收条款通过，独立复核无阻断项。

**review_passed。**
