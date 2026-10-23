"""HALCON Runtime（M8 起）：在**独立可选**的运行时进程里执行 HDevelop 程序。

与只读知识 MCP 严格分离：

- 知识 MCP（``halcon_mcp.server``）仍是七工具、只读、不执行任何 ``.hdev``；
- 本包只被可选 Runtime 使用，依赖官方 Python 绑定 ``mvtec-halcon``，
  因此**不得**被知识 MCP 的导入链引用，也不进入 ``pyproject.toml`` 的
  运行依赖（见 ``docs/decisions.md`` 的 M8 决策）。

M8 阶段只交付"事实采集"：可行性与失败归因探针。真正的执行服务（run_id、
对象引用、超时与取消）属于 M9，不在本包范围内。
"""

from __future__ import annotations

__all__: list[str] = []
