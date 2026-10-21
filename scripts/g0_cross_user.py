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
    if not cross_user.is_standard_user():
        print(
            "[refuse] 当前会话属于 Administrators。G0 要验证的是**普通用户**，"
            "请用非管理员的 Windows 账户执行。",
            file=sys.stderr,
        )
        return EXIT_USAGE
    sandbox, report = cross_user.prepare_sandbox(Path(args.sandbox) if args.sandbox else None)
    _print_report(report)
    print("", file=sys.stderr)
    print("把下面这行**手工**交给第二个标准用户（不要共享任何账户口令）：", file=sys.stderr)
    print(f"  --sandbox \"{sandbox}\"", file=sys.stderr)
    print(
        "提示：第二个用户需要能访问该路径（项目位于 D:\\Halcon MCP，需自行确认其读取权限；"
        "本工具不会为通行而放宽真实项目 ACL）。",
        file=sys.stderr,
    )
    return _verdict_exit(report.verdict)


def _cmd_as_user(args: argparse.Namespace) -> int:
    report, result_path = cross_user.run_as_user(Path(args.sandbox), role=args.role)
    _print_report(report)
    print("", file=sys.stderr)
    print("=== 供人工复制给对方/保存的短摘要（不含任何文件内容）===", file=sys.stderr)
    print(report.summary_line(), file=sys.stderr)
    if result_path is not None:
        print(f"result_file={result_path}", file=sys.stderr)
        print(
            "该文件位于你自己的私有目录（仅你与管理员可读）。如需交给沙箱所有者，"
            "请只复制上面的 summary 行与 result_file 路径，不要复制文件内容。",
            file=sys.stderr,
        )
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
    prepare.set_defaults(func=_cmd_prepare)

    as_user = sub.add_parser("as-user", help="在当前登录用户的会话中采集允许/拒绝证据")
    as_user.add_argument("--sandbox", required=True)
    as_user.add_argument("--role", required=True, choices=("A", "B", "a", "b"))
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
