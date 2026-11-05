# Ticket #40 开发自测报告：纯代码读取与共享源码位置模型

- 日期：2026-11-05。
- 角色：#40 implementer；本报告记录开发自测，独立 Reviewer 由主协调者安排。
- 分支：`LonelyHerbivore/HDevelop40-Developer`；基线：`53817981a0cc58425056339e2f4827ccca437d6b`。
- 工作目录：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/HDevelop40-Developer`。
- 原始日志：本 worktree 的 `tmp/issue40/`，按既有项目约定保留于 D 盘、由 Git 忽略。
- 环境：Windows 11 Pro；Python 3.12.10；HALCON 24.11.1.0，安装根 `F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady`。

## 1. 交付内容

1. Runtime MCP 新增 `read_hdevelop_code`，当前 Runtime 13 工具，Knowledge 保持 7 工具。
2. `readers.source` 统一 XML 解析、Procedure、四类接口、代码文本及位置；旧 reader、静态 validator、Runtime #38 复用同一模型。
3. `readers.code.read_code` 为 Runtime 与 CLI `hdev show` 提供同一只读核心；执行关闭、控制器缺失时仍可读取，全程无需 HDevEngine Worker。
4. 支持 `.hdev/.hdvp`、Procedure 选择、大小写敏感字面搜索、分页、原始文件 bytes SHA-256 与续页版本冲突。
5. 保留注释、空注释、缩进、控制流、Unicode 和实体解码；未可靠表达的行为属性、未知节点或嵌套代码显式标记 `incomplete_semantic_view`。
6. 授权工作根与既有路径安全策略复用；文件限额 4 MiB、响应限额 256 KiB、页长 1–500，以及字符串参数限额。
7. 旧 reader/静态 validator 保留 `procedure_body_flattened`；新 read 与 #38 使用各 Procedure 内独立、1 起的 `procedure_body_node_index`。物理位置由解析器记录元素起始行。
8. 原文件 bytes 解析保留编码；旧 Unicode 文本 API 直接解析字符串，兼容文本仍带 UTF-16 编码声明的场景。

范围保持 #40；#41 `edit_hdevelop_code` 留待后续。安装器、发布、全局客户端配置和 HALCON 安装内容保持原样；无 push、merge、Issue 关闭或外部渠道发布。

## 2. 验证结论

| 项目 | 状态 | 实际结果 / 证据 |
| --- | --- | --- |
| 新读取、CLI、旧 reader/validator/#38、Runtime/Knowledge MCP、路径安全组合 | PASS | `380 passed in 29.92s`；`compatibility-final.log` |
| 真实 HALCON #38 定位、真 MCP stdio 与官方 `.hdev/.hdvp` 读取 | PASS | `9 passed in 19.61s`；`halcon-locations-final.log`，无 skip |
| M9/M10 controller/worker/inspector，加载现有 HALCON 绑定 | PASS | `85 passed in 16.13s`；`m9-m10-halcon-final.log`，无 skip |
| 同组普通开发环境初跑 | PASS / SKIP | `84 passed, 1 skipped in 16.07s`；`m9-m10-final.log`；缺 `halcon` 导致跳过，已由上一行补验 |
| ruff | PASS | `All checks passed!`；`ruff-final.log` |
| CRLF-aware diff 检查 | PASS | exit 0；`diff-check-final.log`；保持原有 CRLF |
| 全 src mypy | FAIL（范围外基线错误） | `installer/lifecycle.py:261` 的 `[no-any-return]`；`mypy-final.log` |
| 含硬币基准脚本的完整 HALCON 组合 | FAIL（输入缺失） | `7 failed, 20 passed, 3 errors in 23.92s`；`halcon-compatibility.log`；缺 `halcon test/detect_coins.hdev` |
| HDevelop GUI 编辑器显示行号 | UNVERIFIED | 本轮未进行 GUI 行号复验 |
| Windows 多用户/SID/ACL | UNVERIFIED | 按已确认范围，未新增该项自动门禁 |
| 独立 Reviewer | UNVERIFIED | 待主协调者安排 |

### 关键证据

- 真 stdio 覆盖源码首屏、SHA 续页、搜索、执行解释器缺失时读取成功，以及 stdout 逐行纯 JSON-RPC。
- 官方保存源来自 `examples/hdevelop/Image/Acquisition/file.hdev` 与 `procedures/general/disp_message.hdvp`；只复制至 D 盘验收目录。两例均读取成功，原件与副本 bytes 保持一致，运行目录为空。
- `disp_message` 控制输入核对为 `WindowHandle, String, CoordSystem, Row, Column, Color, Box`。
- 真 HALCON 多错误诊断的 `procedure/body_line/statement` 与新读取结果逐条对齐；保持 HALCON 本次原始错误顺序和旧标量首错误。
- 公共读取测试覆盖 Windows junction、父路径越界、4 MiB 文件限额、256 KiB 响应限额、UTF-8 BOM/UTF-16/CRLF、空注释、部分保存版本冲突和接口四分类。
- mypy 报错文件与基线一致：`git diff --quiet 5381798 -- src/halcon_mcp/installer/lifecycle.py` 返回 0，未为此修改 installer。
- 硬币输入缺失已反馈主协调者，保留原始失败记录；该组合的失败不列为 PASS。

## 3. TDD 记录

按已确认的 Runtime handler/真 stdio、CLI、reader/check/#38 和真实 HALCON 四个公共 seam 逐步实施；正式回归测试按授权保留。

`tmp/issue40/` 内保留 `red-read/green-read`、`red-paging/green-paging`、`red-security/green-security`、`red-semantic/green-semantic`、`red-cli/green-cli`、`red-locations/green-locations`、`red-mcp/green-mcp` 等日志。

最后一轮兼容修复先添加 `test_decoded_source_keeps_legacy_validation_and_runtime_locations`，执行得到 `1 failed, 12 deselected in 0.30s`（`red-decoded-source.log`）：已解码 UTF-16 声明字符串被强制编码 UTF-8 后触发解析失败。随后最小修改共享解析入口及两个文本适配器，最终 380 项组合、9 项真实 HALCON 和 85 项 M9/M10 回归均通过。

## 4. 最终执行命令

以下命令均从上述独立 worktree 执行。日志路径均相对该工作目录。

```sh
PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 \
'D:/Halcon MCP/.venv/Scripts/python.exe' -m pytest \
tests/test_hdevelop_code_read.py tests/test_readers_hdevelop.py \
tests/test_writers_hdevelop.py tests/test_hdevelop_error_locations.py \
tests/test_runtime_contract.py tests/test_runtime_tools.py \
tests/test_cli_hdev.py tests/test_cli.py tests/test_mcp_tools.py \
tests/test_mcp_stdio_server.py tests/test_mcp_sdk.py tests/test_security_paths.py \
-q > tmp/issue40/compatibility-final.log 2>&1

PYTHONPATH='src;D:/Halcon MCP/.venv-runtime/Lib/site-packages' \
PYTHONDONTWRITEBYTECODE=1 \
HALCON_MCP_RUNTIME_PYTHON='D:/Halcon MCP/.venv-runtime/Scripts/python.exe' \
'D:/Halcon MCP/.venv/Scripts/python.exe' -m pytest \
tests/test_runtime_error_locations_halcon.py \
tests/test_hdevelop_error_locations_stdio.py \
-q > tmp/issue40/halcon-locations-final.log 2>&1

PYTHONPATH='src;D:/Halcon MCP/.venv-runtime/Lib/site-packages' \
PYTHONDONTWRITEBYTECODE=1 \
HALCON_MCP_RUNTIME_PYTHON='D:/Halcon MCP/.venv-runtime/Scripts/python.exe' \
'D:/Halcon MCP/.venv/Scripts/python.exe' -m pytest \
tests/test_runtime_controller.py tests/test_runtime_worker.py \
tests/test_runtime_inspector.py \
-q > tmp/issue40/m9-m10-halcon-final.log 2>&1

PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 \
'D:/Halcon MCP/.venv/Scripts/python.exe' -m ruff check src tests \
> tmp/issue40/ruff-final.log 2>&1

PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 \
'D:/Halcon MCP/.venv/Scripts/python.exe' -m mypy src \
> tmp/issue40/mypy-final.log 2>&1

git -c core.whitespace=cr-at-eol diff --check \
> tmp/issue40/diff-check-final.log 2>&1
```

历史失败组合与 red 复现命令：

```sh
PYTHONPATH='src;D:/Halcon MCP/.venv-runtime/Lib/site-packages' \
PYTHONDONTWRITEBYTECODE=1 \
HALCON_MCP_RUNTIME_PYTHON='D:/Halcon MCP/.venv-runtime/Scripts/python.exe' \
'D:/Halcon MCP/.venv/Scripts/python.exe' -m pytest \
tests/test_runtime_error_locations_halcon.py \
tests/test_hdevelop_error_locations_stdio.py tests/test_runtime_halcon.py \
-q > tmp/issue40/halcon-compatibility.log 2>&1

PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 \
'D:/Halcon MCP/.venv/Scripts/python.exe' -m pytest \
tests/test_hdevelop_code_read.py -k decoded_source -q \
> tmp/issue40/red-decoded-source.log 2>&1
```

## 5. 交接

实现与开发自测已完成；交付由主协调者发起独立审查，并补充 GUI、多用户权限及缺失硬币样本的相应证据。真实 HALCON 与完整 stdio 重负载验收已结束，独占槽可交还主协调者。正式测试及验收日志保留；本轮未创建额外临时实验脚本，junction 测试通过 `finally` 清理其重解析点。
