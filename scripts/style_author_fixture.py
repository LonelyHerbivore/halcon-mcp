"""构建 #107/#108 合成风格库。只写入指定的新目录，不访问用户风格库。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import sys
import tempfile
from pathlib import Path
from typing import Any

from halcon_mcp import style_rules
from halcon_mcp.assets import bundled_files

ROOT = Path(__file__).resolve().parents[1]
MAIN = "HALCON_CODING_STANDARDS.md"
TEMPLATE = "templates_and_checklist.md"
CONFIRMED = {
    "indent_width": 2, "allow_tabs": False, "call_space": 1,
    "comma_before": 0, "comma_after": 1, "assign_before": 1, "assign_after": 1,
    "comment_space": 1,
}
SAMPLES = (
    ("取首值", "先检查元素数量，避免越界", "tuple_length", "Count",
     "只有非空时才取首值", "Values[0]"),
    ("归一化", "先汇总权重，作为归一化分母", "tuple_sum", "Total",
     "仅在总权重为正时计算占比", "Values[0] / real(Total)"),
    ("限幅", "先确定上限，避免输出超过范围", "tuple_max", "Upper",
     "仅在上限为正时裁剪目标值", "min2(8, Upper)"),
    ("判断下限", "先计算下限，用于判断是否全为正值", "tuple_min", "Lower",
     "仅在全部有效时取倒数", "1.0 / Lower"),
)


def sample(index: int) -> list[str]:
    """四段独立合成输入，保留一个不同层宽的观测。"""
    _, purpose, operator, name, guard, expression = SAMPLES[index]
    indent = "    " if index == 3 else "  "
    return [
        f"* {purpose}", "Values := [3, 5]", f"{operator} (Values, {name})", "",
        f"* {guard}", "Result := 0", f"if ({name} > 0)", f"{indent}Result := {expression}", "endif",
    ]


def decisions() -> list[dict[str, Any]]:
    return [
        {"approved": i < 3, "redacted": True, "path": f"sample-{i + 1:02}.hdev",
         "procedure": "main", "start_line": 1, "end_line": 9, "note": item[0], "lines": sample(i)}
        for i, item in enumerate(SAMPLES)
    ]


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def json_text(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def build(library: Path, choices: list[dict[str, Any]], zero_reason: str = "") -> dict[str, Any]:
    """完整组装后才发布到新目录，失败时只清理本次暂存内容。"""
    library.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".style-fixture-", dir=library.parent) as work:
        staged = Path(work) / "library"
        receipt = _write_library(staged, choices, zero_reason)
        # POSIX 的 rename 可替换已有空目录，悬空链接也须保留。
        if os.path.lexists(library):
            raise FileExistsError(f"目标已存在，未覆盖。请为 --dest 指定新目录。目标为 {library}")
        staged.rename(library)
        return receipt


def _write_library(library: Path, choices: list[dict[str, Any]], zero_reason: str) -> dict[str, Any]:
    """模拟已获授权的组装，复制包内 default 作为隔离环境中已安装的模板源。"""
    script = ROOT / "src/halcon_mcp/assets/skills/halcon-style-author/scripts/approved_examples.py"
    render = runpy.run_path(str(script))["render_examples"]
    index, examples = render(choices, zero_reason=zero_reason)
    library.mkdir()
    default = library / "default"
    default.mkdir()
    for key, raw in bundled_files("style/default").items():
        (default / key).write_bytes(raw)
    source = json.loads((default / "metadata.json").read_bytes())
    template = (default / TEMPLATE).read_bytes()
    if source["version"] != "6" or sha(template) != source["files"][TEMPLATE]:
        raise ValueError("请核实 default v6 的模板来源")
    main = (ROOT / "tests/fixtures/style/two-space.md").read_text(encoding="utf-8")
    assets = {
        MAIN: (main.rstrip() + "\n\n## 示例留存\n\n" + index + "\n").encode(),
        TEMPLATE: template,
        "r02.json": json_text({"schema_version": 1, "confirmed": CONFIRMED}).encode(),
        **examples,
    }
    metadata = {
        "schema_version": 2, "name": "two-space", "version": "1",
        "inherits": ["engineering"], "forbidden_operators": [],
        "updated_at": "2026-12-16T00:00:00+08:00", "halcon_version": "auto",
        "source_summary": "合成排版对照，4 个过程", "template_source": f"default@{source['version']}",
        "skill_version": "2", "origin_sha256": sha(assets[MAIN]),
        "files": {key: sha(raw) for key, raw in assets.items()},
    }
    style_rules.parameters(assets["r02.json"], metadata)
    assets["metadata.json"] = json_text(metadata).encode()
    profile = library / "two-space"
    profile.mkdir()
    for key, raw in assets.items():
        (profile / key).write_bytes(raw)
    return {
        "profile": metadata["name"], "version": metadata["version"],
        "global_sha256": metadata["origin_sha256"], "template_source": metadata["template_source"],
        "confirmed": CONFIRMED, "manual": ["阶段之间至少一个空行", "每个阶段前有说明目的的注释"],
        "approved_count": sum(item.get("approved") is True for item in choices),
        "files": {key: sha((profile / key).read_bytes()) for key in assets},
        **({"zero_reason": zero_reason} if not examples else {}),
    }


if __name__ == "__main__":
    # 与主 CLI 一致，管道和重定向也输出 UTF-8，保留平台换行。
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, required=True, help="新的隔离风格库目录")
    args = parser.parse_args()
    try:
        receipt = build(args.dest, decisions())
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    sys.stdout.write(json_text(receipt))
