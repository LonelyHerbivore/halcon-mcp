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
- 真实回执、最终测试结果与明确 Review/Test 结论在本检查点完成后追加。
