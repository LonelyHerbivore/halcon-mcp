# Issue #46：发行 Worker 依赖与主异常保全

- 日期：2026-11-11
- 工单：<https://github.com/LonelyHerbivore/halcon-mcp/issues/46>
- 基线：`origin/main` @ `a489faae1fa39456a8216022059d7dc912741c8c`
- 分支：`fix/runtime-error-fallback`
- 工作区：`D:/Halcon MCP/tmp/issue46/worktree`
- 证据目录：`D:/Halcon MCP/tmp/issue46/evidence/`
- 当前状态：独立 Reviewer 已返回 `review_passed`，最终冻结版复验通过，全部发现项已结清。

## 1. 部署基线与原始故障

只读检查实际安装记录：
`F:/HALCON-MCP/users/runtime/runs/run_20261111T031559939772_35e126e1/`。
`worker-result.json` 的 traceback 显示先在 `call.execute()` 抛出真实 HALCON #3022：
`main`、body_line 5、`gauss_filter`、`Wrong size of filter for Gauss`。
随后 `map_error_locations` 导入 `halcon_mcp.readers.source` 失败，公开 `run.json`
错误被替换成 `package_missing`，原始错误码和位置为空。

安装版 `_internal/halcon_mcp/runtime/` 两份文件与基线 main 字节完全一致：

| 文件 | 安装版及 main 的 SHA-256 |
| --- | --- |
| `contract.py` | `b0438aab1c31d23530eca24a4e65370d59ee0007efcdad92928d57e81a6825c8` |
| `worker.py` | `3b3671956388857686425c3977cbdc2426dce5af9158c2099c83ebf52b75e553` |

安装版 EXE SHA-256 为
`71efb7efe8873e6ecc6f689cf3ec41d4fb6f45469635639d2b0736d651109582`。
主工作区现有 `dist/release-manifest.json` 描述另一份 EXE，未作为本次安装版身份凭据。
安装版完整构建提交未嵌入可核对元数据；上述对应关系仅覆盖实际核验的两份 Worker 源码。
本票从已核对的最新 main 重建独立冻结产物，不改既有安装目录。

## 2. 改动

- `runtime/contract.py`、`runtime/worker.py`：先保留原始异常，附加分类和源码映射分别降级；
  保留可确认的 HALCON 错误码、算子、Procedure、原始 body 行号和 #38 多错误语义。
- `runtime/probes.py`：复用精确模块缺失分类，区分官方 `halcon` 与项目内部包。
- PyInstaller spec：将 `readers/__init__.py`、`readers/source.py` 纳入外部 Worker 源码布局。
- `packaging.py`：补齐必需依赖清单；`audit --runtime-python <python>` 使用独立解释器
  `-I -S -B` 验证导入并检查模块来源属于发行目录；完整模块名单回执确认全部导入完成。
- 构建脚本：发行审计使用导入预检，完整构建在编译 Setup 前执行正向和负向冻结探针。
- 冻结 stdio 探针：清理源码环境路径，服务 CWD 设为测试工作区；真实运行合法 Gauss、
  四种 observe/capture 的 #3022、外部 Procedure、语法验证失败和失败后的恢复执行；
  对比 MCP 结果、`run.json`、`worker-result.json` 和原始脚本 SHA。

## 3. 开发验证

TDD 切面沿用规格指定的发行审计、冻结 MCP stdio 与 Worker 异常注入。
首次导入审计回归失败于缺少预检接口；补齐后缺失、损坏语法和传递依赖缺失均被阻断。
真实 spec 数据清单装配测试先复现缺少 readers，补齐后通过。

| 验证 | 结果 |
| --- | --- |
| `pytest tests/test_packaging_installer.py` | 最终 52 passed；`packaging-final.log` |
| 发行修改的 `ruff check`；`bash -n packaging/build_installer.sh` | PASS |
| 构建环境 | Python 3.12；PyInstaller 6.22.3；导入当前 worktree/src |
| Runtime 环境核对 | `.venv-runtime`；mvtec-halcon 24111.0.0；真实 `get_system('version')` 返回 24.11 |
| Runtime/发行集中回归 | 最终 206 passed，3 skipped（开发解释器未装官方绑定）；`focused-final-pytest.log` |
| 生命周期、取消、重启、历史及 observe | 91 passed；`lifecycle-history-regression.log` |
| 四个修改模块严格类型检查 | PASS；`mypy.log` |
| 真实 HALCON #38、stdio、observe、viewport | 34 passed；`real-halcon-regression.log` |
| 冻结 EXE 构建、导入与许可证审计 | 最终重建 PASS；`build-frozen-final.log` |
| 冻结版真实 MCP 正负向 | PASS，HALCON 24.11.1.0、14 工具；`frozen-mcp/report.json` |
| 真实产物删模块与损坏语法 | 均被审计/导入预检阻断，恢复后 PASS；`artifact-tamper-audit.json` |
| 发行 Worker 源码身份 | 22 份模块与当前源码逐字一致；`artifact-source-fingerprints.json` |
| 独立 Reviewer | `review_passed`；入库凭据 `issue46-review-verdict.json`；P2 已结清 |
| 独立集中及真实回归 | 292 passed、41 passed；Reviewer 原始日志见证据目录 |
| 最终冻结版及缺解析器复验 | PASS；`reviewer/frozen-mcp-v2/report.json`、`reviewer/missing-parser-evidence-v2.json` |

算子签名经本机 Knowledge MCP 核对，HALCON 24.11.1.0；来源目录：
`F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/`，
包括 `gen_image_const.html`、`gauss_filter.html`、`gen_circle.html`、`count_obj.html`、`area_center.html`。

### 3.1 复现命令

在本报告所列 worktree 中执行，日志与工作区均使用项目内路径：

```bash
source scripts/env.sh
export PYTHONPATH="$PROJECT_ROOT/src"
ISSUE46_PY='D:/Halcon MCP/.venv/Scripts/python.exe'
ISSUE46_RUNTIME='D:/Halcon MCP/.venv-runtime/Scripts/python.exe'
HALCON_MCP_PY="$ISSUE46_PY" HALCON_MCP_RUNTIME_PYTHON="$ISSUE46_RUNTIME" \
  bash packaging/build_installer.sh --frozen-only
"$ISSUE46_PY" scripts/probe_frozen_runtime.py \
  --exe build/pyinstaller/dist/halcon-mcp/halcon-mcp.exe \
  --runtime-python "$ISSUE46_RUNTIME" --workspace ../evidence/frozen-mcp
"$ISSUE46_PY" -m pytest tests/test_runtime_contract.py tests/test_runtime_worker.py \
  tests/test_hdevelop_error_locations.py tests/test_runtime_probes.py \
  tests/test_packaging_installer.py -q -rs
```

`SystemExit(0)` 提前结束预检曾被复现为误放行，已加完整导入名单确认；新增回归先失败、
修复后通过。独立 Reviewer 随后指出诊断模块缺失时的附加 note 错称输入 XML 非法，
已修正为诊断降级说明并增加断言。最终冻结包已重建，22 份 Worker 源码与当前源码一致。
最终 EXE SHA-256：`1c5a62b8a8ba246d78da926338cac326006aea88c04fecf3a7f13a067cafc502`；
产品代码 diff SHA-256：`ed15c55fa5f0b80422f1a697409ae46e5d1e66f297add8d1d93621a4640410e0`。

## 4. 交付与范围

额外的旧硬币夹具扩展批次出现 7 failed、3 errors，均因缺少既有
`halcon test/detect_coins.hdev`；独立 Reviewer 已按范围外遗留记录，未修改该夹具或扩大本票。

本票所有新源码、构建、缓存、运行记录与审查证据位于 `D:/Halcon MCP` 树内。
现有主工作区未提交文件保留。通过独立 Reviewer 后提交和关闭工单；分支独立交付。
Setup 安装、系统环境修改、客户端注册与商业组件再分发均未执行。
