# Issue #55：中文场景检索与指南相关度

状态：Developer 自测与独立 Review/Test PASS；main 集成复验见最终交接。

## 基线与实现范围

父规格 #53，前置 #54 已关闭，本地 main 为06adb42。用户于本轮明确取消阶段切换，授权当前主会话继续 #55/#56；后台接力已停止。产品改动集中在 `knowledge/query.py`，沿用七工具、schema2、只读索引与Knowledge/Runtime分离。

对连续中文及混合查询按最长登记短语消费文本，未登记部分保留独立ASCII词元。映射去重，最终MATCH最多32词；通用“图像/区域”等仅在单独查询时保留，专业场景已命中时减少噪声。混合/中文指南查询按完整原始ASCII词组、可信映射首义、其他同义扩展分层，再沿用bm25和guide_id稳定排序。纯英文沿用原排序；精确topic由既有get_guide_links优先处理。

新映射依据固定HALCON24.11.1.0官方主题元数据（help/index_manuals_en.xml导入的guides表）：

| 场景 | 官方主题与位置 |
| --- | --- |
| 图像拉直 | RectificationMethod#1，3D Vision p79；RectifyImage#0 p80 |
| 透视矫正 | TwoDProjectiveTransformation#0，Matching p32；ComputeTwoDProjectiveMatrixFromRansacPointMatching#0 p213 |
| 圆形/Mark点定位 | MeasureTwoDRadiusOfCircle#0，2D Measuring p52；TwoDMetrology#1 p21；圆形几何路线作为候选，具体Mark外形仍需图像核验 |
| 配准/拼接 | calibrated/uncalibrated mosaicking主题及2D transformation，按对应图像和约束进一步选择 |
| 缺陷检测/分析 | SurfaceInspection#0 p17、TextureInspection#1 p18；属于通用检测候选入口，业务缺陷仍需样本与真值 |

## 预标注评测

全部路径相对 `D:/Halcon MCP/tmp/vision-solution-discovery/`。产品修改前建立 `baseline/relevance-labels.json`，SHA256 `028ab436bdc8b4a0ffac1cb8e2380fdba03259642d24e1f804ffac5d0635cc7b`。36条查询包括32正例、4未知词负例，含英文、连续长句、混合词。开发者依据官方主题ID族预标注，标签粒度为相关章节族，体现召回能力；其人工判断独立性与泛化限制须保留。旧版B在修改前执行 `issue55-evaluate.py B`，新版执行同一脚本C。

| 指标 | B旧检索 | C新检索 |
| --- | ---: | ---: |
| 正例Top5相关主题命中 | 8/32 | 32/32 |
| 未知词正确空结果 | 4/4 | 4/4 |
| 返回条目 | 26 | 136 |
| 按预标注ID族判定的不相关条目 | 3 | 18 |
| 同path/page重复条目 | 1 | 6 |
| 总响应UTF-8字节 | 22671 | 66364 |
| 单轮进程内查询总毫秒 | 17.44 | 30.58 |

原始逐查询结果为 `baseline/relevance-B.json` / `relevance-C.json`；首次查询含SQLite连接冷启动，耗时仅本机单轮观察。更高召回同时增加响应量；80%并非预设通过保证。重复项保留guide_id与page，多主题/多页用于定位，本轮保留来源行，避免丢失主题。索引元数据未涵盖PDF全文，正文未索引内容无法通过映射补齐。

## 验证与证据

- 已有合成资源树 `test_knowledge_index.py` 与真实stdio `test_mcp_stdio_server.py`：35 passed，日志 `issue55-tests.log`。
- 新增临时验收覆盖最长短语、独立ASCII、去重和上限、真实圆形中文检索→可读官方PDF页、页码/来源/版本、稳定分页、精确topic多页、未知词、all顺序与算子检索。验收后删除临时测试文件。
- `capture_contract.py C` 记录真实stdio七工具和32原查询，输出 `baseline/contract-C.json`，供冻结C与后续兼容核对；七工具input_schema一致，13条纯英文原查询的完整响应逐项一致。
- `Mark 点`及多个空白形式归一后复用已登记短语，保持场景可发现；补充完整自测40 passed，日志 `issue55-tests-final2.log`。
- `ruff check query.py` 与 `git diff --check` 通过。

独立 Reviewer/Tester 已用新增边缘测试复现两项问题：landmark/watermark/bookmark/_mark等英文词内的mark被误消费；泛词image在混合查询中压过圆形定位映射。Developer加入ASCII词首边界，并在存在可信映射时将泛词保留在召回层、专业词用于最高排序层。整改后独立边缘用例及全部受影响测试共50 passed，日志 `issue55-remediation.log`；原36条评测命中与字节数保持一致，最终单轮查询总耗时32.01ms。原Reviewer对a6591b8最终完整差异复审，review_passed=true、tests_passed=true；独立51 passed（35既有、5 Developer、11 Reviewer），300组英文×类别×分页对比一致，36评测响应可复现，有效词预算与索引SHA核验通过。最终真实stdio记录保存在 `baseline/reviewer-contract-C-fixed.json`，回执 `issue55-review.json`；原始阻塞与整改证据均保留。验收后临时测试源删除，main集成复验另见阶段交接。
