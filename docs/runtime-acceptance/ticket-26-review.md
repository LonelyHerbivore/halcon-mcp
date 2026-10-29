# Issue #26 独立评审记录：批处理知识分片 08/12

- 日期：2026-10-29（+08:00）
- 角色：独立 Claude Code Reviewer（Orca 派发，task_77dfc2498985）
- 被审对象：Developer 任务 task_f58510989a69，提交 `3255b293c7f08552f26cdd7f1f0712371122ec87`
  （分支 `LonelyHerbivore/halcon-issue17-26-developer`）
- 评审最终 HEAD：以分支 `LonelyHerbivore/halcon-issue17-26-reviewer` 的 HEAD 为准（本报告提交后可能再追加纯文档提交）；本报告成文时 HEAD 为 `466bac920940a4067071d60b5efe162c356f2ba5`（分支
  `LonelyHerbivore/halcon-issue17-26-reviewer`），评审期间提交序列：
  `7ab75c9`（首轮 4 类 20 条修复）→ `86754a3`（证据）→ `5324c58`（补修 18 条章节指针）
  → `335adbf`（清理误提交的 0 字节残留文件）
- 评审 worktree：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-26-reviewer`
- 契约基线：`docs/specs/halcon-operator-batching-knowledge.md`（#18 冻结）、ADR-0007
- 官方依据：本机 `F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/*.html`
  （页面版本 24.11.1.0）

## 1. 评审方法（不采信 Developer 自述）

全部结论由 Reviewer 自己回读官方 HTML 重新计算，Developer 报告中的统计、SHA 与
「199 个页面全部存在」等说法均作为待验证主张处理。

自建核验脚本覆盖 8 个维度：

1. **归属与去重**：82 条全部落在清单 `shards[7].operators`（199 个）内，算子名唯一且升序；
2. **字段契约**：82 条全部通过 `parse_record`；无 status/review_status/verified/unsupported/unknown；
3. **parallel 一致性**：逐条比对官方 `Execution Information` 三种表述；
4. **引文逐字性**：`input_rule` / `output_rule` / `limits` 里所有 `“…”` 引文回读官方正文逐字匹配；
5. **参数类型一致性**：`input_rule` / `output_rule` 点名的参数是否真为官方 `-array` 参数，
   且 io 方向（input/output、object/control）正确；
6. **mode 与参数种类一致性**：`iconic_object_array` 必须有 `input_object(-array)`，
   `control_tuple` / `control_tuple_broadcast` 必须有 `input_control(-array)`；
7. **example 真实性**：20 条案例逐字回读官方 `Example (HDevelop)` 段，并检查是否落在注释行；
8. **覆盖完整性**：117 个无记录算子逐个解析官方参数表，复核「无 `-array` 输入」与
   「聚合/配置类」两类排除理由是否成立。

## 2. 发现并已修复的缺陷（4 类，38 条记录）

### 缺陷 1：`projective_trans_object_model_3d` mode 与参数种类错配（事实性）

- 官方参数表：`ObjectModel3D (input_control) object_model_3d(-array)`，
  `ObjectModel3DProjectiveTrans (output_control) object_model_3d(-array)`。
- 原记录：`mode = iconic_object_array`，`benefit` 称「输入图标对象 ObjectModel3D」。
- 问题：`object_model_3d` 是 HALCON 句柄（`input_control`），归为图标对象数组错误，
  会让 Agent 以为该参数是 HObject 类图标对象。同片其他 3D 句柄算子
  （如 `affine_trans_object_model_3d`）都用 `control_tuple*`，本片此条自相矛盾。
- 修复：`mode` 改为 `control_tuple`，`benefit` / `input_rule` 改为「输入控制参数
  ObjectModel3D…3D 对象模型句柄」。

### 缺陷 2：`source_section` 未覆盖引文实际出处（可追溯性）

- 首轮发现 17 条记录的 `output_rule` 逐字引用官方 **Description** 段原文
  （`moments_region_2nd` 系列 7 条、`orientation_region`、`pluecker_*` / `point*_to_pluecker_line`
  4 条、`pose_compose`、`pose_invert`、`move_rectangle`、`mult_image`、`phase_correlation_fft`），
  但 `source_section` 只写 `Parameters / Execution Information`。
- 违反 #26 AC「注明文档版本与章节」的可复核要求：按声明的章节指针找不到该原文。
- 修复：这 17 条的 `source_section` 前置 `Description / `，使指针覆盖真实出处。

**首轮修复不完整，经独立 subagent 复核后追加第二批 18 条。** 首轮脚本按正文文本标记
（`Name` / `Signature` / `Description`…）切段，遇到「Description 后紧跟 Attention 再跟
Execution Information」这类没有 Attention 段的页面会漏判，导致另有 18 条同类记录未被覆盖。
第二批按 `<h2 id="sec_*">` 边界重新切段、并对每条引文做「章节归属 + 原文偏移反查 +
`difflib` 逐字符比对」三重互证后确认：

`min_image`、`moments_points_xld`、`moments_xld`、`obj_to_integer`、
`orientation_points_xld`、`orientation_xld`、`polar_trans_region`、`polar_trans_region_inv`、
`pose_to_dual_quat`、`pose_to_quat`、`project_3d_point`、`project_hom_point_hom_mat3d`、
`project_point_hom_mat3d`、`projection_pl`、`projective_trans_hom_point_3d`、
`projective_trans_pixel`、`projective_trans_point_2d`、`projective_trans_point_3d`
—— 共 18 条，同样前置 `Description / `。

修复后按 `<h2 id>` 切段复验：引文章节缺口 **0 例**；全片共 35 条记录的 `source_section`
含 `Description`。

### 缺陷 3：`opening_seg` 收录的「案例」是注释，不是真实调用（AC 第 3 条）

- 官方 `Example (HDevelop)` 段实际内容：
  ```
  * Simulation of opening_seg
  * opening_seg(Region,StructElement,RegionOpening):
      erosion1(Region,StructElement,H1,1)
      connection(H1,H2)
      dilation1(H2,StructElement,RegionOpening,1)
  ```
  `opening_seg(...)` 那一行以 `*` 开头，是注释，官方并未给出真实调用。
- 原记录把它当 `example` 收录，等于把注释冒充实例，违反「找到官方 HDevelop Example 时
  才附具体调用」。
- 修复：删除 `example` / `example_source`，`limits` 如实说明「官方 HDevelop 段只给出
  注释形式的模拟说明，没有真实调用」，`source_section` 相应去掉 Example 段。

### 缺陷 4：`median_image` limits 中文错字（表述正确性）

- 原文「每像素耗时任掩膜高度增加而上升」，「任」应为「随」。
- 修复：改为「每像素耗时随掩膜高度增加而上升」。

## 3. 复核为通过、未作改动的项

| 维度 | 结论 | 证据 |
| --- | --- | --- |
| 归属 / 去重 / 排序 | PASS | 82 条全在 `shards[7].operators` 内，唯一、升序 |
| 字段契约 | PASS | 82 条 `parse_record` 全通过；无逐算子状态字段 |
| `parallel` 与官方 Execution Information | PASS | 82/82 一致（`tuple_level` 62 / `not_parallelized` 11 / `internal_data_level` 9） |
| 引文逐字性 | PASS | 全部 `“…”` 引文在官方正文中逐字命中（0 例不符） |
| 参数类型与 io 方向 | PASS | 81 条 `input_rule`、45 条 `output_rule` 点名的参数均为官方 `-array` 且方向正确 |
| mode 与参数种类 | PASS（修复后） | 64 `iconic_object_array` 均有 `input_object(-array)`；17 `control_tuple` + 1 broadcast 均为 `input_control(-array)` |
| example 逐字与段位 | PASS（修复后） | 20/20 逐字命中官方 `Example (HDevelop)` 段，且均非注释行 |
| 无加速断言 | PASS | `benefit` / `limits` 不含 加速/提速/更快/性能提升/speedup |
| 未收录 117 个算子的分类 | PASS | 逐个解析官方参数表：65 个无 `-array` 输入；52 个有 `-array` 但属聚合/配置/句柄对，A+B+B2+C = 64+20+28+5 = 117 自洽 |
| 跨片与共享文件 | PASS | `git diff 9634d78..3255b29` 仅新增 `shard-08.jsonl`；未改清单、其他分片、导入器、产品代码、Setup |
| 清单与安装一致 | PASS | `--check-only` 全 PASS；`operator_count` 2387 == 12 片之和 |

## 4. 修复后复验（Reviewer 亲自执行）

```
# 数据核验（自建脚本）
records 82  PROBLEMS 0                       # 引文逐字性
mode/kind 一致性 issues: 0                    # J/K/L 三项
引文实际章节 vs source_section: 0             # 35 条已修正（17 + 18）
example 逐字回读: 0 不符

# 聚焦测试
PYTHONPATH=src python -m pytest -q tests/test_batching_shard08.py \
  tests/test_batching_knowledge.py tests/test_batching_shard02.py \
  tests/test_batching_shard05.py tests/test_batching_shard06.py \
  tests/test_batching_shard07.py
→ 78 passed

# 清单自洽
python scripts/build_batching_manifest.py --check-only
→ 7 项全 PASS

# 真实端到端（真实 HALCON 24.11 → index update → SQLite → stdio）
python scripts/e2e_issue26_batching.py --home <review worktree>/tmp/e2e-home2
→ 13 项全 PASS，batching=518 records=518 unmatched=[] operators=2387 tools=7
```

## 5. 修复后指纹

| 项目 | 值 |
| --- | --- |
| 策编记录数 | 82（199 个冻结算子中） |
| 有官方案例 / 无官方案例 | 20 / 62 |
| 无策编记录的算子 | 117 |
| `mode` 分布 | `iconic_object_array` 64、`control_tuple` 17、`control_tuple_broadcast` 1 |
| `parallel` 分布 | `tuple_level` 62、`not_parallelized` 11、`internal_data_level` 9 |
| 带 `limits` 的记录 | 19 |
| `shard-08.jsonl` SHA-256 | `6edeadf02142dbd475f0317b86e31ec3494e3e116955620a347126a21db938a4` |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |

## 6. 剩余边界（UNVERIFIED）

1. **收录判定口径的人工复核**：82 条收录与 117 条不收录的划分依据官方原文由研究方做出，
   本次评审只验证了「记录所述内容与官方原文一致」「排除理由在官方参数表上成立」，
   未对每条收录价值做二次独立研究判断。
2. **B 类证据强度**：11 条 `not_parallelized` 仅凭参数类型 `-array`，无正文批量表述作为
   第二重佐证，证据强度弱于 A 类。
3. **未做 Runtime 实测**：#26 不要求逐算子运行，本次未执行任何算子，不宣称任何性能结论。
4. **HALCON 24.11 之外的版本**：未覆盖（规格 Out of Scope）。

## 6.1 独立复核结论与卫生清理

两轮真正独立的 subagent 复核（各自只读、自建脚本回读官方 HTML，不采信本报告）：

- 第 1 轮：判定 **review_failed**，指出首轮修复只覆盖 17 条，另有 18 条同类章节指针缺口
  （原因：首轮脚本按正文文本标记切段，漏判「Description 后无 Attention 段」的页面）。
- 第 2 轮：在补修后判定 **review_passed**，6 项检查期望值全部达成（章节缺口 0、引文 miss 0、
  parallel mismatch 0、mode 违规 0、指纹一致、聚焦 78 passed），并额外做了反向核对
  （35 条声明 Description 的记录均至少有一条引文确实落在 Description 段，0 条过度声明）。
  同时指出一处非阻塞卫生问题：提交 `5324c58` 误纳入 0 字节残留文件「边界切段」。

该卫生问题已在 `335adbf` 清除（仅删除空文件，未改任何数据或文档内容）。

## 7. 结论

Developer 交付的 shard-08 主体结构、字段契约、覆盖统计与端到端链路均可复现且成立；
本次独立复核发现并修复了 4 类共 38 条记录的实际缺陷（1 条 mode/参数种类错配、
35 条章节指针不覆盖引文出处、1 条注释冒充实例、1 条中文错字）。其中章节指针缺陷分两批
修复：首轮 17 条，经独立 subagent 复核指出首轮切段方法漏判后又补修 18 条。修复后数据核验
0 问题、聚焦测试 78 passed、清单自洽全 PASS、真实 stdio 端到端 13 项全 PASS。

判定：**review_passed**（在剩余 UNVERIFIED 边界如实披露的前提下）。
