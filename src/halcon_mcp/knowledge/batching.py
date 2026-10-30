"""逐算子批处理知识源（版本化 JSONL）的解析与校验。

知识来源与边界（ADR-0007、docs/specs/halcon-operator-batching-knowledge.md）：
- 只记录 HALCON 24.11 官方 Operator 文档能证明的批处理语义；
- 不设逐算子状态字段（status/review_status/verified…），缺字段只表示**没有**
  策编知识，不得据此断言算子不支持批处理；
- 官方案例按有无自然收录：没有案例就整条省略 ``example``，不写 null/空串占位；
- 每条都必须带官方帮助页 URL 与章节指针，否则视为不可信记录，构建阶段直接失败。

文件布局（``<根>/knowledge/batching``）::

    halcon-24.11.manifest.json     冻结的 12 分片清单（算子名 → 分片）
    shards/shard-01.jsonl          … shard-12.jsonl，各片只写自己范围内的算子

分片约定让多个研究 Worker 的产物互不覆盖：清单先冻结算子名，各片文件独立、
非重叠；重复登记、越片登记、版本不符都在构建阶段报错，不会静默污染索引。
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BATCHING_SCHEMA_VERSION = 1
SOURCE_DIRNAME = Path("knowledge") / "batching"
MANIFEST_NAME = "halcon-24.11.manifest.json"
SHARDS_DIRNAME = "shards"
# 只接受与 v1 支持的 HALCON 主版本一致的策编数据；补丁号差异（24.11.1.0）允许。
_SUPPORTED_VERSION_RE = re.compile(r"^24\.11(?:\.\d+){0,2}$")
_OPERATOR_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_OFFICIAL_URL_PREFIX = "https://www.mvtec.com/"

# 批处理方式的受控词表：区分「批量输入」与「算子内部并行」，两者不可互相顶替。
# 只靠内部并行实现的算子用 ``intra_operator_parallel``——它不提供批量调用形式，
# 把这类记录写成 control_tuple/iconic_object_array 会让 Agent 以为可以一次传 N 个。
MODES = (
    "control_tuple",  # 控制元组整体表达批量（如 select_shape 的 Min/Max 元组）
    "control_tuple_broadcast",  # 参数长度 1 或 N 广播，一次创建/处理 N 个对象
    "iconic_object_array",  # 图标对象数组输入（region(-array) / region-array）
    "intra_operator_parallel",  # 输入不批量，仅算子内部自动并行
    "mixed",
)
# 官方 Execution Information 的三种实测表述（24.11 帮助页原文）：
# "Processed without parallelization" / "Automatically parallelized on tuple level" /
# "Automatically parallelized on internal data level"。**批量输入不等于内部并行**，
# 两者是不同字段，不能互相顶替。
PARALLEL_VALUES = ("not_parallelized", "tuple_level", "internal_data_level")

_REQUIRED_FIELDS = ("operator", "halcon_version", "mode", "benefit", "source_url", "source_section")
_OPTIONAL_FIELDS = ("input_rule", "output_rule", "parallel", "limits", "example", "example_source")
_SHORT_TEXT_LIMIT = 400
_LONG_TEXT_LIMIT = 800


class BatchingError(Exception):
    """策编批处理知识源不可用或记录非法。"""


@dataclass(frozen=True)
class BatchingRecord:
    """一条已校验的策编记录。

    ``payload()`` 只输出**有证据的字段**：没有官方案例就没有 ``example`` 键，
    没有限制就不输出 ``limits``。查询层据此保证不出现占位与猜测。
    """

    operator: str
    halcon_version: str
    mode: str
    benefit: str
    source_url: str
    source_section: str
    input_rule: str | None = None
    output_rule: str | None = None
    parallel: str | None = None
    limits: str | None = None
    example: str | None = None
    example_source: str | None = None

    def payload(self, *, compact: bool) -> dict[str, str]:
        data: dict[str, str] = {"mode": self.mode, "benefit": self.benefit}
        if compact:
            # compact 只给「写代码要不要用批量」的判断依据 + 存在的官方案例。
            if self.example:
                data["example"] = self.example
            return data
        for key in ("input_rule", "output_rule", "parallel", "limits"):
            value = getattr(self, key)
            if value:
                data[key] = value
        if self.example:
            data["example"] = self.example
        if self.example_source:
            data["example_source"] = self.example_source
        data["source_url"] = self.source_url
        data["source_section"] = self.source_section
        return data

    def stored_payload(self) -> dict[str, str]:
        """写进 SQLite 的完整证据集（含版本），查询时再按 detail 投影。"""
        data: dict[str, str] = {
            "halcon_version": self.halcon_version,
            "mode": self.mode,
            "benefit": self.benefit,
            "source_url": self.source_url,
            "source_section": self.source_section,
        }
        for key in ("input_rule", "output_rule", "parallel", "limits", "example", "example_source"):
            value = getattr(self, key)
            if value:
                data[key] = value
        return data


def version_compatible(record_version: str, installed_version: str) -> bool:
    """策编记录的版本与本机安装版本是否兼容（按 major.minor 比对）。

    索引里的版本来自帮助页标题（如 ``24.11.1.0``），策编源只写 ``24.11``；
    补丁号不同不构成语义差异，主次版本不同则必须拒绝——不能拿别的 HALCON
    版本的批处理语义顶替 24.11。
    """
    def head(text: str) -> tuple[str, str]:
        parts = (text or "").strip().split(".")
        return (parts[0] if parts else "", parts[1] if len(parts) > 1 else "")

    installed = head(installed_version)
    if not installed[0]:
        # 索引没有版本信息时不做猜测：放行记录自身的 24.11 校验结果。
        return True
    return head(record_version) == installed


def repo_root() -> Path:
    """源码树根（含 pyproject.toml 的最近祖先）。"""
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return Path(__file__).resolve().parents[3]


def batching_source_dir(base: Path) -> Path:
    """策编源根：``<base>/knowledge/batching``。"""
    return Path(base) / SOURCE_DIRNAME


def default_batching_root() -> Path:
    """发行/开发环境下策编源的默认位置。

    冻结发行版把 JSONL 打进 ``_internal/knowledge/batching``（见
    ``packaging/halcon-mcp.spec``）；源码树直接读仓库内的同一路径。两处都不
    存在时返回源码树路径，调用方按「没有策编源」处理（不是错误）。
    """
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidate = Path(str(bundle)) / SOURCE_DIRNAME
        if candidate.is_dir():
            return candidate
    if getattr(sys, "frozen", False):
        candidate = Path(sys.executable).resolve().parent / SOURCE_DIRNAME
        if candidate.is_dir():
            return candidate
    return batching_source_dir(repo_root())


def _text(value: object, *, field: str, where: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BatchingError(f"{where}: 字段 {field} 必须是非空字符串")
    text = value.strip()
    if len(text) > limit:
        raise BatchingError(f"{where}: 字段 {field} 超过 {limit} 字符上限")
    if "\x00" in text:
        raise BatchingError(f"{where}: 字段 {field} 含非法控制字符")
    return text


def _optional_text(value: object, *, field: str, where: str, limit: int) -> str | None:
    if value is None:
        return None
    return _text(value, field=field, where=where, limit=limit)


def parse_record(raw: object, *, where: str) -> BatchingRecord:
    """校验一条策编记录；任何不合规都抛 :class:`BatchingError`（带可读定位）。"""
    if not isinstance(raw, dict):
        raise BatchingError(f"{where}: 记录必须是 JSON 对象")
    unknown = sorted(set(raw) - set(_REQUIRED_FIELDS) - set(_OPTIONAL_FIELDS))
    if unknown:
        raise BatchingError(f"{where}: 未知字段 {unknown}（数据契约外的字段会被静默忽略，故直接拒绝）")
    missing = [field for field in _REQUIRED_FIELDS if field not in raw]
    if missing:
        raise BatchingError(f"{where}: 缺少必填字段 {missing}")

    operator = _text(raw["operator"], field="operator", where=where, limit=64)
    if not _OPERATOR_RE.match(operator):
        raise BatchingError(f"{where}: operator {operator!r} 不是合法的 HALCON 算子名（小写+下划线）")

    version = _text(raw["halcon_version"], field="halcon_version", where=where, limit=32)
    if not _SUPPORTED_VERSION_RE.match(version):
        raise BatchingError(
            f"{where}: halcon_version={version!r} 与支持的 HALCON 24.11 不匹配；"
            "不同版本的批处理语义不得混入本索引"
        )

    mode = _text(raw["mode"], field="mode", where=where, limit=64)
    if mode not in MODES:
        raise BatchingError(f"{where}: mode={mode!r} 不在受控词表 {list(MODES)} 内")

    parallel = _optional_text(raw.get("parallel"), field="parallel", where=where, limit=32)
    if parallel is not None and parallel not in PARALLEL_VALUES:
        raise BatchingError(f"{where}: parallel={parallel!r} 不在受控词表 {list(PARALLEL_VALUES)} 内")

    source_url = _text(raw["source_url"], field="source_url", where=where, limit=300)
    if not source_url.startswith(_OFFICIAL_URL_PREFIX):
        raise BatchingError(f"{where}: source_url 必须是 MVTec 官方页面（{_OFFICIAL_URL_PREFIX}…）")

    example = _optional_text(raw.get("example"), field="example", where=where, limit=300)
    if example is not None and "\n" in example:
        raise BatchingError(f"{where}: example 必须是单行 HDevelop 调用")
    example_source = _optional_text(
        raw.get("example_source"), field="example_source", where=where, limit=300
    )
    if example_source is not None:
        if not example_source.startswith(_OFFICIAL_URL_PREFIX):
            raise BatchingError(f"{where}: example_source 必须是 MVTec 官方页面")
        if example is None:
            raise BatchingError(f"{where}: 给了 example_source 却没有 example，案例来源无处可指")

    return BatchingRecord(
        operator=operator,
        halcon_version=version,
        mode=mode,
        benefit=_text(raw["benefit"], field="benefit", where=where, limit=_SHORT_TEXT_LIMIT),
        source_url=source_url,
        source_section=_text(
            raw["source_section"], field="source_section", where=where, limit=_SHORT_TEXT_LIMIT
        ),
        input_rule=_optional_text(
            raw.get("input_rule"), field="input_rule", where=where, limit=_LONG_TEXT_LIMIT
        ),
        output_rule=_optional_text(
            raw.get("output_rule"), field="output_rule", where=where, limit=_LONG_TEXT_LIMIT
        ),
        parallel=parallel,
        limits=_optional_text(raw.get("limits"), field="limits", where=where, limit=_LONG_TEXT_LIMIT),
        example=example,
        example_source=example_source,
    )


def read_manifest(source_dir: Path) -> dict[str, Any] | None:
    """读取并校验冻结的分片清单；不存在返回 ``None``（合成测试树常见）。

    校验目标：12 片、算子名全局唯一且按名字排序、每片文件真实存在、片间非重叠。
    清单是研究范围的唯一权威，任何不自洽都让构建失败，避免「看上去覆盖了」。
    """
    path = Path(source_dir) / MANIFEST_NAME
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BatchingError(f"无法解析分片清单 {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise BatchingError(f"分片清单格式非法（不是 JSON 对象）: {path}")
    if raw.get("schema_version") != BATCHING_SCHEMA_VERSION:
        raise BatchingError(
            f"分片清单 schema_version 不匹配: 期望 {BATCHING_SCHEMA_VERSION}，"
            f"实际 {raw.get('schema_version')!r}"
        )
    if raw.get("halcon_version") != "24.11":
        raise BatchingError(f"分片清单 halcon_version 必须是 24.11，实际 {raw.get('halcon_version')!r}")
    shards = raw.get("shards")
    if not isinstance(shards, list) or len(shards) != 12:
        raise BatchingError("分片清单必须恰好包含 12 个分片")
    seen: dict[str, str] = {}
    previous = ""
    for index, shard in enumerate(shards, start=1):
        if not isinstance(shard, dict):
            raise BatchingError(f"分片清单第 {index} 项不是对象")
        shard_id = shard.get("id")
        expected_id = f"shard-{index:02d}"
        if shard_id != expected_id:
            raise BatchingError(f"分片清单第 {index} 项 id 应为 {expected_id}，实际 {shard_id!r}")
        if shard.get("file") != f"{SHARDS_DIRNAME}/{expected_id}.jsonl":
            raise BatchingError(f"{expected_id}: file 必须是 {SHARDS_DIRNAME}/{expected_id}.jsonl")
        operators = shard.get("operators")
        if not isinstance(operators, list) or not operators:
            raise BatchingError(f"{expected_id}: operators 必须是非空数组")
        for name in operators:
            if not isinstance(name, str) or not _OPERATOR_RE.match(name):
                raise BatchingError(f"{expected_id}: 非法算子名 {name!r}")
            if name in seen:
                raise BatchingError(f"算子 {name} 同时出现在 {seen[name]} 与 {expected_id}")
            if name < previous:
                raise BatchingError(f"{expected_id}: 算子名必须全局升序；{name} 出现在 {previous} 之后")
            previous = name
            seen[name] = expected_id
        if not (Path(source_dir) / str(shard["file"])).is_file():
            raise BatchingError(f"{expected_id}: 缺少分片文件 {shard['file']}")
    return raw


def _iter_jsonl(path: Path) -> list[tuple[int, object]]:
    rows: list[tuple[int, object]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BatchingError(f"无法读取策编文件 {path}: {exc}") from exc
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        # ``#`` 开头是分片文件的说明行（研究范围、待办），不属于数据。
        if not stripped or stripped.startswith("#"):
            continue
        try:
            rows.append((lineno, json.loads(stripped)))
        except ValueError as exc:
            raise BatchingError(f"{path.name}:{lineno}: JSON 解析失败: {exc}") from exc
    return rows


@dataclass(frozen=True)
class ShardCoverage:
    """单个分片的覆盖对账结果（Issue #31）。

    ``recorded`` 与 ``total`` 的差就是「本片查过但没有批处理依据」的算子数——
    这是**研究覆盖**的度量，不是「算子不支持批处理」的结论：没有记录只表示策编
    源没有该算子的批处理事实，`get_operator` 仍照常返回官方签名。
    """

    shard_id: str
    total: int
    recorded: int

    @property
    def unrecorded(self) -> int:
        return self.total - self.recorded


@dataclass(frozen=True)
class CoverageReport:
    """12 分片集合对账结果：无缺片、无重叠、无重复名、无清单外登记。"""

    operator_count: int
    recorded_count: int
    shards: tuple[ShardCoverage, ...]
    unrecorded: tuple[str, ...]

    @property
    def unrecorded_count(self) -> int:
        return len(self.unrecorded)


def audit_coverage(source_dir: Path) -> CoverageReport:
    """把 12 个分片的策编记录与冻结清单做集合对账（Issue #31）。

    复用 :func:`load_batching` 的校验（重复名、越片、清单外名字都会抛
    :class:`BatchingError`），因此本函数只在**结构自洽**的前提下统计覆盖。
    没有清单时无法对账，抛 :class:`BatchingError`：覆盖结论必须挂在冻结清单上，
    不能凭空得出。
    """
    source_dir = Path(source_dir)
    manifest = read_manifest(source_dir)
    if manifest is None:
        raise BatchingError(f"{source_dir} 没有冻结分片清单，无法做覆盖对账")
    records = load_batching(source_dir)
    recorded = {record.operator for record in records}
    shards: list[ShardCoverage] = []
    unrecorded: list[str] = []
    for shard in manifest["shards"]:
        names = list(shard["operators"])
        hit = sum(1 for name in names if name in recorded)
        shards.append(ShardCoverage(shard_id=str(shard["id"]), total=len(names), recorded=hit))
        unrecorded.extend(name for name in names if name not in recorded)
    return CoverageReport(
        operator_count=sum(item.total for item in shards),
        recorded_count=len(recorded),
        shards=tuple(shards),
        unrecorded=tuple(unrecorded),
    )


def load_batching(source_dir: Path) -> list[BatchingRecord]:
    """载入并校验全部策编记录（按算子名排序，重复名视为错误）。

    ``source_dir`` 不存在或没有任何分片文件时返回空列表：这表示「本安装没有策编
    知识」，不是失败——`get_operator` 会照常给签名，只是不带 ``batching``。
    """
    source_dir = Path(source_dir)
    if not source_dir.is_dir():
        return []
    manifest = read_manifest(source_dir)
    ownership: dict[str, str] = {}
    if manifest is not None:
        for shard in manifest["shards"]:
            for name in shard["operators"]:
                ownership[name] = shard["id"]

    shard_files = sorted((source_dir / SHARDS_DIRNAME).glob("*.jsonl"))
    records: dict[str, BatchingRecord] = {}
    for path in shard_files:
        shard_id = path.stem
        if manifest is not None and shard_id not in {shard["id"] for shard in manifest["shards"]}:
            raise BatchingError(f"{path.name}: 清单里没有分片 {shard_id}；新增分片必须先更新清单")
        for lineno, raw in _iter_jsonl(path):
            where = f"{path.name}:{lineno}"
            record = parse_record(raw, where=where)
            owner = ownership.get(record.operator)
            if manifest is not None and owner is None:
                raise BatchingError(
                    f"{where}: 算子 {record.operator} 不在冻结清单内；"
                    "新算子必须先由清单维护者纳入某个分片"
                )
            if manifest is not None and owner != shard_id:
                raise BatchingError(
                    f"{where}: 算子 {record.operator} 属于 {owner}，不得登记在 {shard_id}"
                )
            if record.operator in records:
                raise BatchingError(
                    f"{where}: 算子 {record.operator} 重复登记"
                    f"（已在 {records[record.operator].halcon_version} 的记录中出现）"
                )
            records[record.operator] = record
    return [records[name] for name in sorted(records)]


__all__ = [
    "BATCHING_SCHEMA_VERSION",
    "MANIFEST_NAME",
    "MODES",
    "PARALLEL_VALUES",
    "SHARDS_DIRNAME",
    "BatchingError",
    "BatchingRecord",
    "CoverageReport",
    "ShardCoverage",
    "audit_coverage",
    "batching_source_dir",
    "default_batching_root",
    "load_batching",
    "parse_record",
    "read_manifest",
    "repo_root",
]
