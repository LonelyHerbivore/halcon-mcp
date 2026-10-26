# 票据 #9 证据索引

- 生成时间：2026-10-26 21:52（+08:00，最终 HEAD 重跑后更新）
- 对应报告：`docs/runtime-acceptance/ticket-09-development.md`
- base_sha：`ba71636b0a71108c569587397f3ea6e831843ebb`
- **真实槽验收点**：`0e31f03490b0e031be93e6724fa56eec7f4bee0c`（真实 15 项 e2e、带绑定
  1078 passed、`check.sh` 都在这个提交上取得）
- **产品代码 HEAD**：`97a1510`（最后一次改动 `sweep.py`；此后只改注释与文档；
  **返修后未在真实 HALCON 槽上重跑 e2e**，见报告 §13.5）
- 首轮冻结点（修复前实证）：`7fdc830ac63573bcf0572d574840ffb028a579c8`
- 证据根目录：`tmp/local-loop/ticket-09/`（**全部原件保留，未删除、未同名覆盖**）

## 1. 关键指纹

| 对象 | SHA-256 |
| --- | --- |
| 验收脚本 `scripts/e2e_ticket09_deadline.py`（= 最终 HEAD blob） | `41694c46dd86a4f5b001bb0f190d7f1f0617dac7830c92f758db9316062ec93e` |
| 外层守卫 `scripts/e2e_ticket09_launcher.ps1`（= 最终 HEAD blob） | `7551dfc780606b6ac239b39bec29b82ae08e4a5e3f858aa9bc6a10ed447666ae` |
| 首轮冻结点版本的验收脚本（`7fdc830` 那轮实际执行） | `6ca166fddf6146b0e9e0cef39d9e1edd9c6087d0fb89fabd91d50493a2173f86` |
| 输入 HDEV 慢副本 `detect_coins_slow.hdev`（**e2e 派生输入，非仓库原件**） | `3bc61d8afeadb580e9bb8a76d579e114dd14c0e6d1ef0340c0b707fff5f09832` |
| 仓库原件 `halcon test/detect_coins.hdev`（只读） | `0176a170654156600113f84526c6b40a2e40ed85ca5259ff7ec0b0501cebfdca` |
| 输入图 `halcon test/test img.png`（只读，七轮前后不变） | `e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506` |
| 最终验证脚本 `bound-verify-20261026T1310Z/runner.py`（v2，只跑带绑定全量） | `fcb9b6e990750ffe8372c49029410507cc68d5015b10e22645fc76339182b44b` |
| 前一槽验证脚本 `final-verify-20261026T1241Z/runner.py`（v1，`check.sh` + 带绑定） | `1950694b4e5d7dfe439d4da5b231cd563ac33eb6694b81b88dd5a2987f2e2aac` |

## 2. 七轮运行（逐轮独立目录）

| 轮次 | HEAD | 结果 | 目录内主要原件 |
| --- | --- | --- | --- |
| 20261026T1029Z | `917be93` | exit=0 但 E9-0 SKIP（无效轮，E9-1…E9-9 未执行） | `evidence.json`、`run-meta.txt`、`pid-exit.json` |
| 20261026T1034Z | `904e71b` | exit=1，E9-2 `invalid_request` | `evidence.json`、`raw-rpc-lines.jsonl`、`run-meta.txt`、`pid-exit.json` |
| 20261026T1051Z | `d4c96e8` | exit=1，E9-2 PASS / E9-2a FAIL | `evidence.json`、`raw-rpc-lines.jsonl`、`ownership.json`、`run-meta.txt`、`pid-tree.json`、`pid-exit.json` |
| 20261026T1122Z | `4243e73` | exit=1，E9-0…E9-6 PASS / E9-7 FAIL | 同上 + `guard-tree.json`、`outer-pairing.json` |
| 20261026T1128Z | `7fdc830` | exit=0，15 项全 PASS（**修复前实证**） | 同下 |
| **20261026T1352Z** | **`0e31f03`** | **exit=0，15 项全 PASS，配对 `ok=true`** | `evidence.json`、`raw-rpc-lines.jsonl`、`raw-rpc-summary.json`、`guard-tree.json`、`outer-pairing.json`、`pid-tree.json`、`pid-exit.json`、`run-meta.txt`、`runs/`、`e9-*/` |

### 2.1 最终验证槽（`check.sh` + 带绑定全量）

| 槽目录 | 内容 | 结果 | 外层守卫 |
| --- | --- | --- | --- |
| `final-verify-20261026T1241Z` | `bash scripts/check.sh` | exit 0，212.8 s，`ALL CHECKS PASSED`（`check-sh.log`） | exit 3（同槽带绑定 pytest 失败） |
| 同上 | 带绑定全量（无命令级 timeout） | exit 1，1 例门禁自测被 per-test 120 s 打断 | — |
| `bound-verify-20261026T1310Z` | 带绑定全量 `--timeout=400` | **1078 passed，287.45 s，pytest exit 0** | exit 3（4 个 PID StartTime 变化，证据不足；未杀任何进程） |

守卫 exit=3 的原因已原样保留，**未改写成 PASS**；两类配对契约（三方配对 vs
`kind=guard_artifact_selfcheck`）在报告 §4.7 单列。

每轮目录内的固定文件含义：

| 文件 | 内容 |
| --- | --- |
| `evidence.json` | 15 项断言逐条结果 + 详细字段 + `guard_sampling` |
| `raw-rpc-lines.jsonl` | 客户端/服务端原始 JSON-RPC 行，**不截断** |
| `raw-rpc-summary.json` | 人读摘要副本，超长行才截尾 |
| `guard-tree.json` | 守卫累计快照 + `cut_worker_subtree` 标注 |
| `outer-pairing.json` | 三方配对结论（`--pair-outer` 生成） |
| `pid-tree.json` / `pid-exit.json` | 外层守卫的 PID 快照与最终状态 |
| `run-meta.txt` | 实际命令、HEAD、脚本 SHA、硬限、时序、退出码 |
| `runs/` | 每次实验的 `run.json` / `shapes.json` / `owner.json` |
| `e9-*/` | 各场景的 sweep 证据目录（`sweep.json`、`sweep.csv`、`owner.json`） |

## 3. 最终轮（`e2e-20261026T1352Z`）关键取值

| 指标 | 值 |
| --- | --- |
| 检测时延 | **16.0 ms**（上限 250 ms） |
| 回收时延 | **250.0 ms**（上限 15 s） |
| 整批超调 | **0.266 s** |
| 回执/落盘一致 | `wait_ended_at_monotonic = 68673.859` 两处同值 |
| 被截止 Worker | PID **24236**，子树 `[24236, 26760]` 全 `exited` |
| 候选级证据 | `run.json.worker.kill.tree_stopped=true`、`top_pid_alive_after=false` |
| 外层配对 | `ok=true`、`missing=[]`、14 PID 全 `exited`、`guard_pids=8` |
| 历史读取一致性 | E9-9b `entry_pairs_match=true`，`budget_deadline_in_history` 与公开回执一致 |
| `detection` 形状 | 候选 1 无该块；候选 2 `detection_phase="wait"`、`effective_source="controller"` |

首轮 `1128Z`（修复前）对照：16.0 ms / 234.0 ms / 0.250 s，PID 13352。

## 4. 纯测试与静态

| 项 | 结果 | 日志 |
| --- | --- | --- |
| 全量 pytest（无绑定，主 `.venv`） | **1013 passed / 7 skipped**（200.05 s） | `97a1510` 后 |
| 全量 pytest（带绑定，最终 HEAD `0e31f03`） | **1078 passed**（287.45 s） | `bound-verify-20261026T1310Z/bound-pytest.log` |
| `scripts/check.sh`（最终 HEAD `0e31f03`） | **ALL CHECKS PASSED**（212.8 s） | `final-verify-20261026T1241Z/check-sh.log` |
| 本票定向 | **50 passed**（`test_runtime_deadline.py` 单文件 26 passed） | `tests/test_runtime_deadline.py` + `test_e2e_ticket09_preflight.py` + `test_runtime_mcp_cancel.py` |
| 定向回归（`67fdc58`） | **416 passed**（36.93 s，九个相关文件） | 报告 §13.4 |
| mypy strict | 43 文件无问题 | 报告 §5 |
| ruff | 通过（`src tests scripts packaging`） | 报告 §5 |

## 5. 协调者往来与审查正文（原文保留）

| 文件 | 内容 |
| --- | --- |
| `review/ask-e9-2-failure.txt` | 1034Z 失败报告与裁决请求 |
| `review/ask-e9-2a-failure.txt` | 1051Z 失败报告与裁决请求 |
| `review/ask-e9-7-failure.txt` | 1122Z 失败报告与裁决请求 |
| `review/RUN-PLAN.md` | 运行计划（最终命令、硬限、定向回收身份、首败处理） |
| `review/standards-r1.md` | Standards 轴首轮原文（16 条 finding，逐字取自审查者转录） |
| `review/spec-r1.md` | Spec 轴首轮原文（逐字取自审查者转录） |
| `review/standards-final.md` | Standards 轴最终增量结论（短正文，覆盖 `c1309b0`） |
| `review/spec-final.md` | Spec 轴最终增量结论（短正文，含六条 AC 达成度） |
| `review/standards-final-r2.md` | Standards 轴结算返修复核（只复核 N4/N5 两项增量，`67fdc58`；结论 PASS-WITH-NOTES） |
| `review/spec-final-r2.md` | Spec 轴结算返修复核（只复核 N4/N5 两项增量，`67fdc58`；结论 PASS-WITH-NOTES） |
| `harness/GUARD-SELFTEST.md` | 外层守卫自检 8 项与 6 个已修缺陷 |

## 6. UNVERIFIED 清单（不在本票证据范围内）

1. `worker_crashed` 真实构造 —— 授权明确不含该破坏性场景；可引用 #8 的真实 stdio 原件与
   最终回归结果，但不在 #9 的 HALCON 槽内构造。
2. 严格「候选间截止」的真实 HALCON 样本 —— 真实环境不可确定性构造，由受控时钟用例覆盖。
3. Claude Code 首轮有效开发预算（ADR-0003 的 30 分钟）—— 该测试由用户暂停，属**未执行**。
