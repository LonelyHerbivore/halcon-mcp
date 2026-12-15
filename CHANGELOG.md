# 更新日志

本项目更新记录使用中文。版本遵循语义化版本号；以下测试状态均以仓库内验收报告为依据。

## [未发布]

## [0.7.0] — 2026-12-16

### 编辑指引与兼容性（#108）
- 共享指令、Runtime 说明、`edit_hdevelop_code` 和生成指南统一展示分阶段代码与同一原始快照上的混排插入和替换。普通编辑与新建先读项目现有规范，按已确认的规则排版。两项风格技能仍须手动触发。
- 先查完整预览，再用同一输入提交，锁定返回的新 SHA 回读逐行核对，随后验证正文并显式执行。紧凑提交可仅返回差异摘要。升级保留项目已有规范。
- 保持 7 个知识工具、15 个 Runtime 工具及其必填参数。结构化结果仍为 `result: string`，`capture_view` 继续使用图像内容块。三端实测覆盖与工具对照见[验收记录](scripts/acceptance_108.md)。

### 个人排版与示例（#107）
- 手动调用 `halcon-style-author` 时，按样本统计和源码回读逐项确认排版与注释。只写入已确认的 R02 参数，单列未确认及样本不足项，保留已安装模板的版本来源。应用后回读并核对项目扫描。
- 脱敏示例连同来源逐段批准，按实际获批数量保留 0–5 段。非零时索引 `examples.md` 并纳入哈希清单，零段时仅记录原因。同步手动开发技能对个人规则和示例的核对步骤。

### 项目排版与风格扫描（#106）
- `style scan` 的 `schema_version` 从 2 升至 3。原先包含空行的 `comments` 改为只计有正文的注释。需要旧口径总数请读取 `comment_lines`，另有 `blank_lines`、`statement_lines` 与按过程统计的 `typography`。保留 JSON、表格与紧凑选项，新增 `--format csv`。
- default v6 新增纳入 SHA-256 清单的 `r02.json`、分阶段示例与自检表。扫描按已校验项目及其显式继承项检查缩进、嵌套和间距。未声明或有冲突的项、无法配对的层级与分段、注释密度建议只提示复核。旧项目保留原件，显式更新时使用 `style use --force` 并保留备份。
- 提炼时显式使用 `--samples` 获取原始频次与完整分母。R02 不作硬判，其他检查及覆盖状态仍生效。安装资产摘要包含新版规范、模板、参数与技能参考文档。

### 编辑兼容性（#105）
- 重复代码段的预览和提交摘要按原选区定位。插入或替换时，漏传新文本或传入 `new_lines=[]` 会返回 `invalid_edit` 并保留原文件。要写入一条空行，请用 `new_text=""` 或 `new_lines=[""]`。
- `edit_hdevelop_code` 的 `insert` 省略 `kind` 或显式指定 `kind="auto"` 时都能一次写入语句、注释和空行。此前会拒绝的混合插入、显式 `auto` 插入、显式 `auto` 混选替换和单行类型转换现在可以写入。`new_text` 末尾的单个换行只结束当前行，`new_lines` 的空字符串项表示空行。
- `replace` 省略 `kind` 仍继承同类选区的类型，混选返回带 `error.lines` 的 `invalid_edit`，注释漏写星号仍拒绝。显式 `statement` / `comment` 仍严格检查新文本。用纯语句覆盖混合选区时，`statement` 和 `auto` 都会删除未写回的注释和空行。提交前请核对 `diff`，提交后用新 SHA 回读确认。

## [0.6.0] — 2026-12-15

### 变更
- 知识与 Runtime MCP 的 `result` 默认使用紧凑 JSON 字符串；普通 `json.loads` 仍可解析。
- `get_operator` 默认返回去重后的 `description`，披露正文总长度、截断与规范化状态；`description_normalize=false` 在一个兼容周期内恢复旧正文与 4000 字符截断。显式分页继续使用去重正文与既有 Unicode 偏移契约。
- `read_example` 默认返回紧凑 `text` 视图；`format="json"` 保留旧 `lines[]` 结构。
- 知识索引算子正文 revision 升至 `operator-description-3`。旧索引在 `index update` /安装建索引时不复用旧算子行，完整重抽后原子发布；`operator_migration.state` 显示 `refresh_required` 或 `current`。
- 版本更新至 `0.6.0`，知识工具和 Runtime 工具白名单及 `result: string` schema 保持不变；`halcon-style-develop` 仍仅用户显式调用。

### 验证
- 本版本 T5 的默认行为、旧索引刷新、工具白名单与版本一致性测试见 `tests/test_t5_defaults_migration.py`。
- 本地 HALCON 01_L1 原始会话回放与真实 Setup.exe 安装未执行；未验证项按本次验收报告披露。

## [0.4.0] — 2026-12-08

### 变更
- 支持具备官方 Python 绑定的 HALCON 版本（20.11 及以上），无上限；本机实测基线为 24.11.1.0。
- Runtime 统一核验 `version.txt`、目标解释器的 Python 绑定与 smoke test、native `file_version`；绑定/native 的 `major.minor.patch` 必须一致，build 差异告警放行。`mvtec-halcon` distribution 版本只用于 wheel 选择与诊断。
- 知识索引绑定本机文档版本；与 Runtime 版本不一致时默认告警并标记 `knowledge_compatibility=UNVERIFIED`，不影响只读查询，可通过 `HALCON_MCP_STRICT_KNOWLEDGE_VERSION=1` 启用严格模式。
- 移除固定版本白名单和开发机 HALCON DLL 路径；安装器按通用 `version.txt`、`bin` 与 `doc` 检测，最终 native 一致性由 Runtime bootstrap 校验。
- 移除源码生成器固定版本默认值，生成版本按 HALCON 配置/索引动态解析；离线且无法动态解析时要求显式 `--halcon-version`。
- default v5 内置风格资源保持原字节及 SHA-256 不变。

## [0.3.4] — 2026-12-07

### 变更
- 内置 `default` 编码规范升级至 v5：强化字符串/元组、几何绕向、彩色叠加与报告汇总的语义陷阱检查，补充验收正反例、空输入和逐轮证据快照要求。
- 包版本、依赖锁文件、安装器版本与中英文安装说明统一为 `0.3.4`。

### 修复
- 安装器同步内置 Skills/default profile 时同步维护资源归属账本与 SHA-256 校验记录，保留已有自定义内容及备份。

## [0.2.0] — 2026-11-29

### 新增
- **回执分层 `detail=compact|full`**（Issue #65 / #69 / #70 / #71）：五类 Runtime 工具
  默认紧凑回执，`full` 逐字段保持既有结构；磁盘 run 记录始终完整。实测
  `validate` < 4 KiB、`run` < 8 KiB、`read` 500 行降幅约 74%、`capture_view`
  -24%～-25%、`edit` 提交 -51%。
- **无头绘制告警**（#66）：`dev_display` / `dev_disp_text` 被忽略时，`run_hdevelop`
  返回 `warnings[].code="display_not_rendered"`，附调用计数与受支持的预览/写图路径。
- **`read_hdevelop_code` 紧凑行文本与整段读取**（#70）：默认
  `<body_line>:<l|c>|<text>`，约 500 行 Procedure 一次读完；`format="json"` 或
  `detail="full"` 恢复既有 `lines[]` 结构。
- **编辑诊断与 `kind=auto`**（#67）：`expected_text_mismatch` 返回 `actual_text`、
  ±3 行上下文与唯一最近匹配；类型冲突返回逐行 kind；`replace` 支持 `kind="auto"`；
  真实 `.hdev` 三类错误可只读首次失败回执完成一次往返修正。
- **轻量控制变量捕获**（#68 / #72）：默认 `capture_policy="lightweight"`，成功后将
  `outputs` 之外的标量与小元组写入 run 记录，事后经 `get_run_variables` 查询；
  预算超限列入 `skipped` 并附原因；捕获时间预算避免超大元组拖垮已完成的运行。

### 变更
- `capture_view` 与 `edit_hdevelop_code` 的 compact 回执去重；失败回执保持与 `full`
  相同的顶层结构。
- `outputs` 契约文档修正：默认空集合、默认不采集；`capture_control` 用于在 Worker
  内留存引用。

### 修复
- P2（#72）：默认轻量捕获在 2,000,000 项元组 + 64 别名、3 秒时限场景下不再超时或
  终止 Worker，显式 `outputs` 与执行结果保留。

### 验证
- 七票与 P2 均由独立 Tester 复核，结论 `review_passed`；独立终审专属套件 195 passed，
  P2 复验由独立审查员在隔离工作树完成。
- 真实 HALCON 24.11.1.0 覆盖无头告警、compact/full 对照、500 行读取、capture 像素与
  坐标、编辑三类一次往返、轻量变量查询与超大元组时间预算。
- `ruff`、`mypy`（61 文件）、回归与 `scripts/check.sh` 结果见本次发布构建记录。

### 未验证
- 安装器未数字签名；清洁机安装/升级/卸载与客户端实机接入仍未验证（沿用 0.1.1 限制）。
- 单次 HDevEngine getter 不可中断；捕获时间预算限制累计读取，极小运行时限仍建议
  `capture_policy="none"`。

## [0.1.1] — 2026-11-29

### 修复
- **非 D 盘授权工作区**：`convert_hdevelop_source` 不再硬编码 D 盘，改为按 `allowed_roots`
  校验授权路径；保留 `..` 父目录穿越、重解析点与 HALCON 安装目录防护。文档、MCP
  指令与使用指南同步移除 D 盘产品要求。
- **`.hdpl` 转换失败归因**：HALCON 24.11 对错误密码、多密码/部分保护与损坏密文
  均返回 `-1/4294967295` 且无产物，产品统一保守返回 `conversion_failed`，不再误报
  `wrong_password`、`unsupported_protection_layout` 或 `capability_unavailable`。
  能力探针严格核对 XML 完整内容、`halcon_version` 与 Base64 载荷；响应与错误不包含密码。
- **受保护 `.hdpl` 结构变更**：`convert_hdevelop_source` 新增 `added_procedures`、
  `renamed_procedures`、`interface_procedures` 显式授权参数，支持全库统一密码保护的
  `.hdpl` 新增 Procedure、改名与接口调整；未授权 Procedure 与文件元数据严格保持不变，
  原密码复保、独立重开验证与 Windows 文件事务原子提交保留。

### 验证
- 独立 Claude Tester/Reviewer 对提交 `8342158` 执行 110 项真实 HALCON 24.11.1.0
  回归与全部质量门禁，结论 `review_passed`。
- `ruff`、`mypy`（61 文件）、MCP SDK stdio 探针与 CLI 检查通过。

### 未验证
- E/F 盘物理落盘与跨盘 Windows 事务提交未执行（测试与临时文件限制在 D 盘）；
  其他 HALCON 24.11 补丁版本的 XML 根属性次序未实测。

## [Unreleased] — M12 返修 r2：证据与归因修正（2026-10-24）

依据独立验收 `docs/runtime-acceptance/M12-acceptance.md` 的阻塞项与非阻塞建议返修，
报告见 `docs/runtime-acceptance/M12-development-r2.md`。

### 修复
- **M11 回归证据脚本**：`scripts/e2e_m11_viewport.py` 的 T11-V8a 原断言
  `len(names) == 8`，M12 后 Runtime 为 11 工具 → 必然 FAIL。改为「M11 八工具仍在」
  的子集断言，不锁死总数；真实重跑 `PASS 38 / FAIL 0`。
- **`shifted` 归因重复计数**：位移配对不再同时计入 `false_positive` / `missed`；
  若被更具体的 `split`/`merged` 认领则以它们为准，并在
  `geometry.attribution_note` 写明。一处结构错误现在只贡献 1 个 `error_count`。
- **`build_golden` 的 `name` 死参数**已删除（工具函数与 MCP schema 同步）。
- **错误字段统一**：工具层 `error.code` 与实验层 `error.kind` 现在总是同值，
  调用方不必按调用深度切换字段名。
- **Golden 指纹**：`build_golden` 回执新增 `golden_sha256` / `golden_file`
  （原先只有 `image_sha256`，导致报告把输入图 sha 当成 Golden 的 sha 引用）；
  `M12-halcon-evidence.{json,txt}` 的 `golden_sha256` 订正为 `bd464a6d…`，
  旧值 `a4545039…` 标注为作废。
- `mark_verified=true` 但缺 `verified_by` 时回执带 `warning`（可追溯性提示）。

### 新增披露（只披露，不改变判定）
- `Verdict.count_delta`；`sweep.summary.count_mismatched_candidates`；
  `compare_runs.count_mismatches[]`。Golden 未审核时判定仍为 `exploration`，
  但「5 vs 16」这类数量差不再无迹可寻。

### 验证
- `pytest tests`：623 passed / 6 skipped（无绑定）、675 passed（带 HALCON 绑定）；
- `ruff`、`mypy`（40 源文件）、`scripts/check.sh` 全通过；
- M12 E2E：PASS 32 / FAIL 0 / SKIP 0 / UNVERIFIED 1；M9/M10/M11/知识 MCP 回归全绿。

### 仍未解决（阻塞）
- **Golden 人工独立审核 = UNVERIFIED**：本环境无可授权的独立人工审核者，未伪造
  任何审核人与签署；MVP-3 精度验收仍不可判 PASS，T12-1/G12 只算机制级。

## [Unreleased] — M12：真实指标驱动的自动参数迭代（2026-10-24）

按 `docs/agent-runtime-development-plan-v0.2.md` §M12 实现，开发与自测报告见
`docs/runtime-acceptance/M12-development.md`。

### 新增
- **Runtime MCP 三个工具**（总数为 11；知识 MCP 仍严格 7 工具）：
  - `sweep_parameters`：受限网格搜索，逐候选真实执行并采集版本/输入图 SHA-256/
    参数/数量/面积/中心/状态，`max_runs`/`max_seconds` 双预算，未跑候选标 `not_run`；
  - `compare_runs`：多个 run 的分割轮廓两两比较 + 与独立 Golden 的空间判定；
  - `build_golden`：用独立管线（median 背景 + 动态阈值）生成**候选**真值，
    默认 `mark_verified=false`。
- `RuntimeController.experiment()` 与 `worker` 的 `kind="experiment"` 作业
  （`shapes` / `overlay` / `golden`），复用 M10 的对象引用生命周期语义。
- CLI：`halcon-mcp runtime sweep|compare|golden`。

### 判定口径（核心变化）
- **数量不等于正确性**：每个预测与 Golden 做 IoU + 中心距离的一一匹配，差异分五类
  归因（merged / split / shifted / false_positive / missed）。一个误拆分加一个漏检
  即使仍是 16 个对象，也会被判 `geometry_failed` 并列进 `count_only_trap`。
- **无 Golden 或 Golden 未审核**：只返回探索结果，`selection.basis=exploration`，
  不声称某个参数最优，也不产生精度验收 PASS。

### 证据
- 每次候选：`run.json`（脚本/输入 SHA-256、参数、状态、耗时、failure）+
  `shapes.json`（RLE 游程几何）。
- 每轮：`sweep.json` / `sweep.csv`（23 固定列，utf-8-sig）/ `images/candidate_NN.png`，
  以及 `source_integrity`（运行前后哈希对照，T12-4）。

### 修复
- `worker._run_program_call`：`HDevProgram` 构造期失败时 `call` 未绑定，失败路径
  仍去读控制变量，导致 Worker 自己的 `UnboundLocalError` 冒充 HALCON 失败、
  候选失败历史丢原因（T12-3 防的正是这种形态）。

### 验证
- `pytest tests`：616 passed / 6 skipped（无绑定）、668 passed（带 HALCON 绑定）；
- `ruff`、`mypy`（40 源文件）、`bash scripts/check.sh` 全通过；
- `scripts/e2e_m12_experiment.py`（真实 HALCON）：**PASS 32 / FAIL 0 / SKIP 0 /
  UNVERIFIED 1**（UNVERIFIED 项即「Golden 是否已人工审核」）；
- 真实 HALCON 24.11.1.0：DynOffset=12（5 枚）→ 预算内命中 DynOffset=7（16 枚、
  与独立 Golden 16/16 对应），四类「数量仍 16」扰动全部被拒。
- Golden 的独立审核状态同为 **UNVERIFIED**，见报告 §7.1。

## [Unreleased] — M11 P1 小修：失败请求不再污染视图图层（2026-10-24）

`docs/runtime-acceptance/M11-acceptance-r2.md` §5.1（P1）指出：`display`/`both`
取图时若 `layers` 的 `regions`/`xld`/`indices` 缺对应引用，请求会被
`layer_required` 正确拒绝，但拒绝前已把本次图层写进 `ViewState`，导致此后的普通
capture 持续失败、只能显式 `enabled=false` 才恢复。验收报告本身**未被修改**（只读）。

### 修复
- `viewport_contract.py` 新增 `LAYER_REQUIRED_REFS` 与 `validate_layers()`，
  把「已启用但缺 `*_ref`」的判据抽成公共规则，渲染器与提交路径共用。
- `capture_view` / `update_view` 改为**先验证后提交**：本次 `layers` 先合并到局部
  变量并校验，通过后才写回 `ViewState`；失败返回 `ok=false`、
  `kind=layer_required`，并注明「本次 layers 未写入视图状态」。
- 失败路径统一**回滚**：渲染异常或结构化失败（ROI 越界、写盘失败等）同样恢复
  原有图层，失败请求无副作用。
- 新增回归测试 `test_p1_rejected_layers_do_not_poison_the_view`：九种非法组合被拒后
  普通 capture 仍成功，且合法的图层更新依旧持久化。

### 验证
`pytest tests` 584 passed / 5 skipped（无绑定）、622 passed（带 HALCON 绑定）；
`ruff`、`mypy`、`bash scripts/check.sh` 全部通过。证据见
`docs/runtime-acceptance/M11-p1-*.txt`。

## [Unreleased] — M11 修复回合：独立验收 §8 的四项必修（2026-10-24）

独立验收 `docs/runtime-acceptance/M11-acceptance.md` §8 列出四项「必须」缺陷，本轮全部修复；
验收报告本身**未被修改**（只读）。

### 修复
- **§5.1 2/4 通道 capture 直接失败**：`write_image(...,'png')` 实测只接受 1 或 3 通道
  （2ch/4ch 报 `#9005`），此前判据是 `channels <= 4`，导致整条 capture 抛错。
  新增 `PNG_NATIVE_CHANNELS = (1, 3)` 与 `_display_ready()`：2 通道保留第 1 通道、
  4+ 通道保留前 3 通道，返回 `ok=true` 的显示图 + `display_mapping.kind=
  "channel_reduced_to_png"`（含 `source_channels` / `used_channels` /
  `channel_truncated=true`）。被保留通道的像素逐点仍等于源图。
- **§5.2 错误 kind 不可达**：`worker.execute_job()` 现在先判 `isinstance(exc, ContractError)`
  并把 `exc.kind` 原样写进 `failure.kind`，不再交给 `classify_runtime_error`
  退化成 `unknown`。`roi_out_of_range` / `invalid_request` / `view_not_found` 等
  按文档可达；`_draw_layers` 在图层开启但缺 `*_ref` 时改为抛
  `ContractError(kind="layer_required")`，不再静默 `skipped`。
- **§5.3 生命周期归因**：新增 `KIND_VIEW_NOT_FOUND` 与 `_lookup_failure()`；
  `RuntimeController` 在 `open_view` 成功后记住 `view_id → Worker epoch`，
  后续调用注入 `expected_epoch`（与 M10 `inspect_runtime` 同一套语义）：
  epoch 不匹配 → `view_expired(reason="worker_restarted")`；本进程从未见过的 id →
  `view_not_found(status="not_found", reason="not_in_worker")`；
  LRU/关闭 → `evicted` / `released`。
- **§5.4 全局 `alpha.value` 是 no-op**：`_draw_layers` 现在把它当**乘子**
  参与每次 mix（`effective = layer_alpha × global_alpha`），每个图层回执带
  `alpha_breakdown{layer, global, effective}`。实测 alpha 0.3 与 1.0 的 PNG
  SHA-256 不同，且被覆盖像素更接近原图。

### 测试
- `tests/test_runtime_viewport_halcon.py` 新增 4 项针对上述缺陷的回归
  （2ch/4ch 出图、错误 kind、重启 vs 未知 id、全局 alpha 像素级）：
  修复前 **4 failed**，修复后 **4 passed**（证据 `tmp/m11-fix/before-fix.txt`
  与 `after-fix.txt`）。
- 全量：`pytest tests -q` → **582 passed / 5 skipped**（`.venv` 无绑定）；
  `PYTHONPATH=".venv-runtime/Lib/site-packages" pytest tests -q` → **619 passed**；
  `bash scripts/check.sh` → **ALL CHECKS PASSED**（exit=0）；
  `scripts/e2e_m11_viewport.py` → **PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1**。

### 文档
- `docs/runtime-mcp-interface.md` §2.7（生命周期/图层/alpha 乘子）与
  §2.8（错误归因表，含 `reason` 列与「kind 一律透传」说明）按实现更新。

## [Unreleased] — M11：Agent Viewport 持久窗口、原尺寸保真与滚轮式 Review（2026-10-24）

### 新增
- `halcon_mcp.runtime.viewport_contract`（新文件）：纯逻辑契约层（不导入 `halcon`）——
  `ViewGeometry` / `compute_geometry`（视口+缩放+中心 → 整数 ROI、display 网格、
  保真度）、连续与整数两套双向坐标映射、`apply_zoom` / `apply_pan` / `clamp_center` /
  `fit_zoom_and_center`、图层合并与校验、`OpenViewRequest` / `UpdateViewRequest` /
  `CaptureViewRequest`、`linear_display_mapping`。
- `halcon_mcp.runtime.viewport`（新文件）：Worker 侧渲染——`ViewStore`（LRU 8 个视图、
  带失效原因）、按原图坐标无损 `crop_rectangle1`、`zoom_image_size` 最近邻显示、
  Region outline/fill、XLD、质心编号、alpha 混合、PNG 落盘与**解码后逐点**往返校验、
  `real` 等非 PNG 原生类型的声明式线性映射。
- Runtime MCP 新增三个工具：`open_view` / `update_view` / `capture_view`
  （**Runtime 由 5 工具增至 8 工具；知识 MCP 仍严格 7 工具**）。`capture_view` 返回
  JSON 元数据文本 + 真实 `ImageContent` 图像块（PNG），Agent 无需自己写绘图代码。
- CLI 新增 `runtime view open|capture`（`--image/--image-ref/--view-id/--viewport-*/
  --zoom/--zoom-factor/--center-*/--pan-*/--focus*/--mode/--roi/--*-overlay/--allow-root`）。
  CLI 每条命令是新进程（新 Worker），因此不给 `--view-id` 时用 `--image/--image-ref`
  在本次调用内自建视图再取图。
- `tests/test_runtime_viewport.py`（新，41 项纯逻辑/MCP schema）、
  `tests/test_runtime_viewport_halcon.py`（新，7 项 T11-V1..V7 真实 HALCON）、
  `scripts/e2e_m11_viewport.py`（新，T11-V1..V8 端到端，写 JSON 证据）。
- `docs/runtime-mcp-interface.md` 新增 §2.7（Viewport 三工具）、§2.8（错误归因），
  并更新工具计数与兼容边界。

### 关键语义（均有本机实测依据）
- **`fidelity` 是硬承诺**：`exact_native_1to1`（逐点等于原图）/
  `nearest_integer_upscale` / `nearest_resampled_upscale` /
  `nearest_resampled_downscale` / `native_roi_linear_mapped`。缩小图永不称原始无损。
- **整数采样映射**严格等于 HALCON `zoom_image_size` 的 nearest 规则
  （`source = roi_origin + floor(display * roi_size / display_size)`），
  ×1/×2/×4/×8 逐像素核对不一致数为 **0**。
- **`native_roi` 只对 PNG 原生类型（`byte`/`uint2`，1 或 3 通道）给无损 PNG**；
  实测 HALCON `write_image` 对 `real`/`int4`/`int2`/`direction` 报 `#9001`、
  对 2/4 通道报 `#9005`，因此这些类型返回 `ok=true` 的显示图 + 声明的
  `linear_minmax_to_byte` 映射，**绝不静默量化后声称无损**。
- **视图不修改任何原始数据**：每次 `capture_view` 都对比源 Region 面积 / XLD 浮点
  长度签名与源文件 SHA-256；隐藏图层后的渲染与「从未开启」逐点相同（残留 0）。
- **pan 的单位是显示像素**（按 zoom 换算回原图坐标），与人手拖拽一致；
  `center` / `pan` / `zoom` / `zoom_factor` / `focus` 的互斥冲突一律
  `invalid_request`，不猜意图。
- 视图状态与 M10 对象引用同一套生命周期：只在 Worker 进程内存、不跨进程；
  Worker 重启后 `view_expired`，超过 8 个视图按 LRU 淘汰并在 `evicted_views[]` 列出。
- **视觉模型内部是否再缩放不可验证**：本机只能证明 MCP 传输的是未缩放的 PNG，
  因此不声称「视觉模型逐像素查看了全图」（T11-V8 该条为 UNVERIFIED）。

### 修复（M11 开发期发现）
- `_check_allowed` 用相对路径与绝对根做 `relative_to` 恒失败，导致 CLI 传相对
  `--image` 时合法路径被判越界；现先 `abspath` 再比较。
- Worker 的 CWD 是 `work/`，相对图像路径在 Worker 侧会变成「文件不存在」；
  `RuntimeController.view()` 现在**先把图像路径绝对化**再授权检查与派发。
- `runtime view capture` 之前只在给了 `--zoom-factor/--center-row/--focus` 时才
  update，**只给 `--pan-row/--pan-column` 会静默失效**；现在任一视野参数都触发 update。
- `runtime view capture` 不给 `--view-id` 时曾把 `None` 直接送进 `CaptureViewRequest`；
  现改为用 `--image/--image-ref` 在本进程内自建视图。

### 本机验证
- HALCON 24.11.1.0（实测基线，本机安装）：
  `scripts/e2e_m11_viewport.py` → **PASS 38 / FAIL 0 / SKIP 0 / UNVERIFIED 1**。
- 全量 `bash scripts/check.sh`：ALL CHECKS PASSED；pytest 582 passed / 5 skipped
  （无绑定）、615 passed（带绑定，真实 HALCON 覆盖 T11-V1..V7）。
- 报告：`docs/runtime-acceptance/M11-development.md`。

## [Unreleased] — M10 / M10.1：统一对象检查与 Region×Image 灰度统计（2026-10-24）

### 新增
- `halcon_mcp.runtime.inspector`（新文件）：Worker 侧对象引用表与检查实现——
  `ObjectStore`（按 run 保存 HObject/HTuple 引用，LRU 4 个 run、带 released/evicted/
  worker_restarted 失效原因）、`capture_run`、`inspect_objects`、`region_statistics`、
  `release_objects`。
- `inspect_runtime`（M10 对象检查）：按 `object_ref` 返回 HTuple 长度/类型/分页采样、
  Image 宽高/通道/type/domain/逐点像素、Region 面积/中心/圆度/bbox/点集、
  XLD 条数/长度/亚像素坐标/bbox。不适用指标返回 `allowed_metrics` + `unsupported_metrics`，
  绝不编造结果。
- `inspect_runtime`（M10.1 Region×Image 统计）：`mean` / `stddev` / `variance` / `min` /
  `max` / `range` / `valid_pixel_count`，可选 `percentiles` / `histogram` / `entropy`；
  按对象索引分页，受 `max_bytes` 与 `time_budget_ms` 预算约束。
- `release_runtime_objects`：显式释放某 run（或全部）引用。
- `run_hdevelop` 新增 `capture_iconic` / `capture_control`：执行成功后把原始对象留在
  Worker 内供检查；不声明就不捕获。
- CLI 新增 `runtime inspect`（含 `--script` 同会话执行+检查）与 `runtime release`；
  `runtime run` 新增 `--iconic NAME=PATH`、`--capture-iconic`、`--capture-control`。
- `scripts/e2e_m10_inspector.py`：T10-1..T10-10 + D1/D2 的真实 HALCON 端到端验证。

### 修复（M9 独立验收 P2）
- **D1**：Runtime MCP 的 `run_hdevelop` 之前没有 `iconic_inputs` 参数（文档却声称支持），
  纯 MCP 客户端无法给 Procedure 传图；现已在 MCP schema 与 CLI（`--iconic`）补齐，
  并让 Procedure 的输入图像也能作为 `image_ref` 参与统计。
- **D2**：`serve()` 改为 `try/finally` 关闭 `RuntimeController`，正常退出即回收 Worker
  进程树（实测：退出前 2 个 Worker 进程 → 退出 2 s 后 0 个）。

### 关键语义（均有本机实测依据）
- `stddev` = HALCON `intensity` 的 Deviation（**总体标准差，除以 N**），
  `variance = stddev²`，N=1 时为 0.0。
- `intensity` / `min_max_gray` / `gray_histo` / `entropy_gray` **忽略 Image Domain**，
  因此 `domain_policy=intersection` 由工具显式取交集；`region_only` 在结果里声明策略。
- `gray_histo` 对 real/uint2/int2/int4 量化到 256 档，结果标 `quantized=true`；
  `entropy_gray` 对 uint2/real 报 `#9001`，按对象返回结构化错误。
- 多通道图像必须显式指定 `channel` 或 `'all'`，绝不默认混成灰度。
- 空 Region / 无有效像素：指标返回 `null` + 说明，不把 HALCON 的 `0.0` 当均值。
- 引用只在 Worker 进程内有效；`run.json` 只记引用清单与 epoch，重启后必须重跑。

### 修复（M10 / M10.1 独立验收 P1，2026-10-24 r2）
- **P1 `max_bytes` 口径**：`contract.payload_bytes()` 之前数的是**字符数**，且未计
  `indent=2` 缩进与 UTF-8 多字节，导致 32768 预算实际发出 57 KB（1.76×）。现改为
  按 `dumps()`（`ensure_ascii=False` + `indent=2`）文本的 UTF-8 字节数判定，
  与 `dumps_tool()` 的线上输出同一口径。
- **P1 裁剪后分页元数据**：`fit_budget()` 之前只改列表本身，`returned` /
  `truncated` / `next_offset` / `object_indices` 仍是裁剪前的值——按 `next_offset`
  翻页会**静默丢对象**（实测 1000 个 Region 只取回 868）。现裁剪后统一回写，
  并新增 `budget.trimmed_pages`（本页保留数 / 本页原有数）与
  `budget.cannot_fit_single_item`（单条都放不进预算）。按 `next_offset` 连续翻页
  实测覆盖 1000/1000，无重复无丢失。
- **P2 嵌套分页容器**：`pixels` / `points` / `contours`（以及 Tuple 的 `items`）
  之前只认顶层 list，超限时整块丢弃。现同样被裁到分页内并回写嵌套元数据，
  pixels 续页实测覆盖 800/800 个坐标。
- 多通道统计结果改为**按对象分组**（对象外层、通道内层），保证预算裁剪粒度是
  「一个对象的全部通道」，`next_offset` 续页不会只拿到部分通道。
- 预算小于固定协议外壳时逐级退化为分页骨架并标 `budget.oversized`，输出
  **始终**不超 `max_bytes`（此前会直接发出超预算的骨架）。

### 本机验证
- HALCON 24.11.1.0：`scripts/e2e_m10_inspector.py` → **PASS 45 / FAIL 0 / SKIP 0**
  （新增 4 步预算断言：线上字节不超预算、裁剪后元数据自洽、按 next_offset
  续页覆盖 1000/1000）。
- 独立探针 `tmp/m10-fix-logs/probe_budget_fix.py`：**PASS 15 / FAIL 0**。
- 全量 `bash scripts/check.sh`：ALL CHECKS PASSED；pytest 522 passed / 4 skipped
  （无绑定）、556 passed（带绑定）；M9 E2E PASS 20 / FAIL 0。

### 修复（M10 r2 独立复验 P2，2026-10-24 r3）
- **P2 `points` / `contours` 游标不可达（静默丢点）**：r2 为嵌套容器回写的
  `next_offset` 以**点数**计，但请求的 `offset` 在按对象分页时被当成**对象偏移**，
  于是按 `next_offset` 续页会返回空页（单对象）或整批跳过对象（多对象）。r3 把两个
  偏移解耦：
  - 新增请求参数 `point_offset`（工具层 / MCP schema / CLI `--point-offset` /
    `InspectRequest` / Worker 作业字段全链路打通），点集在按对象分页时只看它；
  - 点集容器内 `offset` / `next_offset` 现在**始终是点偏移**，并新增
    `resume`（下次传给 `point_offset` 还是 `offset`）与 `resume_note`；
  - 显式 `object_indices` 的老用法保持向后兼容（`offset` 仍是点偏移）；
  - 若把点偏移误传给顶层 `offset` 且超出对象总数，响应带 `offset_note` 显式说明，
    不再静默返回空页；
  - 一个点都放不进预算时 `next_offset=null` + `resume="unsupported"`，不给循环游标。
  真实 HALCON 实测：单对象 40000 点按 `point_offset` 续页 604 页覆盖 40000/40000
  且无重复；100 对象 × 121 点覆盖 100/100 个对象；XLD 400 点 7 页取全且与一次性
  取全逐点一致。
- **P3 `max_bytes` 极小值越界**：新增 `MIN_INSPECT_BYTES = 128`。低于该值
  （含 1 / 8 / 16 / 17 / 64 / 127）在 `InspectRequest` 与 `fit_budget()` 两处
  按 `invalid_request` 拒绝，而不是返回 `{"ok": ...}` 这类必然越界或被误读为
  「成功但无数据」的响应。`fit_budget` 的最深兜底档改为
  `{"ok": ..., "truncated": true, "returned": 0, "next_offset": null, "budget":
  {"oversized": true}}`（约 118 B），不再退到裸 `{"ok": ...}`；若下界被绕过
  则抛 `ContractError` 而不是发越界响应。真实 MCP stdio 实测 128 B → 118 B，
  512/4096/8192/32768/131072 各档均 ≤ 预算。
- 文档 `docs/runtime-mcp-interface.md` 新增 §2.4-C1（点集两个 offset 的语义与续页
  参数）与 §2.4-C2（`max_bytes` 下界），并更新字段表。
- `scripts/e2e_m10_inspector.py` 新增 T10-11（点集续页可达性）与 T10-12
  （极小预算拒绝 + 边界值不越界）：**PASS 51 / FAIL 0 / SKIP 0**。

## [Unreleased] — M9：真实脚本执行和结果采集（2026-10-24）

### 新增
- `halcon_mcp.runtime.contract`：请求/结果模型、状态与退出码、失败归因（含 N2 的
  `cwd_dependent_path`）、Tuple 摘要/分页/截断、常量改写（只在内存副本改字面量）、
  输入文件 SHA-256、HALCON 错误行 → body 节点/物理行映射。
- `halcon_mcp.runtime.controller`：Worker 子进程管理——超时（124）/取消（130）
  用 `taskkill /F /T` 结束整棵进程树、被杀后自动重启（`restarts` 计数）、
  串行执行（HDevEngine 是进程级 singleton）、运行记录落盘、`close()` 无残留。
- `halcon_mcp.runtime.worker`：子进程入口（HDevEngine 真实执行）。`dev_*` 全量覆盖
  17 个方法，并按 M8 N1 的要求**真正** `close_window`（对照臂实测：只记录不真关
  50×(800×800) 增长 252 MB，真关仅 40 KB）。
- `halcon_mcp.runtime.tools` + `halcon_mcp.server.runtime_mcp_server`：三个工具
  `validate_hdevelop` / `run_hdevelop` / `get_run_variables`，独立 server
  `halcon-runtime`；执行未启用时统一返回 `error.code=runtime_disabled`。
- CLI `halcon-mcp runtime serve|validate|run|variables`；`--allow-root` 授权工作目录，
  `--runtime-python` 显式指定装了绑定的解释器（不可用时报错，不静默回退）。
- `docs/runtime-mcp-interface.md`：M9 的完整接口契约（状态、退出码、失败归因、
  错误位置语义、超时/取消/清理语义）。
- 探针与验证：`scripts/e2e_m9_runtime.py`（T9-1..T9-4）、
  `scripts/probe_m9_n1_window.py`（N1 三臂对照）。

### 本机验证
- HALCON 24.11.1.0：`scripts/e2e_m9_runtime.py` → **PASS 20 / FAIL 0 / SKIP 0**。
  含 DynOffset=12 → 5 枚、DynOffset=5 → 16 枚（面积 1592–1740，中心坐标齐全）、
  语法/格式/缺图片/缺变量/空 Tuple 五类可区分、超时与取消杀树后重启成功、
  源文件 SHA-256 未变、Runtime MCP 三工具与 stdout 纯协议。
- 全量 `bash scripts/check.sh`：ALL CHECKS PASSED（pytest 479 passed / 4 skipped，
  ruff、mypy 干净，七工具与 stdio 契约无退化）。
- 带绑定环境（`PYTHONPATH=.venv-runtime/Lib/site-packages`）：501 passed。

### 边界
- 旧知识 MCP 契约不变：仍七工具、只读、不执行 `.hdev`；执行必须显式启动
  `runtime serve`。
- 未验证：多 Worker 并发执行、非 24.11 的 HALCON 版本、非 Windows 平台、
  授权失败样本（沿用 M8 的 UNVERIFIED）。
- `tests/test_index_publish.py::test_cleanup_keeps_live_temp_but_reports_dead_ones`
  存在**既有**偶发失败（与本阶段改动无关：文件刚写入时的 mtime 精度与
  `min_age_seconds=0` 判定竞态），见 M9 开发报告 §7。

## [Unreleased] — M7：合法 .hdev 模板与生成规范（2026-10-24）

### 新增
- Python 原生 HDevelop XML 生成器 `halcon_mcp.writers.hdevelop`：主程序与 procedure
  两种骨架，语句进 `<l>`、注释进 `<c>`（自动补 `*`），XML 转义，重复生成逐字节一致。
- 静态结构校验 `halcon_mcp.writers.validate`：给出 `physical_line`（文件行）与
  `body_line`（procedure body 展平行）双定位，可区分纯文本假 `.hdev`、坏 XML、
  注释缺 `*`、缺 `main` 等问题。
- CLI `halcon-mcp hdev new|check`：一条命令产出可加载脚本并打印真实验证命令。
- `halcon_usage_guide(topic="generating")`：XML 模板、实测规则、`hrun.exe -b -P`
  验证命令，以及「未真实运行不得称 PASS」的强制说明。
- `read_example` 新增 `source_format` / `code_view` / `raw_xml_note`，明确展开的代码行
  ≠ 磁盘上的原始 XML 文件。
- `scripts/e2e_m7_hdev.py`：真实 HALCON 严格加载验证；无 HALCON 时打印 SKIP。

### 本机验证
- HALCON 24.11.1.0 + `hrun.exe -b -P`：生成的最小脚本、含中文/尖括号/`&` 的脚本、
  生成的 `.hdvp`（被 `import` 调用）均退出码 0；纯文本假 `.hdev` 退出码非 0 且报
  `not a valid XML file`；重复生成 SHA-256 一致（`M7_REAL_HALCON: PASS`）。
- 全量测试 312 项通过；ruff / mypy 干净；七个 MCP 工具契约与 stdio 往返无退化。

### 边界
- 旧知识 MCP 仍为七个只读工具，不执行 `.hdev`；本阶段不新增 Runtime MCP。
- `hdev check` 只验证 XML/结构，不判定算子调用与算法结果；HDevEngine、对象检查、
  Viewport 属 M8+，尚未实现。
- `scripts/e2e_m7_hdev.py` 的「无 HALCON → SKIP」分支未在物理无 HALCON 机器上实测，
  标注 **UNVERIFIED**。

## [0.1.0] — 2026-10-23（开发预览）

### 核心功能
- 支持 HALCON 24.11.x 本机官方资源发现、HDevelop 算子签名解析和官方示例、指南检索。
- 提供 SQLite FTS5 离线索引与中文常用术语映射。
- 提供七个 stdio MCP 工具：`search_knowledge`、`get_operator`、`search_examples`、`read_example`、`get_guide_links`、`read_guide_section`、`halcon_usage_guide`。
- 支持索引版本化发布、增量/幂等更新、并发读取、完整性检查及失败恢复。

### Windows 安装
- 增加 Inno Setup 6 安装脚本、PyInstaller 冻结规格和安装后初始化命令。
- 支持用户选择安装根目录、手动选择 HALCON 安装位置；目标环境无需预装 Python。
- 安装结束仅展示 Codex、Claude Code 的手动接入命令，不自动修改客户端配置。
- 安装包在 GitHub Release 草稿中单独保存；`dist/`、`build/`、本地索引及 HALCON 原始商业资料均不纳入 Git。

### 本机验证
- Windows 开发机实测 HALCON 24.11.1.0：索引 2,387 个算子、1,002 个官方示例、1,599 个指南条目；七个 MCP 工具端到端调用通过。
- `bash scripts/check.sh`：252 项项目测试通过；Ruff、mypy、MCP SDK 与 CLI 检查通过。
- 冻结程序 `FROZEN_INSTALL_PROBE: PASS`；安装包与发行清单 SHA-256 核验一致。

### 尚未实测或明确限制
- **尚未实际运行 Setup.exe 安装/升级/卸载**，也未在无 Python 的清洁机器上做完整安装验收。
- 未验证 Codex CLI / Claude Code 实际配置接入及客户端 UI 调用。
- 安装包**未签名**；杀毒误报和首次启动性能未验证。
- Windows 多用户/SID/ACL 隔离测试已从产品验收计划移除；此类安全能力**未验证**，不得据此宣称跨账户安全。
- 软件不捆绑 HALCON 官方商业资料，用户需自行合法安装 HALCON 24.11.x。
- 真实资料中 1 个官方示例索引指向缺失文件，已在测试报告中记录。

详见 `README.md`、`docs/release-checklist.md` 及 `tmp/` 下本机验收报告（`tmp/` 不随 Git 发布）。
