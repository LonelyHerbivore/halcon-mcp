# M12 暂停检查点

- 日期：2026-10-24（America/Los_Angeles）。
- Run：`run_af8c83e851d2`。
- 用户指示：M12 结束后暂停后续任务，等待后续安排；M13/M14 未启动。
- 当前结论：M12 开发、返修与独立复验本轮已结算，完整放行仍受下列事项阻塞。

## 提交与证据

- 初版开发：`21d732c`，`M12-development.md`。
- 返修开发：`5769f97`，`M12-development-r2.md`。
- 独立验收报告及证据：`808332a`，`M12-acceptance.md`、`M12-acceptance-r2.md`。
- 独立复验：HALCON 24.11.1.0；pytest 623 passed / 6 skipped（无绑定）、675 passed（带绑定）；ruff、mypy、check.sh 通过。
- M12 E2E：PASS 32 / FAIL 0 / UNVERIFIED 1；M9 20/0，M10 51/0，M11 38/0（另有既有 UNVERIFIED 1）。
- Runtime 11 工具、知识 MCP 7 工具、stdout 纯协议均通过独立验证。

## 待解决

1. Golden 人工独立审核仍为 UNVERIFIED：需要授权审核者逐枚确认 16 枚硬币中心与轮廓，记录审核人、日期、方法和 Golden SHA-256，再重跑 T12-1/G12。当前 Golden 为自动管线候选，verified=false；M12 精度门禁保持未放行。
2. P2：shifted 去重修复存在归因覆盖遗漏，详见独立报告 r2 §2.3；探针未发现假通过，但部分 Golden 缺少归因。
3. P2：错误字段同值文档范围超过实现范围，详见独立报告 r2 §2.5；M10/M11 部分路径仍为 kind-only。

## 编排恢复

- 返修 A：Task `task_da717aa14995`，Dispatch `ctx_faa00104df57`，已结算并 ACK。
- 最后独立 B：Task `task_61f7fcf9845e`，Dispatch `ctx_ae56340a19dc`，已结算并 ACK。
- 两者的 worker-release 回执均为 retained / user_takeover，终端保持用户所有。
- 暂停前另发现旧 Dispatch `ctx_54657332abf2`（已成功结算）的遗留资源；按明确 nextAction 释放、worker-show 检查后重试，均返回 release_unknown。旧句柄 `term_b2fcc205-e629-4179-b726-890a748ef24f` 已无法解析，进程状态 unverifiable；未关闭任何其他终端，保留此项供后续恢复检查。
- 恢复后先消费 Run 收件箱，再依据用户安排处理 M12 待解决项；独立复验放行后才进入后续阶段。
- 未运行 Setup，未推送，未发布，未做 Windows 多用户/SID/ACL 测试。

## 2026-10-27 用户恢复确认

- 用户在本轮明确确认：硬币提取结果已完成审核，确认无误，并授权继续安排后续开发。
- 本确认作为 M12 人工 Golden 审核的用户侧放行记录；M13（知识查询精简与来源核验）现可启动。
- 本记录不替代既有 Golden 文件、逐枚标注和运行日志；后续报告仍需引用实际审核材料及其指纹，缺失部分继续如实标注。
