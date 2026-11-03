# HALCON-MCP 术语表

本表整理已存在的项目概念。来源为 `docs/decisions.md`、`docs/runtime-mcp-interface.md` 和 `docs/agent-runtime-development-plan-v0.2.md`。

| 术语 | 本项目含义 |
| --- | --- |
| Knowledge MCP / 知识 MCP | `halcon-mcp serve` 启动的只读官方知识服务，保留七工具契约。 |
| Runtime MCP / 运行服务 | `halcon-mcp runtime serve` 启动的可选执行与观察服务；用户显式启用，与知识服务进程分离。 |
| HDevelop 算子 | HALCON 官方参考资料中的算子；本项目提供经来源核验的 HDevelop 调用签名。 |
| 逐算子批处理知识 / curated batching knowledge | 基于 HALCON 24.11 官方 Operator 文档逐项研究并版本化保存的批处理语义、简短用途提示和官方来源；有官方案例则附具体代码，没有就省略，不设置逐算子状态字段；按算子名供 `get_operator` 查询。 |
| 批量优先 / batch-first default | Agent 编写 HDevelop 时，语义正确、维护方便的情况下默认优先使用控制元组和原生批量算子；有顺序依赖、逐对象分支等合理原因时允许 `for`，不设置逐循环强制审核。 |
| 批处理知识源 / batching JSONL | 由项目维护的版本化逐算子结构化文件；执行 `index update` 时导入现有 SQLite，并参与索引内容指纹，`get_operator` 从发布后的 SQLite 快照读取。 |
| 可选官方案例 / batching.example | 在官方 HDevelop Example 或独立 `.hdev/.hdvp` 找到真实案例时登记具体调用片段与来源；没有官方案例时不提供该字段，也不增加缺口状态标签。 |
| Procedure / 过程 | HDevelop 程序中的过程或外部过程库；名称和来源需单独核对。 |
| 原生 HDevelop XML | `.hdev/.hdvp` 的 XML 文档结构，由生成器构建；语句和注释分别写入对应节点。 |
| Worker | 运行 HDevEngine 的独立 Python 子进程；承载原始对象及会话状态。 |
| run_id | 一次运行及其记录的标识；记录可以落盘，原始对象引用有独立生命周期。 |
| object_ref / 对象引用 | 绑定运行与 Worker epoch 的 HTuple/Image/Region/XLD 访问标识；释放、逐出及 Worker 重启分别有失效原因。 |
| Worker epoch | 区分 Worker 生命周期的标识，用于识别重启后失效的引用。 |
| Image Domain | Image 的有效区域；Region 灰度统计按显式 domain_policy 选取像素。 |
| Viewport / 视口 | 带中心、倍率、平移、可见 ROI 和图层状态的显示视图；原始对象单独保留。 |
| native_roi / 原始网格 ROI | 按原图坐标取出的原采样网格区域；携带类型与保真元数据。 |
| display / 显示图 | 用于视觉审查的呈现图，可能带缩放、图层或位深映射；转换方式随回执披露。 |
| 候选 Golden | 自动管线或其他来源生成的候选几何真值；默认 verified=false，用于探索。 |
| 已审核 Golden | 经过独立人工审核、有审核人/时间/方法及标注指纹记录的真值；正式精度验收核对同图 SHA-256，规则见 ADR-0005，当前 M12 仍等待实际人工审核。 |
| 机制测试 Golden | 测试程序构造的真值，用于验证匹配与判定逻辑；在证据中明确其测试来源。 |
| sweep / 参数实验 | 有候选数、时间和单次运行预算的参数搜索，保存逐次真实运行与评价证据。 |
| 输出映射 / output_mapping | 显式声明评价所需的四个角色（count/areas/rows/columns）各对应程序里的哪个变量名；引擎认识角色，变量名由调用方声明。硬币命名 `CoinCount/Area/Row/Column` 是案例配置，不是引擎内置。 |
| 空间一一对应 | 基于原始几何的对象匹配，使用 IoU、中心距离及合并/拆分/位移/假阳性/漏检归因。 |
| 硬币识别 | 在指定测试图中逐枚检出独立硬币区域，并输出轮廓、编号、中心坐标和面积；本用例验收标准见 `docs/adr/0002-coin-recognition-acceptance.md`。 |
| HALCON 代码开发者 | 本次端到端测试中编写、执行与改进 `.hdev` 的 Claude Code 开发会话；具体验收约定见 ADR-0003。 |
| 会话分析 | 依据原始消息、工具请求/回执和产物证据，复核开发行为与预期流程的一致性，并形成中文改进报告。 |
| Exploration / 探索模式 | 缺少可用于验收的真值时返回指标、差异和候选排序的模式。 |
| PASS / FAIL / UNVERIFIED | 分别记录已有证据支持通过、已有证据显示失败、尚缺对应验证；状态附具体对象与条件。 |
| 阶段结算 | 完成该轮 Worker 回执、报告核对和资源处理的编排状态。阶段放行另按验收门禁记录。 |
| 阶段放行 | 满足该阶段要求的验收条件后，允许推进后续阶段的决策。 |

Golden 可信规则见 `docs/adr/0005-golden-identity-and-review.md`；字段解析与身份核验的实现待办见 `docs/project-review-2026-10-24.md` R1/R2。
## 候选术语（待 ADR-0008 确认）

以下术语用于方案讨论，暂未纳入已冻结运行接口。

| 术语 | 草案含义 |
| --- | --- |
| post-run observe / 执行后观察 | 一次 HDevelop 执行完成后，在同一 Worker epoch 对显式声明的对象进行统计及可选视图预览，保留原 run_id。 |
| capture plan / 捕获计划 | 根据请求中声明的变量，执行前确定最小 capture_iconic / capture_control 清单；默认零额外捕获。 |
| diagnostic preview / 诊断预览 | 面向 Agent 分析的可视化叠加图，带原始坐标和保真信息，独立于正式交付结果图。 |
| observation status / 观察状态 | 用于描述统计、渲染及图像返回的执行后状态，区别于 HDevelop 脚本运行状态。 |

