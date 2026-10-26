"""可选 Runtime MCP Server（执行/观察，**必须由用户显式启用**）。

与只读知识 MCP 的分工：

| | 知识 MCP（``halcon-mcp serve``） | Runtime MCP（``halcon-mcp runtime serve``） |
|---|---|---|
| 工具 | 七个知识查询工具 | ``validate_hdevelop`` / ``run_hdevelop`` / ``get_run_variables`` |
| 进程 | 不导入 ``halcon``，只读 | 启动独立 Worker 子进程执行 HDevEngine |
| 权限 | 只读官方资料 | 在授权工作目录内执行用户脚本 |
| stdout | 仅 MCP 协议 | 仅 MCP 协议（HALCON/Worker 日志一律走 stderr） |

两者**必须分开启动**：知识 MCP 绝不因为安装了本模块而获得执行能力，这既是
v0.2 计划 §0 的权限分离要求，也让「未启用执行时旧知识 MCP 仍只读」可被独立验证
（T9-4）。
"""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from halcon_mcp import __version__
from halcon_mcp.runtime import tools as runtime_tools
from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig
from halcon_mcp.runtime.experiment_contract import GOLDEN_PURPOSE_CANDIDATE

SERVER_NAME = "halcon-runtime"

INSTRUCTIONS = (
    "本服务在本机真实执行 HALCON 24.11 HDevelop 脚本（HDevEngine），并返回控制变量、"
    "错误位置与耗时。它是**可选**的执行服务，与只读知识 MCP 分开启动。\n"
    "使用顺序：validate_hdevelop 先确认脚本能被 HALCON 加载 → run_hdevelop 真实执行 → "
    "get_run_variables 按需取变量（不重新执行）→ inspect_runtime 看对象属性 → "
    "open_view/update_view/capture_view 在原始坐标上聚焦、放大、取原尺寸 ROI → "
    "sweep_parameters/compare_runs 做真实指标驱动的参数迭代与轮廓比较。\n"
    "运行成功不等于算法正确：结果里只报告 HALCON 真实返回的数值、对象个数和错误原因，"
    "不做图像推理，也不声称检测结果正确。\n"
    "**数量不等于正确性**：sweep_parameters/compare_runs 用独立 Golden 做空间一一对应"
    "（IoU + 中心距离），把合并/拆分/位移/假阳性/漏检分别归因；"
    "一个误拆分加一个漏检同样可能得到 16 个对象。没有 Golden 时只返回探索结果，"
    "不声称某个参数最优。\n"
    "**审核状态严格校验**：Golden 的 verified 只接受布尔值；标了 true 但缺审核证据"
    "（reviewer / reviewed_at / method / annotation_sha256）时结论为 UNVERIFIED，"
    "机制测试用途只验证判定逻辑，不构成人工精度验收。\n"
    "脚本必须位于授权工作目录内；执行有超时上限，超时/取消会强制结束 Worker 进程树。"
)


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

            find_worker_python(cfg.python)
        except Exception as exc:  # RuntimeUnavailable 及任何探测失败都降级
            reason = f"{exc}"
        else:
            controller = RuntimeController(cfg)
    return runtime_tools.RuntimeToolContext(
        controller=controller, runs_dir=runs_dir, disabled_reason=reason
    )


def create_server(
    ctx: runtime_tools.RuntimeToolContext | None = None,
) -> MCPServer:
    context = ctx or build_context()
    server = MCPServer(
        name=SERVER_NAME,
        version=__version__,
        instructions=INSTRUCTIONS,
    )

    @server.tool(
        description=(
            "只加载一个 .hdev/.hdvp，由 HALCON 判定格式与语法，**不执行任何语句**。"
            "返回 run_id、退出码、HALCON 版本、脚本 SHA-256、procedure 列表；"
            "失败时返回结构化错误位置（procedure / body_line / physical_line）。"
            "先用它确认脚本能被加载，再用 run_hdevelop 执行。"
        )
    )
    def validate_hdevelop(
        path: str,
        procedure: str | None = None,
        timeout_seconds: float | None = None,
    ) -> str:
        return runtime_tools.dumps_tool(
            runtime_tools.validate_hdevelop(
                context, path, procedure=procedure, timeout_seconds=timeout_seconds
            )
        )

    @server.tool(
        description=(
            "真实执行 HDevelop 脚本，返回 run_id、exit_status、HALCON 版本、"
            "输入/脚本 SHA-256、错误位置、耗时和指定变量的数值摘要。"
            "parameters 是 Procedure 的输入控制参数（优先方式）；"
            "iconic_inputs 是 Procedure 的输入图标参数（名称 → 本机图像文件路径，"
            "如 {Image: 'D:/data/a.png'}），用于带 Image 输入的 .hdvp / procedure。"
            "没有输入参数的 main 程序要用 constants——它只在隔离目录的临时 XML "
            "副本中改写指定常量，用户原始 .hdev 字节不变。"
            "capture_iconic / capture_control 指定执行成功后要留给 inspect_runtime "
            "的对象/变量名（不指定就不保留引用）。"
            "variables 默认只返回摘要，按需用 limit/offset/mode=items 展开。"
            "超时会强制结束 Worker 进程树并在下次运行时自动重启。"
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
        limit: int = 16,
        offset: int = 0,
        mode: str = "summary",
        timeout_seconds: float | None = None,
    ) -> str:
        return runtime_tools.dumps_tool(
            runtime_tools.run_hdevelop(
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
                capture_iconic=capture_iconic,
                capture_control=capture_control,
            )
        )

    @server.tool(
        description=(
            "读取某次 run_hdevelop 已采集的变量（**不重新执行** HALCON）。"
            "names 为空时返回该 run 的全部已采集变量；limit/offset/mode=items 可翻页。"
            "记录里没保存的元素无法事后补取，会明确返回 truncated/available_from_record。"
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

    @server.tool(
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
    ) -> str:
        return runtime_tools.dumps_tool(
            runtime_tools.inspect_runtime(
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
            )
        )

    @server.tool(
        description=(
            "释放某个 run 在 Worker 里保存的对象引用（run_id 省略时释放全部）。"
            "释放后该 run 的 inspect_runtime 返回 object_expired(released)。"
            "用于长会话中主动控制 Worker 内存，不影响已落盘的运行记录。"
        )
    )
    def release_runtime_objects(run_id: str | None = None) -> str:
        return runtime_tools.dumps_tool(
            runtime_tools.release_runtime_objects(context, run_id)
        )

    # -- M11 Agent Viewport -------------------------------------------------

    @server.tool(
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

    @server.tool(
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

    @server.tool(
        description=(
            "M11 输出当前视图的图像：mode=display 给当前 zoom/pan 的呈现图，"
            "mode=native_roi 给原采样网格的无损裁剪（可给 roi=[row1,column1,row2,column2] "
            "按原图坐标直接取块），mode=both 两者都给。返回 JSON 元数据 + PNG 图像内容。"
            "display 的 fidelity 明确说明是否重采样：exact_native_1to1 才与原图逐像素一致；"
            "缩小与非整数放大都是 nearest 重采样。native_roi 与原图坐标一一对应。"
            "非 PNG 原生类型（real/int4 等）返回带 display_mapping 的显示图，"
            "原始像素请用 inspect_runtime 读取。"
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
        )
        return _capture_content(payload)

    # -- M12 Experiment Engine ---------------------------------------------

    @server.tool(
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
    ) -> str:
        return runtime_tools.dumps_tool(
            runtime_tools.sweep_parameters(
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
            )
        )

    @server.tool(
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

    @server.tool(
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

    return server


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
    try:
        create_server(ctx).run("stdio")
    finally:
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
