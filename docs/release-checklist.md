# M6 发布清单（v0.1.0）

> 本清单是 v1 发布的**核对表**，不是「已完成声明」。每一项必须写清证据来源与状态：
> **PASS**（本机实际运行并留有证据）、**FAIL**（运行失败）、**UNVERIFIED**（未运行，
> 不得视为通过）。范围依据 [acceptance.md](acceptance.md)、[installer-security.md](installer-security.md)。

## 0. 制品

| 项 | 值 / 命令 |
| --- | --- |
| 版本 | `0.1.0`（`src/halcon_mcp/__init__.py`） |
| 安装包 | `dist\HALCON-MCP-0.1.0-Setup.exe` |
| 发行清单 | `dist\release-manifest.json`（冻结产物逐文件 SHA-256 + 安装包 SHA-256 + 签名状态） |
| 生成清单 | `python -m halcon_mcp.packaging manifest --frozen build/pyinstaller/dist/halcon-mcp --installer dist/HALCON-MCP-0.1.0-Setup.exe --out dist/release-manifest.json` |
| 完整构建 | `bash packaging/build_installer.sh`（冻结 → 产物审计 → 许可证审计 → 编译 → 清单） |

发布前必须核对 `dist\release-manifest.json` 里的 `installer.sha256` 与实际分发文件一致，
并确认 `installer.signed` 与真实签名状态相符（当前为 `false`）。

## 1. 构建与门禁

| # | 检查 | 命令 | 状态 |
| --- | --- | --- | --- |
| 1.1 | 依赖锁一致性 | `bash scripts/check_deps.sh` | PASS |
| 1.2 | 静态检查 | `ruff check src tests scripts packaging` | PASS |
| 1.3 | 类型检查 | `mypy`（strict，src 22 文件） | PASS |
| 1.4 | 单元/集成测试 | `HALCON_MCP_STRICT_SKIPS=1 pytest -q -rs` | PASS |
| 1.5 | 工程总门禁 | `bash scripts/check.sh` | PASS |
| 1.6 | 冻结产物审计（不含 HALCON 内容） | `python -m halcon_mcp.packaging audit build/pyinstaller/dist/halcon-mcp` | PASS |
| 1.7 | 运行时依赖许可证审计 | `python -m halcon_mcp.packaging licenses` | PASS |
| 1.8 | 冻结产物安装后初始化探针 | `python scripts/probe_frozen_install.py` | PASS |

## 2. 真实 HALCON 24.11.1 功能回归（源码与冻结产物各一轮）

| # | 检查 | 状态 |
| --- | --- | --- |
| 2.1 | 资源发现（版本严格 24.11.x，定位 operators/examples/manuals） | PASS |
| 2.2 | 索引构建规模与耗时（2387 算子 / 1002 示例 / 1599 指南） | PASS |
| 2.3 | 版本化发布 + 并发只读更新 + 幂等（`versions/` + `current.json`） | PASS |
| 2.4 | 七工具 stdio 往返（initialize / tools/list / tools/call） | PASS |
| 2.5 | 精确算子签名与官方帮助页逐字一致 | PASS |
| 2.6 | 示例检索 + 按行读取（展平行号 + 原始 XML 物理行号，无重叠翻页） | PASS |
| 2.7 | 中文 → 英文映射检索有命中且不冒充语义检索 | PASS |
| 2.8 | 指南按主题/章节检索，`total` 为真实总量、可翻页 | PASS |
| 2.9 | 输出截断（超长算子描述、`limit`、`max_chars`、query 长度） | PASS |
| 2.10 | stdout 仅协议消息（完整会话逐行可解析，诊断在 stderr） | PASS |
| 2.11 | 离线可用（`origin` 恒为 `local`，无在线抓取失败路径） | PASS |
| 2.12 | 任意 cwd 启动 exe：安装根 = exe 目录 | PASS |
| 2.13 | 客户端手动命令契约（codex / claude 文本，安装器不执行） | PASS |

复现命令：`python scripts/e2e_real_halcon.py`（源码）、
`python scripts/probe_frozen_install.py`（冻结产物，合成资源树）、
真实资源七工具核对见 `tmp/m6-implementation-report.md` 的证据表。

## 3. 安装包（需要真实机器 / 管理员权限）

| # | 检查 | 状态 |
| --- | --- | --- |
| 3.1 | Setup.exe 编译成功、体积与 SHA-256 记录 | PASS（构建机） |
| 3.2 | 清洁机全新安装 | **UNVERIFIED**（任务约束禁止运行 Setup.exe） |
| 3.3 | 升级安装（保留 config/data/users，`AppId` 不变） | **UNVERIFIED** |
| 3.4 | 卸载「保留数据」与「删除数据」两条路径 | **UNVERIFIED** |
| 3.5 | 静默安装/卸载（`/SILENT`） | **UNVERIFIED** |
| 3.6 | 无 Python 清洁机运行冻结产物 | **UNVERIFIED**（仅开发机验证） |
| 3.7 | 数字签名 | **UNVERIFIED / 未签名**（PE 证书表为空，不声称已签名） |
| 3.8 | 杀毒软件误报与首次启动延迟 | **UNVERIFIED**（未测） |
| 3.9 | Windows 多用户 / ACL / 跨用户防护 | **UNVERIFIED 且不在测试范围**（2026-10-23 决策永久移除） |

## 4. 客户端手动接入（需人工在真实客户端执行）

| # | 检查 | 状态 |
| --- | --- | --- |
| 4.1 | 命令文本正确（指向安装根 exe、以 `serve` 结尾） | PASS（自动化断言 + 真实验证） |
| 4.2 | Codex CLI 实际接入并列出七工具 | **UNVERIFIED**（未修改任何客户端配置） |
| 4.3 | Claude Code 实际接入并列出七工具 | **UNVERIFIED** |
| 4.4 | 客户端 UI 中的工具调用回归 | **UNVERIFIED** |

## 5. 内容与授权

| # | 检查 | 状态 |
| --- | --- | --- |
| 5.1 | 安装包不含 `.hdev/.hdvp/.hdpl/.pdf/.dvp` 与 HALCON DLL | PASS（audit 强制） |
| 5.2 | 源码仓库不含受限官方文件（`git ls-files` 扫描） | PASS |
| 5.3 | 运行时依赖许可证全部允许再分发（无 GPL/AGPL/未知） | PASS |
| 5.4 | 索引内容来自用户本机合法安装，不发散官方文件 | PASS（设计约束 + 审计） |
| 5.5 | 版权口径（M4 遗留 P2-5）产品决策 | **UNVERIFIED**（仍待决策） |

## 6. 已知限制（发布说明必须保留）

- 仅 HALCON 24.11.x + HDevelop 签名；不提供 C#/Python/C++ 调用形式。
- 指南只提取文本；PDF 图表/公式无法提取时返回 `extraction_note`，不编造内容。
- 中文检索依赖 `src/halcon_mcp/knowledge/query.py` 中人工维护的 `CN_TERMS` 表
  （未映射的中文词会被丢弃，不做逐字拆分）；不假装有语义向量模型。
- `index rollback` 未提供；旧版本文件保留在 `data/versions/`，指针可手工回指。
- 安装后的权限模型属部署环境责任（UNVERIFIED）。

## 7. 发布动作

1. `bash scripts/check.sh` → `ALL CHECKS PASSED`。
2. `python scripts/e2e_real_halcon.py` → `REAL_HALCON_E2E: PASS`（有本机 HALCON 时）。
3. `bash packaging/build_installer.sh` → `PACKAGING_BUILD: PASS`，记录 `sha256`。
4. 在清洁 Windows x64 + HALCON 24.11 机器上按 §3 逐项执行，把结果写回本清单。
5. 只有 §3/§4 的 UNVERIFIED 项被真实执行并转 PASS 后，才能对外声明「安装/接入已验证」。
