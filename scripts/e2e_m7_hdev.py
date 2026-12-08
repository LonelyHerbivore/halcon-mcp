#!/usr/bin/env python
"""M7 / T7-2：用本机真实 HALCON 验证生成器产出的 .hdev 能被严格加载（实测基线：24.11.1.0）。

与 ``e2e_real_halcon.py`` 互补：那边验证知识 MCP 的七工具与索引，这里只验证
「生成出来的 .hdev XML 是真的能被 HALCON 接受」。

步骤：
1. 用 :mod:`halcon_mcp.writers.hdevelop` 生成最小脚本 → ``hrun -b -P`` 退出码 0；
2. 生成含中文/尖括号/调试语句的脚本 → 严格加载 0，且 ``--dump`` 能读出变量；
3. 生成一个 .hdvp procedure → 由一个 import 它的 main 调用，退出码 0；
4. 把同样内容写成**纯文本**再改名成 .hdev → 必须以非 0 退出并指向格式问题；
5. 重复生成两次，字节完全一致。

未发现可用 HALCON 安装（找不到 hrun.exe）时打印 SKIP 并返回 0，绝不伪造 PASS。

用法：
    python scripts/e2e_m7_hdev.py [--halcon-root PATH] [--keep]
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.discovery import discover  # noqa: E402
from halcon_mcp.versioning import read_install_version  # noqa: E402
from halcon_mcp.writers.hdevelop import (  # noqa: E402
    BodyItem,
    Parameter,
    ProcedureSpec,
    minimal_program,
    render_procedure,
    render_verification_driver,
    write_source,
)
from halcon_mcp.writers.validate import validate_file  # noqa: E402


def _report(step: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {step}" + (f" — {detail}" if detail else ""))
    return ok


def find_hrun(halcon_root: Path | None) -> Path | None:
    """定位 hrun.exe：先按发现到的安装根，再退回 HALCONROOT 环境变量。"""
    candidates: list[Path] = []
    if halcon_root is not None:
        candidates.append(halcon_root / "bin" / "x64-win64" / "hrun.exe")
    env_root = os.environ.get("HALCONROOT")
    if env_root and env_root.strip():
        candidates.append(Path(env_root.strip()) / "bin" / "x64-win64" / "hrun.exe")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def run_hrun(hrun: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - 只调用本机 HALCON 的 hrun.exe
        [str(hrun), *args],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )


def _combined(proc: subprocess.CompletedProcess[str]) -> str:
    return (proc.stdout or "") + (proc.stderr or "")


def check_minimal(hrun: Path, work: Path, halcon_version: str) -> tuple[bool, str]:
    """T7-2 主门禁：生成的最小脚本必须被严格加载并返回 0。"""
    target = work / "minimal.hdev"
    write_source(target, minimal_program(halcon_version=halcon_version))
    proc = run_hrun(hrun, ["-b", "-P", str(target)])
    detail = f"exit={proc.returncode} file={target.name}"
    return _report("生成最小脚本 + hrun -b -P", proc.returncode == 0, detail), detail


def check_escaped_and_dump(
    hrun: Path, work: Path, halcon_version: str
) -> tuple[bool, str]:
    """中文注释 / 尖括号 / & 转义后仍可加载，并能用 --dump 取回变量。"""
    target = work / "escaped.hdev"
    text = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        f'<hdevelop file_version="1.2" halcon_version="{halcon_version}">\n'
        '  <procedure name="main">\n'
        "    <interface />\n"
        "    <body>\n"
        "      <c>* 中文注释：阈值 &lt; 10 &amp; 圆度 &gt; 0.7</c>\n"
        "      <l>Answer := 40 + 2</l>\n"
        "      <l>Message := 'a&lt;b&amp;c&gt;d'</l>\n"
        "    </body>\n"
        '    <docu id="main"><parameters /></docu>\n'
        "  </procedure>\n"
        "</hdevelop>\n"
    )
    write_source(target, text)
    proc = run_hrun(hrun, ["-b", "-P", "--dump=Answer", str(target)])
    ok = proc.returncode == 0 and "42" in _combined(proc)
    return _report(
        "中文/尖括号/& 转义 + --dump 取值",
        ok,
        f"exit={proc.returncode} dump={'42' if '42' in _combined(proc) else 'missing'}",
    ), f"exit={proc.returncode}"


def check_procedure_library(
    hrun: Path, work: Path, halcon_version: str
) -> tuple[bool, str]:
    """生成的 .hdvp 由 main import 调用：证明 procedure 骨架结构正确。"""
    lib_dir = work / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    spec = ProcedureSpec(
        name="count_dark",
        parameters=(
            Parameter("Image", "iconic", "in"),
            Parameter("Threshold", "ctrl", "in"),
            Parameter("Regions", "iconic", "out"),
            Parameter("Count", "ctrl", "out"),
        ),
        body=(
            BodyItem("comment", "中文注释 <测试> & 转义"),
            BodyItem("statement", "threshold (Image, Regions, Threshold, 255)"),
            BodyItem("statement", "count_obj (Regions, Count)"),
            BodyItem("statement", "return ()"),
        ),
    )
    write_source(lib_dir / "count_dark.hdvp", render_procedure(spec))
    driver = lib_dir / "driver.hdev"
    write_source(
        driver,
        "<?xml version='1.0' encoding='utf-8'?>\n"
        f'<hdevelop file_version="1.2" halcon_version="{halcon_version}">\n'
        '  <procedure name="main">\n'
        "    <interface />\n"
        "    <body>\n"
        "      <l>import 'count_dark.hdvp'</l>\n"
        "      <l>gen_image_const (Image, 'byte', 20, 20)</l>\n"
        "      <l>gen_image_proto (Image, GrayImage, 200)</l>\n"
        # 调用签名顺序恒为 io → oo → ic → oc，与 interface 段在文件中的顺序无关。
        "      <l>count_dark (GrayImage, Regions, 100, Count)</l>\n"
        "    </body>\n"
        '    <docu id="main"><parameters /></docu>\n'
        "  </procedure>\n"
        "</hdevelop>\n",
    )
    proc = run_hrun(hrun, ["-b", "-P", "-p", str(lib_dir), "--dump=Count", str(driver)])
    ok = proc.returncode == 0 and "1" in _combined(proc)
    return _report(
        "生成的 .hdvp 被 main 调用（exit 0，Count=1）",
        ok,
        f"exit={proc.returncode}",
    ), f"exit={proc.returncode}"


def check_plain_text_fails(hrun: Path, work: Path) -> tuple[bool, str]:
    """反向证据：纯文本改名 .hdev 必须失败，且报错指向格式。"""
    target = work / "plain_renamed.hdev"
    target.write_text(
        "read_image (Image, 'part')\nthreshold (Image, Region, 128, 255)\n",
        encoding="utf-8",
    )
    proc = run_hrun(hrun, ["-b", "-P", str(target)])
    output = _combined(proc)
    mentions_format = "not a valid XML" in output or "XML" in output
    ok = proc.returncode != 0 and mentions_format
    return _report(
        "纯文本假 .hdev 被拒绝且指向格式问题",
        ok,
        f"exit={proc.returncode} xml_error={mentions_format}",
    ), f"exit={proc.returncode}"


def check_empty_comment(
    hrun: Path, work: Path, halcon_version: str
) -> tuple[bool, str]:
    """D1：空 / 纯空白 / 自闭合 `<c>` 经真实 HALCON 可加载，静态检查不得判错。"""
    target = work / "empty_comment.hdev"
    write_source(
        target,
        "<?xml version='1.0' encoding='utf-8'?>\n"
        f'<hdevelop file_version="1.2" halcon_version="{halcon_version}">\n'
        '  <procedure name="main">\n'
        "    <interface />\n"
        "    <body>\n"
        "      <c></c>\n"
        "      <c>   </c>\n"
        "      <c/>\n"
        "      <l>A := 1</l>\n"
        "    </body>\n"
        '    <docu id="main"><parameters /></docu>\n'
        "  </procedure>\n"
        "</hdevelop>\n",
    )
    proc = run_hrun(hrun, ["-b", "-P", "--dump=A", str(target)])
    static = validate_file(target, require_main=True)
    ok = proc.returncode == 0 and static.ok
    return _report(
        "空/纯空白 <c> 真实可加载且静态检查放行",
        ok,
        f"hrun_exit={proc.returncode} static_ok={static.ok}",
    ), f"exit={proc.returncode}"


def check_library_requires_driver(hrun: Path, work: Path) -> tuple[bool, str]:
    """D2：`.hdvp` 不能被直接运行；生成的 driver 必须能验证它。"""
    lib_dir = work / "driver_lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    lib = lib_dir / "noop"
    write_source(
        lib.with_suffix(".hdvp"),
        render_procedure(
            ProcedureSpec(name="noop", body=(BodyItem("statement", "return ()"),))
        ),
    )
    driver = lib_dir / "noop_verify.hdev"
    write_source(driver, render_verification_driver("noop.hdvp"))

    direct = run_hrun(hrun, ["-b", "-P", str(lib.with_suffix(".hdvp"))])
    via_driver = run_hrun(hrun, ["-b", "-P", str(driver)])
    ok = direct.returncode != 0 and via_driver.returncode == 0
    return _report(
        ".hdvp 直接运行为非 0，driver（import+调用）为 0",
        ok,
        f"direct_exit={direct.returncode} driver_exit={via_driver.returncode}",
    ), f"direct={direct.returncode} driver={via_driver.returncode}"


def check_deterministic(work: Path) -> tuple[bool, str]:
    first = render_procedure(
        ProcedureSpec(
            name="fixed",
            parameters=(Parameter("In"), Parameter("Out", direction="out")),
            body=(BodyItem("comment", "固定内容"), BodyItem("statement", "Out := In")),
        )
    )
    second = render_procedure(
        ProcedureSpec(
            name="fixed",
            parameters=(Parameter("In"), Parameter("Out", direction="out")),
            body=(BodyItem("comment", "固定内容"), BodyItem("statement", "Out := In")),
        )
    )
    a = work / "fixed_a.hdvp"
    b = work / "fixed_b.hdvp"
    write_source(a, first)
    write_source(b, second)
    same = hashlib.sha256(a.read_bytes()).hexdigest() == hashlib.sha256(b.read_bytes()).hexdigest()
    return _report("重复生成字节一致", same, f"sha256_equal={same}"), f"equal={same}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--halcon-root", type=Path, default=None)
    parser.add_argument("--keep", action="store_true", help="保留临时目录以便人工核对")
    args = parser.parse_args(argv)

    result = discover(explicit_root=args.halcon_root)
    root = result.layout.root if result.layout is not None else args.halcon_root
    hrun = find_hrun(root)
    if hrun is None:
        print(
            "SKIP: 未找到可用 HALCON 安装的 hrun.exe，T7-2 真实加载未验证"
            "（这不是 PASS，产物中必须标注 UNVERIFIED）"
        )
        return 0
    halcon_version = str(read_install_version(hrun.parent.parent.parent))
    print(f"[info] HALCON {halcon_version}; hrun: {hrun}")

    work = Path(
        tempfile.mkdtemp(prefix="halcon-m7-", dir=PROJECT_ROOT / "tmp")
    )
    try:
        outcomes: list[bool] = []
        for step in (
            check_minimal(hrun, work, halcon_version),
            check_escaped_and_dump(hrun, work, halcon_version),
            check_procedure_library(hrun, work, halcon_version),
            check_plain_text_fails(hrun, work),
            check_empty_comment(hrun, work, halcon_version),
            check_library_requires_driver(hrun, work),
            check_deterministic(work),
        ):
            outcomes.append(step[0])
        all_ok = all(outcomes)
        print("M7_REAL_HALCON:", "PASS" if all_ok else "FAIL")
        print(f"[info] artifacts: {work}")
        return 0 if all_ok else 1
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
