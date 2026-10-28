# HALCON Agent Runtime（Python）开发路线与逐项验证计划 v0.2

> 状态：整合规划 v0.2，尚未实施。v0.1 原文件保留供对比。基于 halcon test/ClaudeCode会话分析/03_复盘与改进建议.md 及 2026-10-23 的硬币实验。保留 M0–M6 已有功能与验收，新增阶段 M7–M14。

## 0. 产品范围和技术事实

- **新增代码只使用 Python**。不采用 C#，也不重新实现 HALCON 解释器。
- **两条可独立启用的接口**：原有知识 MCP（七工具，只读）保持兼容；新增 halcon-runtime-mcp（执行/观察，需用户显式启用）。两个 MCP 可以在同一安装包中，但权限和进程分离。
- Python 主路线：本机 HALCON 24.11.1.0 + 官方 mvtec-halcon==24111.0.0 + HDevEngine/Python；hrun.exe 用于最初严格校验及故障退路。不要将 Python 绑定或 MVTec DLL 未经授权打包进发行包。
- 本机官方 Python 示例位于 F:/Halcon24/MVTec/AppData/HALCON-24.11-Progress-Steady/examples/hdevengine/python/exec_procedures/exec_procedures.py；示例包含 HDevEngine、HDevProgram、HDevProcedureCall 及输出 HTuple/HObject 调用。
- HDevProgramCall 的 get_control_var_by_name 和 get_iconic_var_by_name 在 HALCON 文档中已列出，但对**本机绑定**的实际兼容性仍要通过 M8 探针证明。
- HDevEngine 配置是 mutable singleton，Worker 采用进程级隔离，初期每次只允许单会话执行。dev_display 等 GUI 算子不能默认等价于 HDevelop 图形窗口；预览要另行实现。
- 目标是“真实执行→数值和图像对象证据→参数调整→独立验收”。不承诺自动逐行断点调试、完整 IDE、自动修复任意程序。
- 不做 Windows 多账户/SID/ACL 测试。执行工具必须有用户显式启用、授权工作目录、运行超时、子进程清理、输出大小和路径边界；不把这误称为强沙箱。

## 0.1 v0.2 核心原则

1. 面向 Agent 的 HALCON 开发环境，优先提供**可复用结构化工具**，让 Agent 只传运行 ID、对象 ID、属性名、ROI、缩放和参数即可得到结果。工具内部的图像统计、转换、绘图均由 Python 实现，不让每个 Agent 即席编写这些脚本。
2. **HObject 是原始数据权威来源**：Image 保留数据类型、像素值、通道、domain；Region 保留真实像素区域；XLD 保留原始亚像素轮廓。缩放、渲染、着色仅修改 Viewport，不修改原始对象。
3. **图形窗口交互**：允许 Agent 用 center(row,column)、pan、zoom、focus(object,index,padding) 控制当前图形视野，像 HDevelop 中滚轮、拖动、自动定位 Region 一样进行 Review。
4. **严格区分原始 ROI 与显示图像**。原始 ROI 按原始网格无重采样输出，支持时以无损 PNG 传输；显示倍率大于 1 时可用最近邻像素复制供放大审查。其它插值、缩小、高位深显示映射必须明确标注。即使 MCP 发送的是无损图片，也不保证视觉模型内部没有再缩放。
5. 大图优先全图坐标导航 + 原始分辨率 ROI；Region/XLD 的彩色轮廓属于独立 overlay，任何图像叠加都不能覆盖算法输入像素。
6. 默认返回摘要和对象引用，按需展开 Tuple、像素或轮廓；分页、输出字节预算、生命周期和跨运行引用失效均有测试。
7. 完整闭环依次达到“合法脚本→真实执行→对象观察→视图审查→真实指标自动调参”。单次 CoinCount=16 不等于分割正确，必须用独立 Golden 做目标空间对应验证。

### 系统组件与通用工具契约（拟议）

```text
Claude Code / Codex / 其它 MCP Agent
    ├── 原有 Knowledge MCP（七工具，只读）
    └── 可选 Runtime MCP（Python 控制器，用户显式启用）
           ├── Python Worker + HDevEngine（会话与对象引用）
           ├── hrun Adapter（早期验证与回退）
           ├── Runtime Inspector（HTuple / Image / Region / XLD）
           ├── Agent Viewport（视图状态 + ROI + overlay）
           └── Experiment Engine（参数集 + 指标 + Golden）
```

| 工具 | Agent 输入 | 主要返回 |
|---|---|---|
| `validate_hdevelop` | 合法工作区内的脚本 | 格式、加载状态和错误定位 |
| `run_hdevelop` | Procedure/程序、输入控制参数、输入对象、输出要求、预算 | run_id、状态、数值摘要、错误 |
| `inspect_runtime` | run_id、变量/object_ref、metrics、分页；灰度统计增加 image_ref、region_ref、channel、domain_policy | 控制变量、几何属性、Region×Image 像素特征、引用及精度说明 |
| `open_view` | 图像文件引用或 Image/Region/XLD object_ref、图层 | view_id、原图尺寸、坐标状态 |
| `update_view` | view_id、center/pan/zoom/focus、图层 | 更新后的视野、原图坐标映射 |
| `capture_view` | view_id、native_roi/display、输出与层设置 | 图像/引用、ROI 坐标、像素/转换保真信息 |
| `sweep_parameters` | 参数列表/范围、评价指标、资源预算 | 可重现实验表、候选、证据 |
| `compare_runs` | 多个 run_id、数值和位置指标 | 差异统计、对齐视野、错误分割提示 |

原则：这些是**计划中的通用接口，不是目前已存在的工具**。单个工具内依对象类型启用适用属性。无效属性要返回可用 metrics，不能静默跳过；也不允许一个接口接收任意 Python 表达式进行隐式执行。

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

### M10 — P0：统一对象检查与结构化反馈（通用 Inspector）

交付：
1. Python Worker 保存 HTuple、Image、Region、XLD 原始对象引用。通过 run_id/object_ref 绑定会话及生命周期；不把完整像素和轮廓坐标推入 LLM 上下文。
2. 通用 `inspect_runtime` 按 object_type 和 metrics 自动调用合适的 HALCON 算子：控制变量长度/类型/采样；Image 宽高、通道、type/domain；Region 面积/中心/圆度/bbox；XLD 条数、长度、亚像素坐标/bbox。
3. 提供基于原始坐标的精确像素采样与按索引检索；默认 summary，需要 items/range 时才分页。原始 HObject/HTuple 的精度不因生成预览而改变。
4. 对不支持指标、错误对象、释放/失效引用、超大元组和不可序列化数字（NaN/Inf）有明确的错误/值编码规则。

验收：
- [T10-1] 硬币 Region 总数=16，面积范围 1592–1740 px²，16 个中心与 HALCON 输出一致。
- [T10-2] Image、Region、XLD、HTuple 混合对象中，合法属性正确，不适用属性返回 allowed_metrics 而不编造结果。
- [T10-3] 1 万个 Tuple 元素与成千对象的测试只返回摘要/所请求页，大小上限生效；默认返回不会撑满上下文。
- [T10-4] 运行完成、Worker 崩溃、释放、重启、跨 run 引用均有正确的生命周期与 expired 状态；多次运行不无限增长内存。
- [T10-5] 8-bit、16-bit、real 的少量像素采样与 HALCON 原始数值逐点一致；Domain 外像素读法及坐标约定明确。
- **G10**：Agent 仅输入对象 ID 和指标即可获得原始变量或几何统计，无需自己写 Python 检查脚本。

### M10.1 — P0：Region × Image 关联像素统计（纳入 G10）

**遗漏补充**：Region 本身只有几何与像素集合；其内部灰度/颜色特征必须结合对应 Image。扩展通用 `inspect_runtime`，不额外让 Agent 写 Python 代码，也不必为每种特征增加单独 MCP 工具。

- **输入契约**：`region_ref`、`image_ref`、`metrics`、`channel`、`object_indices`、`domain_policy`、`detail`、`limit`/`offset`。其中灰度统计必须提供 image_ref；Region 数组按对象索引分别返回结果；多通道必须明确通道或选择逐通道汇总，不默认将 RGB 直接混合为灰度。
- **P0 指标**：mean、stddev、variance、min、max、range、valid_pixel_count。variance 明确采用何种定义，并验证是否与 HALCON `intensity` 返回的 Deviation 计算一致。
- **可选昂贵指标**：percentiles、histogram、entropy；后续可扩展与邻近背景环形 Region 的对比度、前景背景强度差、光照均匀性等。昂贵统计仅按 metrics 请求计算，默认摘要，数组分页。
- **底层实现参考**：HALCON/Python 的 `intensity(Regions,Image)`、`min_max_gray(Regions,Image,Percent)`、`gray_histo(Region,Image)`、`entropy_gray(Regions,Image)`；对 Python 绑定参数和异常必须实测后使用，不靠猜测签名。
- **精度警告**：部分 HALCON 灰度统计会忽略图像已有 Domain，用户要求统计 Region∩Domain 时必须显式做交集；`gray_histo` 对 uint2/int2/int4/real 等输入会映射为 256 档，此直方图应标明是量化结果而非原始像素值精确分布；`entropy_gray` 支持类型需校验。对不支持类型明确拒绝或在 Agent 指定时选择带说明的显示映射，绝不隐式截断原始灰度。
- **输出契约**：每个 region_index 返回 sample_count、channel、domain_policy、dtype、各指标及计算来源/精度；无效/空 Region、Image 尺寸不匹配、无 image_ref、无效通道提供结构化错误。

**新增对应测试与 G10 验收**：

- **T10-6 已知样本统计**：构造已知灰度数组和 1 / 多个 Region，真实 HALCON 计算的 mean/stddev/variance/min/max 与独立 Python 真值逐项核对，声明浮点容差和标准差定义。
- **T10-7 Image/通道关联**：同 Region 更换 Image 与 RGB 单通道产生不同且正确的结果；缺失 image_ref、非法通道、坐标超出 Image 时明确报错。
- **T10-8 Domain 与空结果**：Region、Image Domain 部分交叠；对 domain_policy=intersection 显式取交集，统计 sample_count 精确；region_only 按声明的规则运行；空 Region、无有效像素和边缘 Region 清楚降级。
- **T10-9 位深和信息完整性**：byte、uint2、real 类型的原始均值与方差精确复核；非 byte 直方图的 256 档量化必须显式报告；entropy_gray 类型不支持时明确说明。
- **T10-10 批量与预算**：1000+ Region 各自统计、分页/截断、histogram 选择性执行、结果字节限制和超时正确；Agent 默认只得到必要摘要，不被完整数组淹没。

**G10 增补**：Agent 传入 Region 引用 + Image 引用 + 指标列表，就能取得可信灰度/颜色统计；对象统计、像素范围、通道及精度语义均可追溯。

### M11 — P0：Agent Viewport 持久图形窗口、原尺寸保真与滚轮式 Review

交付：
1. 实现 `open_view`、`update_view`、`capture_view`。每个 view_id 保存原图尺寸、中心、zoom、平移、当前 visible_roi、viewport_size 和显示层，可多轮连续调整，支持 focus(object_ref,index,padding)。
2. **native_roi**：通过原图 Row/Column 裁剪，保留原采样网格，默认无插值；获取任意 ROI 后仍可反查到原图坐标。Image/Region/XLD 源对象不可修改。
3. **display**：当前视野的呈现图。默认 1:1；整数倍放大采用 nearest 作为无新灰度值的像素复制，允许 pan/zoom；缩小时显式标记重采样，不称原始无损图。提供显示与原始图像的双向坐标映射。
4. Layer 只管理显示：原图、Region mask/outline、XLD、编号、alpha；可开关叠加并锁定不同 run 的相同视野。Region/XLD 的精确数据仍由 object_ref 持有，不以渲染后的 PNG 当真实几何。
5. **格式与输入**：8-bit 灰度/RGB 支持无损 PNG；16-bit 灰度 PNG 要验证实际读取链路的位深往返。real/int4/多通道或复杂 domain 无法作为普通可供视觉模型解释的 PNG 原样表达时，保留原 HObject/HOBJ，另提供带映射元数据的视觉显示图；绝不静默归一到 byte。
6. 图像大于客户端模型可可靠检查范围时，采用全图概览+原分辨率 ROI；可直接询问原始像素。MCP 输出无损并不保证模型内部没有缩放。
7. 所有视图结果记录 source_dtype、preview_dtype、fidelity、display_mapping、visible_roi、row_column_transform、object_ref、run_id、尺寸与分辨率。

验收：
- [T11-V1] 4000×3000 输入图：native_roi 宽高、逐像素值、ROI 原图坐标完全一致，源文件 SHA-256 不变。
- [T11-V2] 指定 focus(row,column)，连续 zoom ×2/×4/×8 和 pan，输出可见范围、中心与正反坐标映射无累计偏移。
- [T11-V3] 最近邻放大显示的每个像素均映射到正确原始采样值；之后重新获取 native_roi 与原图逐点一致；缩小图被明确标注为 display。
- [T11-V4] 叠加 Region 和 XLD 可见、定位正确，隐藏图层后原始视图不残留画线；原始 Region 面积、XLD 浮点几何完全不变。
- [T11-V5] focus(object_ref,index,padding) 正确定位特定硬币或缺陷；边界 ROI、空对象、超范围、非整数中心坐标有明确处理。
- [T11-V6] PNG 无损验证比较**解码后的像素与类型**而非文件哈希：8-bit 灰度/RGB 无损；16-bit 按端到端解码能力分类；real 等返回原始引用+声明映射的显示图。
- [T11-V7] 相同两次 run 的 Viewport 使用完全相同坐标与倍率比较结果；ROI 裁剪不会修改算法数据。
- [T11-V8] Claude Code 或 Codex 真正通过 MCP 完成“打开图像→聚焦某 Region→放大→平移→检查像素→继续 Review”，不编写临时 Python 绘图代码，并保留工具轨迹。
- **G11**：Agent 可像 HDevelop 人类工程师一样在原始坐标上移动与放大审查，同时保证原始数据与几何引用保真；没有证据不得声称视觉模型逐像素查看了全图。

### M12 — P1：真实指标驱动的自动参数迭代

交付：
1. sweep_parameters（候选参数和次数上限）、compare_runs（运行指标与分割轮廓差异）。
2. 先使用受限网格搜索；每次运行保存版本、输入图 SHA、参数、数量/面积/中心/IoU、状态、图像结果和 CSV/JSON。
3. 测试数据包括独立人工确认的 16 个硬币中心/轮廓 Golden。仅有 CoinCount=16 不算算法正确，必须能发现“一个误拆分加一个漏检”。
4. 无标注真值或明确目标时只返回探索结果，不假称最优参数。

验收：
- [T12-1] 从 DynOffset=12 的 CoinCount=5 出发，在试验预算内自动找到 DynOffset≈3–7、CoinCount=16 且与人工 Golden 一一对应的参数。
- [T12-2] 制造硬币粘连、拆分、位移和假阳性，使数目不变但空间指标失败；compare_runs 必须拒绝“数量正确即通过”。
- [T12-3] 重复相同输入/参数得到可复现结果；超时、失败、取消后不丢历史记录；每次有对应真实运行证据。
- [T12-4] 同时验证输出图原图哈希不变，不把预览转换当成算法数据。
- **G12**：一次自动参数迭代完整展示从 5→16 的改进，并提供位置质量和可复现记录。

### M13 — P1/P2：减少知识查询、正确区分算子和 procedure

交付：
1. 限额批量算子签名/精简签名模式（建议单次最多 10 个名称），不删除既有 get_operator。
2. get_operator 对 unavailable 给出明确下一步，但没有官方证据不把外部 procedure 当成官方算子；提供相近项检索指引。
3. read_example 返回显示代码与原始 XML 之间的格式区别，明确 physical_line/flattened_line。
4. Agent 用法约束：只查关键算子，先落地可运行初稿，不默认搜索一整台计算机或一次性读取所有文档。

验收：
- [T13-1] 批量查询包含 8 个有效 + 2 个不存在算子，各条真实签名与旧接口一致；顺序、截断、错误字段正确。
- [T13-2] 对 disp_message、dev_update_off 等未收录名称，返回可信的 unavailable/可能是 procedure 提示，严禁虚构官方签名。
- [T13-3] read_example 提供 XML 原始来源和代码片段边界；可读版不是可直接加载的完整 .hdev。
- [T13-4] 对同样 10 算子的查询，比较旧版与精简模式的调用次数/输出字符，必须看到可复现的减少；七工具回归保持全绿。
- [T13-5] 固定硬币任务与同一客户端权限/模型，记录 Agent 工具序列；不得反复进行无关环境探测，必须在设定的阶段性预算内先生成可加载脚本。
- **G13**：减少冗余检索而不降低签名正确性和来源可追溯性。

### M14 — Claude Code / Codex 真实 Agent 全流程与发行验收

交付：
1. 使用同一枚硬币测试图、同型号 Agent 和一致任务约束，分别记录基线与新版本的工具调用、费用估算、失败次数、代码修复次数、最终结果。
2. 从新的 Claude Code 会话完成 MCP 查官方算子→生成真正 .hdev→运行→读变量/Region/XLD→Viewport 聚焦与放大 Review→调参→生成中文报告。
3. 另用异常代码、空图、损坏图片、大量 Region、运行超时做失败恢复。
4. 适配 Python 运行时的可选安装/手动启用，单独核验 HALCON 版权与绑定许可；保留当前 v0.1.0 知识 MCP 的安装包和工作流程兼容。

验收：
- [T14-1] 不进行人工代码修复的新会话能生成可运行 .hdev，真实检测得到 16 个硬币、16 个空间对应中心；并自主操作 Viewport 对指定硬币局部放大、平移及查看结果图。
- [T14-2] 记录工具调用及上下文消耗；以第一轮的 57 次调用、32 次 get_operator、max_turns 失败作为历史基线，比较同模型新会话。未控制模型/环境变量时只能称为探索性对比。
- [T14-3] 新旧 MCP 协议兼容、禁用执行模式、进程崩溃恢复、许可证错误、超时与限额正确。
- [T14-4] 目标机必须有合法 HALCON 24.11 和匹配 Python 绑定；没有本机授权的 MVTec 组件不得随 Setup 分发。真实未跑的安装项标 UNVERIFIED。
- **G14**：知识查询→代码→执行→观察→参数优化→证据报告闭环，独立测试 PASS 才称“Agent 自主完成”。

## 2. 复盘改进点与新增需求：一项一验收

| 复盘 / 用户要求 | 开发阶段 | 测试证据 |
|---|---|---|
| P0：原生 .hdev XML / 标准生成模板 | M7 | T7-1～T7-3 |
| P0：运行而不是目测，不假报执行成功 | M8/M9/M14 | T8-2、T9-1/T9-3、T14-1 |
| P1：32 次 get_operator 重复查询 / 上下文浪费 | M13/M14 | T13-1/T13-4、T14-2 |
| P1：根据真实反馈迭代参数，避免 16 枚数量陷阱 | M9/M12 | T9-3、T12-1～T12-4 |
| P2：官方算子与外部 Procedure 混淆 | M13 | T13-2 |
| P2：read_example 展示代码不是完整 XML 文件 | M7/M13 | T7-3、T13-3 |
| P2：停止不必要的环境探索，先交付首稿 | M7/M13/M14 | T7-2、T13-5、T14-2 |
| 新要求：通用 Python 对象查询和属性统计 | M10 | T10-1～T10-5 |
| 新要求：Region × Image 灰度/通道特征（均值、标准差、方差、极值等） | M10.1 | T10-6～T10-10 |
| 新要求：Image、Region、XLD 原始信息保真 | M10/M11 | T10-5、T11-V1/V4/V6 |
| 新要求：HDevelop 图形窗口式缩放、平移、聚焦 | M11 | T11-V2/V3/V5/V8 |
| 新要求：原分辨率 ROI、无损 PNG 与显示映射 | M11 | T11-V1/V3/V6/V7 |
| 新目标：结构化工具完成端到端算法开发 | M14 | T14-1～T14-4 |

## 3. 基准数据和验收规则

- **真实样图**：`halcon test/test img.png`；正确 16 枚。`detect_coins.hdev` 为人工修正且已通过 HALCON 实测的回归基线，初稿 DynOffset=12 / 5 枚为失败参数基线。
- **Golden**：M12 正式图形精度验证前须独立审核 16 枚硬币的真实中心、轮廓；不可直接把现有算法预测复制为 Ground Truth。缺 Golden 可进行探索性调参，但不得将“精度验收”列为 PASS。
- **更多数据**：合成 8-bit、uint2/16-bit、real、多通道、非完整 Domain、Region 并连/分裂、XLD 亚像素、超大图、边缘 ROI 和空结果。
- **每阶段必备**：源码+单测+失败路径+真实 HALCON 测试日志+中文报告+独立 Agent 验收。HALCON 不可用即标 SKIP/UNVERIFIED，不得当 PASS。
- **对象/图片真实性**：原始对象哈希或原始逐点数值、ROI 映射、类型/域语义、渲染样图的可重复性都需要证据。仅凭生成 PNG 的文件大小或肉眼观察不能证明无损。
- **旧 MCP 保持**：现有七个知识工具输入输出、MCP stdout、离线检索和安装器行为回归不得退化。运行权限显式启用，Worker 非强沙箱；禁止无授权写系统或 HALCON 安装目录。
- **Git 和路径**：测试图、会话日志、缓存、临时 PNG/JSON 不默认入 Git，保留既有 MVTec 版权边界；项目根目录及测试缓存使用约定目录。
- **版本推进**：M7→M8→M9→M10→M11→M12→M13→M14；第一可见成果 M7–M9 的变量回读，第二可见成果 M10–M11 的 Viewport，第三成果 M12 的调参闭环，最终 M14 Agent 自主开发。
- **规范调整**：正式编码前先在 `docs/decisions.md` 与 `AGENTS.md` 增加可选 Runtime 决策，为新增 Tool 建立独立契约 `docs/runtime-mcp-interface.md`；旧 v0.1.0 知识 MCP 保持只读。本次仅写规划、不修改原架构冻结约束。
- **不在本轮**：完整 GUI、任意 HDevelop 逐行断点监控、强 Windows 多账户隔离测试。若未来需要，另行技术评审。

## 4. 通过标准（避免误判）

- **MVP-1（M7–M9）**：标准 .hdev 成功执行，Runner 返回 CoinCount/Area/Row/Column 以及真实错误。
- **MVP-2（M10–M11）**：Agent 用通用工具查询 Region/变量，并用 Viewport 连续放大、平移、聚焦和查看原分辨率 ROI，原始对象不变。
- **MVP-3（M12）**：真实参数调优从 5 枚改进至经独立 Golden 空间对应确认的 16 枚，所有实验可复现。
- **完整版本（M13–M14）**：知识查询高效、Claude Code/Codex 单会话能够生成→执行→Review→调参→验证→报告，无人工补代码。

> 重点区分：**运行成功 ≠ 检测正确**；**CoinCount=16 ≠ 轮廓正确**；**MCP 输出无损图像 ≠ 视觉模型一定观察到每一个原始像素**。
