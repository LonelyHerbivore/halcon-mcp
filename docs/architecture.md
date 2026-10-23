# 架构设计

## 总体架构
```text
任意支持 stdio 的 Agent 客户端
             |
             | MCP tools/list + tools/call
             v
halcon-mcp.exe serve [无 stdout 日志]
             |
       Tool Router + Instructions
             |
     +-------+---------+
     |                 |
  Operator           Example / Guide
  Lookup             Lookup & Reader
     |                 |
     +--------+--------+
              |
    只读 SQLite FTS5 官方索引
              |
        官方资源元数据
              |
  +-----------+-----------------+
  |                             |
本地 HALCON 24.11         MVTec 官方 URL/按需检索
(只读扫描)                  (可离线降级)
```

## 进程职责
- `serve`：只读启动，解析 `current.json` 指针后读取索引，响应 stdio MCP Tool 调用；不触发索引更新。
- `init`：安装/初始化向导，发现 HALCON 24.11、定位各类官方资源、生成配置并准备索引。
- `index update`：管理员显式执行；重建/增量更新并发布新版本、切换指针。
- `index verify|status|cleanup`：完整性/哈希校验、版本与残渣诊断、旧版本清理。
- `doctor`：只读诊断（版本、目录、SQLite 可读性、索引与安装匹配、发布状态）。

## 项目模块（规划）
- `src/halcon_mcp/cli`：安装后命令入口。
- `src/halcon_mcp/discovery`：安装实例/官方文档/示例路径发现。
- `src/halcon_mcp/knowledge`：索引构建、FTS 和数据来源关联。
- `src/halcon_mcp/readers`：HDevelop/HTML/PDF 按需读取。
- `src/halcon_mcp/server`：MCP tools 与引导信息。
- `packaging/`：Inno Setup 脚本和 Windows 打包文件。
- `tests/`：单测、集成与发行验收。

## 数据模型（草案）
- `source`：source_id、kind、origin、canonical_path_or_url、halcon_version、hash、mtime、license_scope。
- `operator`：name、signature、param_metadata_ref、help_location、version。
- `example`：id、title、path、referenced_operators、required_assets、version。
- `guide`：id、title、chapters、local_path、official_url、version、content_mode。
- `fts`：可索引且授权允许的文本与检索元数据。
- 源文件不复制到数据库；链接失效/源文件被移动时应报告而非返回虚假内容。

## 索引发布（M4）
```text
data/
  current.json                          # 当前生效版本的指针（原子替换）
  versions/knowledge-<stamp>-<sha8>.db  # 不可变版本；新版本纯新增
```
- 更新 = 建新版本 + 切换指针，**不覆盖**在用文件（Windows 不允许替换被打开的文件）。
- 读者按连接解析指针；已连接的读者继续用旧版本句柄，更新不打断查询。
- 指针写入失败即回滚；旧版本按保留策略清理，被占用的只报告。

## 部署约束
- 安装根目录唯一；程序与索引只由管理员更新。
- 所有 Agent 客户端各自以只读连接使用同一份索引。
- 运行缓存、诊断、日志按约定放在安装根目录的 `users/<account>/` 下；**本程序
  不做 SID/ACL 自动化验证**（2026-10-23 决策），隔离效果取决于部署环境，标注 UNVERIFIED。

## 非功能要求
- 查询限制返回数量、长度、时间；分页查询可复现。
- 来源有路径/链接/版本；保持算子签名高可信度。
- 默认不联网进行后台抓取，不创建系统服务，不自动连接 Agent 客户端。
