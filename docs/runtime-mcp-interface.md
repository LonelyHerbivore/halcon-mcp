# Runtime MCP 接口契约（M9 实现版）

> 独立的**可选执行服务**。与只读知识 MCP（七工具）进程/权限分离：知识 MCP 永远
> 不导入 `halcon`、永远不执行 `.hdev`；Runtime MCP 只在用户显式启动
> `halcon-mcp runtime serve` 时存在。完整行为依据见
> `docs/agent-runtime-development-plan-v0.2.md` §M9 与本文件。

## 1. 启动方式与前置条件

```sh
# 1) 独立 Runtime 环境（已存在，装官方绑定；不含 mcp SDK）
.venv-runtime/Scripts/python.exe -m pip install --no-input "mvtec-halcon==24111.0.0"

# 2) 启动 Runtime MCP（用装了 mcp SDK 的解释器启动服务，Worker 另用 Runtime 解释器）
.venv/Scripts/python.exe -m halcon_mcp.cli.main runtime serve \
    --allow-root "D:/Halcon MCP" \
    --runtime-python "D:/Halcon MCP/.venv-runtime/Scripts/python.exe"
```

| 项 | 规则 |
| --- | --- |
| 传输 | stdio；stdout **只**承载 MCP JSON-RPC，诊断一律 stderr |
| 解释器 | 服务进程需要 `mcp`；Worker 子进程需要 `mvtec-halcon`（可同可不同） |
| 解释器发现 | `--runtime-python` → `HALCON_MCP_RUNTIME_PYTHON` → 项目内 `.venv-runtime` → 当前解释器；**显式指定但不可用时报错，不静默回退** |
| 工作目录边界 | `--allow-root` 可重复；脚本必须位于其中之一。CLI 子命令不设根（本机显式操作） |
| 运行记录 | `<home>/users/runtime/runs/<run_id>/`（`run.json` / `job.json` / `worker-result.json`），可用 `--runs-dir` 覆盖 |
| 执行未启用 | 三个工具统一返回 `ok=false` + `error.code="runtime_disabled"`，服务本身仍可启动 |

## 2. 三个工具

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
| `limit` / `offset` / `mode` | int / int / `summary|items` | Tuple 采样（默认 16 / 0 / summary，上限 500） |
| `timeout_seconds` | float? | 默认 60，上限 600；超时**强制结束 Worker 进程树** |

输出（成功）：`run_id`、`status="ok"`、`exit_status=0`、`halcon_version`、
`script_sha256`（原始文件）、`executed_script_sha256`（实际执行的文件）、
`executed_script`、`isolated_copy`、`constants_applied`、`constants_skipped`、
`inputs[]`（`path/exists/sha256/bytes`）、`variables{}`、`iconic{}`、
`source_unchanged`、`duration_ms`、`started_at`/`finished_at`、`worker{pid, restarts, ...}`。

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

## 3. 状态与退出码（四种「非成功」必须可区分）

| status | exit_status | 含义 |
| --- | --- | --- |
| `ok` | 0 | HALCON 执行完成 |
| `failed` | 1 | HALCON 报错（见 `failure.kind`） |
| `timeout` | 124 | 超过 `timeout_seconds`，Worker 进程树被强制结束 |
| `cancelled` | 130 | 调用方取消（`cancel_event`），Worker 进程树被强制结束 |
| `worker_crashed` | -1 | Worker 未给出完成标记就退出，或结果文件缺失/损坏 |
| `rejected` | 1 | 启动前被拒绝（找不到解释器/授权目录外） |

## 4. 失败归因 `failure.kind`

| kind | 触发（本机实测） | 结构化字段 |
| --- | --- | --- |
| `package_missing` | 没有 `mvtec-halcon` | — |
| `library_missing` | PATH 无 HALCON DLL | — |
| `version_mismatch` | 绑定与库版本不匹配 | — |
| `license` | 授权失败 / 错误码 2106 | `error_code` |
| `program_missing` | 文件不存在（绝对路径） | `error_code=4` |
| `cwd_dependent_path` | **N2**：相对路径 + CWD 被 HALCON 改变 | `error_code=4` |
| `program_format` | 非 XML（纯文本改名） | `error_code=4` |
| `program_syntax` | `invalid program line: N` | `body_line` / `physical_line` |
| `input_missing` | `read_image` 找不到文件 → `#5200` | `error_code=5200` |
| `input_not_initialized` | iconic 输入未赋值 | `error_code=21060` |
| `variable_not_found` | 按名/按序号读不到变量 | `error_code=4` |
| `param_not_found` | Procedure 没有该输入/输出参数 | `error_code=4` |
| `operator_param` | 算子参数类型/取值错 | `error_code` 1200–1399 |
| `dev_operator` | `dev_*` 替代实现失败（`#5`） | `error_code=5` |
| `native_crash` | 失败后读 iconic 触发访问违例 | — |
| `timeout` / `cancelled` | 见 §3 | `process_alive=false` |
| `unknown` | 未归类 | 原样保留 `message` |

### 错误位置语义（重要）

`failure.body_line` 是 **procedure body 的直接子节点序号（从 1 起，含 `<c>` 注释）**，
与 HALCON 自己报的 `line: N` 一致；`failure.physical_line` 是该节点在 XML 文件里的
物理行号，可直接按行打开。本机实测：`detect_coins.hdev` 的 64 号节点正是循环体内的
`set_tposition`；在 3 条语句前加 1 条注释后，语法错误从 3 变为 4。

## 5. 超时、取消、重启与清理

- Worker 是**独立进程**（`CREATE_NEW_PROCESS_GROUP`）。超时/取消时用
  `taskkill /F /T` 结束**整棵进程树**（`Popen.kill()` 只杀直接子进程）。
- 被杀的 Worker 句柄立即丢弃；下一次运行自动拉起新进程，并累加
  `worker.restarts`。
- `RuntimeController.close()` 先关 stdin 让 Worker 自然退出，超时不退再杀树。
- 会话内串行执行：HDevEngine 配置是**进程级 singleton**（M8 T8-4），并发执行
  无法保证互不干扰。

## 6. 与旧知识 MCP 的兼容边界

- 知识 MCP 仍是七工具、只读、不执行 `.hdev`；新增 `runtime` 子命令不改动
  `serve` 的任何行为与 schema。
- Runtime MCP 是**另一个 server**（`halcon-runtime`，三工具），需要单独启动与
  单独配置；不启用时知识 MCP 的能力与 M8 完全一致。
- 两个 server 的 stdout 都只承载 JSON-RPC；Worker/HALCON 日志写 stderr 与
  `<runs_dir>/../work/worker-*.stderr.log`。

## 7. CLI 等价入口

```sh
halcon-mcp runtime validate "D:/Halcon MCP/halcon test/detect_coins.hdev"
halcon-mcp runtime run "D:/Halcon MCP/halcon test/detect_coins.hdev" \
    --constant DynOffset=12 --output CoinCount --output Area --mode items --json
halcon-mcp runtime variables <run_id> --name Area --limit 4 --mode items --json
```

`runtime run` 成功返回 0、HALCON 失败/超时/取消返回 1，`--json` 结果与 MCP 工具
完全一致（同一 `RuntimeController`）。诊断走 stderr。
