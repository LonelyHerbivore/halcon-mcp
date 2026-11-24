# Issue #60 本轮双轴审查轨迹

林爷，固定起点为 `43df4e94cca639aafdfe85c8f761d29e3fee9540`，规范来自本次派单 F1–F4 原文及 Reviewer 复现包。调用正常 `code-review` 技能，Standards 与 Spec 使用互相独立的只读子代理并行审查，未调用 implement-spec。

## 第一轮

Standards：硬性违规 0 项、P3 判断建议 1 项。初版尝试读取 `_WorkerProcess.epoch`，该类型当时没有 epoch；后续由父 Controller 每次启动生成随机 epoch，明确保存在句柄中并交给实际 Worker 使用，移除了 ActiveExperiment 镜像值。

Spec：P2 4 项。反斜杠转义字符串仍扩大闭包；运行中验证身份可能回退到普通 Worker；失败结果的归属终态写成 ok；未知杀树返回值失去 finally 再次关闭的句柄。转义字符串、失败历史分别建立真实红灯；修复后补充测试覆盖父子 epoch、实时状态、落盘状态、专用清理及真实 Worker 再次关闭。

HALCON 24.11.1.0 实测：单引号转义字符串可做正文验证；双引号表达式由 HDevEngine 报 program_syntax。对后者只验证词法闭包排除了保护兄弟，保留原生语法拒绝结论。

## 提交 17133f768c317c15ebf92049f1ee4e2406c34b12 复核

Standards：硬性违规 0 项、P3 判断建议 1 项，三处 Controller 选择规则重复，建议合并为共享小函数。

Spec：剩余 P2 1 项、P3 1 项。准备期取消的 validation 缺 PID，连接结束清理仍把普通 Worker PID 写入 cleanup.detail；专用 cleanup 用 recycled=false 表达了未知探测，顶层 tree_stopped 应保留 null。准备期取消已用真实 stdio 复现：记录 worker_pid=null，连接关闭后的 cleanup.detail.worker_pid 却为普通 Worker PID。

最终修复与最终双轴结论另在交付报告和 final-review 中记录。
