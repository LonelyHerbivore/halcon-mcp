# 通用工程底线

> profile: engineering | version: 1 | builtin | HALCON version resolved per project

本层与用户风格 profile 解耦，所有项目由 `style use` 默认继承。用户 profile 可增加约束；本层全部适用 hard 原子项共同参与门禁。`scope: universal` 与 `severity: hard` 为两个独立字段。未适用项记 PASS 并说明适用性；缺证项记 UNVERIFIED。

## E01 资源创建与释放配对

`scope: universal` / `severity: hard`

- 适用对象：文件、模型、测量句柄、窗口及其他需要显式释放的资源。
- 满足条件：每个成功创建的资源在正常、异常、提前返回路径释放一次；转交所有权时记录接收方、存活区间和释放责任，并验证接收路径。
- 反例：打开文件后异常返回而遗漏关闭；模型重复释放；测量句柄只有正常分支清理。
- 所需证据：创建/释放的 `file:Procedure:body_line` 配对表，所有权契约，正常及异常退出验证，扫描告警处置。
- PASS·FAIL·UNVERIFIED：全部资源路径闭环为 PASS；证实泄漏或重复释放为 FAIL；所有权或异常路径未验证为 UNVERIFIED。

纯 Python `style scan` 对 `read_ocr_class_*`、`create_*`、`open_file`、`open_window`、`gen_measure_*` 采用同 Procedure 词法配对，仅输出 advisory。跨过程释放、别名及分支寿命由 reviewer 根据上述 hard 验收卡判定。

## E02 验收断言具备判别力

`scope: universal` / `severity: hard`

- 适用对象：宣告交付通过的断言、验收布尔变量和计数/几何/图像契约检查。
- 满足条件：每个断言关联至少一个具体相关失败场景，并经正例接受、反例拒绝验证；精度判断使用独立审核标签与空间匹配。
- 反例：非负计数后只检查 `NgCount >= 0`；刚定义 `TotalCount := OkCount + NgCount` 即只复核该等式；以恒真数字比较代替输出检查。
- 所需证据：断言位置、失败场景、正反例实际输出、标签来源和审核状态；计数自洽率与 Golden 精度分开报告。
- PASS·FAIL·UNVERIFIED：所有断言有相关反例且实际拒绝为 PASS；恒真或仅自洽计数承担验收为 FAIL；缺少反例或精度独立依据为 UNVERIFIED。

扫描对显式 `assert (...)` 引用及本 Procedure 注释 `* @halcon:acceptance Check` 声明的验收变量，自动 FAIL 已证明非负的计数比较、恒真整数比较和紧邻定义的计数加法恒等式。覆盖赋值比较式及 `if/elseif` 恒真条件给验收标志赋值，分支条件支持常量赋值与 `count_obj/tuple_length` 的非负证据。仅名称包含 check/assert/valid/pass/success 的候选为 advisory；普通分支由人工核对。扫描 PASS 仍需人工覆盖其余实际断言及反例实验。

## E03 证据可复算

`scope: universal` / `severity: hard`

- 适用对象：验收结论、每个数值指标、标准和代码快照、每轮原始审查记录。
- 满足条件：保存标准版本/hash、完整代码 SHA、输入集合及 SHA、算法/阈值配置、指标定义及分母、标签来源与审核状态、命令/工具参数和原始输出；计时写明开始/结束边界及预热/IO；review_session 的累计历史可追踪。
- 反例：只写“准确率 100%”而没有分母、标签或匹配阈值；审查后覆盖历史 FAIL；代码改变仍引用旧报告。
- 所需证据：`evidence/review_round_<n>.md`、输入与代码清单、原始运行输出、指标计算与配置差异、review_session 账本。
- PASS·FAIL·UNVERIFIED：第三方据记录可复算并对应最终 SHA 为 PASS；证据与结论矛盾或历史被覆盖为 FAIL；必需输入/参数/记录缺失为 UNVERIFIED。

每项数字记录定义、分母（无分母写明原因）、输入集合、标签来源与审核状态、阈值配置差异和计时边界（非计时项写不适用）。规则自洽接受率与独立 Golden 精度分别命名；缺少独立审核 Golden 时 accuracy_status 为 UNVERIFIED。
