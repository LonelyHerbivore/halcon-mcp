# Runtime MCP 接口契约（M13 实现版）

> 独立的**可选执行服务**。与只读知识 MCP（七工具）进程/权限分离：知识 MCP 永远
> 不导入 `halcon`、永远不执行 `.hdev`；Runtime MCP 只在用户显式启动
> `halcon-mcp runtime serve` 时存在。完整行为依据见
> `docs/agent-runtime-development-plan-v0.2.md` §M9 / §M10 / §M10.1 / §M11 / §M12
> 与本文件。
>
> 版本：M9 定义执行（三工具）；M10 增加统一对象检查与 Region×Image 灰度统计
> （`inspect_runtime`、`release_runtime_objects`）；M11 增加 Agent Viewport
> （`open_view`、`update_view`、`capture_view`）；M12 增加实验引擎
> （`sweep_parameters`、`compare_runs`、`build_golden`）；Ticket #8 增加连接/实验归属
> 与取消契约（`get_experiment_status`）；M13（#34）给 `run_hdevelop` 增加**可选**
> `observe` 参数（一次执行后取统计与诊断叠加图），不新增工具。Ticket #40 增加
> `read_hdevelop_code`（已保存源码的纯代码视图，无需 Worker），Ticket #41 增加
> `edit_hdevelop_code`（按 SHA 与代码位置的多编辑原子写入，绝不隐式执行），
> 当前共 **十四工具**。
> **M12 只新增工具，原八工具的 schema 与行为一字未改**（兼容性证据见
> `docs/runtime-acceptance/M12-development.md` §3）；**M13 省略 `observe` 时
> `run_hdevelop` 的参数、返回结构与文本内容逐字不变**（见 §2.10）；知识 MCP
> 仍严格**七工具**。

## 1. 启动方式与前置条件

```sh
# 1) 独立 Runtime 环境（已存在，装官方绑定；不含 mcp SDK）
.venv-runtime/Scripts/python.exe -m pip install --no-input "mvtec-halcon==24111.0.0"

# 2) 启动 Runtime MCP（用装了 mcp SDK 的解释器启动服务，Worker 另用 Runtime 解释器）
.venv/Scripts/python.exe -m halcon_mcp.cli.main runtime serve \
    --runtime-python "D:/Halcon MCP/.venv-runtime/Scripts/python.exe"
```

| 项 | 规则 |
| --- | --- |
| 传输 | stdio；stdout **只**承载 MCP JSON-RPC，诊断一律 stderr |
| 解释器 | 服务进程需要 `mcp`；Worker 子进程需要 `mvtec-halcon`（可同可不同） |
| 解释器发现 | `--runtime-python` → `HALCON_MCP_RUNTIME_PYTHON` → 项目内 `.venv-runtime` → 当前解释器；**显式指定但不可用时报错，不静默回退** |
| 文件访问 | 默认直接使用启动 Runtime MCP 的 Windows 当前用户权限，无需配置 `--allow-root`；保留旧参数兼容已有调用 |
| 运行记录 | `<home>/users/runtime/runs/<run_id>/`（`run.json` / `job.json` / `worker-result.json`），可用 `--runs-dir` 覆盖 |
| 执行未启用 | 执行类工具返回 `ok=false` + `error.code="runtime_disabled"`；`read_hdevelop_code` 仍可读取当前 Windows 用户可访问的保存文件 |
| 退出清理 | `serve()` 用 `try/finally` 关闭 `RuntimeController`（M9 验收 D2） |

## 2. 十四个工具

### `read_hdevelop_code`（Ticket #40）

只读已保存的 `.hdev/.hdvp`，直接返回纯 HDevelop 代码及全部 Procedure 清单，
无需启动 HDevEngine Worker。读取与现有 CLI `hdev show` 使用同一核心。

| 输入 | 类型 | 说明 |
| --- | --- | --- |
| `path` | str（必填） | 当前 Windows 用户可读取的普通 `.hdev/.hdvp` 文件；最长 4096 字符 |
| `procedure` | str? | 精确选择唯一 Procedure；省略时选择第一个；最长 256 字符 |
| `start_line` | int | Procedure 内 1 起代码索引；默认 1，注释与空注释占位 |
| `limit` | int | 默认 100，范围 1–500 |
| `search` | str? | 对解码代码做大小写敏感的字面包含搜索；最长 1024 字符 |
| `expected_sha256` | str? | 原文件 bytes 的小写 SHA-256；`start_line > 1` 时必填 |

成功结果包含 `ok`、`file_sha256`、`procedure`、`procedures[]`、
`body_line_scheme="procedure_body_node_index"`、`lines[]`、`total_lines`、
`returned`、`truncated`、`next_line`、`incomplete_semantic_view` 和 `semantic_warnings`。
Procedure 项含名称、四类接口（`iconic_inputs/iconic_outputs/control_inputs/control_outputs`）
与行数；每条代码含 `procedure/body_line/kind/text`，保留缩进、注释和实体解码后的文本。
默认结果仅提供代码视图与简洁元数据。旧 reader/静态检查的跨 Procedure 连续编号保留原义。

后续页保持 `procedure/search` 并携带首屏 SHA；文件变化返回 `file_changed`，重新读取首屏。
`next_line` 是下一次扫描的代码索引，搜索结果仍沿用原始代码索引。
文件上限 4 MiB，序列化 JSON 响应上限 256 KiB。失败统一返回
`ok=false` 与 `error{code,kind,message}`，代码包括 `invalid_argument`、`path_not_allowed`、
`version_required`、`source_too_large`、`source_unavailable`、`file_changed`、
`procedure_not_found`、`response_too_large`。

未可靠表达的行为属性、未知节点或嵌套代码显式标记 `incomplete_semantic_view=true`。
`body_line` 是代码视图的 Procedure 内索引；GUI 编辑器显示行号尚待独立核验。

```sh
halcon-mcp hdev show saved.hdev --procedure main --limit 100
halcon-mcp hdev show saved.hdvp --json
```

CLI 显式文件所在目录作为授权根，文本模式在 stderr 输出 SHA、续页和语义提示；
`--json` 返回同一结构。CLI 支持同名的 `--start-line/--limit/--search/--expected-sha256` 选项。

### `edit_hdevelop_code`（#41 / #48）

同一工具提供显式创建与精准编辑，原位置参数顺序 `path, expected_sha256, edits, dry_run`
保持兼容。省略 `mode` 使用 `edit`。

| 输入 | 说明 |
| --- | --- |
| `mode` | `edit`（默认）或 `create` |
| `path` | 当前 Windows 用户可访问的 `.hdev/.hdvp` 文件，最长 4096 字符 |
| `expected_sha256` / `edits` | `edit` 必填；使用原快照 SHA 与 Procedure 内 1 起 body_line |
| `code` | `create` 必填的纯 HDevelop body，每条语句独占物理行；源码与生成文件均限 4 MiB |
| `procedure` | `create` 的 `.hdev` 默认 `main`；`.hdvp` 显式提供与文件主名一致的过程名 |
| `parameters` | `.hdvp` 可选接口列表，每项 `name/base_type=ctrl|iconic/direction=in|out/dimension=0` |
| `dry_run` | 默认 false；true 返回代码预览、预测 SHA 与结构校验范围，全程保持目标未提交 |

创建示例：`edit_hdevelop_code(path="D:/work/new.hdev", mode="create", code="Count := 3")`。
创建拒绝编辑字段，编辑拒绝创建字段。创建任何已有目标都返回 `target_exists`；提交使用
同目录暂存文件和原子无覆盖硬链接发布，竞争或校验失败时清理自有临时文件。
成功提交返回 `committed/created=true`、`file_sha256/new_file_sha256` 与 Procedure 接口摘要。
随后通过 `read_hdevelop_code` 获取代码索引，再进行 SHA / expected_text 约束的多编辑。

`validation.status`、`validation_level` 与 `executed=false` 披露验证范围：dry-run 或执行
关闭时仅结构校验（`UNVERIFIED`），执行启用时提交前尝试 HDevEngine 非执行加载；
`.hdvp` 标明 `scope=external_procedure_import_only/body_verified=false`。
实际运行始终另行显式调用 `run_hdevelop`。不支持的多行或续行源码返回 `invalid_source`
及位置；结构校验、加载校验、路径与文件写入分别返回结构化错误。

### 2.1 `validate_hdevelop`

只加载、**不执行**：HALCON 在 `HDevProgram` 构造/`load_external` 阶段就会报格式与
语法错误，因此这一步能提前拦下「纯文本改名」「语句语法错」。

| 输入 | 类型 | 说明 |
| --- | --- | --- |
| `path` | str（必填） | `.hdev` / `.hdv`；相对路径按**服务进程 CWD** 解析，建议绝对路径 |
| `procedure` | str? | `.hdvp` 的 procedure 名（默认文件 stem） |
| `timeout_seconds` | float? | 默认 60，上限 600 |

输出：`run_id`、`status`、`exit_status`、`ok`、`script`、`script_sha256`、
`halcon_version`、`duration_ms`、`kind`（hdev/hdvp）、`procedures`、
`entry_procedure`、`local_procedures`、`control_var_names`、`used_procedures`、
`input_control_params`、`output_control_params`、`worker`、`run_dir`，失败时
`failure`。

> **实测语义**：`.hdev` 的 `main` **不会**出现在 `get_local_procedure_names()` 里
> （本机恒为 `[]`），可执行入口是隐式的。因此 `procedures` 显式包含 `"main"`，
> `local_procedures` 只列文件内其它 procedure——两者不可混为一谈。

### 2.2 `run_hdevelop`

| 输入 | 类型 | 说明 |
| --- | --- | --- |
| `path` | str（必填） | `.hdev` 执行 `main`；`.hdvp` 走 Procedure 调用 |
| `procedure` | str? | 显式 procedure 名（非 `main` 时走 `HDevProcedureCall`） |
| `parameters` | object? | Procedure **输入控制**参数（int/float/str/bool） |
| `iconic_inputs` | object? | Procedure **输入图标**参数：名称 → 本机图像文件路径 |
| `constants` | object? | 隔离副本中改写的 `Name := <字面量>` 常量 |
| `outputs` | str[]? | 要采集的控制变量/输出控制参数名；省略时由 Worker 采集 |
| `capture_iconic` | str[]? | **M10**：执行成功后留在 Worker 里的图标对象名（供 `inspect_runtime`） |
| `capture_control` | str[]? | **M10**：执行成功后留在 Worker 里的控制变量名 |
| `limit` / `offset` / `mode` | int / int / `summary|items` | Tuple 采样（默认 16 / 0 / summary，上限 500） |
| `timeout_seconds` | float? | 默认 60，上限 600；超时**强制结束 Worker 进程树** |
| `observe` | object? | **M13**：执行后统计与诊断叠加预览，见 §2.10；省略时行为逐字不变 |

输出（成功）：`run_id`、`status="ok"`、`exit_status=0`、`halcon_version`、
`script_sha256`（原始文件）、`executed_script_sha256`（实际执行的文件）、
`executed_script`、`isolated_copy`、`constants_applied`、`constants_skipped`、
`inputs[]`（`path/exists/sha256/bytes`）、`variables{}`、`iconic{}`、
`applied_parameters`、`applied_iconic_inputs`（Procedure 路径下实际送入的图标输入）、
`objects{}` + `object_refs{}`（M10 捕获到的引用与 epoch）、`lifetime{}`、
`source_unchanged`、`duration_ms`、`started_at`/`finished_at`、`worker{pid, restarts, ...}`。

> **M10 捕获语义**：`capture_iconic` / `capture_control` 为空时**不捕获**任何引用。
> Procedure 路径下 `iconic_inputs` 里的输入图像也可以列进 `capture_iconic`——
> 它们不是「输出参数」，但同样属于本次执行的原始数据，可作为 `image_ref` 参与统计。

参数化优先级（v0.2 计划 §M9 第 4 条）：

1. **Procedure 输入参数优先**：`parameters` / `iconic_inputs` 直接送入
   `HDevProcedureCall`；
2. 对没有输入参数的 `main` 程序，只能用 `constants`：**只在隔离目录**写一份
   XML 副本（`<run_dir>/<name>.hdev`），原文件字节不变；执行后复核 SHA-256。
3. 若给 `main` 程序传了 `parameters`，结果带 `notes[]` 明确说明「被忽略」，
   不静默丢弃。

`constants` 只改写**右侧是纯字面量**的首次 `Name := ...`；表达式右侧、后续重复
赋值都拒绝/跳过，并写进 `constants_skipped`（附原因）。

### 2.3 `get_run_variables`

| 输入 | 类型 | 说明 |
| --- | --- | --- |
| `run_id` | str（必填） | `run_hdevelop` 返回的 ID |
| `names` | str[]? | 省略时返回该 run 采集到的全部变量 |
| `limit` / `offset` / `mode` | int / int / `summary|items` | 在已保存的采样页上重新分页 |

**不重新执行 HALCON**。记录里没保存的元素无法事后补取：越界时返回
`available_from_record=false` 与 `note`，绝不假装取到。

### 2.4 `inspect_runtime`（M10 / M10.1）

两种模式**二选一**，同时给 `object_ref` 与 `region_ref` 会被拒绝。

#### A. 对象检查模式（`object_ref`）

| 输入 | 类型 | 说明 |
| --- | --- | --- |
| `run_id` | str（必填） | `run_hdevelop` 返回的 ID |
| `object_ref` | str（必填） | `<run_id>:<name>` 或裸 `<name>`；带前缀时必须与 `run_id` 一致 |
| `object_type` | str? | `tuple` / `image` / `region` / `xld` / `other`；省略时按实际对象判定 |
| `metrics` | str[]? | 省略时用该类型的默认摘要指标 |
| `object_indices` | int[]? | Region/XLD 的对象索引（1 起） |
| `detail` | `summary|items` | 默认 `summary` |
| `limit` / `offset` | int / int | 分页（1..2000）：对象分页（Region/XLD 对象窗口），或 Tuple/Image 点集的偏移 |
| `point_offset` | int | **M10 r3**：`points` / `contours` 的**点偏移**，与对象分页 `offset` 解耦；按容器返回的 `next_offset` 续页时传它 |
| `pixels` | `[[row,column],...]`? | Image 逐点取原始像素值 |
| `max_bytes` | int | 结果 JSON 字节上限（默认 131072，**最小值 128**；更小直接拒绝） |
| `time_budget_ms` | float | 昂贵指标的时间预算（默认 5000） |

按对象类型的 `allowed_metrics`：

| object_type | allowed_metrics | 返回的关键字段 |
| --- | --- | --- |
| `tuple` | `length` `types` `items` | `length` / `element_types` / `items{mode,returned,truncated,next_offset}` |
| `image` | `size` `type` `channels` `domain` `pixels` | 宽高、类型、通道数、Domain（面积/bbox/是否全域）、逐点像素 |
| `region` | `count` `area` `center` `circularity` `bbox` `points` | 每个对象索引的 `area`/`center[row,column]`/`circularity`/`bbox`/点集 |
| `xld` | `count` `length` `bbox` `contours` | 每条轮廓的 `length`/`bbox`/`point_count`/亚像素点集 |
| `other` | `count` | 仅对象个数与类名 |

请求不适用指标时：**不编造结果**，把该指标列进 `unsupported_metrics`，并在
`allowed_metrics` 里给出可用清单。`bbox` 顺序固定 `[row1, column1, row2, column2]`。

#### B. Region×Image 灰度/颜色统计模式（`region_ref` + `image_ref`）

| 输入 | 类型 | 说明 |
| --- | --- | --- |
| `region_ref` | str（必填） | Region 对象（Region 本身不含像素值） |
| `image_ref` | str（必填） | Image 对象；缺省直接拒绝（`image_required`） |
| `metrics` | str[]? | 默认 P0 七项：`mean` `stddev` `variance` `min` `max` `range` `valid_pixel_count` |
| `channel` | int 或 `all`? | 多通道图像**必须**显式指定，否则 `channel_required` |
| `object_indices` | int[]? | 指定对象索引；省略时按 `limit/offset` 分页 |
| `domain_policy` | `intersection`（默认）/ `region_only` | 见下 |
| `percentiles` | float[]? | 配合 `percentiles` 指标，最近秩（nearest-rank），不插值 |

**语义（全部有本机实测依据）**：

- `mean` / `stddev` ← HALCON `intensity`；`variance = stddev²`；
  **`stddev` 是总体标准差（除以 N）**，N=1 时 HALCON 规定 Deviation=0.0。
- `min` / `max` / `range` ← HALCON `min_max_gray(percent=0)`。
- `valid_pixel_count` ← 有效统计区域的面积（与 `sample_count` 同源）。
- `domain_policy=intersection`：显式 `intersection(Region, get_domain(Image))` 后再统计。
  HALCON 的 `intensity` / `min_max_gray` / `gray_histo` / `entropy_gray`
  **都忽略 Image Domain**（官方 Notes），因此这一步必须由本工具做。
- `domain_policy=region_only`：直接统计 Region 本身，并在结果里声明该策略。
- 空区域/无有效像素：所有指标返回 `null` + `note`，**不把 HALCON 的 0.0 当均值**。
- `histogram`：`gray_histo` 的 256 档；对 `real/uint2/int2/int4` 是**量化**结果，
  `quantized=true` 且带 `quantization_note`，不得当作原始像素分布。
- `entropy`：`entropy_gray` 只支持部分类型；`uint2/real` 报 `#9001` 时按对象返回
  结构化 `error`，其余指标照常返回。
- 输出逐项含 `region_index` / `region_area` / `sample_count` / `channel` / `dtype` /
  `domain_policy` / `metrics{}` / `sources{}`（每个指标来自哪个 HALCON 算子）。
- 多通道（`channel="all"`）的结果**按对象分组**（对象外层、通道内层），因此
  `items` 的前缀总是对应 `object_indices` 的前缀；字节预算裁剪时整组一起裁，
  `next_offset`（按对象计）续页即可覆盖每个对象的全部通道。

#### C. 字节预算 `max_bytes` 的判定口径（M10.1 修复后）

`max_bytes` 约束的是**线上 JSON 文本的 UTF-8 字节数**，即工具实际返回给 Agent 的
`dumps_tool()` 输出（`ensure_ascii=False` + `indent=2`）。不是字符数，也不含 `/n`
之外的额外外壳。裁剪后回写以下元数据：

| 字段 | 裁剪后的含义 |
| --- | --- |
| `budget.max_bytes` / `bytes_truncated` | 请求的预算与「本次是否因预算裁剪」 |
| `budget.trimmed` | 被裁剪的容器名（`items` / `objects` / `pixels` / `points` / `contours`）；实验回执另用扩展词 `sample_items`，见 §实验预算 |
| `budget.trimmed_pages[key].returned` / `available_in_page` | 该容器本页实际保留项数 / 本页原有项数 |
| `budget.cannot_fit_single_item` | 连一条记录都放不进预算的容器（必须提高 `max_bytes`） |
| `returned` | 本页实际返回的条目数（与 `len(items)` / `len(objects)` 一致） |
| `truncated` | 本页是否还有未返回的数据 |
| `next_offset` | 续页起点；按它连续请求必须覆盖全部对象，不静默丢对象 |
| `resume`（仅 `points` / `contours` 容器） | **续页参数名**：`point_offset`（按对象分页的请求）或 `offset`（显式 `object_indices` 的请求）；`unsupported` 表示本页连一个点都没留住，没有可续位置 |
| `resume_note`（仅 `points` / `contours` 容器） | 上面这条的文字说明，指出该把 `next_offset` 传给哪个参数 |
| `object_indices`（统计模式）/ 条目 `index`（对象模式） | **只列本页实际返回的索引** |
| `budget.oversized` | 连固定协议外壳都放不下、已退化为分页骨架；响应仍不超预算 |
| `offset_note` | 顶层 `offset` 超出对象总数时的显式说明（防止把点集的点偏移误当对象偏移） |

显式传了 `object_indices` 的请求不是按 `offset` 翻页，被裁剪时 `next_offset=null`
且 `truncated=true`，由 `budget.trimmed_pages` 说明少了多少——调用方必须知道
**不能**拿它当续页游标。

#### C1. 点集（`points` / `contours`）的两个 offset（M10 r3 修复）

点集有两个互不相干的偏移量，混用会静默丢点：

| 参数 / 字段 | 含义 | 何时是续页游标 |
| --- | --- | --- |
| 顶层 `offset` | **对象分页偏移**（Region/XLD 对象窗口，1 起对象索引） | 仅当**未**给 `object_indices`（对象翻页）时 |
| `point_offset` | **点偏移**（跨对象累计的点序号） | 按对象分页时用它续点集 |
| 容器内 `offset` / `next_offset` | **始终是点偏移** | 总是；按 `resume` 指明的参数回传 |
| 顶层 `next_offset` | 对象偏移 | 对象翻页时用它 |

- **按对象分页**（不传 `object_indices`）：`points.offset` = `point_offset`，
  `points.resume = "point_offset"`，续页把 `points.next_offset` 传给 `point_offset`
  并保持 `offset` 不变——这样点集可续页，对象窗口也不会被点偏移污染。
- **显式 `object_indices`**：`offset` 本来就是点偏移（向后兼容），
  `points.resume = "offset"`，续页把 `points.next_offset` 传给 `offset`。
- **旧客户端的误用有显式回执**：若把点偏移传给了顶层 `offset` 且超出对象总数，
  响应会带 `offset_note` 说明「本页没有对象/点集，点集续页请用 `point_offset`」，
  不再静默返回空。

#### C2. `max_bytes` 下界

`max_bytes < 128` 一律返回 `ok=false` + `error.code="invalid_request"`
（`MIN_INSPECT_BYTES`）。理由：低于该值连「结论 + `oversized` 标记」都放不下，
不存在满足「输出不超预算」的可行解；返回越界的伪成功比明确拒绝更有害。

> `max_bytes` 约束的是**结果**。上述拒绝响应本身**不受**该预算约束（它必须能被
> 读出来才有意义）：实测格式化后约 245 B，含 `error.code` / `error.message`
> 与可重试的 `MIN_INSPECT_BYTES` 提示。调用方看到 `invalid_request` 应视为
> 参数错误并提高 `max_bytes`，而不是把它当作越界缺陷。

> 固定协议外壳（`request` / `precision` / `lifetime` / `allowed_metrics` 等）本身
> 约 1–2 KB；`max_bytes` 小于该外壳时响应会退化为骨架并标 `oversized`。
> 骨架上仍保留「本页没有数据」的语义，形如
> `{"ok": true, "truncated": true, "returned": 0, "next_offset": null, "budget": {"oversized": true}}`
> （约 118 B，即 `min_bytes=128` 时的实测响应）；再小才退到
> `{"ok": ..., "budget": {"oversized": true}}`（约 57 B）——**不会**退到裸
> `{"ok": ...}`，因为那会被读成「成功且没有数据」。实测建议 `max_bytes >= 8192`。

### 2.5 `release_runtime_objects`

| 输入 | 类型 | 说明 |
| --- | --- | --- |
| `run_id` | str? | 省略时释放本 Worker 的全部引用 |

释放后该 run 的 `inspect_runtime` 返回 `status="expired"` + `reason="released"`；
已落盘的 `run.json` 不受影响。

### 2.6 对象引用的生命周期（T10-4）

`run_hdevelop` 的 `capture_iconic` / `capture_control` 决定「执行成功后把哪些原始对象
留在 Worker 里」。**不指定就不捕获**（引用会占内存，不能默认全留）。

| 场景 | `inspect_runtime` 结果 |
| --- | --- |
| 正常运行后 | `ok=true`，带 `lifetime.worker_epoch` |
| 显式 `release_runtime_objects` | `status=expired`，`reason=released` |
| 同一 Worker 内多次运行 | 各 run 的引用互不干扰 |
| Worker 被杀/重启 | `status=expired`，`reason=worker_restarted` |
| 超出 LRU（默认 4 个 run） | `status=expired`，`reason=evicted` |
| 引用名不在该 run | `object_not_found` + `available[]` 可用名清单 |
| `object_ref` 前缀是另一个 run | `cross_run_reference`（明确拒绝，不跨 run 混用） |

引用只存在于 Worker 进程内存，不落盘、不跨进程：`run.json` 只记录「有哪些引用 +
属于哪个 epoch」，重启后必须重新运行脚本。

### 2.7 Viewport：`open_view` / `update_view` / `capture_view`（M11）

三者共享同一个 `view_id`，构成「打开 → 聚焦/放大/平移 → 取图」的闭环。视图状态
保存在 **Worker 进程内存**里（与 M10 对象引用同一套生命周期），因此：

- 同一个 `runtime serve` 会话内可以反复 `update_view` / `capture_view`；
- Worker 重启后 `view_id` 失效 → `view_expired`，`reason="worker_restarted"`；
- 从未创建过的 `view_id` → `view_not_found`，`reason="not_in_worker"`（带 `known_views[]`）；
- 超过 `MAX_VIEWS=8` 按 LRU 淘汰，被淘汰的 id 列在 `evicted_views[]`，`reason="evicted"`；
- **区分重启与未知 id**：`RuntimeController` 在 `open_view` 成功后记住该 view 的
  Worker epoch，后续调用把它作为 `expected_epoch` 送回 Worker（与 M10 的
  `inspect_runtime` 同一套语义）。epoch 不匹配 = `worker_restarted`；没有 epoch
  记录且本进程也没有该 id = `view_not_found`。
- **不修改原始图像对象与图像文件**：`capture_view` 返回
  `source_objects_unchanged` / `source_file_unchanged`（后者用 SHA-256 复核）。

#### `open_view`

| 输入 | 类型 | 说明 |
| --- | --- | --- |
| `image_path` | str? | 图像文件；与 `image_ref` **二选一**（同时给或都不给 → `invalid_request`） |
| `image_ref` | str? | `[RUN_ID:]NAME`，指向 M10 捕获的 Image 对象 |
| `run_id` | str? | `image_ref` 省略 run 前缀时使用 |
| `viewport_width` / `viewport_height` | int | 默认 800×600，允许 16..4096 |
| `zoom` | float | 默认 1.0；允许 1/64..64 |
| `center_row` / `center_column` | float? | 原图坐标，0 起；省略时取图像中心 `(h-1)/2, (w-1)/2` |
| `layers` | object? | 图层开关，见下 |

输出：`view_id`、`view{}`（源/中心/zoom/viewport/图层）、`geometry{}`（native_roi、
display 尺寸、`display_to_source` / `source_to_display` 公式与整数采样规则）、
`source{}`（原图 `width`/`height`/`dtype`/`channels`/`domain_area`，文件源还带
`sha256`）、`evicted_views[]`、`views_open`、`worker_epoch`。

> **`open_view` 不写任何 PNG**：只建立状态并读元数据。像素在 `capture_view` 时
> 按当前视野生成——避免每次微调都落盘一堆中间文件。

#### `update_view`

| 输入 | 类型 | 说明 |
| --- | --- | --- |
| `view_id` | str（必填） | |
| `center_row` / `center_column` | float? | 直接给绝对中心（两者必须成对） |
| `pan_row` / `pan_column` | float? | **显示像素**增量，按当前 zoom 换算回原图坐标：`Δsource = Δdisplay / zoom` |
| `zoom` | float? | 绝对倍率，与 `zoom_factor` 二选一 |
| `zoom_factor` | float? | 相对倍率（`zoom *= factor`，结果夹到 1/64..64） |
| `focus_object_ref` | str? | `[RUN_ID:]NAME`，Region/XLD 对象 |
| `focus_index` | int? | 该对象组里的第几个（1 起）；省略时用整组的联合 bbox |
| `focus_padding` | float | 默认 0.1，四周留白比例 |
| `viewport_width` / `viewport_height` | int? | 改变视口尺寸（不改变 zoom 与中心） |
| `layers` | object? | 局部更新：只覆盖给出的键，其余保持 |

`center` 与 `pan` 互斥、`zoom` 与 `zoom_factor` 互斥、`focus` 与 `zoom` 互斥
（focus 自己会算 zoom，同时给会自相矛盾）——冲突一律 `invalid_request`，不猜。

**pan 单位是显示像素**，这与人手拖拽一致：同一个 `pan_row=5`，zoom=1 时移动 5 个
原始像素，zoom=8 时移动 0.625 个。实测（T11-V2c）两次累计 pan 精确等于单次合计。

**focus 的 padding 是比例**：`zoom = min(viewport_w / (bbox_w * (1+2p)),
viewport_h / (bbox_h * (1+2p)))`，再夹到合法区间；中心取 bbox 中心（不是质心，
质心在 result 里另给）。

#### `capture_view`

| 输入 | 类型 | 说明 |
| --- | --- | --- |
| `view_id` | str（必填） | |
| `mode` | `display` / `native_roi` / `both` | 默认 `display` |
| `roi` | int[4]? | `[row1,column1,row2,column2]`，**原图坐标、闭区间**；只对 `native_roi` 生效 |
| `include_layers` | bool | 默认 true；false 时输出「纯图像」（用于验证图层无残留） |
| `layers` | object? | 本次取图的图层覆盖（不改变视图状态） |
| `max_pixels` | int | 默认 16,000,000；超出 → `capture_too_large`（不截断、不偷换尺寸） |

输出（两个通道各自独立）：`path`、`bytes`、`sha256`、`width`、`height`、`dtype`、
`channels`、`fidelity`、`roundtrip{}`；display 另带 `display_pixel_sampling.rule`，
native_roi 另带 `mapping{}`（real 等非 PNG 原生类型时）。

**保真度标签（`fidelity`）是硬承诺，不是形容词**：

| 值 | 含义 | 何时出现 |
| --- | --- | --- |
| `exact_native_1to1` | 显示图与原图像素**逐点相同**（未叠加图层时） | zoom=1 且未裁剪重采样 |
| `nearest_integer_upscale` | 整数倍最近邻放大，每个显示像素等于一个原始采样值 | zoom ∈ {2,4,8,...} |
| `nearest_resampled_upscale` | 非整数倍最近邻放大（有采样点被跳过） | 如 zoom=3.5 |
| `nearest_resampled_downscale` | 缩小（有原始像素被丢弃），**绝不称原始数据** | zoom < 1 |
| `native_roi_linear_mapped` | 原始类型/通道数无法无损存 PNG，按声明的映射显示 | `real` / `int4` / `int2` / `direction` / 2 通道 / 4+ 通道 |

> `native_roi` 只对 **PNG 原生类型**（`byte`、`uint2`，且通道 ∈ {1, 3}）给无损 PNG。
> 其它情况**一律仍能出图**（`ok=true`），但改成两张显式声明的显示图之一：
>
> | 情况 | `display_mapping.kind` | 说明 |
> | --- | --- | --- |
> | `real` / `int4` / `int2` / `direction` | `linear_minmax_to_byte` | 按 domain 的 min/max 线性映射，**不是原始数值** |
> | 2 通道（任意原生 dtype） | `channel_reduced_to_png` | 保留第 1 通道（`used_channels:[1]`），`channel_truncated=true` |
> | 4+ 通道（任意原生 dtype） | `channel_reduced_to_png` | 保留前 3 通道（`used_channels:[1,2,3]`），`channel_truncated=true` |
>
> 两种映射都带 `lossless:false` 与 `source_object_note`；被保留通道的像素本身
> 仍是原值（2/4 通道降维不做重采样，有逐点回归）。
> **绝不**静默把 real 量化成 byte 再声称无损（实测 HALCON `write_image` 对
> real/int4/int2/direction 报 `#9001`，2/4 通道报 `#9005`——后者此前会让整条
> capture 失败，现在改为降通道 + 声明）。

#### 坐标系与两个映射

- 坐标一律 **row/column，0 起**，与原图一致；`native_roi` 的 `row1/column1/row2/column2`
  是**闭区间**（与 `crop_rectangle1` 一致），`width = column2-column1+1`。
- **连续映射**（互为精确逆变换，浮点误差 < 1e-9）：
  `source = roi_origin + (display + 0.5) * roi_size / display_size - 0.5`
- **整数采样映射**（严格等于 HALCON `zoom_image_size` 的 nearest 规则）：
  `source = roi_origin + floor(display * roi_size / display_size)`
  这条规则让 `display_to_source(display_row, display_column)` 给出的就是该显示像素
  真实的原始采样坐标——T11-V3 用它逐像素核对，×1/×2/×4/×8 不一致像素数
  **0**。
- 几何计算保证 `native_roi ≈ viewport / zoom` 且 `display = round(roi * zoom)`，
  因此显示网格能整除、zoom=1 时严格 1:1（不产生差一行/差一列的伪重采样）。
- 视野中心非整数时**原样保留**（不隐式取整）；视野越出图像时 ROI 被裁到图像内，
  并显式标 `clipped_to_image=true`。

#### 图层

`layers` 是**局部更新**的对象，键为 `image` / `regions` / `xld` / `indices` /
`alpha`，未知键 → `invalid_request`（不静默忽略）。

```json
{"regions": {"enabled": true, "region_ref": "run_x:SelectedRegions",
             "color": [0, 200, 0], "mode": "outline", "line_width": 2},
 "xld":     {"enabled": true, "xld_ref": "run_x:CoinsXld", "color": [255, 160, 0]},
 "indices": {"enabled": true, "region_ref": "run_x:SelectedRegions",
             "color": [255, 255, 0]},
 "alpha":   {"value": 0.45},
 "image":   {"enabled": true}}
```

| 键 | 字段 | 说明 |
| --- | --- | --- |
| `image` | `enabled` | 关掉后以黑底渲染，便于只看几何 |
| `regions` | `enabled` / `region_ref` / `color` / `alpha` / `mode` / `line_width` | `mode=outline|fill`，`line_width` 只对 outline 生效 |
| `xld` | `enabled` / `xld_ref` / `color` / `alpha` / `line_width` | XLD 轮廓（含 subpixel 坐标） |
| `indices` | `enabled` / `region_ref` / `color` / `alpha` / `font_size` / `offset` / `format` | 在每个对象质心写编号（只在 ROI 内、最多 64 个，超出时 `truncated` 显式标注）；`format` 支持 `#` 占位，如 `"#{index}"` |
| `alpha` | `enabled` / `value` | 0..1，**全局乘子**：`regions`/`xld`/`indices` 的实际 alpha = 各自 `alpha × value`。改它一定改变像素（有哈希回归）；`enabled=false` 时按 1.0 处理 |

> `regions` / `xld` / `indices` 开启但缺 `*_ref` 时**不再静默跳过**，而是返回
> `error.kind="layer_required"`——「开了图层却什么都没画」是最容易误导 Agent 的形态。
> 回执里每个图层都带 `alpha_breakdown{layer, global, effective}`，可核对乘子确实生效。

> 图层是**渲染**，不改对象：T11-V4 用「面积 / XLD 浮点长度逐项签名前后比对」
> 证明原始 Region 与 XLD 完全未变；隐藏图层后同一视野与「从未开启」逐点相同
> （残留像素 0）。

### 2.8 Viewport 的错误归因（M11）

**所有 `kind` 都由 `ContractError.kind` 原样透传**（`worker.execute_job` 先判断
`isinstance(exc, ContractError)`，不再交给 `classify_runtime_error` 退化成
`unknown`）。回执同时给顶层 `status` 与 `error.kind`，两者组合可机读。

| kind | 触发 | `reason` |
| --- | --- | --- |
| `view_not_found` | `view_id` 在本 Worker 里从未存在（带 `known_views[]`） | `not_in_worker` |
| `view_expired` | 曾经存在但已失效 | `evicted` / `released` / `worker_restarted` |
| `unsupported_dtype` | 图像类型无法写 PNG 且无法映射（如含 NaN/Inf） | — |
| `layer_required` | `regions`/`xld`/`indices` 开启但缺少对应 `*_ref` | — |
| `roi_out_of_range` | 显式 `roi` 越出图像边界或坐标顺序颠倒（`row1 > row2`） | — |
| `invalid_request` | 未知图层键、参数冲突、`view_id` 形态错误等 | — |
| `capture_too_large` | 输出像素数超 `max_pixels` 或 PNG 体积超上限 | — |
| `object_index_out_of_range` | `focus_index` 超出该对象的元素个数 | — |
| `object_not_found` | `focus_object_ref` 在该 run 里不存在，或对象为空 | — |

三种状态互斥：`ok=true` / `status="expired"`（失效）/ `status="not_found"`（未知 id）
/ `status="failed"`（其它拒绝）。

### 2.9 实验引擎：`sweep_parameters` / `compare_runs` / `build_golden`（M12）

三个工具共用一条原则：**数量不等于正确性**。判定只看预测 Region 与独立 Golden
之间的**空间一一对应**（IoU + 中心距离），把差异分别归因为
`matched` / `merged` / `split` / `shifted` / `false_positive` / `missed`。

#### Golden 审核字段与兼容策略（Ticket #2 / ADR-0005）

Golden 的 schema 为 **v2**（v1 文件仍可读）。新增/强化的字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `verified` | **严格布尔** | 只接受 JSON `true`/`false`；缺字段等价 `false`；显式 `null`、字符串、数值、容器返回 `golden_invalid`（带 `field`/`expected`/`actual`） |
| `purpose` | str | `candidate`（默认）/ `mechanism_test` / `formal_review`；其他值 `golden_invalid` |
| `review.reviewer` | str | 独立审核人 |
| `review.reviewed_at` | str | **必须带时区**的 ISO-8601（如 `2026-10-24T19:30:00-07:00`） |
| `review.method` | str | 审核方法 |
| `review.annotation_sha256` | str | **实际审核标注**的规范化指纹；与 `shapes` 复算不符时 `golden_review_mismatch` |
| `review.record` | str | 审核记录的位置/标识；`purpose=formal_review` 时**必填**，其余用途可选 |

结论性质由 `acceptance` 独立披露（与 `verdict` 分开）：

| `acceptance` | 触发条件 | 含义 |
|---|---|---|
| `precision` | `verified=true` + `purpose=formal_review` + `review` 四字段齐全 + `record` + **图像身份一致** | 可作精度验收依据 |
| `mechanism_test` | `verified=true` + `purpose=mechanism_test` | 只验证判定逻辑，**不构成**人工精度验收 |
| `unverified` | `verified=true` 但审核证据不全（缺项逐项列在 `missing_review_fields`），或**无法确认同一张原图** | 仍给空间比较，结论 UNVERIFIED |
| `exploration` | 无 Golden / `verified=false` / `purpose=candidate` | 仅探索；`candidate` 即使带齐证据也不升为精度 |

`image_identity` 独立披露图像身份核验结果（ADR-0005 决策 1）：

| `image_identity` | 触发条件 | 后果 |
|---|---|---|
| `matched` | **有执行绑定证据**的输入与 Golden `source_image_sha256` 相同（忽略大小写） | 可能给出 `precision` |
| `unverified` | 缺执行绑定证据、任一侧缺 SHA-256、多图未显式映射、或声明的原图没出现在本次运行输入里 | 降级 `acceptance=unverified` |
| `conflict` | 存在执行绑定证据，且与 Golden/声明不一致 | 降级 `acceptance=unverified`，并给出结构化 `image_identity_conflict` 错误块 |
| `not_applicable` | 根本没做身份核验（无 Golden / Golden 未 verified / 无检测结果 / 候选用途） | 与原结论无关 |

**Ticket #3 的身份映射规则（显式优先，绝不猜）**：

1. `sweep_parameters` / `compare_runs` 的 `image_path` 显式声明「哪一张输入图是
   Golden 的来源原图」；调用方未传时，Golden 自带的 `source_image_path` 也按同一
   语义生效（显式参数优先，便于纠正写错的路径）。
2. 声明了路径 → 只在本次运行的 `inputs[]` 里找那一条；找不到且没有执行绑定证据时
   是 `unverified`（`reason_kind=declared_input_not_observed`），**不会**拿别的图顶上。
3. 未声明路径且只有一个执行绑定输入 → 用它。
4. 未声明路径且有多个执行绑定输入 → `unverified` + `reason_kind=ambiguous_inputs`，
   并把全部候选（path + sha256）列在 `identity.candidates`。

**证据分级（Ticket #3 / P1：声明 A、脚本实际执行 B）**：输入清单里每项都有
`source`，它决定这条输入能否支撑 `matched` / `conflict`：

| `source` | 含义 | 能否支撑 `matched` |
|---|---|---|
| `iconic_input` | Procedure 图标输入：Worker 回执 `applied_iconic_inputs` 证明该图被 `read_image` 后 `set_input_iconic_param_by_name` 送进执行 | **能** |
| `static` | 脚本 `read_image` 的**字面量**路径，best_effort：可能位于未执行分支（`if(false)`），实际执行的也可能是变量/表达式路径 | 否 |
| `declared` | 调用方在 `input_paths` 里声明，或主程序路径上**被忽略**的图标参数 | 否 |

于是：

- 声明的那张图**只有** `declared` 证据 → `unverified` + `reason_kind=declared_not_bound`
  （无 `error` 块：无法证明脚本读了别的图，也不能证明读了这张）；
- **指纹时序**：每条输入都带执行前采样的 `sha256_before`；执行结束后再采样一次，
  两次不同即标 `content_changed=true` 并保留两份指纹，身份降级为
  `unverified` + `reason_kind=input_content_changed`。判定用的是**执行前**指纹，
  执行期间同路径被换图不会被误认为「执行读到的是新内容」；
- **稳定性必须显式成立**：`source=iconic_input` 还要满足 `sha256_before` 与
  `sha256` 都存在、都是有效 64 位十六进制且相同，才支撑 `matched`。缺字段、
  前指纹为 `null`、或前后不一致（未标 `content_changed`）都判
  `unverified` + `reason_kind=input_stability_unproven`——「没记录变化」不等于
  「已验证稳定」；
- 其余缺绑定的情形（`static` 指向别处、旧 run.json 无 `source`、仅
  `image_sha256` 汇总）→ `unverified` + `reason_kind=input_not_bound`；
- **只有**存在 `iconic_input` 绑定、且与声明路径/指纹不一致时才判 `conflict`
  （`field=source_image_path` 表示路径层面的不符，`field=source_image_sha256`
  表示同一路径内容不符）；
- 动态路径（`ImagePath := '...'` 后 `read_image(Image, ImagePath)`）无法静态证明
  → 保持 `unverified`，本服务不引入通用 HDevelop 解释器去猜。

**本票的中间状态（协调者裁决 A）**：`sweep_parameters` 只把 `input_paths` 作为
`declared` 传入、不给 Procedure 图标参数，因此**主程序脚本的 sweep 恒为
`unverified`**。要拿到可支撑 `precision` 的身份证据，请用
`run_hdevelop(iconic_inputs=...)` 执行 Procedure，再用 `compare_runs` 判定
（Procedure 输入扩展留给 #6 票）。

> **Ticket #6 起**：`sweep_parameters` 已接受 `procedure` / `iconic_inputs`，
> Procedure 模式的 sweep 会把图标输入送进 Worker，条目 `input_images` 因而可以出现
> `source=iconic_input` 并支撑 `matched`；主程序（main）sweep 仍只有 `declared`
> 输入，**恒为 `unverified`**——那条限制只针对 main 模式，参见 §「Procedure 模式」。

`Verdict` / `entries[]` 在 `image_identity` 之外还给出可诊断的 `identity` 块：

```json
{
  "status": "conflict",
  "expected_sha256": "...", "actual_sha256": "...",
  "expected_path": "...",   "actual_path": "...",
  "error": {
    "code": "image_identity_conflict", "kind": "image_identity_conflict",
    "field": "source_image_sha256", "expected": "...", "actual": "...",
    "expected_path": "...", "actual_path": "..."
  }
}
```

`unverified` 时用 `reason_kind` 区分八种补救办法：`no_expected_sha256`（Golden 未记录
来源原图）/ `no_input_image`（本次运行没有输入指纹）/ `ambiguous_inputs`（多图未映射，
`candidates` 给出候选）/ `declared_input_not_observed`（声明的图没出现在输入清单里）/
`declared_not_bound`（声明过但只有 `declared` 证据）/ `input_not_bound`（有观测项但
没有任何执行绑定证据：`static`/旧记录/仅 `image_sha256` 汇总）/
`input_content_changed`（执行期间同路径内容被改写，两份指纹都留在 `candidates`）/
`input_stability_unproven`（有图标输入记录，但缺执行前指纹或前后不一致）。

`sweep`/`compare` 顶层另有 `identity` 汇总块：`{status, checked_entries,
conflict_entries, unverified_entries, errors[], unverified[]}`，按**最坏情况**汇总
（冲突 > 未验证 > 匹配），不会比条目层更宽松。

**冲突即拒绝（ADR-0005 决策 4）**：整批身份汇总为 `conflict` 时，顶层
`ok=false` 并给出结构化 `error`（`code` = `kind` = `image_identity_conflict`，
带 `field` / `expected` / `actual` / `expected_path` / `actual_path` 与
`conflict_entries`），与 `golden_source_replaced` 共用同一套「明确拒绝」语义。
拒绝**不倒掉历史**：`entries` / `verdicts`、`identity`、`artifacts` 与落盘证据
照常返回，磁盘回执与内存回执同构，调用方仍能查到究竟是哪一条冲突。

**同路径内容替换**：Golden 记录 `source_image_path` 时，`sweep_parameters` /
`compare_runs` 在评价前核对磁盘当前内容的 SHA-256；与 `source_image_sha256` 不符
直接结构化拒绝 `golden_source_replaced`（`field=source_image_sha256`，
`expected`/`actual` 给出两侧指纹）且不创建证据目录。`build_golden` 写出的 Golden
一律带 `source_image_path`，因此由它派生的 Golden 自动受这条门禁保护。

`purpose=mechanism_test` 不做图像身份门禁（只验证判定逻辑），其 `image_identity`
仍如实给出。`sweep`/`compare` 的整体结论同样受条目层降级约束：只要有一个条目
因图像身份降级，`selection.acceptance` / `summary.acceptance` 不会高于 `unverified`。

兼容性：旧的「只有布尔 `verified=true`」文件**仍能读入**，但按上表降级为
`unverified`，不会因为缺证据就拒绝加载；`build_golden(mark_verified=true)`
属于**新写入**，缺审核证据时 `golden_review_incomplete` 且不落盘。

#### `sweep_parameters`

##### 输出映射（Ticket #5 / ADR-0004 决策 1、父规格 T02、R3/K11）

评价引擎认识的是**四个角色**，变量名由调用方声明：

| 角色 | 含义 | 类型要求 |
|---|---|---|
| `count` | 对象个数 | 整数标量（`true`/`"16"`/`16.5` 都不接受） |
| `areas` | 逐对象面积 | 整数数组 |
| `rows` | 逐对象质心 row | 数值数组 |
| `columns` | 逐对象质心 column | 数值数组 |

- 四个角色必须**全部显式给出**，名字必须是合法 HALCON 标识符且**互不相同**
  （同一变量无法兼任两个角色）。
- 省略 `output_mapping` 时沿用硬币案例配置 `CoinCount/Area/Row/Column`——
  这是**案例配置**，不再写死在引擎里。省略还意味着走 #5 之前的**旧路径**：
  `count` 变量缺失时由逐对象数组长度推导（见下「缺 count 的两种语义」）。
- `areas`/`rows`/`columns` 三个**非空**数组长度必须一致，且等于 `count`。
  空数组表示「该角色本次没有值」，与长度不一致是两件事。
- 映射随 `run.json` 的 `request.output_mapping` 落盘，`compare_runs` 用**同一套**
  契约读取历史；旧记录没有该字段时按硬币案例配置读取，历史仍然可比。
- 回执顶层 `output_mapping` / `outputs_collected`、每条 `entries[]` 的
  `output_mapping`、`compare_runs` 的 `runs[].output_mapping` 都披露**实际生效**
  的映射，调用方不必去猜。

失败诊断（AC3）落在条目/运行记录的 `output_diagnostic`，**不**并入运行失败——
HALCON 可能正常跑完，只是评价输入不成立：

| `kind` | 触发条件 | `field` |
|---|---|---|
| `output_mapping_invalid` | 角色缺失/多余、名字非法、名字重复 | `output_mapping` 或 `output_mapping.<role>` |
| `output_variable_missing` | 映射名不在采集结果里（附 Worker 读取错误与实际采集到的变量名） | `output_mapping.<role>` |
| `output_variable_type_mismatch` | `count` 非整数标量，或数组含非数值项 | `output_mapping.<变量名>` |
| `output_variable_length_mismatch` | 非空数组长度不等，或与 `count` 不等 | `output_mapping` 或 `output_mapping.<count 变量名>` |
| `output_empty` | 三个逐对象数组全空（`count` 为 0 是「本次没检出」，`count>0` 是「报告了对象却没有逐对象结果」） | `output_mapping` |
| `output_truncated` | 逐对象数组被采样上限裁剪（对象多于 `limit`） | `output_mapping` |

`output_mapping_invalid` 在**启动 Worker 之前**拒绝（不产生证据目录）；
其余五类在运行之后落在条目上，运行状态与历史照常保留。

**缺 `count` 的两种语义**（兼容 #5 之前的旧请求）：

- **调用方没声明 `output_mapping`**：走旧路径。`count` 变量读不到但逐对象数组
  有值时，用数组长度推导对象个数，并在条目/`runs[]` 的 `count_derived=true`
  上如实披露——这是 #5 之前就有的行为。
- **调用方显式声明了映射**：走严格路径。缺 `count` 即报
  `output_variable_missing`，不拿数组长度顶替——刚声明的映射必须被真实执行验证。

> **这条差异是有意的，需要调用方知情**：脚本没有 `count_obj`（只做
> `area_center`）时，**省略** `output_mapping` 可以跑通（`count` 由面积长度推导）；
> 一旦**显式写出**同样的四个名字（包括照抄默认硬币映射），`count` 必须真实存在，
> 否则报 `output_variable_missing`。理由：显式声明是「我要用这套映射评价」的
> 确认，不验证就等于把调用方的声明当摆设。要让这类脚本走严格路径，请在程序里
> 补一句 `count_obj`，或继续省略 `output_mapping`。

**采样裁剪（AGENTS.md M10）**：实验引擎用 `SampleSpec(limit=128)` 采集逐对象
数组。对象多于上限时数组被裁剪而 `count` 仍是真实值，这属于预算裁剪，必须
写进 `budget`：

| 字段 | 含义 |
| --- | --- |
| `budget.sample_limit` | `sweep_parameters`：本次请求实际使用的逐对象采样上限（默认 128）。`compare_runs` **不提供**该键（历史 run 上限各不相同），改用下一条的 `recorded_limits` |
| `budget.recorded_limits` | `compare_runs`：按 `runs[]` 同序给出**每条已落盘记录各自**的采样上限；旧记录没有 `sample.limit` 时为 `null`。compare 不声明「本次生效的上限」——多 run 上限不同，用某一档冒充全体会把没裁剪的 run 读成被裁剪到别的上限。是否被裁剪以 `truncated` 与逐角色 `output_truncation` 判断 |
| `runs[].recorded_sample_limit` | `compare_runs`：该条历史记录落盘时的采样上限（与上一行同序）；`sweep_parameters` 的 `entries[]` **没有**逐条上限，只有 `output_truncation.<role>.limit` |
| `budget.truncated` | 本轮是否有任何角色被裁剪（恒存在，无裁剪为 `false`） |
| `budget.trimmed` | 被裁剪的**容器名**（与 `:186` 的 `budget.trimmed` 同一问题、同一形状）：值取自该契约的容器词表（`items` / `objects` / `pixels` / `points` / `contours`）。实验侧的采样裁剪对应逐对象数组，因此本票取值为 `["sample_items"]`——它是容器词表里的 `items` 在**实验侧**的扩展词，不是角色名；无裁剪为 `[]` |
| `budget.trimmed_outputs.<role>.limit` / `.returned` / `.available` | 该角色的上限 / 实际取回项数 / 应有的真实项数 |

多候选时按**最坏情况**汇总（`returned` 最小、`available` 最大）。
`entries[]` / `runs[]` 另有逐条的 `output_truncation` 与 `recorded_sample_limit`。
`compare_runs` 的 `budget` 除上表外与 `sweep_parameters` 同形。

被裁剪运行的 `centers_complete` 为 `false`——该字段的语义就是
`len(centers) == count`，被裁剪时中心数必然少于 `count`。它与
`output_diagnostic.kind == "output_truncated"` 是两件事：前者说「中心是否拿全」，
后者说「这批结果不能用于评价」。二者同时出现时，**评价不可用**以诊断为准。

| 输入 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `script` | str | — | 待执行的 `.hdev`/`.hdvp`（默认继承当前 Windows 用户文件权限） |
| `grid` | object | — | `{参数: {values:[...]}}` 或 `{参数: {start,stop,step,integer}}`；笛卡尔积 ≤256 |
| `base_constants` | object | `{}` | 每个候选都套用的公共常量（隔离副本改写，原脚本不变） |
| `output_mapping` | object | 硬币案例配置 | **Ticket #5**：四个评价角色 → 程序里的变量名，见下 |
| `outputs` | list[str] | `[]` | **额外**要采集的控制变量（映射名之外的变量；去重追加） |
| `object_name` / `image_name` | str | `SelectedRegions` / `Image` | 参与几何比较的对象；**无论是否传都会并入 `capture_iconic`** |
| `golden` / `golden_path` | object / str | — | 独立 Golden（内联或文件）；都没有则为探索模式 |
| `max_runs` / `max_seconds` | int / float | 12 / 120 | 双预算：`max_runs` 是**候选调度门**，`max_seconds` 是**总时限硬截止**（覆盖正在执行的候选，见 §5.2）；超出的候选标 `not_run` |
| `timeout_seconds` | float | 30 | 单次运行超时（超时后 Worker 进程树被杀并自动重启）；受 `max_seconds` 压缩，见 §5.2 |
| `stop_on_pass` | bool | true | 命中 `pass` 后提前结束 |
| `iou_threshold` / `center_tolerance` | float | 0.5 / 3.0 | 匹配门槛 |
| `evidence_dir` | str | `tmp/m12-sweep` | 证据根目录（实际写入 `<dir>/<sweep_id>/`） |
| `include_overlay` | bool | true | 是否生成叠加证据图 |
| `input_paths` | list[str] | `[]` | **显式输入图**：参与运行前后 SHA-256 核对（T12-4） |
| `image_path` | str | — | **Ticket #3**：显式声明哪张输入图是 Golden 的来源原图；多图运行时必填，否则身份为 `unverified`（`ambiguous_inputs`） |
| `procedure` | str? | 文件 stem | **Ticket #6**：显式指定被调过程（与 `run_hdevelop` 同名同义）；`main` 即程序模式 |
| `parameters` | object? | `{}` | **Ticket #6**：**固定**控制输入，每个候选都送进 Procedure；与 `grid` 搜索名重名时直接拒绝（`parameter_conflict`，`field=grid.<名字>`），其余 `grid` 维度与固定值并存 |
| `iconic_inputs` | object? | `{}` | **Ticket #6**：**固定**图标输入 `{名称: 本机图像路径}`，直接送进 Procedure |
| `objectives` | list[object] | — | **Ticket #7**：显式评价目标（见上「显式评价目标」）；省略时沿用 `rank_key` 口径；与 Procedure 输入可同时使用 |

**Procedure 模式（Ticket #6）**：是否走 Procedure 执行路径由与 `run_hdevelop` 相同的
`targets_procedure` 判定（`.hdvp` 恒为 Procedure 模式；`.hdev` 只有显式给出非 `main`
的 `procedure` 才走 Procedure）。两种模式互斥，全部在启动 Worker 之前拒绝：

| `error.code` = `kind` | 触发条件 | `field` |
|---|---|---|
| `parameter_conflict` | 同一名字既在 `parameters`（固定值）又在 `grid`（搜索维度） | `grid.<名字>` |
| `base_constants_require_main` | Procedure 模式又传 `base_constants`（隔离副本改写只属于 main） | `base_constants` |
| `parameters_require_procedure` | main 模式传了 `parameters` | `parameters` |
| `iconic_inputs_require_procedure` | main 模式传了 `iconic_inputs` | `iconic_inputs` |
| `input_missing` | `iconic_inputs` 指向的文件不存在 | `iconic_inputs.<名字>` |
| `invalid_request` | grid 维度不是数字（如 `{"Offset": {"values": [[1, 2]]}}`） | 消息里定位 `grid[<名字>].values` |

> **`run_hdevelop` 侧的差异（如实披露）**：它在构造 `RunRequest` 时同样会拒绝缺图，但
> M9 起的既有出口把这类 `ContractError` 一律报成 `error.code = error.kind =
> invalid_argument`，**不**透出 `field`。本票按裁决保持该既有形状不变，因此同一缺图在
> `sweep_parameters` 是 `input_missing` + `field`，在 `run_hdevelop` 是 `invalid_argument`。

名称/类型/过程是否存在等**执行期**错误沿用单次运行的验证链（Worker 回执里的
`failure.kind` / `error_code` / 位置），本层不另造解释器。

Procedure 运行产出的对象引用在实验**之后**失效（`release_runtime_objects` 或 Worker
重启）时，`inspect_runtime`（含 MCP 与 stdio）如实给出 `status="expired"` 与
`reason="released"` / `"worker_restarted"`；`iconic_inputs` 仍只接受路径，本票不新增
对象引用输入。

#### 实验回执里的空间与证据字段（Ticket #10，预合 `a7c33f3`）

空间与证据相关字段的权威契约以 **§7.2「Ticket #10：空间拒绝与写入失败披露」** 为准
（入口差异与拒绝回执、`disk_space_insufficient` / `disk_space_unknown` 错误对象、
`status="rejected"` 回执、`space` / `budget.min_free_bytes`、
`evidence.artifacts_status`、`evidence_write` 与 `evidence_write_failed`）。
这些能力与本票的 Procedure 输入并存、互不覆盖；此处不再重复列字段，避免两份契约漂移。

Procedure 模式下候选
**不写隔离副本**（`constants_applied` 恒为空）；源脚本就是被调过程库本身，
`source_integrity` 与 `run.json` 的 `source_unchanged` 都是该文件的执行前后指纹。

#### 显式评价目标 `objectives`（Ticket #7）

`sweep_parameters` 与 `compare_runs` 共用同一份目标契约（`runtime/objectives.py`）。
请求字段 `objectives` 为**有序数组**，每个元素 `{metric, direction, threshold}`
**三字段均必填**：

| 字段 | 取值 | 说明 |
|---|---|---|
| `metric` | 14 项白名单之一（精确 snake_case，不做大小写/空白归一） | `count` / `area_min` / `area_max` / `area_mean` / `matched` / `error_count` / `min_iou` / `mean_iou` / `max_center_distance` / `missed` / `merged` / `split` / `shifted` / `false_positive` |
| `direction` | `maximize` / `minimize` | 精确取值 |
| `threshold` | 有限数字或显式 `null` | `null` 表示不设阈值（`met=null`） |

- 排序：按 `objectives` 顺序逐项比较（字典序），全部相等按稳定序号升序。
  `compare_runs` 的稳定序号是调用方 `run_ids` 的**每次出现位置**，无法加载的
  run 同样占位（`stable_index_status=unavailable`），重复 `run_id` 不去重。
- 阈值只产出 `selection.constraints[]`（`maximize` 为 `value >= threshold`，
  `minimize` 为 `value <= threshold`，**含相等**），**不参与排序**。
- 无效候选（任一已声明目标无法求值）整条排在有效候选之后，`invalid_reason.kind`
  取 `missing` / `wrong_type` / `non_finite` / `non_applicable` / `run_failed`，
  原值以 JSON 安全形状留存；全无效时 `best=null` 并给 `best_note`。
- 回执与落盘新增 `selection.objectives`（`mode` 为 `declared` / `legacy`）、
  `selection.ranking[]`（`rank` / `index` / `run_id` / `valid` / `sort_key` /
  `per_metric` / `invalid_reason`）、`selection.ranking_basis`、
  `selection.constraints`、`selection.objective_coverage`（未运行候选不进入排序）；
  `compare_runs` 另给 `selection.stable_index` / `best_index` / `best_run_id`。
- 省略 `objectives`（或传空数组）时走旧路径：sweep 的 `selection.best` 仍是既有
  `rank_key` 口径；compare 在 `selection.legacy` 里披露 `basis=rank_key` 与按同一
  口径选出的最优 run，`selection.ranking` 为空，不冒充目标排序。
- 非法声明（未知指标、缺字段、布尔/字符串/NaN/Inf/超出 float 范围的数值）返回
  `invalid_request`，未知指标附顶层 `allowed_metrics`（与 `inspect_runtime` 同形），
  且**不启动任何运行**；多个目标同时非法时按顺序只报第一条。
- 排名、约束与 Golden 正式精度**分别披露**：`selection.objective_precision_note`
  与 `selection.precision.affected_by_ranking=false` 明确「排序领先不构成正式空间
  精度结论」，正式精度仍由 `evaluate_against_golden` 与 ADR-0005 决定。

回执要点：

- 顶层 `mode`（`procedure` / `program`）、`procedure`（省略时为文件 stem，main 为
  `null`）、`parameters`、`iconic_inputs`：本次实际生效的执行模式与固定输入；
  main 模式下后三者如实为空而不是省略键（Ticket #6）。
- `entries[]`：每个候选一行（`candidate_index` / `parameters` / `effective_parameters` /
  `applied_iconic_inputs` / `failure_detail` / `run_id` /
  `status` / `exit_status` / `count` / `area_*` / `centers` / `image_sha256` /
  `verdict` / `verdict_reason` / `acceptance` / `golden_purpose` /
  `image_identity` / `identity` / `input_images` / `missing_review_fields` /
  `geometry` / `overlay` / `run_dir`）。Ticket #6 的三个字段：
  `effective_parameters` 是候选**真正送出**的控制输入（固定 `parameters` + 本候选
  grid 值；main 模式为 `{}`）；`applied_iconic_inputs` 原样来自 Worker 回执，证明
  图标输入已加载；`failure_detail` 在失败候选上保留 `kind` / `error_code` /
  `error_type` / `operator` / `procedure` / `body_line` / `physical_line` /
  `statement`（HALCON 不提供的项如实为 `null`，不编造位置），成功候选为 `null`；
  `identity` 为可诊断块（见上），
  `input_images` 是**按来源分级的观测输入清单**（path + sha256 + bytes + `source`）：
  只有 `source=iconic_input`（Worker 回执 `applied_iconic_inputs` 确认已加载的
  Procedure 图标输入）**且**执行前后指纹稳定才能支撑 `matched`；
  `source=static`（脚本 `read_image` 字面量，best_effort）与 `source=declared`
  （调用方声明）都不等于已读取，单凭它们只能得到 `unverified`
  （见上节 `declared_not_bound` / `input_not_bound`）；条目另带
  `sha256_before`（执行前指纹）与 `content_changed`（执行期间内容是否被改写）；
- `golden`：`{count, purpose, verified, verified_by, method, source_image_sha256,
  source_image_path, annotation_sha256, review_record, note, review,
  missing_review_fields}`——用途、审核证据与缺项一次说清；`source_image_path` /
  `annotation_sha256` / `review_record` 是 **Ticket #3** 追加的证据定位字段
  （来源原图路径、实际标注指纹、审核记录位置）；
- `golden_source`：`{path, sha256}` 或 `null`——本次实际读取的 Golden 文件及其
  字节指纹（内联 Golden 为 `null`），便于复查时定位到确切版本；
- `selection`：`basis` 为 `golden`（有审核依据）、`unverified`（声明 true 但证据
  不全）或 `exploration`；`acceptance` 取上表的四种值，与 `basis` **不是**一一对应
  （`basis=golden` 时可能是 `precision`，也可能是 `mechanism_test`）。整批结论
  不高于逐条判定：任一条目降级为 `unverified`，整批即为 `unverified`；没有条目
  取得可比较的几何结果时整批回落到 `exploration`；
  `best` 的排序键是「成功 → matched 多 → error 少 → min IoU 高 → mean IoU 高 →
  候选序号」，同分可复现；
- `summary.count_same_but_geometry_failed`：数量与 Golden 相同但判失败的候选序号，
  用来直接暴露「数量陷阱」；
- `summary.count_mismatched_candidates`：数量与 Golden 不同的候选（`count` /
  `golden_count` / `count_delta`）。**只披露不判定**：数量差本身既不构成通过也不
  构成失败；未审核 Golden 时判定降级为 `exploration`，但仍能看见「5 vs 16」这类
  数量差，不会被误读成「没比较」。判定仍由空间归因给出（`count_mismatches[]`
  的 `note` 按实际 `verdict` 分支生成，见 `compare_runs`）；
- `source_integrity`：`{before, after, unchanged, note}`，脚本与显式输入图的
  SHA-256 对照；
- `golden_evidence`：`{golden_file, golden_file_sha256, annotation_sha256,
  review_record, review_annotation_sha256, source_image_path, source_image_sha256}`——
  **Ticket #3** 的证据定位：一次评价能回指「审的是哪一份标注、记录在哪、来源原图是哪张」。
  `golden_source` 保持 `{path, sha256}` 形状不变（既有消费者不受影响）；
- `artifacts`：`{originals[], display[], derived[]}`，把证据按角色分三类：
  `originals` 是只读输入（脚本 / 显式输入 / 被认作来源原图的那张，带 `sha256`、
  `sha256_source=disk|run_inputs` 与 `source`——`source` 与 `input_images` 同口径，
  `declared` 的原图不得被引用成「已读取」）；`display` 是给人看的叠加图（**不是原图**，
  不得当作原图指纹引用）；`derived` 是本次计算产物（`sweep.json` / `sweep.csv` /
  `shapes.json`）；
- `identity`：整批身份汇总（见上）；
- `image_path`：本次显式声明的来源原图路径（未声明为 `null`）；
- `evidence`：`sweep.json` / `sweep.csv`（25 固定列，utf-8-sig）；Ticket #3 的
  `acceptance` 与 `image_identity` 两列**追加在末尾**，既有列的相对次序与位置
  不变，按列序号或固定前缀读 CSV 的消费方不受影响；叠加图路径与文件指纹统一由
  `artifacts.display` 给出，不再作为 `sweep.csv` 的列。

#### `compare_runs`

比较两个及以上 run 的分割轮廓。几何优先读 `<run_dir>/shapes.json`
（`sweep_parameters` 会落盘），否则在**当前** Worker 会话里实时抽取；引用跨进程
失效时返回 `geometry_unavailable` 并说明「请在同一会话重跑或改用
`sweep_parameters`」，不假装比较过。

| 输入 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `run_ids` | list[str] | — | 至少两个 run_id |
| `golden` / `golden_path` | object / str | — | 独立 Golden（内联或文件） |
| `image_path` | str | — | **Ticket #3**：与 `sweep_parameters` 同义的来源原图映射 |
| `object_name` / `image_name` | str | `SelectedRegions` / `Image` | 几何对象名 |
| `iou_threshold` / `center_tolerance` | float | 0.5 / 3.0 | 匹配门槛 |
| `evidence_dir` | str | — | 给出时把比较回执落盘为 JSON |
| `timeout_seconds` | float | 30 | 实时抽取几何的超时 |
| `objectives` | list[object] | — | **Ticket #7**：显式评价目标（见上「显式评价目标」）；省略时沿用 `rank_key` 口径 |

- `golden`：与 `sweep_parameters` 同结构的证据块（用途 / 审核证据 / 缺项）；
- `golden_source` / `golden_evidence`：与 `sweep_parameters` 完全相同的两块；
- `identity`：整批身份汇总（与 sweep 同一套规则、同一汇总口径）；身份冲突时顶层
  `ok=false` + `image_identity_conflict`，与 `sweep_parameters` 完全一致；
- `artifacts`：与 `sweep_parameters` 同结构的 `{originals[], display[], derived[]}`
  三分类（compare 不产叠加图，`display` 为空；`originals` 记录声明的来源原图、
  各 run 的输入图与 Golden 文件，`derived` 只登记**磁盘上确实存在**的落盘回执与
  `shapes.json`）。`originals` 里 `role=source_image` 的那一条：若该路径正是某个 run
  实际读过的输入，`source` / `sha256` 取**执行来源与执行指纹**（不是写死的
  `declared` / `disk`）；磁盘当前内容与执行指纹不同时，另给 `disk_sha256` 与 `note`。
  `derived` 中 `role=compare_json` 的 `sha256` 恒为 `null`——它描述文件自身摘要，
  写盘前无法得知；文件的实际 SHA-256 由外部字段 `evidence.sha256` 回传。因此
  `artifacts` 在磁盘与内存中逐字段相同，只有 `evidence.sha256` 是写盘后才有的外部字段；
- `runs[]`：每个 run 的 `run_id` / `status` / `count` / `geometry_source` /
  `image_sha256` / `script_sha256`（保留运行标识与原图指纹）；**Ticket #5** 追加
  `output_mapping`（该 run 被读取时实际生效的映射；旧记录没有映射时为硬币案例配置）
  与 `output_diagnostic`（软缺失诊断，例如只采集了 `count` 而没有逐对象数组）；
  **Ticket #6** 再追加 `mode` / `procedure` / `parameters` / `iconic_inputs`——
  该 run 的执行模式与 Procedure 固定输入（取自 `run.json` 的 `request`）。旧记录
  没有 `procedure` 时为 `null`：旧 run 可能显式调用了非 stem 的过程名，compare
  **不**用脚本 stem 反推执行事实。run 不存在或记录损坏时四者同样给
  `null` / 空对象，调用方按统一形状读 `runs[]`；
- `verdicts[]`：每个 run 的 `verdict` / `acceptance` / `image_identity` /
  `identity` / `count_matches` / `count_delta` / `geometry`；`summary.acceptance`
  给出整批的结论性质；
- `count_only_trap[]`：**数量与 Golden 相同但空间判定失败**的 run（含 `label`、
  `run_id`、`count`、`message`）；
- `count_mismatches[]`：**数量与 Golden 不同**的 run（含 `count` / `golden_count` /
  `count_delta` / `verdict` / `note`）。这条字段只负责披露「确实比较过、差了几个」，
  避免被误读成「没比」；数量差**本身不构成判定**。`note` 按该 run 的**实际
  `verdict`** 生成，并**原样附上该 run 自己的判定理由**（`判定理由：<reason>`）：

  | `verdict` | `note` 的判定部分 |
  | --- | --- |
  | `geometry_failed` | 已按空间归因升级为 `geometry_failed`，数量差只是同一事实的另一种呈现 |
  | `not_evaluated` | 判定为 `not_evaluated`，数量差本身不构成通过或失败；真实降级原因见所附 `reason` |
  | 其它（含未来新增） | 点名该 verdict，并说明数量差本身不构成通过或失败 |

  `pass` 不会出现在这里：判定为 `pass` 要求 `count == golden_count`，此时
  `count_delta` 为 0，该 run 不进 `count_mismatches[]`。

  `not_evaluated` 有七种来源——无检测结果、无 Golden、无 Region 几何、Golden 未标记
  `verified`、审核证据不完整、`purpose=candidate`、图像身份缺失或冲突。文案**不概括
  这些来源**，而是直接复用该 run 的 `reason`，因此「身份缺失」「候选用途」「无几何」
  等情形都不会被误写成「Golden 未审核」。Ticket #4 前该文案是硬编码的一句
  「Golden 未审核时判定不升级」，在已审核 Golden 下与判定自相矛盾；
- `comparisons[]`：两两 `diff_shapes`（`available=false` 表示缺几何，不是「一致」）。
- **按侧去重，两侧都完整**：`matched` / `merged` / `split` / `shifted` /
  `false_positive` / `missed` 六个桶合起来，必须让**每一个预测对象**与**每一个
  Golden 对象**各出现且仅出现一次。

  一个配对因中心超容差降级为 `shifted` 时，若它的**任一侧**已被更具体的
  `split` / `merged` 认领，该条位移项被丢弃（避免同一缺陷重复计数），未被认领的
  **另一侧**则按下表补齐，两侧因此都完整：

  | 场景 | 丢弃 `shifted` 后 |
  | --- | --- |
  | 预测侧被 `split`/`merged` 认领，Golden 侧未被认领 | 该 Golden 补进 `missed` |
  | Golden 侧被 `split`/`merged` 认领，预测侧未被认领 | 该预测对象补进 `false_positive` |
  | 两侧都被认领 | 不再补记（两侧各有归属） |

  `geometry.attribution_note` 写明丢弃了几条位移项（文案只给数量，不区分是哪一侧，
  两侧的实际归属请看 `false_positive` / `missed` 两个桶）。

  Ticket #4 修复前有两个对称缺陷：只按预测侧去重时，被 `split` / `merged` 认领的
  配对会让对应 Golden 从所有桶消失（Golden 侧归因遗漏、`error_count` 少记）；
  在低 `iou_threshold` 下同一 Golden 还可能同时出现在 `merged` 与 `shifted` 中
  （Golden 侧重复）。现已改为两侧独立归因。

  > 明细完整性：六个桶的计数与明细都是全量，**不做截断**。每个桶的条目都归属
  > 某一侧的对象，单桶条目数因此不超过单侧对象数（`matches` / `shifted` ≤
  > min(预测, Golden)，`merged` / `false_positive` ≤ 预测数，`split` / `missed`
  > ≤ Golden 数），而两侧各自受 `MAX_SHAPES=512` 约束，所以「逐项可核对」在
  > 对象上限内始终成立。Ticket #4 前明细按 `MAX_DIFF_DETAILS=32` 静默截断
  > （33 枚 Golden 对 1 个预测时 `missed` 只回显 index 1..32，第 33 枚在任何桶
  > 里都看不到），现已取消该上限。
  >
  > 上限的三处落点：Golden 侧 `golden_from_dict` 校验后抛 `golden_invalid`；
  > 预测侧实时抽取由 `experiment.extract_shapes` 抛 `too_many_objects`；
  > **`compare_runs` 读取落盘 `shapes.json` 时由 `_load_run_geometry` 同样校验**
  > （超限 run 进 `unavailable_runs[]`，`error.code == error.kind ==
  > "too_many_objects"`，其余 run 继续比较）。第三处是本票补上的：`shapes.json`
  > 由外部写入，`shapes_from_payload` 不做数量校验，此前超限 run 会被原样接受
  > 并全量回显。

#### `build_golden`

用**独立于被测脚本**的管线生成候选 Golden：
`median_image(circle) → dyn_threshold('dark') → fill_up → connection →
select_shape(area)`。参数 `background_mask` / `offset` / `min_area` / `max_area`
可控；`output_path` 给出时落盘 JSON（含 `source_image_path` 与
`source_image_sha256`），供 `golden_path` 复用。

**Ticket #3**：写出的 Golden 一律记录生成时的原图路径与指纹；后续把它交给
`sweep_parameters` / `compare_runs` 时，若该路径的磁盘内容已被替换，评价会以
`golden_source_replaced` 结构化拒绝，而不是拿着旧审核结论去评新图。

**`mark_verified` 默认 false**：未标 `verified` 的 Golden 只让判定降级为
`not_evaluated / exploration`，不产生「精度验收 PASS」。只有人工或独立验收方审核后
才应置 true。

**不自我认证**（Ticket #2）：`mark_verified=true` 必须同时传
`review={reviewer, reviewed_at, method, annotation_sha256}`（`purpose=formal_review`
时再加 `record`），缺任一项返回 `golden_review_incomplete`
（`error.missing_review_fields` 列出缺项）并且**不写任何文件**。
`review.annotation_sha256` 与实际 `shapes` 不符返回 `golden_review_mismatch`。
`verified_by` 仍可给，缺省时取 `review.reviewer`；若给了却与 `review.reviewer`
不一致，返回 `golden_invalid`（`field=verified_by`），不静默二选一。

回执里 **`image_sha256` 是输入图指纹**、**`golden_sha256`/`golden_file` 是落盘
Golden 文件的指纹与路径**（未给 `output_path` 时为 `null`）——两者不可混用，
报告引用 Golden 时必须用后者。回执另含 `purpose`、`review`、`verification_note`，
说明这份 Golden 的用途与结论条件。

#### `kind="experiment"` 作业与证据落盘

三个工具都通过 `RuntimeController.experiment(action, payload, run_id=...)` 派发
`kind="experiment"` 作业（action = `shapes` / `overlay` / `golden`）。
生命周期与 M10 一致：对象引用只在创建它的 Worker 进程内有效，
Worker 重启/释放/逐出后返回 `object_expired`。作业目录：

- 有 `run_id`：`<run_dir>/experiments/<job_id>/`
- 无 `run_id`（Golden）：`<work_dir>/scratch/<job_id>/`

作业类型不执行 HDevEngine，只读已捕获对象或独立读图。

#### 错误字段：`error.code` 与 `error.kind` 的实际覆盖范围

历史原因，工具层用 `error.code`、实验/运行层用 `error.kind`。**字段是否同值取决于
失败发生在哪一层，而不是取决于哪个工具**：

| 失败层级 | 回执字段 | 覆盖范围 |
| --- | --- | --- |
| 工具层前置校验（`runtime/tools.py::_error`） | `code` + `kind`（同值） | **全部 11 个 Runtime 工具** |
| 实验层（`runtime/sweep.py::_error_payload`） | `code` + `kind`（同值） | M12 三工具的下层错误 |
| 深层 Worker / inspect / view 回传 | 仅 `kind` | M9–M11 的执行与对象检查路径 |

**工具层前置校验是双字段的，M9–M11 同样如此。** 参数为空、`mode` / `detail` /
`channel` 取值非法、`iou_threshold` 越界、`golden_path` 不存在等请求级拒绝都发生在
进入 Worker 之前，统一由工具层 `_error` 产出，`code` 与 `kind` 同值。调用方在
**任何工具**的请求级错误上都可以任选其一读取。

**深层回传仍是 kind-only。** 真正的执行失败与对象检查失败由 Worker 进程回报，
经 `controller.py` / `inspector.py` 原样上抛，只带 `kind`：

| 深层来源 | 示例 `kind` | 字段 |
| --- | --- | --- |
| `run_hdevelop` / `validate_hdevelop` 执行失败 | `program_missing` / `program_format` / `license` / `cwd_dependent_path` | 仅 `kind`（`failure.kind`） |
| `inspect_runtime` 对象检查 | `object_not_found` / `cross_run_reference` / `object_expired` | 仅 `kind` |
| `open_view` / `update_view` / `capture_view` 深层回传 | `view_expired` / `view_not_found` | 仅 `kind` |

**M12 三工具的传播**：`sweep_parameters` / `compare_runs` / `build_golden` 的请求级
拒绝、实验层错误，以及实验层自己构造的 run 级错误（`unavailable_runs[]` 里的
`run_invalid` / `run_not_found`，经 `sweep.py::_error_payload`）**都是双字段**。
只有真正由 Worker / `controller.inspect` / `controller.view` 原样上抛的深层失败
才沿用上表的 kind-only 形状（例如 `inspect_runtime` 的对象名不存在、
`capture_view` 的 view 不存在）。

因此调用方的稳妥读法是：**先读 `kind`（全部路径都有），需要时再读 `code` 作为
请求级错误的同义字段**。统一两套字段名不在本阶段范围内（Ticket #4 只把文档收敛到
实际分层，未改动深层错误构造，也未引入全局错误架构）。

### 2.10 `run_hdevelop(observe=...)`（M13 / #34）

给已有的 `run_hdevelop` 加一个**可选**的 `observe` 对象：一次 HDevelop 执行之后，
在同一次调用里拿到指定 Image/Region/XLD 的真实统计，并可拿到诊断叠加图。
`observe` 是**参数**，不是新工具；省略时 `run_hdevelop` 的参数表、返回结构与
文本内容逐字不变。

| `observe` 字段 | 类型 | 说明 |
| --- | --- | --- |
| `image` | str? | 要作为背景/统计源的 Image 变量名 |
| `regions` | str? | Region 变量名（多对象时逐个统计） |
| `xld` | str? | XLD 变量名 |
| `metrics` | str[]? | Region：`count/area/center/bbox/...`；XLD：`count/length/bbox/...`（上限 32） |
| `region_stats` | str[]? | Region×Image 灰度统计指标（需同时给 `image` 与 `regions`） |
| `channel` | int/str? | 多通道图像的通道选择 |
| `domain_policy` | str | 默认 `intersection`；可选 `region_only` |
| `detail` / `limit` / `offset` / `max_bytes` / `time_budget_ms` | | 与 `inspect_runtime` 同名参数同义 |
| `preview` | bool | 默认 false；true 时生成诊断叠加图并返回真实 PNG |
| `layers` | object? | 图层开关（`regions` / `xld` / `indices` / `alpha` 等）；**不得**自带 `region_ref`/`xld_ref` |
| `viewport_width` / `viewport_height` / `zoom` | | 与 Viewport 同名参数同义 |

约束：至少给 `image` / `regions` / `xld` 之一；`metrics` 需要 `regions` 或 `xld`；
`region_stats` 需要 `image` + `regions`；未知字段、非法变量名、超限一律在**执行前**
拒绝（`invalid_request` / `invalid_argument` / `unsupported_metric`），不会先跑一遍。

**执行前捕获计划**。`observe` 声明的变量与显式 `capture_iconic` 合并去重后一起
下发，所以脚本**只执行一次**，不存在「事后重跑补捕获」。响应里带
`capture_plan{iconic, control, from_observe, explicit_iconic, deduped, note}`。

**状态分离**。执行结论保持 `ok` / `status` / `exit_status` / `failure` 的真实语义，
观察结果单独放在 `observation`：

| `observation.status` | 含义 |
| --- | --- |
| `ok` | 所有请求项都成功 |
| `partial` | 部分项成功（成功项的结果仍然保留） |
| `failed` | 所有已执行项都失败（`errors[]` 逐项给 `item`/`kind`/`message`） |
| `skipped` | 观察整体没有执行：执行未成功（`reason="execution_failed"`），或取消导致一项都没跑成（`reason="cancelled"`） |

**取消**。观察阶段同样会阻塞在 Worker 上，因此 `cancel_event` 会透传给每个
`inspect` / `view` 作业。取消置位后：

- 不再发起剩余的观察项；
- 未执行的项列进 `observation.not_run[]`，既不计入 `succeeded[]` 也不计入 `failed[]`；
- 状态按已有结果收敛（有成功项 → `partial`；一项都没跑成 → `failed`），
  并写 `reason="cancelled"`。

> 未发生取消时 `not_run` 不出现，返回结构与旧契约逐字一致。

`observation` 还带 `results{}`、`succeeded[]`、`failed[]`、`run_id`、`worker_epoch`、
`single_execution.hdevelop_runs=1`、`timing{execution_ms, regions_ms, xld_ms,
region_stats_ms, preview_ms, observation_ms}`。统计/绘图耗时与算法执行耗时分开披露。

> **`acceptance` 恒为 `not_evaluated`**。执行成功、观察成功、叠加图好看都不等于
> 算法正确；精度需独立 Golden 验收（见 M12 的 `compare_runs`）。

**返回形态**：`preview` 成功时 MCP 响应是 `[文本 JSON, 图片内容]`；预览失败或
未开启时仍是一段 JSON 文本（与旧接口一致），失败原因在 `observation.results.preview.error`。
两种形态的 `structuredContent` 都是 `{"result": <同一段文本>}`，与省略 `observe`
时逐字一致——图片只走内容块，不参与结构化输出。

示例（一次调用取 16 枚 Region 统计 + 叠加图）：

```json
{
  "path": "D:/work/detect_coins.hdev",
  "observe": {
    "image": "Image",
    "regions": "SelectedRegions",
    "metrics": ["count", "area", "center"],
    "preview": true,
    "viewport_width": 300,
    "viewport_height": 300
  }
}
```

```json
{
  "path": "D:/work/detect_coins.hdev",
  "capture_iconic": ["Image"],
  "observe": {
    "image": "Image",
    "regions": "SelectedRegions",
    "region_stats": ["mean", "stddev"],
    "metrics": ["count"]
  }
}
```

## 3. 状态与退出码（四种「非成功」必须可区分）

| status | exit_status | 含义 |
| --- | --- | --- |
| `ok` | 0 | HALCON 执行完成 |
| `failed` | 1 | HALCON 报错（见 `failure.kind`） |
| `timeout` | 124 | 超过 `timeout_seconds`，Worker 进程树被强制结束 |
| `cancelled` | 130 | 调用方取消（`cancel_event`），Worker 进程树被强制结束 |
| `worker_crashed` | -1 | Worker 未给出完成标记就退出，或结果文件缺失/损坏 |
| `rejected` | 1 | 启动前被拒绝（如找不到解释器或文件不可访问） |

## 4. 失败归因 `failure.kind`

| kind | 触发（本机实测） | 结构化字段 |
| --- | --- | --- |
| `package_missing` | 官方顶层 `halcon` 绑定缺失 | — |
| `internal_dependency_missing` | 本项目 `halcon_mcp` 或其子模块缺失 | `detail` 标明内部依赖 |
| `library_missing` | PATH 无 HALCON DLL | — |
| `version_mismatch` | 绑定与库版本不匹配 | — |
| `license` | 授权失败 / 错误码 2106 | `error_code` |
| `program_missing` | 文件不存在（绝对路径） | `error_code=4` |
| `cwd_dependent_path` | **N2**：相对路径 + CWD 被 HALCON 改变 | `error_code=4` |
| `program_format` | 非 XML（纯文本改名） | `error_code=4` |
| `program_syntax` | `invalid program line(s): N[, M...]` | `body_line` / `physical_line` / `errors[]` |
| `input_missing` | `read_image` 找不到文件 → `#5200` | `error_code=5200` |
| `input_not_initialized` | iconic 输入未赋值 | `error_code=21060` |
| `variable_not_found` | 按名/按序号读不到变量 | `error_code=4` |
| `param_not_found` | Procedure 没有该输入/输出参数 | `error_code=4` |
| `operator_param` | 算子参数类型/取值错 | `error_code` 1200–1399 或 3022（Gauss 核尺寸非法） |
| `dev_operator` | `dev_*` 替代实现失败（`#5`） | `error_code=5` |
| `native_crash` | 失败后读 iconic 触发访问违例 | — |
| `timeout` / `cancelled` | 见 §3 | `process_alive=false` |
| `unknown` | 未归类 | 原样保留 `message` |

### 错误位置语义（重要）

`failure.body_line` 是 **procedure body 的直接子节点序号（从 1 起，含 `<c>` 注释）**，
与 HALCON 自己报的 `line: N` 一致；`failure.physical_line` 是该节点在 XML 文件里的
物理行号，可直接按行打开。本机实测：`detect_coins.hdev` 的 64 号节点正是循环体内的
`set_tposition`；在 3 条语句前加 1 条注释后，语法错误从 3 变为 4。

#### 多错误诊断 `failure.errors[]`（Ticket #38，新增）

HDevEngine 可能一次报出多个坏行（复数形态），例如 #36 实物的
`invalid program lines: 44, 42, 45, 43`。**旧标量字段逐字保留**（只映射 HALCON 报的
**第一条**），新增 `failure.errors[]` 逐条给出全部位置：

| 字段 | 含义 |
| --- | --- |
| `index` | 从 1 起，等于 HALCON 报出顺序 |
| `body_line` | 该错误行的 body 直接子节点序号 |
| `body_line_scheme` | 恒为 `procedure_body_node_index` |
| `procedure` | 该行所属 Procedure（HALCON 给不出且文件有多个时见下） |
| `physical_line` | 该节点在**实际执行文件**里的物理行 |
| `statement` | 解码 XML 转义后的 HDevelop 语句（上限 200 字符） |
| `statement_truncated` | 语句是否被截断 |
| `resolved` | 是否已准确映射到某个节点 |
| `reason` | `resolved=false` 时的原因：`no_line_in_message` / `xml_unparsable` / `procedure_ambiguous` / `procedure_not_found` / `line_out_of_range` / `diagnostic_failed` |
| `candidate_procedures` | `procedure_ambiguous` 时的候选 Procedure 名 |

`failure.errors_meta` 披露限额与去重：`reported` / `kept` / `truncated` / `dropped` /
`limit`（=16）/ `duplicates_removed` / `raw_entries`。重复行号去重，超长显式截断，
**顺序永远保持 HALCON 原样**（不排序）。**无法确认位置时返回 `resolved=false` 与
`reason`，绝不猜测附近的 `dev_*` 调用**。

`failure.location_source` 给出来源归属：`executed_file`（HALCON 报的行号首先对应
这份文件）、`original_file`、`isolated_copy` / `constants_rewritten`、
`original_matches_executed`（仅当隔离副本与原件 procedure/body 节点结构一致时为
`true`，此时同一 `physical_line` 也适用于原件）。用户原件 SHA-256 始终不变。

`validate_hdevelop` 与 `run_hdevelop` 输出**同一套** `errors[]`；`sweep_parameters`
的 `failure_detail` 同步带上 `errors` / `errors_meta` / `location_source`。

#### 主错误保全与诊断降级（Issue #46）

HALCON 主异常优先写入 `failure.message/error_type/error_code`，可确认的算子、
Procedure 与 body 行号分别保留。源码导入或位置诊断本身抛出异常时，位置标为
`resolved=false`；`errors_meta.diagnostic_status="degraded"` 和
`errors_meta.diagnostics[]` 记录二级异常的 `stage/error_type/message`，导入失败时
另附 `module`。诊断消息上限 500 字符，并用 `message_truncated` 披露截断。
普通 `gauss_filter` 非法核尺寸仍返回 HALCON #3022 及其原文，附加诊断失败不覆盖
主异常。归因、算子提取和位置诊断分别降级，全程保持单次执行。

超长主错误 `message/detail` 各限 4000 字符，内部失败的 traceback 限 2000 字符；
截断写入 `errors_meta.text_limits`，逐字段提供 `truncated/original_chars/kept_chars/limit`。
错误码与位置先从完整原消息提取，再限制返回文本；普通错误保留原有字段形状。

### 4.1 M10 新增的拒绝/失效归因

| kind | 触发 |
| --- | --- |
| `object_not_found` | 该 run 里没有这个对象/变量名（带 `available[]`） |
| `object_expired` | 引用已失效（带 `reason`：`released` / `evicted` / `worker_restarted` / `not_in_worker`） |
| `cross_run_reference` | `object_ref` 前缀指向另一个 run |
| `type_mismatch` | `object_type` 与对象实际类型不符（带 `allowed_metrics`） |
| `unsupported_metric` | 该指标不适用于该对象类型/该统计模式（带 `allowed_metrics`） |
| `image_required` | 灰度统计缺 `image_ref` |
| `channel_required` | 多通道图像未指定 `channel` |
| `invalid_channel` | 通道号越界 |
| `pixel_out_of_range` | 采样坐标超出图像尺寸 |
| `object_index_out_of_range` | `object_indices` 超出对象个数 |

## 5. 超时、取消、重启与清理

### 5.1 取消传递、断连检测与清理上限（Ticket #8）

**连接与实验归属**。每次 stdio 连接由服务端分配一个 `connection_id`；每次工具调用
（`run_hdevelop` / `validate_hdevelop` / `inspect_runtime` / `release_runtime_objects` /
`sweep_parameters` / `compare_runs` / `build_golden`）登记为一条实验记录，含
`connection_id`、`experiment_id`、`kind`、`status`、`worker_pid`、`stop`、`cleanup`。
归属表落在 `<runs_dir>/../ownership.json`，**落盘**，连接断开后仍可复查。
读取方式：`get_experiment_status`（`include_history=true` 时带历史）。
归属记录的 `failure` 是可选字段：没有失败时为 `null`；执行路径以异常结束时写入
`{"exception_type": <异常类名>, "message": <原文>}`（不据此推断终态）。取消/断连与
异常同时发生时，`stop` 记中断来源、`failure` 记异常来源，两者互不覆盖；失败明细与
终态分开写入，不改写 `status`/`stop`。工具回执里已有结构化 `failure` 时原样转存。
`schema_version` 仍为 1；缺少该键的旧归属表照常读取（按 `null` 处理）。

**取消来源必须分开披露**：`stop.kind` 取 `client_cancel`（`notifications/cancelled`）、
`disconnect`（连接结束）或 sweep 的 `budget` / `passed`；单次运行超时由工具回执的
`status="timeout"`（退出码 124）与 `failure.kind="timeout"` 表达，Worker 异常由
`status="worker_crashed"` 表达。归属记录中 `finish` 写入的终态来自工具结果摘要。

**可测上限**（保守值，超时即视为未达标）：

| 项 | 上限 | 常量 |
| --- | --- | --- |
| 取消信号从收到到被 Worker 观察到 | 250 ms | `CANCEL_DETECTION_MAX_MS` |
| 单次实验清理（结束进程树） | 15 s | `CLEANUP_MAX_SECONDS` |
| 同一连接全部实验的清理扫尾 | 60 s | `CLEANUP_MAX_SWEEP_SECONDS` |
| 断连检测（读到 EOF 到开始清理） | 5 s | `DISCONNECT_DETECTION_MAX_SECONDS` |

**断连的两条可观测路径**：①stdin 读到 EOF（客户端关闭写端或进程消失）；
②客户端不再读 stdout、服务端写回执失败导致读循环退出。只关闭读端而服务端尚未
写任何内容时，服务端侧**没有**可观测事件，该阶段的检测不作承诺。

**本地历史读取**：断连/取消后，新连接可用 `get_experiment_status` 读到旧实验的
终态、中断原因、已完成结果摘要与清理证据；旧的对象引用在 Worker 重启后按既有
失效原因（如 `worker_restarted`）披露。

- Worker 是**独立进程**（`CREATE_NEW_PROCESS_GROUP`）。超时/取消时用
  `taskkill /F /T` 结束**整棵进程树**（`Popen.kill()` 只杀直接子进程）。
- 被杀的 Worker 句柄立即丢弃；下一次运行自动拉起新进程，并累加
  `worker.restarts`。
- `RuntimeController.close()` 先关 stdin 让 Worker 自然退出，超时不退再杀树。
- 会话内串行执行：HDevEngine 配置是**进程级 singleton**（M8 T8-4），并发执行
  无法保证互不干扰。

### 5.2 单次参数实验总时限硬截止（Ticket #9）

`sweep_parameters` 的 `max_seconds` 是**总时限硬截止**，不是「候选之间的软检查」：
预算到达时**正在执行的候选被中止**，后续候选不再调度，已取得的结果照常保存。
`max_runs` 只是**候选调度门**，不得掩盖运行中的总截止。

**单一绝对截止**。起算点是 `run_sweep` 入口的单调时钟读数，早于网格展开、Golden
解析、空间检查与证据目录创建——准备阶段同样消耗总预算。整个实验只有一个
`deadline_at = started + max_seconds`，它贯穿：

| 阶段 | 如何受约束 |
| --- | --- |
| 准备（网格展开、Golden 解析、空间检查、建目录） | 由截止前置检查拦截；耗尽即不派新候选 |
| 候选执行（含 Controller 的脚本读取、哈希、隔离改写、`ensure_worker`） | `RunRequest.deadline_at` 传到 `_dispatch`，**阻塞等待前**按剩余预算重新压缩超时 |
| 几何提取 | 同一绝对截止压缩子作业超时；耗尽则不再派作业 |
| 叠加图渲染 | 同上；叠加图是证据材料，失败不影响已取得的几何与判定 |

子操作因此**不会各自重新获得一份完整预算**。

**生效值**。工具层把 `max_seconds` 收窄到 `[1.0, MAX_SWEEP_SECONDS]`（与 `max_runs`
的 `[1, MAX_SWEEP_RUNS]` 同形），因此请求 `0.5` 真正生效的是 `1.0`。回执
`budget.max_seconds` 写的是**生效值**，判定与复现都以它为准，不以请求值为准。

**检测与清理上限**（保守值，超时即视为未达标）：

| 项 | 上限 | 常量 |
| --- | --- | --- |
| 总截止检测（Worker 内执行段） | 250 ms | `DEADLINE_DETECTION_MAX_MS` |
| 结束整棵 Worker 进程树 | 15 s | `CLEANUP_MAX_SECONDS` |

检测实现方式是把剩余预算压进子作业的 `timeout_seconds`，控制器按 50 ms 轮询后
超时并杀树。该 250 ms **只覆盖 Worker 内执行段**；纯本地的准备与评价步骤由截止
前置检查拦截，不承诺 250 ms——这一点在回执里如实披露，不夸大。

**回执字段**。条目级 `entries[].deadline`：

| 字段 | 含义 |
| --- | --- |
| `kind` | 恒为 `"total_budget"` |
| `clamped` | 生效超时是否被总预算压缩（`effective < configured`） |
| `configured_timeout_seconds` / `effective_timeout_seconds` | 配置守卫值与真正生效值（取控制器**阻塞等待前重算**的那个值：准备阶段同样消耗总预算） |
| `effective_source` | 这组数字的来源：`controller`（控制器阻塞等待前重算，含准备阶段消耗）、`controller_partial`（控制器**只**回报了生效值、没回报剩余量）或 `dispatch`（控制器完全未回报时的回落，只含派发前的值） |
| `remaining_seconds_at_start` | 与 `effective_timeout_seconds` **同一时刻、同一来源**的剩余总预算（**不小于 0**）；剩余量确实未知时为 `null` |
| `remaining_overdraft_seconds` | 已透支的预算（`remaining` 为负时的绝对值），未透支时为 0；剩余量未知时为 `null` |
| `remaining_source` | 剩余量的来源：与 `effective_source` 同源时为 `controller` / `dispatch`；剩余量未知时恒为 `unknown` |
| `detection_max_ms` | 检测上限 |
| `expired` | 本次候选是否**因总截止**被中止 |
| `phase` | 截止到达的阶段：`candidate_run` / `shape_extraction` / `overlay` / `preparation`（未触发时不出现） |
| `detection` | 检测时延实测（**仅在本次候选因总截止被中止且确实进入等待段时**出现，见下） |

**部分回报（旧 Controller 兼容）**。控制器只回报 `effective_timeout_seconds`、
缺 `remaining_seconds_before_wait` 时，已拿到的生效值**保留**（它确实是控制器
用于阻塞等待的那个数），`effective_source="controller_partial"`，
`remaining_seconds_at_start` / `remaining_overdraft_seconds` 报 `null`，
`remaining_source="unknown"`。不拿派发前的旧剩余冒充，否则会出现「已压到 20s、
却报还剩 40s」这种自相矛盾的数字。`clamped` 与 `expired` 仍按保留下来的生效值
判定，因此不会因为剩余未知而退回「用户单次超时」。

被拒绝的候选（`status="rejected"`）同样带一个与正常条目同形的 `deadline` 块。
两种情形要分开读：

- **参数非法**（`RunRequest` 构造即拒）：`expired=false`——它没有运行，也谈不上
  被总截止中止。
- **控制器侧拒绝且准备阶段已越过总截止**（`ensure_worker` 早退）：条目仍是
  `rejected`、原启动失败原因与 `error.kind` 原样保留（不伪造成 `timeout`、
  不谎称杀过进程树），但 `expired=true`、`phase="preparation"`，剩余量按控制器
  回报的读数报（通常 `remaining_seconds_at_start=0.0` 且透支量 > 0）。真相是
  「预算在拉起 Worker 之前就花完了」，而不是「参数写错」。

`entries[].deadline.detection` 用**等待事件**算检测时延，不用总耗时反推：

| 字段 | 含义 |
| --- | --- |
| `clock` | 恒为 `"time.monotonic"`，与 `deadline_at` 同一坐标系 |
| `deadline_at_monotonic` / `wait_started_at_monotonic` / `wait_ended_at_monotonic` | 绝对截止、等待开始与等待结束的单调时刻 |
| `detection_phase` | `wait`（截止落在等待段，时延可比 250 ms）或 `preparation`（准备阶段就已越过截止） |
| `detection_latency_ms` | `wait_ended − deadline_at`，即检测时延；`detection_phase="preparation"` 时为 `null` |
| `wait_elapsed_seconds` | 整个等待段耗时（生效超时 + 超出量） |
| `post_wait_ms` | 等待之后的收尾耗时（读结果、杀进程树、排空输出），**不计入**检测时延 |
| `detection_max_ms` | 检测上限 |

`worker.kill` 另记 `started_at_monotonic` / `ended_at_monotonic`，用于核对清理耗时。
`duration_ms` 覆盖整个派发过程（等待 + 收尾），因此**不能**用来反推检测时延。

`detection` **只对因总截止被中止的条目出现**。正常跑完的候选同样有等待事件，
但那时 `wait_ended` 早于 `deadline_at`，若照样输出就会得到负的
`detection_latency_ms`（真实证据里出现过 −118578 ms），消费者按字段名理解必然
误读成「提前检测」。需要判断「预算还剩多少」请看 `remaining_seconds_at_start`。

截止在**准备阶段**就已越过（读脚本、算哈希、拉起 Worker 花掉的预算）时，
`wait_started_at_monotonic >= deadline_at_monotonic`，此时 `wait_ended − deadline_at`
量到的是准备超出的那段时间（实测可达 3050 ms），与 250 ms 上限不可比。
这种情形标 `detection_phase="preparation"` 并把 `detection_latency_ms` 置 `null`，
不披露一个看着像违规的假数字；`wait_started_at_monotonic` 一并给出，消费者可自证。

整批级 `budget.deadline` 记录时钟实现（`time.monotonic`）、起止单调时刻、
`max_seconds`（配置守卫值）、`deadline_reached`（是否真的到达过）与
`candidates_cut_by_deadline[]`。**配置守卫值与实测值分开写**：
`budget.max_seconds` 是配置值，`budget.elapsed_seconds` 是实测经过时间。

**历史读取**（`get_experiment_status(include_history=true)`）的 `result` 摘要同样
带 `entries[]`（逐条 `candidate_index`/`status`/`run_id`/`deadline`）与
`budget`（含 `deadline`）。只存 `candidates_not_run` 与 `stop` 会让断连/取消之后
读不到「哪条候选被截、到达在哪个阶段、检测时延多少」。摘要里的条目级 `deadline`
是同一块的精简副本（判定字段 + `detection`），**含 `remaining_source`**：
`remaining_seconds_at_start=null` 因此能与「旧记录没这个字段」区分开。

叠加图因总截止被跳过时，`overlay.error.kind` 取既有词表里的 `"timeout"`，
另用 `overlay.skipped="total_budget"` 说明是哪类预算；不新增错误取值。

**三个到达位置**。总截止可能落在候选**内部**（执行 / 几何 / 叠加图，此时该候选
带 `deadline.expired=true` 与 `deadline.phase`），也可能落在候选**之间**（循环顶部
检查发现预算已耗尽，此时没有任何候选被中止，后续候选全部标 `not_run`），还可能
落在候选的**准备阶段**（拉起 Worker 之前预算就花完，该候选根本没执行）。三者
都以 `stop.kind="budget"`、`stop.detail.budget="max_seconds"` 归因，靠
`stop.detail.trigger` 分辨：

| `stop.detail.trigger` | 含义 | 该候选条目 |
| --- | --- | --- |
| `deadline_mid_candidate` | 截止落在候选内部：执行段 | `status="timeout"`、`deadline.phase="candidate_run"`、`deadline.expired=true` |
| 同上 | 截止落在候选内部：几何 / 叠加图（执行已完成） | `status="ok"`、`deadline.phase="shape_extraction"` / `"overlay"`、`deadline.expired=true`——结果照常保留，截止原因仍写在条目上 |
| `deadline_during_preparation` | 截止落在准备阶段，Worker 未拉起 | `status="rejected"` + 原启动失败原因、`deadline.expired=true`、`deadline.phase="preparation"` |
| 不出现该键 | 截止落在候选之间 | 无候选被中止，后续候选标 `not_run` |

`stop.detail.phase` 与条目级 `deadline.phase` 同值，便于不必回查条目就能判断
「这次到底是截断了一个跑着的候选、还是它根本没开始跑」。

**顶层 `status` 不随截止改写**：它描述的是「这次 sweep 调用本身走完了」，不是
「有没有候选被截止」。准备阶段截止的批次顶层仍是 `status="ok"`，但
`stopped_early=true`、`stop.kind="budget"`、`stop.detail.trigger=
"deadline_during_preparation"`、`budget.deadline.deadline_reached=true` 与
`candidates_cut_by_deadline` 同时给出——只看顶层 `status` 会漏掉截止事实，
这一点在契约里写明，不让读者误以为「ok 就代表没被截」。不为此新增状态词表取值。

**与其它中断的区分**。总截止沿用 `status="timeout"`（退出码 124）以保持兼容，
但以下三处足以区分：`stop.kind="budget"`、`stop.detail.budget="max_seconds"`、
`stop.detail.trigger` 与条目级 `deadline.expired`。
单次运行超时先到时：条目 `status="timeout"` 但 `deadline.expired=false`、
`stop=null`，后续候选照常调度。主动取消与断连沿用 §5.1 的 `client_cancel` /
`disconnect`，Worker 异常沿用 `status="worker_crashed"`。**不新增状态词表取值，
也不新增工具**。

**优先级**。`max_runs` 与 `max_seconds` 同时满足时，归因到总截止（
`detail.budget="max_seconds"`）；单次超时与总截止按**最早到达**归因，同刻时总截止
优先。归因不随检查顺序漂移：实现里时间预算**先判**、候选数预算后判，与本节一致。

**压缩发生在两处**。派发前按剩余预算压一次，控制器在**阻塞等待前**再按同一绝对
截止压一次（读脚本、算哈希、改写隔离副本、拉起 Worker 都消耗总预算）。条目披露的
`effective_timeout_seconds` 与 `clamped` 取**后者**——否则「派发时还剩 30s、准备花掉
20s、真正只剩 10s」这一整类会被报成用户自己的单次超时。

**截止后的恢复**。截止机制在该次实验结束时即终止，不残留到后续调用：用户显式
发起的新实验照常启动（必要时拉起新 Worker），旧对象引用按既有原因
（`worker_restarted` / `not_in_worker`）披露。截止后的证据（`sweep.json` /
`sweep.csv` / `owner.json` / 已完成候选的 run 目录）保持可读，清理仍由用户经
`runtime evidence` 显式发起（§7.1）。

**预算口径分离**。本节的 `max_seconds` 是**Runtime 参数实验**的总时限；
ADR-0003 的「Claude Code 首轮 30 分钟有效开发预算」是另一套独立计时口径，
两者分别记录、互不折算。

## 6. 与旧知识 MCP 的兼容边界

- 知识 MCP 仍是七工具、只读、不执行 `.hdev`；新增 `runtime` 子命令不改动
  `serve` 的任何行为与 schema。
- Runtime MCP 是**另一个 server**（`halcon-runtime`，M10 起五工具、M11 起八工具、
  M12 起十一工具、Ticket #8 起十二工具），需要单独启动与单独配置；不启用时知识
  MCP 的能力与 M8 完全一致。
- **M11 的兼容性边界**：新增 `open_view` / `update_view` / `capture_view` 三个工具，
  原五工具（`validate_hdevelop` / `run_hdevelop` / `get_run_variables` /
  `inspect_runtime` / `release_runtime_objects`）的名称、参数与返回结构**完全未改**；
  只是 `RuntimeController` 协议多了一个 `view()`、`worker.py` 多了一个
  `kind="view"` 作业类型。知识 MCP 工具数**仍为 7**，schema 未变。
- **M12 的兼容性边界**：新增 `sweep_parameters` / `compare_runs` / `build_golden`
  三个工具，原八工具名称、参数与返回结构**完全未改**；`RuntimeController` 协议多了
  一个 `experiment()`、`worker.py` 多了一个 `kind="experiment"` 作业类型。
  M12 只做**受限网格搜索**（不随机采样、不自适应），所有候选可枚举、可复现。
- 两个 server 的 stdout 都只承载 JSON-RPC；Worker/HALCON 日志写 stderr 与
  `<runs_dir>/../work/worker-*.stderr.log`。`capture_view` 返回的
  `ImageContent` 是 MCP 协议内的图像块，**不是** stdout 里的额外文本。

## 7. CLI 等价入口

```sh
halcon-mcp runtime validate "D:/Halcon MCP/halcon test/detect_coins.hdev"
halcon-mcp runtime run "D:/Halcon MCP/halcon test/detect_coins.hdev" \
    --constant DynOffset=12 --output CoinCount --output Area --mode items --json
halcon-mcp runtime variables <run_id> --name Area --limit 4 --mode items --json

# M10：执行时留下引用，再按对象/统计两种模式检查（同一进程内）
halcon-mcp runtime inspect --script "halcon test/detect_coins.hdev" \
    --object SelectedRegions --metric count --metric area \
    --detail items --limit 4 --json
halcon-mcp runtime inspect --script "halcon test/detect_coins.hdev" \
    --region SelectedRegions --image Image \
    --metric mean --metric stddev --metric variance --limit 3 --json
halcon-mcp runtime inspect --script "halcon test/detect_coins.hdev" \
    --object Image --metric pixels --pixel 10,20 --pixel 100,200 --json

# 已有 run_id 时（仅当原 Worker 仍存活，例如同一 MCP 会话）可直接查
halcon-mcp runtime inspect <run_id> --object Area --detail items --limit 4 --json
halcon-mcp runtime release <run_id> --json
```

> **CLI 的引用语义**：对象引用只存在于 Worker 进程内存，**不跨进程**。因此 CLI 单独
> 用 `<run_id>` 去查一个已经退出的 CLI 会话留下的 run，必然得到
> `object_expired(worker_restarted)`——这是正确行为，不是缺陷。要在 CLI 里检查引用，
> 用 `--script` 让「执行 + 检查」发生在同一个 Controller/Worker 会话内。
> MCP 客户端在同一 `runtime serve` 进程里则可以直接按 `run_id` 查询。

```sh
# Procedure 的图像输入（M9 验收 D1）：MCP 用 iconic_inputs，CLI 用 --iconic
halcon-mcp runtime run lib.hdvp --iconic "Image=D:/data/a.png" --param Offset=5 \
    --output Count --json

# M11：Viewport。open 拿到 view_id；capture 直接取图（可同时做 focus/zoom/pan）
halcon-mcp runtime view open --image "halcon test/test img.png" \
    --viewport-width 200 --viewport-height 150 --json
halcon-mcp runtime view capture --view-id view_ab12cd34ef56 \
    --mode both --roi 100,120,199,219 --json

# CLI 每条命令都是新进程 = 新 Worker，view_id 不跨进程；所以不给 --view-id 时
# 用 --image/--image-ref 在本次调用内自建视图（open+update+capture 一次完成）
halcon-mcp runtime view capture --image "halcon test/test img.png" \
    --viewport-width 200 --viewport-height 150 --zoom-factor 4 --pan-row 10 \
    --region-overlay run_x:SelectedRegions --mode both --json
```

> `runtime view` 的 `--image` 默认继承当前 Windows 用户文件权限；
> 相对路径按**调用方 CWD** 绝对化后再送进 Worker（Worker 的 CWD 是 `work/`，
> 若按 Worker CWD 解析，同一路径会变成「文件不存在」）。

```sh
# M12：受限网格搜索（Golden 可用文件路径或内联对象；缺省即探索模式）
halcon-mcp runtime golden "halcon test/test img.png" \
    --output tmp/golden.json --json
halcon-mcp runtime sweep "halcon test/detect_coins.hdev" \
    --grid 'DynOffset={"values":[12,11,10,9,8,7,6,5]}' \
    --golden tmp/golden.json --input "halcon test/test img.png" \
    --max-runs 8 --evidence-dir tmp/m12-sweep --json
halcon-mcp runtime compare <run_a> <run_b> --golden tmp/golden.json --json

# Ticket #2：标记已审核必须带审核证据，否则结构化拒绝且不落盘。
# formal_review 还要求 record（可追溯的审核记录位置），缺它同样被拒绝。
halcon-mcp runtime golden "halcon test/test img.png" --purpose formal_review \
    --mark-verified --output tmp/golden-reviewed.json \
    --review-json '{"reviewer":"林爷","reviewed_at":"2026-10-24T19:30:00-07:00",
                    "method":"逐枚对照原图","annotation_sha256":"<实际标注指纹>",
                    "record":"docs/review/coin-golden-review.md"}' --json
```

> Golden 默认 `verified=false`；`sweep`/`compare` 会把它当探索依据，`basis` 显示为
> `exploration`。`--mark-verified` 只接受**带完整审核证据**的写入；即使标了
> `verified=true`，缺 `review` 证据时读入后仍按 `acceptance=unverified` 处理，
> 不会出现精度判定 `pass`。机制测试用途（`--purpose mechanism_test`）只验证判定逻辑。

`runtime run` / `runtime inspect` / `runtime sweep` / `runtime compare` /
`runtime golden` 成功返回 0、失败返回 1、参数错误返回 2；
`--json` 结果与 MCP 工具完全一致（同一 `RuntimeController`）。诊断走 stderr。

### 7.1 证据保留管理：`runtime evidence`（Ticket #10 / ADR-0006 T10）

这三个子命令是**本地管理入口**，不新增 MCP 工具、不改任何工具输入。证据默认保存在
项目内，从不自动删除；`--dir` 缺省时取安装根（`config.home`），缺省 `--dir` 的
`list`/`clean` 会直接报错退出码 2。

```sh
# status：当前余量 vs 阈值。阈值默认 256 MiB，可被 --min-free-bytes 或
# HALCON_MCP_MIN_FREE_BYTES 覆盖；负数被忽略并给出 note。
halcon-mcp runtime evidence status [--dir <证据根>] [--min-free-bytes N] --json

# list：只读列出记录与所有权判定（reason 取 cleanable 侧的 owner_settled /
# owner_stale / owner_stale_forced，或 refused 侧的 owner_active / owner_writer_alive /
# owner_worker_alive / owner_unknown）。
# --force-stale 只解除「PID 已确认死亡」的 active 记录，不解除未知状态。
halcon-mcp runtime evidence list --dir <证据根> [--force-stale] --json

# clean：两步。第一次不带 --yes 只返回 preview 与 fingerprint；
# 确认时回传同一 fingerprint，范围一旦变化即拒绝。
halcon-mcp runtime evidence clean --dir <证据根> [--target NAME ...] --json
halcon-mcp runtime evidence clean --dir <证据根> [--target NAME ...] \
    --fingerprint <preview 返回值> --yes [--force-stale] --json
```

`status` 回执：`ok` / `dir` / `min_free_bytes` / `free_bytes` / `total_bytes` / `sufficient`，
可选 `note`（阈值参数被忽略时的说明，如负数）。余量不足时 `ok=false`、`sufficient=false`，
并带 `error.kind=disk_space_insufficient` 与 `recovery`（外层 `ok` 不重复进 `error`）。

`list` 与不带 `--yes` 的 `clean` 都返回**预览**（`action="preview"`）：

| 字段 | 含义 |
| --- | --- |
| `entries[].state` / `.reason` / `.deletable` | 该记录能否删除及原因。`state` 取 `cleanable` / `refused`；`reason` 取 `owner_settled`、`owner_stale`、`owner_stale_forced`、`owner_active`、`owner_writer_alive`、`owner_worker_alive`、`owner_unknown`（见 `owner_verdict`） |
| `entries[].owner.state` | `owner.json` 自身的状态，只有 `active` / `settled`（老记录可能为 `null`） |
| `entries[].owner.writer` / `.worker` | 写入者与 Worker 的存活判定：`alive` / `dead` / `unknown` |
| `entries[].files` / `.bytes` / `.manifest` | 该记录的文件数、字节数与逐文件清单（清单用于把确认绑定到具体材料） |
| `cleanable_count` / `refused_count` / `total_files` / `total_bytes` | 预览范围内的汇总 |
| `fingerprint` | 范围指纹，覆盖逐文件全文件 SHA 与 owner 身份；确认时必须回传同一值 |

带 `--yes` 的 `clean` 返回执行回执（`action="cleanup"`）：

| 字段 | 含义 |
| --- | --- |
| `removed` / `removed_count` | 实际删除的路径与其数量 |
| `reclaimed_bytes` | **只统计真正删除成功**的字节 |
| `skipped[]`（`path` / `reason`） | 执行前复核被拒绝的记录；`reason` 与预览同词表，另含 `cleanup_scope_changed`（预览后范围变了） |
| `failed[]`（`path` / `reason`） | 删除时抛错（占用/权限）的记录，保留不删 |

退出码：`status` 余量充足 0、不足 1；`list` 正常 0；`clean` 全部删除成功 0，
**部分或全部未删成返回 1**，并在 JSON 里补 `error.kind`：
`cleanup_failed`（有 `failed[]`）、`cleanup_nothing_removed`（无删除，候选全被拒或范围已变换）。
目标不合法（不在允许根下、不是目录等）返回 2，`error.kind=cleanup_target_rejected`。

### 7.2 Ticket #10：空间拒绝与写入失败披露（公开字段）

本票**不新增 MCP 工具、不新增工具参数**，只在既有公开入口的**返回体**上补齐
空间与写入失败字段。工具清单与 `tools/list` 输出保持与 #10 之前一致。

#### 7.2.1 入口差异：谁检查、拒绝时返回什么

| 入口 | 检查时机 | 拒绝时回执 |
| --- | --- | --- |
| MCP `validate_hdevelop` / `run_hdevelop` | 参数解析通过后、**启动 Worker 之前**（`tools.py` 的 `ctx.space_refusal()`） | `{"ok": false, "error": {...}}`，`error` 即下文 7.2.2 的字段 |
| MCP `sweep_parameters` | ① **建证据目录之前**；② **每个候选调度之前**再查一次 | ① 整批拒绝，`status="rejected"`（见 7.2.3）；② 只停止后续调度，已完成候选照常留存（见 7.2.4 `space`） |
| MCP `compare_runs` | 不新建证据，不做空间检查 | — |
| CLI `runtime evidence status` | 只读检查 | `ok` / `sufficient` / `free_bytes` / `min_free_bytes` 等，见 §7.1 |

#### 7.2.2 空间不足的错误对象（`error`）

`disk_space_insufficient`（余量低于阈值）与 `disk_space_unknown`（取不到余量，
**保守拒绝**）共用同一形状：

| 字段 | 含义 |
| --- | --- |
| `code` / `kind` | `disk_space_insufficient` 或 `disk_space_unknown` |
| `message` | 人类可读说明，含路径、实际余量与阈值 |
| `path` | 被检查的**已存在祖先目录**（不存在的路径向上找最近存在者） |
| `free_bytes` / `total_bytes` | 仅 `disk_space_insufficient` 提供；未知时为缺省 |
| `min_free_bytes` | 本次生效的阈值 |
| `recovery` | 恢复方式文案：先预览再确认清理；阈值随入口调整（MCP 只能改 `HALCON_MCP_MIN_FREE_BYTES` 并重启服务，CLI 的 `--min-free-bytes` 只作用于 `runtime evidence status`）；**既有证据保持可读** |

#### 7.2.3 `sweep_parameters` 空间拒绝回执（`status="rejected"`）

与正常 sweep **同形**但不落任何文件，便于调用方用同一条解析路径处理：

| 字段 | 值 |
| --- | --- |
| `ok` | `false` |
| `schema_version` / `sweep_id` | 与正常 sweep 一致 |
| `status` | `"rejected"` |
| `candidates_total` / `candidates_run` | 均为 `0` |
| `candidates_not_run` | `[]`（尚未展开调度） |
| `stopped_early` | `true` |
| `stop_reason` | `"磁盘余量不足，未启动任何候选"` |
| `entries` | `[]` |
| `evidence` | `{"dir": null, "json": null, "csv": null, "written": false}` |
| `error` | 7.2.2 的字段 |
| `note` | `"被拒绝的实验不产生证据目录；既有证据保持可读"` |

**关键区别**：被拒绝的实验**不产生证据目录**——先 `mkdir` 再检查会留下空目录，
让「被拒绝」看起来像「跑过但没写成」。

#### 7.2.4 正常 sweep 回执里与本票相关的字段

**`budget.min_free_bytes`**：本次使用的空间阈值。用于事后判断为何中途停止调度。
`compare_runs` 的 `budget` 不含该键（不新建证据，不做空间检查）。

**`space`**：本批的空间状态。

| 字段 | 含义 |
| --- | --- |
| `policy` | 生效策略（`min_free_bytes` 与可选 `note`） |
| `stopped_for_space` | 是否因中途空间不足停止调度 |
| `detail` | 触发停止时的 7.2.2 错误字段（去掉外层 `ok`）；未触发为 `null` |

中途空间耗尽**只停止调度**：已完成的候选保留在 `entries` 与证据里，后续候选写入
`candidates_not_run[]`（`status="not_run"`），整批不因此变成失败。

**`evidence.artifacts_status`**：派生产物缺失的整批汇总。逐候选的原错误仍留在
`entries[]`（`shapes_save_error`、`overlay.error`），这里只回答「哪些材料没落地」。

| 字段 | 含义 |
| --- | --- |
| `written` | 已落地的产物清单（如 `"<run_id>:shapes.json"`、`"<run_id>:overlay.png"`） |
| `missing` | 未落地的产物：`run_id` / `artifact` / `error` / `note`（叠加图另带 `missing` / `job_path`） |
| `truncated` | 本条候选**没能落盘**的产物：同一组字段；`note` 说明「几何已取得并参与判定，只是没能落盘」 |
| `complete` | `missing` 与 `truncated` 均为空时为 `true` |
| `recovery` | 补齐方式：缺失的派生材料可重跑对应候选，或从 `job_path` 另行取回；**几何与判定结果仍有效** |

按代码分支的实际归属：`shapes_count` 非空（几何已取到）→ `written` 或 `truncated`；
`shapes_count` 为空（未取到几何）→ **只在 `include_overlay=true` 时**记入 `missing`，
否则该候选在此块中不出现（原错误仍留在 `entries[].shapes_note`）。
`overlay.png` 的分支只在 `include_overlay=true` 时评估。

**`evidence_write`**：`sweep.json` / `sweep.csv` 的写入结果。

| 字段 | 含义 |
| --- | --- |
| `complete` | 两个文件都完整写出时为 `true`；`false` 时外层 `ok` 同步置 `false` |
| `written` / `missing` / `truncated` | 逐个文件分桶：完整写成 / 缺失 / **写了一半**（存在但无法完整解析） |
| `partial` | `written` 或 `truncated` 非空 |
| `error` | 失败的异常类型与信息 |
| `recovery` | 释放空间后重跑同一实验即可补齐；`run_dir` 里已落盘的 shapes/run 记录可离线复算；**缺失与截断文件都不会被伪装成已写出** |

#### 7.2.5 `evidence_write_failed` 错误对象

写入失败时外层 `ok=false` 且 `error.code=error.kind="evidence_write_failed"`。
两个入口的字段略有差异：

| 入口 | 字段 |
| --- | --- |
| `sweep_parameters`（`sweep.json`/`sweep.csv` 写失败） | `message`、`written[]`、`missing[]`、`truncated[]`、`partial`、`recovery` |
| `run_hdevelop` / `validate_hdevelop`（`run.json` 写失败） | `message`、`written[]`、`missing[]`、`recovery`、`run_dir`；无 `truncated`/`partial` |

两条路径的共同点：**已取得的执行结果仍完整保留在回执里**（抛异常会把整次实验一起丢掉）；
`run.json` 丢失时目录所有权停留在 `active`，清理需显式 `--force-stale` 并逐条核对。

`evidence.images_error` / `evidence.owner_error` 分别记录叠加图目录建失败与
`owner.json` 写失败的原因（`null` 表示成功）；`evidence.settle_error` 记录收尾时
所有权标记未能更新为 `settled` 的原因。三者都**不阻断测量**，只影响清理侧的判定。
