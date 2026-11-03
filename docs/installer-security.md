# Windows 安装与文件安全设计

> **范围变更（2026-10-23）**：Windows 多用户 / SID / ACL 测试及其阻塞门禁已**永久移除**
> （用户决策，见 [decisions.md](decisions.md)）。本文不再定义多账户 ACL 验收；
> 安装后的权限模型属部署环境责任，相关能力一律标注 **UNVERIFIED**。

## 已确认的安装决策
- Setup.exe，使用 Inno Setup 6 构建；Per-Machine 安装，需要管理员权限。
- 用户可自定义**唯一安装根目录**；内部按用途分子目录，不能在安装后悄悄另设可写数据位置。
- 安装器按用户勾选的 Agent 注册全局 MCP；未勾选的 Agent 不修改。
- 知识索引由管理员更新；程序本身不修改系统 ACL、不创建账户、不提权。
- 运行时不需要常驻 Windows 服务；AI 客户端启动 stdio 子进程。

## 目标布局（安装后）
```text
<chosen_root>\
  halcon-mcp.exe
  runtime\                       # 冻结 Python 运行时/依赖
  config\config.toml             # 官方资源路径/版本
  data\
    current.json                 # 当前生效版本的指针（M4）
    versions\knowledge-*.db      # 不可变的索引版本
  users\<account>\
    cache\
    logs\
```

`data/current.json` + `data/versions/` 是 M4 的发布结构：更新索引只新增版本文件
并原子切换指针，正在查询的客户端仍持有旧版本文件句柄，因此**更新不打断查询**。

## 文件与路径安全（本程序负责的部分）
- 官方资源目录**只读**：程序不写 HALCON 安装内容，也不写系统环境变量。
- 工具只接受内部索引 ID，绝不接受用户传入的文件路径；每次按需读取都复核
  目标位于已确认的官方资源根内，并逐级拒绝重解析点（junction/symlink）。
- 请求有明确上限：查询长度、`limit`/`offset`、`max_lines`、`max_chars`、超时。
- stdio stdout 只含 MCP 协议消息；日志与诊断走 stderr 或受控文件。
- 索引发布只使用 `data/` 之内相对路径；指针含绝对路径或 `..` 时拒绝。
- 索引更新失败（磁盘、写权限、指针替换失败）必须回滚并**保留旧索引可用**；
  绝不为了"清理"去强删被占用的文件或杀掉客户端进程。

## 安装与初始化（M5 已实现）
实现在 `packaging/halcon-mcp.iss`（Inno Setup 6）+ `src/halcon_mcp/install.py`（初始化）
+ `packaging/build_installer.sh`（构建）。目标机**不需要预装 Python**：`runtime` 由
PyInstaller `--onedir` 冻结进 `_internal/`。

1. 安装器要求管理员权限（`PrivilegesRequired=admin`），用户自选唯一安装根
   （`DefaultDirName={autopf}\HALCON-MCP`，升级时 `UsePreviousAppDir=yes`）。
2. 只部署本项目冻结产物；创建空目录 `config\ data\ users\ logs\`。
   安装包内**不含**任何 HALCON 示例、手册、DLL 或受限数据（构建时由
   `python -m halcon_mcp.packaging audit` 强制审计）。
3. 向导页「HALCON 24.11 安装位置」：先用 `HALCONROOT` 环境变量、再用卸载注册表项
   `InstallLocation`（只读）自动发现；两者都不可用时留空，安装照常完成，
   完成页提示手工执行 `halcon-mcp.exe setup --halcon-root <路径>`。
   用户在向导里填的路径必须含 `version.txt` 且以 `24.11` 开头，否则当场拒绝。
4. 安装后执行 `halcon-mcp.exe setup [--halcon-root <路径>]`：写 `config\config.toml`、
   构建索引、`integrity_check` + FTS + 计数自检，然后发布为
   `data\versions\knowledge-*.db` 并切换 `data\current.json`（M4 机制）。
   选择 Codex、Claude Code 后，安装器先在原始用户上下文核对与管理员安装账户
   的 `USERPROFILE`；一致时由提权安装进程执行 `lifecycle sync`，更新已验证归属本
   安装根的 JSON/TOML 同名条目，并将配置与指导文件路径记录在
   `config/installer-agent-owners.json`。不同账户、外部项目同名条目或注册失败会
   明确报告并保留原配置。成功后原始用户上下文仍运行指导区块安装命令。
   回执写入 `agent-registration.txt`；静默安装跳过客户端注册。
## 数据保留与升级
- **升级**：`AppId` 固定（跨版本不变，因此是升级而不是并装两份）；只重写程序文件
  与 `_internal\`，`config\ data\ users\ logs\` 原样保留。若 `config.toml` 已存在，
  `setup` 默认沿用其中的 HALCON 路径不再重新猜测；该路径失效时给出结构化错误并
  提示 `--halcon-root`，不会静默改配置。索引内容未变时 M4 的幂等发布不新增版本。
- **回滚/保留版本**：`data\versions\` 默认保留 2 个版本；`index cleanup` 只删未被
  占用的旧版本，被占用的只报告。
- **卸载**：`InitializeUninstall` 先枚举当前安装根下的 exe 与专用 Python Worker，
  如存在进程则交互询问自行关闭/重查、显式确认强制停止或取消卸载。静默卸载存在
  活跃进程时直接中止；不尝试强制杀进程。随后通过卸载环境支持的 `Exec` 调用
  `lifecycle remove`，依据原始用户安装时记录的配置路径和精确启动文件路径/
  参数清理归属本安装的 Codex/Claude Code MCP 与 HALCON MCP 标记指导区块，
  保留其它项目配置。清理结果在删文件前写入 `logs/uninstall-registration.txt`；
  用户如选择删除全部数据，该日志一并删除，默认保留配置、知识索引与日志。
  不使用卸载阶段不受支持的 `ExecAsOriginalUser`。
## 更新一致性
- 只读客户端不使用 WAL（共享目录可能不可写 -wal/-shm）；索引以 `journal_mode=DELETE`
  生成，只读连接用 `mode=ro` URI，打开后不产生任何旁路文件。
- Windows 上正被打开的文件不能替换/重命名/删除，因此发布采用
  「新版本文件 + 指针切换」，而**不是**覆盖 `knowledge.db`。
- 失败即回滚：指针保持旧值，新版本文件删除，旧索引继续可用。
- 重复更新幂等：源未变化时不新增版本文件、不改变指针（`built_at` 不漂移）。
- `index cleanup` 可手动删除旧版本；被占用的版本只报告，不强删。

## 已知限制与清理竞态
- `index cleanup` 曾用 `min_age_seconds=0` 立即清理临时文件，可能与并发
  `index update` 正在写的 `.build-*` 冲突。**M5 已修复**：临时文件名带创建者 PID，
  清理时用 Win32 `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` 判断存活，
  存活的归属进程文件绝不删除；只有 PID 不存在（或无法判定且已静置 600 秒）才回收。
  不使用 `os.kill(pid, 0)`——Windows 上 CPython 把它实现为 `TerminateProcess`。
- 安装路径在受保护目录、网络共享、只读或不支持所需语义的文件系统时给出清晰
  错误，而不是半途失败（由程序自身的写失败处理保证，非安装器预检）。

## UNVERIFIED 声明（不得宣称已通过）
- 多用户隔离、ACL 保护、跨用户读取/写入防护：**本项目不测试**。
- 真实管理员安装根下的只读发布行为：开发机以普通用户目录验证，未在受限
  安装根复现。
- **Setup.exe 的安装 / 升级 / 卸载行为**：安装包已编译，但**未在真实机器上运行**
  （任务约束禁止未经授权运行 Setup.exe 或做系统级安装）。因此「安装/升级/卸载在
  清洁机上的实际行为」仍为 **UNVERIFIED**；已验证的只是脚本可编译、静态契约、
  冻结产物可运行与初始化流程本身。
- 目标机无 Python 环境：冻结产物在开发机运行通过，**未在无 Python 的清洁机验证**。
- 数字签名：安装包**未签名**（不声称已签名）。
- Agent 全局注册：仅静态验证安装脚本与命令生成；真实 Codex/Claude Code 配置写入、
  版本兼容性及升级/卸载后的客户端状态仍为 **UNVERIFIED**。

## 开发机工具与产物边界
- 源码与所有构建中间产物：`D:\Halcon MCP`。
- Inno 编译器：`F:\Inno Setup 6\ISCC.exe`。
- 构建脚本参数化编译器路径，不将开发机路径写入最终安装包。
- HALCON 用户安装位置和示例目录由每台目标电脑现场发现；禁止发行版引用当前开发机的 F 盘路径。
