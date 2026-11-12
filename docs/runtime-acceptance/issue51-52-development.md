# Issues #51 / #52 开发与验收

- 父规格：#50，`docs/specs/hdevelop-create-syntax-temp-cleanup.md`。
- 基线：`origin/main`，`d98dcf386f2db29c6f80c1972e4f1cd7c9824b56`。
- 集成分支：`integration/issue51-52`；两个工单分别在独立 D 盘工作树开发。
- 本次授权停止点：交付独立分支与提交；主分支集成、关闭 Issues、安装及安装包构建等待用户指示。
- 原始证据根：`D:/Halcon MCP/tmp/issue51-52/evidence/`；该目录包含本机运行回执，不纳入发行包。

## #51：Tuple 长度表达式

创建器的物理行筛查将 `|` 列为不完整语句的收尾字符，误拒绝 `NumRuns := |RunRow|`。
修复移除此项判断，保留未闭合引号、括号、显式续行和明显不完整赋值等检查。
HDevelop 语义继续交由现有 HDevEngine 非执行加载判定。

永久测试 `tests/test_hdevelop_create_tuple.py` 覆盖 dry-run / 正式创建、赋值、比较、算术、括号、
`.hdev/.hdvp`、中文注释、空白、缩进、转义引号、XML 特殊字符及错误源码行号。

- 修复前：两项 Tuple 长度创建测试返回第二行 `invalid_source`，见 `issue51-red-behavior.log`。
- 修复后：相关创建、编辑、读取及 XML 生成测试共 **106 passed**，见 `issue51-recovered-tests.log`。
- 本票代码提交：`6a8ca4313e77309b2c3bdeb78dd393aff8aa9d94`。
- 独立 `review-test` teammate 阶段 Review PASS：Standards / Spec 均为 0 项发现；
  独立运行创建及编辑测试 **48 passed**，变更文件 Ruff 与 Mypy PASS。
  原始输出见 `review-test-51-{pytest,ruff,mypy,before-after}.log`。

## #52：Windows 空目录残留定位

真实 Windows / HALCON **24.11.1.0** 基线诊断见 `baseline-windows-cwd-diagnostic.json`。
该诊断仅加载候选程序，未调用创建或编辑工具，也未执行程序语句。

1. 常驻 Worker 通过 `execute_job(kind="validate")` 加载候选 `.hdev`。
2. 回执 `cwd_after` 指向候选目录，表明 HALCON 加载改变了 Worker 的进程当前目录。
3. Worker 存活时，父进程 `shutil.rmtree` 删除候选文件后，删除空目录得到
   `PermissionError` / `WinError 32` / `errno=13`；目录清单为空。
4. Worker 正常退出后，同一目录可成功删除。

这组证据确认本机可复现的一条残留路径；原会话中每个残留目录的历史成因仍缺逐次回执。
修复在非执行加载的 `finally` 恢复 Worker 原当前目录，覆盖 `.hdev/.hdvp` 加载成功及失败。
恢复失败通过 Worker、Controller、候选 validator 向外传递 `cwd_restore`，保留原加载错误。
程序执行时的相对路径行为保持既有语义。

创建与编辑共用局部清理 helper，仅处理单次调用登记的路径。
Windows 共享/锁冲突（32/33）最多尝试三次，间隔 50 / 100 ms；其他删除错误直接披露。
最终失败附 `cleanup.status=failed`、路径、系统错误及 `committed` 事实；主要错误及已提交 SHA 保留。
正常成功回执维持既有字段，独占创建、原子替换与 SHA256 并发校验保持。

Developer 相关回归 **283 passed / 1 skipped**，见 `issue52-final-green.txt`。
跳过项使用开发解释器检查 `halcon` 绑定；真实验收另用已有 Runtime 解释器。
Ruff 与 Mypy（56 个源文件）通过，见 `issue52-{ruff,mypy}.txt`。

## 集成验收记录

- #52 生产代码检查点：`6eb7724ad0d0e24e08f8749998d48a37eec0a5b0`。
- 独立 Reviewer 指出取消/超时源码清理边界的测试缺口；Developer 在
  `741a9bba6522ff9d655550233bdeaab771984300` 补充 12 个场景，覆盖返回超时/取消、
  传播 `CancelledError` 的 `finally` 清理及清理失败时保留原始异常诊断。
- 两票完整差异由同一 `review-test` teammate 统一复审和测试。
- 真实验收使用现有 Runtime Python，通过源码启动的 Runtime MCP stdio；创建与编辑各一轮，
  无 `--allow-root`，随后读取、非执行加载验证及显式执行。

## 最终独立验证

受验检查点：`2d98c89bdc7b80e8db00aea828bc5a511fd4fab7`，执行前工作树干净。

| 项目 | 实际结果 | 原始证据（证据根目录下） |
| --- | --- | --- |
| 相关自动化回归 | 402 passed / 1 skipped，42.47 s | `review-test-final-pytest.log` |
| Ruff | PASS | `review-test-final-ruff.log` |
| Mypy | PASS，56 个源文件 | `review-test-final-mypy.log` |
| 真实 Runtime MCP stdio | PASS，创建/编辑各一次 | `real-runtime-stdio.json`、`review-test-final-stdio.log` |
| 工具完整 Schema | Knowledge 7 / Runtime 14，与基线一致 | `tool-contract.json`、`review-test-final-schema.log` |

唯一跳过项是开发解释器中的 `test_runtime_worker.py:139`，原因是该解释器未安装 `halcon`。
真实 stdio 使用既有 `.venv-runtime/Scripts/python.exe`，实际 HALCON 版本为 **24.11.1.0**。
验收覆盖 `create(dry-run) → create → read → edit(dry-run) → edit → validate → run`，
未传 `--allow-root`，默认继承当前 Windows 用户权限。

- 实际执行输出：`NumRuns=[4]`、`Nested=[6]`、`IsThree=[0]`、`Text=['中文 <&> 引号']`。
- 创建前、创建后、编辑后、执行后临时目录清单均为 `[]`；检查发生在同一 Worker 存活期间。
- 创建及编辑候选均非执行加载成功；真正执行仅由最后的 `run_hdevelop` 显式触发。
- `run_id=run_20261112T092134716512_d5af0369`。
- 显式 validate：`run_20261112T092134654010_0012dc2a`。
- 创建候选 validate：`run_20261112T092133202887_506ea1d2`。
- 编辑候选 validate：`run_20261112T092134589711_7edc45a3`。
- 最终实际文件 SHA256：`4680721b9a9e1d98618cb590cea5146583daf5bcb93dbab0c8889499745dda10`。
  预测值、编辑回执、磁盘复核及执行后 SHA 一致。
- 同一 Worker PID `23596`，重启次数 `0`；连接结束回执 `close=ok/tree_stopped=true`。

实际文件 UTF-8 内容及字节数保存于 `final-source-snapshot.json`。
18 份原始 Runtime JSON / 日志归档至 `runtime-records/`，清单为 `archive-manifest.json`。
`review-test-final-receipt-check.log` 记录原始调用路径、run_id、SHA 和各阶段目录清单。
验收后已清理本轮三个临时脚本和测试工作目录，永久回归测试及原始证据保留。
清理前再次确认 `.hdevelop-create-*` / `.hdevelop-edit-*` 残留为零，见 `artifact-cleanup.json`。

独立审查的精确测试命令、Standards / Spec 两轴结论及 Test 判定由同一 `review-test` teammate
记录于证据根下 `review-test-final-report.md`，并绑定最终交付提交。
受验检查点之后仅追加本验收文档；最终核对 `src` 与 `tests` 树指纹相同，复用该轮真实执行证据。
`main` / `origin/main` 保持基线，GitHub #51 / #52 保持 OPEN。
