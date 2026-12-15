# 编码骨架与首轮证据自检

适用 default v6 / HALCON 24.11。编码前按任务选取骨架，替换路径、输入与验收契约。首轮审查前核对末尾 5 条清单。复制本模板的个人项目按其已确认的参数执行。

## 分阶段示例与排版自检（R02）

输入为已有区域 `Region`。按面积筛选后返回数量和中心，空结果保留空坐标。

```hdevelop
* 先排除小区域，避免噪声影响计数
MinArea := 100
connection (Region, ConnectedRegions)
select_shape (ConnectedRegions, SelectedRegions, 'area', 'and', MinArea, 99999)

* 没有合格区域时返回空坐标，避免沿用上一帧结果
Row := []
Column := []
count_obj (SelectedRegions, Number)
if (Number > 0)
    area_center (SelectedRegions, Area, Row, Column)
endif
```

- [ ] 阶段之间有空行，阶段前的注释以 `* ` 开头，并解释处理目的。
- [ ] 非空行每层 4 空格，无 Tab，分支、结束行与对应起始行对齐。
- [ ] 语句首调用或控制关键字与左括号之间一个空格，逗号前无空格、后接元素时一个空格，`:=` 两侧各一个空格。
- [ ] 对照 schema 3 的 `r02.rules` 与各过程 `typography` 核对来源和计数。连续 10 行语句或累计至少 10 行语句且零正文注释时复核提示，不能仅凭行数判定阶段及注释质量。

## R01 / R05 红线

- 角度变量名须含 `Angle` / `Phi` 后接单位；正例 `OrientationAngleDeg`，反例 `OrientationDeg`。
- 使用几何量前先查 `get_operator(detail="full")`，记录官方参数单位、HALCON 版本及来源。
- `get_data_code_2d_results` 的 `orientation` 单位为度，变量使用 `OrientationAngleDeg`。
- 换算前写明来源单位、目标单位及依据；仅在来源为弧度时使用 `deg(AngleRad)` 转为度。
- 已为度的 orientation 保留其度值，验收同时核对变量单位与实际阈值。

## HALCON 语义陷阱

### hard 必查（每轮按适用性取证）

- **字符串与元组**：`|Tuple|` 统计元素数；`Text := ''` 时 `|Text|` 为 1，`strlen(Text)` 为 0。空元组 `[]` 用元素数判空，字符串用 `strlen` 判空；字符串元组先核对元素数，再逐项核对字符长度，承担验收的字符串判空分支实测空串反例。
- **几何点序、绕向与彩色叠加**：必须用实际输出核对，记录 Row/Col、角点来源与排序方式、闭合重复点处理和 `run_id`，核对导出数据与覆盖图一致。图像坐标 Row 向下；以 `x=Col, y=Row` 计算闭合有向面积 `A = 0.5 * sum(Col[i]*Row[i+1] - Col[i+1]*Row[i])`，`A>0` 对应图像上的顺时针，`A<0` 对应逆时针；`A=0` 按退化契约处理。彩色叠加核对实际保存图像的通道数、目标区域像素的各通道值与契约颜色，保留输出 SHA 和可复核的覆盖图。
- **报告结论**：从当前保存 SHA 对应的 reviewer 逐项状态机械生成汇总，FAIL 优先于 UNVERIFIED，全部适用 hard 项通过才汇总 PASS；保留原始 reviewer 记录及适用性理由。存在 FAIL / UNVERIFIED 时，报告保留对应状态与阻塞项，禁止写“全 PASS”或“无 hard 阻塞”。

0° / 90° 合成矩形最小例：中心 `(Row,Col)=(100,100)`，半边长 `(40,20)`，角度转为弧度；读取实际点序后按闭合的五个点计算有向面积。

```hdevelop
gen_rectangle2_contour_xld (Rectangle0, 100, 100, 0, 40, 20)
gen_rectangle2_contour_xld (Rectangle90, 100, 100, rad(90), 40, 20)
get_contour_xld (Rectangle0, Rows0, Cols0)
get_contour_xld (Rectangle90, Rows90, Cols90)
SignedArea0 := 0.5 * sum(Cols0[0:3] * Rows0[1:4] - Cols0[1:4] * Rows0[0:3])
SignedArea90 := 0.5 * sum(Cols90[0:3] * Rows90[1:4] - Cols90[1:4] * Rows90[0:3])
```

记录两组实际坐标、面积符号和覆盖图；四角均应围绕中心、面积绝对值为 3200。`gen_rectangle2` / `gen_rectangle2_contour_xld` 在此仅为合成示例；业务点序与绕向按实际处理链输出取证，外接矩形角点与原生 XLD 四角分别标注来源。

### advisory（相关处理链按需核对）

- **比较与归约**：整元组 `>=` 按字典序比较，返回单个布尔值；逐元素比较使用 `[>=]`，再按契约归约。例如 `[2,0] >= [1,1]` 为 1，`[2,0] [>=] [1,1]` 为 `[1,0]`；可用后一个元素违规的输入检查归约语义。
- **默认域与裁剪**：`reset_obj_db` 的默认宽高影响全局图像范围，`clip_region` 开启时 Region 按该范围裁剪，面积、质心及边界坐标随之改变。纯 Region 探针记录初始范围与 `clip_region` 配置，按需核对越界输入；修改系统设置后恢复原值，并保留实测前后几何量。

## 1. 资源与异常生命周期（R07.2 / R07.3 / R08 / E01）

句柄先置 0，创建和使用均放入 try；创建成功后设置所有权标志，释放前清零以避免重复释放。每个资源独立 try/catch 清理，诊断保存在 `Diagnostic` 输出，原异常保持 `throw (Exception)` 原样传播。

单资源最小骨架：正常主路径约 10 行，独立异常清理展开如下。

```hdevelop
FileHandle := 0
FileOpened := 0
Diagnostic := []
try
    open_file ('result.txt', 'output', FileHandle)
    FileOpened := 1
    fwrite_string (FileHandle, 'ok')
    FileOpened := 0
    close_file (FileHandle)
catch (Exception)
    Diagnostic := Exception
    if (FileOpened)
        FileOpened := 0
        try
            close_file (FileHandle)
        catch (CleanupException)
            Diagnostic := [Diagnostic, 'close result', CleanupException]
        endtry
    endif
    throw (Exception)
endtry
```

多资源/逐图版：`ImageFiles` 由调用者提供；外层保护批次资源，内层逐图记录异常并继续。将读取、结果写入替换为实际处理链，全部成功后设置 `Status := OK`；调用层确认 `Status == OK` 后累计成功。批次 `Exception` 与清理诊断分开保存，两个资源各自清理后才原样重抛。

```hdevelop
ResultFileHandle := 0
AuditFileHandle := 0
ResultFileOpened := 0
AuditFileOpened := 0
Diagnostic := []
Exception := []
SuccessCount := 0
OK := 'OK'
try
    open_file ('result.txt', 'output', ResultFileHandle)
    ResultFileOpened := 1
    open_file ('audit.txt', 'output', AuditFileHandle)
    AuditFileOpened := 1
    for ImageIndex := 0 to |ImageFiles| - 1 by 1
        Status := 'FAIL'
        try
            read_image (Image, ImageFiles[ImageIndex])
            count_channels (Image, ChannelCount)
            fwrite_string (ResultFileHandle, ChannelCount)
            fwrite_string (AuditFileHandle, ImageFiles[ImageIndex])
            Status := OK
        catch (ImageException)
            Diagnostic := [Diagnostic, ImageFiles[ImageIndex], ImageException]
        endtry
        if (Status == OK)
            SuccessCount := SuccessCount + 1
        endif
    endfor
catch (Exception)
    Diagnostic := [Diagnostic, 'batch', Exception]
endtry
if (AuditFileOpened)
    AuditFileOpened := 0
    try
        close_file (AuditFileHandle)
    catch (CleanupException)
        Diagnostic := [Diagnostic, 'close audit', CleanupException]
        if (|Exception| == 0)
            Exception := CleanupException
        endif
    endtry
endif
if (ResultFileOpened)
    ResultFileOpened := 0
    try
        close_file (ResultFileHandle)
    catch (CleanupException)
        Diagnostic := [Diagnostic, 'close result', CleanupException]
        if (|Exception| == 0)
            Exception := CleanupException
        endif
    endtry
endif
if (|Exception| > 0)
    throw (Exception)
endif
```

验证正常退出、第二次创建失败、逐图失败后继续下一图及清理失败；批次级异常退出后记录各资源的所有权 flags 与释放次数，核对 `Diagnostic`、原异常首元素和成功计数。调用层持久化诊断；Procedure 的 iconic/control 输出按 R07.1 在首次易失败语句前初始化。

## 2. 循环批量化（R06）

对相同输入共享上游处理，使用原生切片、标量广播与多索引替换；核对长度、元素顺序及空输入契约。

```hdevelop
Values := [10, 20, 30, 40]
PrefixValues := Values[0:2]
ShiftedValues := Values + 2
tuple_replace (ShiftedValues, [1, 3], 0, ReplacedValues)
Flags := [1, 0, 1, 0]
MatchCount := sum(Flags)
```

预期 `PrefixValues=[10,20,30]`、`ReplacedValues=[12,0,32,0]`、`MatchCount=2`。空 Flags 先按契约返回 0；切片与替换前按下一骨架守卫。编译期小固定集合的适用级别见 R06。

## 3. 边界守卫（R09）

`tuple_find` 无匹配返回 `[-1]`，其长度仍为 1；用 `Indices != -1` 判断命中后再索引或计数。输入 Tuple 先判空；布尔 flags 计数直接用 `sum(Flags)`。

```hdevelop
Values := []
TargetValue := 2
SelectedValues := []
MatchCount := 0
if (|Values| > 0)
    FirstValue := Values[0]
    tuple_find (Values, TargetValue, Indices)
    if (Indices != -1)
        SelectedValues := subset(Values, Indices)
        MatchCount := |Indices|
    endif
endif
gen_empty_obj (Regions)
count_obj (Regions, RegionCount)
if (RegionCount > 0)
    area_center (Regions, Areas, Rows, Cols)
endif
```

复测空 Tuple、非空但零匹配、有效匹配及空对象；文件输入另实测空 `InputDir` 与目录零匹配边界，记录实际结果和约定的退出/拒绝分支。布尔 flags 的匹配计数优先使用 `sum(Flags)`；空 Region 的几何计算另按面积契约守卫。

## 4. 验收断言与负例（R10 / E02）

`DetectedRegions` 来自本次真实处理结果，`ExpectedCount` 来自已确认的输入契约或独立审核标签；以下只验收本次单值结果。每个承担验收的变量/分支均在独立探针或另跑输入中验证一正例和一相关反例，合成反例仅留在探针中，生产脚本保持真实输入到输出的数据路径。

```hdevelop
* @halcon:acceptance CountAccepted
count_obj (DetectedRegions, ObservedCount)
CountAccepted := ObservedCount == ExpectedCount
if (CountAccepted != 1)
    throw ([30001, 'observed count violates the input contract'])
endif
```

正例确认验收通过，相关反例实际执行被审变量/分支并进入拒绝分支。记录输入及 SHA、被执行代码 SHA、预期结果、实际验收值、拒绝分支和 `run_id`；精度、几何及输出契约分别覆盖对应失败场景。描述性指标（如仅用于展示的 `ReadRate`）不要求反例，复合验收表达式也不要求每个子谓词单独造探针。结构检查记录其覆盖层级，反例拒绝另附运行证据；缺少实测时记 UNVERIFIED。独立审核 Golden 与空间匹配按任务要求取证。

## 首轮证据自检（5 条）

在既有审查记录中逐条附证据路径与结论；缺项按既有 UNVERIFIED 规则处理。

1. **标准与代码 SHA**：profile/version、主规范、继承与拆分文件的 `files` SHA 全部核对；最终代码清单及每个保存版本 SHA 与被审版本一致。
2. **body 三层 coverage**：保存 `validate_hdevelop(validation_level="body", expected_sha256=...)` 原回执，核对 `target_load`、`dependencies`、`body_parse` 三层及目标/可达 Procedure；`execution` 与 `algorithm_accuracy` 按实际证据分别记录。
3. **style scan 覆盖与逐轮快照**：保存命令、退出码和完整 JSON；`enforced_files[]` 覆盖交付清单，`skipped_exempt[]` 有豁免依据，`skipped[]` 缺口及 hard/advisory 逐项处置。每轮将该轮代码快照、validate/scan/run 原回执、CSV、覆盖图、review 记录和 SHA manifest 保留在 `evidence/review_round_<n>/`；审查前先保存该轮首次证据，审查完成后补入原始 review 记录及完整 manifest，记录文件 SHA、代码 SHA、对应 `run_id` 和原路径。首轮原始快照持续保留，后续轮次使用新目录，禁止跨轮覆盖；无 CSV/覆盖图契约时注明适用性理由。
4. **运行与断言正反例**：最终 `run_hdevelop` 的 exit/status、`script_sha256`、`outputs` 实际值完整，含批次级异常退出后各资源 flags/释放次数、空 `InputDir` 和零匹配边界的实测回执；每个承担验收的变量/分支列出一正例和一相关反例，记录 `run_id`、实际验收值与拒绝分支，确认正例通过、反例被拒绝。描述性指标（如 `ReadRate`）不要求反例，复合验收表达式不要求每个子谓词单独造探针；结构检查记录其覆盖层级，反例实测另附运行回执。负例优先使用生产脚本配合隔离输入/常量覆盖，保留被引用的负例源码以免删除后断链；库使用精确 import 的 driver。
5. **计时边界与分母**：每项数字写明定义、分母、输入集合及 SHA、配置/阈值差异、预热与 IO、开始/结束点；非计时或无分母项注明适用性理由。
