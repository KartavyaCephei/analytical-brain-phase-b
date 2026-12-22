"""Totals of the log records of many questions for each step, and a table that compares two versions (v1.1 spec 14).
Pure: no database, no files. A value that the log does not know is unknown, never 0."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

VALUES = ("ms", "tokens_in", "tokens_out", "cost_usd", "statements")


@dataclass(frozen=True)
class StepTotals:
    name: str
    records: int
    questions: int              # different trace ids: a retry is a second record of the same question
    failed: int                 # a status that is not None and not "ok"
    ms: float | None            # the sums hold the known values only
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: Decimal | None
    statements: int | None
    unknown: dict[str, int]     # value name -> number of records without it


def totals_by_step(records: Iterable[Mapping[str, object]]) -> list[StepTotals]:
    """In the order in which the steps first appear."""
    steps: dict[str, list[Mapping[str, object]]] = {}
    for r in records:
        steps.setdefault(str(r["name"]), []).append(r)
    out = []
    for name, rows in steps.items():
        known = {v: [r[v] for r in rows if r.get(v) is not None] for v in VALUES}
        known["cost_usd"] = [Decimal(str(c)) for c in known["cost_usd"]]
        out.append(StepTotals(
            name, len(rows), len({r["trace_id"] for r in rows}), sum(r.get("status") not in (None, "ok") for r in rows),
            **{v: sum(found) if found else None for v, found in known.items()},
            unknown={v: len(rows) - len(found) for v, found in known.items()}))
    return out


def compare_markdown(old: list[StepTotals], new: list[StepTotals]) -> str:
    """One row for each step and value, for one question on average."""
    before, after = ({s.name: s for s in side} for side in (old, new))
    lines = ["| step | value | old per question | new per question | change |", "|---|---|---|---|---|"]
    for name in dict.fromkeys([*before, *after]):
        for value in VALUES:
            a, b = (_per_question(side.get(name), value) for side in (before, after))
            if a is None and b is None:
                continue
            change = f"{(b - a) / a * 100:+.1f}%" if a and b is not None else "-"
            shown = ["unknown" if x is None else f"{x:.{4 if value == 'cost_usd' else 1}f}" for x in (a, b)]
            step = name.replace("|", "\\|")
            lines.append(f"| {step} | {value} | {shown[0]} | {shown[1]} | {change} |")
    return "\n".join(lines) + "\n"


def _per_question(step: StepTotals | None, value: str) -> Decimal | None:
    total = getattr(step, value) if step is not None else None
    return None if total is None else Decimal(str(total)) / step.questions
