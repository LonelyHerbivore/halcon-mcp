"""M8：HDevEngine 能力与失败归因探针（纯逻辑 + 需要 ``halcon`` 两个层次）。

本模块只服务**可行性探针**，不是执行服务：

- 纯逻辑部分（:class:`ProbeResult`、:func:`classify_failure`、状态纪律）不导入
  ``halcon``，因此可以在知识 MCP 的普通虚拟环境里被 pytest 覆盖；
- 真正调用 HALCON 的函数在函数体内 ``import halcon``，缺包时抛
  :class:`ProbeUnavailable`，由调用方记 SKIP，绝不伪造 PASS。

探测到的事实全部以「本机实测 + 证据字段」形式返回，报告里不得出现没有证据的
能力声明（见 ``docs/decisions.md`` 的验证纪律）。
"""

from __future__ import annotations

import contextlib
import importlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from halcon_mcp.runtime.contract import classify_runtime_error, runtime_error_code

# 四种结论必须严格区分：SKIP 是「本机没有条件验证」，UNVERIFIED 是
# 「验证方法存在但本次未取得证据」，二者都不能计为通过。
PASS = "PASS"
FAIL = "FAIL"
SKIP = "SKIP"
UNVERIFIED = "UNVERIFIED"

STATUSES = (PASS, FAIL, SKIP, UNVERIFIED)

# 失败归因分类。每条都对应一个可复现的触发方式，报告里逐条给证据。
KIND_PACKAGE_MISSING = "package_missing"
KIND_LIBRARY_MISSING = "library_missing"
KIND_VERSION_MISMATCH = "version_mismatch"
KIND_LICENSE = "license"
KIND_PROGRAM_MISSING = "program_missing"
KIND_PROGRAM_FORMAT = "program_format"
KIND_VARIABLE_NOT_FOUND = "variable_not_found"
KIND_PARAM_NOT_FOUND = "param_not_found"
KIND_INPUT_NOT_INITIALIZED = "input_not_initialized"
KIND_OPERATOR_PARAM = "operator_param"
KIND_DEV_OPERATOR = "dev_operator"
KIND_NATIVE_CRASH = "native_crash"
KIND_UNKNOWN = "unknown"


class ProbeUnavailable(RuntimeError):
    """本机缺少探针所需条件（无 ``halcon`` 包 / 无安装 / 无样例图）。

    调用方必须把它转成 SKIP，不得转成 PASS。
    """


@dataclass(frozen=True)
class ProbeResult:
    """一条探测结论。``evidence`` 里放真实类型/值/异常，供报告直接引用。"""

    name: str
    status: str
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"未知状态: {self.status!r}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "evidence": self.evidence,
        }


def _text(exc: BaseException) -> str:
    return f"{type(exc).__module__}.{type(exc).__name__}: {exc}"


def classify_failure(exc: BaseException) -> tuple[str, str]:
    """把真实异常映射成稳定归因，返回 ``(kind, 说明)``。

    只依据异常类型名、``error_code`` 与消息文本——不做任何 HALCON 调用，
    因此可以用伪造异常对象做单测。归因规则全部来自本机实测（2026-10-24）。
    """
    name = type(exc).__name__
    message = str(exc)
    code = runtime_error_code(exc)

    if isinstance(exc, ModuleNotFoundError):
        return classify_runtime_error(exc)
    if name == "HError" and "Unable to find any HALCON library" in message:
        return KIND_LIBRARY_MISSING, "绑定已安装但 PATH 中没有 HALCON DLL"
    if "Incompatible HALCON library versions" in message:
        return KIND_VERSION_MISMATCH, "绑定版本与 HALCON 库版本不匹配"
    # 授权检查放在类型判断之前：真实授权错误既可能是 HOperatorError（算子层），
    # 也可能是 HDevEngineError（引擎初始化），两者共用 HALCON 错误码 2106。
    if "license" in message.lower() or (isinstance(code, int) and code == 2106):
        return KIND_LICENSE, "HALCON 授权不可用"
    if name not in {"HDevEngineError", "HOperatorError", "HError"}:
        if name == "OSError" and "access violation" in message:
            return KIND_NATIVE_CRASH, "原生层崩溃（读取未初始化/已释放的 iconic 变量）"
        return KIND_UNKNOWN, f"未归类的异常: {_text(exc)}"
    if isinstance(code, int) and code == 21060:
        return KIND_INPUT_NOT_INITIALIZED, "输入 iconic 参数未赋值就执行"
    if "not a valid XML file" in message:
        return KIND_PROGRAM_FORMAT, "文件不是合法的 HDevelop XML"
    if "Unable to open file" in message or "for reading" in message:
        return KIND_PROGRAM_MISSING, "HDevelop 程序文件不存在或不可读"
    if "no ctrl variable with name" in message or "no iconic variable with name" in message:
        return KIND_VARIABLE_NOT_FOUND, "按名称读取的变量在执行后不存在"
    if "unknown control input parameter" in message or (
        "unknown control output parameter" in message
    ):
        return KIND_PARAM_NOT_FOUND, "Procedure 接口里没有该参数名"
    if "No external procedure" in message or "No local procedure" in message:
        return KIND_PARAM_NOT_FOUND, "按名称加载的 procedure 不存在"
    if "index of iconic variable out of range" in message or (
        "index of control variable out of range" in message
    ):
        return KIND_VARIABLE_NOT_FOUND, "按序号读取超出实际变量个数"
    if "User defined error during execution" in message and "dev_" in message:
        return KIND_DEV_OPERATOR, "dev_* 在 HDevEngine 下的替代实现失败"
    if isinstance(code, int) and (1200 <= code < 1400 or code == 3022):
        return KIND_OPERATOR_PARAM, "HALCON 算子参数类型/取值错误"
    return KIND_UNKNOWN, f"未归类的 HDevEngine 异常: {_text(exc)}"


def require_binding() -> Any:
    """返回已导入的 ``halcon`` 模块；不可用时抛 :class:`ProbeUnavailable`。"""
    try:
        return importlib.import_module("halcon")
    except Exception as exc:  # 缺包与"装了但 DLL 找不到"都要显式区分
        kind, detail = classify_failure(exc)
        raise ProbeUnavailable(f"{kind}: {detail}") from exc


def binding_info() -> dict[str, Any]:
    """报告绑定与运行环境的真实版本事实，不猜。"""
    info: dict[str, Any] = {"python": _python_version()}
    try:
        ha = require_binding()
    except ProbeUnavailable as exc:
        info.update({"available": False, "reason": str(exc)})
        return info
    info["available"] = True
    info["module_file"] = getattr(ha, "__file__", "")
    try:
        meta = importlib.import_module("halcon.meta")
        info["package_halcon_version"] = getattr(meta, "halcon_version", None)
        info["package_compat_version"] = getattr(meta, "halcon_compat_version", None)
    except Exception as exc:
        info["package_meta_error"] = _text(exc)
    for key, system_name in (
        ("runtime_version", "version"),
        ("runtime_file_version", "file_version"),
        ("halcon_dir", "halcon_dir"),
        ("edition", "edition"),
        ("license", "license"),
    ):
        try:
            info[key] = ha.get_system_s(system_name)
        except Exception as exc:
            info[key] = f"<error: {classify_failure(exc)[0]}>"
    return info


def _python_version() -> str:
    import sys

    return sys.version.split()[0]


# ---------------------------------------------------------------------------
# 探针用 HDevelop 资产：由 M7 生成器产出，保证是可严格加载的 XML
# ---------------------------------------------------------------------------

COIN_PROCEDURE_NAME = "m8_coin_stats"


def write_probe_sources(target_dir: Path) -> dict[str, Path]:
    """在 ``target_dir`` 写入探针用 ``.hdvp`` 与 driver ``.hdev``。

    复用 M7 的生成器而不是手写 XML：探针同时充当「生成物能被 HDevEngine 加载」
    的额外证据。``.hdvp`` 的 procedure 名与文件名一致（M7 实测的外部调用规则）。
    """
    from halcon_mcp.writers.hdevelop import (
        BodyItem,
        Parameter,
        ProcedureSpec,
        render_procedure,
        render_program,
        write_source,
    )

    target_dir.mkdir(parents=True, exist_ok=True)
    spec = ProcedureSpec(
        name=COIN_PROCEDURE_NAME,
        parameters=(
            Parameter("Image", "iconic", "in"),
            Parameter("MinArea", "ctrl", "in"),
            Parameter("Offset", "ctrl", "in"),
            Parameter("Coins", "iconic", "out"),
            Parameter("Count", "ctrl", "out"),
            Parameter("Areas", "ctrl", "out"),
        ),
        body=(
            BodyItem("comment", "M8 探针：Image 输入 + 控制输入 -> Region/数值输出"),
            BodyItem("statement", "mean_image (Image, MeanImage, 51, 51)"),
            BodyItem(
                "statement",
                "dyn_threshold (Image, MeanImage, RegionDyn, Offset, 'dark')",
            ),
            BodyItem("statement", "closing_circle (RegionDyn, RegionClosed, 2.0)"),
            BodyItem("statement", "fill_up (RegionClosed, RegionFilled)"),
            BodyItem("statement", "opening_circle (RegionFilled, RegionOpened, 1.0)"),
            BodyItem("statement", "connection (RegionOpened, ConnectedRegions)"),
            BodyItem(
                "statement",
                "select_shape (ConnectedRegions, Coins, 'area', 'and', "
                "MinArea, 1800)",
            ),
            BodyItem("statement", "count_obj (Coins, Count)"),
            BodyItem("statement", "area_center (Coins, Areas, Rows, Cols)"),
            BodyItem("statement", "return ()"),
        ),
    )
    procedure_path = write_source(
        target_dir / f"{COIN_PROCEDURE_NAME}.hdvp",
        render_procedure(spec),
        overwrite=True,
    )
    driver_path = write_source(
        target_dir / "m8_driver.hdev",
        render_program(
            statements=("dev_update_off ()", "dev_update_on ()"),
            comments=("M8 driver：只为加载 procedure 提供一个 HDevProgram。",),
        ),
        overwrite=True,
    )
    return {"procedure": procedure_path, "driver": driver_path}


def write_broken_program(target_dir: Path) -> Path:
    """纯文本改名成 ``.hdev``——M7 已证明这必然加载失败，这里用于归因探针。"""
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / "m8_not_xml.hdev"
    path.write_text("read_image (Image, 'x')\n", encoding="utf-8", newline="\n")
    return path


# ---------------------------------------------------------------------------
# 需要 HALCON 的探针
# ---------------------------------------------------------------------------


# 与 ``halcon.hdev_operator.HDevOperatorBase`` 声明的 17 个方法一一对应。
# 任何一项漏实现，基类都会抛 ``not implemented``，被 HALCON 包成 #5，整份
# HDevelop 程序当场失败（D2 实测：官方示例里含 ``dev_clear_window`` 的有 371 个）。
DEV_OPERATOR_NAMES = (
    "dev_clear_window",
    "dev_close_window",
    "dev_disp_text",
    "dev_display",
    "dev_get_window",
    "dev_open_window",
    "dev_set_color",
    "dev_set_colored",
    "dev_set_contour_style",
    "dev_set_draw",
    "dev_set_line_width",
    "dev_set_lut",
    "dev_set_paint",
    "dev_set_part",
    "dev_set_shape",
    "dev_set_window",
    "dev_set_window_extents",
)


# D2 回归样本：全部来自本机 HALCON 官方示例库，均含 ``dev_clear_window``，
# 且不依赖交互式输入（draw_region / read_region / 抓帧）。覆盖一旦不全，
# 第一个 ``dev_clear_window`` 就会以 HALCON error #5 失败。
OFFICIAL_DEV_EXAMPLES = (
    "Develop/dev_clear_window.hdev",
    "Develop/dev_display.hdev",
    "Regions/Creation/gen_random_regions.hdev",
    "Regions/Creation/label_to_region.hdev",
    "Regions/Transformations/background_seg.hdev",
    "Control/stop.hdev",
    "Segmentation/Threshold/threshold.hdev",
    "Graphics/Text/write_string.hdev",
    "Regions/Transformations/closest_point_transform.hdev",
    "Graphics/Text/set_tposition.hdev",
    "Regions/Transformations/expand_region.hdev",
    "Segmentation/Region-Growing/regiongrowing.hdev",
)


class RecordingDevOperators:
    """把 HDevelop 的 ``dev_*`` 映射到"记录 + 不可见窗口"，不冒充图形窗口。

    只有当 HDevEngine 注册了该实现时，``detect_coins.hdev`` 里的
    ``dev_display``/``set_tposition`` 才能执行完；未注册时 ``set_tposition``
    会以 HALCON error 1201 失败（本机实测）。这一点本身就是 M8 的结论之一。
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self._window: Any = None

    def _record(self, name: str, *args: Any) -> None:
        self.calls.append((name, args))

    def dev_clear_window(self) -> None:
        # 不传窗口句柄：HDevelop 语义是"清空活动窗口"。没有活动窗口时只是记录，
        # 绝不能让基类的 not implemented 冒到 HALCON 层变成 #5（D2）。
        self._record("dev_clear_window")

    def dev_open_window(
        self, row: Any, column: Any, width: Any, height: Any, background: Any
    ) -> Any:
        ha = require_binding()

        self._record("dev_open_window", width, height)
        self._window = ha.open_window(
            row=int(row[0]) if isinstance(row, list) else int(row),
            column=int(column[0]) if isinstance(column, list) else int(column),
            width=int(width[0]) if isinstance(width, list) else int(width),
            height=int(height[0]) if isinstance(height, list) else int(height),
            father_window=0,
            mode="invisible",
            machine="",
        )
        return self._window

    def dev_close_window(self) -> None:
        self._record("dev_close_window")

    def dev_set_window(self, _window: Any) -> None:
        self._record("dev_set_window")

    def dev_get_window(self) -> Any:
        self._record("dev_get_window")
        return self._window

    def dev_display(self, obj: Any) -> None:
        ha = require_binding()

        self._record("dev_display", ha.count_obj(obj))

    def dev_disp_text(self, string: Any, *_args: Any) -> None:
        self._record("dev_disp_text", string)

    def dev_set_draw(self, mode: Any) -> None:
        self._record("dev_set_draw", mode)

    def dev_set_contour_style(self, style: Any) -> None:
        self._record("dev_set_contour_style", style)

    def dev_set_shape(self, shape: Any) -> None:
        self._record("dev_set_shape", shape)

    def dev_set_colored(self, num_colors: Any) -> None:
        self._record("dev_set_colored", num_colors)

    def dev_set_color(self, color: Any) -> None:
        self._record("dev_set_color", color)

    def dev_set_lut(self, lut: Any) -> None:
        self._record("dev_set_lut", lut)

    def dev_set_paint(self, mode: Any) -> None:
        self._record("dev_set_paint", mode)

    def dev_set_part(self, *_args: Any) -> None:
        self._record("dev_set_part")

    def dev_set_line_width(self, width: Any) -> None:
        self._record("dev_set_line_width", width)

    def dev_set_window_extents(self, *_args: Any) -> None:
        self._record("dev_set_window_extents")


def _as_scalar(value: Any) -> Any:
    """HALCON Python 绑定把单值 tuple 也返回成 list，探针统一取标量便于比较。"""
    if isinstance(value, list):
        return value[0] if len(value) == 1 else value
    return value


def make_dev_operator_impl(recorder: RecordingDevOperators) -> Any:
    """把 recorder 包成 ``HDevOperatorBase`` 子类实例。

    绑定层按**方法名**回调，所以用一个继承基类的薄壳把 recorder 的静态方法
    挂上去。基类声明的 17 个 ``dev_*`` 必须**全部**覆盖：漏一个就抛
    ``not implemented``，HALCON 包成 #5，整份程序在那一行失败（D2）。
    """
    # mvtec-halcon 只装在独立 Runtime 环境；知识 MCP 的开发环境刻意不含它，
    # 所以静态检查阶段必须容忍这个可选依赖缺失（运行期缺包即 SKIP）。
    from halcon.hdev_operator import HDevOperatorBase  # type: ignore[import-not-found]

    missing = [name for name in DEV_OPERATOR_NAMES if not hasattr(recorder, name)]
    if missing:
        raise TypeError(f"RecordingDevOperators 缺少 dev_* 实现: {missing}")
    return type(
        "_RecordingImpl",
        (HDevOperatorBase,),
        {name: staticmethod(getattr(recorder, name)) for name in DEV_OPERATOR_NAMES},
    )()


def _engine_with_dev_impl(
    recorder: RecordingDevOperators | None = None,
) -> tuple[Any, Any, RecordingDevOperators]:
    """创建 engine 并注册 dev_* 替代实现。"""
    ha = require_binding()

    recorder = recorder if recorder is not None else RecordingDevOperators()
    engine = ha.HDevEngine()
    engine.set_hdev_operator_impl(make_dev_operator_impl(recorder))
    return ha, engine, recorder


def dev_operator_coverage() -> dict[str, Any]:
    """运行期核对：绑定基类声明的 ``dev_*`` 是否被 100% 覆盖。

    这条检查只能在这里做——知识 MCP 的开发环境不装 ``halcon``，纯单测无法
    导入基类。``DEV_OPERATOR_NAMES`` 一旦落后于绑定，就会重现 D2 的 #5。
    """
    # 用 importlib 而不是 import 语句：知识 MCP 的开发环境没有 ``halcon``，
    # 静态检查器对 ``from halcon... import`` 会产生一堆与运行期无关的告警。
    base = importlib.import_module("halcon.hdev_operator").HDevOperatorBase
    declared = sorted(name for name in dir(base) if name.startswith("dev_"))
    implemented = sorted(name for name in dir(RecordingDevOperators) if name.startswith("dev_"))
    missing = sorted(set(declared) - set(implemented))
    unexpected = sorted(set(implemented) - set(declared))
    return {
        "declared": declared,
        "implemented": implemented,
        "missing": missing,
        "unexpected": unexpected,
        "covered": not missing,
        "declared_count": len(declared),
    }


def run_official_examples(
    example_dir: Path, relpaths: tuple[str, ...]
) -> dict[str, Any]:
    """在真实 HALCON 下执行官方示例（含 ``dev_clear_window``），记录 dev 调用。

    返回结构里保留每条失败的错误码与消息——只有「全部成功」才允许说
    「``dev_*`` 覆盖完整」，否则把失败样本原样交出去。
    """
    ha, engine, recorder = _engine_with_dev_impl()
    results: list[dict[str, Any]] = []
    for relpath in relpaths:
        path = example_dir / relpath
        recorder.calls.clear()
        entry: dict[str, Any] = {"file": relpath, "exists": path.is_file()}
        if not path.is_file():
            entry["status"] = "missing"
            results.append(entry)
            continue
        try:
            call = ha.HDevProgramCall(ha.HDevProgram(str(path)))
            call.execute()
        except Exception as exc:
            entry.update(
                status="failed",
                error_code=getattr(exc, "error_code", None),
                error_type=type(exc).__name__,
                message=str(exc).splitlines()[0],
            )
        else:
            entry.update(status="ok", error_code=None)
        entry["dev_calls"] = [name for name, _ in recorder.calls]
        entry["uses_dev_clear_window"] = "dev_clear_window" in entry["dev_calls"]
        results.append(entry)
    with contextlib.suppress(Exception):
        engine.unset_hdev_operator_impl()
    return {
        "example_dir": str(example_dir),
        "results": results,
        "ok_count": sum(1 for r in results if r["status"] == "ok"),
        "failed_count": sum(1 for r in results if r["status"] != "ok"),
        "dev_clear_window_ran": any(r.get("uses_dev_clear_window") for r in results),
    }


def run_path_resolution_probe(
    procedure_dir: Path, program_path: Path, cwd_dir: Path, base_cwd: Path
) -> dict[str, Any]:
    """D1 的可复现边界：相对路径按**进程 CWD** 解析，位置一变就失败。

    四个象限必须分开取证，避免再把「路径不存在」误归因成「相对路径不解析」：

    1. 相对路径 + 文件存在 + CWD 正确 → 成功；
    2. 相对路径 + 文件存在 + CWD 已切换到子目录 → 失败（#4）；
    3. 绝对路径 + 文件存在 + 任意 CWD → 成功；
    4. 路径不存在（相对/绝对）→ 失败（#4），与「相对」无关。

    ``base_cwd`` 必须由调用方显式传入，不能取当前 ``Path.cwd()``：**执行
    ``.hdev`` 会把进程 CWD 改成程序所在目录**（本机实测），若沿用当前 CWD，
    这个探针自己就会被上一个用例带偏。
    """
    ha = require_binding()
    original_cwd = Path.cwd()
    result: dict[str, Any] = {
        "original_cwd": str(original_cwd),
        "base_cwd": str(base_cwd),
        "cwd_drifted_before_probe": str(original_cwd) != str(base_cwd),
        "procedure_dir_abs": str(procedure_dir),
        "program_abs": str(program_path),
        "cwd_dir": str(cwd_dir),
    }

    def attempt(label: str, action: Any) -> None:
        try:
            action()
        except Exception as exc:
            result[label] = {
                "ok": False,
                "kind": classify_failure(exc)[0],
                "error_code": getattr(exc, "error_code", None),
                "message": str(exc).splitlines()[0],
            }
        else:
            result[label] = {"ok": True}
        # 记录的是**这条调用之后**的 CWD，不在这里复位：HALCON 会在执行/装载时
        # 自己改 CWD，若在每组断言之间偷偷复位，就会把「CWD 被带偏」这个
        # D1 的真实根因掩盖掉。
        result[label]["cwd_after"] = str(Path.cwd())

    def load_rel(directory: str) -> None:
        engine = ha.HDevEngine()
        engine.set_procedure_path(directory)
        try:
            ha.HDevProcedure.load_external(COIN_PROCEDURE_NAME)
        finally:
            with contextlib.suppress(Exception):
                engine.unset_hdev_operator_impl()

    def open_rel(path: str) -> None:
        ha.HDevProgram(path)

    def at(label: str, directory: Path, action: Any) -> None:
        """每条用例都显式设定起点目录，避免被上一条的 CWD 漂移污染。"""
        os.chdir(directory)
        attempt(label, action)

    try:
        cwd_dir.mkdir(parents=True, exist_ok=True)
        rel_dir = os.path.relpath(procedure_dir, base_cwd)
        rel_program = os.path.relpath(program_path, base_cwd)
        result["relative_procedure_dir"] = rel_dir
        result["relative_program"] = rel_program

        # 1) 相对路径 + 正确 CWD
        at("relative_at_original_cwd", base_cwd, lambda: load_rel(rel_dir))
        at("relative_program_at_original_cwd", base_cwd, lambda: open_rel(rel_program))
        # 1b) 关键一步：上一条用相对路径装载程序后 CWD 已被 HALCON 改到程序目录，
        # 此时**不复位 CWD** 直接再用相对 procedure 目录加载 → 必然 #4。
        # 这正是 M8 初版把「CWD 被改」误写成「相对路径不可用」的真实触发路径。
        attempt("relative_after_relative_program_load", lambda: load_rel(rel_dir))

        # 2) 切到子目录后，同一相对路径不再成立
        at("relative_after_chdir", cwd_dir, lambda: load_rel(rel_dir))
        at("relative_program_after_chdir", cwd_dir, lambda: open_rel(rel_program))

        # 3) 绝对路径在子目录 CWD 下仍成立
        at("absolute_after_chdir", cwd_dir, lambda: load_rel(str(procedure_dir)))
        at("absolute_program_after_chdir", cwd_dir, lambda: open_rel(str(program_path)))

        # 4) 路径不存在：相对 / 绝对各一条，用来与「相对」区分
        at("missing_dir_relative", base_cwd, lambda: load_rel("tmp/__m8_absent_dir__"))
        at(
            "missing_dir_absolute",
            base_cwd,
            lambda: load_rel(str(base_cwd / "tmp" / "__m8_absent_dir__")),
        )
        at("missing_program_relative", base_cwd, lambda: open_rel("tmp/__m8_absent__.hdev"))
        at(
            "missing_program_absolute",
            base_cwd,
            lambda: open_rel(str(base_cwd / "tmp" / "__m8_absent__.hdev")),
        )
    finally:
        os.chdir(base_cwd)

    result["relative_resolves_against_cwd"] = (
        result["relative_at_original_cwd"]["ok"]
        and not result["relative_after_chdir"]["ok"]
        and result["absolute_after_chdir"]["ok"]
    )
    result["missing_path_is_separate_cause"] = (
        result["missing_dir_relative"]["ok"] is False
        and result["missing_dir_absolute"]["ok"] is False
    )
    # 只认「调用前 CWD 正确、调用后 CWD 被改」为漂移证据；子目录用例的
    # cwd_after 本来就不等于 base_cwd（那是我们自己切的），不能算进来。
    result["cwd_changed_by_halcon"] = any(
        result[key].get("cwd_after") not in (None, str(base_cwd))
        for key in ("relative_program_at_original_cwd", "relative_at_original_cwd")
    )
    result["same_relative_path_flips_after_program_load"] = (
        result["relative_at_original_cwd"]["ok"]
        and result["relative_after_relative_program_load"]["ok"] is False
        and result["relative_after_relative_program_load"].get("error_code") == 4
    )
    return result


def run_program_file(program_path: Path) -> dict[str, Any]:
    """用 HDevEngine 执行一个 ``.hdev``，返回变量访问证据。

    报告里 ``CoinCount``/``Area``/``SelectedRegions`` 的数值就来自这里。
    """
    ha, engine, impl = _engine_with_dev_impl()
    program = ha.HDevProgram(str(program_path))
    call = ha.HDevProgramCall(program)
    evidence: dict[str, Any] = {
        "program": str(program_path),
        "local_procedures": program.get_local_procedure_names(),
    }
    call.execute()
    evidence["executed"] = True

    controls: dict[str, Any] = {}
    for name in ("CoinCount", "Area", "Row", "Column", "Message", "DynOffset"):
        try:
            value = call.get_control_var_by_name(name)
        except Exception as exc:  # 记录而不是吞掉：缺变量本身是证据
            controls[name] = {"error": classify_failure(exc)[0], "message": str(exc)}
            continue
        controls[name] = {
            "python_type": type(value).__name__,
            "length": len(value) if isinstance(value, list) else None,
            "value": value if not isinstance(value, list) or len(value) <= 20 else value[:20],
            "truncated": isinstance(value, list) and len(value) > 20,
        }
    evidence["control_vars"] = controls

    iconic: dict[str, Any] = {}
    for name in ("SelectedRegions", "Image"):
        try:
            obj = call.get_iconic_var_by_name(name)
        except Exception as exc:
            iconic[name] = {"error": classify_failure(exc)[0], "message": str(exc)}
            continue
        iconic[name] = {
            "python_type": type(obj).__name__,
            "count": ha.count_obj(obj),
            "classes": sorted({str(c) for c in ha.get_obj_class(obj)}),
        }
    evidence["iconic_vars"] = iconic
    evidence["dev_calls"] = [name for name, _ in impl.calls]

    # 索引访问（1 起）与名称访问的对照证据；越界时的真实异常也留档。
    index_probe: dict[str, Any] = {}
    for idx in (1, 2):
        try:
            index_probe[f"control_{idx}"] = call.get_control_var_by_index(idx)
        except Exception as exc:
            index_probe[f"control_{idx}"] = {"error": classify_failure(exc)[0]}
    try:
        call.get_iconic_var_by_index(99)
    except Exception as exc:
        index_probe["iconic_99"] = {
            "kind": classify_failure(exc)[0],
            "message": str(exc),
        }
    evidence["index_access"] = index_probe

    try:
        engine.unset_hdev_operator_impl()
    except Exception:  # 清理失败不影响结论，但要留痕
        evidence["cleanup_warning"] = "unset_hdev_operator_impl failed"
    return evidence


def run_procedure_call(
    procedure_dir: Path, image_path: Path
) -> dict[str, Any]:
    """T8-1：Procedure 的 Image 输入、控制输入、Region/HTuple 输出。"""
    ha, engine, impl = _engine_with_dev_impl()
    engine.set_procedure_path(str(procedure_dir))
    procedure = ha.HDevProcedure.load_external(COIN_PROCEDURE_NAME)
    evidence: dict[str, Any] = {
        "procedure": COIN_PROCEDURE_NAME,
        "input_control_params": procedure.input_control_param_names,
        "input_iconic_params": procedure.input_iconic_param_names,
        "output_control_params": procedure.output_control_param_names,
        "output_iconic_params": procedure.output_iconic_param_names,
        "image_path": str(image_path),
    }
    image = ha.read_image(str(image_path))
    evidence["image_size"] = list(ha.get_image_size_s(image))
    evidence["image_type"] = ha.get_image_type_s(image)

    runs: list[dict[str, Any]] = []
    for offset in (5, 12):
        call = ha.HDevProcedureCall(procedure)
        call.set_input_iconic_param_by_name("Image", image)
        call.set_input_control_param_by_name("MinArea", 900)
        call.set_input_control_param_by_name("Offset", offset)
        call.execute()
        coins = call.get_output_iconic_param_by_name("Coins")
        count = call.get_output_control_param_by_name("Count")
        areas = call.get_output_control_param_by_name("Areas")
        runs.append(
            {
                "offset": offset,
                "count_type": type(count).__name__,
                "count": _as_scalar(count),
                "areas_type": type(areas).__name__,
                "area_length": len(areas) if isinstance(areas, list) else None,
                "areas": areas,
                "areas_min": min(areas) if isinstance(areas, list) and areas else None,
                "areas_max": max(areas) if isinstance(areas, list) and areas else None,
                "coins_type": type(coins).__name__,
                "coins_count": ha.count_obj(coins),
                "coins_classes": sorted({str(c) for c in ha.get_obj_class(coins)}),
            }
        )
    evidence["runs"] = runs

    # 独立核对：用 Python 算子重算面积，确认输出不是"看起来像"的占位值。
    verify_call = ha.HDevProcedureCall(procedure)
    verify_call.set_input_iconic_param_by_name("Image", image)
    verify_call.set_input_control_param_by_name("MinArea", 900)
    verify_call.set_input_control_param_by_name("Offset", 5)
    verify_call.execute()
    coins = verify_call.get_output_iconic_param_by_name("Coins")
    recomputed = ha.area_center(coins)
    evidence["recomputed_area"] = {
        "length": len(recomputed[0]),
        "min": min(recomputed[0]),
        "max": max(recomputed[0]),
        "first3": recomputed[0][:3],
    }
    evidence["matches_recomputed"] = recomputed[0] == verify_call.get_output_control_param_by_name(
        "Areas"
    )
    try:
        engine.unset_hdev_operator_impl()
    except Exception:
        evidence["cleanup_warning"] = "unset_hdev_operator_impl failed"
    return evidence


def run_failure_probes(
    procedure_dir: Path,
    driver_path: Path,
    broken_program: Path,
    missing_program: Path,
    image_path: Path,
) -> dict[str, Any]:
    """T8-3：逐个触发失败并给出归因（每个条目独立捕获，互不影响）。"""
    ha, engine, _impl = _engine_with_dev_impl()
    engine.set_procedure_path(str(procedure_dir))
    results: dict[str, Any] = {}

    def record(key: str, fn: Any) -> None:
        try:
            fn()
        except Exception as exc:
            kind, detail = classify_failure(exc)
            results[key] = {
                "raised": f"{type(exc).__module__}.{type(exc).__name__}",
                "kind": kind,
                "detail": detail,
                "message": str(exc),
                "error_code": getattr(exc, "error_code", None),
            }
            return
        results[key] = {"raised": None, "kind": "no_error", "detail": "未按预期失败"}

    def missing_variable() -> None:
        program = ha.HDevProgram(str(driver_path))
        call = ha.HDevProgramCall(program)
        call.execute()
        call.get_control_var_by_name("M8_NotAVariable")

    def missing_iconic_variable() -> None:
        program = ha.HDevProgram(str(driver_path))
        call = ha.HDevProgramCall(program)
        call.execute()
        call.get_iconic_var_by_name("M8_NoImage")

    def missing_program_file() -> None:
        ha.HDevProgram(str(missing_program))

    def not_xml_program() -> None:
        ha.HDevProgram(str(broken_program))

    def missing_input_image() -> None:
        procedure = ha.HDevProcedure.load_external(COIN_PROCEDURE_NAME)
        call = ha.HDevProcedureCall(procedure)
        call.set_input_control_param_by_name("MinArea", 900)
        call.set_input_control_param_by_name("Offset", 5)
        call.execute()

    def unknown_procedure() -> None:
        ha.HDevProcedure.load_external("m8_no_such_procedure")

    def unknown_param() -> None:
        procedure = ha.HDevProcedure.load_external(COIN_PROCEDURE_NAME)
        call = ha.HDevProcedureCall(procedure)
        call.set_input_control_param_by_name("M8_Nope", 1)

    def wrong_control_type() -> None:
        image = ha.read_image(str(image_path))
        procedure = ha.HDevProcedure.load_external(COIN_PROCEDURE_NAME)
        call = ha.HDevProcedureCall(procedure)
        call.set_input_iconic_param_by_name("Image", image)
        call.set_input_control_param_by_name("MinArea", "not-a-number")
        call.set_input_control_param_by_name("Offset", 5)
        call.execute()

    record("missing_control_variable", missing_variable)
    record("missing_iconic_variable", missing_iconic_variable)
    record("missing_program_file", missing_program_file)
    record("program_not_xml", not_xml_program)
    record("missing_input_iconic", missing_input_image)
    record("unknown_procedure_name", unknown_procedure)
    record("unknown_parameter_name", unknown_param)
    record("wrong_control_type", wrong_control_type)

    try:
        engine.unset_hdev_operator_impl()
    except Exception:
        results["cleanup_warning"] = "unset_hdev_operator_impl failed"
    return results
