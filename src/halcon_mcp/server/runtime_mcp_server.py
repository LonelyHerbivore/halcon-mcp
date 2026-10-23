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

from mcp.server.mcpserver import MCPServer

from halcon_mcp import __version__
from halcon_mcp.runtime import tools as runtime_tools
from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig

SERVER_NAME = "halcon-runtime"

INSTRUCTIONS = (
    "本服务在本机真实执行 HALCON 24.11 HDevelop 脚本（HDevEngine），并返回控制变量、"
    "错误位置与耗时。它是**可选**的执行服务，与只读知识 MCP 分开启动。\n"
    "使用顺序：validate_hdevelop 先确认脚本能被 HALCON 加载 → run_hdevelop 真实执行 → "
    "get_run_variables 按需取变量（不重新执行）。\n"
    "运行成功不等于算法正确：结果里只报告 HALCON 真实返回的数值、对象个数和错误原因，"
    "不做图像推理，也不声称检测结果正确。\n"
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
            "没有输入参数的 main 程序要用 constants——它只在隔离目录的临时 XML "
            "副本中改写指定常量，用户原始 .hdev 字节不变。"
            "variables 默认只返回摘要，按需用 limit/offset/mode=items 展开。"
            "超时会强制结束 Worker 进程树并在下次运行时自动重启。"
        )
    )
    def run_hdevelop(
        path: str,
        procedure: str | None = None,
        parameters: dict[str, int | float | str | bool] | None = None,
        constants: dict[str, int | float | str | bool] | None = None,
        outputs: list[str] | None = None,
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
                constants=constants,
                outputs=outputs,
                limit=limit,
                offset=offset,
                mode=mode,
                timeout_seconds=timeout_seconds,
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

    return server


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
    create_server(ctx).run("stdio")
    return 0


def main() -> int:
    return serve()


__all__ = ["SERVER_NAME", "build_context", "create_server", "serve", "main"]
