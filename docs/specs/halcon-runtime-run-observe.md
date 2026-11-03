# HALCON Runtime MCP：run_hdevelop 执行与观察一体化

> 状态：Specification / ready-for-agent（待实施与验收，不代表代码已修改）。
> 日期：2026-11-01（Asia/Taipei）。
> 来源：现有 HALCON MCP 适配性讨论、第四次 Claude Code 独立硬币开发会话复盘，以及随后经 grill-with-docs 目标审查确认的三项补充。
> 依赖：ADR-0001（Knowledge/Runtime 分离）、ADR-0004（通用实验契约）、ADR-0005（Golden 可信规则）、ADR-0006（中断恢复）、既有 M9/M10/M10.1/M11 Runtime 契约。ADR-0007 的批量知识能力保持现状。
> 交付边界：本规格仅定义 Runtime MCP 现有工具的可选增强；实施、部署、发行与全新 Agent 验收另行安排。

## Problem Statement

Agent 已经能够通过 HALCON Knowledge MCP 查询官方算子，在 Runtime MCP 中真实运行 HDevelop、检查原生对象和放大图像。但常规开发循环仍需在 run_hdevelop、inspect_runtime、open_view、capture_view 之间传递 run_id、object_ref 和 view_id，提前声明对象捕获，再逐步请求统计与预览。对于「改动一次阈值后，Region 数量、面积和轮廓是否改善」等高频问题，交互往返较多。

第四次独立 Claude Code 硬币开发会话共调用 run_hdevelop 21 次，部分调用用于排查无头 HDevEngine 的 dev_display、dump_window_image 及标注图合成。Agent 最终识别出 16 枚硬币并交付程序、CSV 和编号图，但其流程暴露了观察入口的使用成本和诊断预览与正式交付图的职责混淆。该会话只能证明存在优化机会，暂不证明增强接口可减少多少调用。

使用者希望一次运行后直接拿到**明确指定**的区域统计与可选叠加预览，必要时仍使用原有工具深入检查；同时确保执行结果、观察结果与算法验收结论各有独立证据。

## Solution

保留 Knowledge MCP 与 Runtime MCP 双服务结构、HALCON 24.11.x 和原生 HDevelop。**增强现有 run_hdevelop，增加可选 observe 请求**，使其在同一次调用内完成：

1. 在执行前，根据 observe 的显式变量名生成最小对象捕获计划，并与已有 capture_iconic / capture_control 合并；
2. 真实执行一次 HDevelop，保留原有 run_id、失败回执、输入与脚本指纹；
3. 在同一 Worker epoch 中复用 M10 Inspector 取得所需数量、面积、中心及按需灰度统计；
4. 在请求预览时复用 M11 Viewport 生成图片、Region/XLD/编号叠加及原图坐标信息；
5. 返回分离的执行状态、观察状态和必要的文本/图像内容。复杂复查继续调用原有独立工具。

不指定 observe 时沿用旧版 run_hdevelop 的执行、捕获、返回内容及 MCP 返回形态；无需为此新增对外 MCP 工具、替换现有 Viewer、修改知识 MCP，或引入持久化 REPL。

诊断预览用于 Agent 观察，并携带显示保真、缩放、坐标映射和数据来源。原生 .hdev、CSV、正式编号结果图及算法 PASS/FAIL 仍各自独立验收。观察预览的成功不自动判定算法正确。

## User Stories

1. 作为 HDevelop 开发 Agent，我希望一次运行便得到指定 Region 的数量与面积摘要，以便迅速判断候选分割效果。
2. 作为 Agent，我希望一次运行便得到指定 Region 的中心和外接几何，以便定位异常区域。
3. 作为 Agent，我希望可选取得 Region 叠加到输入 Image 的图，以便在调整阈值后直观看到结果。
4. 作为 Agent，我希望对 XLD 使用同一观察入口，以便检查亚像素轮廓而不增加新工具。
5. 作为 Agent，我希望可选显示编号图层，以便同时核对统计对象与图中位置。
6. 作为 Agent，我希望不传预览参数时只得到数值摘要，以便控制视觉上下文开销。
7. 作为 Agent，我希望声明哪些变量需要观察，以便避免保存所有临时对象。
8. 作为 Agent，我希望观察请求自动产生执行前捕获计划，以便减少反复手写 capture_iconic 的负担。
9. 作为 Agent，我希望已显式设置的 capture_iconic 和 capture_control 仍然生效，以便已有脚本保持兼容。
10. 作为 Agent，我希望观察发生在这次运行的原 Worker 内，以便确保数值与图像对应同一次计算。
11. 作为 Agent，我希望观察失败时仍收到真实执行结果和原因，以便区分算法问题与可视化问题。
12. 作为 Agent，我希望 HALCON 执行失败时得到原有错误信息，并明确知道观察已跳过，以便有针对性地修改代码。
13. 作为 Agent，我希望收到 run_id、object_ref 与可选 view_id，以便进一步调用 inspect_runtime、update_view 或 capture_view。
14. 作为 Agent，我希望可通过已有工具查看某个异常 Region 的原尺寸 ROI，以便进行精细判断。
15. 作为 Agent，我希望 Region×Image 的灰度特征仍遵循明确通道与 Domain 策略，以便保证测量语义一致。
16. 作为 Agent，我希望不适用的指标和缺失变量产生准确回执，以便调整请求。
17. 作为 Agent，我希望预览注明采样与位深映射，以便区分显示结果与真实像素。
18. 作为开发者，我希望原始 HDevelop 文件与输入图像保持不变，以便可复现实验。
19. 作为开发者，我希望无头 HDevEngine 环境下也能获得诊断叠加图，以便减少自写窗口绘制探针。
20. 作为开发者，我希望正式交付图片可以由已有 HDevelop 输出或既有视图产物流程单独制作和验收，以便满足实际交付格式要求。
21. 作为旧客户端使用者，我希望不使用 observe 时所有旧调用正常工作，以便平滑升级。
22. 作为维护者，我希望复用 M10/M11 的统计及渲染逻辑，以便避免维护两套指标定义和坐标变换。
23. 作为维护者，我希望捕获、统计和图像返回都有现有预算与超时约束，以便避免长时运行和对象内存膨胀。
24. 作为维护者，我希望对象过期、释放和 Worker 重启遵循既有错误语义，以便解释运行后观察失败。
25. 作为 MCP 客户端，我希望预览开启时得到真正的图片内容和对应 JSON 元数据，以便模型能直接查看并保持坐标可追踪。
26. 作为验收者，我希望主程序真实执行成功与观察成功分别判定，以便防止只看退出码就宣布观察成功。
27. 作为验收者，我希望候选算法正确性仍通过独立真值和空间一一对应审核，以便避免「数量相同但漏检、拆分」被误判。
28. 作为验收者，我希望有旧版和新版对照的真实 Agent 会话记录，以便衡量工具调用、Token、用时与质量的实际变化。
29. 作为编排者，我希望规格发布后由后续任务明确安排实施时间，以便避免 to-spec 直接触发部署或测试运行。

## Implementation Decisions

### 入口、范围与兼容

- 对外入口保持现有 run_hdevelop，仅新增**可选** observe 请求对象；不新增第 13 个 Runtime MCP 工具，也不移除 inspect_runtime、open_view、update_view、capture_view、get_run_variables 或 release_runtime_objects。
- observe 省略时沿用旧版行为和返回契约，默认零额外对象捕获、零额外预览；现有 path、procedure、parameters、iconic_inputs、constants、outputs、limit、offset、mode、timeout_seconds 和显式捕获参数继续生效。
- observe 第一阶段至少允许声明一个 Image 变量、一个 Region 对象集合与可选 XLD 集合，以及需要的统计指标和预览开关；允许只要求统计、只要求预览或两者同时要求。具体字段规范遵循已有命名、指标类型和视图图层契约。
- 工具描述中加入最短的「执行后统计」「执行后叠加预览」例子，使 Agent 能直接发现常用路径；深度检查仍通过原独立工具完成。

### 运行前捕获计划

- 对 observe 中显式声明的变量，在 Worker 执行前生成最小 capture plan；与用户已有 capture_iconic / capture_control 去重合并，不改变已有捕获语义和总数量限制。禁止执行结束后因未捕获而静默重新运行脚本。
- 观察变量名必须通过既有合法标识符和对象类型校验。参数结构非法或超出上限时在执行前返回 invalid_argument，避免部分执行；实际运行时缺失的对象/类型不符按观察错误处理，并保留真实运行回执。
- 原始 Image、Region、XLD 和控制元组仍只在 Worker 内存中保留引用，run_id 与 Worker epoch 继续管理生命周期，释放和重启后使用既有 object_expired / view_expired 分类。

### 运行后观察编排

- 以 Runtime MCP 对外 run_hdevelop 调用作为主要验收缝隙（highest practical test seam），底层依次调用已存在的执行 Controller、Inspector 和 Viewport；不复制 HALCON 分割、统计、ROI 映射、绘图实现。
- 同一请求执行 HDevelop **一次**；后续数值和预览来自该次 run 的对象引用，返回可追踪 run_id、object_ref 和产生时的 Worker epoch。若已创建可供继续聚焦的 view_id，则如实返回。
- Region/HTuple/XLD 的统计语义、分页和允许指标沿用 Inspector；Region×Image 灰度测量必须遵守 domain_policy、通道与空 Region 规则；不支持的指标沿用 allowed_metrics/unsupported_metrics，不编造零值。
- 预览使用 Viewport 既有 Image、Region、XLD、indices 图层和原始坐标映射；目标是无头环境中可直接取得可见叠加图，避免依赖 HDevelop dev_display/dump_window_image 的显示缓冲。数据仍以原始 HObject 为权威，display 图、native_roi 的 fidelity 与映射元数据如实保留。
- 预览开启时复用既有文本 JSON + MCP Image 内容机制；未开启预览沿用精简文本响应。所有输出图像或元数据保存在既有受控 run/inspection 产物范围内，不新建 C 盘路径。

### 状态与预算

- 明确区分三个层次：**execution**（HDevelop 真实执行）、**observation**（对象统计及预览）和**acceptance**（独立算法验收）。observe 返回 execution 与 observation 的状态；不自动生成算法 PASS。
- 原有 run 的 status、ok、exit_status、错误位置及证据保持执行本身的真实语义。执行失败时观察标记 skipped 并说明原因；执行成功但观察部分失败时报告 partial/failed 及逐项原因，仍保留已成功的统计或图像、原 run_id 和执行结果。
- 复用现有 Inspector 的 limit/max_bytes/time_budget_ms、Viewport 的 max_pixels、Worker 的超时/取消/引用清理机制；默认摘要与小预览、按需扩展。额外观察时间与耗费应在回执中与算法执行耗时分别披露，避免把渲染开销归因于算法。
- 多图或多个 Region 集合、任意自动识别变量名、自动全量捕获和复杂自动诊断先不纳入第一阶段。

### 诊断预览与交付

- 诊断预览供 Agent 决策、复核和继续聚焦。它可以包含绿色轮廓、编号及其他显示层，但明确标注为诊断图。
- 正式交付仍由明确指定的 HDevelop 写图或经验证的现有结果流程提供，独立检查文件是否存在、图像通道/像素/编号和需求匹配。预览生成成功不得替代交付产物的验收。
- 知识 MCP、M12 参数实验和 Golden 正式放行规则保持独立；未来如需把 observe 集成到参数 sweep，另起需求。

## Testing Decisions

- **优先使用一个最高层测试缝隙：通过真实 MCP 客户端调用 run_hdevelop，检查实际工具响应、图片内容、run_id、状态与源文件不变性**。仅在错误定位或快速边界校验时补充契约单测。复用已有 Runtime MCP stdio、真实 HALCON、M10 Inspector、M11 Viewport 的验收先例。
- 兼容回归：省略 observe，断言旧版调用不额外捕获和渲染，返回形态与关键字段不变。
- 正常路径：同一张 300×300 硬币测试图，指定 Image+Coins Region，单次 run_hdevelop 返回 16 个区域的计数与面积/中心摘要、叠加预览及有效对象引用；结果和真实源对象一一对应。硬币数量是工作流断言，不替代独立 Golden 精度验收。
- 一次执行证明：用受控的可观测执行计数/运行记录，确认启用 observe 后只生成一次算法 run；捕获、Inspect 和 Viewport 不触发再次执行；观察与运行使用同一个 Worker epoch。
- 失败路径：非法变量名/超限请求执行前拒绝；合法但不存在的变量、无效指标、图像/区域类型不匹配、图层生成错误按观察失败分类；当执行本身失败时保留 HALCON 原始错误及 observation=skipped。
- 部分成功：Region 统计成功而预览失败时仍返回指标；预览成功而部分统计不适用时返回有效图像和明确指标错误；执行 ok 不因观察失败被改写。
- 保真和可视：真实 MCP 响应须包含可供 Agent 识别的图片内容及 JSON；原始图像、源脚本指纹保持不变；native_roi 与 display 按既有像素、坐标、通道和 fidelity 验收；确认无头环境可渲染 Region/编号图层。
- 资源回归：捕获计划遵守上限；超时/取消/Worker 重启/释放后旧引用准确失效；重复运行不导致跨 run 引用串用。保留已有 stdout 纯 MCP、日志受控输出和磁盘空间策略。
- 最终 Agent 对照：用相同模型、图像、任务约束及预算，安排旧版流程与增强版流程的全新隔离会话；记录首次有效 HDevelop 时间、真实执行/工具调用次数、Token、人工介入、结果质量与失败轮次。至少做数次独立样本，报告原始证据与不确定性；是否有显著收益由数据决定，不在规格中预设百分比。
- 真实算法精度以已有独立审核 Golden 和空间匹配证据为准；正式交付图另行检查，执行、观察和验收分开记录 PASS/FAIL/UNVERIFIED。

## Out of Scope

- 新增独立的「execute_and_observe」外部工具或删除合并原有 Runtime MCP 工具。
- HDevelop 片段 REPL、跨调用持久内核、任意 Python 脚本执行、任务专用动态插件。
- 重写 M10 Inspector/M11 Viewport 或增加大量预制视觉算子。
- 自动猜测要检查的全部变量、默认捕获所有 HObject、跨 Worker 共享/落盘原始对象。
- 将诊断预览直接作为正式交付验收，或在该工具里重新实现 Golden 审核、算法自动 PASS。
- 对安装器、客户端全局注册、发行版本和生产现场部署作修改。
- 自动启动新的 Claude Code 开发、Reviewer、Orca 编排或设备测试。

## Further Notes

- 该方案已经过用户讨论与精简 grill 审查：只补充执行前捕获计划、执行/观察状态分离、诊断图与交付图职责分离三个高价值决策，不扩大项目功能面。
- 既有能力包括：M9 的一次真实执行与 run_id、M10/M10.1 的对象与灰度统计、M11 的图层/ROI/保真元数据，以及 MCP Image 返回机制。优先复用。
- 第四次硬币会话共有 21 次 run_hdevelop 调用；其中有算法试验和正式结果图的工作，不能将其全部视为可由 observe 消除的往返。性能收益要在受控新会话中实际测量。
- 当前规格仅发布并标记 ready-for-agent，**后续实施时机由用户另行安排**；进入 to-tickets 前可据此拆成最小执行契约、服务层返回与真实 Agent 验收任务。
