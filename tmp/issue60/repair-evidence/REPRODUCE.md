# Issue #60 修复证据的恢复与复现

林爷，最终产品为 `86d26a4ddff0429e635edf19e386b558900907fe`。本目录包含产品源码、完整临时测试源码、原始输入和协议回执，恢复审计详见 `fresh-directory-restore-audit.json`。

## 先核身份

- `archive-identities.json`：本轮四个主 ZIP 的 SHA-256 与 bytes。
- `reviewer/reviewer-reproduction-final.zip`：原始 Reviewer 包；SHA 为 `b709ee4a361c635055bef991527293b40b73d915d0dcc7f47605e2be998187c5`。
- `final-86d26a4/product-source-identity.json`：最终验收时的 57 项产品源码身份。
- `temporary-python-archive.json`：593 项临时 Python 源码的完整路径、SHA、bytes。
- `execution-evidence-index.json`：9,911 项原始运行证据身份。
- `temporary-python-deletion-plan.json` 与 `temporary-python-provenance.json`：593 项清理目标及来源证据，当前清理状态 BLOCKED。

## 原始 19 项复现

在独立 D 盘工作目录解包原始 Reviewer ZIP，使用包内 `reproduce.py` 的接口：

```bash
PYTHONIOENCODING=utf-8 python reproduce.py \
  --source-root 'D:/独立产品工作树' \
  --artifact-root 'D:/本次独立审查证据目录'
```

依赖本机 HALCON 24.11.1.0 及 Runtime Python；解释器身份见 `execution-environment.json`。原始 19 项在修复前为 7 failed / 12 passed，最终与本轮补充 10 项一起为 29 passed。

## 恢复本轮完整测试

1. 将 `temporary-python-sources.zip` 解包到专属任务目录，恢复测试、客户端、基线、最终启动器等来源。
2. 将 `execution-evidence.zip` 解包到同一个任务目录，恢复非 Python 夹具、配置、日志与运行目录。两包使用同一套相对路径。
3. 产品源码使用对应 Git 提交，或将 `product-source.zip` 解包到独立产品树；使用项目 pyproject 对应的依赖环境。
4. 参照 `final-86d26a4/commands.json` 执行。`run_final_checks.py` 提供相同的执行顺序，ROOT、TESTPY、RUNTIME 当前绑定本轮 Windows 绝对路径。
5. 使用新路径时，在恢复副本中重定位这三项、HDevelop 夹具中的绝对导入路径及必要的工作根。测试源码保留本轮执行时的原始字节；跨路径转换及转换后执行尚未纳入本轮验收。

本轮完整执行环境与最终命令：

- `PYTHONPATH=<最终产品树>/src`，`ISSUE60_SOURCE_ROOT=<最终产品树>`。
- `HALCON_MCP_RUNTIME_PYTHON=D:/Halcon MCP/.venv-runtime/Scripts/python.exe`。
- `HALCONROOT=F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady`，安装只读使用。
- Python 3.12.10；pytest 8.4.2；mcp 2.3.0。
- 旧 Runtime 比较须显式设置 `ISSUE60_COMPARE_SRC`，固定基线 ZIP 为 git archive 的 `4c5e8f8dd8380e71777c8954e9b637e8a17c975e`。
- 旧测试的 basetemp 必须位于恢复后的 `test-sources-round3/round2-suites/temp/` 内。

最终期望结果为 Reviewer+补充 29、HALCON 定向 14、生命周期 16、stdio 31 全通过。旧四 Runtime 模块当前/固定基线均为 226 passed / 3 failed / 1 skipped；三项旧失败的名称及原因见报告，保留 pytest exit 1。

## 恢复审计的实际范围

已在全新目录复制交付归档，独立校验容器 SHA，并从该目录的 ZIP 逐项解压到内存核验 57 + 593 + 9,911 个成员。该审计未物化 Python 源码，也未重复执行 HALCON。原始 stdio 请求/响应和 HDevEngine 回执仍可直接由执行归档复查。

自动审批拒绝了清理操作；本轮任务根保留 593 个 `.py` 文件，删除数 0。协调者已要求保留现场，由协调者集中处理具体授权。任务按 failed 结算，产品验收与清理阻塞分别记录。
