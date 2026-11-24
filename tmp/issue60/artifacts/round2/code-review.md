# Issue #60 第二轮返修自审

林爷，固定点为 `4c5e8f8dd8380e71777c8954e9b637e8a17c975e`，产品最终快照为 `6d09c94f9b46c346488616905659c42f7eb08312`。正常 `code-review` 技能以两个独立本地 Agent 执行 Standards/Spec 复核，全程只读。

## Standards

初审发现 `tools.py` 将原始 `failure.kind=invalid_request` 覆盖到旧 `error.kind`，而 `error.code` 保持 `invalid_argument`，破坏既有同值约定。`tdd-red-compat.log` 保留公开入口 1 failed；`e58f7a2` 仅给 error 补充 details/field，原始 kind 留在 failure；`tdd-green-compat.log` 为 1 passed。

最终 Standards 已复核 `4c5e8f8…6d09c94` 完整 src 五文件差异，核对预检 run.json 写失败保持 active、owner 写失败附诊断、原始详情保留、验证 terminal settled、旧错误标识与状态，以及派发 I/O、Worker 回收和 tasklist 非零退出子路径。独立内存断言覆盖成功存在/不存在、非零空输出/错误文本、OSError、PID0 六类探测边界，均通过。最终回执为 0 项剩余硬规范问题、0 项需追加修复的新增 smell，未要求额外重构。

## Spec

初审发现两项 P2：派发写 job.json 的 PermissionError 跳过终态；recycled 无条件为 true，即使 Worker 退出未获确认仍释放 owner。公开入口两项故障注入在 `tdd-red-spec.log` 为 2 failed，`12b0a87` 最小修复后 `tdd-green-spec.log` 为 2 passed。

最终复核继续发现同一回收资格问题的子路径：tasklist 返回非零且 stdout 为空时误报已退出。新增公开入口测试在 `tdd-red-probe.log` 为 1 failed，一行修复 `6d09c94` 后 `tdd-green-probe.log` 为 1 passed。Worker 退出或探测未获确认时 owner 保持 active；普通 run 的对象生命周期保持。

最终 Spec 回执明确：`4c5e8f8…6d09c94 -- src` 完整差异剩余 0 项问题，三条已提问题全部关闭。原始 ContractError、旧 error 映射、Worker 失败身份、成功 structure/load/body 清理及普通 run 对象保护均未发现缺失或范围外行为；额外零文件内存断言覆盖探测失败、派发异常、成功与 timeout 非 terminal 保护，全部通过。真实 HALCON 结果依据原始日志核对，审查 Agent 未重复运行整套测试。

最终统计：Standards 剩余 0 项（硬规范 0、需修复 smell 0）；Spec 剩余 0 项。原发现及红绿修复记录保留。
