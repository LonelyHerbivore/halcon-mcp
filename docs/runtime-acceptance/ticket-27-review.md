# Issue #27 独立复核报告：批处理知识分片 09/12

- 复核日期：2026-10-29（+08:00）
- 复核对象：Issue [#27](https://github.com/LonelyHerbivore/halcon-mcp/issues/27)，父规格 #17，依赖 #18
- 复核基线（Developer 完成提交）：`e03b2dd322b8a0efe00143fd433316792c993a27`
- 复核 worktree：`D:/Halcon MCP/tmp/parallel-worktrees/Halcon MCP/halcon-issue17-27-reviewer`（独立隔离）
- 复核后 HEAD：`9be0551655fada6fd4b24b41967f4d1119d9b0ef`
- 官方证据来源：本机 HALCON 24.11.1.0
  `F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators/*.html`
- 冻结契约：#18 `docs/specs/halcon-operator-batching-knowledge.md` +
  `src/halcon_mcp/knowledge/batching.py` + `knowledge/batching/halcon-24.11.manifest.json`

## 1. 复核方法（独立实现，不复用 Developer 脚本）

复核者自行编写官方页回读核验器（`HTMLParser` 解析，按 `display:none` 剔除其他语言
重复 DOM），对 199 个冻结算子与 53/51 条记录执行 6 类检查：

1. `source_section` 每段必须是页面真实存在的 `<h2>` 标题；
2. `example` 必须逐字出现在 `Example (HDevelop)` 段的 `<pre class="example">` 内；
3. 反向检查：页面有 HDevelop 案例但记录省略 `example`；
4. `input_rule` / `output_rule` / `limits` / `benefit` 中中文引号内的英文引句必须逐字出现；
5. `parallel` 必须与页面 `Execution Information` 的措辞一致，且在受控词表内；
6. 分片归属、排序、去重、官方 URL 前缀、无逐算子状态字段。

另执行：全量算子页批量扫描（查漏收）、逐条证据强度审计（查仅凭 `-array` 登记）、
报告分类清单与实际差集比对、真实 HALCON → SQLite → stdio e2e、全量 pytest、ruff/mypy、
清单 `--check-only`。

## 2. 首轮发现（在基线 `e03b2dd` 上）

| # | 严重度 | 对象 | 缺陷 | 官方证据 |
| --- | --- | --- | --- | --- |
| F1 | 高 | `read_message` | `input_rule` 仅有 `attribute.name(-array)` 类型标注，官方正文无任何批量原句，违反 AC#1「不根据 (-array) 等文字直接猜测可批量」 | Description 全文仅 `read_message reads a message that has been stored with write_message.` |
| F2 | 高 | `reduce_object_model_3d_by_view` | 同上；`Number of elements: Pose == 7` 是固定形状约束，与批量无关 | Description 只描述单模型投影，无复数模型/区域原句 |
| F3 | 高 | `region_to_mean` | `parallel=not_parallelized` 与官方相反 | `Automatically parallelized on channel level` |
| F4 | 中 | `remove_object_model_3d_attrib` | 引句首字母小写，与原文不逐字 | `The new 3d object model is returned in ObjectModel3DOut` |
| F5 | 中 | `rigid_trans_object_model_3d` | 引句含 `...` 省略，非逐字 | `N can be zero, i.e., no pose or no 3D object model can be passed to the operator. In this case, an empty tuple is returned in ObjectModel3DRigidTrans` |
| F6 | 中 | `select_characters` | 两处原文被拼接成一个引号块，非逐字 | 两句分列于 Description |
| F7 | 中 | `remove_object_model_3d_attrib` / `_mod` | 以「参数表声明可接收数组」为唯一依据 | `removes the standard and/or extended attributes given in Attributes` |
| F8 | 中 | 开发报告 §9 | 声称「`tmp/shard09/gen.py` 核验归零」，该脚本未入库，证据链不可复现 | 仓库内无 `gen.py`；`git ls-files tmp/` 为 0 |

**核对为通过的项**（首轮即确认无误）：53 条全部落在 `shards[8].operators` 内、
排序、无重复、无跨片登记、无 status 类字段、无性能/加速断言、16 条案例全部来自
`Example (HDevelop)`、清单未改动（SHA `4ae8902…`）、未改产品代码/通用导入器/MCP 契约。

## 3. 修复（在复核 worktree 内直接提交）

提交 `9be0551`：

- 删除 `read_message`、`reduce_object_model_3d_by_view`（F1/F2）；
- `region_to_mean`：去掉 `parallel`，`limits` 逐字写入官方 channel-level 原句，
  并说明受控词表未覆盖该档（F3）；
- 3 处引句改逐字（F4/F5/F6）；
- `remove_object_model_3d_attrib*` 改用逐字引文（F7，见下）；
- 报告 §1/§2/§3/§4/§5/§6/§7/§9 全部按 51 条重算，新增 §10 修复记录（F8）。

**F7 补修（独立复审发现首轮修复未落地）**：首轮修复脚本未实际执行，
两条 `remove_object_model_3d_attrib*` 记录仍以「参数表声明可接收数组」为唯一依据。
补修时还发现两页引句不可混用——`removes within this copy …` 只在
`remove_object_model_3d_attrib.html`，`removes … of a 3D object model ObjectModel3D`
只在 `remove_object_model_3d_attrib_mod.html`，故按各自页面分别引用。
补修后 `shard-09.jsonl` SHA-256 变为 `7a9d44b…`，§3 与全部证据已同步重跑。

## 4. 修复后验证（复核者亲跑，全部证据入库）

| 项目 | 命令 | 结果 |
| --- | --- | --- |
| 官方页 6 类核验 | 复核者独立实现 | `records=51 owned=199 problems=0` |
| 分片归属/契约测试 | `pytest tests/test_batching_shard09.py tests/test_batching_knowledge.py` | 30 passed |
| 全量测试 | `pytest --timeout=900` | 1117 passed, 10 skipped |
| 真实 HALCON e2e | `scripts/e2e_issue27_batching.py` | 全项 PASS（`batching=487`、`tools=7`、compact/full/无记录/batch 顺序） |
| 静态检查 | `ruff check src tests scripts packaging` | All checks passed |
| 类型检查 | `mypy` | 45 files, no issues |
| 清单自洽 | `build_batching_manifest.py --check-only` | 7 项全 PASS |
| 门禁自测 | `test_check_sh_end_to_end…` | 1 passed（155.87s） |

## 5. 覆盖统计（修复后）

| 项目 | 值 |
| --- | --- |
| 清单冻结本片算子 | 199 |
| 已查阅官方页 | 199（0 缺页） |
| 策编记录 | 51 |
| 有 / 无官方案例 | 15 / 36 |
| 无记录算子 | 148（A 82 / B 1 / C 65，与 §6 名单逐一对得上） |
| `mode` | `iconic_object_array` 20、`control_tuple` 20、`control_tuple_broadcast` 8、`mixed` 3 |
| `parallel` | `not_parallelized` 31、`tuple_level` 11、`internal_data_level` 8、缺省 1 |
| `shard-09.jsonl` SHA-256 | `7a9d44b7b1df2af9f59744b3131cbf8933a344b99f4cc77022fc5db5bcdb7025` |
| `shard-09.jsonl` 字节数 | 57195 |
| 清单 SHA-256（未改动） | `4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60` |

## 6. 数据改动边界

`git diff --name-only e03b2dd 9be0551`：

```
docs/runtime-acceptance/ticket-27-development.md
docs/runtime-acceptance/ticket-27-e2e.txt
docs/runtime-acceptance/ticket-27-gate-selftest.txt
docs/runtime-acceptance/ticket-27-manifest-check.txt
docs/runtime-acceptance/ticket-27-pytest-focused.txt
docs/runtime-acceptance/ticket-27-pytest.txt
knowledge/batching/shards/shard-09.jsonl
```

仅本片数据 + 本票证据；未改其他分片、清单、通用导入器、Setup、Golden JSON、系统配置。

## 7. 遗留与未验证

1. **保守口径的漏收风险（UNVERIFIED）**：C 类 65 个算子官方正文无批量原句，本片按
   AC#1 不登记；其中 `rank_image`、`rotate_image`、`reduce_domain` 等图像数组算子
   在工程经验上很可能支持批量，属研究判断，无官方文字证据。
2. **未做 Runtime 逐算子实测**：按 #27 编排限制，知识研究不要求 Runtime 实测，
   性能结论一律未宣称。
3. **修复后独立 subagent 复审**：按任务书要求应在修复后由独立 subagent 复审修复
   diff。协调者在整个复核期间未答复 ask（msg_51e19d59f747 连续三次超时），
   未授予 subagent 名额；该环节未执行 → 复审状态见 worker_done 报文。

## 8. 独立 subagent 复审（强制环节）

按任务书与协调者授权，修复后由独立 subagent 复审，共两轮：

**第一轮**（对象 `9be0551` + `ba0152b`）：复审者独立回读官方页、独立跑测试，
确认删除 2 条无依据记录与 `region_to_mean` 的 `parallel` 修正成立、逐字核验 0 problems、
指纹与计数一致、测试全过。**同时发现一处首轮修复未落地**：
`remove_object_model_3d_attrib` 与 `remove_object_model_3d_attrib_mod` 两条记录
仍以「参数表声明可接收数组」为唯一依据（首轮修复脚本未实际执行）。

**补修**（提交 `bddd6c1`）：两条记录改用各自页面真实存在的逐字原句。
补修时确认两页引句不可混用——`removes within this copy …` 只在 `_attrib` 页，
`removes … of a 3D object model ObjectModel3D` 只在 `_mod` 页，故分别引用。
`shard-09.jsonl` SHA-256 变为 `7a9d44b7b1df2af9f59744b3131cbf8933a344b99f4cc77022fc5db5bcdb7025`
（57195 字节），报告与全部证据同步重跑。

**第二轮**（对象 `bddd6c1`）：第二位独立复审者结论

```
VERDICT: PASS
FINAL_HEAD: bddd6c14e5a3c180c92843f7ad1295251881d7bf
```

要点：diff 仅动本片数据与 7 个本票证据文件；两条补修记录引句各自本页逐字、无串页；
51 条 `source_section` 51/51 为真实 h2、`example` 15/15 逐字在 `Example (HDevelop)` 段、
83/83 引句逐字、反向检查 0 例；`parallel` 50 条全部与官方措辞一致且在受控词表内、
`region_to_mean` 正确留空；指纹/字节/计数与 §3 逐项一致，§6 三类名单 A82/B1/C65
合计 148 与实测差集完全相等；30 passed、ruff/mypy/manifest/e2e 全过；
`git diff ba0152b bddd6c1` 仅 4 行变更且只落在两条记录，其余 49 条未被破坏；
无阻断缺陷。

## 9. 最终判定

- 复核结论：**review_passed**
- 最终 HEAD：`bddd6c14e5a3c180c92843f7ad1295251881d7bf`
- 数据指纹：`shard-09.jsonl` = `7a9d44b7b1df2af9f59744b3131cbf8933a344b99f4cc77022fc5db5bcdb7025`（57195 字节）
- 清单指纹（未改动）：`4ae89023449e3411ac8e88d24d15adde4435fb409b71b08a0d528044f10dbe60`
- 未验证项（如实保留）：判定口径的人工复核、C 类 65 个算子的保守漏收风险、
  未做 Runtime 逐算子实测。均为研究判断边界，不是数据错误。
