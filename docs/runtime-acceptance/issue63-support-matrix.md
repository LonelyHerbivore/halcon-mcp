# Issue #63：多 Procedure 与受保护源码支持矩阵

适用：Windows x64、HALCON 24.11.x；本轮真实运行版本 **24.11.1.0**。基线 `4f1bae7`。
运行证据及历史过程偏差见 [验收报告](issue63-acceptance.md)；业务算法精度保持 **UNVERIFIED**。
本矩阵描述源码能力及本机验收，正式产品打包、发布、签名及其它机台部署另行完成。

## 1. 文件与操作

| 格式 / 布局 | read | 普通 edit | 非执行 validate | 实际调用 | 本轮证据 |
| --- | --- | --- | --- | --- | --- |
| 无密码 `.hdev` | Procedure 清单及正文 | 行编辑 / 新文件 create | structure/load/body | main 或指定本地过程 | PASS：原格式回归及合成几何数值断言 |
| 无密码单 `.hdvp` | 有序接口及正文 | 行编辑 / create，过程名与 stem 一致 | 显式指定过程，body 解析 | Procedure 参数调用或 import driver | PASS：Input=41 → Output=42 |
| 无密码原生 `.hdpl` | Public/Private、接口、文档 | 行编辑；Procedure 新增/更新/删除；完整接口、可见性、文档更新 | 明确 Public 入口及可达依赖 | 精确 import 的 `.hdev` driver | PASS：CRUD、接口变更、删除后最终 body/driver、未选区段字节保真 |
| 受保护文件 | 保护范围、原件 SHA；正文 `password_required` | 先授权 unprotect 独立候选，再复用普通 edit | 解锁后明确可达 Public 入口 | 审查并授权验证代码后执行 | 三格式闭环 PASS；见下表 |

`.hdpl` 新增过程使用已有含 `<library/>` 的原生库；create 模式的文件生成范围为 `.hdev/.hdvp`。
Private 库过程通过同库可达 Public 入口解析与验证。接口变更后应同步调用方并验证整条可达调用链。

## 2. 保护粒度

| 保护布局 | 当前产品策略 | 官方机制 / 证据边界 |
| --- | --- | --- |
| 整 `.hdev`、统一一个密码 | 支持解锁、授权正文编辑、恢复原密码 | #58 路线；本轮官方 protect/unprotect、main 执行、重开副本输出断言 PASS |
| 单 `.hdvp`、一个密码 | 支持 | 本轮原密码官方重开；加密库及重开库独立 hrun 断言 PASS |
| 全库全部 Procedure、同一个密码 `.hdpl` | 支持；scope 列出全部受保护过程 | 本轮 Public→Private 实际调用、未授权兄弟正文保持、两次 hrun 断言 PASS |
| 部分本地过程保护 `.hdev` | 当前转换闭环拒绝 | #58 发现整文件官方复保扩大保护范围；保留原粒度待官方能力支持 |
| 部分/混合保护 `.hdpl` | `unsupported_protection_layout` | 整文件转换的保护范围与原布局有差异；本轮只补静态布局拒绝测试 |
| 多密码库或不同密码组合 | `unsupported_protection_layout` / `capability_unavailable` / `wrong_password`，按实际回执处理 | #58 单密码官方转换路线受限；本轮未重新证明其它路线 |
| Private 无可达 Public 入口 | `capability_unavailable` | 指定 Private 正文的外部验证缺少公开可调用入口 |
| 文件系统缺少 Windows 文件事务 | `capability_unavailable` | 正式发布依赖同一事务内版本核对与提交；本轮 D 盘事务发布 PASS |

受保护复保闭环只授权修改已存在 Procedure 的正文；保持过程列表、接口、文档、可见性和未授权正文。
无密码库的完整元数据 CRUD 与受保护复保的授权范围分别适用。官方重新保存后的加密字节 SHA 可变化，语义与原密码重开另行核对。

## 3. Agent 调用顺序与终点

1. **read**：已保存源码先 `read_hdevelop_code`，按 Procedure 内 1 起 `body_line` 定位，携带 SHA 分页和编辑；检查语义警告。
2. **edit**：`dry_run=true` 审查后，用同一原件 SHA 提交独立编辑；收到并发变化重新读取。
3. **unlock**：实际 API 为 `convert_hdevelop_source(action="unprotect")`；取得本次密码授权、全部保护 scope、D 盘 work_dir，生成普通独立候选。
4. **validate**：最后修改后重新读取最终 SHA；指定 `procedure` 和 `validation_level="body"`。body 只做正文解析；库 load 只加载 import 声明。
5. **run**：明确执行授权后 `run_hdevelop`；库经精确 import driver 调用；核对真实输出与断言、源 SHA。
6. **reprotect**：携带原件/候选 SHA、授权正文 `procedures`、`verification_check`；库另带 `verification_code`。官方复保、原密码重开、独立调用与明文清理均完成后发布。
7. **discard / close**：放弃或结束时 discard 未提交候选；release Runtime 对象后关闭 stdio 连接，由服务 close Worker；按回执确认临时目录回收。

密码由调用方按本次参数提供；官方子进程命令行可能可见。凭据在工具轨迹保存前脱敏，测试密码只在内存生成。
错误密码、来源变化、缺失/歧义依赖、无效代码、旧缓存、取消、超时、复保或清理失败按结构化回执处理；优先保全原件。

## 4. 校验层级

| 层级 | 证明内容 | 交付口径 |
| --- | --- | --- |
| structure | 共享模型 / XML 结构 | HALCON 加载、执行、质量另行取证 |
| load | 目标加载；库为 import 声明 | 库正文 `UNVERIFIED` |
| body | 指定过程及静态可达依赖的非执行解析 | 执行、算法质量 `UNVERIFIED` |
| execution | 真实 HDevEngine / hrun 运行与控制值 | 按实际数值断言报告；保护 `.hdev` 加密执行仅退出检查，重开后再断言 |
| algorithm_accuracy | 独立经审核 Golden 的空间匹配 | 本轮 `UNVERIFIED`，合成数值断言只证明工程链路 |

静态测试、工具 `ok=true`、退出码、观察预览分别属于各自证据层；最终结论依据具体断言和源码版本。
未知绑定或已加载旧缓存保持 `resolved=false` 与原因；普通运行的自动缓存刷新在本轮保留 `UNVERIFIED`。
