# HALCON Knowledge MCP

面向 HALCON 开发者的本地知识型 MCP 服务，帮助 AI 按需查阅 MVTec HALCON 24.11 的 HDevelop 算子、官方范例、官方技术指南。

> **项目状态（2026-10-23）：M1–M6 已实现**——资源发现、算子签名解析、SQLite FTS5 索引、官方示例/指南读取、七个 MCP 工具的 stdio 服务、索引的版本化发布/并发读取/失败回滚/幂等更新，以及 **Setup.exe 安装、升级、卸载与安装后自动初始化**（无需预装 Python）。M6 完成了真实 HALCON 24.11.1 的七工具回归、许可证审计与发行清单（见 [`docs/release-checklist.md`](docs/release-checklist.md)）；**清洁机实际安装/升级/卸载、数字签名、杀软行为与客户端 UI 接入仍为 UNVERIFIED**，不得视为已验证。
>
> **安全范围说明**：项目已按用户决策**永久移除** Windows 多用户 / SID / ACL 测试及其门禁。下述安全能力均标注 **UNVERIFIED**，不得视为已验证：多用户隔离、安装目录 ACL 保护、跨用户数据防护。程序自身保证的是：官方资源根边界、拒绝路径穿越与重解析点、只读官方源目录、请求限额、stdio stdout 纯协议。

## 快速开始（开发机 / 已有 Python 环境）

```bash
# 1) 发现本机 HALCON 24.11 并写入配置（安装根默认取项目目录，可用 --home 指定）
python -m halcon_mcp.cli.main --home <安装根> init

# 2) 建立索引（官方资料多时约 20–40 秒；重复执行是增量重建）
python -m halcon_mcp.cli.main --home <安装根> index update

# 3) 只读诊断（配置/资源/索引是否可用）
python -m halcon_mcp.cli.main --home <安装根> doctor

# 4) 查看索引发布状态（当前版本、版本清单、哈希一致性、残留临时文件）
python -m halcon_mcp.cli.main --home <安装根> index status

# 5) 以 stdio 启动 MCP 服务（stdout 只有协议消息，日志走 stderr）
python -m halcon_mcp.cli.main --home <安装根> serve
```

### 索引更新与并发查询

索引不是单个被覆盖的文件。`index update` 会：

1. 在 `data/.build-*` 建新库并 `PRAGMA integrity_check`；
2. 发布为 `data/versions/knowledge-<时间戳>-<sha8>.db`（只新增，不触碰旧文件）；
3. 原子切换 `data/current.json` 指针。

因此**正在查询的客户端不会被打断**（Windows 不允许替换被打开的文件，旧版本
继续被已有连接持有），新连接自动读新版本。指针切换失败会回滚，旧索引保持可用。
源文件没变时重复更新不产生新版本（幂等）。

其他命令：`index verify`（完整性/哈希校验）、`index cleanup`（删除旧版本与残渣；
被占用的只报告不强删）、`index update --keep N`（保留版本数，默认 2）。

本机验证命令：`bash scripts/check.sh`（依赖锁、ruff、mypy、pytest、
MCP SDK 冒烟、CLI）；真实 HALCON 端到端：`python scripts/e2e_real_halcon.py`；
知识查询效率对照：`python scripts/e2e_m13_knowledge_efficiency.py`。

### 一次核对多个算子（M13，仍是七个工具）

`get_operator` 增加两个**可选**参数，单名旧调用行为不变：

```python
get_operator(batch=["threshold", "connection", "area_center"], detail="compact")
```

- `batch` 最多 10 个名称，按请求顺序返回，来源与版本照常给出；
- `detail="compact"` 只返回 `signature/one_liner/version/source`，不返回最长 4000
  字符的 `description` 与整张参数表；
- 名称查不到时看 `kind`：`procedure` 表示它是官方 procedure 库成员（如
  `disp_message`），`unknown` 才需要换关键词检索；两者都**不会**给出算子签名。
  procedure 的 `call_form` 是平铺参数列表（含对象参数）；同名 definition 出现在
  多个库文件时会带 `ambiguous=true` 与 `candidates[]`，必须按候选选库文件。

### 生成可加载的 .hdev（M7）

HALCON 24.11 的 `.hdev` / `.hdvp` 是 **UTF-8 XML**，把纯文本代码改名成 `.hdev`
会被 `hrun.exe` 拒绝（`The file is not a valid XML file`）。CLI 提供生成与校验：

```bash
# 生成最小可加载脚本（含 main：注释 + dev_update_off/on）
python -m halcon_mcp.cli.main hdev new coins.hdev

# 生成 procedure 库骨架（.hdvp 只能被 import，不能直接当脚本执行）
# 文件名须与 procedure 名一致：HALCON 的外部调用名取文件主名（stem）
python -m halcon_mcp.cli.main hdev new lib.hdvp --procedure lib

# 同时生成验证 driver（lib_verify.hdev：import lib.hdvp 后真实调用 lib ()）
python -m halcon_mcp.cli.main hdev new lib.hdvp --procedure lib --verify-driver

# 在脚本里再带一个 procedure 骨架
python -m halcon_mcp.cli.main hdev new coins.hdev --procedure helper

# 校验已有文件：给出 XML 物理行 + body 展平行定位
python -m halcon_mcp.cli.main hdev check coins.hdev --require-main
```

生成后**必须先真实加载**再接算法：

```bash
hrun.exe -b -P "coins.hdev"                  # 退出码 0 = 严格加载通过
hrun.exe -b -P --dump=CoinCount "coins.hdev" # 需要变量值

# .hdvp 不能被直接运行（exit 127）；用 driver 验证：
hrun.exe -b -P "lib_verify.hdev"             # import 只登记文件、不解析 body，
                                             # 必须真实调用一次才能暴露库内错误
```

`hdev check` 只证明 XML 与节点结构没问题，**不证明**算子调用合法，更不证明算法
结果正确；没有 `hrun` 退出码 0 与变量输出，就应如实标注"未在 HALCON 运行过"。
真实 HALCON 覆盖：`python scripts/e2e_m7_hdev.py`（无 HALCON 时打印 SKIP，不伪造 PASS）。

### 真实执行 HDevelop 脚本（M9，可选 Runtime）

执行是**独立可选服务**，与上面的只读知识 MCP 进程/权限分离：知识 MCP 仍然只有
七个工具、不执行 `.hdev`。执行需要本机 HALCON 24.11 + 官方 Python 绑定
（`mvtec-halcon`），装在独立 Runtime 环境里：

```bash
# 1) 一次性准备（不入库；.venv-runtime/ 已在 .gitignore）
python -m venv .venv-runtime
.venv-runtime/Scripts/python.exe -m pip install --no-input "mvtec-halcon==24111.0.0"

# 2) CLI 直接跑（诊断走 stderr；--json 时 stdout 只有结果 JSON）
python -m halcon_mcp.cli.main runtime validate "halcon test/detect_coins.hdev"
python -m halcon_mcp.cli.main runtime run "halcon test/detect_coins.hdev" \
    --constant DynOffset=12 --output CoinCount --output Area --mode items --json
python -m halcon_mcp.cli.main runtime variables <run_id> --name Area --limit 4

# 3) M10：执行后在同一会话里检查对象与灰度统计（引用不跨进程，故用 --script）
python -m halcon_mcp.cli.main runtime inspect --script "halcon test/detect_coins.hdev" \
    --object SelectedRegions --metric count --metric area --detail items --limit 4 --json
python -m halcon_mcp.cli.main runtime inspect --script "halcon test/detect_coins.hdev" \
    --region SelectedRegions --image Image \
    --metric mean --metric stddev --metric variance --limit 3 --json

# 4) 启动 Runtime MCP（M10 起五工具：validate_hdevelop / run_hdevelop /
#    get_run_variables / inspect_runtime / release_runtime_objects）
python -m halcon_mcp.cli.main runtime serve \
    --allow-root "D:/Halcon MCP" \
    --runtime-python "D:/Halcon MCP/.venv-runtime/Scripts/python.exe"
```

要点（完整契约见 [`docs/runtime-mcp-interface.md`](docs/runtime-mcp-interface.md)）：

- 返回 `run_id`、`exit_status`、HALCON 版本、脚本/输入 SHA-256、错误位置
  （`body_line` = body 节点序号、`physical_line` = 文件行）、耗时和变量数值摘要；
- Tuple 默认摘要，按 `limit`/`offset`/`mode=items` 取真实元素，永远带 `truncated`；
- 参数化**优先** Procedure 输入参数；老程序的内部 `:=` 常量只能在**隔离目录的
  临时 XML 副本**里改写，用户原始 `.hdev` / PNG 字节不变（执行后复核 SHA-256）；
- 超时（124）/取消（130）会强制结束**整棵 Worker 进程树**，下一次运行自动重启；
- **M10**：`run_hdevelop` 的 `capture_iconic` / `capture_control` 把原始对象留在
  Worker 里，`inspect_runtime` 按 `object_ref`（HTuple/Image/Region/XLD）或
  `region_ref`+`image_ref`（灰度统计）取属性；引用只在 Worker 进程内有效，
  重启/释放/逐出后返回 `object_expired` 并说明原因；
- 真实验证：`.venv-runtime/Scripts/python.exe scripts/e2e_m9_runtime.py --workdir tmp/m9`，
  M10：`.venv-runtime/Scripts/python.exe scripts/e2e_m10_inspector.py --workdir tmp/m10`

## v1 范围
- Windows x64，HALCON 24.11.x，HDevelop
- 本地 stdio MCP Server；官方知识本地优先，MVTec 官方在线来源补充
- 官方算子 + 官方 HDevelop 示例 + 官方技术指南
- SQLite FTS5，无 Embedding，不运行 HDevelop 代码
- Setup.exe 机器级安装；全部安装内容在用户选定的一个根目录中；索引只读、由管理员更新

## 安装流程（M5）
1. 运行 `HALCON-MCP-<版本>-Setup.exe`（需要管理员权限），选择安装根目录。
   **目标机不需要预装 Python**：运行时已冻结在安装包的 `_internal\` 内。
2. 向导页「HALCON 24.11 安装位置」：安装器先用 `HALCONROOT` 与卸载注册表项
   自动发现；发现不了可以留空，安装照常完成，之后再手动指定：
   ```bash
   "D:\Tools\HALCON-MCP\halcon-mcp.exe" setup --halcon-root "F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady"
   ```
3. `setup` 会写入 `config\config.toml`、构建索引、自检
   （`integrity_check` + FTS + 计数）并发布到 `data\versions\`。
4. 安装器优先读取 `HALCON_MCP_RUNTIME_PYTHON`，并探测安装根或安装包旁的
   `.venv-runtime\Scripts\python.exe`；探测不到时才显示 Runtime Python 选择页。
   该解释器应安装 `mvtec-halcon`。向导还提供 Codex 与 Claude Code 两个 Agent 选项
   （默认都不勾选）。选中 Agent 后，两个 MCP 条目都会写入
   `HALCON_MCP_RUNTIME_PYTHON`。安装器随后注册两个全局 MCP：
   `halcon`（知识服务）与 `halcon-runtime`（Runtime 服务）；同样的四条命令保存到
   `<安装根>\client-commands.txt`，供复核或手动重试。每条注册动作的成功/失败状态、
   选择结果与可重试命令另存到 `<安装根>\agent-registration.txt`；注册失败只记录状态，
   程序文件安装照常完成。静默安装不执行任何注册。

CLI：`halcon-mcp.exe setup`（安装后初始化）、`init`、`doctor`、
`index update|verify|status|cleanup`、`serve`。

### 升级与卸载的数据处理
- **升级**：保留 `config\`、`data\`、`users\`、`logs\`；`setup` 沿用已有配置里的
  HALCON 路径；索引内容未变时不新增版本。
- **卸载**：交互卸载先询问是否移除当前用户 Codex / Claude Code 中的
  `halcon` 与 `halcon-runtime` 条目，并记录逐条结果；静默卸载跳过客户端清理。
  随后询问是否一并删除索引/配置/日志，默认**保留**。客户端清理回执保存为
  `<安装根>\uninstall-registration.txt`。
  删除时不会碰 HALCON 安装目录。

### 接入命令示例
假设安装于 `D:\Tools\HALCON-MCP`（实际路径以安装器输出为准）：

```bash
codex mcp add halcon --env "HALCON_MCP_RUNTIME_PYTHON=D:\Halcon MCP\.venv-runtime\Scripts\python.exe" -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" serve
codex mcp add halcon-runtime --env "HALCON_MCP_RUNTIME_PYTHON=D:\Halcon MCP\.venv-runtime\Scripts\python.exe" -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime serve
claude mcp add --transport stdio --scope user halcon -e "HALCON_MCP_RUNTIME_PYTHON=D:\Halcon MCP\.venv-runtime\Scripts\python.exe" -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" serve
claude mcp add --transport stdio --scope user halcon-runtime -e "HALCON_MCP_RUNTIME_PYTHON=D:\Halcon MCP\.venv-runtime\Scripts\python.exe" -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime serve
```

命令需在对应客户端版本核验。WebCodex 集成不在 v1 范围。

### 从源码构建安装包（开发机）
```bash
# 需要 Inno Setup 6；编译器路径可用 HALCON_MCP_ISCC 覆盖
uv sync --locked --extra dev --extra packaging
bash packaging/build_installer.sh          # 冻结 → 审计 → 编译 → 输出 SHA-256
bash packaging/build_installer.sh --frozen-only   # 只冻结，不编译安装包
```
构建脚本**不运行** Setup.exe、不安装软件、不改系统设置。

### 发行核对
```bash
# 运行时依赖许可证审计（拒绝强著佐权与未知许可证）
python -m halcon_mcp.packaging licenses

# 生成发行清单：冻结产物逐文件 SHA-256 + 安装包 SHA-256 + 签名状态
python -m halcon_mcp.packaging manifest \
  --frozen build/pyinstaller/dist/halcon-mcp \
  --installer dist/HALCON-MCP-0.1.0-Setup.exe \
  --out dist/release-manifest.json
```
完整发布前核对项与 UNVERIFIED 清单见 [`docs/release-checklist.md`](docs/release-checklist.md)。

## 开发与资料
- 开发机工作目录：`D:\Halcon MCP`
- Inno Setup：`F:\Inno Setup 6\ISCC.exe`
- 开发阶段、里程碑与验收门禁：[`docs/implementation-plan.md`](docs/implementation-plan.md)。
- 发布清单：[`docs/release-checklist.md`](docs/release-checklist.md)。
- 开发约束和架构细节详见 `AGENTS.md` 和 `docs/`。
- 原始 HALCON 文档、示例等属于 MVTec 官方资源，不预装或重新分发。
