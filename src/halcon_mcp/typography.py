"""Read-only, Procedure-local R02 observations and determinate findings."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from halcon_mcp.readers.source import SourceProcedure

_STRING = re.compile(r"""'(?:\\.|[^'\\])*(?:'|$)|"(?:\\.|[^"\\])*(?:"|$)""")
_HEAD = re.compile(r"([A-Za-z_]\w*(?:::\w+)*)(\s*)\(")
_OPEN = {"if": "endif", "for": "endfor", "while": "endwhile", "repeat": "until",
         "try": "endtry", "switch": "endswitch"}
_BRANCH = {"else": "if", "elseif": "if", "catch": "try", "case": "switch", "default": "switch"}
_CONTROLS = {*_OPEN, *_OPEN.values(), *_BRANCH}
_PUNCTUATION = re.compile(r":=|,|[()\[\]]")
_LABELS = {
    "call_space": "语句首左括号前", "comma_before": "逗号前", "comma_after": "逗号后",
    "assign_before": "赋值符前", "assign_after": "赋值符后", "comment_space": "注释星号后",
}


@dataclass(frozen=True)
class Finding:
    parameter: str
    line: int
    message: str
    hard: bool = False
    end: int | None = None


@dataclass
class _Distribution:
    frequencies: Counter[str] = field(default_factory=Counter)
    passed: int = 0
    evaluated: int = 0

    def count(self, value: str, ok: bool | None) -> None:
        self.frequencies[value] += 1
        if ok is not None:
            self.evaluated += 1
            self.passed += int(ok)

    def summary(self) -> dict[str, Any]:
        top = dict(self.frequencies.most_common(10))
        total = self.frequencies.total()
        return {"distribution": top, "other": total - sum(top.values()), "total": total,
                "evaluated": self.evaluated, "passed": self.passed if self.evaluated else None}


@dataclass(frozen=True)
class _Level:
    # Under an unmatched outer block, a balanced inner block still provides
    # a lower bound. Its body cannot be flush left at any possible depth.
    depth: int
    exact: bool


_UNKNOWN = _Level(0, False)


def _mark_uncertain(levels: list[_Level], start: int, pairs: dict[int, int]) -> None:
    """Drop unproved ancestors but keep relative depth within each complete block."""
    while start < len(levels):
        # Walk each outermost pair once, retaining any nested blocks and cases.
        # A line outside a pair has no provable depth of its own.
        end = pairs.get(start, start)
        base = levels[start].depth
        for index in range(start, end + 1):
            levels[index] = _Level(levels[index].depth - base, False)
        start = end + 1


def _levels(statements: list[str]) -> list[_Level]:
    """Only a closer matching the innermost open block can restore a known depth."""
    levels: list[_Level] = []
    stack: list[tuple[str, int, int]] = []
    pairs: dict[int, int] = {}
    depth = 0
    # Keep unmatched enclosing blocks separate from new, locally paired ones.
    pending: list[str] = []
    for index, text in enumerate(statements):
        word = re.match(r"\w+", text)
        head = word[0] if word else ""
        level = depth
        boundary = head in _BRANCH or head in _OPEN.values()
        if boundary and not (
            stack and (_BRANCH.get(head) == stack[-1][0] or _OPEN[stack[-1][0]] == head)
        ):
            if stack:
                _mark_uncertain(levels, stack[0][1], pairs)
                pending.extend(_OPEN[opener] for opener, _, _ in stack)
                stack.clear()
                depth = 0
            if pending and head == pending[-1]:
                pending.pop()
            elif not pending and head in _BRANCH:
                pending.append(_OPEN[_BRANCH[head]])
            levels.append(_UNKNOWN)
            continue
        if head in _OPEN:
            stack.append((head, index, depth))
            depth += 1
        elif boundary:
            opener, start, level = stack[-1]
            if head in _BRANCH:
                level += int(opener == "switch")
                depth = level + 1
            else:
                stack.pop()
                pairs[start] = index
                depth = level
        levels.append(_Level(level, not pending))
    if stack:
        _mark_uncertain(levels, stack[0][1], pairs)
    return levels


def _gap(space: str) -> str:
    if space.strip(" "):
        return "tab" if "\t" in space else "other"
    return str(len(space))


def _sides(text: str, match: re.Match[str]) -> tuple[str, str, str]:
    left, right = match.span()
    while left and text[left - 1].isspace():
        left -= 1
    while right < len(text) and text[right].isspace():
        right += 1
    return text[left:match.start()], text[match.end():right], text[right:right + 1]


def analyze(
    item: SourceProcedure, policy: dict[str, Any],
) -> tuple[dict[str, int], dict[str, Any], list[Finding]]:
    rules = policy["rules"]
    samples = policy["mode"] == "samples"
    values = {key: None if samples else rule["value"] for key, rule in rules.items()}
    metrics = {key: _Distribution() for key in ("indent", "call", "comma", "assign", "comment")}
    findings: list[Finding] = []
    reported: dict[tuple[str, int], int] = {}
    undecided: set[str] = set()

    def issue(key: str, line: int, message: str, *, hard: bool = True) -> None:
        marker = rules[key]["rule_id"], line
        previous = reported.get(marker)
        if previous is None:
            reported[marker] = len(findings)
            findings.append(Finding(key, line, message, hard))
        elif hard and not findings[previous].hard:
            findings[previous] = Finding(key, line, message, hard)

    def missing(key: str, line: int) -> None:
        rule = rules[key]
        if (not samples and rule["reason"] and rule["rule_id"] not in undecided
                and (rule["source"] or key in {"indent_width", "allow_tabs"})):
            issue(key, line, f"{key} 无法判定（{rule['reason']}），请按项目规范复核", hard=False)
            undecided.add(rule["rule_id"])

    def indent(raw: str, line: int, level: _Level) -> None:
        space = raw[:len(raw) - len(raw.lstrip())]
        width = values["indent_width"]
        actual = _gap(space)
        ok = None
        if actual == "tab" and values["allow_tabs"] is False:
            issue("allow_tabs", line, "缩进含 Tab，须使用空格")
            ok = False
        elif actual == "tab":
            missing("allow_tabs", line)
            if width and values["allow_tabs"] is True:
                issue("indent_width", line, "规范允许 Tab 但未指定列宽，请复核层级", hard=False)
        elif actual == "other" and width:
            issue("indent_width", line, "缩进包含普通空格之外的空白字符")
            ok = False
        elif width is None:
            if level.depth or space:
                missing("indent_width", line)
        elif len(space) % width:
            issue("indent_width", line, f"应按每层 {width} 空格缩进，实际 {actual} 空格")
            ok = False
        elif not level.exact:
            if len(space) < level.depth * width:
                issue("indent_width", line, f"已配对块内至少缩进 {level.depth * width} 空格，实际 {actual}")
                ok = False
            elif "level" not in undecided:
                issue("indent_width", line, "无法确定块配对或续行层级，请复核缩进", hard=False)
                undecided.add("level")
        else:
            undecided.discard("level")
            ok = len(space) == level.depth * width
            if not ok:
                issue("indent_width", line, f"第 {level.depth} 层应缩进 {level.depth * width} 空格，实际 {actual}")
        metrics["indent"].count(actual, ok)

    def spacing(metric: str, line: int, observations: dict[str, str], *, operator: bool = True) -> None:
        actual = ",".join(observations.values())
        ok: bool | None = True
        for key, value in observations.items():
            expected = values[key]
            if expected is None or (rules[key]["scope"].startswith("operator_") and not operator):
                if ok:
                    ok = None
            elif value != str(expected):
                ok = False
                message = ("有正文的注释缺少前导星号" if value == "missing_star" else
                           f"{_LABELS[key]}应有 {expected} 个空格，实际 {value}")
                issue(key, line, message)
        if ok is None:
            for key in observations:
                missing(key, line)
        metrics[metric].count(actual, ok)

    def statement(text: str, line: int) -> None:
        call = _HEAD.match(text)
        operator = bool(call and call[1] not in _CONTROLS)
        if call:
            spacing("call", line, {"call_space": _gap(call[2])}, operator=operator)
        depth = 0
        for match in _PUNCTUATION.finditer(text):
            token = match[0]
            if token in "([":
                depth += 1
            elif token in ")]":
                depth -= 1
            else:
                before, after, following = _sides(text, match)
                if token == "," and (not following or following in ")]},"):
                    continue
                metric = "assign" if token == ":=" else "comma"
                spacing(metric, line, {metric + "_before": _gap(before),
                                       metric + "_after": _gap(after)},
                        operator=operator and depth == 1)

    comments = blanks = statements = 0
    first = last = run = 0

    def finish_run() -> None:
        threshold = values["layout_threshold"]
        if threshold and run >= threshold:
            start = last - run + 1
            findings.append(Finding("layout_threshold", start,
                                    f"第 {start}–{last} 行连续 {run} 条语句，请复核阶段分隔", end=last))

    texts = [_STRING.sub("''", line.text.lstrip()) if line.kind == "statement" else ""
             for line in item.lines]
    for node, text, level in zip(item.lines, texts, _levels(texts), strict=True):
        line = node.body_line
        if node.kind == "comment":
            finish_run()
            run = 0
            if node.text.strip() in {"", "*"}:
                blanks += 1
                continue
            comments += 1
            content = node.text.lstrip()
            if content.startswith("*"):
                tail = content[1:]
                gap = _gap(tail[:len(tail) - len(tail.lstrip())])
            else:
                gap = "missing_star"
            spacing("comment", line, {"comment_space": gap})
        else:
            statements += 1
            first = first or line
            last = line
            run += 1
            statement(text, line)
        for index, physical in enumerate(node.text.splitlines()):
            if physical.strip() and not (node.kind == "comment" and physical.strip() == "*"):
                indent(physical, line, _UNKNOWN if index else level)
    finish_run()
    threshold = values["comment_threshold"]
    if threshold and statements >= threshold and not comments:
        findings.append(Finding("comment_threshold", first,
                                f"过程共 {statements} 条语句、0 条正文注释，请复核注释", end=last))
    counts = {"statement_lines": statements, "blank_lines": blanks, "comments": comments,
              "comment_lines": blanks + comments}
    return counts, {**counts, **{k: v.summary() for k, v in metrics.items()}}, findings
