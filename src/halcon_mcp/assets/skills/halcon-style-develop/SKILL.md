---
name: halcon-style-develop
description: 最终交付 HALCON 代码时使用：定稿、交付或编写最终 HDevelop .hdev/.hdpl/.hdvp 前，读取项目规范并通过独立只读审查；探针/实验代码不适用。
---

# 按项目规范交付 HALCON 代码

探针/实验代码保持自由；用户要求“定稿 / 交付 / 最终代码”时进入本流程，准备交付而阶段尚未确认时先确认 final。风格 profile 的提炼或切换由用户显式调用 halcon-style-author。

## 读取与实现

1. 确认项目根，final 前读取 `<项目根>/halcon-mcp/HALCON_CODING_STANDARDS.md` 及其适用索引文件。项目规范不存在时，请用户先显式调用 `halcon-style-author` 选用或提炼 profile，暂停 final，不自行生成规范。项目规范是本项目唯一风格事实源。
2. 按规范“最终交付文件”中的角色、glob 与豁免展开最终文件清单，直接使用已有确认范围。新建、改名或缺失条目带来范围差异时报告并由维护者确认更新，再继续；避免重复询问已明确的清单。
3. 按规范逐条实现最终代码。已有文件先 `read_hdevelop_code`，用 Procedure-local `body_line` 和 `file_sha256` 定位，修改先 dry-run 再提交同一 SHA；创建使用原生生成入口。按需查官方算子签名和示例，遵循现有 Runtime 编辑安全流程。
4. 最后一次修改后，读取最终保存版本 SHA，调用 `validate_hdevelop(validation_level="body", expected_sha256=...)`，再显式 `run_hdevelop`。库通过精确 import 的 `.hdev` driver 实际调用，核对关键输出断言并留存基线。风格、语法、执行和 Golden 精度分别记录。

## 独立只读审查门：最多 3 轮

每轮创建全新的独立只读 reviewer（subagent 或 harness 对应独立审查能力）。只提供以下三项：

- 项目规范及其适用拆分文件；
- 最终文件清单（准确路径、Procedure 与当前 `code_sha256`）；
- 逐条审查要求：只读最终文件，以 `read_hdevelop_code` 获取代码；按全部条款输出 `PASS` 或 `FAIL`，每项含规范条款、`file:Procedure:body_line`、证据与具体修复建议；明确覆盖全部 reviewed_files。

开发对话、探针历史和作者的合规结论留在开发上下文。reviewer 仅做读取与审查，保持所有文件原样。

- `PASS`：核对 reviewed_files 覆盖完整最终清单，且逐文件 SHA 与当前保存版本一致，再进入交付。
- `FAIL`：修复对应项；先对修改后的准确版本重新 `validate_hdevelop` + `run_hdevelop`，对比关键输出与基线，确认断言后才启动下一轮 reviewer。风格修改造成算法输出变化时先解决行为差异。第 3 轮仍 FAIL 则报告阻塞项，暂停交付。
- 创建独立 reviewer 失败时：声明 `REVIEW_DEGRADED`，说明原因，并执行同会话逐条清单、给出 PASS/FAIL；报告 `independent_review: false`。恢复独立审查后再将其结论记为独立审查。任何审查路径均以 `PASS` 作为交付前提，FAIL 或未覆盖条款保持阻塞。
- 审查后文件发生修改时，其审查结论失效；对新版本重新验证、运行和审查，总审查轮数仍限 3 轮。

## 交付报告

仅在 review PASS、当前文件与被审版本一致、最终准确版本验证与执行断言通过后交付。报告至少含：

- 项目规范路径、profile / version（如有）；
- `reviewed_files`、每个最终文件的 `code_sha256`；
- `review_outcome: PASS`、轮次、`independent_review` 和实际 `REVIEW_DEGRADED` 状态；
- `validate_hdevelop`、`run_hdevelop` 结果与关键输出对比；
- 独立 Golden 精度核验结果，无独立 Golden 时记 `UNVERIFIED`；
- 豁免的探针/实验范围及尚存风险。
