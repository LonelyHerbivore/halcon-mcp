"""共享索引的版本化发布（M4）。

为什么不能直接替换 ``knowledge.db``
----------------------------------
在 Windows 上，只要有任何读者以 SQLite 连接打开着数据库文件，该文件就**不能被
重命名、删除或 ``os.replace`` 覆盖**（本机实测报 WinError 32/5）。也就是说
"离线建好新库 → 原子替换旧库"在并发只读客户端存在时必然失败。

发布策略（指针切换）
--------------------
1. 新库先建在 ``<data>/.build-*`` 临时文件里，写完并 ``PRAGMA integrity_check``
   通过；
2. 把它移动到 ``<data>/versions/knowledge-<时间戳>-<sha前8位>.db``——这是一次
   纯新增，不触碰旧文件，因此已有读者不受影响；
3. 原子替换指针文件 ``<data>/current.json``（只是几百字节的普通 JSON，没有
   任何进程长期打开它）；
4. 读者每次**新建**连接时读指针 → 打开对应版本。已连接的读者继续用旧版本的
   文件句柄，Windows 允许，直到它自己关闭。

因此更新对正在查询的客户端是"不中断"的：它们要么读完旧版本，要么在新连接时
看到新版本。第 3 步失败时删除第 2 步新增的版本文件，指针仍指旧版本，索引完好
（回滚）。旧版本清理只删未被占用的文件，被占用的保留并报告。

所有路径都限制在 ``<data>`` 之内，指针里的相对路径不得逃逸（防篡改指针）。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

POINTER_NAME = "current.json"
VERSIONS_DIRNAME = "versions"
LEGACY_DBNAME = "knowledge.db"
DEFAULT_KEEP_VERSIONS = 2
# 临时文件静置多久才算「上次崩掉留下的残渣」。太短会误删并发更新的工作表。
STALE_AGE_SECONDS = 600.0
_POINTER_FORMAT = 1
_TEMP_PREFIXES = (".build-", "knowledge.db.build", ".tmp-")
# 临时文件名里的 PID：`.build-<pid>-<ns>.db` / `.tmp-<pid>-<ns>.json`。
_TEMP_PID_RE = re.compile(r"^\.(?:build|tmp)-(\d+)-")


class PublishError(Exception):
    """索引发布失败（指针损坏、写入失败、路径越界等）。"""


@dataclass(frozen=True)
class IndexPointer:
    """``current.json`` 的内容：当前生效的索引版本。"""

    db_file: str
    schema_version: int
    halcon_version: str
    built_at: str
    sha256: str
    size: int
    counts: dict[str, int] = field(default_factory=dict)
    published_at: str = ""
    # 内容指纹：源文件集合（kind/path/sha256）的摘要，与 built_at 无关。
    # 重复更新时用它判定「内容没变」，从而不制造新版本。
    content_sha: str = ""
    format: int = _POINTER_FORMAT

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


@dataclass(frozen=True)
class PublishResult:
    db_path: Path
    pointer_path: Path
    sha256: str
    size: int
    kept_versions: tuple[Path, ...] = ()
    removed_versions: tuple[Path, ...] = ()
    skipped_versions: tuple[Path, ...] = ()
    # 尝试清理但删不掉的临时文件（仍被进程占用）。
    stale_leftovers: tuple[Path, ...] = ()
    # False 表示内容未变、沿用了已有版本（幂等路径，没有新增版本文件）。
    new_version: bool = True


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pointer_path(data_dir: Path) -> Path:
    return data_dir / POINTER_NAME


def versions_dir(data_dir: Path) -> Path:
    return data_dir / VERSIONS_DIRNAME


def read_pointer(data_dir: Path) -> IndexPointer | None:
    """读取指针；不存在返回 ``None``，内容不可用抛 :class:`PublishError`。

    指针损坏不能静默退回旧 ``knowledge.db``：那会让管理员以为更新成功、
    实际仍在读上一版。必须明确报错并提示重建。
    """
    path = pointer_path(data_dir)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        # ValueError 覆盖 json.JSONDecodeError 与 UnicodeDecodeError：指针被截断成
        # 非 UTF-8 字节时也必须走结构化错误，否则 CLI/serve 会打印堆栈或直接崩溃。
        raise PublishError(f"索引指针不可读: {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise PublishError(f"索引指针格式非法（不是 JSON 对象）: {path}")
    db_file = raw.get("db_file")
    if not isinstance(db_file, str) or not db_file.strip():
        raise PublishError(f"索引指针缺少 db_file: {path}")
    counts_raw = raw.get("counts")
    counts: dict[str, int] = {}
    if isinstance(counts_raw, dict):
        for key, value in counts_raw.items():
            if isinstance(value, int):
                counts[str(key)] = value
    try:
        return IndexPointer(
            db_file=db_file,
            schema_version=int(raw.get("schema_version") or 0),
            halcon_version=str(raw.get("halcon_version") or ""),
            built_at=str(raw.get("built_at") or ""),
            sha256=str(raw.get("sha256") or ""),
            size=int(raw.get("size") or 0),
            counts=counts,
            published_at=str(raw.get("published_at") or ""),
            content_sha=str(raw.get("content_sha") or ""),
            format=int(raw.get("format") or _POINTER_FORMAT),
        )
    except (TypeError, ValueError) as exc:
        raise PublishError(f"索引指针字段非法: {path}: {exc}") from exc


def _safe_member(data_dir: Path, relative: str) -> Path:
    """把指针里的相对路径解析为 data 目录内的绝对路径（拒绝穿越/绝对路径）。"""
    candidate = Path(relative)
    if candidate.is_absolute() or candidate.drive or candidate.root:
        raise PublishError(f"索引指针包含绝对路径，已拒绝: {relative}")
    if ".." in candidate.parts:
        raise PublishError(f"索引指针包含上级目录引用，已拒绝: {relative}")
    resolved = (data_dir / candidate).resolve()
    try:
        resolved.relative_to(data_dir.resolve())
    except ValueError as exc:
        raise PublishError(f"索引指针指向数据目录之外: {relative}") from exc
    return resolved


def resolve_db_path(db_path: Path) -> Path:
    """把"当前索引入口"解析为实际数据库文件。

    优先使用 ``current.json`` 指针；没有指针时退回 M1-M3 的单一
    ``knowledge.db``，保证旧安装目录仍可读。两者都没有则抛
    :class:`~halcon_mcp.knowledge.schema.KnowledgeError`。
    """
    from halcon_mcp.knowledge.schema import KnowledgeError

    data_dir = db_path.parent
    try:
        pointer = read_pointer(data_dir)
        if pointer is not None:
            target = _safe_member(data_dir, pointer.db_file)
            if not target.is_file():
                raise KnowledgeError(
                    f"索引指针指向的数据库不存在: {target}。"
                    "请以管理员身份重新运行 `halcon-mcp index update`。"
                )
            return target
    except PublishError as exc:
        raise KnowledgeError(str(exc)) from exc
    if db_path.is_file():
        return db_path
    raise KnowledgeError(f"知识库不存在: {db_path}")


def write_pointer(data_dir: Path, pointer: IndexPointer) -> Path:
    """原子写入指针（临时文件 + ``os.replace``）。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    target = pointer_path(data_dir)
    temp = data_dir / f".tmp-{os.getpid()}-{time.time_ns()}.json"
    try:
        temp.write_text(pointer.to_json(), encoding="utf-8")
        os.replace(temp, target)
    finally:
        with contextlib.suppress(OSError):
            temp.unlink()
    return target


def _discard(path: Path) -> bool:
    """尽力删除；被读者占用时返回 False（不抛异常）。"""
    try:
        path.unlink()
    except OSError:
        return False
    return True


def _pid_is_alive(pid: int) -> bool | None:
    """判断进程是否仍存活；无法判断时返回 ``None``（调用方按保守策略处理）。

    不能用 ``os.kill(pid, 0)``：Windows 上 CPython 把它实现为
    ``TerminateProcess``，sig=0 会**真的结束**目标进程。
    """
    if pid <= 0:
        return None
    if os.name != "nt":  # pragma: no cover - 项目仅发行 Windows，保留可移植回退
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return None
        return True
    try:
        import ctypes

        process_query_limited_information = 0x1000
        error_invalid_parameter = 87
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if handle:
            kernel32.CloseHandle(handle)
            return True
        # ERROR_INVALID_PARAMETER(87) ⇒ 进程不存在；其余（如 ERROR_ACCESS_DENIED，
        # 存在但无权查询）一律按存活处理——宁可不删，也不误删别人的工作文件。
        return ctypes.get_last_error() != error_invalid_parameter
    except Exception:  # pragma: no cover - ctypes 不可用
        return None


def cleanup_stale_temp_files(
    data_dir: Path, *, keep: Path | None = None, min_age_seconds: float = STALE_AGE_SECONDS
) -> tuple[Path, ...]:
    """清理上次异常退出留下的 ``.build-*`` / ``.tmp-*`` 临时文件。

    只删未被占用**且**已静置 ``min_age_seconds`` 的文件：并发运行的另一次
    ``index update`` 正在写的临时库不能被误删。删不掉的（仍被进程打开）保留
    并原样返回给调用方报告。只扫描 ``data_dir`` 顶层，不递归，不碰 ``versions``。

    文件名带创建者 PID（``.build-<pid>-<ns>.db``）。``index cleanup`` 用
    ``min_age_seconds=0`` 立即清理，此时若另一个 ``index update`` 正在写临时库，
    单靠静置时长会误删它的工作文件（M4 遗留竞态）。因此只要文件名里的 PID
    仍存活就跳过，不受静置时长影响；PID 无法判定时退回静置时长判断。
    """
    if not data_dir.is_dir():
        return ()
    cutoff = time.time() - max(0.0, min_age_seconds)
    leftovers: list[Path] = []
    for entry in sorted(data_dir.iterdir()):
        if entry == keep or not entry.is_file():
            continue
        if not entry.name.startswith(_TEMP_PREFIXES):
            continue
        match = _TEMP_PID_RE.match(entry.name)
        alive = _pid_is_alive(int(match.group(1))) if match else None
        if alive is True:
            # 归属进程仍在跑（可能是并发的 index update），绝不删。
            continue
        try:
            if entry.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        if not _discard(entry):
            leftovers.append(entry)
    return tuple(leftovers)


def _current_version_file(data_dir: Path) -> Path | None:
    try:
        pointer = read_pointer(data_dir)
    except PublishError:
        return None
    if pointer is None:
        return None
    try:
        return _safe_member(data_dir, pointer.db_file)
    except PublishError:
        return None


def cleanup_old_versions(
    data_dir: Path, *, keep: int = 1
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """删除当前版本与最近 ``keep-1`` 个之外的版本；返回 (已删, 被占用未删)。

    被并发读者打开的文件删不掉（Windows），保留并报告，下次再试——绝不为了
    清理去强制删除或杀掉客户端。
    """
    current = _current_version_file(data_dir)
    if current is None:
        return ((), ())
    _, removed, skipped = _prune_versions(data_dir, current, keep)
    return (removed, skipped)


def _prune_versions(
    data_dir: Path, current: Path, keep: int
) -> tuple[tuple[Path, ...], tuple[Path, ...], tuple[Path, ...]]:
    """保留当前版本与最近的 ``keep-1`` 个旧版本；被占用的旧版本不删。"""
    directory = versions_dir(data_dir)
    if not directory.is_dir():
        return ((), (), ())
    # 统一解析成绝对路径再比较：data_dir 可能是相对路径（CLI --home 相对目录），
    # 直接比较 Path 会把「当前版本」误判成普通旧版本并删掉。
    #
    # 同时保护「指针此刻指向的版本」：两次并发 `index update` 时，先发布者的
    # 清理看不到后发布者的指针切换，若只保护自己的 target，在 keep=1 时会删掉
    # 对方刚被指针指向的版本，导致指针指向不存在的文件。
    protected = {current.resolve()}
    kept = [current]
    live = _current_version_file(data_dir)
    if live is not None and live.resolve() not in protected:
        protected.add(live.resolve())
        kept.append(live)
    candidates: list[Path] = []
    stamps: dict[str, float] = {}
    for path in directory.glob("knowledge-*.db"):
        if path.resolve() in protected:
            continue
        try:
            stamps[path.name] = path.stat().st_mtime
        except OSError:
            # 并发的另一次 cleanup 已删掉它：跳过即可，不该因此让本次发布报错。
            continue
        candidates.append(path)
    candidates.sort(key=lambda path: (stamps[path.name], path.name), reverse=True)
    removed: list[Path] = []
    skipped: list[Path] = []
    for index, path in enumerate(candidates):
        if index < max(0, keep - 1):
            kept.append(path)
            continue
        if _discard(path):
            removed.append(path)
        else:
            # 仍被并发读者打开：保留，下次更新会再尝试。
            skipped.append(path)
    return (tuple(kept), tuple(removed), tuple(skipped))


def publish_version(
    temp_db: Path,
    data_dir: Path,
    *,
    schema_version: int,
    halcon_version: str,
    built_at: str,
    counts: dict[str, int],
    content_sha: str = "",
    keep: int = DEFAULT_KEEP_VERSIONS,
) -> PublishResult:
    """把校验通过的临时库发布为新版本并原子切换指针。

    幂等：若 ``content_sha`` 与当前指针相同（源文件集合未变），不新增版本文件，
    直接丢弃临时库并沿用现有指针——重复执行 ``index update`` 不会堆积版本，
    ``built_at`` 也不会无意义地漂移。

    失败语义：任何一步失败都保证旧指针仍指向旧版本（索引可用），新增文件被
    尽力删除；调用方会收到 :class:`PublishError`。
    """
    data_dir = Path(data_dir)
    versions = versions_dir(data_dir)
    try:
        versions.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        # versions/ 被同名文件占用、无写权限或磁盘满：同样必须是结构化错误，
        # 调用方（CLI / build_index）只认识 PublishError。
        raise PublishError(
            f"无法创建版本目录 {versions}: {exc}。旧索引保持不变；"
            "请检查数据目录写权限与磁盘空间。"
        ) from exc
    digest = _sha256_file(temp_db)
    size = temp_db.stat().st_size
    if content_sha:
        try:
            current = read_pointer(data_dir)
        except PublishError:
            current = None
        if current is not None and current.content_sha == content_sha:
            try:
                existing = _safe_member(data_dir, current.db_file)
            except PublishError:
                existing = None
            # 内容未变也不能盲目沿用：版本文件可能被截断/篡改（复制中断、手工
            # 覆盖）。只有实际字节与指针记录的 sha256 一致时才算可复用，否则
            # 落到下面重新发布，让 `index update` 能自愈。
            if (
                existing is not None
                and existing.is_file()
                and existing.stat().st_size == current.size
                and _sha256_file(existing) == current.sha256
            ):
                _discard(temp_db)
                return PublishResult(
                    db_path=existing,
                    pointer_path=pointer_path(data_dir),
                    sha256=current.sha256,
                    size=current.size,
                    kept_versions=(existing,),
                    new_version=False,
                )

    stamp = time.strftime("%Y%m%dT%H%M%S")
    target = versions / f"knowledge-{stamp}-{digest[:8]}.db"
    if target.exists() and _sha256_file(target) == digest:
        # 同一秒重复发布同一内容：直接复用，保证幂等
        _discard(temp_db)
    else:
        # 目标名冲突但内容不同（或已有文件损坏）时同样走 os.replace 覆盖；
        # 正被读者打开时 Windows 会拒绝，此时旧索引仍完好，报结构化错误。
        try:
            os.replace(temp_db, target)
        except OSError as exc:
            raise PublishError(
                f"无法写入新索引版本 {target}: {exc}。旧索引保持不变；"
                "请检查数据目录写权限与磁盘空间。"
            ) from exc

    pointer = IndexPointer(
        db_file=target.relative_to(data_dir).as_posix(),
        schema_version=schema_version,
        halcon_version=halcon_version,
        built_at=built_at,
        sha256=digest,
        size=size,
        counts=counts,
        published_at=_now(),
        content_sha=content_sha,
    )
    try:
        path = write_pointer(data_dir, pointer)
    except OSError as exc:
        # 回滚：新版本文件没有生效，删掉它，指针仍指旧版本。
        _discard(target)
        raise PublishError(
            f"无法切换索引指针 {pointer_path(data_dir)}: {exc}。"
            "旧索引保持不变（新版本文件已回滚）。"
        ) from exc

    kept, removed, skipped = _prune_versions(data_dir, target, keep)
    stale_left = cleanup_stale_temp_files(data_dir)
    return PublishResult(
        db_path=target,
        pointer_path=path,
        sha256=digest,
        size=size,
        kept_versions=kept,
        removed_versions=removed,
        skipped_versions=skipped,
        stale_leftovers=stale_left,
    )


def index_status(data_dir: Path) -> dict[str, object]:
    """只读诊断：指针、版本清单、遗留临时文件。

    供 ``doctor`` / ``index verify`` 输出「显式状态」，让管理员能看到当前生效
    版本、可用旧版本以及需要清理的残渣。
    """
    report: dict[str, object] = {
        "data_dir": str(data_dir),
        "pointer_file": str(pointer_path(data_dir)),
        "pointer_exists": pointer_path(data_dir).is_file(),
    }
    try:
        pointer = read_pointer(data_dir)
    except PublishError as exc:
        report["pointer_error"] = str(exc)
        pointer = None
    if pointer is not None:
        report["pointer"] = asdict(pointer)
        try:
            target = _safe_member(data_dir, pointer.db_file)
            report["db_file"] = str(target)
            report["db_exists"] = target.is_file()
            if target.is_file():
                report["db_bytes"] = target.stat().st_size
                report["sha256_matches"] = _sha256_file(target) == pointer.sha256
        except PublishError as exc:
            report["pointer_error"] = str(exc)
    directory = versions_dir(data_dir)
    report["versions"] = (
        sorted(path.name for path in directory.glob("knowledge-*.db"))
        if directory.is_dir()
        else []
    )
    report["legacy_db_exists"] = (data_dir / LEGACY_DBNAME).is_file()
    report["stale_temp_files"] = (
        sorted(
            path.name
            for path in data_dir.iterdir()
            if path.is_file() and path.name.startswith(_TEMP_PREFIXES)
        )
        if data_dir.is_dir()
        else []
    )
    return report


__all__ = [
    "IndexPointer",
    "PublishError",
    "PublishResult",
    "cleanup_stale_temp_files",
    "index_status",
    "pointer_path",
    "publish_version",
    "read_pointer",
    "resolve_db_path",
    "versions_dir",
    "write_pointer",
]
