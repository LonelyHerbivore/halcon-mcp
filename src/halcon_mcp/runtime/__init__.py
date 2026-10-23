"""HALCON Runtime（M8 起）：在**独立可选**的运行时进程里执行 HDevelop 程序。

与只读知识 MCP 严格分离：

- 知识 MCP（``halcon_mcp.server``）仍是七工具、只读、不执行任何 ``.hdev``；
- 本包只被可选 Runtime 使用，依赖官方 Python 绑定 ``mvtec-halcon``，
  因此**不得**被知识 MCP 的导入链引用，也不进入 ``pyproject.toml`` 的
  运行依赖（见 ``docs/decisions.md`` 的 M8 决策）。

M8 交付"事实采集"（可行性与失败归因探针）；M9 交付真实执行服务：

- :mod:`halcon_mcp.runtime.contract`：请求/结果模型、Tuple 采样、常量改写、
  失败归因（纯逻辑，不导入 ``halcon``）；
- :mod:`halcon_mcp.runtime.controller`：父进程侧的超时、取消、进程树清理、
  Worker 重启与运行记录（不导入 ``halcon``）；
- :mod:`halcon_mcp.runtime.worker`：子进程入口，真正调用 HDevEngine；
- :mod:`halcon_mcp.runtime.tools`：三个工具的语义层，被 Runtime MCP / CLI 共用。
"""

from __future__ import annotations

__all__: list[str] = []
