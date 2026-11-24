## Parent

Part of #57

## What to build

在现有 validate_hdevelop / Runtime Worker 中支持针对指定文件与 Procedure 的加载验证，准确解析 import 相对路径、作用域、同名冲突和依赖来源；每次验证能够证明对应具体文件 SHA 及候选版本，不因旧 Worker 缓存、随机临时目录或“仅 import”出现虚假 PASS。支持对既有样本/候选进行独立验证，不依赖先实现 .hdpl 编辑。

## Acceptance criteria

- [ ] 支持以确切文件身份、Procedure 名和可选验证层级发起 .hdev/.hdvp/.hdpl 验证；返回目标文件、可确认依赖及其版本哈希、所采用的 HALCON 24.11 运行环境。
- [ ] 同名 Procedure 来自两个库时不误加载；相对 import、嵌套依赖、缺失依赖、不可见过程及歧义项返回可核实的来源或结构化失败。
- [ ] 验证候选文件时保留其依赖的相对路径语义；重复修改同一个函数并验证能证明加载了本次候选版本，不被 HDevEngine/Worker 旧缓存冒充成功。
- [ ] 分别报告结构解析、目标及依赖加载/正文解析、真实执行（只有显式授权才执行）、算法准确性层级；仅 import 或加载声明不能宣称正文语法通过。
- [ ] 校验失败、取消和超时不改变原文件，不保留错误加载状态；后续 Worker 可以恢复运行。
- [ ] 使用真实 MCP stdio 与 HALCON 24.11 验收，同时覆盖原 .hdev/.hdvp 及 Runtime 错误/对象回归。

## Blocked by

Blocked by: #58（目标文件及受保护格式的真实加载边界）。