# G0 跨账户 ACL 验收操作指南（两个真实 Windows 标准用户）

- 适用阶段：**M0 / G0 门禁**（多用户安全前提）
- 工具：`scripts/g0_cross_user.py`（实现：`src/halcon_mcp/security/cross_user.py`）
- 当前状态：**UNVERIFIED**。本仓库尚未在两个真实标准账户下执行过该流程；
  任何「模拟」「单账户」「仅解析 DACL」的结果都**不能**把 G0 判为通过。

> 本工具是**开发期验收辅助**，不随安装包发布，不属于产品 v1 功能。

---

## 1. 为什么必须两个真实账户

Windows 的跨用户隔离由**访问令牌 + DACL + 完整性级别**共同决定。以下做法都
不能证明「A 读不到 B 的日志」：

| 做法 | 为什么不够 |
| --- | --- |
| 只用 `GetEffectiveRightsFromAclW` 解析 DACL | 不体现令牌组、受限 SID、Mandatory Integrity Level；这是**声称**而非**实测** |
| 同一账户用 `runas /user:B` 启动进程 | 需要输入 B 的口令（违规收集凭据），且会话上下文与真实登录不同 |
| 用管理员会话"模拟"降权 | 管理员默认对文件有 `SeBackupPrivilege`/`SeRestorePrivilege`，拒绝行为会被绕过 |
| 只跑 M0 的单账户探针（12 项） | 只能证明"当前用户与其他组"的边界，不能证明"用户 A vs 用户 B" |

**唯一可接受的证据**：用户 A 和用户 B 分别在**自己的 Windows 登录会话**中运行
`as-user`，产出含各自 SID 的实测结果；随后在 A 的会话里 `evaluate` 汇总。
若 B 的目录由 B 创建，A 在自己的会话里对 B 的目录做真实读/写尝试并被拒绝。

---

## 2. 目标布局与检查项（与 M0 探针完全一致）

工具在 `D:\Halcon MCP\tmp\m0-probe\g0-cross-<UTC时间>-<8位hex>\` 下合成：

```text
app\halcon-mcp.exe        # 合成 stub（不含任何 MVTec 官方二进制/内容）
runtime\
config\config.toml        # 合成配置 stub
data\knowledge.db         # 独立生成的 SQLite（FTS5，仅一条 'threshold 阈值'）
users\                    # 各用户创建自己的 <SID> 子目录
```

ACL 复用 M0 探针的两个函数（`probe._grant_users_read_only`、
`probe._grant_users_child_creation`），不另造一套：

| 对象 | 授予 |
| --- | --- |
| 沙箱根 / app / runtime / config / data | SYSTEM、Administrators 完全控制；**Users 只读执行（RX）** |
| users 根 | Users 仅 `(WD,AD,X)`（可创建子目录、不可继承）；CREATOR OWNER `(OI)(CI)F` |
| users\\<SID> | 仅该 SID 完全控制（由 `probe.create_private_dir` 设置） |

每个 `as-user` 会话执行的真实操作：

| 类别 | 检查 | 期望 |
| --- | --- | --- |
| 身份 | `identity_is_standard_user` | 当前令牌**不属于** Administrators |
| 共享读 | `shared_read_app_binary` / `shared_read_config` / `shared_read_knowledge_db` | 可读 |
| 共享写 | `shared_write_app_denied` / `shared_modify_exe_denied` / `shared_modify_config_denied` / `shared_modify_db_denied` / `shared_create_new_db_denied` | 全部 `PermissionError` |
| SQLite | `sqlite_fts5_readonly_query` / `sqlite_readonly_no_sidecar_write` | 查询命中，journal_mode 保持 delete，无 `-wal/-shm` |
| 私有目录 | `private_dir_create_own` / `private_write_own_log` / `private_dir_owner_matches` | 可首次创建、可写自己的日志、所有者 == 自己 SID |
| 跨用户 | `private_dir_other_read_denied[...]` / `private_dir_other_write_denied[...]` | 对**对方**私有目录的读/写均被拒绝 |
| 完整性 | `shared_hashes_match_manifest` | 三个共享文件哈希与 prepare 时一致（无人篡改） |

数据只有合成 stub 与独立 SQLite，**不涉及** `F:\Halcon24\...` 或任何 MVTec 商业内容。

---

## 3. 前置条件（需要用户自己确认）

1. 机器上已有**两个真实的 Windows 标准用户**（非 Administrators）。若还没有，
   由用户自行在「设置 → 账户 → 其他用户」创建；本工具**不创建、不修改**账户。
2. 第二个用户能访问 `D:\Halcon MCP`（至少能读取并在其中运行 Python）以及项目的
   `.venv`。这是**独立前提**：若 B 无权进入项目目录，需要用户自己决定如何授权，
   **本工具不会为了"让测试跑通"去放宽真实项目目录的 ACL**。
   若无法安全授权，请如实记为 **UNVERIFIED**，不要用管理员权限绕过。
3. 两个用户都能运行 `D:\Halcon MCP\.venv\Scripts\python.exe`。
4. **不要在管理员会话中执行**：`prepare` 会直接拒绝非标准用户。

---

## 4. 操作步骤（最短可靠路径）

> 全程由两个用户**分别登录**（Windows「开始 → 用户头像 → 切换用户」）。
> 不要共享口令，不要使用 `runas`，不要截图任何凭据。

### 步骤 1（用户 A 会话）：准备沙箱

```bash
cd "D:/Halcon MCP"
.venv/Scripts/python.exe scripts/g0_cross_user.py prepare
```

输出末尾会给出一行路径，例如：

```text
  --sandbox "D:\Halcon MCP\tmp\m0-probe\g0-cross-20261022T013000Z-1a2b3c4d"
```

**记下这一行**（可手工抄写/复制到自己的笔记，不含任何敏感信息）。

退出码：`0` 仅在全部 pass 时；本阶段正常结果是 **`2`（unverified，符合预期）**，
因为还没有第二个账户的证据。

### 步骤 2（用户 A 会话）：采集自己的证据

```bash
.venv/Scripts/python.exe scripts/g0_cross_user.py as-user \
  --role A --sandbox "D:\Halcon MCP\tmp\m0-probe\g0-cross-20261022T013000Z-1a2b3c4d"
```

终端会打印一行短摘要，例如：

```text
[as-user:A] verdict=unverified sid=S-1-5-21-...-1001 pass=16 fail=0 not-run=2 skipped=0
```

结果文件保存在 `...\users\<A的SID>\g0-result.json`（**仅 A 与管理员可读**）。
不要把这个文件复制到共享位置。

### 步骤 3（用户 B 会话）：切换用户后采集

Windows 切换到用户 B 登录，然后**在同一条路径**执行（B 不执行 `prepare`）：

```bash
cd "D:/Halcon MCP"
.venv/Scripts/python.exe scripts/g0_cross_user.py as-user \
  --role B --sandbox "D:\Halcon MCP\tmp\m0-probe\g0-cross-20261022T013000Z-1a2b3c4d"
```

期望看到 `pass=...` 且 `not-run=0`（此时 B 能看到 A 的私有目录，因此跨用户
读/写拒绝检查会真实执行）。同时 B 会得到一行：
`verdict=unverified`（因为 B 尚无对 A 结果的汇总）＋ 自己的 `result_file` 路径。

**只有 B 自己能读 B 的 `g0-result.json`**。把 B 的结果交给 A 的方式：

- B 在自己的终端里执行下面的命令，把**输出的一行**口头/手抄给 A；
- 或由 A 用**管理员**账户复制该文件（管理员读取用户文件属于越权读取证据，
  需用户明确知情同意；不建议作为默认做法）。

```bash
# B 在自己的会话执行：生成可安全转写的「证据摘要」（不含任何文件内容）
.venv/Scripts/python.exe - <<'PY'
import hashlib, json, os
from pathlib import Path
p = Path(os.environ["G0_RESULT"])          # 换成 B 自己的 result_file 路径
data = json.loads(p.read_text(encoding="utf-8"))
core = {k: data[k] for k in ("role", "sid", "sandbox_id", "elevated", "checks")}
print("[g0-peer] sha256=" + hashlib.sha256(
    json.dumps(core, sort_keys=True, ensure_ascii=False).encode()).hexdigest())
print(f"[g0-peer] role={data['role']} sid={data['sid']} sandbox_id={data['sandbox_id']} "
      f"elevated={data['elevated']} checks={len(data['checks'])} "
      f"non_pass={[c['name'] for c in data['checks'] if c['status'] != 'pass']}")
PY
```

> 若 B 无法在本机运行该命令，退化为：B 手工抄下 `summary_line` 与 `result_file`，
> 并把上面的 `[g0-peer]` 两行（哈希与统计）读给 A。**不要抄 JSON 全文**——
> 其中 `detail` 可能包含路径信息。

### 步骤 4（用户 A 会话）：汇总判定

A 回到自己的会话，把 B 的**结果文件**（若 B 已授权复制到 A 可读的位置，例如
A 自己的私有目录）或 B 转写的**等价 JSON** 作为 `--peer-result`：

```bash
.venv/Scripts/python.exe scripts/g0_cross_user.py evaluate \
  --sandbox "D:\Halcon MCP\tmp\m0-probe\g0-cross-20261022T013000Z-1a2b3c4d" \
  --peer-result "<B 的结果副本或等价 JSON>"
```

`evaluate` 会强制校验（任一不满足即 FAILED）：

- `peer_sid_differs_from_own`：对端 SID 与 A 不同；
- `peer_sandbox_id_matches`：对端结果来自**同一沙箱**（防拼接伪造）；
- `peer_not_elevated`：对端非提权会话；
- `peer_checks_all_pass`：对端全部检查为 pass；
- `peer_role_declared`：对端自述 `role=B`；
- `cross_user_private_read_denied[...]` / `cross_user_private_write_denied[...]`：
  **A 在自己的会话里对 B 的目录真实读/写并被拒绝**（不是解析 DACL）；
- `manifest_matches_files` / `sandbox_owner_is_creator`：共享文件未被篡改。

判定与退出码：

| 判定 | 含义 | 退出码 |
| --- | --- | --- |
| `VERIFIED` | 两个真实账户的证据齐全、一致，且 A 对 B 目录的真实读/写被拒 | `0` |
| `FAILED` | 出现了**失败的允许/拒绝断言**（例如 A 竟能读到 B 的日志、共享文件被改） | `1` |
| `UNVERIFIED` | 缺第二账户、缺对端结果、或存在 `not-run`/`skipped` 项 | `2` |

> `VERIFIED` 只代表**本工具覆盖的检查项**通过。是否构成 G0 通过，仍需主 Agent /
> 验收方结合其它证据（索引、安装器等）判定；本工具**不自行签 G0 PASS**。

### 步骤 5：清理

```bash
# 任一用户都可先删自己的私有目录（不触碰他人）
.venv/Scripts/python.exe scripts/g0_cross_user.py cleanup --sandbox "<路径>" --cleanup-own

# 由沙箱所有者 A 删除整个沙箱（会校验 marker/阶段/所有权）
.venv/Scripts/python.exe scripts/g0_cross_user.py cleanup --sandbox "<路径>"
```

清理规则：

- 只允许 `tmp/m0-probe` 的**直接子目录**、名字以 `g0-cross-` 开头、marker 合法、
  阶段为终态（`prepared`/`evaluated`/`failed`）；
- `prepare` 中断（阶段 `preparing`）时默认**拒绝**清理，需确认后加 `--force`；
- 对**他人拥有**的目录不执行任何 `icacls`，也不会删除；残留会作为证据保留，
  并建议对方在自己的会话执行 `--cleanup-own`；
- 删除失败会列出残留路径并返回失败，**不静默吞掉**。

---

## 5. 安全约束（工具做了什么、没做什么）

| 约束 | 实现 |
| --- | --- |
| 唯一可写根 | `tmp/m0-probe/<g0-cross-...>` 单层；复用 `probe._validate_probe_target` |
| 拒绝危险路径 | 项目根 / tmp 根 / 盘符根 / 家目录 / `src` / 旧 `tmp/acl-probe` / 相似前缀 / 嵌套 / 相对路径 |
| 重解析点 | 目标与整条祖先链 `lstat` 检查；marker 也检查；悬空 junction 用 `lexists` 语义 |
| 标记防伪 | marker 的 `magic` + `run_id == 目录名` + `user_sid == 目录所有者`（防"把别人目录伪装成沙箱"） |
| 不越权改 ACL | `_restore_owned_subtree` 逐项判断所有者，**跳过**他人拥有的路径（不做 `icacls`） |
| 不创建账户 | 不使用 `net user` / `runas`；用户需两个既有账户 |
| 不碰系统 | 不修改 `F:\Halcon24\...`、系统 ACL、环境变量、Agent 配置、仓库外目录 |
| 不写 C 盘 | 所有临时目录都在 `D:\Halcon MCP\tmp\` 下；`pytest` 的 basetemp 也在项目内 |
| 不泄漏日志 | 拒绝读取他人日志时只回报异常类型，**不回显内容**；结果文件只写自己的私有目录 |
| 合成数据 | stub 与独立 SQLite，`manifest.stub_kind = synthetic-stub-no-official-content` |

---

## 6. 常见情形与处置

| 情形 | 判定 | 说明 |
| --- | --- | --- |
| 只有一台机器、一个用户 | **UNVERIFIED** | 这是当前仓库的状态；不得据此宣称 G0 通过 |
| B 无法访问 `D:\Halcon MCP` | **UNVERIFIED** | 由用户决定是否授权；工具不会放宽项目 ACL |
| B 用管理员账户登录跑 `as-user` | **FAILED** | `identity_is_standard_user` 失败；管理员不是"普通用户"证据 |
| A 能读到 B 的 `g0-result.json` | **FAILED** | 说明私有目录 ACL 未隔离；立即停止并排查 |
| 共享文件哈希变了 | **FAILED** | 说明有人在会话中篡改了共享区，证据不可信 |
| `evaluate` 时缺 `--peer-result` | **UNVERIFIED** | 正常；补齐后重跑 |
| 清理时残留他人目录 | **UNVERIFIED** | 请对方 `--cleanup-own`；不越权删除 |

---

## 7. 需要用户明确同意的操作

执行前请用户确认以下几点（工具不会替用户做决定）：

1. 允许在 `D:\Halcon MCP\tmp\m0-probe\` 下创建临时沙箱并对其设置 ACL；
2. 允许在自己账户下**尝试**写入共享区与对方私有目录（预计全部被拒绝，
   若未被拒绝，说明隔离有缺陷，属于要报告的问题）；
3. 允许由自己决定如何把少量**非敏感摘要**交给对方（口令、完整日志、个人数据均不应传递）；
4. 若 B 无法访问项目目录，是否授权、如何授权，由用户决定；拒绝授权即记为 UNVERIFIED。

---

## 8. 复现命令清单（单账户部分，可在本机现在就做）

```bash
cd "D:/Halcon MCP"

# 自动安全单测（42 项，全部在项目内，只验证当前用户与路径/标记负例）
.venv/Scripts/python.exe -m pytest tests/test_g0_cross_user.py -q

# 单账户手工演练（结果必定是 unverified）
.venv/Scripts/python.exe scripts/g0_cross_user.py prepare
.venv/Scripts/python.exe scripts/g0_cross_user.py as-user --role A --sandbox "<路径>"
.venv/Scripts/python.exe scripts/g0_cross_user.py evaluate --sandbox "<路径>"
.venv/Scripts/python.exe scripts/g0_cross_user.py cleanup  --sandbox "<路径>"

# 门禁
bash scripts/check.sh
```
