# G0 跨账户 ACL 验收操作指南（两个真实 Windows 标准用户）

- 适用阶段：**M0 / G0 门禁**（多用户安全前提）
- 工具：`scripts/g0_cross_user.py`（实现：`src/halcon_mcp/security/cross_user.py`）
- 当前状态：**UNVERIFIED**。本仓库尚未在两个真实标准账户下执行过该流程；
  任何「模拟」「单账户」「仅解析 DACL」的结果都**不能**把 G0 判为通过。
- 第九轮（2026-10-22）：针对第八轮独立审查的两条新阻断项（P1 新-1 junction
  写穿、P0 新-2 单账户伪造 `VERIFIED`）做了 fail-closed 整改，见 §9。
  整改后**仍然是 UNVERIFIED**——因为真实第二个标准账户的证据依旧不存在。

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
| 用**管理员账户**但"未提权"的会话 | UAC 过滤令牌不属于 Administrators，但账号本身是管理员；见下文「身份判定」 |

**唯一可接受的证据**：用户 A 和用户 B 分别在**自己的 Windows 登录会话**中运行
`as-user`，产出含各自 SID 的实测结果；随后在 A 的会话里 `evaluate` 汇总。
若 B 的目录由 B 创建，A 在自己的会话里对 B 的目录做真实读/写尝试并被拒绝。

### 1.1 身份判定：必须看**账号级**，不能只看令牌

Windows 给管理员账户发放两个令牌：**过滤令牌**（低权限，日常使用）与**链接令牌**
（提权）。过滤令牌本身不属于启用状态的 `BUILTIN\Administrators`，所以
`CheckTokenMembership` 会返回「不是管理员」——这**不足以**把一个管理员账号
当作「标准用户」。

**也不能反过来用「有无链接令牌」推断标准用户**：只有 UAC 拆分令牌才有链接令牌，
真实标准用户账户根本没有拆分令牌。第九轮复验实测证明，按旧判据真实标准用户会
被永久判成非标准用户，使整条验证链不可达（见 §10.1）。

本工具的做法（`identity_info()`）——三个互相独立的 OS 事实：

1. `TokenElevationType`：`Default(1)`＝非拆分、`Full(2)`＝提权、`Limited(3)`＝过滤；
2. 令牌 `TokenGroups` 中 `BUILTIN\Administrators` 的形态：
   `enabled`（提权/非拆分管理员令牌）、`deny-only`（UAC 过滤令牌）、`absent`；
3. `NetLocalGroupGetMembers(<本地化组名>)`（直接成员；组名由
   `LookupAccountSidW(S-1-5-32-544)` 解析得到，**不硬编码** `Administrators`）+
   `NetUserGetLocalGroups(LG_INCLUDE_INDIRECT)`（含**间接组**，覆盖域组嵌套；
   账户名由令牌 SID 解析，**不读 `USERNAME` 环境变量**）

由此得到四种明确分类，其余一律 `unknown` 并 fail closed：

| `class` | 判据 | 可作 G0 证据 |
| --- | --- | --- |
| `standard-user` | `Default` + 不在管理员组 + 无绕过特权 | **是** |
| `uac-filtered-admin` | `Limited` 或组为 `deny-only` | 否 |
| `elevated-admin` | `Full` 或 `IsUserAnAdmin()` 为真 | 否 |
| `admin-account` | `Default` + 组 `enabled`（UAC 关闭的管理员） | 否 |
| `unknown` | 任一查询失败 / 两事实冲突 / 域账户解析不出 | 否（fail closed） |

此外，`SeRestore`/`SeTakeOwnership`/`SeBackup`/`SeSecurity` 任一存在即判非标准用户
（这些特权可伪造所有者或绕过 DACL，使「所有者不匹配」失去证明力）。

因此在本机（`LAPTOP-OSP6QTKR\asus` 属于 Administrators）上：

- `prepare` 默认**拒绝执行**（退出码 3）；
- 若只为本机流程演练，可显式加 `--allow-admin-account`：沙箱会被写入
  `non_evidential_reason`，`prepare` / `as-user` / `evaluate` 都会多出一条
  `sandbox_evidence_eligible = NOT-RUN`，**整条链路永不 `VERIFIED`**。

### 1.2 能力边界：普通用户拥有沙箱 ≠ Per-Machine 安装根

`prepare`（默认模式）由当前普通用户创建并**拥有**沙箱根。Windows 的对象所有者
保留 `WRITE_DAC`，所以该用户可以随时给自己授权再篡改共享区——本仓库的独立审查
已实测复现（`icacls /grant *<self>:F` 后写入成功）。

因此：

| 模式 | 谁拥有沙箱根 | 能证明什么 | 不能证明什么 |
| --- | --- | --- | --- |
| 默认（普通用户准备） | 普通用户 A | A/B 之间**不主动改 DACL 时**的普通 IO 隔离；`users/<SID>` 私有目录的跨用户读/写被拒 | 普通用户无法**最终**篡改共享区（owner 可改 DACL） |
| `--admin-owned`（管理员准备，默认拒绝） | `BUILTIN\Administrators` | **仅** ACL 形态：管理员拥有的根下普通用户只有 RX | 真实安装包/磁盘布局；**尤其不能**作为 G0 跨账户证据（结论恒 UNVERIFIED，见 §10.2） |

`--admin-owned` 需要：

1. **用户明确授权**（它会在本项目沙箱内 `icacls /setowner` 与 `/grant:r`）；
2. 提权会话（未提权会直接拒绝）；
3. 只在 `tmp/m0-probe/g0-cross-*` 本项目沙箱内生效，**不使用 `/T`**，不触碰系统目录。

若用户不授权该阶段，就把它如实记为 **UNVERIFIED**，不要用管理员权限绕过。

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
| users\\<SID> | 仅该 SID 完全控制（由 `cross_user._create_private_dir` 设置）；**另加 `Users:(RC)`**，只授予「读取安全描述符」，供对端核实「真实所有者 == 声称的 SID」，不含任何内容读写 |

> **`users` 根没有 ListDirectory**，因此工具**不枚举**该目录。跨用户检查使用
> 「已知的对端 SID」直接拼路径访问（`TRAVERSE` 足够解析路径），不依赖列举
> 目录内容；详见 §1.1 与 §4 的说明。

每个 `as-user` 会话执行的真实操作：

| 类别 | 检查 | 期望 |
| --- | --- | --- |
| 身份 | `identity_is_standard_user` | **账号级**判定：非 UAC 拆分令牌（`TokenElevationType=Default`）+ 不在本机 Administrators（直接/间接）+ 无 `SeRestore`/`SeTakeOwnership`/`SeBackup`/`SeSecurity` 绕过特权；detail 会打印 `elevation_type`/`admin_membership`/`class` |
| 沙箱 | `sandbox_marker_intact` / `sandbox_evidence_eligible` | marker 合法；沙箱由标准用户准备（管理员演练沙箱为 NOT-RUN） |
| 共享读 | `shared_read_app_binary` / `shared_read_config` / `shared_read_knowledge_db` | 可读 |
| 共享写 | `shared_write_app_denied` / `shared_modify_exe_denied` / `shared_modify_config_denied` / `shared_modify_db_denied` / `shared_create_new_db_denied` | 真实 `ERROR_ACCESS_DENIED(5)`；**缺文件/路径错误也算 FAIL** |
| SQLite | `sqlite_fts5_readonly_query` / `sqlite_readonly_no_sidecar_write` | 查询命中，journal_mode 保持 delete，无 `-wal/-shm` |
| 私有目录 | `private_dir_create_own` / `private_write_own_log` / `private_dir_owner_matches` | 可首次创建、可写自己的日志、所有者 == 自己 SID |
| 跨用户 | `private_dir_other_read_denied[...]` / `private_dir_other_write_denied[...]` | 对**对方**私有目录的读/写被真实拒绝（仅 `ERROR_ACCESS_DENIED` 算通过）；探针**不写盘**——用 `CreateFileW` 申请 `FILE_READ_DATA`/`FILE_ADD_FILE` 由内核判定，并不跟随重解析点 |
| 完整性 | `shared_hashes_match_manifest` | 三个共享文件哈希与 prepare 时一致（无人篡改） |

数据只有合成 stub 与独立 SQLite，**不涉及** `F:\Halcon24\...` 或任何 MVTec 商业内容。

> **`as-user` 的结论上限恒为 `UNVERIFIED`。** 单个登录会话无法证明「另一个用户
> 拿不到我的数据」；即使本会话所有检查都是 PASS，工具也不会输出 `VERIFIED`。
> 只有 `evaluate` 在两侧证据齐全时才能给出 `VERIFIED`。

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
另外工具会提示 `evidence_provenance=machine-local-session`（本机会话）与
`ownership_model`（见 §1.2）。

### 步骤 3（用户 B 会话）：切换用户后采集并生成可交接的副本

Windows 切换到用户 B 登录，然后**在同一条路径**执行（B 不执行 `prepare`）：

```bash
cd "D:/Halcon MCP"
.venv/Scripts/python.exe scripts/g0_cross_user.py as-user \
  --role B --sandbox "D:\Halcon MCP\tmp\m0-probe\g0-cross-20261022T013000Z-1a2b3c4d" \
  --export "D:/Halcon MCP/tmp/g0-peer-B.json"
```

- `--export` 只接受**项目根内的绝对路径**，且**不能写回沙箱**（沙箱共享区只读）；
- 副本与 B 的私有原件逐字节相同（含 `result_sha256`），因此 A 能重算摘要；
- 该副本包含 SID、沙箱路径与检查项 `detail`，**不含**任何日志内容；
  放到 `tmp/` 下属于项目内临时文件，验收后应删除。

期望看到 `pass=...` 且跨用户项为 `pass`（此时 B 用 manifest 里的 `creator_sid`
直接访问 A 的私有目录，读/写都真实被拒）。B 的结论仍是
`verdict=unverified`（单会话上限）。

**手工转写（无法使用 `--export` 时的退化路径）**：B 在自己的终端把
`users\<B的SID>\g0-result.json` 的**全文**抄写到另一台/另一会话的
`tmp/g0-peer-B.json`（可先 `type` 打印再复制）。这需要人工复制 JSON：

- 必须**完整包含** `stage / role / sid / user / elevated / sandbox / sandbox_id /
  checks / notes / result_path / evidence_provenance / result_sha256` 全部字段；
- `checks` 必须包含全部 16 个必需检查项 + 至少各一条
  `private_dir_other_read_denied[...]` / `private_dir_other_write_denied[...]`，
  且**状态必须原样保留**（把非 pass 改成 pass 会让摘要不匹配而被判 FAILED）；
- 抄完后**不要改任何字符**（包括 `result_sha256`），否则 `evaluate` 报
  `peer_result_integrity = FAIL`；
- 抄写的内容会包含 SID 与本地路径，属机器内标识，**不要上传到任何外部服务**。

### 步骤 4（用户 A 会话）：汇总判定

A 回到自己的会话，把 B 的副本（`--export` 产物或人工转写的等价 JSON）作为
`--peer-result`：

```bash
.venv/Scripts/python.exe scripts/g0_cross_user.py evaluate \
  --sandbox "D:\Halcon MCP\tmp\m0-probe\g0-cross-20261022T013000Z-1a2b3c4d" \
  --peer-result "D:/Halcon MCP/tmp/g0-peer-B.json"
```

`evaluate` 会校验**两侧**（任一不满足即 FAILED）：

本账户结果（A 自己写的，也必须校验，防「本机结果是坏的/被改过」）：

- `own_result_present`：文件存在且结构完整（存在但残缺 → FAIL，不是 NOT-RUN）；
- `own_result_integrity`：重算 `result_sha256` 一致；
- `own_result_fields_match`：`stage=as-user`、`sandbox_id`、`sid`、`role`、
  `elevated=false` 与本会话一致；
- `own_result_covers_required_checks`：覆盖全部 16 个必需检查项；
- `own_result_no_failed_checks`：本账户结果里**没有任何 FAIL**；
- `own_result_complete`：除跨用户项外没有 NOT-RUN/SKIPPED。

对端结果（B 的，人工转写）：

- `peer_result_present` / `peer_result_integrity`：结构完整、摘要自洽；
- `peer_sid_differs_from_own` / `peer_sandbox_id_matches` / `peer_not_elevated` /
  `peer_role_declared`；
- `peer_result_covers_required_checks`：覆盖全部 16 个必需检查项
  （**只写 1 条 pass 的手抄 JSON 会被判 FAILED**）；
- `peer_checks_all_pass` / `peer_cross_user_checks_present`。

跨用户实测（A 会话中重新执行，不信任任何 JSON 结论）：

- `cross_user_private_read_denied[<B的SID后6位>]` /
  `cross_user_private_write_denied[<B的SID后6位>]`：A 对 B 的私有目录做
  **真实访问权检查**（`CreateFileW` 申请读/写权限，由内核按真实令牌与 DACL 判定），
  **只有真实 `ERROR_ACCESS_DENIED` 才算 PASS**；文件缺失/路径错误一律 NOT-RUN，
  绝不当作权限证据。探针**不创建、不修改任何文件**（第十轮起，见 §10.3）。

沙箱级：

- `sandbox_marker_valid` / `manifest_matches_files` / `sandbox_owner_is_creator`；
- `manifest_integrity`（`manifest_sha256` 自洽）与 `manifest_creator_matches_owner`
  （`creator_sid` 必须等于**实时**目录所有者）——第九轮新增；
- `evaluate_identity_is_standard_user`（evaluate 会话的**实时**账号级身份）与
  `sandbox_creator_not_administrator`（用本机 Administrators 组成员关系核验）——第九轮新增；
- `sandbox_evidence_eligible`：沙箱必须由标准用户账号准备。判据是
  **实时身份 + 实时所有者组成 + digest 自洽**，而不是 manifest 里可被改写的字段。

对端结果级（第九轮新增）：`peer_sid_is_real_account`——对端 SID 必须在本机
`LookupAccountSidW` 下解析为 `SidTypeUser`，虚构 SID 直接 FAIL。

> **信任边界（必须披露）**：`--peer-result` 是**操作者转写**的证据
> （`evidence_provenance="operator-transcribed"`）。本工具能校验其结构、摘要
> 自洽性与覆盖度，但**无法**在密码学上证明它确实由第二个账户产生、也无法
> 证明转写过程中未被人为编辑。A 侧自己做的跨用户实测是唯一独立的强证据。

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
| 不枚举对端 | `users` 根无 ListDirectory；只用 manifest/对端结果里的已知 SID 直访 |
| 拒绝≠缺失 | 只有 `ERROR_ACCESS_DENIED` 记为通过；`FileNotFoundError`/路径错误绝不冒充权限拒绝 |
| marker 防硬链接 | marker 的 `st_nlink` 必须为 1（防「校验的和写入的不是同一份」） |
| 转写可追溯 | 本机结果标 `machine-local-session`；`--peer-result` 一律标 `operator-transcribed` 并在 notes 中披露 |
| 管理员账户不可作证 | 账号级三事实判定（`TokenElevationType` + `TokenGroups` + 本机组直接/间接成员）；`unknown` 即 fail closed；`--allow-admin-account` 的沙箱永久非证据 |
| 本地化安全 | Administrators 组名由 `LookupAccountSidW(S-1-5-32-544)` 解析（德/法/中文系统均可用）；解析失败即不可判定，不回退英文名 |
| 环境变量不可信 | 账户身份来自令牌 SID（`TokenUser` → `LookupAccountSidW`），`USERNAME` 被污染不改变判定 |
| 矛盾身份 fail closed | `is_standard_user` 自身拒绝 `elevated=True` / `token_in_administrators=True` 等自相矛盾输入 |
| 绕过特权不可作证 | 令牌含 `SeRestore`/`SeTakeOwnership`/`SeBackup`/`SeSecurity` 时 `is_standard_user=False`（可伪造所有者或绕过 DACL） |
| 目录名不是身份 | 对端目录必须「真实所有者 == 声称 SID」且 SID 解析为真实用户；否则 FAIL 且零 I/O |
| 重解析点零 I/O | 对端目录/`logs/`/日志文件任一为重解析点 → 不做任何读/写，只报 NOT-RUN |
| 跨用户探针零写盘 | 读写都用 `CreateFileW` 访问检查（`FILE_FLAG_OPEN_REPARSE_POINT`），**不创建、不修改任何文件**；不存在写穿路径 |
| admin-owned 不可作证 | 该形态只证明 ACL 布局；`evaluate` 硬性追加 `admin_owned_not_g0_evidence=NOT-RUN`，结论恒 UNVERIFIED |
| manifest 空真防护 | 三个共享文件条目缺一即 `manifest_matches_files=FAIL`（不再是「0 files unchanged=PASS」） |

---

## 6. 常见情形与处置

| 情形 | 判定 | 说明 |
| --- | --- | --- |
| 只有一台机器、一个用户 | **UNVERIFIED** | 这是当前仓库的状态；不得据此宣称 G0 通过 |
| 当前账户是管理员（含"未提权"） | `prepare` **拒绝**（退出码 3） | 账号级判定（`class=uac-filtered-admin` 等）；演练需显式 `--allow-admin-account`，且永不 VERIFIED |
| 真实标准用户（非拆分令牌、无链接令牌） | 正常放行 | **第十轮修复**：不再因「无链接令牌」判为非标准用户（§10.1） |
| 身份查询失败 / 两事实冲突 | `prepare` 拒绝，`as-user` FAIL | `class=unknown` 一律 fail closed，不假定为标准用户 |
| 域登录、`NetUserGetLocalGroups` 返回 2221（本机无同名账户） | **UNVERIFIED**（`class=unknown`） | 域不可达时显式不可判定；不会因为「查不到组」就假定非管理员 |
| `USERNAME` 被改成别的账户 | **无影响** | 身份来自令牌 SID；实测 4 种污染取值结论不变 |
| 非英文 Windows（德/法/中文） | 正常工作 | 组名由 well-known SID 解析得到；实测本机 `("管理员")` 返回 2220 而解析名可用 |
| 用 `--admin-owned` 沙箱做 G0 判定 | **UNVERIFIED**（硬性） | 该形态只证明 ACL 布局；G0 证据必须来自两个真实标准用户各自的会话 |
| B 无法访问 `D:\Halcon MCP` | **UNVERIFIED** | 由用户决定是否授权；工具不会放宽项目 ACL |
| B 用管理员账户登录跑 `as-user` | **FAILED** | `identity_is_standard_user` 失败；管理员不是"普通用户"证据 |
| A 能读到 B 的 `g0-result.json` | **FAILED** | 说明私有目录 ACL 未隔离；立即停止并排查 |
| 对端日志文件缺失但目录存在 | **NOT-RUN** | 不是权限证据；确认 B 是否完整跑完 `as-user` |
| 对端结果被手改（未重算摘要） | **FAILED** | `peer_result_integrity` 失败；重新导出而非手改 |
| 对端结果只有 1 条 pass | **FAILED** | `peer_result_covers_required_checks` 失败；必须完整覆盖 |
| 对端 SID 在本机不是真实账户 | **FAILED** | `peer_sid_is_real_account` 失败；单账户伪造 peers 的直接堵口 |
| `users/<SID>` 目录所有者 ≠ 目录名 | **FAILED** | `owner-mismatch`：目录名不构成身份，且**不做任何 I/O** |
| 对端目录是 junction/symlink | **NOT-RUN**（零 I/O） | 明确拒绝跟随；不会被计为通过，也不会写穿 |
| manifest 被所有者改写后重算摘要 | 仍**非 VERIFIED** | 静态摘要不是认证；资格判定改用实时身份 + 实时所有者组成 |
| 共享文件哈希变了 | **FAILED** | 说明有人在会话中篡改了共享区，证据不可信 |
| `evaluate` 时缺 `--peer-result` | **UNVERIFIED** | 正常；补齐后重跑 |
| 提供了 `--peer-result` 但解析失败 | **FAILED** | 坏输入（残缺/截断），不是"还没做" |
| 清理时残留他人目录 | **UNVERIFIED** | 请对方 `--cleanup-own`；不越权删除 |

---

## 7. 需要用户明确同意的操作

执行前请用户确认以下几点（工具不会替用户做决定）：

1. 允许在 `D:\Halcon MCP\tmp\m0-probe\` 下创建临时沙箱并对其设置 ACL；
2. 允许在自己账户下**尝试**写入共享区与对方私有目录（预计全部被拒绝，
   若未被拒绝，说明隔离有缺陷，属于要报告的问题）；
3. 允许由自己决定如何把结果副本交给对方（`--export` 产物含 SID 与本地路径，
   不含日志内容；口令、完整日志、个人数据均不应传递）；
4. 若 B 无法访问项目目录，是否授权、如何授权，由用户决定；拒绝授权即记为 UNVERIFIED；
5. **仅当用户明确要求做 Per-Machine ACL 形态演练时**，是否授权运行
   `prepare --admin-owned`（需提权；只改本项目沙箱内的 ACL，不使用 `/T`，
   不碰系统目录）。该演练结论恒 UNVERIFIED，**不能替代** G0 证据；
   不授权就不做，并如实记为 UNVERIFIED。

---

## 8. 复现命令清单（单账户部分，可在本机现在就做）

```bash
cd "D:/Halcon MCP"

# 自动安全单测（129 项，全部在项目内，只验证当前用户与路径/标记/判定负例）
.venv/Scripts/python.exe -m pytest tests/test_g0_cross_user.py -q

# 单账户演练（当前账户若是管理员，必须显式允许；结果必定不是 verified）
.venv/Scripts/python.exe scripts/g0_cross_user.py prepare              # 标准用户：直接跑
.venv/Scripts/python.exe scripts/g0_cross_user.py prepare --allow-admin-account   # 仅本机演练
.venv/Scripts/python.exe scripts/g0_cross_user.py as-user --role A --sandbox "<路径>"
.venv/Scripts/python.exe scripts/g0_cross_user.py evaluate --sandbox "<路径>"
.venv/Scripts/python.exe scripts/g0_cross_user.py cleanup  --sandbox "<路径>"

# 门禁
bash scripts/check.sh
```

> 本机当前账户（`asus`）属于 Administrators，因此 `prepare` 默认返回 **3（refused）**。
> 这只说明「本机没有可用的标准用户证据」，**不是** G0 的任何形式的通过。

---

## 9. 第九轮整改（2026-10-22）：堵住单账户假绿与重解析点写穿

触发来源：`tmp/m0-g0-cross-user-review-round8.md`（第八轮独立复验，`outcome=failed`）。
本轮只改**验证工具自身**，不扩大产品功能范围。

### 9.1 新-1（P1）：已识别的重解析点仍被跟随写入 → 现在零 I/O

| 项 | 第八轮实测 | 现在 |
| --- | --- | --- |
| 对端目录 = junction | `state=undetermined` 但仍执行读/写，`g0-intrusion.txt` 写穿到目标目录 | `state != present` **一律不做任何 I/O**，两条检查都是 NOT-RUN（detail 写明「不是权限证据」） |
| 写探针文件 | 固定名 `g0-intrusion.txt` + `ab` 追加（会打开既有文件） | 第九轮改为随机名 + `O_EXCL`；**第十轮起完全不再写盘**（`CreateFileW(FILE_ADD_FILE)` 访问检查），见 §10.1 |
| `logs/` 或日志本身是重解析点 | 未检查 | `_reparse_blocker` / `_plain_file_blocker` 先判类型，命中即 NOT-RUN |
| TOCTOU | 无 | 探测前后各复核一次目录状态；期间变化则整体判 FAIL（`toctou:*`） |

### 9.2 新-2（P0）：单账户伪造 `VERIFIED` → 现在无处可骗

第八轮的绕过链是「**目录名 ≠ 身份**」+「**manifest 字段无保护**」+「**evaluate 不查身份**」，
以下三条现在都堵住：

| 环节 | 第八轮 | 现在 |
| --- | --- | --- |
| 对端目录可信度 | 只判「是目录/不是重解析点」，不查所有者 → 自建 `users/<虚构 SID>` + deny ACE 即可造出「被拒」 | `_peer_dir_state` 要求 **实际所有者 == 声称 SID** 且该 SID 经 `LookupAccountSidW` 解析为 `SidTypeUser`；否则 `owner-mismatch`/`not-a-real-account` → **FAIL，且零 I/O** |
| 对端结果里的 SID | 只校验「与自己不同」 | 新增 `peer_sid_is_real_account`（OS 事实），虚构 SID → FAIL |
| manifest 可信度 | 只读 `non_evidential_reason` 字段（所有者可清空） | 新增 `manifest_sha256` 自洽检查 + `manifest_creator_matches_owner`（对实时所有者）；**且** `sandbox_evidence_eligible` 改为**实时身份 + 实时所有者组成员**联合判定 |
| evaluate 会话身份 | 不重新探测 | 新增 `evaluate_identity_is_standard_user`：每次实时 `identity_info()`，非标准用户 → NOT-RUN（结论上限 UNVERIFIED） |
| 管理员账户演练 | 依赖 manifest 字段 | 新增 `sandbox_creator_not_administrator`：用 `NetLocalGroupGetMembers` 读**本机 Administrators 成员**，所有者在内 → NOT-RUN |
| 私有目录 | `probe.create_private_dir` 不校验「目录名 == 当前 SID」 | `_create_private_dir` 在写结果前绑死 **名字 == 所有者 == 当前会话 SID**；并给 `users/<SID>` 加 `Users:(RC)`（只读安全描述符，不读内容），否则对端永远无法核验所有者 |

**关于静态哈希的诚实结论**：`result_sha256` 与 `manifest_sha256` 都只是
**自洽性**校验。沙箱所有者（默认模式）保留 `WRITE_DAC`，可以改写内容并重算摘要——
本轮实测确认「清空 `non_evidential_reason` + 重算摘要」后 `sandbox_evidence_eligible`
仍为 **NOT-RUN**，因为判定已经改成依赖实时身份与实时所有者，而不是那个字段。
**因此本工具的所有判定都不依赖可被所有者改写的字段。**

### 9.3 本机实测（2026-10-22，`asus`，账号属于 Administrators）

| # | 场景 | 结果 |
| --- | --- | --- |
| 1 | `users/<虚构 SID>` 自建目录 | `_peer_dir_state` → `owner-mismatch`（零 I/O） |
| 2 | 对端目录 = junction（目标内放 `victim.txt` 哨兵） | 状态 `undetermined`；目标目录 **前后文件列表完全一致**，哨兵内容未变 |
| 3 | 伪造 peer JSON（16+2 项全 pass、摘要自洽）+ 虚构 SID 目录 + deny ACE | `evaluate` → **FAILED**（`peer_sid_is_real_account`、两条 `cross_user_private_*` 全 FAIL），退出码 1 |
| 4 | 所有者清空 manifest 的 `non_evidential_reason` 并**重算摘要** | `manifest_integrity` PASS（自洽）；`sandbox_evidence_eligible` 仍 **NOT-RUN**；结论非 VERIFIED |
| 5 | 假装标准用户（仅替换 `identity_info`）走完整链路 + 伪造 peer | `evaluate` → **FAILED**（不是 UNVERIFIED、更不是 VERIFIED） |
| 6 | `icacls /setowner *S-1-5-32-545`（非提权） | **1307**（拒绝）→ 普通用户无法伪造「别人 SID」的所有者 |
| 7 | `LookupAccountSidW` 对虚构 SID | 失败（1332）→ 身份核验可用作 OS 级事实 |
| 8 | `pytest tests/test_g0_cross_user.py -q` | **89 passed**（76 → 89，新增 13 项回归） |
| 9 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（deps / ruff / mypy / gate-self-test 8 / pytest 172 / acl-probe 12 / mcp-sdk / cli） |

### 9.4 仍未验证 / 架构限制（不掩饰）

1. **真实双普通用户测试仍未运行**（本机无第二账户、无授权）→ **G0 = UNVERIFIED**。
2. 「所有者保留 `WRITE_DAC`」这条默认模式限制**依然存在**：普通用户创建沙箱后
   可以改 DACL。工具只能保证「不依赖可改写字段」，不能保证「默认模式等价于
   Per-Machine 安装根」。真正等价需要 `--admin-owned`（需提权 + 用户授权）。
3. 对端结果仍是**操作者转写**的 attested 证据；A 侧真实跨用户拒绝是本工具唯一的
   独立强证据。
4. 「本机所有者能读 owner」这一步依赖 `Users:(RC)`；若未来把该 ACE 删掉，跨用户
   证据会退化为 NOT-RUN（fail closed，不会变绿）。

---

## 10. 第十轮整改（2026-10-22）：让工具对**真实标准用户**可达

触发来源：`tmp/m0-g0-cross-user-review-round9.md`（第九轮独立复验，`outcome=failed`）。
核心问题不是假绿，而是**不可达**：按旧的身份判定，即使林爷提供两个真实标准账户，
`prepare` 也会直接拒绝，`VERIFIED` 在结构上永远不可能出现。

### 10.1 新-3（P0）：身份判定不再依赖 `TokenLinkedToken`

| 项 | 第九轮（缺陷） | 现在 |
| --- | --- | --- |
| 判定依据 | 只有 `TokenLinkedToken`：取不到 → `account_in_administrators=None` → `is_standard_user=False` | 三个独立 OS 事实：`TokenElevationType` + 令牌 `TokenGroups` 里 Administrators 形态 + `NetLocalGroupGetMembers`/`NetUserGetLocalGroups`（含**间接组**） |
| 真实标准用户（非拆分令牌、无链接令牌） | **恒被判为非标准用户** → 工具不可达 | `elevation_type=1` + `admin_membership=absent` → `class=standard-user`、`is_standard_user=True` |
| UAC 未提权的管理员账号 | 依赖链接令牌（可用但不稳健） | `elevation_type=3` 或 `admin_membership=deny-only` → `class=uac-filtered-admin`，**不是**标准用户 |
| 提权管理员 | `token_admin=True` | `elevation_type=2` / `elevated=True` → `class=elevated-admin` |
| UAC 关闭的管理员账号（非拆分 + 组启用） | 无对应分支 | `class=admin-account`，**不是**标准用户 |
| 无法可靠判定（组查询失败 / 两事实冲突 / 域账户解析不出） | `None` → fail closed | 保持 `class=unknown` + `admin_membership=unknown` → fail closed（不假定为标准用户） |
| 绕过特权 | `SeRestore`/`SeTakeOwnership`/`SeBackup`/`SeSecurity` 已检测 | 保持；且与上述分类**同时**生效 |
| 检查可见性 | detail 只有 `probe=linked-token` | detail 明确写出 `elevation_type=…`、`admin_membership=…`、`class=…`、`sid=…`，便于人工复核与事后审计 |

判定不变量：**「未知」永远不等于「标准用户」**。只有「非拆分令牌 + 确认不在
本机 Administrators（直接或间接）+ 无绕过特权」才返回 `standard-user`。

### 10.2 新-4（P1）：`--admin-owned` 明确降级，不再假装能签 G0

`admin-owned` 沙箱的根属于 `BUILTIN\Administrators`，而 `evaluate`/`cleanup`
必须以提权会话代表所有者执行；提权会话**恒非标准用户**。因此该路径在旧实现里
既无法 `VERIFIED`，又与文档「与 Per-Machine 同构」的表述冲突，还容易诱使人用
管理员会话冒充普通用户。

本轮的明确选择（保守、可验证、不靠文案掩盖）：

| 项 | 现在 |
| --- | --- |
| 定位 | **仅 Per-Machine ACL 形态演练**；`prepare` 报告与 CLI 输出都写死这一点 |
| 结论上限 | 永久 `UNVERIFIED`：manifest 写入 `non_evidential_reason="admin-owned-sandbox: …"`，且 `evaluate` 额外增加 `admin_owned_not_g0_evidence = NOT-RUN`（硬性，不依赖其他检查的副作用） |
| G0 证据来源 | **只能是默认模式 + 两个真实标准用户各自的 `as-user` 会话**；`evaluate` 不要求、也不允许管理员账号冒充普通用户 |
| 误报防护 | 即使将来放宽身份判定，`admin_owned_not_g0_evidence` 仍是 NOT-RUN，结论不可能变绿 |

> 也就是说：`--admin-owned` 能证明「管理员拥有的根下普通用户只有 RX」这一
> **ACL 事实**，但**不能**证明「用户 A 读不到用户 B 的数据」——后者必须由两名
> 真实标准用户各自会话的实测证据给出。二者不可互相替代。

### 10.3 新-5（P2）：跨用户探针改为**零写盘**的访问检查

| 项 | 第九轮 | 现在 |
| --- | --- | --- |
| 写探针 | 随机名 + `O_EXCL` 真建文件再删；TOCTOU 窗口内实测可写到 junction 目标 | `CreateFileW(dir, FILE_ADD_FILE, FILE_FLAG_OPEN_REPARSE_POINT)`，**不创建任何文件** |
| 读探针 | `open(path,"rb").read(1)`（跟随重解析点） | `CreateFileW(file, FILE_READ_DATA, FILE_FLAG_OPEN_REPARSE_POINT)` + `FileAttributeTagInfo` 复核 tag；**不读内容** |
| 重解析点 | 先 `lstat` 再操作（仍有窗口） | 打开时即不跟随；打开后复核 `ReparseTag`，命中即「拒绝采信」 |
| 任意路径写入可能 | 存在（同所有者场景可复现） | **不存在**——整条跨用户路径没有写操作 |

副作用：对端目录不再出现任何 `g0-probe-*` 残留文件；`g0-intrusion.txt` 这类写穿
在本工具中已无实现路径。

### 10.4 新-6（P3）：能力边界披露改为看**实时所有者**

`as-user` 的 `capability-boundary` 说明不再读 `manifest.ownership_model`
（所有者可改写该字段并重算摘要来静默掉披露），而由 `probe.file_owner_sid(root)`
实时判断；manifest 字段与实时所有者不一致时额外输出
`manifest-ownership-model: … 一律以实时所有者为准`。判定本身从不依赖该字段。

### 10.5 新-7（P3）：`manifest.files` 空真 PASS 已消除

`_manifest_check` 先要求 `REQUIRED_SHARED_FILES`（`app/halcon-mcp.exe`、
`config/config.toml`、`data/knowledge.db`）三个条目**全部在册**，缺一即 FAIL；
此前 `{"files": {}}` 会输出「0 files unchanged = PASS」（空真）。

### 10.6 本机实测（2026-10-22，`asus`，`class=uac-filtered-admin`）

| # | 场景 | 结果 |
| --- | --- | --- |
| 1 | `identity_info()`（本机真实探测） | `elevation_type=3 admin_membership=deny-only class=uac-filtered-admin` → `is_standard_user=False`（正确：账号属 Administrators，未提权） |
| 2 | 标准用户形状（非拆分 + 不在组 + 无绕过特权，monkeypatch OS 查询） | `class=standard-user`、`is_standard_user=True`；`prepare` 成功且 `sandbox_evidence_eligible=PASS`、`non_evidential_reason=""`（**可达性修复的核心证据**） |
| 3 | 同一标准用户形状下 `as-user --role A` | `verdict=unverified`（单会话上限），`identity_is_standard_user=PASS`，跨用户项 NOT-RUN（本机无第二账户） |
| 4 | 伪造「真实存在的另一个账户 SID」（本机 `…-500`）作对端目录 + 伪造 16+2 项 JSON | `peer_sid_is_real_account=PASS`（SID 是真的），但 `owner-mismatch` → 两条跨用户项 **FAIL**，`verdict=failed`；对端目录内**无任何** `g0-probe-*` 残留 |
| 5 | 自建目录 + 对自己 deny ACE | 读/写访问检查均 `CreateFileW(err=5)` → `denied=True` → 两条检查 **PASS**（真实拒绝语义成立） |
| 6 | 对端目录 = junction（目标内放哨兵） | 状态 `undetermined` → 零 I/O；`_access_check` 直接打开 junction 也返回「拒绝采信: 目标是重解析点」，目标目录文件列表不变 |
| 7 | `prepare`（本机管理员账号，未加 `--allow-admin-account`） | **拒绝**，退出码 **3**，提示含 `class=uac-filtered-admin` |
| 8 | `pytest tests/test_g0_cross_user.py -q` | **106 passed**（89 → 106） |
| 9 | `pytest -q`（全量） | **197 passed** |
| 10 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（deps / ruff / mypy / gate-self-test 8 / pytest 189 / acl-probe 12 / mcp-sdk / cli） |

### 10.7 仍未验证 / 剩余风险（不掩饰）

1. **真实双标准用户测试仍未运行**（本机无第二账户、未获授权）→
   **G0 = UNVERIFIED，M0 未放行，M1 不得启动。**
2. 标准用户可达性是**用 OS 形状 + monkeypatch 查询函数**验证的（本机没有第二个
   账户可供真实登录）；真实标准用户会话下的 `TokenElevationType=1` 分支**尚未在
   真实账号上实测**——这是本轮最重要的未验证项，必须在授权后由真实账户复核。
3. 域账户 / 漫游配置等特殊环境：`NetUserGetLocalGroups` 或组名解析失败时保持
   `class=unknown`（fail closed），工具会如实拒绝而不是放绿。
4. 默认模式「所有者保留 `WRITE_DAC`」的架构限制依旧存在；本工具只保证判定不依赖
   可被所有者改写的字段。
5. 对端结果仍是操作者转写的 attested 证据；A 侧真实跨用户拒绝是唯一的独立强证据。

---

## 11. 第十一轮加固（2026-10-22）：本地化 / 域账户 / 属性自洽性

触发来源：`tmp/m0-g0-cross-user-review-round10.md`（第十轮独立复验，`outcome=succeeded`）。
该轮**判定 PASS、无阻断**，只提出 4 项非阻断硬化建议；本节只处理这 4 项，
不新增功能、不改判定口径。

### 11.1 新-10-B（P2）：不再硬编码英文组名 `Administrators`

| 项 | 旧实现 | 现在 |
| --- | --- | --- |
| 本机组枚举 | 直接 `NetLocalGroupGetMembers("Administrators")` | 先 `LookupAccountSidW(S-1-5-32-544)` 取**本机本地化组名**（德 `Administratoren` / 法 `Administrateurs` / 中 `管理员`），再查询 |
| 组名解析失败 | — | 返回 `None`（**不可判定**），**绝不回退英文名**重试 |
| SID_NAME_USE 校验 | 无 | 必须是 `SidTypeAlias(4)` 或 `SidTypeWellKnownGroup(5)`，否则 `None` |

本机（中文系统）实测：`NetLocalGroupGetMembers("Administrators") → rc=0`，
`("管理员") → rc=2220`，故旧实现在**组名被本地化**的系统上会失败。
真实路径仍可取到 2 名成员（`…-500`、`…-1001`），因为解析出的是 `BUILTIN\Administrators`。

### 11.2 新-10-C（P2）：账户名来自**令牌 SID**，不再读 `USERNAME`

| 项 | 旧实现 | 现在 |
| --- | --- | --- |
| 身份来源 | `os.environ["USERNAME"]`（空才回退 `GetUserNameW`） | `GetTokenInformation(TokenUser)` 的 SID → `LookupAccountSidW` 得到 `DOMAIN\user` |
| 环境变量污染 | 改 `USERNAME` 会改变被查询的账户 | 完全无效（与进程环境无关） |
| 域账户 | `NetUserGetLocalGroups` 用裸名 → 本机 SAM 无同名账户 → 2221 → `None` | 先用 `DOMAIN\user`；失败时才回退裸名，**且必须**证明裸名解析回**同一 SID** |
| 无法判定 | `None` | `None`（→ `class=unknown` → 显式 UNVERIFIED），**绝不**假定为非管理员 |

实测：`USERNAME` 设为 `no-such-user-xyz` / `DefaultAccount` / `Guest` / 空，
`identity_info()` 的 `admin_membership` 与 `is_standard_user` 均**不变**
（本机仍为 `uac-filtered-admin`、非标准用户）。

### 11.3 新-10-A（P3）：`is_standard_user` 对矛盾输入 fail closed

属性现在**自身**先拒绝三类自相矛盾组合，再看向量字段：

```python
if self.bypass_privileges: return False
if self.elevated or self.token_in_administrators: return False
if self.account_in_administrators is True: return False
if self.admin_membership != "absent": return False
if self.elevation_type is None: return False
return self.elevation_type == TOKEN_ELEVATION_DEFAULT
```

这样即使将来 `identity_info()` 被改动、或有人构造 test-double 传入
「`elevated=True` + `admin_membership=absent`」，属性也不会返回 True。

### 11.4 新-10-D（P3）：标签查询失败 = 不可判定（不是「访问成功」）

`_access_check` 在 `GetFileInformationByHandleEx` 失败时返回
`AccessAttempt(False, None, "不可判定: …")`（→ `undetermined` → `NOT_RUN`），
不再落到 `ok=True`（旧行为会被下游映射为「隔离失效 FAIL」）。
该翻译被抽成纯函数 `_tag_query_verdict(ok, attributes, tag)`，两条分支都可单测。
**任何未知 `winerror` 都不会被当成权限拒绝 PASS**：只有数字 5 才是拒绝。

### 11.5 本机实测（2026-10-22）

| # | 场景 | 结果 |
| --- | --- | --- |
| 1 | `_local_administrators()`（真实 API） | 2 名成员；组名来自 `LookupAccountSidW(S-1-5-32-544)` |
| 2 | `_current_user_account_name()` | `LAPTOP-OSP6QTKR\asus`（来自令牌 SID） |
| 3 | `USERNAME` 污染（4 种取值） | `admin_membership` / `is_standard_user` 均不变 |
| 4 | `identity_info()` | `class=uac-filtered-admin`、`is_standard_user=False`（正确） |
| 5 | `pytest tests/test_g0_cross_user.py -q` | **129 passed**（106 → 129） |
| 6 | `pytest -q`（全量） | **220 passed** |
| 7 | `bash scripts/check.sh` | **ALL CHECKS PASSED**（pytest 212 / gate-self-test 8 / acl-probe 12 / mcp-sdk / cli） |

### 11.6 仍未验证（不掩饰）

1. **真实双标准用户测试仍未运行** → **G0 = UNVERIFIED，M0 未放行，M1 不得启动。**
2. 本地化组名与域账户分支由**模拟**覆盖（本机为中文系统、非域环境，且不创建账户）；
   真机验证需要在对应语言/域环境中由真实各类账户各跑一次。
3. 若域控制器不可达导致 `NetUserGetLocalGroups` 失败，工具会显式判 `unknown`
   → `UNVERIFIED`（不假绿，但也拿不到证据）；这是可接受的保守行为。
