"""G0 跨账户 ACL 实操验证：命令行入口（prepare / as-user / evaluate / cleanup）。

**这不是产品工具**，只用于 M0 的 G0 验收准备；不随安装包发布，也不进入 M1 的
产品 CLI（``halcon-mcp``）。用例与安全约束见 ``halcon_mcp.security.cross_user``
与 ``docs/g0-cross-user-verification.md``。

典型人工流程（两个**真实 Windows 标准用户**分别登录执行）：

    # 用户 A（沙箱创建者）
    python scripts/g0_cross_user.py prepare
    python scripts/g0_cross_user.py as-user --role A --sandbox <A 输出的沙箱路径>
    # 用户 B（Windows「切换用户」登录，B 不能再执行 prepare）
    python scripts/g0_cross_user.py as-user --role B --sandbox <粘贴 A 给出的路径>
    # 回到 A：把 B 终端里的短摘要粘贴到文件，再 evaluate
    python scripts/g0_cross_user.py evaluate --sandbox <路径> --peer-result <B结果文件>

任何一步缺第二个账户，判定固定为 UNVERIFIED；本脚本不创建账户、不调用 runas。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.security import cross_user  # noqa: E402
from halcon_mcp.security.probe import ProbeError, ProbePathError  # noqa: E402

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_UNVERIFIED = 2
EXIT_USAGE = 3


def _verdict_exit(verdict: cross_user.Verdict) -> int:
    if verdict is cross_user.Verdict.VERIFIED:
        return EXIT_OK
    if verdict is cross_user.Verdict.FAILED:
        return EXIT_FAIL
    return EXIT_UNVERIFIED


def _print_report(report: cross_user.StageReport) -> None:
    payload = report.to_dict()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    for check in report.checks:
        print(f"[{check.status.value.upper()}] {check.name}: {check.detail}", file=sys.stderr)
    print(report.summary_line(), file=sys.stderr)
    for note in report.notes:
        print(f"[note] {note}", file=sys.stderr)


def _cmd_prepare(args: argparse.Namespace) -> int:
    identity = cross_user.identity_info()
    if args.admin_owned and not identity.elevated:
        print(
            "[refuse] --admin-owned 需要提权会话（管理员准备），当前会话未提权。",
            file=sys.stderr,
        )
        return EXIT_USAGE
    if not args.admin_owned and not identity.is_standard_user and not args.allow_admin_account:
        print(
            f"[refuse] 当前会话不是标准用户（class={identity.classification}）："
            f"{identity.detail()}。标准用户 = 非 UAC 拆分令牌 + 不在本机 Administrators 组 + "
            "无 SeRestore/SeTakeOwnership/SeBackup/SeSecurity 绕过特权。"
            "G0 要验证的是普通用户；如仅为本机流程演练，"
            "可显式加 --allow-admin-account（该沙箱会被标为非证据，结论恒为 UNVERIFIED）。",
            file=sys.stderr,
        )
        return EXIT_USAGE
    sandbox, report = cross_user.prepare_sandbox(
        Path(args.sandbox) if args.sandbox else None,
        admin_owned=args.admin_owned,
        allow_admin_account=args.allow_admin_account,
    )
    _print_report(report)
    print("", file=sys.stderr)
    print("把下面这行**手工**交给第二个标准用户（不要共享任何账户口令）：", file=sys.stderr)
    print(f"  --sandbox \"{sandbox}\"", file=sys.stderr)
    print(
        "提示：第二个用户需要能访问该路径（项目位于 D:\\Halcon MCP，需自行确认其读取权限；"
        "本工具不会为通行而放宽真实项目 ACL）。",
        file=sys.stderr,
    )
    if args.admin_owned:
        print(
            "[note] admin-owned：沙箱根与共享区所有权已交给 Administrators（Per-Machine ACL 形态演练）。\n"
            "       该形态**不构成 G0 跨账户证据**：evaluate 必须以提权会话代表所有者执行，"
            "而提权会话恒非标准用户，因此本工具对 admin-owned 沙箱的结论永久封顶为 UNVERIFIED。\n"
            "       G0 证据必须来自默认模式下两个真实标准用户各自的 as-user 会话。",
            file=sys.stderr,
        )
    return _verdict_exit(report.verdict)


def _export_result(result_path: Path, export: str) -> Path:
    """把自己结果的**副本**写到操作者指定的项目内路径，供对方 evaluate。

    - 必须绝对路径且落在项目根内（不写 C 盘、不写项目外）；
    - 不能在沙箱内（沙箱共享区对普通用户只读，写入会失败/越权）；
    - 副本内容与原件逐字节相同（含 ``result_sha256``），因此对方能重算摘要。
    """
    target = Path(os.path.abspath(export))
    if not Path(export).is_absolute():
        raise ProbePathError(f"--export 必须是绝对路径: {export}")
    root = PROJECT_ROOT.resolve()
    if root not in target.resolve().parents and target.resolve() != root:
        raise ProbePathError(f"--export 必须位于项目根 {root} 内: {target}")
    sandbox_root = Path(os.path.abspath(str(result_path))).parents[2]
    if sandbox_root.resolve() in target.resolve().parents or target.resolve() == sandbox_root.resolve():
        raise ProbePathError(f"--export 不能写回沙箱内部: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(result_path, target)
    return target


def _cmd_as_user(args: argparse.Namespace) -> int:
    report, result_path = cross_user.run_as_user(Path(args.sandbox), role=args.role)
    _print_report(report)
    print("", file=sys.stderr)
    print("=== 短摘要（不含任何文件内容）===", file=sys.stderr)
    print(report.summary_line(), file=sys.stderr)
    if result_path is not None:
        print(f"result_file={result_path}", file=sys.stderr)
        print(
            "该文件位于你自己的私有目录（仅你与管理员可读）。交给沙箱所有者的两种做法：\n"
            "  1) 推荐：用 --export <项目内绝对路径> 生成副本，由对方 evaluate 读取；\n"
            "  2) 手工转写：只剩这一种情况需要逐字粘贴 JSON（含 SID 与路径，不含日志内容）。\n"
            "注意：无论哪种方式，对端结果在 evaluate 中都被标注为 operator-transcribed，"
            "只能校验结构与自洽性。",
            file=sys.stderr,
        )
    if args.export:
        if result_path is None:
            print("[error] 结果未落盘（私有目录创建失败），无法 --export", file=sys.stderr)
            return EXIT_FAIL
        exported = _export_result(result_path, args.export)
        print(f"exported={exported}", file=sys.stderr)
    return _verdict_exit(report.verdict)


def _cmd_evaluate(args: argparse.Namespace) -> int:
    report = cross_user.evaluate_sandbox(
        Path(args.sandbox),
        peer_result=Path(args.peer_result) if args.peer_result else None,
        role=args.role,
    )
    _print_report(report)
    return _verdict_exit(report.verdict)


def _cmd_cleanup(args: argparse.Namespace) -> int:
    if args.cleanup_own:
        removed = cross_user.remove_own_private_dir(Path(args.sandbox))
        print(json.dumps({"stage": "cleanup-own", "removed": removed}, ensure_ascii=False))
        return EXIT_OK if removed else EXIT_UNVERIFIED
    report = cross_user.cleanup_sandbox(Path(args.sandbox), force=args.force)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return _verdict_exit(report.verdict)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="g0_cross_user",
        description="M0 G0 跨账户 ACL 验证（prepare/as-user/evaluate/cleanup）；结果不自动等于 G0 PASS。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    prepare = sub.add_parser("prepare", help="创建沙箱并按安装布局设置 ACL（仅沙箱所有者）")
    prepare.add_argument("--sandbox", help="可选：指定沙箱绝对路径（必须是 tmp/m0-probe 的直接子目录）")
    prepare.add_argument(
        "--admin-owned",
        action="store_true",
        help="管理员准备模式：沙箱根交给 Administrators（仅 Per-Machine ACL 形态演练；"
        "需提权且需用户授权；结论永久 UNVERIFIED，不构成 G0 证据）",
    )
    prepare.add_argument(
        "--allow-admin-account",
        action="store_true",
        help="仅本机演练：允许用管理员账户准备，沙箱被标记为非证据（结论恒 UNVERIFIED）",
    )
    prepare.set_defaults(func=_cmd_prepare)

    as_user = sub.add_parser("as-user", help="在当前登录用户的会话中采集允许/拒绝证据")
    as_user.add_argument("--sandbox", required=True)
    as_user.add_argument("--role", required=True, choices=("A", "B", "a", "b"))
    as_user.add_argument(
        "--export",
        help="把自己结果的副本写到项目内某绝对路径（供对方 evaluate；不写沙箱、不写项目外）",
    )
    as_user.set_defaults(func=_cmd_as_user)

    evaluate = sub.add_parser("evaluate", help="汇总两侧证据并给出 verified/failed/unverified")
    evaluate.add_argument("--sandbox", required=True)
    evaluate.add_argument("--peer-result", help="对端结果文件的副本（手工转写，attested）")
    evaluate.add_argument("--role", default="A")
    evaluate.set_defaults(func=_cmd_evaluate)

    cleanup = sub.add_parser("cleanup", help="校验后删除沙箱；不越权处理他人目录")
    cleanup.add_argument("--sandbox", required=True)
    cleanup.add_argument("--force", action="store_true", help="仅在确认 prepare 中断后使用")
    cleanup.add_argument("--cleanup-own", action="store_true", help="只删除自己的 SID 私有目录")
    cleanup.set_defaults(func=_cmd_cleanup)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except ProbePathError as exc:
        print(f"[refused] {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (ProbeError, OSError) as exc:
        print(f"[error] {exc.__class__.__name__}: {exc}", file=sys.stderr)
        return EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
