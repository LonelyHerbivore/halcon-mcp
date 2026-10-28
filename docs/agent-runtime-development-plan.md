# HALCON Agent Runtime（Python）开发路线与逐项验证计划

> 状态：规划提案，尚未实施。基于 halcon test/ClaudeCode会话分析/03_复盘与改进建议.md 及 2026-10-23 的硬币实验。保留 M0–M6 已有功能与验收，新增阶段 M7–M13。

## 0. 产品范围和技术事实

- **新增代码只使用 Python**。不采用 C#，也不重新实现 HALCON 解释器。
- **两条可独立启用的接口**：原有知识 MCP（七工具，只读）保持兼容；新增 halcon-runtime-mcp（执行/观察，需用户显式启用）。两个 MCP 可以在同一安装包中，但权限和进程分离。
- Python 主路线：本机 HALCON 24.11.1.0 + 官方 mvtec-halcon==24111.0.0 + HDevEngine/Python；hrun.exe 用于最初严格校验及故障退路。不要将 Python 绑定或 MVTec DLL 未经授权打包进发行包。
- 本机官方 Python 示例位于 F:/Halcon24/MVTec/AppData/HALCON-24.11-Progress-Steady/examples/hdevengine/python/exec_procedures/exec_procedures.py；示例包含 HDevEngine、HDevProgram、HDevProcedureCall 及输出 HTuple/HObject 调用。
- HDevProgramCall 的 get_control_var_by_name 和 get_iconic_var_by_name 在 HALCON 文档中已列出，但对**本机绑定**的实际兼容性仍要通过 M8 探针证明。
- HDevEngine 配置是 mutable singleton，Worker 采用进程级隔离，初期每次只允许单会话执行。dev_display 等 GUI 算子不能默认等价于 HDevelop 图形窗口；预览要另行实现。
- 目标是“真实执行→数值和图像对象证据→参数调整→独立验收”。不承诺自动逐行断点调试、完整 IDE、自动修复任意程序。
- 不做 Windows 多账户/SID/ACL 测试。执行工具必须有用户显式启用、授权工作目录、运行超时、子进程清理、输出大小和路径边界；不把这误称为强沙箱。

## 1. 分阶段交付与测试门禁

### M7 — P0：合法 .hdev 模板与生成规范

交付：
1. Python 原生 HDevelop XML 生成器，主程序与 Procedure 两种骨架；代码进入 l 节点、注释进入 c 节点；按 XML 规则转义，不把普通文本改名为 .hdev。
2. halcon_usage_guide 新增生成、验证指南；read_example 明确“展开的代码行不等于磁盘原始 XML 文件”。
3. CLI 提供生成最小脚本、解析错误定位；引导 Agent 先保存可加载脚本再扩展算法。

验收：
- [T7-1] 单测：中文注释、尖括号、换行、空输入、错误 XML、重复生成等场景；输出结构与签名稳定。
- [T7-2] 真实 HALCON：hrun -b -P 可加载新模板，返回码 0；原始纯文本假 .hdev 失败且报告指向格式问题。
- [T7-3] MCP：旧七工具契约测试通过；生成指南包含可执行模板、真实验证命令和“未运行不称 PASS”的提醒。
- **G7**：Agent 无须人工 XML 修复即可生成一份可以严格加载的 .hdev。

### M8 — Python HDevEngine 可行性探针（技术前置门禁）

交付：
1. 在独立 Runtime 虚拟环境安装与 HALCON 24.11.1 匹配的官方 Python 绑定，不改知识 MCP 的 uv.lock。
2. 实测 HDevProcedureCall 输入控制参数、输入 Image、输出 HTuple 和 Region。
3. 实测 HDevProgramCall 对 detect_coins.hdev 的 CoinCount、Area、SelectedRegions 变量访问；评估 dev_*、本机 HALCON License、Python 3.12、异常类型及 singleton 限制。

验收：
- [T8-1] 参考本机官方 exec_procedures.py，完成 Procedure 的 Image 输入、控制输入、Region/数值输出，一一核对实际数据。
- [T8-2] 直接执行现有硬币程序后，按名称读取 CoinCount=16、Area 16 项、SelectedRegions 16 个对象。
- [T8-3] 测试不存在变量、错误 HDevelop 程序、错版本/缺包/授权异常；每种失败明确归因。
- [T8-4] Worker 进程重启后配置复位；跨 Worker 不共享运行上下文。
- **G8**：Python 真实取到控制变量和 Iconic Object 才确认 HDevEngine 为主路线；否则先保留 hrun 数值模式，并修订对象观察路线，不臆造能力。

### M9 — P0：真实脚本执行和结果采集

交付：
1. 可选 CLI 和 Runtime MCP：validate_hdevelop、run_hdevelop、get_run_variables。
2. Worker 子进程加载 HDevelop 文件；返回 run_id、exit_status、HALCON 版本、输入/脚本哈希、错误位置、耗时和指定 HTuple 数值摘要。
3. 支持按需输出 Tuple，默认采样/分页/截断；保持用户原始 .hdev 和 PNG 文件不变。
4. 参数化优先 Procedure 的输入参数；hrun -D 不会覆盖程序内部 := 赋值，兼容老程序时只能在隔离的临时 XML 副本中改指定常量。

验收：
- [T9-1] 正常与非法脚本：解析失败、执行异常、缺图片/变量、空 Tuple 可区分；只读源文件哈希未变。
- [T9-2] 超时/取消/Worker 被杀后重启成功；无遗留正在运行的子进程。
- [T9-3] 硬币初始 DynOffset=12 检出 5，最终 DynOffset=5 检出 16；返回面积和中心坐标；不得仅用视觉目测充当执行结果。
- [T9-4] Runtime MCP 接口 initialize→tools/list→tools/call 成功，所有协议 stdout 无日志污染；未启用执行时旧知识 MCP 仍只读。
- **G9**：Agent 不依赖 FastCtx 就能拿到真正执行的控制变量数值和错误原因。

### M10 — HDevelop 图像变量与控制变量窗口的 Agent 版本

交付：
1. Python Worker 内对象注册表：run_id/object_ref，记录对象类型、生命周期、内存使用。引用仅在所属运行会话有效；过期返回明确错误。
2. get_run_variables、inspect_halcon_object：HTuple 的长度/类型/采样，Image 尺寸/通道/像素类型，Region 数量/面积/中心/圆度/bbox，XLD 数量/长度/bbox。
3. render_halcon_preview：原始图与 Region/XLD 叠加、mask、ROI、轮廓颜色、原分辨率查看；预览不修改原始图或算法对象。
4. 先实现执行后变量快照；不宣称任意算子执行中可以即时暂停读取变量。可选的阶段检查点通过拆分 Procedure 实现。

验收：
- [T10-1] 对硬币样图 Region 返回 16 个组件、16 个中心、面积范围 1592–1740；Tuple 长度大于上限时分页而不输出全部。
- [T10-2] Image/Region/XLD 类型与不适用统计处理正确；全空 Region、错误引用、重启后旧引用失效。
- [T10-3] ROI 边界、超大图片和预览最大尺寸限制；生成绿色轮廓图与人工核对的硬币位置一致。
- [T10-4] 压测重复运行与对象释放，保证不会随着反复试验无限增长。
- **G10**：Agent 能像看图像/控制变量窗口一样，按需索取小型 JSON 和局部图像，而不将整个 HObject 放入上下文。

### M11 — P1：真实指标驱动的自动参数迭代

交付：
1. sweep_parameters（候选参数和次数上限）、compare_runs（运行指标与分割轮廓差异）。
2. 先使用受限网格搜索；每次运行保存版本、输入图 SHA、参数、数量/面积/中心/IoU、状态、图像结果和 CSV/JSON。
3. 测试数据包括独立人工确认的 16 个硬币中心/轮廓 Golden。仅有 CoinCount=16 不算算法正确，必须能发现“一个误拆分加一个漏检”。
4. 无标注真值或明确目标时只返回探索结果，不假称最优参数。

验收：
- [T11-1] 从 DynOffset=12 的 CoinCount=5 出发，在试验预算内自动找到 DynOffset≈3–7、CoinCount=16 且与人工 Golden 一一对应的参数。
- [T11-2] 制造硬币粘连、拆分、位移和假阳性，使数目不变但空间指标失败；compare_runs 必须拒绝“数量正确即通过”。
- [T11-3] 重复相同输入/参数得到可复现结果；超时、失败、取消后不丢历史记录；每次有对应真实运行证据。
- [T11-4] 同时验证输出图原图哈希不变，不把预览转换当成算法数据。
- **G11**：一次自动参数迭代完整展示从 5→16 的改进，并提供位置质量和可复现记录。

### M12 — P1/P2：减少知识查询、正确区分算子和 procedure

交付：
1. 限额批量算子签名/精简签名模式（建议单次最多 10 个名称），不删除既有 get_operator。
2. get_operator 对 unavailable 给出明确下一步，但没有官方证据不把外部 procedure 当成官方算子；提供相近项检索指引。
3. read_example 返回显示代码与原始 XML 之间的格式区别，明确 physical_line/flattened_line。
4. Agent 用法约束：只查关键算子，先落地可运行初稿，不默认搜索一整台计算机或一次性读取所有文档。

验收：
- [T12-1] 批量查询包含 8 个有效 + 2 个不存在算子，各条真实签名与旧接口一致；顺序、截断、错误字段正确。
- [T12-2] 对 disp_message、dev_update_off 等未收录名称，返回可信的 unavailable/可能是 procedure 提示，严禁虚构官方签名。
- [T12-3] read_example 提供 XML 原始来源和代码片段边界；可读版不是可直接加载的完整 .hdev。
- [T12-4] 对同样 10 算子的查询，比较旧版与精简模式的调用次数/输出字符，必须看到可复现的减少；七工具回归保持全绿。
- **G12**：减少冗余检索而不降低签名正确性和来源可追溯性。

### M13 — Claude Code / Codex 真实 Agent 全流程与发行验收

交付：
1. 使用同一枚硬币测试图、同型号 Agent 和一致任务约束，分别记录基线与新版本的工具调用、费用估算、失败次数、代码修复次数、最终结果。
2. 从新的 Claude Code 会话完成 MCP 查官方算子→生成真正 .hdev→运行→读变量/Region→调参→渲染→中文报告。
3. 另用异常代码、空图、损坏图片、大量 Region、运行超时做失败恢复。
4. 适配 Python 运行时的可选安装/手动启用，单独核验 HALCON 版权与绑定许可；保留当前 v0.1.0 知识 MCP 的安装包和工作流程兼容。

验收：
- [T13-1] 不进行人工代码修复的新会话能生成可运行 .hdev，真实检测得到 16 个硬币、16 个空间对应中心和结果图。
- [T13-2] 记录工具调用及上下文消耗；以第一轮的 57 次调用、32 次 get_operator、max_turns 失败作为历史基线，比较同模型新会话。未控制模型/环境变量时只能称为探索性对比。
- [T13-3] 新旧 MCP 协议兼容、禁用执行模式、进程崩溃恢复、许可证错误、超时与限额正确。
- [T13-4] 目标机必须有合法 HALCON 24.11 和匹配 Python 绑定；没有本机授权的 MVTec 组件不得随 Setup 分发。真实未跑的安装项标 UNVERIFIED。
- **G13**：知识查询→代码→执行→观察→参数优化→证据报告闭环，独立测试 PASS 才称“Agent 自主完成”。

## 2. 复盘问题与测试一一对应

| 来源 | 改进项 | 阶段 | 验证 |
|---|---|---|---|
| P0 | 原生 .hdev XML/代码模板 | M7 | T7-1～T7-3 |
| P0 | 运行验证和不得假报成功 | M8/M9/M13 | T8-2、T9-1/T9-3、T13-1 |
| P1 | get_operator 32 次重复调用 | M12/M13 | T12-1/T12-4、T13-2 |
| P1 | 真实数值驱动参数迭代 | M9/M11 | T9-3、T11-1～T11-4 |
| P2 | 算子、外部 procedure 和未收录区分 | M12 | T12-2 |
| P2 | read_example 片段非真实文件 XML | M7/M12 | T7-3、T12-3 |
| P2 | 减少默认环境探索 | M12/M13 | T12-4、T13-2 |
| Agent Runtime | 程序/控制/图像变量窗口 | M8/M10 | T8-2、T10-1～T10-4 |
| Agent Runtime | Region/XLD 叠加和差异 | M10/M11 | T10-3、T11-2 |

## 3. 测试数据与验收规则

- 固定实机样图：`halcon test/test img.png`，真实验收基线为 16 枚；独立于算法人工审核的 Golden 中心/轮廓仍需建立（不能直接用本次算法输出做 Ground Truth）。
- 对照：`halcon test/detect_coins.hdev` 最终版、Claude 初稿参数 `DynOffset=12`；原始两轮日志可作为历史基线但不随 Git 上传。
- 每项任务均交付：源码、单测、至少一个负例、真实 HALCON 测试日志（适用时）、独立验收 PASS/FAIL、中文实验报告。真实环境缺席时标 SKIP/UNVERIFIED，不算 PASS。
- 代码、临时运行、CSV/JSON 和预览产物都在项目选择的实验根目录，不能覆盖 HALCON 安装和原图片。
- 优先开发功能。不做 Windows 多用户/SID/ACL 验收；涉及实际执行用户脚本需要明确授权，避免允许任意未审查 HDevelop 代码影响机器。
- M7 开始前先在 docs/decisions.md 记录“新增可选 Runtime”决策，并给 AGENTS.md 增加 vNext 范围说明。原 v0.1.0 的“知识 MCP 不执行代码”约束继续成立。
- 每个里程碑完成后由独立 Agent 复测并记录提交 SHA。G8 是唯一高风险技术前置门禁；不通过时停止承诺 Iconic Observer，调整 hrun 过渡方案后再推进。

## 4. 推荐首个可见成果

不等到 M13。完成 M7–M9 即应演示：Claude Code 用 HALCON MCP 得到正确的 .hdev 模板，Python Runtime 实际运行，同一张图返回 CoinCount=16、Area/Row/Column 数值和可复现错误报告。完成 M10 后再引入 Region/XLD 观察与预览，M11 才开始自动调参。
