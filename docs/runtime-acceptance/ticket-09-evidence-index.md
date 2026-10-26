# 票据 #9 证据索引

- 生成时间：2026-10-26 20:05（+08:00）
- 对应报告：`docs/runtime-acceptance/ticket-09-development.md`
- base_sha：`ba71636b0a71108c569587397f3ea6e831843ebb`
- 最终产品 tip：`7fdc830ac63573bcf0572d574840ffb028a579c8`
- 证据根目录：`tmp/local-loop/ticket-09/`（**全部原件保留，未删除、未同名覆盖**）

## 1. 关键指纹

| 对象 | SHA-256 |
| --- | --- |
| 验收脚本 `scripts/e2e_ticket09_deadline.py`（= HEAD blob） | `6ca166fddf6146b0e9e0cef39d9e1edd9c6087d0fb89fabd91d50493a2173f86` |
| 外层守卫 `scripts/e2e_ticket09_launcher.ps1` | 见各轮 `run-meta.txt` 的 `e2e_script_sha256` |
| 输入 HDEV 慢副本 `detect_coins_slow.hdev` | `3bc61d8afeadb580e9bb8a76d579e114dd14c0e6d1ef0340c0b707fff5f09832` |
| 输入图 `halcon test/test img.png` | `e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506` |
| sweep 证据 `sweep.json`（最终轮） | 见 `e2e-20261026T1128Z/e9-deadline-mid/sweep_*/sweep.json` 的 `evidence.json_sha256` |

## 2. 五轮运行（逐轮独立目录）

| 轮次 | HEAD | 结果 | 目录内主要原件 |
| --- | --- | --- | --- |
| 20261026T1029Z | `917be93` | exit=0 但 E9-0 SKIP（无效轮，E9-1…E9-9 未执行） | `evidence.json`、`run-meta.txt`、`pid-exit.json` |
| 20261026T1034Z | `904e71b` | exit=1，E9-2 `invalid_request` | `evidence.json`、`raw-rpc-lines.jsonl`、`run-meta.txt`、`pid-exit.json` |
| 20261026T1051Z | `d4c96e8` | exit=1，E9-2 PASS / E9-2a FAIL | `evidence.json`、`raw-rpc-lines.jsonl`、`ownership.json`、`run-meta.txt`、`pid-tree.json`、`pid-exit.json` |
| 20261026T1122Z | `4243e73` | exit=1，E9-0…E9-6 PASS / E9-7 FAIL | 同上 + `guard-tree.json`、`outer-pairing.json` |
| **20261026T1128Z** | `7fdc830` | **exit=0，15 项全 PASS** | `evidence.json`、`raw-rpc-lines.jsonl`（25 行全量）、`raw-rpc-summary.json`、`guard-tree.json`、`outer-pairing.json`、`pid-tree.json`、`pid-exit.json`、`run-meta.txt`、`runs/`、`e9-*/` |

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

## 3. 最终轮（1128Z）关键取值

| 指标 | 值 |
| --- | --- |
| 检测时延 | 16.0 ms（上限 250 ms） |
| 回收时延 | 234.0 ms（上限 15 s） |
| 整批超调 | 0.250 s |
| 回执/落盘一致 | `wait_ended_at_monotonic = 60158.578` 两处同值 |
| 被截止 Worker | PID 13352，子树 `[13352, 13740]` 全 `exited` |
| 候选级证据 | `run.json.worker.kill.tree_stopped=true`、`top_pid_alive_after=false` |
| 外层配对 | `ok=true`、`missing=[]`、14 PID 全 `exited` |
| 身份采样 | 144 次、0.2 s 周期、错误 0、`sampler_stopped=true` |

## 4. 纯测试与静态（主 `.venv`）

| 项 | 结果 | 日志 |
| --- | --- | --- |
| 全量 pytest | 1007 passed / 7 skipped（`bada079` 后复跑同结果） | 本会话输出（见报告 §5） |
| 本票定向 | 44 passed | `tests/test_runtime_deadline.py` + `tests/test_e2e_ticket09_preflight.py` + `tests/test_runtime_mcp_cancel.py` |
| mypy strict | 43 文件无问题 | 报告 §5 |
| ruff | 通过 | 报告 §5 |

## 5. 协调者往来（原文保留）

| 文件 | 内容 |
| --- | --- |
| `review/ask-e9-2-failure.txt` | 1034Z 失败报告与裁决请求 |
| `review/ask-e9-2a-failure.txt` | 1051Z 失败报告与裁决请求 |
| `review/ask-e9-7-failure.txt` | 1122Z 失败报告与裁决请求 |
| `review/RUN-PLAN.md` | 运行计划（最终命令、硬限、定向回收身份、首败处理） |
| `harness/GUARD-SELFTEST.md` | 外层守卫自检 8 项与 6 个已修缺陷 |

## 6. UNVERIFIED 清单（不在本票证据范围内）

1. `worker_crashed` 真实构造 —— 授权明确不含该破坏性场景。
2. 严格「候选间截止」的真实 HALCON 样本 —— 真实环境不可确定性构造，由受控时钟用例覆盖。
3. 带绑定的全量 pytest 与 `scripts/check.sh` —— 待下一最终验证槽执行。
