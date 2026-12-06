# 编码骨架与首轮证据自检

适用 default v4 / HALCON 24.11。编码前按任务选取骨架，替换路径、输入与验收契约；首轮审查前核对末尾 5 条清单。规则结论以主规范及继承的 engineering 基线为准；阶段与阶段注释之间留一个空行。

## R01 / R05 红线

- 角度变量名须含 `Angle` / `Phi` 后接单位；正例 `OrientationAngleDeg`，反例 `OrientationDeg`。
- 使用几何量前先查 `get_operator(detail="full")`，记录官方参数单位、HALCON 版本及来源。
- `get_data_code_2d_results` 的 `orientation` 单位为度，变量使用 `OrientationAngleDeg`。
- 换算前写明来源单位、目标单位及依据；仅在来源为弧度时使用 `deg(AngleRad)` 转为度。
- 已为度的 orientation 保留其度值，验收同时核对变量单位与实际阈值。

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

验证正常退出、第二次创建失败、逐图失败后继续下一图及清理失败；核对各资源释放次数、`Diagnostic`、原异常首元素和成功计数。调用层持久化诊断；Procedure 的 iconic/control 输出按 R07.1 在首次易失败语句前初始化。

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

复测空 Tuple、非空但零匹配、有效匹配及空对象。布尔 flags 的匹配计数优先使用 `sum(Flags)`；空 Region 的几何计算另按面积契约守卫。

## 4. 验收断言与负例（R10 / E02）

`DetectedRegions` 来自本次真实处理结果，`ExpectedCount` 来自已确认的输入契约或独立审核标签；以下只验收本次单值结果。每个验收变量均在独立探针或另跑输入中验证至少一个相关反例，合成反例仅留在探针中，生产脚本保持真实输入到输出的数据路径。

```hdevelop
* @halcon:acceptance CountAccepted
count_obj (DetectedRegions, ObservedCount)
CountAccepted := ObservedCount == ExpectedCount
if (CountAccepted != 1)
    throw ([30001, 'observed count violates the input contract'])
endif
```

反例在独立探针/另跑输入中验证，勿把合成反例写进生产脚本。记录失败输入、期望拒绝、实际验收值和拒绝分支；精度、几何及输出契约的每个验收变量分别覆盖对应失败场景。独立审核 Golden 与空间匹配按任务要求取证。

## 首轮证据自检（5 条）

在既有审查记录中逐条附证据路径与结论；缺项按既有 UNVERIFIED 规则处理。

1. **标准与代码 SHA**：profile/version、主规范、继承与拆分文件的 `files` SHA 全部核对；最终代码清单及每个保存版本 SHA 与被审版本一致。
2. **body 三层 coverage**：保存 `validate_hdevelop(validation_level="body", expected_sha256=...)` 原回执，核对 `target_load`、`dependencies`、`body_parse` 三层及目标/可达 Procedure；`execution` 与 `algorithm_accuracy` 按实际证据分别记录。
3. **style scan 覆盖**：保存命令、退出码和完整 JSON；`enforced_files[]` 覆盖交付清单，`skipped_exempt[]` 有豁免依据，`skipped[]` 缺口及 hard/advisory 逐项处置。
4. **运行与断言正反例**：最终 `run_hdevelop` 的 exit/status、`script_sha256`、`outputs` 实际值完整，含异常/空输入的实测回执；每个验收变量列出正例及相关反例，证据显示反例确实被拒绝；负例优先使用生产脚本配合隔离输入/常量覆盖，保留被引用的负例源码以免删除后断链；库使用精确 import 的 driver。
5. **计时边界与分母**：每项数字写明定义、分母、输入集合及 SHA、配置/阈值差异、预热与 IO、开始/结束点；非计时或无分母项注明适用性理由。
