# Issue #18 开发报告：批处理知识最小纵向切片

- 日期：2026-10-28（+08:00）
- Issue：[#18 批处理知识最小纵向切片：JSONL → SQLite → get_operator 与指南](https://github.com/LonelyHerbivore/halcon-mcp/issues/18)，父规格 #17
- 分支：`LonelyHerbivore/halcon-issue17-18`；工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-18`（独立 worktree）
- base：`fb333a1`（`integration/issue-16` 起点，`git merge-base --is-ancestor fb333a1 HEAD` → 0）
- 本票提交：`9725116`
- 最新 integration 合并：`d36f0b8`（`Merge branch 'integration/issue-16'`，
  合入 `12c4039`；仅 README / `packaging/halcon-mcp.iss` / `tests/test_packaging_installer.py`
  三处与本票无冲突的改动）。合并后已重跑相关 210 passed、ruff、mypy 与真实 e2e（13 项全 PASS）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、Issue #18 七条 AC

## 1. 交付概要

打通一条**可独立演示**的纵向链路：版本化 JSONL 策编源 → 管理员 `index update` →
SQLite 不可变版本发布 → 只读知识查询 → 真实 stdio MCP 回执。

- **策编源**：`knowledge/batching/halcon-24.11.manifest.json` 冻结 12 分片算子清单，
  `knowledge/batching/shards/shard-01..12.jsonl` 为各片独立、非重叠的策编文件。
- **解析与校验**：`src/halcon_mcp/knowledge/batching.py`（字段契约、受控词表、MVTec
  官方来源、分片归属、版本兼容）。
- **导入**：`src/halcon_mcp/knowledge/build.py::_index_batching`，写入独立的
  `operator_batching` 表（`SCHEMA_VERSION` 由 2 升到 3）。
- **查询**：`KnowledgeBase.get_operator` 附 `batching` 证据；`tools.get_operator` 按
  `detail` 投影成 compact/full 两种字段集。
- **指南**：`halcon_usage_guide(topic="workflow")` 仅新增第 8 条一句话，其余 topic、
  Tool 描述、Server Instructions、客户端配置一律未动。

七个知识工具数量不变；Runtime MCP（`runtime serve`）未改动，知识进程仍不导入
`halcon`、不执行 `.hdev`；stdio stdout 纯净性由既有测试与本票新增真实 stdio 测试共同覆盖。

## 2. 逐条 AC 对照

| AC | 结论 | 证据 |
| --- | --- | --- |
| 真实官方算子 JSONL → index update → SQLite → 真实 stdio `get_operator` 的 compact/full 返回正确 batching，保留原签名/来源/版本；单名与 batch(≤10) 兼容 | **PASS** | `scripts/e2e_issue18_batching.py` 13 项全 PASS；`tests/test_batching_knowledge.py` 19 passed |
| compact 仅模式/收益/有则案例；full 追加可证输入、广播、输出、并行/限制与出处；无案例不出现 example/null/占位，无证据不出现 batching，不新增逐算子状态 | **PASS** | `test_compact_gets_mode_benefit_and_example_only`（`set(batching) == {"mode","benefit","example"}`）、`test_compact_without_example_omits_the_key`、`test_full_batching_carries_rules_and_source_but_not_invented_fields`、`test_operator_without_curated_entry_has_no_batching` |
| 策编源变化进入内容指纹并触发新版本；不变重复构建幂等；坏记录/重复名/不匹配版本不污染旧库；Execution Information 不丢失 | **PASS** | `test_batching_change_triggers_new_version_and_repeat_is_idempotent`、`test_fingerprint_tracks_current_source_only`、`test_bad_records_fail_build_and_keep_old_index`、`test_duplicate_operator_across_shards_is_rejected`、`test_execution_information_survives_batching_import`；真实 e2e 的 `index-update-idempotent` / `batching-change-publishes-new-version` |
| `halcon_usage_guide(workflow)` 仅加一条简短建议，不改 Tool 描述/Server Instructions/客户端配置；七工具与 Runtime 分离不变 | **PASS** | `test_workflow_guide_gains_one_batch_first_sentence`、`test_other_usage_guide_topics_are_untouched`；真实 e2e `stdio-seven-tools-preserved`（tools=7）与 `stdio-workflow-guide-batch-first-sentence` |
| 以官方帮助页与官方案例核实示范算子；不做逐算子 Runtime 实测或性能加速宣称 | **PASS** | 4 条示范记录的 `source_url`/`source_section` 均指向 24.11 官方页；`gen_circle` 的 `example` 取自官方页面并注明「只演示一个圆，不是批量示例」；`benefit` 只写「可能减少重复调用」 |
| 冻结可复现、无遗漏无重复的 12 份算子清单与共享字段契约；不同 Worker 产物互不覆盖、可单份导入/查询；交付后续分片可用的示例与验收命令 | **PASS** | `--check-only` 与 `--check`（对真实安装）全 PASS；`test_repository_manifest_covers_every_shard_exactly_once`、`test_manifest_shard_sizes_differ_by_at_most_one`；跨片登记/重复名/清单外名字均被拒 |
| 用既有索引发布、MCP 工具、真实 stdio 回归接缝验证；提供实际命令/回执与 PASS/FAIL/UNVERIFIED | **PASS** | 见 §4/§5；§6 列出仍属 UNVERIFIED 的项 |

## 3. 关键设计决定

1. **独立表而非 `operators.extras`**：`operators` 保持「纯官方解析结果」，
   策编结论单独存 `operator_batching`。这样 `extras.execution`（官方 Execution
   Information）不会被策编数据改写，两轴数据可区分，AC「Execution Information 不丢失」
   在结构上成立而非靠编码约定。
2. **`payload` 只存有证据字段**：查询层据此投影，缺字段即表示无该证据，因此
   「无案例不出现 example」「无证据不出现 batching」由数据形态保证，不靠默认值填充。
3. **分片清单先冻结归属**：算子名全局唯一且升序，分片大小 198–199；越片登记、
   重复登记、清单外名字都在构建阶段抛错。多个研究 Worker 因此可并行写各自文件。
4. **降级而非失败的两处**：策编源不存在 → `batching=0` 正常完成；策编源有、本机
   官方索引没有的算子名 → 计入 `batching_unmatched` 并跳过、逐条报告。
   版本不匹配（非 24.11.x）、字段越界、非 MVTec 来源、重复名、越片登记则**一律失败**，
   旧索引与指针保持不动。
5. **指纹只反映当前策编源**：增量构建会把旧库 `sources` 整体带过来，因此在导入前
   `DELETE FROM sources WHERE kind IN ('batching','batching_manifest')`，避免历史路径
   造成「源内容相同却算出不同指纹」的抖动（真实 e2e 首次运行暴露，已修复并补测）。
6. **打包**：`packaging/halcon-mcp.spec` 增加 `datas` 把 `knowledge/batching` 打进
   冻结产物，`default_batching_root()` 优先读 `sys._MEIPASS/knowledge/batching`。
   这是项目自维护数据，不是 MVTec 受限内容，`FORBIDDEN_SUFFIXES` 未变。

## 4. 实际命令与结果

```bash
# 1) 静态检查
.venv/Scripts/ruff.exe check src tests scripts packaging
# → All checks passed!

.venv/Scripts/mypy.exe
# → Success: no issues found in 45 source files

# 2) 本票新增与相关测试
python -m pytest -q tests/test_batching_knowledge.py
# → 19 passed in 6.81s

python -m pytest -q tests/test_batching_knowledge.py tests/test_knowledge_index.py \
  tests/test_index_publish.py tests/test_mcp_tools.py tests/test_mcp_stdio_server.py \
  tests/test_cli.py tests/test_install_setup.py tests/test_packaging_installer.py
# → 210 passed in 47.51s

# 3) 全量（合并 integration/issue-16 之后重跑，结果与合并前一致）
python -m pytest -q
# → 10 failed, 1040 passed, 11 skipped in 122.71s

# 4) 分片清单自洽 / 对真实安装核对
python scripts/build_batching_manifest.py --check-only
# → 7 项全 PASS（12 片、无重复 2387、升序、198..199、文件齐全、计数一致）

python scripts/build_batching_manifest.py \
  --halcon-root "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady" --check
# → operators=2387 skipped=325；8 项全 PASS，含 manifest-matches-install

# 5) 真实端到端（JSONL → 发布 → 真实 stdio）
python scripts/e2e_issue18_batching.py
# → 13 项全 PASS，耗时 70.7s（详见 §5）
```

**关于全量测试的 10 个失败**：`test_check_gate.py`(5)、`test_lock_sync.py`(1)、
`test_pytest_isolation.py`(4) 全部是**本机环境问题**（该 worktree 无 `.venv`、
`uv` 不可用、子进程缺少 `ComSpec`），与本票改动无关。已在未改动的基线 `fb333a1`
上单独复跑同一组，得到**完全相同的 10 个失败**（`10 failed, 12 passed`），因此判定为
既有环境缺陷，非本票回归。本票新增/触及的模块在基线上基线为全绿。

## 5. 真实 e2e 回执（节选）

```
[PASS] curated-source-loads — records=4
[PASS] index-update-imports-batching — batching=4 unmatched=0 operators=2387
[PASS] current-json-published — db_file=versions/knowledge-20261028T165435-b1f99be4.db sha256=b1f99be43ed0
[PASS] index-update-idempotent — new_version=False
[PASS] batching-change-publishes-new-version — new_version=True
[PASS] index-restored-to-repo-source
[PASS] stdio-seven-tools-preserved — tools=7
[PASS] stdio-compact-batching — {"mode": "control_tuple_broadcast", "benefit": "Row、Column、Radius
        可写成长度 1 或 N 的元组，一次生成多个圆；可能减少循环内重复调用",
        "example": "gen_circle(Circle,300.0,200.0,150.5)"}
[PASS] stdio-full-batching-evidence — {"parallel": "not_parallelized",
        "source_url": "https://www.mvtec.com/doc/halcon/2411/en/gen_circle.html"}
[PASS] stdio-batch-carries-batching-in-request-order —
        modes=['control_tuple_broadcast', 'iconic_object_array', 'iconic_object_array',
               'intra_operator_parallel']
[PASS] stdio-no-curated-entry-omits-batching — name=gen_rectangle2
[PASS] stdio-workflow-guide-batch-first-sentence
[PASS] issue-18-e2e (70.7s)  home=<worktree>/tmp/issue18-e2e-home
```

真实环境：HALCON 24.11.1.0，operators=2387 / examples=1002 / guides=1599。

### 5.1 负例样本修订（Issue #23，2026-10-28）

上面的回执是**原始运行记录**，保留不动。其中的 `stdio-no-curated-entry-omits-batching`
当时用 `gen_rectangle2` 当「没有策编条目」的负例样本。该样本随后失效：

- `gen_rectangle2` 按 #18 冻结清单属于 **shard-05**（`shards[4].operators`），
  分片研究票 #23 依官方页面为其登记了 `control_tuple_broadcast`；
- 官方 24.11 页面确实写着 *Parameter Broadcasting*，登记有据可查。

因此 e2e 脚本的负例已改为 **`gen_random_region`**（同属 shard-05，官方页面既无
Parameter Broadcasting，也没有任何 `(-array)` 参数，属于真正无批量依据的算子）。
脚本改动只替换这一个样本名并加注释，其余 12 项断言不变。修订后的回执见
`ticket-23-development.md` §4。

## 6. 未验证（UNVERIFIED）与已知边界

- **全新 Claude Code 隔离硬币实测未执行**：属于 #17 后续阶段与 #32 最终验收，
  本票按指令不启动。
- **冻结发行包（PyInstaller + Setup.exe）未构建**：`datas` 接线已写并有静态测试
  （`test_pyinstaller_spec_is_onedir_and_excludes_dev_tools` 仍 PASS），但**冻结产物内
  能否真正读到 `knowledge/batching` 未实测**，标记 UNVERIFIED；须在发行槽构建后核对。
- **`check.sh` 未运行**：依赖 `uv` 与完整 `.venv`，该 worktree 无此环境；改以
  ruff + mypy + pytest 三条等价检查代替，`check.sh` 结论为 UNVERIFIED。
- **其余 2383 个算子的逐项策编未完成**：本票只落地 4 条示范记录
  （`gen_circle` / `area_center` / `select_shape` / `connection`）与 12 分片清单，
  分片内容由后续研究任务填充。缺 `batching` 字段不代表该算子不支持批量处理。
- **性能收益未做基准**：`benefit` 文案只用「可能减少重复调用」，没有任何加速宣称。

## 7. 兼容性影响

- `SCHEMA_VERSION` 2 → 3：既有本地索引（schema 1/2）在启动时被判不可用并提示
  `halcon-mcp index update`，属既有迁移路径，非本票新增的破坏。
- 七个知识工具签名不变；`get_operator` 仅新增可选 `batching` 键（有策编记录时）。
- `index update` / `install` / `setup` 都改为显式传入 `default_batching_root()`，
  保证装机后与手工重建得到同一份策编知识。
- Runtime MCP、stdio 纯净性、`current.json` 不可变发布语义均未改动。
