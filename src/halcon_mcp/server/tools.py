"""七个 MCP 工具的实现（与协议注册分离，便于单元测试）。

所有工具返回 **JSON-able dict**，统一带：
- ``ok``：是否成功；
- ``halcon_version``、``index_built_at``：数据版本与索引时间；
- ``origin``：``local``（本机官方资料）；
- ``truncated`` / ``has_more`` / ``next_offset``：分页与截断；
- 失败时 ``error`` 为结构化原因（``code`` + ``message``），不返回无说明的空结果。

安全边界：
- 只接受内部索引 ID，绝不接受文件路径；
- 读取前经 :func:`halcon_mcp.security.paths.validate_child_path` 复核；
- 输入有长度上限，输出有字符/条数上限。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from halcon_mcp.config import AppConfig
from halcon_mcp.knowledge.query import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    KnowledgeBase,
    build_match_query,
)
from halcon_mcp.knowledge.schema import KnowledgeError
from halcon_mcp.readers import guides as guide_reader
from halcon_mcp.readers.hdevelop import HDevelopParseError, read_hdevelop
from halcon_mcp.runtime.contract import LIGHTWEIGHT_CAPTURE_TIME_DESCRIPTION
from halcon_mcp.security.paths import UnsafePathError, validate_child_path
from halcon_mcp.versioning import knowledge_compatibility

MAX_QUERY_CHARS = 200
# M13：一次批量算子查询最多 10 个名称。上限来自复盘基线（一轮 32 次单查），
# 也是「单次请求别把整份算子表拉回来」的硬约束。
MAX_BATCH_NAMES = 10
MAX_EXAMPLE_LINES = 500
MAX_GUIDE_CHARS = guide_reader.MAX_MAX_CHARS
DEFAULT_GUIDE_CHARS = guide_reader.DEFAULT_MAX_CHARS
# 官方描述章节最长可达 30 万字符（get_data_code_2d_results），整段返回会压垮
# 客户端。这里按契约截断并显式披露，完整正文仍可按 help_path 打开原文。
MAX_OPERATOR_DESCRIPTION_CHARS = 4000
MAX_DESCRIPTION_PAGE_CHARS = 8000
DEFAULT_DESCRIPTION_PAGE_CHARS = 4000

SOLUTION_DISCOVERY_GUIDANCE = (
    "方案发现：开放式或复杂定位、匹配、测量、标定、配准、缺陷检测及难以解释的鲁棒性问题，"
    "先明确目标、约束和图像变化因素，在选择算法前优先用 get_guide_links 或 "
    'search_knowledge(kind="guide") 检索官方方案，按需用 read_guide_section 读取少量相关页，'
    "并用 search_examples / read_example 核对官方实现。kind=\"all\" 保持算子、示例、指南的顺序；"
    "方案发现使用指南专用入口。\n"
    "简单阈值、形态学、已指定算子或明确修改任务可直接查算子和示例。"
    "无相关条目或页面不可读时，记录实际状态，转向示例、算子与实测；"
    "保留 HALCON 版本、官方来源及页码。指南命中提供候选依据，选择少量可验证路线，"
    "再用独立 Runtime MCP 核实实际检测质量；同因失败反复出现时，依据新的官方证据重新考虑路线。\n"
)

USAGE_GUIDE: dict[str, dict[str, str]] = {
    "overview": {
        "title": "HALCON Knowledge MCP 使用总览",
        "body": (
            "本服务提供本机 HALCON（HDevelop）的**官方资料**检索：算子签名、"
            "官方示例、官方指南。它不执行 HALCON 代码，也不做图像推理。\n\n"
            "可用工具：\n"
            "- search_knowledge：跨算子/示例/指南统一检索；\n"
            "- get_operator：按精确算子名取签名与参数；\n"
            "- search_examples：按关键词或算子找官方示例；\n"
            "- read_example：按示例 ID + 行号读取原始 HDevelop 片段；\n"
            "- get_guide_links：按主题找官方指南与章节/页码；\n"
            "- read_guide_section：读取指南章节或 PDF 页文本；\n"
            "- halcon_usage_guide：本说明（topic=generating 提供纯 HDevelop 创建流程）。\n\n"
            "所有结果都带 halcon_version 与来源路径；查不到时返回 unavailable，"
            "不要凭记忆补全签名。工具 result 是紧凑 JSON 字符串，可用普通 json.loads 还原。\n"
            "get_operator 默认返回去重 description，并保留总长度、截断和规范化标记；"
            "description_normalize=false 在一个兼容周期内恢复旧正文。read_example 默认返回 text，"
            "format=\"json\" 保留旧 lines[] 结构。\n"
            + SOLUTION_DISCOVERY_GUIDANCE
            + "**典型用法**：用 get_operator(batch=[...], detail=\"compact\") 一次核对本次"
            "真正要用的算子；需要参数细节时只对那一个算子查 detail=\"full\"。"
            "编写多个对象的操作时优先考虑控制元组与原生批量算子；有顺序依赖、条件分支或"
            "语义不等价时用 for。\n"
            "需要交付**可运行**的 .hdev 时，先看 topic=generating：本机 HALCON 的 "
            ".hdev 是 XML，不能把纯文本代码改名成 .hdev。\n"
            "本服务不执行代码；真实执行、统计与预览属于独立的 Runtime MCP（可选）。"
        ),
    },
    "workflow": {
        "title": "推荐的查询流程",
        "body": (
            SOLUTION_DISCOVERY_GUIDANCE
            + "1. 列出**这次真正要用的**算子（通常 5–10 个），用 "
            "get_operator(batch=[...], detail=\"compact\") 一次核对签名与来源。\n"
            "   逐名称单查会把每次 3–7 KB 的 description/params 全部塞进上下文；"
            "compact 返回签名、来源及适用的单位/坐标 attention。\n"
            "   批量上限 10 个名称；需要参数细节时可用 parameter=\"orientation\" 等正式参数名或结果名"
            "定向读取，先定位参数段再应用正文预算；detail=\"full\" 默认使用去重正文，"
            "description_normalize=false 可在一个兼容周期内恢复旧正文。"
            "单算子正文过长时传 description_offset/description_limit（按 Unicode 字符，limit 上限 8000）"
            "分页；不要把分页参数与 batch 同传。\n"
            "2. 名称查不到时看返回的 kind：kind=\"procedure\" 说明它是官方 procedure"
            "库成员（如 disp_message、dev_update_off），按 call_form 调用并 import 对应"
            " .hdvp/.hdpl；kind=\"unknown\" 才按 next_steps 换关键词或用 "
            "search_knowledge(kind=\"operator\") 找正确名称。\n"
            "3. 方案涉及多个算子时，用 search_examples(operator=...) 找官方示例，"
            "再用 read_example 按行段读取真实代码。\n"
            "4. 若需补充方案依据，沿用前述方案发现路径，按页读取相关指南。\n"
            "5. 回答用户时附上 citation（本地路径或官方链接）与 halcon_version；"
            "compact 结果里的 source 就是可核验的官方帮助页路径。\n"
            "6. 不要声称已运行过这些代码——本服务从不执行 .hdev。\n"
            '7. 要落地脚本时优先用独立 Runtime MCP 的 edit_hdevelop_code(mode="create") '
            "提交纯 HDevelop code；详情见 topic=generating，`halcon-mcp hdev new` 为备选。"
            "再用 validate_hdevelop 确认加载，并显式 run_hdevelop 验证变量。"
            "outputs 默认空集合，默认不作即时采样；显式 outputs 的采样进入回执。"
            "脚本使用动态文件/目录时，用 run_hdevelop 的 extra_inputs 或 extra_input_dirs 声明；"
            "目录声明非递归、按文件名排序且最多 200 个文件 / 256 MiB。字面量 list_files/list_image_files"
            "目录会 best-effort 发现；未解析且无对应输入证据的路径会显示 inputs_untracked/input_warnings。"
            'capture_policy="lightweight" 默认在成功后将其余标量/小元组仅写 run.json；截断 outputs 在预算内托管完整元组，'
            '"none" 关闭；get_run_variables 按名读取值或 skipped 与原因。'
            "截断变量用回执中的 resume.next_request 调用 get_run_variables 续读；Worker 过期会返回 run_expired，绝不自动重跑。"
            "预算为字符串 4 KiB、元组 64 项、单变量 16 KiB、每次 256 变量/4096 项/1 MiB。"
            + LIGHTWEIGHT_CAPTURE_TIME_DESCRIPTION
            + "capture_control 用于在 Worker 内留存控制变量引用，供 inspect_runtime。"
            'Runtime 的 validate_hdevelop/run_hdevelop/read_hdevelop_code/capture_view/'
            'edit_hdevelop_code 均接受可选 detail="compact"（默认）/"full"（落盘记录始终完整）。'
            "Runtime 为无头（无 GUI）执行：dev_display/dev_disp_text 仅记录不渲染，触发 "
            'run_hdevelop 回执中的 warnings[]（code="display_not_rendered"，含被忽略调用名与次数），'
            "无头窗口下 dump_window_image 会得到空窗口；可视化预览或写图请改用 observe 预览、"
            "open_view+capture_view 图层或显式 write_image（需叠加区域时先 paint_region/paint_xld）。"
            "多图探针先用 HDevelop concat_obj 聚合，再在 run_hdevelop 的 observe 中显式设 "
            "aggregation='mosaic'（max_items 默认 6、上限 9，像素预算默认 1024×1024）；"
            "最终 PNG 无损编码并通过 HALCON 全图像素读回比较，缩放/通道变换/非原生映射会单独披露且不宣称源像素无损。"
            "细节用 inspect_runtime 或 open_view/capture_view 查看，避免写盘后反复读图。"
            "顺序上**先出可加载"
            "初稿再回头补细节**，不要先把整份文档读完。\n"
            "8. **错误处理要据实归因**：算子名查不到时按返回的 kind 与 next_steps 处理，"
            "不要臆造签名；真实执行报错时保留工具回执里的错误位置与 failure.kind，"
            "不要用相近算子替换来“让它跑通”。同一个失败假设连续两轮同因失败就停止重试，"
            "换新证据（示例、指南、更小的脚本）再归因，不要反复试同一写法。\n"
            "9. **交付数据**：真实执行后应直接用 Runtime MCP 返回的数值（如 count/area/"
            "center）整理 CSV/JSON；不需要为导出结果再写一段 HDevelop 算子链手工拼 JSON。"
            "本服务只提供知识，不执行代码，也不能替 Agent 判断结果是否正确。"
        ),
    },
    "version_policy": {
        "title": "版本与来源策略",
        "body": (
            "索引来自本机安装的 HALCON 官方资源，接受可解析且不低于 20.11 的版本。\n"
            "知识索引与 Runtime 版本不一致时默认告警并标记 knowledge_compatibility=UNVERIFIED，"
            "只读查询继续可用；HALCON_MCP_STRICT_KNOWLEDGE_VERSION=1 可启用严格模式。\n"
            "结果里的 version 来自帮助页标题；缺失时退回安装版本并标注。"
            "在线 MVTec 链接仅作补充，离线时本地查询保持可用。"
        ),
    },
    "examples": {
        "title": "示例读取约定",
        "body": (
            "read_example 的 line 编号方案是 **procedure_body_flattened**："
            "把文件内所有 procedure 的 body 行按文档顺序展平后从 1 开始编号。"
            "它不等于 HDevelop 显示的行号，也不等于文件物理行号；引用时请一并说明。\n"
            "每次最多返回 500 行，超出的部分用 next_start_line 继续读取。默认 format=\"text\""
            "返回紧凑 code；format=\"json\" 保留旧 lines[] 结构。code 每行是"
            "<procedure-local body_line>:<l|c>|<text>，并保留 next_start_line。\n\n"
            "**展开的代码行 ≠ 磁盘上的原始 XML 文件。** read_example 返回的是从 "
            "<l> / <c> 节点里取出的纯文本行，可以直接阅读和引用，但不能把这段纯文本"
            "改名保存成 .hdev —— 本机 HALCON 的 .hdev 是 XML 文档，纯文本会被拒绝"
            "加载（'The file is not a valid XML file'）。要生成可加载脚本，请用 "
            '独立 Runtime MCP 的 edit_hdevelop_code(mode="create") 提交纯代码；'
            'halcon_usage_guide(topic="generating") 提供流程，`halcon-mcp hdev new` 为备选。'
        ),
    },
    "generating": {
        "title": "用纯 HDevelop 源码创建、读取、编辑和验证程序",
        "body": (
            "**新建首选：独立 Runtime MCP 的 edit_hdevelop_code(mode=\"create\")。**\n"
            "将纯 HDevelop body 提交给共享生成器，按文件后缀选择参数。示例：\n"
            '  edit_hdevelop_code(path="D:/work/new.hdev", mode="create", '
            'code="* 示例\\nCount := 3", dry_run=true)\n'
            '  edit_hdevelop_code(path="D:/work/math.hdpl", mode="create", procedures=['
            '{"name":"AddValues","code":"Sum := A + B","parameters":[...],"visibility":"public"}], dry_run=true)\n'
            "检查 preview、predicted_sha256 与 validation；再以相同输入 dry_run=false 创建。"
            "文件操作继承运行 MCP 进程的 Windows 用户权限；不要求 --allow-root，目标已存在返回 target_exists。"
            "每条语句占一个物理行，注释、空行、缩进、中文和字符串按源码保留；"
            "多行或续行结构请先合并为完整单行。\n"
            ".hdev 仅接收 code，入口固定 main；.hdvp 接收 code、与文件主名一致的 procedure 和可选 parameters；"
            ".hdpl 仅接收非空 procedures 列表，项含唯一合法且非 main 的 name、非空 code，可选 parameters、"
            "visibility=public|private、documentation 字符串或 fields/parameters 结构；文件名不绑定过程名，生成原生 <library />。"
            "未知字段及超过 4 MiB 的源码会拒绝；procedures 只适用于 .hdpl。create 省略 expected_sha256/edits；"
            "默认 mode=\"edit\" 仍要求它们。\n"
            "**已有文件：read → edit。** read_hdevelop_code 返回 file_sha256 与 Procedure 内"
            "1 起 body_line；将该 SHA 作为 expected_sha256，使用 edits 做精准修改，"
            "先 dry_run=true 看 diff，再 dry_run=false 提交。\n"
            "**编辑失败：** expected_text_mismatch 的 error.actual_text 是目标节点文本，"
            "error.context 给出前后各三行及 body_line/kind/text；Procedure 级正文已由 actual_text 完整覆盖，"
            "context 返回空列表以去重。确认目标后可用 actual_text 修正 expected_text；"
            "若行号偏移，核对 error.closest_match.status=unique 的 start_line/end_line/text 后修正位置与期望文本。"
            "ambiguous/unavailable 时结合实际文本和上下文确认目标。"
            "选区类型冲突时 invalid_edit 的 error.lines 逐行给出 body_line/kind/text，可按同类分段 replace。"
            "insert/replace 混排用 kind=auto 按新文本逐行识别。省略 kind 时 insert 默认 auto，"
            "replace 继承同类选区类型并拒绝混选。显式 statement/comment 严格校验新文本。预览须核对未写回的注释和空行。"
            "优先依据单次错误对象修正，再 dry-run 并提交同一 SHA；file_changed 时重新读取。\n"
            "**多 Procedure：** read_hdevelop_code 支持 .hdev/.hdvp/.hdpl；已有原生 .hdpl 的 edits "
            "支持 create_procedure/update_procedure/delete_procedure，正文、完整接口、可见性与文档按需修改。\n"
            "**验证** 创建或修改后用新 SHA 回读并核对类型、文本、缩进和相邻行，调用 validate_hdevelop(procedure=..., "
            "validation_level=body, expected_sha256=...) 做非执行正文解析。structure 为结构，"
            "库的 load 只检查 import 声明；coverage 分别披露正文、执行与算法质量。"
            "随后显式 run_hdevelop 并核对实际变量；库用精确 import 的 .hdev driver 实际调用。"
            "dry-run 与无 Worker 创建仅结构校验，validation.status=UNVERIFIED。"
            '上述 read/edit/validate/run 工具均接受可选 detail="compact"（默认）/"full"，'
            '需要完整回执字段时显式传 detail="full"。\n'
            "**保护转换：** password_required 后取得本次密码授权，使用独立 Runtime 的 "
            "convert_hdevelop_source(action=unprotect) 建候选，再 read/edit/validate；"
            "reprotect 携带原件/候选 SHA、授权 procedures（全库单密码 .hdpl 可额外传 "
            "added_procedures/renamed_procedures/interface_procedures）及显式执行断言，经官方复保、原密码重开"
            "与独立 hrun 实际调用后提交。支持整文件单密码 .hdev、单 .hdvp、全库同密码 .hdpl；"
            "部分/混合/多密码布局按结构化结果处理。密码在轨迹中脱敏。结束时 discard 明文、"
            "release_runtime_objects 释放引用，再关闭 stdio 连接回收 Worker。知识 MCP 本身保持只读。\n\n"
            "**备选：** 创建 MCP 未提供时，用 `halcon-mcp hdev new` 生成骨架；"
            "下方保留 CLI 验证命令和文件格式参考，供故障诊断按需查阅。\n\n"
            "格式参考：本机 HALCON 的 .hdev / .hdvp 是 **UTF-8 XML**，由生成器序列化。"
            "以下为生成文件示例（XML 根版本字段以本机安装版本填写）：\n\n"
            "<?xml version='1.0' encoding='utf-8'?>\n"
            '<hdevelop file_version="1.2" halcon_version="20.11.0.0">\n'
            '  <procedure name="main">\n'
            "    <interface />\n"
            "    <body>\n"
            "      <c>* 中文注释 &lt;x&gt; &amp; y</c>\n"
            "      <l>dev_update_off ()</l>\n"
            "      <l>dev_update_on ()</l>\n"
            "    </body>\n"
            '    <docu id="main">\n'
            "      <parameters />\n"
            "    </docu>\n"
            "  </procedure>\n"
            "</hdevelop>\n\n"
            "不要把纯文本 HDevelop 语句直接改名成 .hdev：HALCON 会报 "
            "'The file is not a valid XML file'。\n\n"
            "规则依据本机 HALCON 实测；违反时加载失败：\n"
            "- 语句进 <l>，注释进 <c>；**非空注释的文本必须以 * 开头**，否则报 "
            "invalid program line；空/纯空白 <c> 实测可加载，无需补 *；\n"
            "- 一个 <l> 只放一条语句：单条语句折行 HALCON 可以加载，但两条语句塞进"
            "同一个 <l> 会报 invalid program line，生成器因此直接拒绝含换行的语句；\n"
            "- 文本按 XML 规则转义：& → &amp;，< → &lt;，> → &gt;；\n"
            "- 可执行入口是名为 main 的 procedure；.hdvp 是被 import 的库文件，"
            "**不能直接当脚本执行**（`hrun -b -P lib.hdvp` 必然失败）；\n"
            "- 同文件可以放多个 procedure（先 main，后其它），实测可加载；\n"
            "- 外部调用名取库文件**主文件名（stem）**，不是文件内的 procedure 名；"
            "因此 .hdvp 的文件名应与 procedure 名一致；\n"
            "- 只 `import` 不会解析库内语句（坏库也能 import 成功），"
            "**必须真实调用一次**才能暴露错误。\n\n"
            "生成方式（都不需要手写 XML）：\n"
            "  halcon-mcp hdev new out.hdev                  # 最小可加载脚本\n"
            "  halcon-mcp hdev new lib.hdvp --procedure lib  # procedure 骨架\n"
            "  halcon-mcp hdev new lib.hdvp --procedure lib --verify-driver\n"
            "                                     # 同时生成 lib_verify.hdev\n"
            "\nCLI 真实验证命令（备选；Runtime MCP 可直接 validate/run）：\n"
            '  hrun.exe -b -P "out.hdev"        # 退出码 0 = 严格加载通过\n'
            '  hrun.exe -b -P --dump=CoinCount "out.hdev"   # 需要变量值就加 --dump\n'
            "  # .hdvp 不能直接运行；用 --verify-driver 产出的 driver 验证：\n"
            '  hrun.exe -b -P "lib_verify.hdev"   # driver 内 import lib.hdvp 并调用 lib ()\n'
            "注意 `-d` 是短选项、需要紧跟变量名的方式与版本相关，建议直接用 "
            "--dump=<变量名>。\n\n"
            "**未真实运行不得称 PASS**：结构检查（halcon-mcp hdev check）只证明 XML "
            "与节点结构没问题，不证明算子调用合法、更不证明算法结果正确。"
            "以 run_hdevelop 或 hrun 的真实退出码与变量输出留证；尚未执行时"
            "如实说“未在 HALCON 运行过”。\n\n"
            "**用 Runtime MCP 执行（可选）**：若已启用独立的 HALCON Runtime MCP，"
            "可直接把生成好的 .hdev 交给它执行，不必先装 hrun：validate_hdevelop 校验加载，"
            "run_hdevelop 真实执行并返回控制变量、错误位置与耗时。脚本必须位于该服务"
            "授权的本机目录内；首次得到有效 Image/Region/XLD 后，可在同一次 "
            "run_hdevelop 里用 observe 取统计与诊断叠加图，无需重复执行。"
            "outputs 默认空集合，默认不作即时采样；显式 outputs 采样进入回执。"
            "脚本使用动态文件/目录时，用 run_hdevelop 的 extra_inputs 或 extra_input_dirs 声明；"
            "目录声明非递归、按文件名排序且最多 200 个文件 / 256 MiB。字面量 list_files/list_image_files"
            "目录会 best-effort 发现；未解析且无对应输入证据的路径会显示 inputs_untracked/input_warnings。"
            'capture_policy="lightweight" 默认成功后将其余轻量控制值仅写 run.json；截断 outputs 在预算内托管完整元组，'
            '"none" 关闭；get_run_variables 读取值或 skipped 与原因。'
            "截断变量按 run_hdevelop 回执的 resume.next_request 调用 get_run_variables 续读；Worker 过期返回 run_expired，分页绝不自动重跑。"
            "预算为字符串 4 KiB、元组 64 项、单变量 16 KiB、每次 256 变量/4096 项/1 MiB。"
            + LIGHTWEIGHT_CAPTURE_TIME_DESCRIPTION
            + "capture_control 用于在 Worker 内留存控制变量引用，供 inspect_runtime。"
            "Runtime 无 GUI：dev_display/dev_disp_text 仅记录不渲染并触发 warnings[]"
            '（code="display_not_rendered"），无头窗口下 dump_window_image 会得到空窗口；'
            "需要预览或输出图像请改用 observe 预览、open_view+capture_view 图层或脚本内显式 write_image。"
            "执行成功与观察成功都不等于算法正确，精度仍需独立 Golden 判定。"
        ),
    },
}


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def _base(kb: KnowledgeBase | None, runtime_version: str | None = None) -> dict[str, Any]:
    if kb is None:
        return {
            "ok": True, "halcon_version": "", "index_built_at": "", "origin": "local",
            "knowledge_available": False, "knowledge_compatibility": "UNVERIFIED",
        }
    try:
        payload = {
            "ok": True,
            "halcon_version": kb.halcon_version,
            "index_built_at": kb.built_at,
            "origin": "local",
            "knowledge_available": True,
            "knowledge_compatibility": "UNVERIFIED",
        }
        migration = getattr(kb, "operator_migration", None)
        if migration is not None:
            payload["operator_migration"] = migration
            if migration.get("state") != "current":
                payload["knowledge_migration"] = "REFRESH_REQUIRED"
        if runtime_version:
            compatibility = knowledge_compatibility(kb.halcon_version, runtime_version)
            payload["runtime_version"] = runtime_version
            payload["knowledge_compatibility"] = compatibility.compatibility
            if compatibility.warnings:
                payload["knowledge_warnings"] = list(compatibility.warnings)
        return payload
    except KnowledgeError as exc:
        # 元数据读不出来时（库在运行中被替换/损坏）不能让异常穿透成堆栈：
        # 返回空版本并披露原因，工具层仍给出结构化结果。
        return {
            "ok": True,
            "halcon_version": "",
            "index_built_at": "",
            "origin": "local",
            "knowledge_available": False,
            "knowledge_compatibility": "UNVERIFIED",
            "metadata_unavailable": str(exc),
        }


def _clamp_limit(limit: int | None, default: int = DEFAULT_LIMIT) -> int:
    if limit is None:
        return default
    return max(1, min(int(limit), MAX_LIMIT))


def _clamp_offset(offset: int | None) -> int:
    return max(0, int(offset or 0))


def _clean_query(query: str | None) -> str | None:
    if query is None:
        return None
    text = query.strip()
    if not text:
        return None
    return text[:MAX_QUERY_CHARS]


@dataclass
class ToolContext:
    """工具运行所需的环境快照。"""

    config: AppConfig
    kb: KnowledgeBase | None
    unavailable_reason: str | None = None
    runtime_version: str | None = None
    strict_knowledge_version: bool = False

    def resources_roots(self) -> list[Path]:
        """允许读取的官方资源根：HALCON 安装根 + 示例根（通常是两个目录）。"""
        roots: list[Path] = []
        for candidate in (self.config.halcon_root, self.config.examples_root):
            if candidate is not None:
                roots.append(candidate)
        return roots


def _knowledge_version_error(ctx: ToolContext) -> dict[str, Any] | None:
    if not ctx.strict_knowledge_version:
        return None
    if ctx.kb is None or not ctx.runtime_version:
        return _error(
            "knowledge_version_mismatch",
            "知识索引或经核验的 Runtime 回执不可用；严格版本模式已启用。",
        )
    compatibility = knowledge_compatibility(ctx.kb.halcon_version, ctx.runtime_version)
    if compatibility.compatibility == "VERIFIED":
        return None
    return _error(
        "knowledge_version_mismatch",
        "知识索引版本与 Runtime 不一致；严格版本模式已启用。",
    )


def _unavailable(ctx: ToolContext) -> dict[str, Any]:
    return _error(
        "unavailable",
        ctx.unavailable_reason or "知识库不可用：请先运行 `halcon-mcp index update`",
    )


def search_knowledge(
    ctx: ToolContext,
    query: str,
    kind: str = "all",
    limit: int | None = None,
    offset: int | None = None,
) -> dict[str, Any]:
    text = _clean_query(query)
    if text is None:
        return _error("invalid_argument", "query 不能为空")
    if kind not in ("all", "operator", "example", "guide"):
        return _error("invalid_argument", "kind 必须是 all/operator/example/guide")
    if ctx.kb is None:
        return _unavailable(ctx)
    version_error = _knowledge_version_error(ctx)
    if version_error is not None:
        return version_error
    limited = _clamp_limit(limit)
    start = _clamp_offset(offset)
    try:
        hits, total = ctx.kb.search(text, kind=kind, limit=limited, offset=start)
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))
    results = [
        {
            "id": hit.id,
            "kind": hit.kind,
            "title": hit.title,
            "summary": hit.summary,
            "source": hit.source,
            "version": hit.version,
        }
        for hit in hits
    ]
    payload = _base(ctx.kb, ctx.runtime_version)
    payload.update(
        {
            "query": text,
            "kind": kind,
            "results": results,
            "total": total,
            "has_more": start + len(results) < total,
            "next_offset": start + len(results) if start + len(results) < total else None,
            "match_terms": build_match_query(text),
        }
    )
    if not results:
        payload["note"] = (
            "没有命中。可尝试英文官方术语（如 threshold、matching、calibration），"
            "或改用 search_examples(operator=...)。"
        )
    return payload


_OPERATOR_DETAILS = ("full", "compact")

_UNKNOWN_NEXT_STEPS = (
    "用 search_knowledge(kind=\"operator\", query=...) 核对官方名称拼写。",
    "官方 procedure 库成员（如 disp_message、dev_update_off）不是算子，没有 Operator Reference 签名。",
    "确认本机 HALCON 安装包含 doc/html/reference/operators。",
)


def _operator_attention(operator: dict[str, Any]) -> list[str]:
    name = str(operator.get("name") or "")
    attention = []
    if name == "get_data_code_2d_results":
        attention.append("ResultNames='orientation' 的单位为度（degrees），范围 [-180, 180]，逆时针为正。")
    if name == "hom_vector_to_proj_hom_mat2d":
        attention.append("图像点按 x=Row、y=Col 传入；用于图像/区域/XLD 的矩阵以像素左上角为原点，"
                         "从像素中心坐标估计矩阵前，源点和目标点均加 0.5 px。")
    elif name.startswith("projective_trans_") and not name.endswith("_3d"):
        attention.append("二维图像坐标按 x=Row、y=Col；像素中心与像素左上角相差 0.5 px。"
                         "projective_trans_point_2d 使用像素中心坐标；projective_trans_image/region/contour_xld "
                         "使用像素边缘约定；projective_trans_pixel 在内部对输入加 0.5、输出减 0.5。")
    if re.search(r"calib|camera|data_code|bar_code|hom_mat|affine_trans|projective_trans", name):
        extras = operator.get("extras") or {}
        if isinstance(extras, str):
            extras = json.loads(extras)
        if isinstance(extras, dict) and extras.get("attention"):
            attention.append(str(extras["attention"]))
    return attention


def _parameter_filter(operator: dict[str, Any], parameter: str) -> dict[str, Any]:
    """先定位正式参数或结果名段落，再应用既有正文预算。"""
    params = [item for item in operator.get("params", [])
              if item["name"].casefold() == parameter.casefold()]
    description = str(operator.get("description") or "")
    headings = list(re.finditer(r"(?m)^'[^'\n]+'(?:,\s*'[^'\n]+')*:\s*$", description))
    sections = []
    for index, heading in enumerate(headings):
        if parameter.casefold() in [name.casefold() for name in re.findall(r"'([^']+)'", heading[0])]:
            end = headings[index + 1].start() if index + 1 < len(headings) else len(description)
            sections.append(description[heading.start():end].strip())
    return {
        "parameter": parameter, "parameter_status": "ok" if params or sections else "unavailable",
        "params": params,
        "description": "\n\n".join(dict.fromkeys(sections)) if sections
        else "\n".join(str(item.get("description") or "") for item in params),
    }


def _compact_operator(name: str, operator: dict[str, Any]) -> dict[str, Any]:
    """精简签名与来源；保留单位/坐标提示及显式请求的参数段。"""
    return {
        "name": str(operator.get("name") or name),
        "kind": "operator",
        "status": "ok",
        "signature": operator.get("signature"),
        "one_liner": operator.get("one_liner") or "",
        "version": operator.get("version"),
        "source": operator.get("help_path"),
        **({"attention": attention} if (attention := _operator_attention(operator)) else {}),
    }


def _procedures_of(ctx: ToolContext, name: str) -> list[dict[str, Any]]:
    """查官方 procedure 的全部 occurrence；测试桩没有该方法时按未收录处理。

    ``KnowledgeError`` 在这里一律当作「没有 procedure 信息」：诊断路径失败不该
    把「未收录」升级成整次查询失败。
    """
    try:
        lookup = getattr(ctx.kb, "procedures", None)
        if lookup is not None:
            found = lookup(name)
            return [dict(row) for row in found] if isinstance(found, list) else []
        # 兼容只有单条接口的实现：它自己会拒绝有歧义的名字。
        single = getattr(ctx.kb, "procedure", None)
        if single is None:
            return []
        found = single(name)
        return [dict(found)] if isinstance(found, dict) else []
    except KnowledgeError:
        return []


def _procedure_candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "library": row.get("library"),
            "official_library": row.get("official_library"),
            "rel_path": row.get("rel_path"),
            "source": row.get("source"),
            "version": row.get("halcon_version"),
            "call_form": row.get("signature"),
            "summary": row.get("summary") or "",
        }
        for row in rows
    ]


def _unavailable_entry(ctx: ToolContext, name: str, *, normalized: str) -> dict[str, Any]:
    """未收录名称的可信诊断：是官方 procedure 就说明白，否则给检索指引。

    两条路径都**不产出算子签名**——没有 Operator Reference 页面就没有官方签名。
    同名 procedure 出现在多个库文件里时，必须给出全部候选并标 ambiguous，
    不能挑一条当唯一 call_form。
    """
    found = _procedures_of(ctx, normalized)
    if found:
        candidates = _procedure_candidates(found)
        ambiguous = len(candidates) > 1
        entry: dict[str, Any] = {
            "name": normalized,
            "kind": "procedure",
            "status": "unavailable",
            # 这里刻意不用 "signature" 字段：它取自 .hdvp 的 <interface>，只说明
            # 怎么调用这个 procedure，调用方不得当成官方算子签名引用。
            "call_form": candidates[0].get("call_form"),
            "procedure": {
                "library": found[0].get("library"),
                "official_library": found[0].get("official_library"),
                "rel_path": found[0].get("rel_path"),
                "source": found[0].get("source"),
                "version": found[0].get("halcon_version"),
                "summary": found[0].get("summary") or "",
            },
            "message": (
                "该名称是 本机 HALCON 官方 procedure 库成员，不是算子；"
                "没有 Operator Reference 签名。call_form 取自库文件 <interface>，"
                "不是算子签名，参数不会被猜测。"
            ),
            "next_steps": [
                "需要调用它时按 call_form 传参，并在代码里 import 对应 .hdvp/.hdpl。",
                "需要算子签名时改用 search_knowledge(kind=\"operator\", query=...)。",
            ],
        }
        if ambiguous:
            # 顶层 call_form / procedure 只是第一个候选，保持既有字段可用；
            # ambiguous 与 candidates[] 才是完整事实，调用方必须按它选库文件。
            entry["ambiguous"] = True
            entry["candidates"] = candidates
            entry["message"] = (
                f"该名称在官方 procedure 库中有 {len(candidates)} 处同名定义"
                "（参数表可能不同），这里不是算子；没有 Operator Reference 签名。"
                "顶层 call_form 与 procedure 只对应 candidates[0]，"
                "请按 candidates[] 选定要 import 的库文件，不要把它当成唯一签名。"
            )
            entry["next_steps"] = [
                "先比对 candidates[].call_form，确认这次要用的库文件再传参。",
                "需要算子签名时改用 search_knowledge(kind=\"operator\", query=...)。",
            ]
        return entry
    return {
        "name": normalized,
        "kind": "unknown",
        "status": "unavailable",
        "message": (
            "本机索引中没有该算子。注意：只支持 本机 HALCON 的 HDevelop 签名；"
            "参数不会被猜测。"
        ),
        "next_steps": list(_UNKNOWN_NEXT_STEPS),
    }


def _single_operator_payload(
    ctx: ToolContext,
    normalized: str,
    operator: dict[str, Any],
    detail: str,
    parameter: str | None = None,
    description_offset: int | None = None,
    description_limit: int | None = None,
    description_normalize: bool = True,
) -> dict[str, Any]:
    payload = _base(ctx.kb, ctx.runtime_version)
    explicit_page = description_offset is not None or description_limit is not None
    # 显式分页沿用 0.5.1 的规范化语义；False 仅恢复未分页的旧正文。
    normalized_view = description_normalize or explicit_page
    normalized_description = operator.get("description_normalized") or operator.get("description") or ""
    if detail == "compact":
        payload.update(_compact_operator(normalized, operator))
        payload["detail"] = "compact"
    else:
        public_operator = {key: value for key, value in operator.items() if key != "description_normalized"}
        payload.update({"status": "ok", **public_operator})
        if attention := _operator_attention(operator):
            payload["attention"] = attention

    if normalized_view and parameter is None and (detail == "full" or explicit_page):
        payload["description"] = normalized_description
    if parameter is not None:
        source = dict(operator)
        if normalized_view:
            source["description"] = normalized_description
        payload.update(_parameter_filter(source, parameter), description_truncated=False, truncated=False)

    if "description" not in payload:
        return payload
    if not normalized_view:
        description = str(payload.get("description") or "")
        if parameter is None and len(description) > MAX_OPERATOR_DESCRIPTION_CHARS:
            payload["description"] = description[:MAX_OPERATOR_DESCRIPTION_CHARS]
            payload["description_truncated"] = True
            payload["description_total_chars"] = len(description)
            payload["truncated"] = True
            payload["note"] = (
                "description 已按输出上限截断；完整官方正文请打开 help_path 指向的本地帮助页。"
            )
        return payload

    description = str(payload.get("description") or "")
    offset = description_offset or 0
    limit = description_limit or DEFAULT_DESCRIPTION_PAGE_CHARS
    if offset > len(description):
        return _error(
            "invalid_argument",
            f"description_offset {offset} 超出正文范围（共 {len(description)} 个 Unicode 字符）",
        )
    page = description[offset : offset + limit]
    next_offset = offset + len(page) if offset + len(page) < len(description) else None
    payload["description"] = page
    payload.update(
        {
            "description_normalized": True,
            "description_offset": offset,
            "description_returned_chars": len(page),
            "description_next_offset": next_offset,
            "description_total_chars": len(description),
            "description_truncated": next_offset is not None,
            "truncated": next_offset is not None,
        }
    )
    if next_offset is not None:
        payload["note"] = (
            f"description 当前页已截断；请使用 description_offset={next_offset} 继续读取。"
        )
    elif parameter is not None:
        payload["note"] = f"已按 parameter=\"{parameter}\" 定向读取规范化正文。"
    return payload


def _batch_operator_payload(
    ctx: ToolContext,
    names: list[str],
    detail: str,
    parameter: str | None = None,
    description_normalize: bool = True,
) -> dict[str, Any]:
    """批量查询：保持请求顺序与重复项，逐条给出可核验来源或未收录诊断。

    省的是**往返次数与上下文体积**：compact 不带 4000 字符的 description 与
    params 列表，同一批算子的输出通常只有逐个全量查询的一小部分。
    """
    results: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    for index, raw in enumerate(names):
        text = str(raw or "").strip()
        if not text:
            invalid.append({"index": index, "error": "名称不能为空"})
            continue
        try:
            operator = ctx.kb.get_operator(text)  # type: ignore[union-attr]
        except KnowledgeError as exc:
            # 单个名称查询失败不能吞掉整批已查到的结果：逐条记录失败原因，
            # 其余条目照常返回。
            results.append(
                {
                    "name": text,
                    "kind": "unknown",
                    "status": "unavailable",
                    "message": f"该名称查询失败: {exc}",
                }
            )
            continue
        if operator is None:
            results.append(_unavailable_entry(ctx, text, normalized=text.lower()))
        elif detail == "compact" and parameter is None:
            results.append(_compact_operator(text, operator))
        else:
            results.append(
                _single_operator_payload(
                    ctx, text, operator, detail, parameter,
                    description_normalize=description_normalize,
                )
            )

    payload = _base(ctx.kb, ctx.runtime_version)
    payload.update(
        {
            "status": "ok" if not invalid else "partial",
            "detail": detail,
            "requested": len(names),
            "returned": len(results),
            "limit": MAX_BATCH_NAMES,
            "results": results,
            "not_found": [
                row["name"] for row in results if row.get("status") == "unavailable"
            ],
        }
    )
    if invalid:
        payload["invalid_entries"] = invalid
    return payload


def get_operator(
    ctx: ToolContext,
    name: str | None = None,
    *,
    batch: list[str] | str | None = None,
    detail: str = "full",
    parameter: str | None = None,
    description_offset: int | None = None,
    description_limit: int | None = None,
    description_normalize: bool = True,
) -> dict[str, Any]:
    """按精确名取算子签名，支持批量、精简模式和参数定向查询。

    - ``name``：单个算子名（既有契约，输出字段一个不改）；
    - ``batch``：最多 :data:`MAX_BATCH_NAMES` 个名称，按请求顺序返回；
    - ``detail="compact"``：签名、来源及适用的单位/坐标 attention。
    - ``parameter``：正式参数名或结果名（如 orientation），先定位段落再裁剪正文。

    未收录名称一律不给算子签名：确认是官方 procedure 时说明它是 procedure，
    否则给出检索指引。
    """
    if detail not in _OPERATOR_DETAILS:
        return _error("invalid_argument", "detail 必须是 full 或 compact")
    if not isinstance(description_normalize, bool):
        return _error("invalid_argument", "description_normalize 必须是布尔值")
    if parameter is not None:
        if not isinstance(parameter, str) or not parameter.strip() or len(parameter) > MAX_QUERY_CHARS:
            return _error("invalid_argument", "parameter 须为非空参数名或结果名，最多 200 字符")
        parameter = parameter.strip()
    if description_offset is not None and (
        isinstance(description_offset, bool)
        or not isinstance(description_offset, int)
        or description_offset < 0
    ):
        return _error("invalid_argument", "description_offset 必须是非负整数")
    if description_limit is not None and (
        isinstance(description_limit, bool)
        or not isinstance(description_limit, int)
        or description_limit < 1
        or description_limit > MAX_DESCRIPTION_PAGE_CHARS
    ):
        return _error(
            "invalid_argument",
            f"description_limit 必须是 1..{MAX_DESCRIPTION_PAGE_CHARS} 的整数",
        )
    if batch is not None and (description_offset is not None or description_limit is not None):
        return _error("invalid_argument", "batch 不能与 description_offset/description_limit 同时使用")
    if batch is not None:
        names = [batch] if isinstance(batch, str) else list(batch)
        if not names:
            return _error("invalid_argument", "batch 不能为空")
        if len(names) > MAX_BATCH_NAMES:
            return _error(
                "invalid_argument",
                f"batch 最多 {MAX_BATCH_NAMES} 个名称（收到 {len(names)} 个）；请分批查询。",
            )
        if ctx.kb is None:
            return _unavailable(ctx)
        version_error = _knowledge_version_error(ctx)
        if version_error is not None:
            return version_error
        return _batch_operator_payload(
            ctx, names, detail, parameter, description_normalize=description_normalize
        )

    normalized = (name or "").strip()
    if not normalized:
        return _error("invalid_argument", "name 不能为空")
    if ctx.kb is None:
        return _unavailable(ctx)
    version_error = _knowledge_version_error(ctx)
    if version_error is not None:
        return version_error
    try:
        operator = ctx.kb.get_operator(normalized)
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))
    if operator is None:
        payload = _base(ctx.kb, ctx.runtime_version)
        payload.update(_unavailable_entry(ctx, normalized, normalized=normalized.lower()))
        return payload
    return _single_operator_payload(
        ctx,
        normalized,
        operator,
        detail,
        parameter,
        description_offset,
        description_limit,
        description_normalize,
    )


def search_examples(
    ctx: ToolContext,
    query: str | None = None,
    operator: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
) -> dict[str, Any]:
    text = _clean_query(query)
    op = (operator or "").strip().lower() or None
    if text is None and op is None:
        return _error("invalid_argument", "query 与 operator 至少提供一个")
    if ctx.kb is None:
        return _unavailable(ctx)
    version_error = _knowledge_version_error(ctx)
    if version_error is not None:
        return version_error
    limited = _clamp_limit(limit)
    start = _clamp_offset(offset)
    try:
        operator_cache: dict[str, bool] = {}
        if op is None:
            rows, total = ctx.kb.examples_matching(
                text or "", limit=limited, offset=start
            )
            results = []
            for row in rows:
                found = _source_example_match(ctx, row, None, operator_cache)
                results.append(
                    _example_summary(row, source_operators=found[0] if found is not None else None)
                )
        else:
            # 关系表只是候选证据，不足以证明完整性；始终扫描当前查询宇宙，
            # 这样部分关系表（已有一个命中但遗漏其他示例）也会被回源补齐。
            indexed = ctx.kb.examples_matching_all(text or "", operator=op)
            source_rows = (
                ctx.kb.examples_all()
                if text is None
                else ctx.kb.examples_matching_all(text)
            )
            rows_to_scan: list[dict[str, Any]] = []
            seen_rows: set[str] = set()
            for row in [*source_rows, *indexed]:
                row_id = str(row.get("id") or row.get("abs_path") or "")
                if row_id in seen_rows:
                    continue
                seen_rows.add(row_id)
                rows_to_scan.append(row)
            verified: list[tuple[dict[str, Any], list[str], list[dict[str, Any]]]] = []
            for row in rows_to_scan:
                found = _source_example_match(ctx, row, op, operator_cache)
                if found is not None and found[1]:
                    verified.append((row, found[0], found[1]))
            # 算子单查的排序以专精度为主；带 query 时保留 FTS/BM25 的候选顺序，
            # 仅把同名示例提升到首位。
            if text is None:
                verified.sort(
                    key=lambda item: (
                        0 if str(item[0].get("id", "")).casefold() == op else 1,
                        0 if str(item[0].get("id", "")).casefold().startswith(op) else 1,
                        len(item[1]),
                        int(item[0].get("line_count") or 0),
                        str(item[0].get("id") or ""),
                    )
                )
            elif verified:
                verified.sort(
                    key=lambda item: 0
                    if str(item[0].get("id", "")).casefold() == op
                    else 1
                )
            total = len(verified)
            page = verified[start : start + limited]
            results = [
                _example_summary(
                    row,
                    matched_operator=op,
                    matched_procedures=procedures,
                    source_operators=operators,
                )
                for row, operators, procedures in page
            ]
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))

    payload = _base(ctx.kb, ctx.runtime_version)
    payload.update(
        {
            "results": results,
            "total": total,
            "has_more": start + len(results) < total,
            "next_offset": start + len(results) if start + len(results) < total else None,
        }
    )
    if text is not None and op is not None:
        payload["filters"] = {"query": text, "operator": op}
    if op is not None:
        payload["strict_operator_match"] = True
        payload["operator_match_confirmed"] = bool(results or total)
    if not results:
        payload["note"] = (
            f"没有确认调用算子 {op!r} 的官方示例；已严格过滤索引候选并回源扫描源码。"
            if op
            else "没有匹配的官方示例。示例能力依赖本机 HALCONEXAMPLES 目录；"
            "若未安装示例，算子查询仍然可用。"
        )
    return payload


_CALL_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_HDEV_STRING_RE = re.compile(r"'(?:\\.|''|[^'\\])*'|\"(?:\\.|\"\"|[^\"\\])*\"")


def _strip_hdevelop_strings(text: str) -> str:
    """移除 HDevelop 字符串字面量，避免字符串中的 ``name()`` 被当作调用。"""
    return _HDEV_STRING_RE.sub(" ", text)


def _source_example_match(
    ctx: ToolContext,
    row: dict[str, Any],
    operator: str | None,
    operator_cache: dict[str, bool] | None = None,
) -> tuple[list[str], list[dict[str, Any]]] | None:
    """统计源码中的官方唯一算子；指定 operator 时另返回 procedure-local 命中行。"""
    path_text = row.get("abs_path")
    if not path_text:
        return None
    try:
        path = validate_child_path(ctx.resources_roots(), Path(str(path_text)))
        parsed = read_hdevelop(path)
    except (UnsafePathError, HDevelopParseError, OSError):
        return None
    kb = ctx.kb
    if kb is None:
        return None
    cache = operator_cache if operator_cache is not None else {}
    procedure_names = {proc.name.casefold() for proc in parsed.procedures}
    operators: list[str] = []
    seen: set[str] = set()
    matches: list[dict[str, Any]] = []
    local_lines: dict[int, int] = {}
    local_counts: dict[str, int] = {}
    target = operator.casefold() if operator is not None else None
    for line in parsed.lines:
        local_counts[line.procedure] = local_counts.get(line.procedure, 0) + 1
        local_lines[line.number] = local_counts[line.procedure]
        if line.is_comment:
            continue
        match = _CALL_RE.match(_strip_hdevelop_strings(line.text))
        if match is None:
            continue
        name = match.group(1)
        lowered = name.casefold()
        if lowered in procedure_names:
            continue
        if lowered not in cache:
            cache[lowered] = kb.get_operator(name) is not None
        # 官方 Operator Reference 是权威判据：名称即使与 HDevelop 控制词重名
        # （例如 stop）也必须保留；未收录的语法名称自然会被过滤。
        if not cache[lowered]:
            continue
        if lowered not in seen:
            seen.add(lowered)
            operators.append(name)
        if lowered == target and len(matches) < 3:
            matches.append(
                {"procedure": line.procedure, "body_line": local_lines[line.number]}
            )
    return operators, matches


def _example_summary(
    row: dict[str, Any],
    *,
    matched_operator: str | None = None,
    matched_procedures: list[dict[str, Any]] | None = None,
    source_operators: list[str] | None,
) -> dict[str, Any]:
    # 所有查询路径只接收通过官方算子判定的源码统计，不回退到旧索引关系。
    operators = list(source_operators or [])
    operators_total = len(operators) if source_operators is not None else None
    if matched_operator is not None:
        operators = [item for item in operators if item.casefold() != matched_operator.casefold()]
        operators.insert(0, matched_operator)
    visible = operators[:30]
    return {
        "example_id": row.get("id"),
        "title": row.get("title"),
        "summary": row.get("summary") or row.get("description") or "",
        "category": row.get("category"),
        "operators": visible,
        "operators_total": operators_total,
        "operators_truncated": len(operators) > len(visible),
        **(
            {"operators_verification": "UNVERIFIED", "operators_note": "源码不可读或不可解析，无法确认算子统计。"}
            if source_operators is None
            else {}
        ),
        "matched_operator": matched_operator,
        "matched_procedures": matched_procedures or [],
        "source": row.get("abs_path"),
        "halcon_version": row.get("halcon_version"),
        "line_count": row.get("line_count"),
    }


def read_example(
    ctx: ToolContext,
    example_id: str,
    start_line: int | None = None,
    max_lines: int | None = None,
    format: str = "text",
) -> dict[str, Any]:
    if format not in ("text", "json"):
        return _error("invalid_argument", "format 必须是 text 或 json")
    eid = (example_id or "").strip()
    if not eid:
        return _error("invalid_argument", "example_id 不能为空")
    if ctx.kb is None:
        return _unavailable(ctx)
    version_error = _knowledge_version_error(ctx)
    if version_error is not None:
        return version_error
    try:
        row = ctx.kb.example(eid)
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))
    if row is None:
        return _error("not_found", f"未知的 example_id: {eid}（只能使用索引中的 ID）")

    path_text = row.get("abs_path")
    if not path_text:
        return _error("unavailable", "该示例没有可用源文件")
    try:
        path = validate_child_path(ctx.resources_roots(), Path(str(path_text)))
    except UnsafePathError as exc:
        return _error("unsafe_path", str(exc))
    try:
        parsed = read_hdevelop(path)
    except HDevelopParseError as exc:
        return _error("parse_failed", str(exc))

    total = len(parsed.lines)
    start = max(1, int(start_line or 1))
    if start > total and total > 0:
        return _error("invalid_argument", f"start_line {start} 超出范围（共 {total} 行）")
    span = max(1, min(int(max_lines or 200), MAX_EXAMPLE_LINES))
    end = min(total, start + span - 1)
    selected = [line for line in parsed.lines if start <= line.number <= end]
    remaining = max(0, total - end)
    local_counts: dict[str, int] = {}
    local_lines: dict[int, int] = {}
    for line in parsed.lines:
        local_counts[line.procedure] = local_counts.get(line.procedure, 0) + 1
        local_lines[line.number] = local_counts[line.procedure]

    payload = _base(ctx.kb, ctx.runtime_version)
    payload.update(
        {
            "example_id": eid,
            "title": row.get("title"),
            "source": str(path),
            "halcon_version": parsed.halcon_version,
            # 这里的 lines[] 是从 <l>/<c> 节点里取出的纯文本；磁盘上的原文件是
            # XML。两者不能互换：把纯文本另存成 .hdev 会被 HALCON 拒绝加载。
            "source_format": "hdevelop_xml",
            "code_view": "flattened_procedure_body",
            "format": format,
            "raw_xml_note": (
                "code 是按 procedure-local body_line 展开的纯文本视图，原始文件仍是 source 指向的 XML。"
                if format == "text" else
                "lines[] 是解析后的纯文本代码行，不是可直接保存的源文件。"
                "原始文件是 XML（<l> 语句 / <c> 注释，非空注释文本以 * 开头），"
                "位于 source 给出的路径。要生成新的可加载脚本，请用 "
                '独立 Runtime MCP 的 edit_hdevelop_code(mode="create") 提交纯代码，'
                '详情见 halcon_usage_guide(topic="generating")；`halcon-mcp hdev new` 为备选，'
                "不要把这些代码行直接改名成 .hdev。"
            ),
            "line_scheme": "procedure_body_flattened",
            "physical_line_scheme": "xml_file_line",
            "procedures": [proc.name for proc in parsed.procedures],
            "start_line": start,
            "end_line": end,
            "total_lines": total,
            "remaining_lines": remaining,
            "truncated": remaining > 0,
            "next_start_line": end + 1 if remaining > 0 else None,
        }
    )
    if format == "text":
        payload["line_format"] = "<body_line>:<l|c>|<text>"
        payload["code"] = "\n".join(
            f"{local_lines[line.number]}:{'c' if line.is_comment else 'l'}|{line.text}"
            for line in selected
        )
    else:
        payload["lines"] = [
            {
                "line": line.number,
                "physical_line": line.physical_line,
                "kind": line.kind,
                "text": line.text,
                "procedure": line.procedure,
            }
            for line in selected
        ]
    return payload


def get_guide_links(
    ctx: ToolContext,
    topic: str,
    limit: int | None = None,
    offset: int | None = None,
) -> dict[str, Any]:
    text = _clean_query(topic)
    if text is None:
        return _error("invalid_argument", "topic 不能为空")
    if ctx.kb is None:
        return _unavailable(ctx)
    version_error = _knowledge_version_error(ctx)
    if version_error is not None:
        return version_error
    limited = _clamp_limit(limit)
    start = _clamp_offset(offset)
    try:
        # 先按 topic 精确匹配；命中数为 0 才退回 FTS 检索。
        # 注意判据是「总数」而不是「本页是否为空」：否则翻到尾部时会误触发
        # FTS 兜底，把两套排序混在一起，分页就不可复现了。
        rows, total = ctx.kb.guides_for_topic(text, limit=limited, offset=start)
        if total == 0:
            hits, total = ctx.kb.search(text, kind="guide", limit=limited, offset=start)
            found = [ctx.kb.guide(hit.id) for hit in hits]
            rows = [row for row in found if row is not None]
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))

    results = [
        {
            "guide_id": row.get("id"),
            "topic": row.get("topic_name"),
            "manual": row.get("manual"),
            "format": row.get("format"),
            "path": row.get("abs_path"),
            "rel_path": row.get("rel_path"),
            "page": row.get("page"),
            "summary": row.get("description"),
            "halcon_version": row.get("halcon_version"),
            "readable": bool(row.get("abs_path")),
        }
        for row in rows
    ]
    seen = start + len(results)
    payload = _base(ctx.kb, ctx.runtime_version)
    payload.update(
        {
            "topic": text,
            "results": results,
            "total": total,
            "has_more": seen < total,
            "next_offset": seen if seen < total else None,
        }
    )
    if not results:
        payload["note"] = (
            "没有匹配的官方指南。指南依赖本机 doc/pdf 与 help/index_manuals_*.xml；"
            "缺失时算子与示例查询仍可用。"
        )
    return payload


def read_guide_section(
    ctx: ToolContext,
    guide_id: str,
    section_or_page: str | int | None = None,
    max_chars: int | None = None,
) -> dict[str, Any]:
    gid = (guide_id or "").strip()
    if not gid:
        return _error("invalid_argument", "guide_id 不能为空")
    if ctx.kb is None:
        return _unavailable(ctx)
    version_error = _knowledge_version_error(ctx)
    if version_error is not None:
        return version_error
    try:
        row = ctx.kb.guide(gid)
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))
    if row is None:
        return _error("not_found", f"未知的 guide_id: {gid}")

    fmt = str(row.get("format") or "").upper()
    raw_page = row.get("page")
    page: int | None = int(raw_page) if isinstance(raw_page, int) else None
    requested = ""
    if section_or_page is not None and str(section_or_page).strip():
        requested = str(section_or_page).strip()
        if fmt == "PDF":
            if not requested.isdigit():
                return _error("invalid_argument", "PDF 指南的 section_or_page 需为页码（正整数）")
            page = int(requested)
        # HTML 指南的 section_or_page 是章节（标题或 1 起始序号），不能在这里
        # 按页码校验——否则会被静默忽略（旧实现就是这样）。
    chars = guide_reader.clamp_max_chars(max_chars)

    path_text = row.get("abs_path")
    if not path_text:
        payload = _base(ctx.kb, ctx.runtime_version)
        payload.update(
            {
                "status": "unavailable",
                "guide_id": gid,
                "path": None,
                "rel_path": row.get("rel_path"),
                "message": (
                    "该指南的本地文件不存在，无法提取正文。"
                    "请按 rel_path 对照本机 HALCON 安装目录，或参考 MVTec 官方在线资料。"
                ),
            }
        )
        return payload

    try:
        path = validate_child_path(ctx.resources_roots(), Path(str(path_text)))
    except UnsafePathError as exc:
        return _error("unsafe_path", str(exc))

    try:
        if fmt == "PDF":
            if page is None:
                return _error("invalid_argument", "PDF 指南需要具体页码 section_or_page")
            text_result = guide_reader.read_pdf_page(path, page, max_chars=chars)
        else:
            text_result = guide_reader.read_html_section(
                path, section=requested or None, max_chars=chars
            )
    except guide_reader.GuideReadError as exc:
        return _error("read_failed", str(exc))

    payload = _base(ctx.kb, ctx.runtime_version)
    payload.update(
        {
            "status": "ok",
            "guide_id": gid,
            "title": text_result.title,
            "manual": row.get("manual"),
            "format": fmt,
            "path": str(text_result.path),
            "page": text_result.page,
            "text": text_result.text,
            "truncated": text_result.truncated,
            "max_chars": chars,
        }
    )
    if fmt != "PDF":
        payload["section"] = text_result.section
        payload["section_count"] = text_result.section_count
        # 给出可选章节，Agent 才知道下一次该传什么；限制条数避免大页面刷屏。
        payload["section_titles"] = list(text_result.section_titles[:30])
    if text_result.extraction_note:
        payload["extraction_note"] = text_result.extraction_note
    return payload


def halcon_usage_guide(ctx: ToolContext, topic: str = "overview") -> dict[str, Any]:
    key = (topic or "overview").strip()
    entry = USAGE_GUIDE.get(key)
    if entry is None:
        return _error("invalid_argument", f"topic 必须是 {', '.join(USAGE_GUIDE)}")
    version_error = _knowledge_version_error(ctx)
    if version_error is not None:
        return version_error
    payload = _base(ctx.kb, ctx.runtime_version)
    payload.update(
        {
            "topic": key,
            "title": entry["title"],
            "content": entry["body"],
            "topics": list(USAGE_GUIDE),
        }
    )
    # 使用说明本身不依赖索引（静态文本），因此仍返回 ok=True；但必须把索引
    # 不可用这一事实结构化披露，避免调用方以为查询结果是基于本机官方资料。
    if ctx.kb is None:
        payload["knowledge_index"] = {
            "available": False,
            "reason": ctx.unavailable_reason
            or "知识库不可用：请先运行 `halcon-mcp index update`",
        }
    return payload


def dumps(payload: dict[str, Any]) -> str:
    """工具结果紧凑序列化为 JSON 文本（UTF-8，不转义中文）。"""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
