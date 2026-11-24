# Issue #60 R1–R4 返修复验

林爷，产品固定提交为 `1056270205da63389d9a52bf47ad8369502b45c6`，起点为 `4f19eed4d365724c7b7d7622aff6866f86db10df`。本入口支持对 main 或其他候选源码树进行同样的真实验收。

将 `repair-reproduction.zip` 解压到全新的 D 盘目录，从待验收工作树运行：

```bash
PYTHONIOENCODING=utf-8 PYTHONDONTWRITEBYTECODE=1 \
  'D:/Halcon MCP/.venv/Scripts/python.exe' 'D:/解压目录/reproduce.py' \
  --source-root 'D:/待验收源码树' \
  --evidence-root 'D:/全新且尚不存在的证据目录'
```

`--artifact-root` 与 `--evidence-root` 同义。可另传 `--test-python`、`--runtime-python`、`--halcon-root`；默认 Runtime Python 为 `D:/Halcon MCP/.venv-runtime/Scripts/python.exe`，HALCON 安装为只读 `F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady`。

输入包含 107 项必要历史输入、Reviewer 新增七项、Knowledge 协议探针和本轮 17 项补充。补充用例覆盖生成器真实异常的公开 API/stdio、实际 Worker 加载前拒绝/真实加载失败/加载后拒绝/成功/import-only，以及活进程、退出进程、冲突、未知原生探测、中文退出和引号依赖路径。故障注入和正常原生运行分别记录。

入口串行运行 29 项、14 项 HALCON、16 项生命周期、31 项 stdio、Reviewer 七项、本轮 17 项、旧 Runtime 四模块当前与固定 `4c5e8f8dd8380e71777c8954e9b637e8a17c975e` 对照、Knowledge 及静态检查。旧 Runtime 两侧均保留真实 `226 passed / 3 failed / 1 skipped` 与退出码 1；其余集合应通过，入口整体退出码为 0。

每个命令、环境、真实退出码、耗时及日志 SHA 保存在 `commands.json`。实际源码身份前后对照、原始 stdio、run/owner、Worker PID/epoch 和阶段事件保存在证据根。所有缓存、配置、临时文件和测试产物固定到该 D 盘根。

验收后按创建清单归档并核 SHA，再清理本轮恢复/生成的临时 Python；原始输入 ZIP、失败记录和归档继续保留。默认 validate 保持零执行，显式 run 单独授权；本票算法准确性为 UNVERIFIED。
