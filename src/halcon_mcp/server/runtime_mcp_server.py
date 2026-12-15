"""可选 Runtime MCP Server（执行/观察，**必须由用户显式启用**）。

与只读知识 MCP 的分工：

| | 知识 MCP（``halcon-mcp serve``） | Runtime MCP（``halcon-mcp runtime serve``） |
|---|---|---|
| 工具 | 七个知识查询工具 | ``validate_hdevelop`` / ``run_hdevelop`` / ``get_run_variables`` |
| 进程 | 不导入 ``halcon``，只读 | 启动独立 Worker 子进程执行 HDevEngine |
| 权限 | 只读官方资料 | 继承当前 Windows 用户文件权限执行脚本 |
| stdout | 仅 MCP 协议 | 仅 MCP 协议（HALCON/Worker 日志一律走 stderr） |

两者**必须分开启动**：知识 MCP 绝不因为安装了本模块而获得执行能力，这既是
v0.2 计划 §0 的权限分离要求，也让「未启用执行时旧知识 MCP 仍只读」可被独立验证
（T9-4）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import inspect
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, cast, get_type_hints

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context

from halcon_mcp import __version__
from halcon_mcp.runtime import tools as runtime_tools
from halcon_mcp.runtime.cancellation import (
    CANCEL_DETECTION_MAX_MS,
    CLEANUP_MAX_SECONDS,
    CLEANUP_MAX_SWEEP_SECONDS,
    DISCONNECT_DETECT_POLL_SECONDS,
    DISCONNECT_DETECTION_MAX_SECONDS,
    NO_CONTEXT,
    SOURCE_CLIENT_CANCEL,
    SOURCE_DISCONNECT,
    CancellationSignal,
    ExperimentRecord,
    ExperimentRegistry,
    PeerCancellationWatch,
    WatchChannel,
    new_connection_id,
    new_service_kennung,
    peer_cancel_event,
    remember_session,
)
from halcon_mcp.runtime.contract import (
    DEFAULT_CAPTURE_POLICY,
    DEFAULT_RESPONSE_DETAIL,
    LIGHTWEIGHT_CAPTURE_TIME_DESCRIPTION,
)
from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig
from halcon_mcp.runtime.experiment_contract import GOLDEN_PURPOSE_CANDIDATE

SERVER_NAME = "halcon-runtime"


class ActiveExperiment:
    """一个正在执行的实验与它的取消信号（Ticket #8）。

    ``cancel()`` 可以从**任意线程**调用：MCP 请求投递线程、断连监听线程，或
    后续 #9 的截止计时器。重复调用只保留第一次的来源。
    """

    def __init__(
        self,
        *,
        connection_id: str,
        registry: ExperimentRegistry,
        kind: str,
        label: str = "",
        evidence_dir: str | None = None,
    ) -> None:
        self.connection_id = connection_id
        self.kind = kind
        self.label = label
        self.evidence_dir = evidence_dir
        self.signal = CancellationSignal()
        experiment_id = registry.begin(
            connection_id=connection_id,
            experiment_id=new_experiment_id(),
            kind=kind,
            label=label,
            evidence_dir=evidence_dir,
        ).experiment_id
        self.experiment_id = experiment_id
        self._registry = registry
        self._lock = threading.Lock()
        self._pid_seen = False
        self.worker_pid: int | None = None

    def cancel(self, *, source: str, reason: str | None = None) -> None:
        self.signal.set(source=source, reason=reason)

    @property
    def cancelled(self) -> bool:
        return self.signal.is_set()

    def observe(self, controller: Any) -> None:
        """把本次实验 Worker 的 PID / epoch 写进归属表。"""
        # validate_hdevelop 在主 Controller 内创建独占 Controller；优先观察它，
        # 避免把普通 run 的 Worker 归到验证实验名下。
        observed = _experiment_controller(controller, self.kind)
        worker = getattr(observed, "_worker", None)
        pid = getattr(getattr(worker, "proc", None), "pid", None)
        if not isinstance(pid, int):
            return
        self._pid_seen = True
        self.worker_pid = pid
        fields: dict[str, Any] = {"worker_pid": pid}
        epoch = getattr(worker, "epoch", None)
        if isinstance(epoch, str):
            fields["worker_epoch"] = epoch
        run_id = getattr(observed, "_validation_run_id", None)
        if isinstance(run_id, str):
            fields["run_id"] = run_id
        self._registry.update(self.experiment_id, **fields)


def _experiment_controller(controller: Any, kind: str) -> Any:
    """验证归属只读取专用 Controller，其余实验复用会话 Controller。"""
    return (
        getattr(controller, "_validation_controller", None) if kind == "validation" else controller
    )


def _begin_cleanup(registry: ExperimentRegistry, experiment_id: str) -> None:
    registry.merge_cleanup(experiment_id, started=True, started_at=_now())


def _finish_cleanup(
    registry: ExperimentRegistry, experiment_id: str, evidence: dict[str, Any]
) -> None:
    registry.merge_cleanup(
        experiment_id,
        finished=True,
        finished_at=_now(),
        # None 表示进程探测未知，不能降级成「已确认停止」。
        tree_stopped=evidence.get("tree_stopped"),
        detail=evidence,
    )


def _now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="milliseconds")


def new_experiment_id() -> str:
    import uuid

    return f"exp_{uuid.uuid4().hex[:12]}"


INSTRUCTIONS = (
    "本服务在本机真实执行当前 HALCON HDevelop 脚本（HDevEngine），执行前校验安装、Python binding 与 native 版本，并返回控制变量、"
    "错误位置与耗时。它是**可选**的执行服务，与只读知识 MCP 分开启动。\n"
    "工具文本结果使用紧凑 JSON 编码，result 字符串仍可由普通 json.loads 还原；capture_view 保留图像内容块。\n"
    "**读取源码**：已保存 .hdev/.hdvp/.hdpl 优先用 read_hdevelop_code 获取纯代码、Procedure 清单"
    "和接口；按各 Procedure 内 1 起 body_line 定位。默认返回紧凑行文本（code 字段，每行 "
    "<body_line>:<l|c>|<text>，l=语句、c=注释、保留缩进），省略 limit 时自适应整段读取"
    "（约 500 行级 Procedure 可一次读完，上限 text 1000 行 / json 500 行且受 128 KiB 字节预算约束）；"
    '需要原有 JSON 行对象结构时显式传 format="json" 或 detail="full"。后续分页传 expected_sha256，'
    "文件变化后重新读取首屏；incomplete_semantic_view 表示存在尚未可靠解释的内容。读取无需 Worker。\n"
    "**编辑诊断**：edit_hdevelop_code 的 expected_text_mismatch 在 error 内返回 procedure、"
    "start_line/end_line、expected_text/actual_text、前后各三行 context 和 closest_match"
    "（unique 才给匹配行区间与文本；ambiguous/unavailable 附原因）；Procedure 级以 context=[] 去重完整正文。"
    'insert/replace 混排用 kind="auto" 逐行识别新文本。省略 kind 时 insert 默认 auto，'
    "replace 继承同类选区类型并拒绝混选。选区类型冲突时 invalid_edit 的 error.lines 逐行列出 "
    "body_line/kind/text。显式 statement/comment 严格校验新文本。诊断在 compact/full 和预览/提交中一致。"
    "先 dry_run 核对删除行，按原 SHA 提交，再用新 SHA 回读核对类型和排版，验证正文后显式运行。\n"
    "**多 Procedure 工程**：在原生 .hdpl 上用 edit_hdevelop_code 的 create_procedure/"
    "update_procedure/delete_procedure 新增、修改、删除正文或接口，先 dry_run 再提交同一 SHA。"
    "修复时依据 failure.errors[] 的 source_file/source_sha256/procedure/body_line 定位确切文件；"
    "resolved=false 时保留原因并重新读取来源。最后修改后验证并运行最终 SHA 对应版本。\n"
    "**受保护源码**：password_required 后取得本次密码与执行验证授权，使用 "
    "convert_hdevelop_source(action=unprotect) 在授权 work_dir 解锁独立候选，"
    "再 read/edit/validate；action=reprotect 带原件及候选 SHA、授权 procedures"
    "（全库统一密码 .hdpl 可额外传 added_procedures/renamed_procedures/interface_procedures）、"
    "verification_code/verification_check，官方复保、原密码重开与独立 hrun 断言成功后提交。"
    "支持整文件单密码 .hdev、单 .hdvp、全库同密码 .hdpl；部分/混合/多密码以结构化结果拒绝。"
    "密码仅作本次参数，记录工具轨迹前脱敏。放弃或结束编辑用 action=discard 回收明文。\n"
    "**验证层级**：validate_hdevelop 的 structure 为结构证据，load 对库只验证 import 声明，"
    "body 为指定过程及可达依赖的非执行正文解析；coverage 分别披露执行和算法精度。"
    "库实际调用用独立 .hdev driver 精确 import 后 run_hdevelop，核对输出断言。"
    "会话结束先 discard 未提交候选、release_runtime_objects，再关闭 stdio 连接回收 Worker。\n"
    "**输入/资源声明**：run_hdevelop 可用 extra_inputs=[文件路径, ...] 或 extra_input_dirs=[目录, ...]"
    "补齐变量路径；目录按文件名排序、非递归展开，最多 200 个文件 / 256 MiB，超限返回 inputs_truncated。"
    '回执 inputs[] 与 run.json 记录 source="declared"、relative_path、declared_via 及执行前后 SHA；'
    '静态 list_files/list_image_files 发现保持 source="static"、discovery="list_files"（best_effort）。'
    "声明提供文件身份而非实际加载证明；动态未声明输入返回 inputs_untracked/input_warnings。"
    "extra_inputs 逐项检查常规文件；extra_input_dirs 必须是现有目录，否则返回 phase=resolve、code=input_not_dir。"
    "声明文件的 SHA/类型诊断独立于执行状态；执行期间变化记录 content_changed。"
    "省略 extra_inputs/extra_input_dirs 时，原有输入发现行为保持不变。\n"
    "**控制变量留存**：outputs 默认空集合，默认不作即时采样；显式 outputs 的采样进入回执。"
    'capture_policy="lightweight"（默认）在成功后将其余标量/小元组保存到 run.json，'
    'capture_policy="none" 关闭此项。字符串上限 4 KiB、元组 64 项、单变量 16 KiB，'
    "每次最多 256 变量/4096 项/1 MiB（预算常量见 runtime.contract）；超限写 skipped 与原因。"
    + LIGHTWEIGHT_CAPTURE_TIME_DESCRIPTION
    + "get_run_variables 按名读取值或 skipped；compact/full 均不内联轻量值与 skipped。"
    "capture_control 仅在 Worker 内留存控制变量引用，供 inspect_runtime；三种机制独立。"
    "失败路径仅保留既有显式 outputs 采样。\n"
    "**回执分层**：validate_hdevelop/run_hdevelop/read_hdevelop_code/capture_view/"
    'edit_hdevelop_code 均接受可选 detail="compact"（默认）或 "full"；'
    "compact 裁剪冗余明细（如 validate_hdevelop 将内置 procedure 清单替换为计数、"
    "run_hdevelop 将 dev_calls 聚合为频次字典并省略 request/sample/available_control_vars "
    "与重复说明、read_hdevelop_code 默认返回紧凑行文本 code 并省略空元数据、"
    "capture_view 将源信息集中于 view.source、坐标映射集中于 geometry，省略重复图层配置、"
    "edit_hdevelop_code 提交时以 diff_summary 替代 diff/create preview 正文，保留哈希与验证）；"
    "dry_run=true 保留完整预览，full 逐字段保留既有回执，截图像素与落盘产物保持完整。"
    '需要完整明细时显式传 detail="full"（read_hdevelop_code 亦支持 format="json" 恢复 JSON 行对象；'
    "落盘 run.json 始终完整）。\n"
    "**无头显示语义**：本服务无 GUI，dev_open_window 只打开不可见空窗口，dev_display/"
    "dev_disp_text 仅拦截记录而不渲染；脚本含此类绘制调用时，run_hdevelop 回执新增结构化 "
    'warnings[]（code="display_not_rendered"，含被忽略调用的名称与次数，compact/full 均保留，'
    "不改变 status/exit_status）。无头窗口下 dump_window_image 会得到空窗口（不含 dev_display "
    "的底图或区域）；可视化预览或写图请改用 observe 预览、open_view+capture_view 图层或显式 "
    "write_image（需叠加区域时先 paint_region/paint_xld 再 write_image）。\n"
    '**典型流程**：1) 用知识 MCP 的 get_operator(batch=[...], detail="compact") 一次核对'
    '本任务真正要用的算子；需要参数细节时只对那一个算子查 detail="full"；写多个对象的'
    "操作时优先用控制元组与原生批量算子。2) 新建程序优先用 "
    'edit_hdevelop_code(mode="create") 创建新文件：.hdev 用 code 且入口固定 main；'
    ".hdvp 用 code、与文件主名一致的 procedure 和可选 parameters；.hdpl 仅用非空 procedures 列表，"
    "每项含唯一合法 name、非空 code，可选 parameters、visibility=public|private、documentation（字符串或 fields/parameters 结构）。"
    ".hdpl 不允许 main，文件名不绑定过程名，并生成空 <library /> 标记；顶层须省略 code/procedure/parameters。"
    "先 dry_run=true 检查 preview、predicted_sha256 和 validation，再 dry_run=false 创建；"
    '已有目标返回 target_exists。已有文件先 read_hdevelop_code，再用 mode="edit"、'
    "expected_sha256、edits 精准编辑；创建字段与编辑字段按模式分别提供。"
    "用 validate_hdevelop 做非执行加载，run_hdevelop 单独显式运行。"
    '详情见 halcon_usage_guide(topic="generating")；`halcon-mcp hdev new` 作为备选。'
    "3) 先做数值试探：用 outputs 指定变量名，读取返回 variables "
    "中的 count/area 等数据判断方向，纯数值问题不必开预览。4) 首次拿到有效的 Image/Region/XLD 后，如果任务需要判断"
    "实际形状或视觉效果，默认在同一次 run_hdevelop 里给 "
    "observe={image:'Image', regions:'SelectedRegions', metrics:['count','area','center'], "
    "preview:true}，一次执行即拿到统计与诊断叠加图。5) 只在需要细看某个 ROI 时才用 "
    "open_view/update_view/capture_view，避免为同一结果重复执行脚本。\n"
    "**observe 是可选项**：纯数值与参数探索用 outputs 指定变量名、从返回的 variables 读数即可；"
    "需要视觉确认时用它替代"
    "「执行后再单独截图」的多轮往返，同一结果不重复执行第二次。\n"
    "**精度分层**：执行成功（exit_status=0）只说明脚本跑完，观察成功只说明统计与预览可用，"
    "两者都不构成算法正确。精度结论必须由独立 Golden 经 sweep_parameters/compare_runs "
    "做空间一一对应（IoU + 中心距离）后给出；没有 Golden 时如实报告 UNVERIFIED。\n"
    "**失败收敛**：保留回执里的真实错误位置与 failure.kind；同一个失败假设连续两轮同因"
    "失败时停止重试，换新证据再归因。\n"
    "使用顺序（旧接口保持兼容）：validate_hdevelop 先确认脚本能被 HALCON 加载 → "
    "run_hdevelop 真实执行 → get_run_variables 按需取变量（不重新执行）→ "
    "inspect_runtime 看对象属性 → open_view/update_view/capture_view 在原始坐标上聚焦、"
    "放大、取原尺寸 ROI → sweep_parameters/compare_runs 做真实指标驱动的参数迭代与轮廓比较。\n"
    "运行成功不等于算法正确：结果里只报告 HALCON 真实返回的数值、对象个数和错误原因，"
    "不做图像推理，也不声称检测结果正确。\n"
    "**数量不等于正确性**：sweep_parameters/compare_runs 用独立 Golden 做空间一一对应"
    "（IoU + 中心距离），把合并/拆分/位移/假阳性/漏检分别归因；"
    "一个误拆分加一个漏检同样可能得到 16 个对象。没有 Golden 时只返回探索结果，"
    "不声称某个参数最优。\n"
    "**审核状态严格校验**：Golden 的 verified 只接受布尔值；标了 true 但缺审核证据"
    "（reviewer / reviewed_at / method / annotation_sha256）时结论为 UNVERIFIED，"
    "机制测试用途只验证判定逻辑，不构成人工精度验收。\n"
    "Runtime 文件访问继承当前 Windows 用户权限；执行有超时上限，超时/取消会强制结束 Worker 进程树。"
    "MCP 客户端取消（notifications/cancelled）会停止当前执行、结束整棵 Worker 进程树"
    "并保留已完成结果；客户端断连会停止本连接发起的实验并留证（只清理本连接）。"
    "get_experiment_status 可查本连接实验的归属、Worker PID、终态与中断原因。"
    f"时延上限：取消检测 {CANCEL_DETECTION_MAX_MS} ms，断连检测"
    f" {DISCONNECT_DETECTION_MAX_SECONDS:.0f} s，清理 {CLEANUP_MAX_SECONDS:.0f} s。"
)

_EXPERIMENT_TOOLS = (
    "sweep_parameters",
    "compare_runs",
    "build_golden",
    "release_runtime_objects",
)
_RUN_TOOLS = (
    "validate_hdevelop",
    "run_hdevelop",
    "inspect_runtime",
    "open_view",
    "update_view",
    "capture_view",
)
# 会在 Worker 里执行、因而必须响应取消的工具。
_WATCH_TOOLS = (
    "convert_hdevelop_source",
    "validate_hdevelop",
    "run_hdevelop",
    "inspect_runtime",
    "release_runtime_objects",
    "sweep_parameters",
    "compare_runs",
    "build_golden",
)
_WATCH_PARAM = "halcon_cancel_channel"


def _log(message: str) -> None:
    print(f"[halcon-runtime] {message}", file=sys.stderr, flush=True)


def build_context(
    config: RuntimeWorkerConfig | None = None,
    *,
    allow_roots: tuple[Path, ...] = (),
) -> runtime_tools.RuntimeToolContext:
    """构造 Runtime 上下文；执行条件不满足时降级为结构化拒绝（服务仍可启动）。"""
    cfg = config or RuntimeWorkerConfig()
    if allow_roots:
        cfg = dataclasses.replace(cfg, allowed_roots=allow_roots)
    runs_dir = cfg.resolved_runs_dir()
    runs_dir.mkdir(parents=True, exist_ok=True)
    controller: RuntimeController | None = None
    reason: str | None = None
    if not cfg.enabled:
        reason = (
            "Runtime 执行被配置关闭（config.toml 的 [runtime] enabled=false）。"
            "移除该设置或用 --allow-root 显式启用后再试。"
        )
    else:
        try:
            from halcon_mcp.runtime.controller import find_worker_python

            find_worker_python(cfg.python, home=cfg.home, halcon_bin=cfg.halcon_bin)
        except Exception as exc:  # RuntimeUnavailable 及任何探测失败都降级
            reason = f"{exc}"
        else:
            controller = RuntimeController(cfg)
    return runtime_tools.RuntimeToolContext(
        controller=controller, runs_dir=runs_dir, disabled_reason=reason,
        allowed_roots=cfg.allowed_roots, home=cfg.home,
    )


def create_server(
    ctx: runtime_tools.RuntimeToolContext | None = None,
    *,
    connection_id: str | None = None,
    registry: ExperimentRegistry | None = None,
    service_kennung: str | None = None,
) -> MCPServer:
    context = ctx or build_context()
    server = MCPServer(
        name=SERVER_NAME,
        version=__version__,
        instructions=INSTRUCTIONS,
    )
    ownership = _Ownership(
        connection_id=connection_id or new_connection_id(),
        registry=registry or ExperimentRegistry(),
        service_kennung=service_kennung or new_service_kennung(),
        controller=context.controller,
    )
    # 入口（``serve``）需要拿到连接级归属来启动断连监听；挂在 server 上而不是
    # 让入口自己重建一份，保证「工具调用记账的」与「断连清理的」是同一个对象。
    # 挂在 MCPServer 上的私有协作对象。用 Any 视图赋值，避免静态检查把动态属性
    # 当成「不存在」（第三方类的属性扩展，不属于本模块可静态描述的契约）。
    _dynamic(server, "_halcon_ownership", ownership)
    _install_eof_watcher(server, ownership)
    watch = PeerCancellationWatch()
    tool = server.tool

    def tool_with_watch(**kwargs: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """只给会执行/取消的工具挂「取消事件绑定」解析器；其余工具原样注册。"""
        base = tool(**kwargs)

        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            base(_inject_watch(fn, watch) if fn.__name__ in _WATCH_TOOLS else fn)
            return fn

        return decorator

    @tool(
        description=(
            "读取已保存 .hdev/.hdvp/.hdpl 的纯 HDevelop 代码、Procedure 清单、Public/Private、文档和四类有序接口。"
            "按 Procedure 内 1 起 body_line 定位，保留注释、空行与缩进；无需启动 Worker。"
            "默认（detail=compact 且省略 format）返回紧凑行文本 code（每行 <body_line>:<l|c>|<text>，"
            "l 为语句、c 为注释，首个 | 后原样保留缩进）并精简 procedures[] 空字段；"
            '显式传 format="json" 或 detail="full" 可恢复既有 lines[] JSON 行对象与完整元数据'
            '（detail="full" 搭配 format="text" 返回紧凑行文本加完整元数据）。'
            "省略 limit 时自适应整段读取（text 最多 1000 行 / json 最多 500 行，且受 128 KiB 字节预算约束），"
            "约 500 行级 Procedure 可一次读完；显式传 start_line/limit（1..1000）按页读取。"
            "直接使用当前 Windows 用户可读取的源码文件；后续分页须传 expected_sha256，文件变化返回 file_changed。"
            "search 为大小写敏感字面搜索；受保护源码返回 password_required、原件 SHA 与保护范围，请直接询问用户密码。"
            "密码可能被对话、终端记录和进程列表看到；授权后用 convert_hdevelop_source 生成临时副本。"
            "未知语义标记 incomplete_semantic_view。跨文件错误按 failure.errors[] 的来源 SHA 和 Procedure 定位；"
            "修改后重新读取，验证并显式运行最终版本。可选 detail=compact（默认）/full 与 format=text/json。"
        )
    )
    def read_hdevelop_code(
        path: str,
        procedure: str | None = None,
        start_line: int = 1,
        limit: int | None = None,
        search: str | None = None,
        expected_sha256: str | None = None,
        detail: str = DEFAULT_RESPONSE_DETAIL,
        format: str | None = None,
    ) -> str:
        return runtime_tools.dumps_tool(runtime_tools.read_hdevelop_code(
            context, path, procedure=procedure, start_line=start_line, limit=limit,
            search=search, expected_sha256=expected_sha256, detail=detail, format=format,
        ))

    @tool(
        description=(
            'mode="create" 按后缀创建原生 HDevelop 文件并拒绝覆盖：.hdev 仅接收 code、入口固定 main；'
            ".hdvp 接收 code、procedure（须与文件主名一致）及可选 parameters；.hdpl 仅接收非空 procedures 列表，"
            "每项须含唯一合法 name 与非空 code，可选 parameters、visibility=public|private、documentation（字符串或 fields/parameters 结构）。"
            ".hdpl Procedure 名不能为 main，文件名不绑定过程名；生成包含空 <library /> 标记的原生库。"
            "create 的 .hdpl 须省略顶层 code/procedure/parameters；procedures 不适用于 .hdev/.hdvp；未知字段及超过 4 MiB 的源码拒绝。"
            'mode="edit"（默认）按 Procedure 与 body_line 对已保存 .hdev/.hdvp/.hdpl 执行 insert/replace/delete 多编辑。'
            "edits[] 还支持 operation=create_procedure|update_procedure|delete_procedure；以 procedure 名唯一定位。"
            "create_procedure 在已有原生 .hdpl 中新增，须提供 code；update_procedure 可传 code（完整替换正文）、"
            "parameters（完整接口）、visibility=public|private、documentation；delete_procedure 删除指定过程。"
            "documentation 使用 fields:[{field,language,text}] 及 parameters:[{name,fields}]，只替换明确指定区段。"
            "parameters 每项含 name、base_type=ctrl|iconic、direction=in|out、dimension=0。"
            "create 请省略 expected_sha256/edits；edit 请省略 code/procedure/parameters；halcon_version 可指定源码 XML 版本，"
            "默认从 Runtime bootstrap 回执、HALCON 配置或知识索引动态读取，且必须与 Runtime 版本一致。"
            "edit 必须提供 read_hdevelop_code 返回的 expected_sha256；多编辑位置均针对同一原始快照。"
            "先 dry_run=true 检查 create 的 preview/预测 SHA 或 edit 的 HDevelop 风格 diff，"
            "核对所有增删行后用相同入参改为 dry_run=false 提交，create 独占写入，edit 按原 SHA 原子替换。"
            "用 new_file_sha256 作为 expected_sha256 调 read_hdevelop_code，按新行号核对类型、文本、缩进、空行和相邻行。"
            "回读有偏差时停止。对同一 SHA 做 validate_hdevelop(validation_level=body)，再显式 run_hdevelop 核对输出。"
            "文件操作继承运行进程的 Windows 用户权限；expected_text、重叠/歧义目标或语义不完整源码会拒绝且保持原文件。"
            "expected_text_mismatch 的 error 含 procedure、start_line/end_line、expected_text、actual_text、"
            "前后各三行 context（body_line/kind/text）与 closest_match（unique 时给行区间、text、similarity；"
            "ambiguous/unavailable 附原因）；覆盖单行、多行及 Procedure 正文，Procedure 级 context=[] 去重。"
            'insert/replace 混排用 kind="auto"。与 create 一样，空白行和忽略前导空白后以 * 开头的行是注释，'
            "其余为语句，保留原文。insert/replace 须提供 new_text 或非空数组 new_lines。"
            "new_text 末尾单个换行不增加空行，new_lines 每项一行，空字符串表示空行，禁止内嵌换行。"
            "省略 kind 时 insert 默认 auto，replace 继承同类选区的类型并拒绝混选。选区类型冲突时 invalid_edit "
            "的 error.lines 逐行给出 body_line/kind/text，可按类型分段 replace。显式 statement/comment 严格校验新文本。"
            "auto 允许转换类型。相同文本对应两种节点时 diff 用 [comment] 或 [statement] 标明类型。"
            "用 statement 或 auto 将混合选区替换为纯语句会删除原注释和空行。"
            "上述诊断在 dry_run/提交和 compact/full 中一致，SHA 校验及 file_changed 拒绝顺序保持原样。"
            "此工具只做结构校验和可选非执行加载验证，绝不隐式运行编辑后的用户代码。"
            "detail=compact（默认）提交成功时以 diff_summary（文件/hunk/增删行数）替代全文 diff，"
            "create 提交同样省略 preview 正文；保留哈希、validation 与 edits_applied。"
            "dry_run=true 保留现有预览；detail=full 逐字段恢复既有完整回执。"
        )
    )
    def edit_hdevelop_code(
        path: str,
        expected_sha256: str | None = None,
        edits: list[dict[str, Any]] | None = None,
        dry_run: bool = False,
        mode: str = "edit",
        code: str | None = None,
        procedure: str | None = None,
        parameters: list[dict[str, Any]] | None = None,
        detail: str = DEFAULT_RESPONSE_DETAIL,
        procedures: list[dict[str, Any]] | None = None,
        halcon_version: str | None = None,
    ) -> str:
        return runtime_tools.dumps_tool(runtime_tools.edit_hdevelop_code(
            context, path, expected_sha256, edits, dry_run=dry_run,
            mode=mode, code=code, procedure=procedure, parameters=parameters,
            detail=detail, procedures=procedures, halcon_version=halcon_version,
        ))

    @tool_with_watch(
        description=(
            "使用本次用户授权密码调用与 Runtime 版本匹配的官方 hdevelop.exe 转换受保护源码。"
            "action=unprotect 在授权 work_dir 建独立明文 candidate_path，原件保持；"
            "仅支持 #58 实测的整 .hdev、单 .hdvp、全保护同密码 .hdpl，部分/混合/多密码拒绝。"
            "携带原件 expected_sha256 与明确 protection_scope（全部原受保护 Procedure 名），"
            "再使用既有 read/edit/validate 编辑临时副本。"
            "action=reprotect 须带 candidate_path/candidate_sha256、授权 procedures 及显式执行验证"
            " verification_code/verification_check；.hdev 直接执行 main，verification_check 是 main 输出。"
            "全库统一密码保护的 .hdpl 还可通过 added_procedures、renamed_procedures({旧名: 新名})、"
            "interface_procedures 显式授权 Procedure 新增、改名和接口调整。"
            "工具验证目标正文、严格保留未授权函数与元数据，经原密码重开和独立实际调用后才原子提交。"
            "复保会执行调用方提供的验证代码；请审查并明确授权。失败/完成清理明文，"
            "action=discard 无需密码，显式回收 candidate_path；放弃编辑及关闭会话前调用。"
            "unlock 对应 action=unprotect。关闭时释放 Runtime 对象再关闭 stdio 连接回收 Worker。"
            "工具无 GUI 常驻和凭据会话。"
            "密码可能被对话、终端轨迹和本机进程列表看到，回执省略密码，产品不另存密码。"
        )
    )
    def convert_hdevelop_source(
        path: str, action: str, expected_sha256: str, work_dir: str,
        protection_scope: list[str], password: str | None = None,
        candidate_path: str | None = None, candidate_sha256: str | None = None,
        procedures: list[str] | None = None, verification_code: str | None = None,
        verification_check: str | None = None, timeout_seconds: float = 60,
        added_procedures: list[str] | None = None,
        renamed_procedures: dict[str, str] | None = None,
        interface_procedures: list[str] | None = None,
        ctx: Context | None = NO_CONTEXT,
    ) -> str:
        return runtime_tools.dumps_tool(ownership.execute(
            ctx, tool="convert_hdevelop_source", label=path,
            call=lambda signal: runtime_tools.convert_hdevelop_source(
                context, path, action, expected_sha256, work_dir, protection_scope, password,
                candidate_path=candidate_path, candidate_sha256=candidate_sha256,
                procedures=procedures, verification_code=verification_code,
                verification_check=verification_check, timeout_seconds=timeout_seconds,
                added_procedures=added_procedures, renamed_procedures=renamed_procedures,
                interface_procedures=interface_procedures,
                cancel_event=signal,
            ),
        ))

    @tool_with_watch(
        description=(
            "按确切 .hdev/.hdvp/.hdpl 文件与 procedure 验证，默认 body，**不执行任何语句**。"
            "validation_level=structure/load/body；库的 load 只加载 import 声明，body 用含调用语句的 driver 触发正文解析。"
            "expected_sha256 可锁定版本；返回目标/依赖候选 SHA、相对布局快照、独占 Worker 与 HALCON 环境及分层覆盖。"
            "结构、声明加载、正文解析、执行和算法精度分别披露；显式运行仍用 run_hdevelop。"
            "可选 detail=compact（默认，将 environment 内置 procedure 清单替换为计数并精简 worker 明细）/"
            "full（逐字段返回完整环境清单与全部明细；落盘 run.json 始终完整）。"
        )
    )
    def validate_hdevelop(
        path: str,
        procedure: str | None = None,
        timeout_seconds: float | None = None,
        ctx: Context | None = NO_CONTEXT,
        validation_level: str = "body",
        expected_sha256: str | None = None,
        detail: str = DEFAULT_RESPONSE_DETAIL,
    ) -> str:
        return runtime_tools.dumps_tool(
            ownership.execute(
                ctx,
                tool="validate_hdevelop",
                label=path,
                call=lambda signal: runtime_tools.validate_hdevelop(
                    context,
                    path,
                    procedure=procedure,
                    timeout_seconds=timeout_seconds,
                    cancel_event=signal,
                    validation_level=validation_level,
                    expected_sha256=expected_sha256,
                    detail=detail,
                ),
            )
        )

    @tool_with_watch(
        description=(
            "真实执行 HDevelop 脚本，返回 run_id、exit_status、HALCON 版本、"
            "输入/脚本 SHA-256、错误位置、耗时和指定变量的数值摘要。"
            "parameters 是 Procedure 的输入控制参数（优先方式）；"
            "iconic_inputs 是 Procedure 的输入图标参数（名称 → 本机图像文件路径，"
            "如 {Image: 'D:/data/a.png'}），用于带 Image 输入的 .hdvp / procedure。"
            "extra_inputs（可选 list[str]）声明单个文件；extra_input_dirs（可选 list[str]）声明目录，"
            "默认非递归并按文件名排序展开，数量上限 200、总大小上限 256 MiB。"
            '目录文件在 inputs[]/run.json 记录 source="declared"、relative_path、'
            "declared_via、sha256 与 sha256_before；超限置 inputs_truncated。"
            '静态 list_files/list_image_files 目录发现标记 source="static"、'
            'discovery="list_files"（best_effort）。'
            "声明提供文件身份，实际加载证据仍由 iconic_input 表示；动态未声明路径返回 "
            "inputs_untracked=true 与 input_warnings，不改变执行状态。"
            "extra_input_dirs 非目录在启动 Worker 前以 phase=resolve、code=input_not_dir 拒绝。"
            "worker.stderr_tail 仅包含本次调用未归类的 stderr，stderr_log 保留完整日志路径；"
            "成功调用中 HObjectBase.__del__ 清理期 #4051 进入 worker.cleanup_warnings，"
            "其他 stderr 异常或失败状态仍保留 failure。"
            "没有输入参数的 main 程序要用 constants——它只在隔离目录的临时 XML "
            "副本中改写指定常量，用户原始 .hdev 字节不变。"
            "outputs 默认空集合，默认不作即时采样；显式 outputs 采样进入回执。"
            'capture_policy="lightweight"（默认）成功后将其余轻量控制值写 run.json；截断 outputs 会在预算内托管完整元组，'
            '"none" 关闭；用 get_run_variables 事后读取值或 skipped 与原因。'
            "预算：字符串 4 KiB、元组 64 项、单变量 16 KiB、每次 256 变量/4096 项/1 MiB。"
            + LIGHTWEIGHT_CAPTURE_TIME_DESCRIPTION
            + "compact/full 均不内联轻量值；失败路径沿用显式 outputs 行为。"
            "capture_iconic / capture_control 指定执行成功后要留给 inspect_runtime "
            "的对象/变量名（不指定就不保留引用）。"
            "**observe（可选，M13）**：一次执行后直接拿到指定 Image/Region/XLD 的统计，"
            "并可返回诊断叠加图（同一 MCP 响应里是 JSON + 图片）。"
            "**何时用**：先做数值试探（用 outputs 指定变量名，读取返回 variables 中的 "
            "count/area 等数据）；首次得到有效的 "
            "Image/Region/XLD 后，若任务需要判断实际形状或视觉效果，默认在同一次执行里用 "
            "observe={image: 'Image', regions: 'SelectedRegions', "
            "metrics: ['count','area','center'], preview: true}，一次执行即拿到统计与叠加图。"
            "observe 为可选对象；可选键 aggregation='mosaic'、max_items（默认 6，1..9）、"
            "max_pixels（默认 1048576，4096..1048576）、max_dimension（默认 1024，64..1024）、layout='grid'。"
            "拼图 PNG 使用无损编码，并经 HALCON 全图像素读回校验；缩放与显示映射不代表源像素无损。"
            "多图/多轮探针先在脚本里用 concat_obj 聚合，再显式设置 aggregation='mosaic'；"
            "普通循环覆盖变量只看到最后一轮，不会自动捕获历史。细节用 inspect_runtime 与 "
            "open_view/update_view/capture_view 查看，避免 write_image 后反复读图。"
            "纯数值探索不必开启 preview；不要为同一结果重复执行脚本。"
            "observe 声明的变量会在执行前并入捕获计划，脚本仍只执行一次；"
            "执行成功与观察成功都不等于算法正确：预览是诊断图，不构成 PASS，"
            "精度仍需独立 Golden 经 sweep_parameters/compare_runs 判定。"
            "variables 默认只返回摘要，按需用 limit/offset/mode=items 展开。"
            "outputs 截断时变量项提供 resume.next_request；按原请求调用 get_run_variables 续读，"
            "Worker 在预算内托管完整小元组并从落盘记录优先读取，过期时返回 run_expired；不要为分页重跑脚本。"
            "Runtime 无 GUI：dev_display/dev_disp_text 仅记录不渲染并触发 warnings[]"
            '（code="display_not_rendered"），无头窗口下 dump_window_image 会得到空窗口；'
            "预览/写图请改用 observe、open_view+capture_view 或显式 write_image。"
            "超时会强制结束 Worker 进程树并在下次运行时自动重启。"
            "可选 detail=compact（默认，dev_calls 聚合为频次字典，省略 request/sample/available_control_vars "
            "与重复说明，保留 warnings/failure/variables/SHA/路径）/"
            "full（逐字段返回平铺 dev_calls 与全部明细；落盘 run.json 始终完整）。"
        )
    )
    def run_hdevelop(
        path: str,
        procedure: str | None = None,
        parameters: dict[str, int | float | str | bool] | None = None,
        iconic_inputs: dict[str, str] | None = None,
        constants: dict[str, int | float | str | bool] | None = None,
        outputs: list[str] | None = None,
        capture_iconic: list[str] | None = None,
        capture_control: list[str] | None = None,
        capture_policy: str = DEFAULT_CAPTURE_POLICY,
        observe: dict[str, Any] | None = None,
        limit: int = 16,
        offset: int = 0,
        mode: str = "summary",
        timeout_seconds: float | None = None,
        detail: str = DEFAULT_RESPONSE_DETAIL,
        extra_inputs: list[str] | None = None,
        extra_input_dirs: list[str] | None = None,
        ctx: Context | None = NO_CONTEXT,
    ) -> str:
        # 注解必须保持 ``-> str``：旧接口的 outputSchema 是
        # ``{"result": {"title": "Result", "type": "string"}}``。改成 ``Any`` 会让
        # SDK 丢掉 ``result`` 的类型，schema 退化为 ``{"result": {"title": "Result"}}``
        # ——这是旧客户端可观测的契约变化（实测 mcp 2.3.0）。
        # ``-> str`` 依然能返回 ``CallToolResult``：SDK 对 ``CallToolResult`` 走短路
        # 分支，只校验 ``structured_content``，图片只走内容块。``cast`` 仅是类型说明，
        # 运行期没有额外开销。
        payload = ownership.execute(
            ctx,
            tool="run_hdevelop",
            label=path,
            call=lambda signal: runtime_tools.run_hdevelop(
                context,
                path,
                procedure=procedure,
                parameters=parameters,
                iconic_inputs=iconic_inputs,
                constants=constants,
                outputs=outputs,
                limit=limit,
                offset=offset,
                mode=mode,
                timeout_seconds=timeout_seconds,
                extra_inputs=extra_inputs,
                extra_input_dirs=extra_input_dirs,
                capture_iconic=capture_iconic,
                capture_control=capture_control,
                capture_policy=capture_policy,
                observe=observe,
                cancel_event=signal,
                detail=detail,
            ),
        )
        if observe is None:
            # 旧接口返回形态逐字不变：仍是一段 JSON 文本。
            return runtime_tools.dumps_tool(payload)
        # 有预览时实际返回 CallToolResult（图片只走内容块）；注解仍是 ``-> str``
        # 是为了保住 outputSchema，SDK 对 CallToolResult 走短路分支，不校验该注解。
        return cast(str, _observe_content(payload))

    @tool_with_watch(
        description=(
            "读取某次 run_hdevelop 已采集的变量（**不重新执行** HALCON）。"
            "names 为空时返回该 run 的全部已采集变量；limit/offset/mode=items 可翻页。"
            "读取 outputs 采样和 capture_policy=lightweight 保存的值；超预算名字返回 skipped 与原因，"
            "其余未捕获名字返回 missing；names 省略时同时列出全部 skipped。"
            "先读运行记录；超出记录范围时读取同一 live Worker 托管的完整 outputs 元组（source=runtime_capture）。"
            "Worker 重启、引用释放、记录过期或捕获超限时返回 run_expired/capture_skipped；续读绝不自动重跑脚本。"
        )
    )
    def get_run_variables(
        run_id: str,
        names: list[str] | None = None,
        limit: int = 16,
        offset: int = 0,
        mode: str = "items",
    ) -> str:
        return runtime_tools.dumps_tool(
            runtime_tools.get_run_variables(
                context,
                run_id,
                names=names,
                limit=limit,
                offset=offset,
                mode=mode,
            )
        )

    @tool_with_watch(
        description=(
            "M10 统一对象检查：按 run_id + object_ref 返回 HTuple / Image / Region / XLD "
            "的合法属性。不适用指标不会编造结果，而是返回 allowed_metrics。"
            "object_type 省略时按实际对象自动判定；detail=summary 只给摘要，"
            "detail=items 才分页展开（limit/offset）；Image 可用 pixels=[[row,column],...] "
            "按原始坐标逐点取像素值。"
            "M10.1 灰度/颜色统计：同时给 region_ref 与 image_ref（还需 metrics），"
            "按对象索引分页返回 mean/stddev/variance/min/max/range/valid_pixel_count"
            "（可选 percentiles/histogram/entropy）。多通道图像必须指定 channel 或 'all'；"
            "domain_policy=intersection 显式统计 Region∩Image Domain。"
            "引用只在创建它的 Worker 进程内有效，重启/释放后返回 object_expired。"
        )
    )
    def inspect_runtime(
        run_id: str,
        object_ref: str | None = None,
        object_type: str | None = None,
        metrics: list[str] | None = None,
        region_ref: str | None = None,
        image_ref: str | None = None,
        channel: int | str | None = None,
        object_indices: list[int] | None = None,
        domain_policy: str = "intersection",
        detail: str = "summary",
        limit: int = 16,
        offset: int = 0,
        point_offset: int = 0,
        pixels: list[list[int]] | None = None,
        percentiles: list[float] | None = None,
        max_bytes: int = 131072,
        time_budget_ms: float = 5000.0,
        timeout_seconds: float | None = None,
        ctx: Context | None = NO_CONTEXT,
    ) -> str:
        return runtime_tools.dumps_tool(
            ownership.execute(
                ctx,
                tool="inspect_runtime",
                label=run_id,
                call=lambda signal: runtime_tools.inspect_runtime(
                context,
                run_id,
                object_ref=object_ref,
                object_type=object_type,
                metrics=metrics,
                region_ref=region_ref,
                image_ref=image_ref,
                channel=channel,
                object_indices=object_indices,
                domain_policy=domain_policy,
                detail=detail,
                limit=limit,
                offset=offset,
                point_offset=point_offset,
                pixels=pixels,
                percentiles=percentiles,
                max_bytes=max_bytes,
                time_budget_ms=time_budget_ms,
                timeout_seconds=timeout_seconds,
                ),
            )
        )

    @tool_with_watch(
        description=(
            "释放某个 run 在 Worker 里保存的对象引用（run_id 省略时释放全部）。"
            "释放后该 run 的 inspect_runtime 返回 object_expired(released)。"
            "用于长会话中主动控制 Worker 内存，不影响已落盘的运行记录。"
        )
    )
    def release_runtime_objects(
        run_id: str | None = None, ctx: Context | None = NO_CONTEXT
    ) -> str:
        return runtime_tools.dumps_tool(
            ownership.execute(
                ctx,
                tool="release_runtime_objects",
                label=run_id or "all",
                call=lambda signal: runtime_tools.release_runtime_objects(
                    context, run_id, cancel_event=signal
                ),
            )
        )

    # -- M11 Agent Viewport -------------------------------------------------

    @tool_with_watch(
        description=(
            "M11 打开一个持久视图（view_id），绑定图像文件（image_path）或已捕获的 "
            "Image 对象（image_ref，需 run_hdevelop 的 capture_iconic）。"
            "返回原图 width/height/dtype/channels、当前 center/zoom、visible_roi 与 "
            "viewport 尺寸。视图状态保存在 Worker 进程内，可多轮 update_view；"
            "打开视图不改动原图文件与原始对象。"
            "layers 控制显示层（image/regions/xld/indices/alpha），默认只显示原图。"
        )
    )
    def open_view(
        image_path: str | None = None,
        image_ref: str | None = None,
        run_id: str | None = None,
        viewport_width: int = 800,
        viewport_height: int = 600,
        zoom: float = 1.0,
        center_row: float | None = None,
        center_column: float | None = None,
        layers: dict[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> str:
        return runtime_tools.dumps_tool(
            runtime_tools.open_view(
                context,
                image_path=image_path,
                image_ref=image_ref,
                run_id=run_id,
                viewport_width=viewport_width,
                viewport_height=viewport_height,
                zoom=zoom,
                center_row=center_row,
                center_column=center_column,
                layers=layers,
                timeout_seconds=timeout_seconds,
            )
        )

    @tool_with_watch(
        description=(
            "M11 调整已有视图：center(row,column)、pan(row,column，单位=显示像素)、"
            "zoom（绝对倍率）或 zoom_factor（相对倍率）、"
            "focus_object_ref（+focus_index/focus_padding，把某个 Region/XLD 铺满视野）、"
            "viewport 尺寸与 layers。返回更新后的 center/zoom/visible_roi/native_roi "
            "与双向坐标映射。只改视图状态，不产生 PNG、不改原始数据。"
        )
    )
    def update_view(
        view_id: str,
        center_row: float | None = None,
        center_column: float | None = None,
        pan_row: float | None = None,
        pan_column: float | None = None,
        zoom: float | None = None,
        zoom_factor: float | None = None,
        focus_object_ref: str | None = None,
        focus_index: int | None = None,
        focus_padding: float = 0.1,
        focus_run_id: str | None = None,
        viewport_width: int | None = None,
        viewport_height: int | None = None,
        layers: dict[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> str:
        return runtime_tools.dumps_tool(
            runtime_tools.update_view(
                context,
                view_id,
                center_row=center_row,
                center_column=center_column,
                pan_row=pan_row,
                pan_column=pan_column,
                zoom=zoom,
                zoom_factor=zoom_factor,
                focus_object_ref=focus_object_ref,
                focus_index=focus_index,
                focus_padding=focus_padding,
                focus_run_id=focus_run_id,
                viewport_width=viewport_width,
                viewport_height=viewport_height,
                layers=layers,
                timeout_seconds=timeout_seconds,
            )
        )

    @tool_with_watch(
        description=(
            "M11 输出当前视图的图像：mode=display 给当前 zoom/pan 的呈现图，"
            "mode=native_roi 给原采样网格的无损裁剪（可给 roi=[row1,column1,row2,column2] "
            "按原图坐标直接取块），mode=both 两者都给。返回 JSON 元数据 + PNG 图像内容。"
            "display 的 fidelity 明确说明是否重采样：exact_native_1to1 才与原图逐像素一致；"
            "缩小与非整数放大都是 nearest 重采样。native_roi 与原图坐标一一对应。"
            "非 PNG 原生类型（real/int4 等）返回带 display_mapping 的显示图，"
            "原始像素请用 inspect_runtime 读取。detail=compact（默认）省略顶层 source、"
            "display.row_column_transform、native_roi 重复坐标和重复图层配置；"
            "源信息统一位于 view.source，坐标映射统一位于 geometry，保留路径、SHA、fidelity 与源对象未变证据。"
            "detail=full 逐字段保留既有完整回执，像素、图层与落盘 PNG 保持完整。"
        )
    )
    def capture_view(
        view_id: str,
        mode: str = "display",
        roi: list[int] | None = None,
        include_layers: bool = True,
        layers: dict[str, Any] | None = None,
        max_pixels: int = 16000000,
        timeout_seconds: float | None = None,
        detail: str = DEFAULT_RESPONSE_DETAIL,
    ) -> Any:
        payload = runtime_tools.capture_view(
            context,
            view_id,
            mode=mode,
            roi=roi,
            include_layers=include_layers,
            layers=layers,
            max_pixels=max_pixels,
            timeout_seconds=timeout_seconds,
            detail=detail,
        )
        return _capture_content(payload)

    # -- M12 Experiment Engine ---------------------------------------------

    @tool_with_watch(
        description=(
            "M12 受限网格搜索：对候选参数组合逐个真实执行 HDevelop 脚本，"
            "记录每次运行的版本/输入图 SHA-256/参数/数量/面积/中心/状态，"
            "并与独立 Golden 做**空间一一对应**判定（IoU + 中心距离），"
            "把合并/拆分/位移/假阳性/漏检分别归因。"
            "grid 形如 {DynOffset: {start:3, stop:7, step:1, integer:true}} "
            "或 {参数: {values:[...]}}；base_constants 是每个候选都套用的公共常量。"
            "**数量相同不判通过**：一个误拆分加一个漏检同样得到 16。"
            "没有 golden/golden_path 时只返回探索结果，不声称最优。"
            "每次运行都落盘 run.json，网格表写 sweep.csv/sweep.json 与叠加图。"
            "预算由 max_runs / max_seconds 限制，超出的候选明确标 not_run。"
            "image_path 显式声明哪张输入图是 Golden 的来源原图（Ticket #3）："
            "多图未声明则身份 unverified（reason_kind=ambiguous_inputs）；两侧指纹"
            "不同返回 identity.status=conflict + image_identity_conflict 结构化错误；"
            "Golden 声明 source_image_path 时还会校验磁盘内容未被替换。"
            "output_mapping（Ticket #5）显式声明评价所需的四个角色对应程序里的变量名："
            "{count, areas, rows, columns}，例如 {count:'BlobCount', areas:'BlobArea', "
            "rows:'BlobRow', columns:'BlobColumn'}；省略时沿用硬币案例配置 "
            "CoinCount/Area/Row/Column。回执与落盘证据都会披露本次实际映射；缺变量、"
            "非法映射、类型不符、维度不一致与空结果分别给出结构化诊断。"
            "sample_limit 可调逐对象采样上限（默认 128）：裁剪写进 budget，"
            "判定降级为 unverified，不会把取回的那部分当完整结果。"
            "Procedure 输入（Ticket #6）：procedure 显式指定被调过程（.hdvp 省略时取"
            "文件 stem），parameters 是每个候选都送进 Procedure 的固定控制输入，"
            "iconic_inputs 是固定的图标输入 {名称: 本机图像路径}；每个候选把固定参数与"
            "本次 grid 值合并送出（grid 名不得与 parameters 重名），候选真正送出的值"
            "见 entries[].effective_parameters。"
            "parameters 与 grid 同名、procedure 模式再传 base_constants、或对 main "
            "程序传 parameters/iconic_inputs 都会在执行前返回结构化错误。"
            "objectives（Ticket #7）显式声明评价目标，有序数组，每项 "
            "{metric, direction: maximize|minimize, threshold: 数字或 null（必须显式给出，"
            "无阈值写 null）}，三字段均为必填，metric 与 direction 须逐字使用规范名；"
            "排序按声明顺序字典序、最后按候选序号稳定兜底，threshold 只产出约束结果"
            "不参与排序。可用 metric 见 selection.objectives.allowed_metrics（未知指标的回执"
            "同时在顶层给 allowed_metrics）；省略时沿用既有排序（objectives.mode=legacy）。"
        )
    )
    def sweep_parameters(
        script: str,
        grid: dict[str, Any],
        base_constants: dict[str, int | float | str | bool] | None = None,
        outputs: list[str] | None = None,
        output_mapping: dict[str, str] | None = None,
        object_name: str = "SelectedRegions",
        image_name: str = "Image",
        golden: dict[str, Any] | None = None,
        golden_path: str | None = None,
        max_runs: int | None = None,
        max_seconds: float | None = None,
        timeout_seconds: float | None = None,
        sample_limit: int | None = None,
        stop_on_pass: bool = True,
        iou_threshold: float = 0.5,
        center_tolerance: float = 3.0,
        name: str | None = None,
        evidence_dir: str | None = None,
        include_overlay: bool = True,
        input_paths: list[str] | None = None,
        image_path: str | None = None,
        procedure: str | None = None,
        parameters: dict[str, int | float | str | bool] | None = None,
        iconic_inputs: dict[str, str] | None = None,
        objectives: list[dict[str, Any]] | None = None,
        ctx: Context | None = NO_CONTEXT,
    ) -> str:
        return runtime_tools.dumps_tool(
            ownership.execute(
                ctx,
                tool="sweep_parameters",
                label=script,
                evidence_dir=evidence_dir,
                call=lambda signal: runtime_tools.sweep_parameters(
                    context,
                    script,
                    grid,
                    base_constants=base_constants,
                    outputs=outputs,
                    output_mapping=output_mapping,
                    object_name=object_name,
                    image_name=image_name,
                    golden=golden,
                    golden_path=golden_path,
                    max_runs=max_runs,
                    max_seconds=max_seconds,
                    timeout_seconds=timeout_seconds,
                    sample_limit=sample_limit,
                    stop_on_pass=stop_on_pass,
                    iou_threshold=iou_threshold,
                    center_tolerance=center_tolerance,
                    name=name,
                    evidence_dir=evidence_dir,
                    include_overlay=include_overlay,
                    input_paths=input_paths,
                    image_path=image_path,
                    procedure=procedure,
                    parameters=parameters,
                    iconic_inputs=iconic_inputs,
                    objectives=objectives,
                    cancel_event=signal,
                ),
            )
        )

    @tool_with_watch(
        description=(
            "M12 比较多个 run 的分割结果：数量、面积、中心差异 + 与独立 Golden 的"
            "空间一一对应（IoU/中心距离）+ **差异归因**（合并/拆分/位移/假阳性/漏检）。"
            "刻意拒绝『数量正确即通过』：数量与 Golden 相同但存在任意差异项时，"
            "verdict=geometry_failed 并列进 count_only_trap。"
            "几何优先读 run 目录里的 shapes.json（sweep_parameters 会落盘），"
            "否则在当前 Worker 会话里实时抽取；引用跨进程失效时明确说明，不假装比较过。"
            "image_path 与 sweep_parameters 同义：显式声明哪张输入图是 Golden 的"
            "来源原图；多图未声明时身份为 unverified（ambiguous_inputs），身份冲突"
            "时给出 image_identity_conflict 结构化错误。"
            "objectives（Ticket #7）与 sweep_parameters 同一契约；稳定序号按传入的 "
            "run_ids 顺序给出（selection.stable_index / best_run_id）。"
        )
    )
    def compare_runs(
        run_ids: list[str],
        golden: dict[str, Any] | None = None,
        golden_path: str | None = None,
        object_name: str = "SelectedRegions",
        image_name: str = "Image",
        iou_threshold: float = 0.5,
        center_tolerance: float = 3.0,
        evidence_dir: str | None = None,
        timeout_seconds: float | None = None,
        image_path: str | None = None,
        objectives: list[dict[str, Any]] | None = None,
    ) -> str:
        return runtime_tools.dumps_tool(
            runtime_tools.compare_runs(
                context,
                run_ids,
                golden=golden,
                golden_path=golden_path,
                object_name=object_name,
                image_name=image_name,
                iou_threshold=iou_threshold,
                center_tolerance=center_tolerance,
                evidence_dir=evidence_dir,
                timeout_seconds=timeout_seconds,
                image_path=image_path,
                objectives=objectives,
            )
        )

    @tool_with_watch(
        description=(
            "M12 用**独立于被测脚本**的管线（median 背景 + 动态阈值 + area 筛选）"
            "从图像生成候选 Golden（16 枚硬币的中心/轮廓/游程）。"
            "默认 mark_verified=false：这只是候选真值，只能作为探索依据。"
            "**不自我认证**：mark_verified=true 必须同时给出 review="
            "{reviewer, reviewed_at(带时区), method, annotation_sha256}，"
            "否则结构化拒绝 golden_review_incomplete 且不落盘。"
            "purpose 声明用途：candidate（候选）/ mechanism_test（只验证判定逻辑）"
            "/ formal_review（正式人工审核）。"
            "output_path 给出时落盘 JSON（含 source_image_path 与 "
            "source_image_sha256），供 sweep_parameters/compare_runs 的 golden_path "
            "复用；后续若原图被同名替换，加载时会以 golden_source_replaced 拒绝。"
        )
    )
    def build_golden(
        image_path: str,
        output_path: str | None = None,
        background_mask: int = 41,
        offset: float = 4.0,
        min_area: int = 1300,
        max_area: int = 2100,
        mark_verified: bool = False,
        verified_by: str | None = None,
        purpose: str = GOLDEN_PURPOSE_CANDIDATE,
        review: dict[str, Any] | None = None,
        evidence_dir: str | None = None,
    ) -> str:
        return runtime_tools.dumps_tool(
            runtime_tools.build_golden(
                context,
                image_path,
                output_path=output_path,
                background_mask=background_mask,
                offset=offset,
                min_area=min_area,
                max_area=max_area,
                mark_verified=mark_verified,
                verified_by=verified_by,
                purpose=purpose,
                review=review,
                evidence_dir=evidence_dir,
            )
        )

    # -- Ticket #8：取消、断连与归属 -----------------------------------------

    @tool_with_watch(
        description=(
            "Ticket #8：本连接（connection_id）发起的实验及其归属、执行状态、"
            "Worker PID、终态与中断原因。用于核对「取消/断连后资源是否收回、"
            "历史是否留存」。只读本地记录，不启动 Worker。"
            "status：running（执行中）/ cancelled（客户端取消）/ disconnected"
            "（连接断开）/ ok、failed 等执行终态；stop.kind 给出中断来源；"
            "cleanup 记录进程树清理是否开始与确认结束。"
        )
    )
    def get_experiment_status(include_history: bool = True) -> str:
        return runtime_tools.dumps_tool(ownership.status(include_history=include_history))

    return server


def _inject_watch(fn: Callable[..., Any], watch: PeerCancellationWatch) -> Callable[..., Any]:
    """在工具签名末尾加一个「解析器」参数：每次调用时在请求作用域绑定取消事件。

    参数用 ``Annotated[object, Resolve(resolver)]``：SDK 在调用线程上运行
    ``resolver(ctx)``，值不进协议 Schema；函数体用 ``*args, **kwargs`` 接收，
    可以忽略它。
    """
    from mcp.server.mcpserver.resolve import Resolve

    channel = WatchChannel()

    def resolver(ctx: Context) -> object:
        PeerCancellationWatch.bind(channel, remember_session(ctx))
        return channel

    hints = dict(get_type_hints(fn, include_extras=True))
    hints[_WATCH_PARAM] = Annotated[object, Resolve(resolver)]

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        kwargs.pop(_WATCH_PARAM, None)
        return fn(*args, **kwargs)

    functools.update_wrapper(wrapper, fn)
    wrapper.__signature__ = inspect.signature(fn).replace(  # type: ignore[attr-defined]
        parameters=[
            *inspect.signature(fn).parameters.values(),
            inspect.Parameter(
                _WATCH_PARAM,
                inspect.Parameter.KEYWORD_ONLY,
                annotation=Annotated[object, Resolve(resolver)],
            ),
        ]
    )
    wrapper.__annotations__ = hints
    # 工具体登记在途实验：实验进行中到达的 notifications/cancelled 直接置位
    # 它的信号；工具之外到达的按线程留存，由下一次调用认领（宿主中断空等请求
    # 时就是这种情况）。
    wrapper._halcon_watch = channel  # type: ignore[attr-defined]
    return wrapper


class _Ownership:
    """连接级归属与取消编排（Ticket #8）。

    职责边界：

    - **归属**：每个工具调用登记一条实验记录，写明属于哪个连接、何时开始；
    - **取消**：把 MCP 的 ``notifications/cancelled`` 桥接成 ``CancellationSignal``，
      让正在阻塞等待 Worker 的工具收到取消；
    - **断连**：stdio 读到 EOF（连接结束）时，停止本连接仍在运行的实验并清理
      Worker 进程树，**只**清理本连接的记录；
    - **清理证据**：``cleanup`` 块记录「开始/结束、进程树是否确认停止、PID」。

    HDevEngine 会话是进程级单例，执行必须串行，因此同一时刻至多一个实验在跑；
    取消的那一个会结束整棵 Worker 树，下一次调用自动拉起新 Worker。
    """

    def __init__(
        self,
        *,
        connection_id: str,
        registry: ExperimentRegistry,
        service_kennung: str | None,
        controller: Any,
    ) -> None:
        self.connection_id = connection_id
        self.registry = registry
        self.service_kennung = service_kennung
        self._controller = controller
        self._closed = False
        # stdio 读循环结束 = 客户端断连。入口 ``serve()`` 在 finally 里置位，
        # 监听线程据此启动清理（不用 ``loop.is_running()``：跨线程观察不可靠）。
        self._eof_event = threading.Event()
        self._lock = threading.Lock()
        self._active: ActiveExperiment | None = None
        self._peer_event: Any = None

    # -- 查询 --------------------------------------------------------------

    def status(self, *, include_history: bool) -> dict[str, Any]:
        """本连接的归属与终态；``include_history`` 时附带本地历史（只读）。

        「本连接」的判断不能放松：清理与取消只针对本连接（Issue #8 AC3）。
        但断连重连后，用户需要能读到**之前**留下的历史，因此 ``include_history``
        返回归属表里的全部记录（含其它连接），每条形如 :class:`ExperimentRecord`
        并带 ``connection_id``，调用方据此区分「我这次」与「历史」。
        """
        self.observe_worker()
        records = self.registry.all()
        own = [
            record
            for record in records
            if record.connection_id == self.connection_id
            and (include_history or record.status == "running")
        ]
        history = (
            [record.as_dict() for record in records if record.connection_id != self.connection_id]
            if include_history
            else []
        )
        return {
            "ok": True,
            "connection_id": self.connection_id,
            "service_kennung": self.service_kennung,
            "server_pid": _pid(),
            "active_experiment": None if self._active is None else self._active.experiment_id,
            "worker_pid": self._live_worker_pid(),
            "worker_epoch": self._live_worker_epoch(),
            "connection_closed": self._closed,
            # 历史是否真的落盘：写失败时回执不能暗示「已保存」。
            "history_persisted": self.registry.path is not None
            and self.registry.last_write_error is None,
            "history_write_error": self.registry.last_write_error,
            "history_path": None if self.registry.path is None else str(self.registry.path),
            "latency_bounds": {
                "cancel_detection_max_ms": CANCEL_DETECTION_MAX_MS,
                "disconnect_detection_max_seconds": DISCONNECT_DETECTION_MAX_SECONDS,
                "cleanup_max_seconds": CLEANUP_MAX_SECONDS,
            },
            "experiments": [record.as_dict() for record in own],
            # 其它连接（含断连前）留下的历史：只读，供重连后回看。
            "history": history,
        }

    def records(self) -> list[ExperimentRecord]:
        return self.registry.all()

    def _live_worker_pid(self) -> int | None:
        """当前 Worker 的 PID（只读句柄；未启动或已退出时为 ``None``）。

        取消/断连证据的核对点：调用方在取消前记下这个 PID，清理后复核它已不存在。
        """
        controller = _experiment_controller(
            self._controller, self._active.kind if self._active is not None else ""
        )
        worker = getattr(controller, "_worker", None)
        proc = getattr(worker, "proc", None)
        pid = getattr(proc, "pid", None)
        if not isinstance(pid, int) or getattr(proc, "poll", lambda: 1)() is not None:
            return None
        return pid

    def _live_worker_epoch(self) -> str | None:
        """当前 Worker 的 epoch：重启后变化，用于向调用方说明旧引用为何失效。"""
        controller = _experiment_controller(
            self._controller, self._active.kind if self._active is not None else ""
        )
        worker = getattr(controller, "_worker", None)
        epoch = getattr(worker, "epoch", None)
        return epoch if isinstance(epoch, str) else None

    @property
    def closed(self) -> bool:
        return self._closed

    # -- 实验生命周期 ------------------------------------------------------

    def execute(
        self,
        ctx: Any,
        *,
        tool: str,
        label: str = "",
        evidence_dir: str | None = None,
        call: Callable[[CancellationSignal], dict[str, Any]],
    ) -> dict[str, Any]:
        """登记一次实验、执行 ``call``、落终态，并把结果交给调用方。

        为什么不能用 ````with`` 上下文管理器：SDK 的请求级取消会把同步工具所在
        线程的等待直接取消，Python 无法从外部中断线程。取消命中时控制器会先完成
        清理并写出证据，但工具线程可能已经不再继续。因此取消路径由**服务端的
        取消监听线程**执行 ``call``：它持有同一条归属记录、同一个取消信号，
        清理结束后立即 ``settle`` 并唤醒等待方——中断原因、进程树退出证据与
        已取得的结果都不会因为线程被取消而丢失。
        """
        active = ActiveExperiment(
            connection_id=self.connection_id,
            registry=self.registry,
            kind=_kind_of(tool),
            label=label or tool,
            evidence_dir=evidence_dir,
        )
        with self._lock:
            if self._closed:
                # 连接已结束：不再受理新实验（用户重连后显式发起）。
                self.registry.finish(
                    active.experiment_id,
                    status="disconnected",
                    stop={"kind": "disconnect", "reason": "连接已结束，未开始执行"},
                )
                # 归属表里不能留下一条永远 running 的记录。
                self.registry.update(active.experiment_id, status="rejected")
                raise RuntimeError("连接已结束：请重新连接后再发起实验")
            self._active = active
        peer = peer_cancel_event(ctx)
        if peer is not None:
            active.signal.attach_peer(peer)
        channel = getattr(ctx, "_halcon_watch", None)
        runner = _CallRunner(active, self, call)
        active.signal.on_set(lambda _source: runner.cancel())
        # 从这里开始，中断会导致清理：先登记「清理已开始」，与真实清理证据合并。
        started = time.monotonic()
        settled = False
        result: dict[str, Any] | None = None
        stop_probe = threading.Event()
        # Ticket #8：实验一开始就持续登记 Worker PID —— 归属表在**运行中**可读，
        # 调用方（或断连清理）才有依据核对「哪棵进程树属于这次实验」。
        self._start_probe(active, stop_probe)
        try:
            with self._track(channel, active.signal):
                result = call(active.signal)
        except _CallInterrupted:
            # 一个 ``call`` 全程持有 ``ctx.lock``：无论取消线程是否接手，这里都是
            # 本次实验**唯一**的收尾点。取消线程只负责「在等待被中断后把真实结果
            # 取回来」，不写终态——两份写手会让终态与证据取决于线程调度。
            with self._lock:
                if self._active is active:
                    self._active = None
            if runner.replayed:
                try:
                    result = runner.wait()
                except BaseException as exc:
                    # 回放（清理路径上重跑）抛错：失败明细进归属记录，终态与结果
                    # 收尾仍走原有流程——两份证据分开保存。
                    self._record_failure(active, _failure_of(exc))
                    raise
                self._settle(active, fallback_status="ok", result=result)
            else:
                # 发起请求的那一端已经不在了（例如断连），不会再有人接这个回执。
                # 控制器这一路径上已完成清理；结果记进归属表，由取消信号决定终态。
                self.settle_active(active, None)
                result = None
            settled = True
        except BaseException as exc:
            with self._lock:
                if self._active is active:
                    self._active = None
            # 直接异常（含取消置位后 ``call`` 抛错）：只补记失败明细，终态与
            # 结果收尾保持原有流程。
            self._record_failure(active, _failure_of(exc))
            self._settle(active, fallback_status="failed")
            raise
        finally:
            stop_probe.set()
            if not settled:
                with self._lock:
                    if self._active is active:
                        self._active = None
                self._settle(active, fallback_status="ok", result=result)
            self.registry.merge_cleanup(
                active.experiment_id, elapsed_seconds=round(time.monotonic() - started, 3)
            )
        return result if result is not None else {}

    def _start_probe(self, active: ActiveExperiment, stop: threading.Event) -> None:
        """后台轮询 Worker PID；顺带观察断连（事件循环已退出且连接未清理）。"""

        def probe() -> None:
            while not stop.wait(DISCONNECT_DETECT_POLL_SECONDS):
                active.observe(self._controller)

        threading.Thread(
            target=probe, name="halcon-runtime-probe", daemon=True
        ).start()

    @staticmethod
    def _track(channel: Any, signal: CancellationSignal) -> Any:
        """工具执行期间登记在途实验；没有取消通道时是无副作用的空上下文。"""
        if channel is None:
            return contextlib.nullcontext()
        return PeerCancellationWatch.tracking(channel, signal)

    def track_replay(self, active: ActiveExperiment) -> None:
        """取消线程回放 ``call`` 时登记位置（不写终态）。"""
        self.registry.merge_cleanup(active.experiment_id, replay=True)

    def _record_failure(self, active: ActiveExperiment, failure: dict[str, Any]) -> None:
        """把失败明细单独写进归属记录，**不**决定终态。

        终态与中断来源仍由 ``_settle`` / ``settle_active`` 按原流程写；失败明细
        与 ``stop`` 是两份互不覆盖的证据。记录不存在时什么都不做。
        """
        if self.registry.get(active.experiment_id) is not None:
            self.registry.update(active.experiment_id, failure=failure)

    def _record_result_identity(
        self, active: ActiveExperiment, result: dict[str, Any] | None
    ) -> None:
        """把工具结果中的真实 Worker 身份回填到本次实验。"""
        if not isinstance(result, dict):
            return
        worker = result.get("worker")
        environment = result.get("environment")
        objects = result.get("objects")
        pid = worker.get("pid") if isinstance(worker, dict) else None
        if not isinstance(pid, int) and isinstance(environment, dict):
            pid = environment.get("worker_pid")
        epoch = worker.get("epoch") if isinstance(worker, dict) else result.get("worker_epoch")
        if not isinstance(epoch, str) and isinstance(environment, dict):
            epoch = environment.get("worker_epoch")
        if not isinstance(epoch, str) and isinstance(objects, dict):
            epoch = objects.get("epoch")
        fields: dict[str, Any] = {}
        if isinstance(pid, int) and pid > 0:
            active.worker_pid = pid
            fields["worker_pid"] = pid
        if isinstance(epoch, str) and epoch:
            fields["worker_epoch"] = epoch
        run_id = result.get("run_id")
        if isinstance(run_id, str) and run_id:
            fields["run_id"] = run_id
        if fields:
            self.registry.update(active.experiment_id, **fields)
        if isinstance(worker, dict) and worker.get("isolation") == "dedicated_process":
            self.registry.merge_cleanup(
                active.experiment_id,
                started=True,
                finished=True,
                finished_at=_now(),
                tree_stopped=(
                    None if worker.get("top_pid_alive_after") is None else worker.get("recycled")
                ),
                detail={
                    "worker_pid": pid,
                    "top_pid_alive_after": worker.get("top_pid_alive_after"),
                },
            )

    def settle_active(
        self, active: ActiveExperiment, result: dict[str, Any] | None
    ) -> ExperimentRecord | None:
        """取消线程完成清理后写终态（它持有真实结果）。

        清理动作本身写进记录的 ``cleanup`` 块（``client_cancel`` / ``disconnect``）；
        写终态的条件是记录仍在 running/cleaning/disconnected —— 断连路径可能已经
        先把它标成 disconnected，但「中断原因 + 结果」此时才算真正确定。
        """
        with self._lock:
            if self._active is active:
                self._active = None
        snapshot = active.signal.snapshot()
        kind = _stop_kind(snapshot.get("source"))
        evidence = self._cleanup_evidence(active)
        self.registry.merge_cleanup(
            active.experiment_id,
            finished=True,
            finished_at=_now(),
            tree_stopped=evidence.get("tree_stopped"),
            reason=kind,
            detail=evidence,
        )
        return self._settle(active, fallback_status="cancelled", result=result, cancelled_path=True)

    def _cleanup_evidence(self, active: ActiveExperiment) -> dict[str, Any]:
        """记录「本实验被取消后，Worker 进程树是否确认退出」。

        优先级：归属记录里**已落盘**的 PID 最可信（它是这次实验运行当时记下的
        那棵树），其次探针内存值，最后才是控制器刚结束的 PID——后者可能是取消
        之后换上的新树，与本实验无关。
        """
        record = self.registry.get(active.experiment_id)
        pid = getattr(record, "worker_pid", None) or active.worker_pid
        if pid is None and active.kind != "validation":
            pid = getattr(self._controller, "last_worker_pid", None)
        return {"worker_pid": pid, "tree_stopped": _tree_stopped(pid)}

    def _settle(
        self,
        active: ActiveExperiment,
        *,
        fallback_status: str,
        result: dict[str, Any] | None = None,
        only_if_running: bool = True,
        cancelled_path: bool = False,
    ) -> ExperimentRecord | None:
        """把记录落成终态；取消过就记 cancelled 与中断来源，否则记本次结果。

        结果摘要（run_id / status / 证据目录）一并落表：中断后调用方仍能回指
        「已取得的结果在哪里」，不必依赖丢失的响应。失败明细不在这里决定终态：
        真实异常由 ``_record_failure`` 独立先写；回执里已有的结构化 ``failure``
        在状态门之前原样转存，其余终态与结果收尾保持原流程。
        """
        self._record_result_identity(active, result)
        summary = _result_summary(result) if result is not None else None
        failure = _structured_failure(result)
        record = self.registry.get(active.experiment_id)
        if record is None:
            return record
        if failure is not None:
            # 工具回执里已有的结构化失败先落表：不依赖下面允许的状态门，
            # 也不改变终态与结果收尾。
            self.registry.update(active.experiment_id, failure=failure)
        if active.cancelled:
            # 中断后仍要留下「进程树是否退出」与「已取得的结果」：清理证据在这里
            # 一次性写全（取消记录可能已由断连路径标成 disconnected）。
            evidence = self._cleanup_evidence(active)
            self.registry.merge_cleanup(
                active.experiment_id,
                finished=True,
                finished_at=_now(),
                tree_stopped=evidence.get("tree_stopped"),
                reason=_stop_kind(active.signal.snapshot().get("source")),
                detail=evidence,
            )
        # 取消线程拥有取消路径的终态：它已经有结果就直接写，不再依赖「cleaning」
        # 状态判断（那条记录可能已被断连标成 disconnected）。
        allowed: tuple[str, ...] = (
            ("running", "cleaning", "disconnected") if cancelled_path
            else ("running", "cleaning")
        )
        if record.status not in allowed:
            return record
        if active.cancelled:
            snapshot = active.signal.snapshot()
            self.registry.update(active.experiment_id, **({"result": summary} if summary else {}))
            return self.registry.finish(
                active.experiment_id,
                status="cancelled",
                stop={
                    "kind": _stop_kind(snapshot.get("source")),
                    "reason": snapshot.get("reason"),
                },
            )
        status = fallback_status
        if active.kind == "validation" and summary and isinstance(summary.get("status"), str):
            status = summary["status"]
        fields: dict[str, Any] = {"status": status}
        if summary:
            fields["result"] = summary
            run_id = summary.get("run_id")
            if isinstance(run_id, str):
                fields["run_id"] = run_id
        self.registry.update(active.experiment_id, **fields)
        return self.registry.finish(active.experiment_id, status=status)

    def observe_worker(self) -> None:
        active = self._active
        if active is not None:
            active.observe(self._controller)

    # -- 取消与断连 --------------------------------------------------------

    def cancel_all(self, *, source: str, reason: str) -> list[ExperimentRecord]:
        """请求取消本连接正在运行的实验（请求处理线程 / 断连监听均可调用）。"""
        with self._lock:
            actives = [self._active] if self._active is not None else []
        for active in actives:
            active.cancel(source=source, reason=reason)
            _begin_cleanup(self.registry, active.experiment_id)
        return [record for record in (self.registry.get(a.experiment_id) for a in actives) if record]

    def connection_closed(self) -> dict[str, Any]:
        """连接结束：标 disconnected、取消仍在运行的实验、回收 Worker 进程树。

        顺序很重要：先对在跑的实验发取消 **并等它收尾写回证据**，再标
        disconnected 并关闭 Worker。反过来做会让实验记录停在 ``cleaning``，
        调用方永远看不到「已有结果 + 中断原因」的终态。
        """
        self._closed = True
        # 断连时 Worker 可能刚刚拉起、PID 探针还没轮询到：必须在**发起取消之前**
        # 把当前 PID 回填进缺 PID 的本连接记录。取消会结束那棵树并在下次调用时
        # 拉起新进程，晚一步就只能拿到换过之后的 PID。
        self._backfill_worker_pid()
        cancelled = self.cancel_all(
            source=SOURCE_DISCONNECT, reason="MCP 客户端连接已断开"
        )
        reconciled = self._wait_for_idle()
        marked = self.registry.mark_disconnected(self.connection_id)
        for record in marked:
            _begin_cleanup(self.registry, record.experiment_id)
        evidence = self.cleanup()
        payload = {
            "connection_id": self.connection_id,
            "marked_disconnected": [record.experiment_id for record in marked],
            "cancelled": sorted({record.experiment_id for record in cancelled}),
            "reconciled": reconciled,
            "cleanup": evidence,
        }
        _log(f"连接结束：{payload}")
        return payload

    def _backfill_worker_pid(self) -> None:
        """在回收进程树前，把当前 Worker PID 回填进缺 PID 的本连接记录。

        探针按 ``DISCONNECT_DETECT_POLL_SECONDS`` 轮询，短实验可能在第一次
        采样前就结束了；断连清理是最后一个能读到存活 PID 的时刻。
        """
        pid = self._live_worker_pid() or getattr(self._controller, "last_worker_pid", None)
        if pid is None:
            return
        for record in self.registry.all():
            if (record.connection_id == self.connection_id and record.worker_pid is None
                    and record.kind != "validation"):
                self.registry.update(record.experiment_id, worker_pid=pid)

    def _wait_for_idle(self, timeout: float = CLEANUP_MAX_SWEEP_SECONDS) -> bool:
        """等本连接的在跑实验收尾；返回是否在时限内等到。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                active = self._active
            if active is None:
                return True
            time.sleep(DISCONNECT_DETECT_POLL_SECONDS)
        return False

    def cleanup(self) -> dict[str, Any]:
        """回收 Worker；结果写进本连接被清理记录的 ``cleanup`` 块。"""
        controller = self._controller
        # 归属表：Worker 存活时先取 PID（close 之后句柄就被丢弃了），用于核对
        # 「整棵进程树确实退出」。
        pid = self._live_worker_pid() or getattr(controller, "last_worker_pid", None)
        evidence: dict[str, Any] = {"started": True}
        if pid is not None:
            evidence["worker_pid"] = pid
        if controller is None:
            evidence.update(tree_stopped=True, note="执行未启用，无 Worker")
        else:
            started = time.monotonic()
            try:
                controller.close()
                evidence["close"] = "ok"
            except Exception as exc:  # 清理失败要如实披露，不掩盖
                evidence["close"] = f"{type(exc).__name__}: {exc}"
            # 「整棵树退出」必须按**实际 PID** 复核，而不是看控制器还留没留句柄：
            # close() 一进来就把 ``_worker`` 置空，用它判断会永远得到「已停止」。
            evidence["tree_stopped"] = _tree_stopped(pid)
            evidence["elapsed_seconds"] = round(time.monotonic() - started, 3)
        for record in self.registry.all():
            if record.connection_id != self.connection_id:
                continue
            if record.cleanup is not None and record.cleanup.get("started"):
                # 每条记录核对**它自己**那棵树的 PID：实验可能在清理前就已被取消
                # 线程回收，顶层句柄已经没了，但记录里的 PID 才是要复核的对象。
                per_record = dict(evidence)
                own_pid = (record.worker_pid if record.worker_pid is not None
                           or record.kind == "validation" else pid)
                per_record["worker_pid"] = own_pid
                # 结论必须绑定**同一棵树**：只有记录里已确认退出的 PID 与本次
                # 复核的 PID 相同，才复用既有 True。PID 换了就是另一棵树（取消后
                # 重启过），它的 true 不可继承；没有 PID 时保持 unknown。
                previous_pid = (
                    (record.cleanup or {}).get("detail", {}).get("worker_pid")
                    if isinstance((record.cleanup or {}).get("detail"), dict)
                    else None
                )
                previous = (record.cleanup or {}).get("tree_stopped")
                if own_pid is None:
                    per_record["tree_stopped"] = None
                elif previous is True and previous_pid == own_pid:
                    per_record["tree_stopped"] = True
                else:
                    per_record["tree_stopped"] = _tree_stopped(own_pid)
                _finish_cleanup(self.registry, record.experiment_id, per_record)
        return evidence

    def watch(self) -> Callable[[], None]:
        """启动断连监听线程；返回它的 ``stop``。

        断连信号是 **stdio 读循环退出**（客户端关闭管道或进程消失）：``serve()``
        在 ``server.run("stdio")`` 返回后调用 ``eof_reached()`` 置位，监听线程
        立即停止本连接的实验并回收 Worker 进程树。同步工具在线程池里执行，事件
        循环退出不会等它们，因此「检测到断连」与「正在跑的工具线程」互不阻塞。
        """

        def runner() -> None:
            self._eof_event.wait()
            self.connection_closed()

        thread = threading.Thread(target=runner, name="halcon-runtime-disconnect", daemon=True)
        thread.start()

        def stop() -> None:
            # 正常退出时服务已经不再服务任何客户端：监听线程必须**立刻**完成
            # 清理，不能等它先跑完整的断连流程（那会再等一次在途工具线程）。
            self._eof_event.set()
            thread.join(timeout=DISCONNECT_DETECTION_MAX_SECONDS)

        return stop

    def eof_reached(self) -> None:
        """stdio 读循环已退出（客户端断连）；幂等，可由入口与测试直接调用。"""
        self._eof_event.set()

    def wrap_read_stream(self, read_stream: Any) -> Any:
        """把 SDK 的接收流包成「EOF 即断连」的观察者（Ticket #8）。

        只转交事件、不二次消费，所以不会与 SDK 的 ``stdin_reader`` 抢 stdin。
        """
        return _EofWatcher(read_stream, self.eof_reached)


def _dynamic(target: Any, name: str, value: Any) -> None:
    """给第三方对象挂动态属性（静态检查看不到这类扩展）。"""
    setattr(target, name, value)


def _dynamic_read(target: Any, name: str) -> Any:
    """读回 :func:`_dynamic` 挂上的动态属性。"""
    return getattr(target, name)


class _EofWatcher:
    """在线的 stdio 接收流包装：读到 EOF 的那一刻就报告断连（Ticket #8）。

    为什么需要它：SDK 的 ``stdio_server()`` 把 stdin 读取、stdout 写出放进同一个
    任务组。客户端关闭 stdin 后，``stdin_reader`` 结束并关闭接收流，但**写出**
    任务不会因此结束（它只是在等队列），`server.run("stdio")` 也就不会返回。
    把断连信号挂在 ``server.run`` 之后，等于挂在一个可能永远不触发的钩子上。

    这里只做**旁路观察**：``receive()`` 原样转交底层流，异常/关闭事件交给
    ``on_eof`` 一次；不消费第二次、不改变消息内容，因此不会与 SDK 的读循环
    抢 stdin（合同要求：不起第二个 stdin 消费者）。

    对端取消（``notifications/cancelled``）走另一条路径，与本类无关：那条通知
    是消息**内容**的一部分，由 SDK 分派；这里只看「流没了」。
    """

    def __init__(self, inner: Any, on_eof: Callable[[], None]) -> None:
        self._inner = inner
        self._on_eof = on_eof
        self._fired = False

    def _fire(self) -> None:
        if self._fired:
            return
        self._fired = True
        with contextlib.suppress(Exception):  # 断连处理失败不得干扰读循环退出
            self._on_eof()

    async def receive(self) -> Any:
        try:
            item = await self._inner.receive()
        except anyio.EndOfStream:
            self._fire()
            raise
        except anyio.ClosedResourceError:
            self._fire()
            raise
        except BaseException:
            # 读循环被取消/异常结束同样意味着连接不再可用。
            self._fire()
            raise
        return item

    def __aiter__(self) -> Any:
        return self

    async def __anext__(self) -> Any:
        try:
            return await self.receive()
        except (anyio.EndOfStream, anyio.ClosedResourceError, StopAsyncIteration):
            raise StopAsyncIteration from None

    def close(self) -> None:
        self._inner.close()
        self._fire()

    async def aclose(self) -> None:
        try:
            await self._inner.aclose()
        finally:
            self._fire()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _tree_stopped(pid: int | None) -> bool | None:
    """Worker 顶层 PID 是否已消失；未知探测结果保持 ``None``。

    强制结束是异步的：``taskkill /T`` 返回时子进程可能还没被系统回收。这里
    在清理上限内短轮询，把「进程真的没了」和「我们只是不再持有句柄」区分开。
    """
    if pid is None:
        return None
    from halcon_mcp.runtime.controller import _pid_alive

    deadline = time.monotonic() + CLEANUP_MAX_SECONDS
    while time.monotonic() < deadline:
        state = _pid_alive(pid)
        if state is False:
            return True
        if state is None:
            return None
        time.sleep(0.05)
    return False


def _install_eof_watcher(server: MCPServer, ownership: _Ownership) -> None:
    """让 stdio 传输交给 lowlevel 的接收流带上 EOF 观察者（Ticket #8）。

    SDK 的 ``run_stdio_async`` 内部 ``async with stdio_server()`` 之后把
    ``read_stream`` / ``write_stream`` 直接传给 lowlevel ``run``。这里只替换
    **这一个方法**的行为：同样的 ``stdio_server()``、同样的写流，仅把读流包一层
    观察者。不改 SDK、不另起读循环，因此属于合同允许的「项目内包装接收流」。
    """
    original = server.run_stdio_async

    async def run_stdio_async_with_eof() -> None:
        from mcp.server.stdio import stdio_server

        async with stdio_server() as (read_stream, write_stream):
            await server._lowlevel_server.run(
                ownership.wrap_read_stream(read_stream),
                write_stream,
                server._lowlevel_server.create_initialization_options(),
            )

    server.run_stdio_async = run_stdio_async_with_eof  # type: ignore[method-assign]
    _dynamic(server, "_halcon_original_run_stdio", original)


class _CallInterrupted(RuntimeError):
    """等待方确认取消已完成：放弃在途请求，改用取消线程取得的结果。"""


class _CallRunner:
    """取消路径上重新执行同一个 ``call``，并保管它的结果。

    - 正常路径：工具线程直接执行 ``call``，取消从未发生，成本为零；
    - 取消路径：监听线程在清理完成后再次调用 ``call``。若这是同一次实验的
      重复投递（例如 HALCON 超时），工具层会直接返回上一次的取消结果；
      被外部取消而未跑完的情况则在这里取得真实结果（含 Worker 进程树清理
      证据与已完成的候选）。
    """

    def __init__(
        self, active: ActiveExperiment, ownership: _Ownership, call: Callable[..., Any]
    ) -> None:
        self.active = active
        self.ownership = ownership
        self.call = call
        self.updated = threading.Event()
        self._mutex = threading.Lock()
        self._result: dict[str, Any] | None = None
        self._error: BaseException | None = None
        self._thread: threading.Thread | None = None
        self._done = False
        self._started = False

    @property
    def replayed(self) -> bool:
        """取消线程是否已经接手这次调用（无论它还在跑还是已经完成）。"""
        return self._started

    def cancel(self) -> None:
        with self._mutex:
            if self._thread is not None or self._done:
                return
            self._thread = threading.Thread(
                target=self._run,
                name="halcon-runtime-cancel-finish",
                daemon=True,
            )
            self._started = True
        self._thread.start()

    def _run(self) -> None:
        try:
            payload = self.call(self.active.signal)
        except BaseException as exc:  # 取消路径的失败也要如实交给调用方
            with self._mutex:
                self._error = exc
        else:
            with self._mutex:
                self._result = payload
        finally:
            self.ownership.track_replay(self.active)
            with self._mutex:
                self._done = True
            self.updated.set()

    def wait_until_done(self, timeout: float) -> None:
        self.updated.wait(timeout)

    def wait(self) -> dict[str, Any]:
        self.updated.wait(CLEANUP_MAX_SWEEP_SECONDS)
        with self._mutex:
            if self._result is not None:
                return self._result
            assert self._error is not None
            raise self._error


def _kind_of(tool: str) -> str:
    if tool == "validate_hdevelop":
        return "validation"
    if tool == "sweep_parameters":
        return "sweep"
    if tool == "compare_runs":
        return "compare"
    if tool == "build_golden":
        return "golden"
    if tool == "release_runtime_objects":
        return "release"
    return "run"


def _failure_of(exc: BaseException) -> dict[str, Any]:
    """把真实异常落成归属记录的 ``failure`` 明细（只在确有异常时调用）。

    只记异常的**类型**与消息（原文，不裁剪），不从文本推断终态：``stop.kind``
    与工具回执的 ``status`` 才有权说明「为什么停」，这里只回答「执行路径为什么
    没有走完」。
    """
    return {"exception_type": type(exc).__name__, "message": str(exc)}


def _structured_failure(result: Any) -> dict[str, Any] | None:
    """工具回执里已有的结构化 ``failure``（控制器给出的 kind/message 等）。"""
    if not isinstance(result, dict):
        return None
    failure = result.get("failure")
    if not isinstance(failure, dict) or not failure:
        return None
    return dict(failure)


def _result_summary(result: Any) -> dict[str, Any]:
    """从工具回执里取出「已取得的结果在哪」的最小摘要（可 JSON 序列化）。"""
    if not isinstance(result, dict):
        return {}
    summary: dict[str, Any] = {}
    for key in (
        "run_id",
        "status",
        "ok",
        "sweep_id",
        "count",
        "candidates_run",
        "candidates_total",
        "stopped_early",
    ):
        if key in result and isinstance(result[key], (str, int, float, bool, type(None))):
            summary[key] = result[key]
    # Ticket #8 AC4：取消后「哪些候选没有跑、为什么」必须能在归属记录里读到，
    # 否则中断发生时只有计数没有续跑依据。
    not_run = result.get("candidates_not_run")
    if isinstance(not_run, list):
        summary["candidates_not_run"] = [
            {
                "candidate_index": item.get("candidate_index"),
                "parameters": item.get("parameters"),
                "status": item.get("status"),
                "reason": item.get("reason"),
            }
            for item in not_run
            if isinstance(item, dict)
        ]
    stop = result.get("stop")
    if isinstance(stop, dict):
        summary["stop"] = stop
    evidence = result.get("evidence")
    if isinstance(evidence, dict):
        summary["evidence_dir"] = evidence.get("dir")
    # Ticket #9：总截止的事实必须在归属记录里也能读到——「哪条候选被截、到达在
    # 哪个阶段、检测时延多少」只存在于 entries[].deadline，整批起止时刻只存在于
    # budget.deadline。只存 not_run 与 stop 会让历史读取看不到被截的那一条。
    entries = result.get("entries")
    if isinstance(entries, list):
        summary["entries"] = [
            {
                "candidate_index": entry.get("candidate_index"),
                "status": entry.get("status"),
                "run_id": entry.get("run_id"),
                "deadline": _deadline_summary(entry.get("deadline")),
            }
            for entry in entries if isinstance(entry, dict)
        ]
    budget = result.get("budget")
    if isinstance(budget, dict):
        summary["budget"] = {
            key: budget.get(key)
            for key in (
                "max_runs",
                "max_seconds",
                "timeout_seconds_per_run",
                "elapsed_seconds",
                "runs_completed",
            )
        }
        deadline_block = budget.get("deadline")
        if isinstance(deadline_block, dict):
            summary["budget"]["deadline"] = deadline_block
    return summary


def _deadline_summary(deadline: Any) -> dict[str, Any] | None:
    """条目级截止块的**精简**副本：只留判定与解释所需的字段。

    完整块含探测口径的说明文字，历史摘要里不需要；但 ``expired``/``phase``/
    ``detection`` 是「这条候选为什么停」的唯一依据，必须带上。
    """
    if not isinstance(deadline, dict):
        return None
    keep = (
        "kind", "clamped", "configured_timeout_seconds", "effective_timeout_seconds",
        "effective_source", "remaining_seconds_at_start", "remaining_overdraft_seconds",
        # Ticket #9 增量 N4：剩余量未知时必须能读到「为什么是空」，否则历史里
        # 的 ``remaining_seconds_at_start=null`` 与「旧记录没这个字段」无法区分。
        "remaining_source", "expired", "phase",
    )
    summary = {key: deadline.get(key) for key in keep if key in deadline}
    detection = deadline.get("detection")
    if isinstance(detection, dict):
        summary["detection"] = {
            key: detection.get(key)
            for key in (
                "clock",
                "deadline_at_monotonic",
                "wait_started_at_monotonic",
                "wait_ended_at_monotonic",
                "detection_phase",
                "detection_latency_ms",
                "wait_elapsed_seconds",
                "post_wait_ms",
                "detection_max_ms",
            )
        }
    return summary


def _stop_kind(source: Any) -> str:
    text = str(source or "")
    if text == SOURCE_DISCONNECT:
        return "disconnect"
    return text or SOURCE_CLIENT_CANCEL


def _pid() -> int:
    import os

    return os.getpid()


def _observe_content(payload: dict[str, Any]) -> Any:
    """observe 的返回：JSON 文本 + （预览成功时的）真实 PNG 图像内容。

    与 ``_capture_content`` 同一套「文本在前」的约定：只给图会丢掉 fidelity、
    run_id 与逐项错误，只给文本又让 Agent 看不到叠加图。

    **为什么这里返回 CallToolResult 而不是内容列表**：``run_hdevelop`` 挂了
    ``tool_with_watch``（Ticket #8），它会把 ``-> Any`` 这类字符串注解解析成真类型，
    SDK 于是为它生成结构化输出模型；一旦返回列表里的 ``Image`` 参与
    ``model_dump``，pydantic 会因未知类型直接崩（``Unable to serialize unknown
    type: Image``）。SDK 对 ``CallToolResult`` 走短路分支，只校验
    ``structured_content``，内容块原样下发——这与旧接口
    ``structuredContent == {"result": <文本>}`` 的形状逐字一致。
    """
    text = runtime_tools.dumps_tool(payload)
    observation = payload.get("observation")
    preview = (
        observation.get("results", {}).get("preview")
        if isinstance(observation, dict)
        else None
    )
    if not isinstance(preview, dict) or not preview.get("ok"):
        return text
    display = preview.get("display")
    path = display.get("path") if isinstance(display, dict) else None
    if not path:
        return text
    try:
        from mcp.server.mcpserver import Image as MCPImage
        from mcp.types import CallToolResult, TextContent
    except Exception:  # pragma: no cover - SDK 版本差异时退化为纯文本
        return text

    return CallToolResult(
        content=[TextContent(type="text", text=text), MCPImage(path=str(path)).to_image_content()],
        # 与旧接口一致：结构化输出就是那段 JSON 文本，图片只走内容块。
        structured_content={"result": text},
    )


def _capture_content(payload: dict[str, Any]) -> Any:
    """capture_view 的返回：JSON 元数据文本 + 实际 PNG 图像内容。

    只返回文本会让 Agent 看不到图（T11-V8 要求「真正通过 MCP 打开→聚焦→放大→
    检查像素」）；只返回图像又会丢掉 fidelity/坐标映射。因此两者都给，且文本在前。
    """

    text = runtime_tools.dumps_tool(payload)
    if not payload.get("ok"):
        return text
    images: list[Any] = []
    try:
        from mcp.server.mcpserver import Image as MCPImage
    except Exception:  # pragma: no cover - SDK 版本差异时退化为纯文本
        return text
    for key in ("display", "native_roi"):
        entry = payload.get(key)
        if not isinstance(entry, dict):
            continue
        path = entry.get("path")
        if not path:
            continue
        images.append(MCPImage(path=str(path)))
    if not images:
        return text
    from mcp.types import TextContent

    return [TextContent(type="text", text=text), *images]


def serve(
    config: RuntimeWorkerConfig | None = None,
    *,
    allow_roots: tuple[Path, ...] = (),
) -> int:
    ctx = build_context(config, allow_roots=allow_roots)
    if ctx.controller is None:
        _log(f"执行能力未启用（工具将返回结构化拒绝）: {ctx.disabled_reason}")
    else:
        _log(f"Runtime 执行已启用；运行记录目录: {ctx.runs_dir}")
    # M9 验收 D2：正常退出路径必须显式关掉 Worker，否则服务被「单独强杀」
    # （不带 /T）时 Worker 会一直活到当前作业跑完。try/finally 覆盖正常返回与
    # 异常两条路径；close() 本身幂等，失败也不掩盖原始异常。
    controller = ctx.controller
    # 归属表落在运行记录目录旁边：连接断开后仍可复查「哪个连接、哪个实验、
    # 清理到哪一步」。读不回来按空表处理，不影响服务启动。
    registry = ExperimentRegistry(path=ctx.runs_dir.parent / "ownership.json")
    server = create_server(ctx, registry=registry)
    # 断连检测：stdio 读到 EOF 时事件循环结束，监听线程随即停止本连接的实验
    # 并回收 Worker 进程树（上限见 DISCONNECT_DETECTION_MAX_SECONDS）。
    ownership: _Ownership = _dynamic_read(server, "_halcon_ownership")
    stop_watch = ownership.watch()
    try:
        server.run("stdio")
    finally:
        # 兜底：无论 run 因何结束（EOF、异常、被取消），都让监听线程完成清理，
        # 并等它有界收尾。正常断连时包装流已经提前置位，这里只是幂等重复。
        ownership.eof_reached()
        stop_watch()
        close = getattr(controller, "close", None)
        if callable(close):
            try:
                close()
            except Exception as exc:  # 关闭失败只记录，不让服务退出码变脏
                print(f"[halcon-runtime] 关闭 Runtime 失败: {exc}", file=sys.stderr, flush=True)
    return 0


def main() -> int:
    return serve()


__all__ = ["SERVER_NAME", "build_context", "create_server", "serve", "main"]
