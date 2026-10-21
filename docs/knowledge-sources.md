# 官方知识资源与索引规范

## 来源限制
v1 只允许 MVTec 官方知识源：
1. 用户本机安装的 HALCON 24.11 官方 Operator 元数据和本地 HTML 参考手册。
2. 用户本机安装的 HDevelop 官方示例、官方 Procedure 和附属元信息。
3. 用户本机安装的官方 Solution Guides、HDevelop User's Guide、技术手册。
4. 明确来源于 MVTec 官方网站且能够确认版本的技术文章和指南链接。

不扫描任意私人项目、不接入第三方论坛、不将不明来源的示例标成官方资料。

## HALCON 安装实例发现
按顺序检查：
- 安装向导指定路径/已有有效配置；
- HALCONROOT、HALCONEXAMPLES、HALCONIMAGES 等环境变量（只作为候选，需要验证）；
- 系统中可证实的 HALCON 安装信息；
- 确认 HALCON 24.11.x 的根目录下的官方资料位置；
- 自动发现失败时，交互式让用户填写算子信息和开发范例目录，验证读权限及资源特征。
- 不对全盘递归扫描、不修改系统环境变量、不强制要求固定盘符。

Windows 开发机观察值（仅用于验证搜索策略，不可固化在发行程序）：
```text
F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady\
  help\
  doc\html\reference\operators\
  doc\html\manuals\
  doc\pdf\manuals\
  doc\pdf\solution_guide\
  procedures\

HALCONEXAMPLES:
F:\Halcon24\MVTec\AppData\HALCON-24.11-Progress-Steady\examples\
```

## 解析规则
- Operators：官方元数据优先，按需读取 HTML 辅助描述；保存精确名称与 HDevelop 调用形式。
- Examples：保留 .hdev/.hdvp 源路径，提取元信息、算子引用和必要的检索项；程序语言相关的解析必须理解 HDevelop 文件格式，不得假定 XML 中代码以任意文本排列。
- Guides：保存正式标题、章节目录、版本、本地路径和官方链接；PDF 按需读取章节，保留原始页码。
- 版本：安装版本信息与文档声明分别记录；对版本不符或缺失的资料标记 `version_unverified`。

## 建索引规范
- SQLite FTS5 + 结构化外键/引用索引；不引入 Embedding 模型及网络服务。
- 记录官方源路径、内容哈希、修改时间、版本、最近索引时间，以便幂等及增量更新。
- 查询时先找本地官方内容；需要补充时再输出 MVTec 官方来源链接，客户端可自行联网访问。
- 开发中应核实版权授权后才决定长期存储哪些文档文本；默认优先存储结构化元数据、必要检索项和来源指针，不镜像官网全文。
- 安装包不可捆绑 HALCON 原生商业 DLL、受限示例、手册全文或其他未经许可内容。

## 索引完整性
- 检查每类目录可用性及资源数量；缺少示例时仅禁用示例 Tool 对应能力，而非直接让算子查询不可用。
- 用户移动安装目录、卸载 HALCON 或丢失文件时，诊断显示失效条目；绝不假定缓存内容代表当前已安装版本。
- 管理员执行更新；在隔离临时库构建，校验通过才发布只读知识库版本。
