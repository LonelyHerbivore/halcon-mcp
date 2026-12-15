<p align="right">
  <a href="./README.md">English</a> · <a href="./README.zh-CN.md">简体中文</a>
</p>

<div align="center">

<h1>HALCON MCP</h1>

<p><strong>给 AI 用的 MVTec HALCON（HDevelop）本地工具箱。</strong></p>

<p>支持具备官方 Python 绑定的 HALCON 版本（20.11 及以上）；实测基线：24.11.1.0。</p>

<p>离线查官方算子、范例和技术指南——还能直接在你本机精准读写 <code>.hdev/.hdvp/.hdpl</code>、真跑 HDevEngine、看叠加结果图、做参数实验，并用编码规范扫描与独立审查门禁把代码做到可交付。</p>

<p>
  <a href="#showcase">实战案例</a> ·
  <a href="#two-servers">两大服务</a> ·
  <a href="#style-framework">编码规范与 Skills</a> ·
  <a href="#tools">22 个工具</a> ·
  <a href="#installation">安装上手</a> ·
  <a href="#clients">客户端接入</a> ·
  <a href="#usage-example">使用示例</a> ·
  <a href="#limitations">限制说明</a>
</p>

<p>
  <img src="https://img.shields.io/badge/version-0.7.0-blue?style=flat-square" alt="版本 0.7.0" />
  <img src="https://img.shields.io/badge/protocol-MCP-1f6feb?style=flat-square" alt="MCP" />
  <img src="https://img.shields.io/badge/HALCON-20.11%2B-2ea043?style=flat-square" alt="HALCON 20.11 及以上" />
  <img src="https://img.shields.io/badge/platform-Windows%20x64-0969da?style=flat-square" alt="Windows x64" />
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat-square" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-lightgrey?style=flat-square" alt="Apache-2.0" />
</p>

</div>

---

## 为什么要做这个

如果你试过让 AI 帮你写 HALCON 算法，大概率踩过下面这些坑：

- **算子参数全靠猜**：图像参数和控制参数写反、记混老版本签名，甚至直接编造一个不存在的参数。
- **把纯文本当 `.hdev`**：HDevelop 的 `.hdev`/`.hdvp`/`.hdpl` 本质是 XML，AI 直接写纯文本改后缀，打开就报错。
- **写完只能「盲调」**：跑不了真实 HDevEngine，看不到分割出来的 Region 叠在原图上长什么样，只能靠嘴猜阈值。
- **「个数对了」的假象**：目标数碰巧和预期一致，实际上一处粘连加一处漏检，不按空间位置核对根本发现不了。
- **改库和改加密脚本麻烦**：多 Procedure 工程报错很难直接定位到跨文件行号；带密码保护的脚本/库更是无从下手。
- **交付代码像一次性草稿**：句柄不配对释放、放着原生批量算子不用硬写低效循环，甚至拿 `NgCount >= 0` 这类恒真断言充当「已通过」。

这个项目最初只是想给 AI 挂一本「本机 HALCON 离线手册」，让它写代码前先核对签名。后来顺着实际写算法、调参数、改现场工程和验收交付的痛点一路补齐，就变成了现在这套 **知识查询 + 真实运行与调试 + 编码规范与审查闭环** 的本地 MCP 工具箱——所有索引、执行、看图与审查都在你本机跑，不上传产线图像，也不捆绑 MVTec 商业资料。

---

<a id="showcase"></a>
## 实战案例

下面四组都是通过 HALCON MCP 在本机的实测基线 **HALCON 24.11.1.0** 上真实编写、校验、运行并直接出图验证的案例：

> 本节所有案例均在 Claude Code 中使用 **deepseek-v4.1-flash-1017** 模型，以 **high（高）推理强度** 完成。

### 1. 包装点阵喷码日期 OCR 识别（纯传统算法）
零深度学习 / 禁用 Deep OCR，覆盖 36 张跨 JPG/TIFF 包装实拍图：先用 `mean_image` + `dyn_threshold` + `closing_rectangle1` 定位双行点阵喷码区，以 `segment_characters` + `select_characters` 切分单个字符，再用自训练传统 MLP 分类器（`pack_digit.omc`，11 类 `B` + `0–9`）结合内置 `DotPrint` 分类器完成批次码与保质期日期批量识读，单图平均耗时 **10.6 ms**（完整工具调用闭环见下方[使用示例](#usage-example)）。

<p align="center">
  <img src="./assets/showcase/pack-code-ocr-result.png" width="700" alt="包装点阵喷码日期 OCR 识别叠加结果图" />
</p>

### 2. 齿轮端面发白缺陷检测
先定位齿轮本体并扣除齿圈与中心孔，只在端面工作区做 `mean_image` + `threshold` + 形态学筛选，检出低对比度发白区域，绘制红色边界轮廓并输出缺陷个数、面积与占比。

| 原图 | 检测结果 |
| :---: | :---: |
| <img src="./assets/showcase/gear-whitening-input.jpg" width="380" alt="齿轮原图" /> | <img src="./assets/showcase/gear-whitening-result.jpg" width="380" alt="齿轮发白缺陷检测结果" /> |

### 3. 光照渐变与粘连硬币分割
用 `binomial_filter` + 大核 `mean_image` + `dyn_threshold` 抵消背景亮度渐变，按连通域特征自动判定前景极性，再结合距离变换与分水岭（`distance_transform` + `watersheds_threshold`）拆分重叠硬币，标出绿色轮廓与红色中心十字。

| 原图 | 分割结果 |
| :---: | :---: |
| <img src="./assets/showcase/coins-input.png" width="320" alt="硬币原图" /> | <img src="./assets/showcase/coins-result.png" width="320" alt="硬币分割结果" /> |

### 4. 被遮挡白色矩形边界还原
针对左右两侧被暗色轮廓侵入的白色目标，利用最大类间方差阈值（`binary_threshold('max_separability')`）提取主连通域，通过 `smallest_rectangle1` 还原原始矩形外框，在原图叠加红框核对边界并统计侵入面积。

| 原图 | 还原叠加图 |
| :---: | :---: |
| <img src="./assets/showcase/rect-restore-input.png" width="280" alt="白色矩形原图" /> | <img src="./assets/showcase/rect-restore-result.png" width="280" alt="矩形还原叠加结果" /> |

---

<a id="two-servers"></a>
## 两大独立服务，按需启用

为了既安全又轻便，程序拆成两个独立的本地 stdio MCP 服务：

1. **`halcon`（知识服务，7 个只读工具）**
   - 专门查你本机安装的 HALCON（20.11 及以上）官方算子、HDevelop 范例和 Solution Guide / User Guide。
   - **纯本地 SQLite FTS5 检索**，不装 Embedding / 向量库，不导入 `halcon` 运行时，永远不执行任何脚本。
   - 查算子支持一次批量查最多 10 个（含 `detail="compact"` 精简模式省 Token）；能分清官方 `procedures/`（如 `disp_message`）和原生算子；查不到就明确返回 `unavailable`，绝不瞎编。

2. **`halcon-runtime`（执行与调试服务，15 个工具，可选）**
   - 支持 HALCON 20.11 及以上的官方 Python 绑定；执行前核验绑定、native Runtime 与安装版本。只有显式启用才会跑代码。
   - 覆盖从**读/写源码 → 分层校验 → 真实执行 → 查对象与灰度统计 → 看叠加图 → 参数网格实验**的完整闭环：
     - **读写 HDevelop 源码**，支持紧凑文本输出、接口列表与自适应分页。可以新建 `.hdev`、`.hdvp` 及多 Procedure 原生 `.hdpl` 库（`mode="create"`），也可以按文件 SHA-256 精准修改（`mode="edit"`）。失配时返回 `actual_text`、前后上下文与 `closest_match` 定位诊断。
     - **混排语句、注释和空行**时，`insert` 和 `replace` 都可以显式用 `kind="auto"`。省略 `kind` 时，`insert` 自动逐行识别，`replace` 继承同类选区的类型并拒绝混选。先 `dry_run` 检查删掉的注释和空行，再按原 SHA 提交，用新 SHA 回读确认后验证和运行。
     - **授权编辑受保护源码**：遇到 `allowed_roots` 内带密码的 `.hdev`/`.hdvp`/全库同密码 `.hdpl`，在用户当次给密码授权后，调用官方 `hdevelop.exe` 在授权目录解出临时明文副本修改并实测（全库同密码 `.hdpl` 支持显式授权 Procedure 新增、改名与接口调整，兼容版本适配后的受保护元数据并在解码失败时经官方探针保守归因），通过后再复保并以 Windows 文件事务原子替换原件；产品不存密码，放弃时一键清理明文。
     - **分层校验与跨文件报错定位**：支持 `structure`（纯结构）、`load`（导入声明）、`body`（零执行真实 HDevEngine 解析目标过程与可达依赖）；报错精确反查到具体文件、Procedure 和行号。
     - **真实执行、安全隔离与省 Token 回执**：独立 Worker 子进程运行，原脚本和原图只读保护（修改 `:=` 常量只动隔离副本，跑完复核 SHA-256）；超时或取消直接结束整棵 Worker 进程树，下次自动拉起新进程。五个高频工具（`read_hdevelop_code`、`edit_hdevelop_code`、`validate_hdevelop`、`run_hdevelop`、`capture_view`）默认返回 `detail="compact"` 精简去重回执（可随时切 `detail="full"`，磁盘 `run.json` 始终保留完整记录）。`run_hdevelop` 还会对无头环境未实际绘制的 `dev_*` 调用显式发出 `display_not_rendered` 告警，并默认开启 `capture_policy="lightweight"` 持久化轻量控制变量，事后可直接用 `get_run_variables` 翻查而无需重跑。截断的 `outputs` 变量会附带 `resume.next_request`；`get_run_variables` 先读运行记录，超出记录时续读同一 live Worker 的 `runtime_capture`，不可用则返回 `run_expired`，分页不会自动重跑脚本。
     - **对象检查与灰度/多通道统计**：可直接查看运行后捕获的 `HTuple` / `Image` / `Region` / `XLD` 属性，以及 `Region × Image` 的均值、标准差、极值、直方图、分位数和熵；多通道图必须显式指定通道或 `'all'`，不偷偷把 RGB 混成灰度。
     - **给 AI 装一双「眼睛」（Viewport）**：支持持久化缩放、平移、聚焦目标对象，自由开关 Region/XLD/编号叠加层，直接返回 PNG 给多模态模型看，支持 1:1 无损原图裁剪（`native_roi`），并如实标明保真度。多图探针先用 HDevelop `concat_obj` 聚合，再显式请求 `observe.aggregation="mosaic"`，返回有界、带索引的单张拼图（最多 9 项 / 1024×1024 像素）。最终 PNG 使用无损编码，并用 HALCON 全图像素读回比较校验；缩放、通道变换、叠加或非原生类型映射会分别披露，不宣称源像素无损。细节用 `inspect_runtime` 或聚焦视图检查。
     - **拒绝「数对个数就算过」的调参实验**：支持受限网格搜索，按 IoU + 质心距离与独立 Golden 做空间一一对应，把差异细分为 `merged / split / shifted / false_positive / missed`。

---

<a id="style-framework"></a>
## HDevelop 编码规范框架与内置 Agent Skills

为了让 AI 写出的 HALCON 代码不只是一次性跑通的脚本，而是可长期维护、可复算审计的工程交付物，项目内置了一套编码规范框架（`halcon-mcp style` + 两个内置 Skill）：

- **可组合规范与不可绕过的工程底线**：
  - 内置 `engineering` 工程基线（`E01` 正常/异常路径资源创建与释放配对、`E02` 具备判别力且有正反例验证的验收断言、`E03` 含 SHA-256 快照与指标分母的可复算证据）以及 `default` v6 编码规范（附 `templates_and_checklist.md` 四个骨架与五条首轮证据自检），其规则涵盖（命名、格式、优先原生批量能力、易失败过程输出初值前置、禁用算子清单等）。
  - 运行 `halcon-mcp style use <profile> --dest <项目根>` 会把内置 `engineering` 基线、选中 profile 及递归 `inherits` 组合落盘到项目的 `halcon-mcp/` 目录，生成 schema 2 的 `metadata.json`，在 `composition` 中留存来源快照并校验全部复制文件的 SHA-256。
- **确定性静态扫描（`halcon-mcp style scan`）**：
  - Schema 3 保留 `enforced_files[]`（受约束文件）、`skipped_exempt[]`（豁免探针）、未读 `skipped[]` 与带定位的 `checks[]`。R02 逐项列出来源、版本、适用范围、实际值与复核原因。
  - 按 `forbidden_operators` 和可重复参数 `--forbid-operator` 拦截指定算子，检查恒真验收断言（`E02`）、忽略异常（`R07.2`）及未处理 `tuple_find` 哨兵的计数或索引（`R09`）。资源配对（`E01`）与同源通道覆写（`A-IMAGE`）提示复核，循环数量与嵌套深度供人工核对 R06。
  - 清晰的自动化门禁退出码：`0` 确定性检查通过，`1` hard FAIL，`2` 覆盖不完整（`UNVERIFIED`），`3` 编码或调用错误。
- **两个内置 Agent Skills（由安装器自动同步至 Codex、Claude Code、DSH、Antigravity）**：
  - **`halcon-style-develop`** *（仅手动触发）*：仅在用户显式调用或明确要求运行时启动，包括将探针/实验代码晋级为交付 `.hdev`/`.hdvp`/`.hdpl` 的情况。执行完整 Pre-review 确定性预检门（`validate_hdevelop(validation_level="body")` + `style scan` + 真实 `run_hdevelop`）、分预算独立只读子代理审查（累计轮次与历史记录写入 `evidence/review_session.json`），以及 `style / execution / accuracy / evidence` 四状态门禁合成。
  - **`halcon-style-author`** *（仅手动触发）*：仅在用户显式要求时启动，用于从既有 HALCON 工程提炼团队代码风格（逐条经用户确认后写入 `~/.halcon-mcp/style/` 或 `HALCON_MCP_STYLE_HOME`），或列出、切换并应用全局风格库中的 Profile。
  - 两个 Skill 均需用户显式调用或明确要求运行；DSH 通过描述、正文守卫与 guidance 尽力遵循此策略（best-effort）。

---

<a id="tools"></a>
## 全部 22 个 MCP 工具速览

### 知识服务 `halcon`（7 个只读工具）

| 工具名 | 干什么用 |
| --- | --- |
| `search_knowledge` | 统一检索官方算子、范例和指南（做复杂视觉方案前可用 `kind="guide"` 先找官方思路） |
| `get_operator` | 精确查询算子签名、参数表、默认值与帮助出处；`detail="full"` 默认对 `description` 去重并保留总长度/截断/规范化标记；`description_normalize=false` 在一个兼容周期内恢复旧正文；支持 `batch`（最多 10 个）、`detail="compact"` 与 Unicode 分页（最多 8000） |
| `search_examples` | 按关键词或算子名检索本机官方 `.hdev` / `.hdvp` 范例；所有结果摘要均优先按源码回源确认官方算子，源码不可读时标记 `UNVERIFIED`；`operators_total` 是去重后的官方算子名称数而非调用次数；算子过滤另返回 `matched_procedures` |
| `read_example` | 按索引里的 `example_id` 分页读取官方范例代码片段（不接受任意磁盘路径）；默认 `format="text"` 返回紧凑 `code`，`format="json"` 保留旧 `lines[]` 结构 |
| `get_guide_links` | 查找 HALCON 官方 Solution Guide / User Guide 的相关章节与页码（本地路径 + 官方链接） |
| `read_guide_section` | 按需提取指南对应 HTML 章节或 PDF 页文本（图表/公式不可提取时会如实说明） |
| `halcon_usage_guide` | 给 Agent 看的内置工作流说明（什么时候查指南、怎么批量核对算子、怎么安全写和跑 `.hdev`） |

工具文本结果使用紧凑 JSON，`result` 字符串可由普通 `json.loads` 还原；`capture_view` 保留图像内容块。知识索引会提供 `operator_migration.state`：`refresh_required` 表示需通过 `index update` 从本机 HALCON 帮助页重建算子正文，完成后为 `current`。

### 执行与调试服务 `halcon-runtime`（15 个工具）

| 分类 | 工具名 | 干什么用 |
| --- | --- | --- |
| **源码读写与加密转换** | `read_hdevelop_code` | 读取 `.hdev/.hdvp/.hdpl` 的纯代码、Procedure 清单、可见性、接口参数与文档（支持自适应分页与 `detail="compact"\|"full"`） |
| | `edit_hdevelop_code` | 用 `code` 新建 `.hdev/.hdvp`、用 `procedures` 新建多过程原生 `.hdpl`（`mode="create"`），或先预览再按 SHA 精准编辑行/增删改 `.hdpl` 过程（`mode="edit"`，支持 `kind="auto"`、失配上下文诊断与 `detail="compact"\|"full"`） |
| | `convert_hdevelop_source` | 凭用户当次密码调用官方 `hdevelop.exe` 解锁临时副本（`unprotect`）、验证复保提交（`reprotect`）或清理（`discard`） |
| **校验与运行** | `validate_hdevelop` | 不执行代码，按 `structure / load / body` 分层验证指定文件与 Procedure，带跨文件错误定位（`detail="compact"\|"full"`） |
| | `run_hdevelop` | 真实运行脚本或 Procedure，支持传参、图像输入、隔离副本改常量、捕获对象、`observe` 统计/叠加及显式有界拼图（`aggregation="mosaic"`，可选 `max_items`/`max_pixels`/`layout`）、无头 `display_not_rendered` 告警与轻量控制变量持久化（`detail="compact"\|"full"`） |
| | `get_run_variables` | 先分页读取运行记录，超出部分从仍存活 Worker 的 `runtime_capture` 续读；不可用时返回 `run_expired`，绝不自动重跑 |
| **对象检查** | `inspect_runtime` | 查看捕获的 `HTuple / Image / Region / XLD` 属性（`detail="summary"\|"items"`），或做 `Region × Image` 灰度/颜色统计 |
| | `release_runtime_objects` | 主动释放 Worker 内存里某个 run（或全部）的对象引用 |
| **看图调试（Viewport）** | `open_view` | 打开一个持久视图，绑定磁盘图像或运行期捕获的 Image 对象 |
| | `update_view` | 缩放（`zoom` / `zoom_factor`）、平移（`pan`）、定位中心、聚焦某个对象、开关叠加图层 |
| | `capture_view` | 输出当前视野呈现图（`display`）或 1:1 无损原图裁剪（`native_roi`）PNG 给模型看（`detail="compact"\|"full"`） |
| **参数实验与回归** | `sweep_parameters` | 受限网格搜索参数组合，逐个真实运行并落盘 JSON/CSV/叠加图证据 |
| | `compare_runs` | 对比多次运行的分割轮廓，并与独立 Golden 做空间一一匹配与五类错误归因 |
| | `build_golden` | 用独立管线生成候选 Golden（默认 `mark_verified=false`，须人工复核才算验收真值） |
| | `get_experiment_status` | 查询本连接发起的实验归属、状态、Worker PID 与中断原因（只读本地记录） |

`run_hdevelop` 可用 `extra_inputs: list[str]` 声明单个文件，用 `extra_input_dirs: list[str]` 声明目录，补齐脚本动态路径的静态发现缺口。目录默认非递归、按文件名排序展开，上限为 200 个文件和 256 MiB；超限会返回 `inputs_truncated=true`。字面量 `list_files` / `list_image_files` 目录也会 best-effort 静态发现；未声明的动态输入会返回 `inputs_untracked` 与 `input_warnings`。例如：

```json
{
  "path": "D:/project/inspect.hdev",
  "extra_inputs": [
    "D:/project/models/digits.omc",
    "D:/project/halcon-mcp/HALCON_CODING_STANDARDS.md"
  ],
  "extra_input_dirs": ["D:/project/images"]
}
```

声明路径建议使用绝对路径；相对路径按 MCP 服务的当前工作目录解析，`~` 展开为用户主目录。声明文件的执行前后 SHA-256 会随本次 `run_id` 记录在 `inputs[]` 和 `run.json` 中：`source="declared"`、`sha256`（运行后）、`sha256_before`（运行前）、`bytes`。目录展开的每个文件还带 `relative_path` 与 `declared_via="extra_input_dirs[index]"`，目录本身记录在 `input_directories[]`。两份有效 SHA 确认不同时追加 `content_changed=true`；任一阶段采样失败记 `fingerprint_status="unverified"`，保留已取得的 SHA。

`extra_inputs` 声明项逐项检查常规文件类型，目录则必须是现有目录，否则 Worker 启动前返回 `phase="resolve"`、`code="input_not_dir"`。文件 SHA/类型诊断独立于脚本的 `ok/status/exit_status`，执行期间内容变化会记入 `content_changed`。`inputs[].error` 为结构化对象，`errors[]` 按 `phase="before"|"after"` 保存失败原因。

静态 `read_image` 文件保持 `source="static"`；字面量 `list_files` / `list_image_files` 目录中的文件额外标记 `discovery="list_files"`、`best_effort=true`。实际送入 Procedure 的图标输入使用 `source="iconic_input"`；同一路径去重并保留最强来源。声明记录文件身份，不证明脚本实际加载。未声明动态路径会设置 `inputs_untracked=true` 和 `input_warnings`，但不改变执行状态。`worker.stderr_tail` 仅含本次未归类 stderr，`stderr_log` 保留完整日志路径；成功调用的 `HObjectBase.__del__` / `#4051` 清理期噪声进入 `worker.cleanup_warnings`，其他 stderr 异常仍按运行错误返回。省略、传 `null` 或 `[]` 时沿用现有行为。

---

<a id="installation"></a>
## 安装与上手

### 方式一：Windows 安装包（推荐，无需预装 Python）

1. 以管理员权限运行 `HALCON-MCP-0.7.0-Setup.exe`，选择**安装根目录**（所有程序、配置、索引、日志和专用运行时都会收在这一个目录里，不往系统别处乱放文件），并指定本机 **HALCON 20.11 或更高版本安装目录**。
   - 若检测到本机已安装旧版 HALCON MCP，向导会提示并允许勾选**「先卸载现有版本，再安装新版本」**（自动结束占用中的 `halcon-mcp.exe` 及其子进程并静默卸载旧版）；取消勾选则沿用原目录覆盖升级。
2. 安装器会自动完成三件事：
   - **初始化知识索引**：扫描本机 HALCON 官方文档和范例并建立本地 FTS5 索引（通常需要 20–40 秒）。
   - **准备独立 Runtime 环境**：仅复用通过 HALCON binding、native Runtime 与 smoke 自检的预装解释器；需要新建私有 venv 时使用 64 位 CPython 3.11/3.12（或自动下载官方 CPython 3.12.10 到 `<安装目录>\runtime\python`），安装与本机 HALCON 精确匹配的 `mvtec-halcon` 并真跑一次验证脚本。**不会往你的系统 Python 里装任何依赖。**
   - **可选注册 Agent 客户端并同步 Skills**：在向导里勾选 **Codex**、**Claude Code**、**DeepSeek Harness（DSH）** 或 **Antigravity**，安装器会自动注册 MCP、写入带标记的全局使用指导区块（`<!-- halcon-mcp:begin -->` 至 `<!-- halcon-mcp:end -->`，不动你的其他文字），并在 `~/.halcon-mcp/style/` 同步默认编码规范，同时向所选客户端同步/更新两个内置 Skill（`halcon-style-develop` 与 `halcon-style-author`；若存在非本安装器管理的同名目录，先自动备份至 `~/.halcon-mcp/.bak-*` 再更新）。
3. 如果 Runtime 引导失败（例如离线环境），知识服务 `halcon` 依然可以正常使用，具体原因会写在 `<安装目录>\runtime\bootstrap-result.json` 和 `agent-registration.txt`。事后可手动重试：

```powershell
# 在线重试 Runtime 引导（把路径换成你的实际安装目录）
"D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime bootstrap --halcon-root "<HALCON 安装目录>" --json

# 离线环境可指定本地 Python 3.11/3.12 与提前下载好的 mvtec-halcon wheel 目录
"D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime bootstrap --halcon-root "<HALCON 安装目录>" --python "<python.exe>" --wheel-dir "<wheel 目录>" --no-download --json
```

> **升级与卸载**：覆盖升级会保留已有的 `config/`、`data/`、`users/`、`logs/` 和健康的 `runtime/`；卸载时会先检查本目录下的残留进程，并只清理归属可核验的本安装器客户端条目与 Skill/规范资产（记录在 `config\installer-agent-owners.json`），不会误删其他项目的同名 MCP 或你自己的插件。知识索引与日志在卸载时默认保留，由你决定是否一并删掉。

### 方式二：从源码直接运行（开发机）

需要 Python 3.11+（推荐用 `uv` 管理依赖）：

```bash
# 安装依赖
uv sync --locked

# 1) 发现本机 HALCON 20.11+ 并写入配置（--home 默认取当前项目目录）
python -m halcon_mcp.cli.main --home <安装根> init

# 2) 建立或增量更新本地知识索引
python -m halcon_mcp.cli.main --home <安装根> index update

# 3) 做一次只读自检
python -m halcon_mcp.cli.main --home <安装根> doctor

# 4) 启动只读知识 MCP（stdio 模式，stdout 保持纯净 JSON-RPC）
python -m halcon_mcp.cli.main --home <安装根> serve
```

如果要开启可选的 **Runtime MCP**，建议单独建一个干净的 venv 装官方绑定，避免和主环境耦合：

```bash
# 自动准备独立 Runtime venv，并依据 HALCON 版本安装官方 mvtec-halcon wheel
python -m halcon_mcp.cli.main --home <安装根> runtime bootstrap \
    --halcon-root "<HALCON 安装目录>" --python "<python.exe>" --json

# 启动 Runtime MCP（--allow-root 可重复，限定允许操作的脚本目录）
python -m halcon_mcp.cli.main runtime serve --allow-root "<你的脚本目录>"
```

---

<a id="clients"></a>
## 客户端接入示例

假设软件装在 `D:\Tools\HALCON-MCP`，且 Runtime 已通过验收（如果只用知识库，只加第一条即可）：

### Codex CLI / Claude Code

```powershell
# Codex CLI 示例（Claude Code 同样指向安装目录下的 halcon-mcp.exe 与 runtime\.venv）
codex mcp add halcon -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" serve
codex mcp add halcon-runtime --env "HALCON_MCP_RUNTIME_PYTHON=D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe" -- "D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime serve
```

安装完成后，安装目录里也会生成一份 `client-commands.txt`，可以直接照抄实际路径。升级后如需刷新全局指导区块或内置 Skills，可运行：

```powershell
"D:\Tools\HALCON-MCP\halcon-mcp.exe" guidance install --client codex                  # 可选 codex | claude | dsh | antigravity
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle skills-sync --client codex --json
```

### DeepSeek Harness（DSH）

DSH 通过官方 `@deepseek-ai/dsh-mcp-client` 以 stdio 接入，**不需要装 `dsh-mcp-manager`**。安装向导支持分别勾选 `web`、`desktop`、`headless`、`dsh-tui` 四个 Profile（每个已初始化的 Profile 生成独立受管 Bundle，全局 `~/.dsh/AGENTS.md` 只维护一份标记区块，内置 Skills 同步至 `~/.dsh/skills`）。

如需手动同步或清理（以 `web` 为例；`desktop` 需先启动一次桌面端初始化 Profile 并完全退出后再操作）：

```powershell
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle dsh-sync --dsh-profile web --runtime-python "D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe" --json
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle skills-sync --client dsh --json
dsh --profile web --dump-config
"D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle dsh-remove --json
```

### Antigravity

安装向导勾选 **Antigravity** 即可。新版桌面端与 `agy` CLI 共用 `%USERPROFILE%\.gemini\config\mcp_config.json`、`%USERPROFILE%\.gemini\AGENTS.md` 和 `%USERPROFILE%\.gemini\config\skills`；仅安装桌面端也可接入，无需 CLI。同步前完全退出两个客户端。未初始化 Runtime 时省略 Runtime Python 参数，仅注册 Knowledge MCP。手动重试使用原始用户环境，并确保安装根可写：

```powershell
& "D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle sync --client antigravity --runtime-python "D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe"
& "D:\Tools\HALCON-MCP\halcon-mcp.exe" --home "D:\Tools\HALCON-MCP" lifecycle skills-sync --client antigravity
& "D:\Tools\HALCON-MCP\halcon-mcp.exe" guidance install --client antigravity
```

也可使用 `agy` 原生命令（手动条目需经 `lifecycle sync` 接管后才归安装器管理）：

```powershell
agy mcp add halcon "D:\Tools\HALCON-MCP\halcon-mcp.exe" serve
agy mcp add --env "HALCON_MCP_RUNTIME_PYTHON=D:\Tools\HALCON-MCP\runtime\.venv\Scripts\python.exe" halcon-runtime "D:\Tools\HALCON-MCP\halcon-mcp.exe" runtime serve
```

受管卸载使用同一安装根的 `lifecycle remove --client antigravity`，只清理本安装实例的注册与指导。历史独立配置不自动迁移或删除；真实安装及两端调用由项目负责人验证。

### WebCodex 或其他标准 MCP 客户端

任何支持本地 stdio 的客户端都可以直接配置上面的启动命令与 `HALCON_MCP_RUNTIME_PYTHON` 环境变量；WebCodex 在界面里单独添加对应服务即可。

---

<a id="usage-example"></a>
## 使用示例：在 Claude Code 中端到端完成点阵字符 OCR

接好 `halcon`、`halcon-runtime` 与内置 Skills 之后，日常开发不需要自己手动逐个调 MCP 工具，直接用自然语言提出视觉任务与约束即可。下面是一次真实 Claude Code 会话（**deepseek-v4.1-flash-1017**，**high（高）推理强度**）从零开发纯传统 HALCON 点阵喷码字符识别流程（实测基线 24.11.1.0）的完整过程提炼：

从 0.5.0 起，下方第 3–5 步的风格工作流需用户显式调用或明确要求运行 `halcon-style-develop`；示例提示词已包含该请求。

### 1. 给 AI 下达任务

```text
请使用纯传统 HALCON 算子（实测基线 24.11.1.0）（禁止 Deep OCR 及任何 dl_* 算子），
为 D:\work\pack-ocr\input 下的包装喷码图像（混有 JPG/TIFF）编写一套双行点阵字符 OCR 识别程序，
批量识读批次码与保质期日期。
所有脚本、自训练传统 OCR 分类器、识别结果 CSV 及逐字符叠加图保存到 D:\work\pack-ocr，
交付前需在本机真实 HALCON 上跑通验证。
请显式运行 halcon-style-develop，完成完整预检与独立风格验收流程。
```

### 2. HALCON MCP 实际自动跑通的 5 步闭环

| 阶段 | 工具与命令（风格流程需用户显式请求） | 真实执行过程与产出 |
| --- | --- | --- |
| **1. 查官方范例与批量核对算子** | `search_examples("dot print OCR")` · `read_example("dotprt" / "simple_training" / "gen_training_file" / "select_characters")` · `get_operator(batch=["dots_image", "segment_characters", "create_ocr_class_mlp", "trainf_ocr_class_mlp", "do_ocr_multi_class_mlp", "write_ocr_trainf", ...])` | 先按实测基线 24.11.1.0 的官方点阵 OCR 范例定下技术路线，再按批一次性核对全部候选算子的真实签名，避免瞎编参数。 |
| **2. 写小探针实跑与带图观测** | `edit_hdevelop_code(mode="create", path="probe/seg_probe.hdev", ...)` · `run_hdevelop(..., outputs=["CountB", "ClassB", "ConfB", ...], observe={"image": "Gray", "regions": "Chars", "metrics": ["count", "bbox"], "preview": true})` | 连续跑 `seg_probe`、`line_probe`、`date_probe`、`clf_probe` 等轻量探针，一边看字符框计数与叠加预览图，一边调通 `mean_image` + `dyn_threshold` + `closing_rectangle1` 行定位与 `segment_characters('local_auto_shape', ...)` 字符分割。 |
| **3. 加载编码规范 Skill 编写正式 `.hdev`** | 用户显式请求 `halcon-style-develop` · `halcon-mcp style use default --dest .` · `edit_hdevelop_code(mode="create", dry_run=true → false)` | 落地项目默认编码规范，并按 `dry_run` 预览 → 提交的方式写出两份原生 `.hdev`：`train_digit_ocr.hdev`（采集并增强 684 个字符样本，训练出 11 类 `B`+`0–9` 传统 MLP 模型 `model/pack_digit.omc`，训练误差 `0.0413`）与批量 OCR 主程序（自训练 MLP 结合内置 `DotPrint` 分类器联合识读）。 |
| **4. 校验、静态扫描与批量实跑** | `validate_hdevelop(validation_level="body", expected_sha256=...)` · `halcon-mcp style scan . --format json` · `run_hdevelop` | 对最终保存 SHA 完成 HDevEngine 正文解析校验与 `style scan` 确定性检查（退出码 `0`，零禁用算子），随后实跑全部 36 张跨格式包装图，单图平均耗时 **10.6 ms**（例如 `sample_01.jpg` 识读为批次 `B2803050309`、保质期 `2029.03.05`，置信度 `0.9949`）。 |
| **5. 独立只读审查与交付** | 独立只读审查子代理 + `evidence/review_session.json` | 对照项目规范逐项核对最终代码 SHA-256、原生批量算子写法、句柄释放配对（`clear_ocr_class_mlp` / `close_file`）与运行回执，全部通过后输出逐图/逐字符 CSV 与叠加结果图（效果见上方[实战案例 1](#showcase)）。 |

---

## 几个刻意坚持的工程原则

这套工具是按「真正在产线和开发机上长期用」来设计的，有几条底线一直没松过：

- **更新索引不打断正在干活的 AI**：Windows 不允许覆盖正被占用的数据库文件，所以 `index update` 会先在临时目录建新库、跑 `PRAGMA integrity_check`，再发布到 `data/versions/knowledge-<时间戳>-<sha8>.db` 并原子切换 `data/current.json` 指针。老连接继续读旧文件，新连接自动切新库，源文件没变时重复执行完全幂等。
- **把「静态检查」和「真跑通过」分得清清楚楚**：`hdev check` 只证明 XML 合法，`validate_hdevelop(validation_level="body")` 只证明 HDevEngine 能把正文和依赖解析通，`style scan` 只证明确定性风格达标——它们都不是「算法跑通了」；只有真正跑完 `run_hdevelop` 并拿到输出与独立 Golden 比对证据，才算实测。
- **保护原文件，不留脏状态**：改常量跑实验只动隔离目录里的临时 XML 副本；修改加密文件只有在复保、重开、实测、明文彻底清理之后，才会用 Windows 本地文件事务按 SHA-256 原子提交；任何一步失败原件都纹丝不动。
- **不装懂，数据带边界**：查不到的算子不硬猜；`max_bytes` / 分页截断全部显式标出；无头环境下未实际绘制的 `dev_*` 调用显式报 `display_not_rendered`；非 PNG 原生类型（如 `real` / 2 通道 / 4 通道图）做显示映射时会老实写明映射方式，绝不假装原图无损。

---

## 常用 CLI 速查

除了作为 MCP 给 AI 调用，大部分能力也可以直接在终端当工具用。将安装目录加入当前终端的 `PATH` 后直接运行 `halcon-mcp style ...`；也可用可执行文件完整路径调用。`style` 的 stdout/stderr 统一为 UTF-8（含重定向输出），无需先切换控制台代码页。

新增 hard 规则 `R09-TUPLE-FIND` 检查 `tuple_find` 未判 `-1` 就直接计数或索引；JSON 沿用 `checks[].rule_id/source/file/procedure/body_line/location/confidence/severity/verdict/message`，文件级 `enforced_files[].checks` 同步返回。`get_operator(..., parameter="orientation", detail="compact")` 可定向获取结果段及单位提示；正式参数名同样支持。

```bash
# 索引维护
halcon-mcp index status                       # 查看当前版本、哈希与残渣
halcon-mcp index verify                       # 校验索引完整性
halcon-mcp index cleanup                      # 清理旧版本（被占用只报告不强删）

# HDevelop 风格只读扫描与全局风格库
halcon-mcp style scan "D:\\work\\hdevelop" --format json
halcon-mcp style scan . --format table --max-files 200 --forbid-operator create_deep_ocr
halcon-mcp style scan . --format csv --no-compact
halcon-mcp style scan "D:\work\references" --samples --format json
halcon-mcp style list
halcon-mcp style use default --dest . --force

# HDevelop 源码小工具（不执行算法）
halcon-mcp hdev new coins.hdev                # 生成合法可加载的 .hdev 骨架
halcon-mcp hdev new lib.hdvp --procedure lib --verify-driver
halcon-mcp hdev check coins.hdev --require-main
halcon-mcp hdev show library.hdpl --procedure helper --json
halcon-mcp hdev convert locked.hdpl --action unprotect --expected-sha256 <sha> \
    --work-dir "D:\work" --protection-scope helper --password-stdin --json

# Runtime 命令行调试
halcon-mcp runtime validate library.hdpl --procedure Probe --validation-level body --json
halcon-mcp runtime run detect.hdev --constant DynOffset=7 --output CoinCount --mode items --json
halcon-mcp runtime inspect --script detect.hdev --region SelectedRegions --image Image \
    --metric mean --metric stddev --json
halcon-mcp runtime view capture --image sample.png --zoom 2 --mode display
halcon-mcp runtime sweep / compare / golden / evidence status|list|clean
```

### 按项目约定编辑

新建和编辑前，先读项目已有的 `halcon-mcp/HALCON_CODING_STANDARDS.md`。已确认的项目约定优先于共享指令、Runtime、`edit_hdevelop_code` 和 `halcon_usage_guide(topic="generating")` 中的示例。两项风格技能仍须显式调用，普通编辑不启动扫描、提炼或独立审查。

一批编辑按同一原始快照定位，范围不能重叠。先看完整预览，尤其检查用纯语句覆盖混合选区时删除的注释和空行。同一输入只改为 `dry_run=false` 提交。紧凑提交可能只给出 `diff_summary`。把 `new_file_sha256`（新建用 `file_sha256`）作为 `expected_sha256` 回读，逐行核对类型、间距、注释、空行及相邻行。有偏差就停止并报告。同一 SHA 验证正文后显式运行，核对执行 SHA 和实际输出。覆盖范围和复现步骤见[三端隔离对照记录](scripts/acceptance_108.md)。

### 如何阅读 schema 3 风格报告

`style scan` 从每个文件所在目录向上查找最近的项目规范，遇到 Git 根或只有自然语言规范的项目即停止。顶层 `r02`、`policy_source` 和 `forbidden_operators` 描述扫描入口。文件属于另一项目时，以 `enforced_files[]` 或 `skipped_exempt[]` 对应条目的同名字段为准。`--samples` 也按此方式确定规则来源。

扫描按 `halcon-mcp/metadata.json` 的 `files` 校验文件的 SHA-256，包括可选的 `r02.json`。例如 `{"schema_version":1,"confirmed":{"indent_width":2}}` 表示已确认每层缩进两空格。项目参数逐项优先于显式继承的快照。仅复制模板不会启用其中的规则。版本缺失、旧规范继承来源不明、未声明或有冲突的参数需要复核，原因见 `r02.rules`。资产损坏返回 3，包括组合项目丢失根清单或必需的继承快照。

启用 default v6 后，缩进含 Tab、违反每层四空格、分支或结束行错位，以及可确定的调用、逗号、赋值和注释间距错误都会触发 FAIL（退出码 1）。连续 10 条语句提示复核分段，过程累计至少 10 条语句且无正文注释提示复核注释。此类 REVIEW 不改变退出码。无可检查文件或受约束文件未读时返回 UNVERIFIED（2），已有硬失败优先。

每个过程满足 `comment_lines = blank_lines + comments`。去掉两端空白后为空或仅一个星号的注释节点计为空行。`*text` 计为正文注释，同时违反 v6 格式。`statement_lines` 单独统计语句。`typography` 提供频次最高的十种缩进宽度或间距组合、其余计数 `other`、完整分母 `total`、可判定数 `evaluated` 和通过数 `passed`。紧凑与完整输出均省略源码正文。显式加 `--samples` 才进入提炼模式，保留全部可读样本的 R02 实测分布，包括偏离规范的样本，`passed` 为 null。其他规则、豁免和覆盖检查照常执行。详见[参数和输出示例](src/halcon_mcp/assets/skills/halcon-style-author/references/profile-layout.md)。

项目 profile 元数据仍为 schema 2，兼容读取 schema 1。安装器在 `config/installer-agent-owners.json` 记录全局 default 的目录摘要，包含参数文件和模板。扫描和升级均保留既有项目副本。明确授权后用 `style use` 加 `--force` 更新，原目录保留为 `.bak`。

### 确认个人风格

显式调用 `halcon-style-author` 后，对照 `--samples` 分布和源码回读，逐项核对排版与注释习惯的出现数、分母、置信度和不同写法。仅将已确认的扫描参数写入 `r02.json`。未确认及样本不足项单列。复制已安装的默认模板会记录 `template_source`，不会继承模板的四空格缩进。阶段边界和注释用途由人工核对。

可以只确认规则，不保留任何示例。每段脱敏正文及其来源说明都须单独批准。优先选 3–5 段，每段 5–20 行，总计不超过 300 行。仅获批片段进入 `examples.md`，并为文件建立索引和哈希。零段时记录原因，省略该文件。应用后用项目扫描核对已确认参数，按实际文件核对回执。

在源码仓库激活项目环境后，可用 Bash 在新目录中生成并应用合成规范。合成用户确认每层两空格、赋值符两侧和逗号后各一空格、阶段之间至少一个空行、每阶段前用注释说明目的。两条命令均不使用个人风格库。

```bash
PYTHONPATH=src python scripts/style_author_fixture.py --dest tmp/style-107
HALCON_MCP_STYLE_HOME=tmp/style-107 PYTHONPATH=src python -m halcon_mcp.cli.main style use two-space --dest tmp/project-107 --json
```

生成器将 UTF-8 JSON 回执写到标准输出，管道和重定向也使用相同编码。风格库组装完成后才写入目标位置。若 `--dest` 已存在，生成器会报错退出并保留原内容。再次生成请指定新目录。

---

## 从源码构建安装包

开发机上构建 Windows `Setup.exe` 需要 **Inno Setup 6**（默认路径不对时可用 `HALCON_MCP_ISCC` 环境变量指定 `ISCC.exe`）：

```bash
uv sync --locked --extra dev --extra packaging

# 冻结 Python 运行时 → 审计产物不含 MVTec 受限资料 → 编译 Setup.exe → 输出 SHA-256
bash packaging/build_installer.sh

# 只做 PyInstaller 冻结，不编安装包
bash packaging/build_installer.sh --frozen-only

# 单独运行许可证审计与生成发行清单
python -m halcon_mcp.packaging licenses
python -m halcon_mcp.packaging manifest \
    --frozen build/pyinstaller/dist/halcon-mcp \
    --installer dist/HALCON-MCP-0.7.0-Setup.exe \
    --out dist/release-manifest.json
```

构建脚本只生成 `build/` 与 `dist/` 产物，不会自动运行安装器或改动系统设置。

---

<a id="limitations"></a>
## 先把丑话说在前头（当前限制与未验证项）

这个项目目前还在早期版本（`0.7.0`），有些边界和还没测透的地方直接写明白，省得你踩坑：

- **平台与版本**：Windows x64 + HDevelop；Runtime 支持具备官方 Python 绑定的 HALCON 版本（20.11 及以上），实测基线为 24.11.1.0。Runtime 会执行身份一致性校验；本机文档与 Runtime 版本不一致时默认告警，并将知识兼容性标记为 `UNVERIFIED`。
- **不自带 HALCON**：本仓库和安装包都不包含 MVTec 官方文档、范例、HALCON 本体或授权许可；Runtime 依赖的 `mvtec-halcon` 绑定也是安装时在目标机按授权自行从 PyPI 或本地 wheel 安装。
- **安装包与环境覆盖仍有限**：
  - 安装包目前**没有数字签名**，Windows SmartScreen 或杀软可能会拦截提醒。
  - 还没在「完全没装过开发环境的干净裸机」上跑完 Setup.exe 的安装、升级、卸载与客户端 UI 接入全流程。
  - DSH 目前只验证了 `web` 的隔离 Host 真实工具调用；`desktop` / `headless` / `dsh-tui` 的真实 Host 调用仍需后续实机验收。
  - 受保护源码目前支持整 `.hdev`、单 `.hdvp` 和全库同密码 `.hdpl`；混合保护或多密码布局会直接拒绝。
- **安全边界**：程序自身保证的是路径根边界、防路径穿越与重解析点、只读官方源目录、stdout 纯净与请求限额。**Windows 多用户隔离、安装目录 ACL 保护、跨账户数据防护**目前已明确移出验证范围，按单机个人开发机看待即可。
- **仓库内容与商标声明**：公开仓库只保留程序源码、常用脚本、案例图与打包配置；内部设计文档、完整验收记录和现场测试集由维护者留在本地。本项目为独立开源工具，与 MVTec Software GmbH 无官方关联；HALCON 和 HDevelop 为 MVTec Software GmbH 注册商标。

---

## Star 历史趋势

<a href="https://www.star-history.com/LonelyHerbivore/halcon-mcp">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=LonelyHerbivore/halcon-mcp&amp;type=Date&amp;theme=dark">
    <img alt="Star History of HALCON MCP" src="https://api.star-history.com/svg?repos=LonelyHerbivore/halcon-mcp&amp;type=Date">
  </picture>
</a>

---

## 支持 HALCON MCP ☕

如果 HALCON MCP 对你的机器视觉开发有所帮助，欢迎请作者喝杯咖啡，支持项目的持续开发与维护。赞赏完全自愿，所有功能均免费开放。Star、问题反馈与代码贡献同样是对项目的支持。

| 微信赞赏 | 支付宝 |
| :---: | :---: |
| <a href="./assets/sponsor/wechat.png"><img src="./assets/sponsor/wechat.png" alt="微信赞赏码" width="240"></a> | <a href="./assets/sponsor/alipay.jpg"><img src="./assets/sponsor/alipay.jpg" alt="支付宝收款码" width="240"></a> |

点击图片可查看原图。赞赏前请在支付应用中核对收款人信息。款项为直接向维护者提供的自愿赞赏，由微信或支付宝处理。

---

## 开源许可证

本项目以 [Apache License 2.0 (Apache-2.0)](LICENSE) 开源，允许使用、修改、分发及商业使用，须遵守许可证条款。

该许可证适用于 HALCON MCP 项目自身代码，不授予 MVTec HALCON 本体、官方文档、示例或其他第三方组件的使用和再分发权利。使用 HALCON 仍需遵守 MVTec 的授权条款。
