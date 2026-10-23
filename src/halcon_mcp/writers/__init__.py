"""生成 HALCON 24.11 原生 HDevelop 源文件（.hdev / .hdvp）。

与 ``readers`` 对称：读取侧只解析、不复制官方文件；写入侧只根据调用方给出的
结构生成最小骨架，绝不把纯文本改名为 ``.hdev``，也不执行 HALCON。

- ``hdevelop``：按官方 XML 结构生成主程序与 procedure 骨架；
- ``validate``：静态检查生成物/用户文件的结构问题并给出物理行与展平行定位。

M7 范围内不新增 MCP 工具：知识 MCP 仍只读，生成与校验只经 CLI 或库调用。
"""
