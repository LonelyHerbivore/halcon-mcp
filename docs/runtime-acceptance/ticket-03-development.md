# Ticket #3 开发交付报告：图像身份与 Golden 证据链

- 票据：`docs/tickets/halcon-runtime-local-loop/02-image-identity.md`（#3，父票 #1）
- 分支：`implement/local-loop-m12`
- 固定基线（base_sha）：`b0180ed9dadf38c54c62728e2b40b20fba23b50e`
- 交付 HEAD：`e43838d`（返修提交；前序检查点 `6af377d`、`49baf26`）
- 报告时间：2026-10-25T06:23Z（UTC）／2026-10-25T14:23+08:00（本地）
- 执行环境：Windows 11 Pro 10.0.22631，HALCON 24.11.1.0（HDevelop），Python 3.12
- 授权边界：原图、原脚本、官方资源全程只读；未执行 Setup、未安装软件、未修改系统环境/ACL、未 push、未 Release

## 1. 结论摘要

| 验收项 | 结论 | 依据 |
|---|---|---|
| AC1 单图/多图身份映射、SHA-256 绑定实际执行输入、声明冲突、同路径替换 | PASS | §4.1、§5 |
| AC2 异图明确冲突 / 身份缺失 UNVERIFIED / 同图继续评价 | PASS | §4.2、§5 |
| AC3 sweep 与 compare 一致核验，保留运行标识/原图指纹/标注指纹/审核记录/证据定位 | PASS | §4.3、§5 |
| AC4 原件只读、执行前后指纹核对、原图/显示图/派生材料区分 | PASS | §4.4、§6 |
| AC5 公开 MCP 覆盖同图/异图/缺失/替换/多图 + 真实 HALCON 验证身份对应运行输入 | PASS | §4.5、§5 |
| AC6 独立 B 验收 | 由用户授权改为「同会话双轴并行审查」 | §3 |

全量测试：无 HALCON 绑定 730 passed / 6 skipped；带绑定 784 passed。`scripts/check.sh` 退出码 0。

## 2. 交付内容

### 2.1 提交

| 提交 | 内容 |
|---|---|
| `49baf26` | 图像身份映射与 Golden 证据链：显式映射、冲突错误、替换检测 |
| `6af377d` | P1 输入来源分级：执行绑定证据收敛为 `iconic_input` + 稳定指纹 |
| `e43838d` | 审查返修：冲突即拒绝、compare 证据分类、真实 HALCON 身份覆盖 |

### 2.2 代码改动面

- `src/halcon_mcp/runtime/contract.py`：`INPUT_SOURCE_STATIC/ICONIC/DECLARED`；新增 `snapshot_hashes()`（执行前快照，不带来源标签）；`hash_inputs()` 接受 `(path, source)` 并按证据强度合并。
- `src/halcon_mcp/runtime/controller.py`：执行前采样输入指纹，执行后核对稳定性，产出 `sha256_before` / `content_changed`；`iconic_input` 只认 Worker 回执 `applied_iconic_inputs`。
- `src/halcon_mcp/runtime/experiment_contract.py`：8 种 `reason_kind`；`resolve_image_identity()` 区分「实际加载的图标输入集合」与「稳定性合格的 binding 集合」；`_binds_execution()` 要求 `iconic_input` + 前后指纹均为有效 64 位小写十六进制且相等。
- `src/halcon_mcp/runtime/sweep.py`：`identity_conflict_error()`；`_evidence_artifacts()` / `_compare_evidence_artifacts()` 三分类；`_evidence_key()` 路径归一化。
- `src/halcon_mcp/runtime/tools.py`、`server/runtime_mcp_server.py`、`cli/main.py`：`sweep_parameters` / `compare_runs` 暴露 `image_path`。
- `docs/runtime-mcp-interface.md`：证据分级表、指纹时序、稳定性要求、冲突即拒绝、compare artifacts、CSV 列序说明。

### 2.3 测试

- `tests/test_runtime_image_identity.py`：56 个用例（映射、冲突、替换、sweep/compare、Golden 证据、公开 MCP、来源分级、时序、多图不稳定）。
- `tests/test_runtime_experiment_halcon.py`：新增 2 个真实 HALCON 身份用例（AC5）。
- `tests/test_runtime_experiment.py`、`tests/test_runtime_tools.py`、`tests/test_runtime_controller.py`：随契约变化同步。

## 3. 审查安排（AC6 替代方案）

用户授权：不再派独立 Orca B，改由同一 Claude Code 会话内做**双轴并行**代码审查。

| 轴 | 子代理 | 会话 | 回传时间 | 原文 |
|---|---|---|---|---|
| Standards | `standards-review` | `session-e01fd1f1` | 2026-10-25T00:45:31.525Z | `tmp/local-loop/ticket-03/review-standards-r1.md` |
| Spec（首次） | `spec-review` | `session-e01fd1f1` | 2026-10-25T00:52:24.156Z | 429 失败，`review-spec-r1-failed.md` |
| Spec（重跑，逐字正文） | `spec-review-r2` | `session-f39e1ef9` | 2026-10-25T03:13:36.103Z | `tmp/local-loop/ticket-03/review-spec-r2-sendmessage-verbatim.md` |
| Spec（重跑，末轮摘要） | `spec-review-r2` | `session-f39e1ef9` | 2026-10-25T03:14:14.607Z | `tmp/local-loop/ticket-03/review-spec-r2-final-assistant-summary.md` |

Spec 轴原文的准确定位：转录 `agent-aspec-review-r2-efb00d1c7cdfe469.jsonl` 第 154 行（1-based），
工具调用 `SendMessage`，call id `call_00_0nASEXajqnNzMWfOlybE9650`，
记录 timestamp `2026-10-25T03:13:36.103Z`（UTC）／`2026-10-25T11:13:36+08:00`（本地）。
该行是**真正发出的正文**；`review-spec-r2-final-assistant-summary.md` 是同一子代理结束轮次的
assistant 摘要，两者结论一致但措辞不同，已分别命名，未覆盖任何旧证据。

`Skill(code-review)` 的真实调用来源（协调者只读定位）：`C:/Users/asus/.claude/projects/D--Halcon-MCP/e01fd1f1-a2b2-4809-910b-d9bd532f9562.jsonl:4470-4473`，`call_00_ET_gAqQXwu6Jy458QM9Nzaf3154`，2026-10-25T00:42:20.629Z，`success=true` / `Launching skill: code-review`。

Spec 轴首次执行失败原文：

```
API Error: Request rejected (429) · All credentials for model Cline-deepseek-v4.1-flash are cooling down (last error: Error 429: You have reached your monthly Clinepass limit. The limit resets in 13d
```

该次**没有产出任何评审意见**，按执行失败记录，不视为「无问题」。

## 4. 返修明细

### 4.1 Standards 硬性违规

| # | 位置 | 修复 |
|---|---|---|
| S1 | `runtime-mcp-interface.md:472` | `identity_conflict` → `image_identity_conflict` |
| S2 | `:537` | 「六种」→「八种」reason_kind |
| S3 | `:596` | golden 字段表补齐 `source_image_path` / `annotation_sha256` / `review_record` |
| S4 | `:626` | sweep.csv 不再声称携带 `images/` 路径，指向 `artifacts.display` |

### 4.2 Spec 轴

| 项 | 处置 |
|---|---|
| AC5 缺真实 HALCON 身份覆盖 | `tests/test_runtime_experiment_halcon.py` 新增 2 例（Procedure 图标输入 + compare matched/conflict 反转对照） |
| AC5 公开 MCP 缺「同图 → matched」正向 | 新增 `test_mcp_sweep_matched_same_image_reaches_precision` |
| AC3 冲突仍 `ok=true` | 新增 `identity_conflict_error()`，sweep/compare 冲突时 `ok=false` + 结构化 error，保留全部历史 |
| AC4 compare 缺 artifacts | 新增 `_compare_evidence_artifacts()`；derived 只登记真实存在文件 |
| 文档 golden 字段 / reason 数量 | 见 S2/S3 |
| `any(content_changed)` 过宽 | 收窄为只检查本次判定依赖的候选 |
| `_evidence_artifacts` 路径未归一化 | 引入 `_evidence_key()`；去重分支回填指纹与来源 |
| `annotation_sha256` 同义反复 | 改用独立实现的规范化 JSON + SHA-256 期望值 |

### 4.3 协调者追加的两项验收点

1. **compare 证据路径**：`derived.compare_json` 原先写占位符 `<evidence_dir>/compare_*.json`，改为真实落盘路径并回填指纹；无 `evidence_dir` 时该条不出现；`shapes_json` 只在磁盘文件确实存在时登记。
2. **去重分支回填**：`image_path` 同时出现在 `input_paths` 时，升级为 `source_image` 的同时回填真实 `sha256` / `sha256_source` / `source`。

### 4.4 多图假匹配（协调者指出的关键失败路径）

原实现只用「稳定性合格的 binding」判「是否只有一个输入」，导致「A 稳定 + B 也是 iconic 但不稳定」被误判成单图 `matched`。修复为两个集合分开判断：

- `iconic`：实际被 Worker 回执确认加载的图标输入（含不稳定项）——构成多图歧义；
- `binding`：其中稳定性也成立的部分——只有它能支撑 `matched` / `conflict`。

配套覆盖（**公开 `compare_runs` MCP handler**，见 §4.6）：

| 场景 | 期望 | 结果 |
|---|---|---|
| A 稳定 + B `content_changed`，无映射 | UNVERIFIED | PASS |
| A 稳定 + B 缺执行前指纹，无映射 | UNVERIFIED（`input_stability_unproven`） | PASS |
| A 稳定 + B 前指纹为 `null`，无映射 | UNVERIFIED | PASS |
| A 稳定 + B 前指纹不匹配，无映射 | UNVERIFIED | PASS |
| 显式映射到稳定 A | matched | PASS |
| 显式映射到不稳定 B | UNVERIFIED（`input_stability_unproven`），不报 conflict | PASS |
| 无关 declared 输入运行期变化 | 仍 matched | PASS |

### 4.6 同会话补修（本轮 Dispatch）

原 Dispatch 结算后，协调者指出四项未落实，本轮补齐：

| # | 问题 | 处置 |
|---|---|---|
| 1 | `compare_json` 自身摘要：磁盘 `null`、内存 `digest`，旁注却称「完全同构」 | 写盘后不再改写 `artifacts`；文件项摘要保持 `null` 并写明「见 `evidence.sha256`」；外部摘要字段 `evidence.sha256` 保留既有惯例；测试显式排除该字段后逐字段比对磁盘与内存 |
| 2 | `_compare_evidence_artifacts` 的 `source_image` 写死 `declared`/`disk`，`seen` 预占后跳过同路径 run iconic 观测 | 先建 run 观测索引；执行指纹与执行来源优先，磁盘当前摘要如需保留改用独立字段 `disk_sha256` 并加 `note`；sweep 与 compare 均通过公开 MCP handler 验证 |
| 3 | 多图回归只调内部 `ec.resolve_image_identity`，报告却称公开入口 | 新增 7 条公开 `compare_runs` handler 用例（B 的四种不稳定形态 + 显式映射 A/B + 无关 declared 变化） |
| 4 | `review-spec-r2.md` 是末轮 assistant 摘要，却标称逐字原始回传 | 从转录第 154 行提取真实 `SendMessage` 正文另存 `review-spec-r2-sendmessage-verbatim.md`（call id、UTC/本地时间齐备）；旧文件改名 `review-spec-r2-final-assistant-summary.md` 并写清性质，未覆盖任何旧证据 |

### 4.5 Smell 处置

| # | 处置 |
|---|---|
| J1 `INPUT_SOURCES` 无调用点 | 采纳：删除导出 |
| J2 执行前快照借用 `INPUT_SOURCE_DECLARED` | 采纳：新增 `snapshot_hashes()` |
| J3 `observed_shas` / `observed_sources` 重复推导 | 采纳：合并为 `_observed_index()` 一次推导 |
| J4 `summarize_identities` 重复取身份块 | 采纳：先规整成一份列表 |
| J9 唯一输入取 sha 两处同形 | 采纳：统一走 `_single_input_sha()` |
| J5 去重键三套并存 | 本票不改：分层有意（写盘记录 vs 身份映射），统一会改变既有 `run.json` 的 `path` 形状 |
| J6 `hash_inputs` 的 `Path \| tuple` 签名 | 本票不改：会牵动 controller/sweep 多处与既有测试 |
| J7 身份逻辑散落四处 | 本票不改：contract 打标、experiment_contract 解释、sweep 汇总是有意分层 |
| J8 CLI `--image` vs `--input` | 本票不改：`--image` 已在文档与 stdio 证据中固定，改名属接口变更 |

## 5. 证据与命令

所有日志保留完整输出与真实退出码（`set -o pipefail` + `PIPESTATUS`），逐轮使用新路径。

| 用途 | 日志 | 结果 |
|---|---|---|
| 冲突 `ok=false` 定向 RED | `tmp/local-loop/ticket-03/red-07-conflict-ok-false.txt` | 1 failed（`assert True is False`），EXIT=1 |
| 冲突 `ok=false` GREEN | `green-07-conflict-and-scope.txt` | 45 passed，EXIT=0 |
| content_changed 范围 RED | `red-08-content-changed-scope.txt` | 1 failed（`unverified != matched`），EXIT=1 |
| 证据路径 GREEN | `green-09-evidence-path.txt` | 48 passed，EXIT=0 |
| 独立标注指纹 | `green-10-annotation-independent.txt` | 48 passed，EXIT=0 |
| 公开 MCP 同图正向 | `green-11-mcp-matched.txt` | 49 passed，EXIT=0 |
| AC5 真实 HALCON | `green-12-ac5-halcon.txt` | 2 passed，EXIT=0 |
| 真实 HALCON 实验全集 | `green-13-halcon-suite.txt` | 16 passed，EXIT=0 |
| 纯逻辑全集 | `green-14-logic-suite.txt` | 266 passed，EXIT=0 |
| 多图不稳定 RED | `red-12-multi-iconic.txt` | 2 failed，EXIT=1 |
| 多图不稳定 GREEN | `green-18-multi-iconic.txt` | 53 passed，EXIT=0 |
| 证据回填 GREEN | `green-21-evidence-paths.txt` | 56 passed，EXIT=0 |
| 全量（无绑定） | `green-22-full-no-binding.txt` | 730 passed / 6 skipped，EXIT=0 |
| 全量（带绑定）@ `e43838d` | `green-23-full-with-binding.txt` | 784 passed，EXIT=0 |
| `scripts/check.sh` @ `e43838d` | `check-sh-r3.txt` | ALL CHECKS PASSED，EXIT=0 |
| stdio 身份验收 @ `e43838d` | `stdio-r6.txt` | PASS 16 / FAIL 0 / SKIP 0，EXIT=0 |
| M9 回归 @ `e43838d` | `regress3-e2e_m9_runtime.txt` | PASS 20 / FAIL 0 |
| M10 回归 @ `e43838d` | `regress3-e2e_m10_inspector.txt` | PASS 51 / FAIL 0 |
| M11 回归 @ `e43838d` | `regress3-e2e_m11_viewport.txt` | PASS 38 / FAIL 0 / UNVERIFIED 1 |
| M12 回归 @ `e43838d` | `regress3-e2e_m12_experiment.txt` | PASS 32 / FAIL 0 / UNVERIFIED 1 |

同会话补修轮次（本轮 Dispatch，HEAD `747994e` + 未提交改动）：

| 用途 | 日志 | 结果 |
|---|---|---|
| compare 自摘要一致性 RED | `red-14-compare-self-digest.txt` | 1 failed（`sha256` 应为 `None` 实为 digest），EXIT=1 |
| compare 自摘要一致性 GREEN | `green-25-compare-self-digest.txt` | 56 passed，EXIT=0 |
| compare 来源回填 RED | `red-15-compare-source-backfill.txt` | 1 failed（`declared != iconic_input`），EXIT=1 |
| compare 来源回填 GREEN | `green-26-compare-source-backfill.txt` | 58 passed，EXIT=0 |
| sweep 公开 handler 去重回填 | `green-27-mcp-sweep-backfill.txt` | 1 passed（补测直接 GREEN），EXIT=0 |
| 公开 compare 多图回归 | `green-28-mcp-multi-image.txt` | 7 passed（补测直接 GREEN），EXIT=0 |
| 身份全集 | `green-29-identity-full.txt` | 66 passed，EXIT=0 |
| 定向套件 | `green-30-targeted-suite.txt` | 214 passed，EXIT=0 |
| 全量（带绑定）最终 | `green-31-full-with-binding.txt` | 794 passed，EXIT=0 |
| `scripts/check.sh` 最终 | `check-sh-r4.txt` | ALL CHECKS PASSED，EXIT=0 |
| stdio 身份验收 最终 | `stdio-r7.txt` | PASS 16 / FAIL 0 / SKIP 0，EXIT=0 |
| 真实 HALCON 身份复验 | `green-32-halcon-identity-recheck.txt` | 4 passed（AC5 ×2 + T12-4 ×2），EXIT=0 |

静态检查（最终）：`ruff check src tests` 通过（`All checks passed!`）；`mypy src` 40 个源文件无问题。

原件指纹：`source-fingerprints-before.json` 与 `source-fingerprints-after-r4.json` 逐项相同，`SOURCE_UNCHANGED = YES`。

**证据适用范围**：M9–M12 真实回归（`regress3-e2e_*`）是在 `e43838d` 检查点跑出的，未在本轮最终改动后重跑——本轮改动只触及 `sweep.py` 的 compare 证据块与测试，未触及 M9/M10/M11 路径；M12 的 compare 行为已由 `green-28` / `green-31` / `green-32` 与 `stdio-r7` 覆盖。

## 6. 失败路径与如实披露

1. **Spec 轴首次执行 429**：未产出任何评审意见，已按失败记录并重跑（§3）。
2. **P1 中间态误判**：`_binds_execution` 曾允许「有 iconic 标记但缺执行前指纹」通过，已收窄为显式稳定性成立。
3. **多图假匹配**：`binding` 单集合判断把「A 稳定 + B 不稳定」误判成单图 matched，由协调者指出后修复（§4.4）。
4. **先实现后补测试（如实披露）**：compare 冲突 `ok=false` 与 compare artifacts 两条用例，是在实现落地后补写的断言，随后以 `red-12` 系列重新确认了多图场景的真实 RED→GREEN 顺序。`red-07` / `red-08` 是真正的先 RED 后 GREEN。
5. **证据覆盖事故（如实披露）**：P1 阶段曾用 `rm -rf` 重建 `p1b-green` / `p1b-red` 并覆盖 `green-05` / `red-05` 日志。可恢复来源为 git 历史与协调者快照 `tmp/local-loop/ticket-03-coordinator-snapshot-20261025T0039Z/`；自该反馈起全部改用新路径（r6/r7 及 regress3 系列），不再删除或覆盖既有证据。
6. **换行往返（如实披露）**：返修中一度把本票七个文件整体改为 CRLF 又改回 LF，造成一次大范围 diff 噪声；经 `git ls-files --eol` 核实，`contract.py` / `controller.py` 索引为 CRLF、其余五个为 LF，已按各文件原始格式恢复，最终 `git diff --numstat` 行数与真实改动一致。`git diff --check` 对这两个 CRLF 文件的新增行报 trailing whitespace，与前序提交 `6af377d` 表现一致，属仓库既有格式，未改 Git 配置。
7. **`_load_run_geometry` 缺 `run_dir`**：compare artifacts 拼 `shapes.json` 路径时暴露，已补该字段。
8. **提交前与完成前未处理全部消息（如实披露）**：原 Dispatch 在提交 `e43838d` 与发送 `worker_done` 之前，编排邮箱里仍有 `msg_64465413f8e8`、`msg_be10e004c5e5`、`msg_747419c21bd8` 未处理，导致当时报告给出的 AC PASS 结论缺少这几条要求对应的证据。本轮 Dispatch 已补齐 §4.6 的四项并重新验证；本报告 §8 的结论以本轮最终证据为准。
9. **compare 自身摘要的固定点问题（如实披露）**：`e43838d` 曾在写盘后回填 `artifacts.derived[compare_json].sha256`，使磁盘与内存不一致而旁注声称「完全同构」。本轮改为文件项保持 `null`、外部字段 `evidence.sha256` 回传，避免设计「包含自身摘要」的固定点。

## 7. 遗留风险

1. **主程序 sweep 恒为 UNVERIFIED**：按协调者裁决 A，`sweep_parameters` 只把 `input_paths` 当 `declared` 传入。要拿到可支撑 `precision` 的身份证据，需用 `run_hdevelop(iconic_inputs=...)` 执行 Procedure 再 `compare_runs`。Procedure 输入扩展留给 #6 票。
2. **动态路径无法静态证明**：`ImagePath := '...'` 后 `read_image(Image, ImagePath)` 保持 `unverified`，不引入通用 HDevelop 解释器。
3. **`hash_inputs` 的 `Path | tuple` 签名**（J6）与去重键三套并存（J5）为已知技术债，本票按最小改动原则未处理。
4. **AC6 独立 B 未执行**：按用户授权以同会话双轴审查替代，审查者与被审代码同源，独立性弱于全新 B 会话。
5. **人工审核**：Golden 的**真实人工审核**仍待用户执行。本票证据里出现的审核元数据分两类，不能混为一谈：
   - **契约测试的合成审核元数据**：`tests/` 中 `_formal_golden()` 等构造的 `review={reviewer, reviewed_at, method, annotation_sha256, record}` 与 `purpose=formal_review`，只用于验证「证据齐全时判定链路如何走」，不代表任何人真的逐枚看过；
   - **机制演示**：`stdio-r6.txt` / `stdio-r7.txt` 的 S2 用例以 `purpose=formal_review / verified=True` 写出一份 Golden，同样是验证写入与校验逻辑（用例标题已标「机制演示」），不是精度验收结论；
   - **真实 HALCON 身份用例**：`tests/test_runtime_experiment_halcon.py` 的 AC5 用例使用 `purpose=mechanism_test`，只验证身份判定与 compare 链路。

   三类都不构成人工精度验收；真正的 `formal_review` Golden 与逐枚审核记录仍待用户产出。

## 8. 验收结论

以下结论以**本轮补修后的最终证据**为准（`green-29`…`green-32`、`check-sh-r4.txt`、`stdio-r7.txt`），不再沿用补修前的表述。

| 验收项 | 最终结论 | 支撑证据 |
|---|---|---|
| AC1 单图/多图身份映射、SHA-256 绑定实际执行输入、声明冲突、同路径替换 | PASS | `green-29`、`green-31`、`stdio-r7` S1/S6 |
| AC2 异图明确冲突 / 身份缺失 UNVERIFIED / 同图继续评价 | PASS | `green-29`、`stdio-r7` S5/S8b/S8c |
| AC3 sweep 与 compare 一致核验，保留运行标识/原图指纹/标注指纹/审核记录/证据定位 | PASS | `green-25`（磁盘与内存一致）、`green-26`/`green-27`（来源回填）、`stdio-r7` S8/S9 |
| AC4 原件只读、执行前后指纹核对、原图/显示图/派生材料区分 | PASS | `green-25`/`green-26`、`stdio-r7` S9、`SOURCE_UNCHANGED = YES` |
| AC5 公开 MCP 覆盖同图/异图/缺失/替换/多图 + 真实 HALCON 验证身份对应运行输入 | PASS | `green-28`（公开 compare 多图 7 条）、`green-32`（真实 HALCON AC5）、`stdio-r7` S7b/S7c/S10 |
| AC6 独立 B 验收 | 用户授权改为同会话双轴并行审查 | §3，两轴意见已全部落地或记录不采纳理由 |

全量：带 HALCON 绑定 794 passed（`green-31`）；`scripts/check.sh` ALL CHECKS PASSED（`check-sh-r4`）；ruff / mypy 干净。

**未达成或需外部输入的部分**：真实人工审核 Golden（§7.5）；主程序 sweep 的 `precision` 路径需 #6 票扩展 Procedure 输入。

**遗留风险**见 §7，其中第 1、4 项需后续票或用户决策。
