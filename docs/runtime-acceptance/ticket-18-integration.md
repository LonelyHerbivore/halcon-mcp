# Issue #18 受控集成报告：批处理知识最小纵向切片并入 integration/issue-16

- 日期：2026-10-28（+08:00）
- 集成分支：`LonelyHerbivore/halcon-issue17-integration`
- 显式 base 分支：`integration/issue-16` @ `7b08b98416b0bd9e474fab3dd1afc08ec5cad756`
- 合并源：`LonelyHerbivore/halcon-issue17-18` @ `c5403e374fd84182ae599a7136351c7d31a275a2`
- 集成结果提交：`c234d219ac9fad48da015d0f09edbc3926a8f066`（merge commit，双父）
- 工作树：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-integration`（独立 worktree）
- 依据：ADR-0007、`docs/specs/halcon-operator-batching-knowledge.md`、
  `docs/runtime-acceptance/ticket-18-development.md`（#18 开发报告）

> 提交分层：`c234d21` 是**功能集成点**（含全部 #18 产品代码、数据、测试）；
> 其上仅有本报告与原始证据的 docs-only 提交。§4 的全部验证均针对 `c234d21`
> 完成，其后的 docs-only 提交不触及 `src/`、`scripts/`、`tests/`、`knowledge/`。

## 0. 结论速览

| 项 | 结论 |
| --- | --- |
| 合并是否产生真实冲突 | **无冲突**（`git merge --no-ff` 自动完成，0 个冲突文件，未做任何手工裁决） |
| 合并内容是否等价于源提交 | **PASS**（28 个文件，`git diff c5403e3 HEAD` 在 #18 涉及路径上为空） |
| 聚焦 batching 测试 | **PASS**（19 passed） |
| 相关回归套件（8 文件） | **PASS**（210 passed） |
| 真实 e2e（JSONL → SQLite → 真实 stdio） | **PASS**（13/13） |
| 七工具与 Runtime 边界 | **PASS**（tools=7；`runtime/` 与 `runtime_mcp_server.py` 零改动） |
| 全量 pytest | **10 failed / 1041 passed / 10 skipped**；10 个失败在基线 `7b08b98` 上同样 10 failed，判定既有环境缺陷，非本次集成回归 |
| `scripts/check.sh` | **UNVERIFIED**（本工作树无 `.venv` 且离线无法 `uv sync`） |
| #32 最终验收 / Setup / HALCON 安装改动 | **未执行**（按指令排除） |

## 1. 集成基线与时序

```text
base   integration/issue-16            7b08b98  文档：确认 M12、M13 通过并归档验收资料
source LonelyHerbivore/halcon-issue17-18  c5403e3  docs(#18): 报告登记合并后 HEAD 与复跑结果
                                            ↑ 其父链含 9725116(#18 实现) 与 d36f0b8(merge integration/issue-16)
result LonelyHerbivore/halcon-issue17-integration c234d21
```

祖先关系实测（`exit=0` 表示成立）：

```text
$ git merge-base --is-ancestor 7b08b98 HEAD   → 0
$ git merge-base --is-ancestor c5403e3 HEAD   → 0
$ git log -1 --format='%H %P'
c234d219ac9fad48da015d0f09edbc3926a8f066 7b08b98416b0bd9e474fab3dd1afc08ec5cad756 c5403e374fd84182ae599a7136351c7d31a275a2
```

双父为「显式 base 分支 tip」与「指定合并源提交」，符合受控集成要求。

## 2. 冲突处理

- 合并前先以 `git merge --no-commit --no-ff` 试探，Git 报告
  `Automatic merge went well`，暂存区 28 个文件，**无 `UU`/`AA` 冲突条目**。
- 因无冲突，**未做任何冲突裁决、未改动任何源实现**；提交信息中已注明
  「自动合并无冲突；未修改任何源实现」。
- 合并内容完整性双向校验：
  - `git diff --name-only 7b08b98 HEAD` → 恰好 28 个文件，全部属于 #18 改动集；
  - `git diff c5403e3 HEAD -- knowledge/ src/halcon_mcp/knowledge src/halcon_mcp/server scripts tests/test_batching_knowledge.py packaging/halcon-mcp.spec`
    → 输出为空，说明 #18 的产品代码/数据/测试在集成后与源提交逐字节一致。
- 合并后 `git status --porcelain` 为空（干净）。

## 3. 改动范围（相对 base）

`git diff --name-only 7b08b98 HEAD`（28 项）：

- 文档：`GLOSSARY.md`、`docs/mcp-interface.md`、
  `docs/runtime-acceptance/ticket-18-development.md`、
  `docs/specs/halcon-operator-batching-knowledge.md`
- 策编数据：`knowledge/batching/halcon-24.11.manifest.json` + `shards/shard-01..12.jsonl`
- 脚本：`scripts/build_batching_manifest.py`、`scripts/e2e_issue18_batching.py`
- 源码：`src/halcon_mcp/cli/main.py`、`src/halcon_mcp/install.py`、
  `src/halcon_mcp/knowledge/{batching,build,query,schema}.py`、
  `src/halcon_mcp/server/tools.py`
- 打包：`packaging/halcon-mcp.spec`
- 测试：`tests/test_batching_knowledge.py`

**不在改动范围内**：`src/halcon_mcp/runtime/`、`src/halcon_mcp/server/runtime_mcp_server.py`、
`src/halcon_mcp/server/mcp_server.py`（工具注册处）。

## 4. 逐项验证命令与回执

原始输出见同目录 `ticket-18-integration-*.txt`。

### 4.1 静态检查

```text
$ ruff check src tests scripts packaging
All checks passed!                                    exit=0

$ mypy            # strict，files=["src"]
Success: no issues found in 45 source files            exit=0
```

证据：`ticket-18-integration-static.txt`

### 4.2 分片清单自洽与对真实安装核对

```text
$ python scripts/build_batching_manifest.py --check-only
[PASS] manifest-self-consistent   [PASS] shard-count-12   [PASS] no-duplicates — total=2387
[PASS] sorted   [PASS] balanced — sizes=198..199   [PASS] shard-files-exist
[PASS] operator-count-matches — declared=2387 actual=2387                      exit=0

$ python scripts/build_batching_manifest.py --halcon-root F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady --check
[info] operators=2387 skipped=325
（7 项同上）+ [PASS] manifest-matches-install — manifest=2387 install=2387      exit=0
```

证据：`ticket-18-integration-static.txt`

### 4.3 聚焦 batching 测试

```text
$ pytest -q tests/test_batching_knowledge.py
19 passed in 6.88s
```

### 4.4 相关回归套件（8 文件）

```text
$ pytest -q tests/test_batching_knowledge.py tests/test_knowledge_index.py \
    tests/test_index_publish.py tests/test_mcp_tools.py tests/test_mcp_stdio_server.py \
    tests/test_cli.py tests/test_install_setup.py tests/test_packaging_installer.py
210 passed in 40.73s
```

证据：`ticket-18-integration-pytest.txt`

### 4.5 真实端到端（本机 HALCON 24.11.1.0）

```text
$ python scripts/e2e_issue18_batching.py --halcon-root F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady
[PASS] curated-source-loads — records=4
[PASS] index-update-imports-batching — batching=4 unmatched=0 operators=2387
[PASS] current-json-published — db_file=versions/knowledge-20261028T192935-700851b6.db sha256=700851b69779
[PASS] index-update-idempotent — new_version=False
[PASS] batching-change-publishes-new-version — new_version=True
[PASS] index-restored-to-repo-source
[halcon-mcp] HALCON 24.11.1.0 索引已加载 (operators=2387, examples=1002, guides=1599)
[PASS] stdio-seven-tools-preserved — tools=7
[PASS] stdio-compact-batching — {"mode": "control_tuple_broadcast", "benefit": "Row、Column、Radius 可写成长度 1 或 N 的元组，一次生成多个圆；可能减少循环内重复调用", "example": "gen_circle(Circle,300.0,200.0,150.5)"}
[PASS] stdio-full-batching-evidence — {"parallel": "not_parallelized", "source_url": "https://www.mvtec.com/doc/halcon/2411/en/gen_circle.html"}
[PASS] stdio-batch-carries-batching-in-request-order — modes=['control_tuple_broadcast', 'iconic_object_array', 'iconic_object_array', 'intra_operator_parallel']
[PASS] stdio-no-curated-entry-omits-batching — name=gen_rectangle2
[PASS] stdio-workflow-guide-batch-first-sentence
[PASS] issue-18-e2e (32.9s)  exit=0
```

证据：`ticket-18-integration-e2e.txt`。该 e2e 使用的是隔离的
`tmp/issue18-e2e-home`（不入库），**未触碰本机 HALCON 安装，也未执行 Setup**。

**负例样本修订（Issue #23）**：上面回执里的 `stdio-no-curated-entry-omits-batching`
用的是 `gen_rectangle2`，它属于 shard-05 且官方明确支持参数广播，已被 #23 正式登记
batching。脚本负例已改为 `gen_random_region`（官方无任何批量依据），本节回执保留为
原始记录，修订后的运行结果见 `ticket-23-development.md` §4。

### 4.6 七工具与 Runtime 边界

```text
$ grep -c '@server.tool' src/halcon_mcp/server/mcp_server.py
7
（search_knowledge / get_operator / search_examples / read_example /
  get_guide_links / read_guide_section / halcon_usage_guide）

$ git diff --name-only 7b08b98 HEAD -- src/halcon_mcp/server/mcp_server.py
（空：工具注册处未改动）

$ git diff --name-only 7b08b98 HEAD -- src/halcon_mcp/runtime/ src/halcon_mcp/server/runtime_mcp_server.py
（空：Runtime 零改动）

$ git diff 7b08b98 HEAD -- src/halcon_mcp/server/mcp_server.py | grep -c INSTRUCTIONS
0（Server Instructions 未动）

$ python -c 'import halcon_mcp.server.tools, halcon_mcp.knowledge.build, halcon_mcp.knowledge.batching; 检查 sys.modules'
halcon 执行模块已加载 = False
```

证据：`ticket-18-integration-boundary.txt`。知识进程仍不导入 `halcon`、不执行 `.hdev`；
七个工具数量与 Runtime 分离边界在集成后保持不变。

## 5. 全量测试与失败归因

```text
$ pytest -q
10 failed, 1041 passed, 10 skipped in 126.86s
```

失败集合固定为三组，全部是**本机环境缺陷**：

- `tests/test_check_gate.py`（5）：需要 `uv` 与完整 `.venv`，该 worktree 无 `.venv`；
- `tests/test_lock_sync.py`（1）：需要 `.venv` 与 `uv.lock` 同步；
- `tests/test_pytest_isolation.py`（4）：子进程缺少 `ComSpec` 等 Windows 环境变量。

**基线对照**：在未改动的基线 `7b08b98` 上（临时 detached worktree，已删除）跑同一组：

```text
$ pytest -q tests/test_check_gate.py tests/test_lock_sync.py tests/test_pytest_isolation.py
10 failed, 12 passed in 5.06s

$ pytest -q      # 基线全量
10 failed, 1022 passed, 10 skipped in 118.45s
```

失败用例名逐条一致，判定为既有环境缺陷，**非本次集成回归**。通过数由 1022 增至 1041
（+19，即 #18 新增的 `tests/test_batching_knowledge.py` 全绿）。

## 6. 未验证（UNVERIFIED）与边界

- **`scripts/check.sh` 未运行**：依赖 `.venv` 与 `uv` 锁同步，本工作树离线环境无法
  `uv sync`（`ruff==0.14.5` 轮子不在缓存中）。改以 ruff + mypy + pytest 三条等价
  检查代替，`check.sh` 结论为 **UNVERIFIED**。
- **全量 10 个失败未修复**：属既有环境缺陷，超出本次集成范围，仅提示不修改。
- **冻结发行包（PyInstaller + Setup.exe）未构建**：`packaging/halcon-mcp.spec` 的
  `datas` 接线随合并进入，但冻结产物内能否读到 `knowledge/batching` 未实测，**UNVERIFIED**。
- **#32 最终验收、全新 Claude Code 隔离硬币实测**：按指令不执行，**UNVERIFIED**。
- **其余 2383 个算子的逐项策编**：本票只含 4 条示范记录，属后续分片任务。
- 本报告未对性能收益做任何宣称；`benefit` 文案保持「可能减少重复调用」。

## 7. 兼容性与回滚

- `SCHEMA_VERSION` 2 → 3：既有本地索引（schema 1/2）在启动时被判不可用并提示
  `halcon-mcp index update`，属既有迁移路径。
- 七个知识工具签名不变；`get_operator` 仅在有策编记录时新增可选 `batching` 键。
- `index update` / `install` 均改为显式传入 `default_batching_root()`，装机与手工
  重建得到同一份策编知识；策编源缺失时降级为「无策编知识」，签名查询照常。
- 回滚：`git reset --hard 7b08b98`（丢弃本次 merge commit），因合并无手工裁决，
  回滚不会丢失任何人工决策。
