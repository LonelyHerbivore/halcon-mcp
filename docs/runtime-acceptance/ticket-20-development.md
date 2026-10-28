# Issue #20 开发报告：HALCON 批处理知识研究 02/12（固定算子分片）

- 日期：2026-10-28（+08:00）
- Issue：[#20 HALCON 批处理知识研究 02/12：固定算子分片](https://github.com/LonelyHerbivore/halcon-mcp/issues/20)，父规格 #17
- 上游依赖：#18（批处理知识最小纵向切片，已完成并合入）
- 分支：`LonelyHerbivore/halcon-issue17-20`（独立 worktree）
- 基线：`integration/issue-16`（`6621402`），本票基线 `git merge-base --is-ancestor integration/issue-16 HEAD` → 0
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、Issue #20 六条 AC
- 本票范围：**只改**本片策编数据、来源证据、聚焦测试、中文报告。未改导入器、数据契约、其他分片、七个 MCP 工具、Runtime MCP

## 1. 交付概要

按 #18 冻结的分片边界，完成 **shard-02（02/12）** 的逐算子官方文档研究，产出本片独立的
策编数据：

- 策编数据：`knowledge/batching/shards/shard-02.jsonl`，30 条结构化记录
- 来源：本机 HALCON **24.11.1.0** 官方页 `doc/html/reference/operators/<name>.html`
- 聚焦测试：`tests/test_batching_shard02.py`，9 个用例
- 证据回执：`docs/runtime-acceptance/ticket-20-{e2e,pytest,ruff,mypy,manifest-check,coverage}.txt`

七工具数量、Knowledge/Runtime 分离、索引/版本契约、stdio 纯净性均未改动。

## 2. 研究口径（可复核，不含猜测）

只登记**官方文档文字明确写出**的批量语义，四类证据源：

1. **Description** 中「more than one … is passed」「Multiple … in a single … call」
   「arbitrary number of」「pass them at once」「the n-th object … (for all n)」
   「single value or the same number of values」等原文表述；
2. **Parameters** 表中的 `Number of elements:` 约束（如 `ImageFFT2 == ImageFFT1 || ImageFFT2 == 1`）；
3. **Result** 段关于元组输入的行为说明；
4. **Execution Information** 段的三档实测表述
   （`Processed without parallelization` / `Automatically parallelized on tuple level` /
   `Automatically parallelized on internal data level`）。

明确排除的做法：

- **不从签名形态推广播**。`region(-array)`、`image(-array)` 只说明「可传对象数组」，
  若官方未写批量语义则**不登记**（例：`clip_region` 签名是 `region(-array)` 且有
  tuple 级并行，但官方正文只讲单个矩形剪裁，本片不为其编造 batching）；
- **不把内部并行写成批量调用形式**。只有内部并行的算子一律用
  `intra_operator_parallel` + `parallel=internal_data_level`，不写成
  `control_tuple`/`iconic_object_array`，避免 Agent 误以为可以一次传 N 个；
- **不伪造案例**。案例必须来自官方页的 HDevelop 段且该段标题为 `Example (HDevelop)`。

## 3. 交付数据概况（汇总，不建逐算子状态表）

| 项 | 数值 |
| --- | --- |
| 分片 | shard-02（02/12） |
| 清单登记算子数（输入数量） | 199 |
| 实际查阅算子数 | 199（本机官方页全部存在，无缺页） |
| 生成记录数 | 30 |
| 未生成记录的算子数 | 169 |
| 记录全部属于本片 | 是 |
| 记录按算子名升序 | 是 |
| 每条 source_url 为 24.11 官方页 | 是（30/30） |
| 带 input_rule / output_rule | 30 / 30 |
| 带官方案例 | 5 |

mode 分布：`control_tuple` 7、`iconic_object_array` 13、
`intra_operator_parallel` 8、`control_tuple_broadcast` 2。

parallel 分布：`not_parallelized` 14、`tuple_level` 8、`internal_data_level` 8。

**169 个未生成记录的算子按类汇总**（只给类别计数，不列逐算子状态）：

| 类别 | 数量 | 官方依据情况 |
| --- | --- | --- |
| `clear_*`（释放/清空单个句柄或模型） | 61 | 官方只写单句柄语义，除已登记的 4 条外无「元组批量」表述 |
| `create_*` / `read_*`（创建或读取单个句柄） | 28 | 单句柄创建，无多对象输入语义 |
| `close_*`（关闭单个资源） | 23 | 单资源关闭，无批量表述 |
| 转换/合成（`compose*`、`convert_*`、`complex_to_real` 等） | 17 | 签名可为 `-array`，但官方正文未写批量规则，按口径不登记 |
| 形态学/剪裁（`closing*`、`clip_region*`、`close_edges*` 等） | 7 | 同上，`Region` 为 `region(-array)` 但无批量文字依据 |
| `copy_*`（单对象复制） | 6 | 除已登记的 `copy_obj`/`copy_rectangle`/`copy_metrology_object` 外无批量表述 |
| 比较/拼接（`compare_*`、`concat_ocr_trainf`） | 4 | 除已登记的 `compare_obj` 外无批量表述 |
| 其他（图像滤波、特征、IO、控制流等） | 23 | 单图/单资源或纯控制流 |

**未生成记录 ≠ 不支持批量处理。** 缺 `batching` 字段只表示「本片没有找到官方文字依据」，
`get_operator` 照常返回签名；这与规格「不得因为缺少 batching 字段断言不支持批处理」一致。

## 4. 分片清单指纹

```
shards/shard-02.jsonl          sha256=c2aee572ee5809eddde2fc63d65ee1b2908296fea3a6507b2062537a5e8c4444  bytes=27425
halcon-24.11.manifest.json     sha256=4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60  bytes=76948
```

## 5. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 核对分片 02 每个有效算子与 24.11 官方文档，按输入类型/元组/cardinality/广播/输出对应/内部并行判断，不从 `-array` 或签名臆测广播 | **PASS** | 199 个算子官方页全部读取（0 缺页）；30 条记录的 `input_rule`/`output_rule` 均引官方原文表述；`clip_region` 等签名带 `-array` 但无文字依据者**未登记**，由 `test_operator_without_record_keeps_signature_and_has_no_batching` 固定 |
| 仅为官方明确支持的内容写结构化短记录，逐条附版本与路径/章节；无依据不伪造 batching，不存 status/review_status/unknown | **PASS** | 30/30 `source_url` 为 `https://www.mvtec.com/doc/halcon/2411/en/<name>.html`，`halcon_version=24.11`；`test_shard_02_has_no_placeholder_status_fields` 逐行断言无状态字段且字段契约通过 |
| 有官方 HDevelop Example 才摘录真实调用及来源；无案例省略字段；单对象案例不误称批量实例；不复制全文 | **PASS** | 5 条带案例（`copy_obj`/`copy_rectangle`/`correlation_fft`/`connection`/`connection_object_model_3d`），均来自官方 `Example (HDevelop)` 段；`concat_obj` 案例段标题为 **Example (C)** 故删除；`clear_rectangle` 案例只演示 `draw_rectangle1`、未演示本算子故删除；`copy_rectangle` 的 `limits` 明写「官方示例只演示一个矩形，属于单对象用法」；`test_records_without_official_example_omit_the_field` 固定无案例即无 `example`/`example_source` |
| 与 #18 同数据契约、分片专属输出、与其他分片不重叠；交付汇总证据，不建逐算子状态表 | **PASS** | 复用 `parse_record` 全部校验；`test_every_record_belongs_to_shard_02_and_stays_in_scope` 断言全部属 `shards[1].operators` 且升序；本报告 §3 只给汇总与类别计数 |
| 导入测试索引后抽查 `get_operator` compact/full（有/无案例、无 batching、复杂广播），提供真实回执并保持工具兼容 | **PASS** | 真实 HALCON 24.11.1.0 + 真实 stdio，11 项全 PASS（§6）；`tests/test_batching_shard02.py` 9 passed |
| 一轮会话可完成；预算不足时先提交可恢复部分并报 UNVERIFIED，不把未查阅部分称为完成 | **PASS** | 199 个算子**全部查阅**（非部分交付）；未生成记录的 169 个已按类汇总说明原因，未声称其完成 |

## 6. 实际命令与回执

```bash
# 静态检查
ruff check src tests scripts packaging        # → All checks passed!
mypy                                          # → Success: no issues found in 45 source files

# 分片清单自洽 / 对真实安装核对
python scripts/build_batching_manifest.py --check-only
# → 7 项全 PASS（12 片、无重复 2387、升序、198..199、文件齐全、计数一致）
python scripts/build_batching_manifest.py \
  --halcon-root "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady" --check
# → operators=2387 skipped=325；8 项全 PASS，含 manifest-matches-install

# 聚焦与相关回归测试
python -m pytest -q tests/test_batching_knowledge.py tests/test_batching_shard02.py \
  tests/test_mcp_tools.py tests/test_mcp_stdio_server.py tests/test_knowledge_index.py \
  tests/test_index_publish.py tests/test_cli.py
# → 167 passed in 41.93s（review_failed 修复后重跑，含新增 limits 断言）
```

真实 e2e（`docs/runtime-acceptance/ticket-20-e2e.txt`，真实 HALCON 24.11.1.0 +
真实 stdio 子进程，11 项全 PASS）：

```
[PASS] shard-02-records-load — records=30 of total=33
[PASS] index-imports-batching — batching=33 unmatched=[] operators=2387
[PASS] current-published — db=versions/knowledge-20261028T205537-091a8500.db
[PASS] stdio-seven-tools — tools=7
[PASS] compact-with-example — {"mode": "iconic_object_array", "benefit": "从对象元组里一次取出一段连续对象…", "example": "copy_obj (Ci…
[PASS] compact-without-example — {"mode": "iconic_object_array", "benefit": "一次传入整批 Region 就能拿到每个区域的紧致度…"}
[PASS] full-complex-broadcast — {"mode": "control_tuple_broadcast", …, "input_rule": "官方原文：可为不同输入参数传入不同长度的元组…
[PASS] intra-parallel-not-batch-form — {"mode": "intra_operator_parallel", …}
[PASS] no-batching-keeps-signature — clip_region(Region : RegionClipped : Row1, Column1, Row2, Column2 : )
[PASS] batch-order-preserved — returned=3
[PASS] index-idempotent — new_version=False
ALL PASS
```

## 7. 抽查的四种形态（对应 AC 第五条的「有/无案例、无 batching、复杂广播」）

| 形态 | 抽查算子 | 线上返回要点 |
| --- | --- | --- |
| 有官方案例 | `copy_obj` | compact = `{mode, benefit, example}`，example 为官方 `copy_obj (Circles, CircleCopy, 2, 3)` |
| 无官方案例 | `compactness` | compact = `{mode, benefit}`，无 `example` 键（非 null、非空串） |
| 复杂广播 | `create_cam_pose_look_at_point` | full 给出 1/N 广播规则、输出位姿个数、`not_parallelized`、官方章节指针，且无 `example` |
| 无 batching | `clip_region` | 签名照常返回，`batching` 缺席 |

## 8. 未验证（UNVERIFIED）与已知边界

- **169 个未生成记录的算子**：官方文档已全部查阅，但未找到「官方文字明确写出的批量语义」。
  按规格口径不登记，这**不等于**这些算子不支持批量处理；标记为 **UNVERIFIED（无策编依据）**。
- **其他 10 个分片**（shard-01/03–12）不在本票范围，由其他 Worker 负责；本票未触碰其文件。
- **冻结发行包（PyInstaller + Setup.exe）未构建**：本票只改数据与测试，未运行 Setup，
  发行产物内能否读到更新后的 `knowledge/batching` 仍标 UNVERIFIED（同 #18 结论）。
- **`check.sh` 未运行**：该 worktree 无 `.venv`/`uv` 完整环境，改用 ruff + mypy + pytest
  三条等价检查；`check.sh` 结论 UNVERIFIED。
- **性能收益未做基准**：`benefit` 文案只用「不必 for 逐个…」「可能减少重复调用」，无任何加速宣称。
- **版本补丁差异**：策编记录写 `halcon_version=24.11`，本机索引页标题为 `24.11.1.0`；
  按 `version_compatible` 的主次版本比对放行，未混入其他 HALCON 版本的语义。

## 9. 兼容性影响

- 只新增本片 JSONL 记录与一个聚焦测试文件；`src/` 下无改动，七个知识工具签名、
  compact/full 字段集、`operator_batching` 表结构、`SCHEMA_VERSION`、索引指纹与
  不可变发布语义、Runtime MCP 与 stdio 纯净性均未变动。
- 策编数据变化会进入内容指纹（既有机制），因此本票提交后首次 `index update`
  会正常发布新版本；内容不变时重复构建保持幂等（e2e `index-idempotent` 已验）。

## 10. 后续流程

按协调者更新后的流程，本票走
**Worker → worker_done → 独立 Reviewer → review_passed → 协调者 ACK/关闭**。
本 Worker 只提交实现与证据，不关闭 Issue、不代替审查。

## 11. review_failed 修复记录（第 2 轮）

Reviewer 指出唯一阻塞：`create_component_model` 的 `limits` 写成「调用前必须先完成
`train_model_components` 训练」，与 HALCON 24.11 官方帮助页矛盾。

**官方原文（本机 `doc/html/reference/operators/create_component_model.html`，Description 段）**：

> In contrast to `create_trained_component_model`, no preceding training with
> `train_model_components` needs to be performed before calling `create_component_model`.

即：需要先训练的是 `create_trained_component_model`，`create_component_model` 恰恰**不需要**。
原记录把前置语义套到了错误的算子上，属事实性错误。

**修复内容**：

| 项 | 改动 |
| --- | --- |
| `knowledge/batching/shards/shard-02.jsonl` | 仅改 `create_component_model` 一条的 `limits`：删除强制训练前置，改为官方原文口径，并补入官方明写的真实边界（`ModelImage` 仅 byte/uint2；`VariationRow`/`VariationColumn`/`VariationAngle` 与 `Comp` 后缀参数只能 1 个或与 `ComponentRegions` 等长；滞回阈值 `'auto'` 组合规则；`MinScoreComp` 需与 `find_component_model` 搜索值大致一致；`RootRanking` 为粗估且假设图像尺寸与 `'border_shape_models'` 两次调用一致） |
| `tests/test_batching_shard02.py` | 新增 `test_create_component_model_limits_follow_official_text`：断言 `limits` 提到 `train_model_components`、写「无需」、不含「必须先完成/必须先」，且含官方边界项；用例数 9 → 10 |
| `docs/runtime-acceptance/ticket-20-coverage.txt`、本报告 §4 | 更新 shard-02 指纹（`sha256=c2aee572…`，`bytes=27425`） |
| `docs/runtime-acceptance/ticket-20-pytest.txt` | 重跑回执（167 passed，聚焦 10 passed） |

**未改动**：`src/` 全部代码、数据契约、其他 29 条记录、其他 11 个分片、七个工具、
Runtime MCP、Setup 打包；基线提交 `8dbf80b` 及其证据全部保留，修复以新 commit 叠加。

**重跑结果**：

```
ruff check src tests scripts packaging   → All checks passed!
mypy                                     → Success: no issues found in 45 source files
pytest tests/test_batching_shard02.py    → 10 passed in 1.47s
pytest（聚焦 + 相关回归 7 个文件）       → 167 passed in 41.93s
build_batching_manifest.py --check-only  → 7 项 PASS
build_batching_manifest.py --check       → 8 项 PASS（含 manifest-matches-install）
真实 HALCON 24.11.1.0 + 真实索引重建     → 7 项断言全 PASS，batching=33 unmatched=[]
真实 stdio 子进程 e2e（本算子）          → 7 项 PASS（含 limits-says-train-not-needed）
```

**本轮边界**：`ticket-20-e2e.txt` 第 2 轮只针对被修正的 `create_component_model`
一条做真实 stdio 回执，未重跑全量 11 项（其余记录本轮未改动，上一轮回执保留在
同文件上半部分）。冻结发行包与 `check.sh` 的结论仍为 UNVERIFIED（原因见 §8）。
