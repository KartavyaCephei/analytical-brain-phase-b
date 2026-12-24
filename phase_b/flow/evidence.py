"""Step 12 (spec block EF 5.2): the evidence of a turn, made by code from what happened. No AI is asked.

One instance serves every turn at the same time: the state is kept by turn_id under a lock and dropped in `build`.
A turn that never reaches `build` stays until `MAX_TURNS` newer turns push it out. Every text is made in `step`, so
no rows, parameters or objects of a turn are kept.

flow/turn.py calls `step` for each step that happened. `facts` has `ctx` (the LoadedContext of the turn) and by kind:
search `pack`; interpret `status`, `plan`; scope `planned`, `irs`, `resolved`, `plan_notes`; calculate `runs`;
chart `card`; write `narration`; check `passed`.

EVI-10, EVI-11: "Parameters" comes from the plan of the user, never from SQL parameters. A member that the user may
not see is not named; only the SQL text holds column names."""
from __future__ import annotations

import threading
from collections import OrderedDict

from phase_b.flow import disclosures, followup
from phase_b.flow.naming import display_name
from phase_b.index import policy

MAX_TURNS, MAX_STEPS = 256, 64
TURN_TITLE = "The question"
_TITLES = {"interpret": "Interpret the question", "search": "Find the names", "scope": "Set the data scope",
           "calculate": "Calculate the result", "chart": "Choose the chart", "write": "Write the text",
           "check": "Check the numbers", "summary": "Summary"}
_ORDER = list(_TITLES)
_AI_STEP = {"interpret": "plan", "calculate": "why", "write": "narrate", "summary": "summary"}     # kind -> LlmCall.step
_CHARTS = {"bar_h": ("Bar chart", "the result compares named groups"),
           "bar_v": ("Column chart", "the result compares a few groups or periods"),
           "line": ("Line chart", "the result is a series over time"),
           "donut": ("Donut chart", "the result is the share of each part"),
           "kpi": ("Number card", "the result is a single value")}


def time_text(ms: int) -> str:
    return f"{int(ms)} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


def cost_text(cost: float | None) -> str:
    """None: not known, never 0."""
    if cost is None:
        return "Unknown"
    if 0 < cost < 0.0001:
        return "less than 0.0001 USD"
    return f"{cost:.4f} USD" if 0 < cost < 0.01 else f"{cost:.2f} USD"


def total_cost(calls) -> float | None:
    costs = [c.cost_usd for c in calls]
    return None if any(c is None for c in costs) else float(sum(costs))


# ---------------------------------------------------------------- names (also used by flow/progress.py)
class Names:
    """Display names of one user. A member that the user may not see has none."""

    def __init__(self, ctx):
        self.info, self.user = policy.get_model(ctx.manifest), ctx.user
        self.views = policy.member_views(ctx.manifest, ctx.user)

    def of(self, view: str, member: str) -> str | None:
        return display_name(self.info, member) if view in self.views.get(member, []) else None

    def blocked(self, view: str, column: str) -> bool:
        """A role of the user blocks this column, also when it is no member of the area."""
        return column in policy.resolve(self.info, self.user, view, self.info.dataset_of(column)).blocked

    def all_of(self, view: str, members) -> list[str]:
        return [n for n in (self.of(view, m) for m in members) if n is not None]

    def filter(self, view: str, f) -> str | None:
        name = self.of(view, f.member)
        if name is None:
            return None
        op = "" if f.op in ("eq", "in") else " " + f.op.replace("_", " ")
        return f"{name}{op}" + (f": {', '.join(map(str, f.values))}" if f.values else "")

    def selection(self, irs) -> str | None:
        measures = list(dict.fromkeys(n for ir in irs for n in self.all_of(ir.view, ir.measures)))
        splits = list(dict.fromkeys(n for ir in irs for n in self.all_of(ir.view, ir.dimensions)))
        text = ", ".join(measures)
        if splits:
            text = f"{text} by {', '.join(splits)}".strip()
        return text or None


def filters_of(ir) -> list:
    sides = [*ir.compare.filter_left, *ir.compare.filter_right] if ir.compare else []
    return [*ir.filters, *sides]


def time_words(time) -> str | None:
    if time is None:
        return None
    if time.kind == "absolute":
        return f"From {time.start.isoformat()} to before {time.end.isoformat()}"
    if time.kind == "all_time":
        return "All time"
    return f"{time.anchor.replace('_', ' ').capitalize()}: {time.n} {time.unit}(s)" + (
        f", {time.offset} back" if time.offset else "")


def _fact(label: str, text: str, code: bool = False) -> dict:
    return {"label": label, "text": text, "code": code}


def _unique(facts: list[dict]) -> list[dict]:
    return list({(f["label"], f["text"]): f for f in facts}.values())


# ---------------------------------------------------------------- one builder for each kind: (why, selection, facts)
def _search(names, f):
    pack = f["pack"]
    if pack.not_covered:
        return "No name of the model fits the question.", None, []
    return "The names of the model were searched with the words of the question.", None, []


def _kept_filters(names, ctx, follow_up) -> list[str]:
    """EVI-6: the filters of the earlier answer that the edits leave in place."""
    cards = followup.active_cards(ctx.session_turns or [])
    cards = [c for c in cards if follow_up.card in (None, c.get("sub_question_id"))]
    if len(cards) != 1 or not cards[0].get("base"):
        return []
    base = cards[0]["base"]
    gone = {e.member for e in follow_up.edits if e.op == "remove_filter"}
    gone |= {e.filter.member for e in follow_up.edits if e.op == "replace_filter"}
    out = []
    for flt in base.get("filters") or []:
        name = names.of(base["view"], flt["member"])
        if name is not None and flt["member"] not in gone:
            values = ", ".join(map(str, flt.get("values") or []))
            out.append(f"{name}: {values}" if values else name)
    return out


def _interpret(names, f):
    plan = f["plan"]
    if f["status"] != "ok" or plan is None:
        return "The question could not be turned into a plan.", None, []
    if plan.follow_up is None:
        routes = ", ".join(dict.fromkeys(q.route.replace("_", " ") for q in plan.sub_questions))
        return f"The question was read as a new question ({routes}).", None, []
    kept = _kept_filters(names, f["ctx"], plan.follow_up)
    why = "An earlier answer was changed."
    if kept:
        why += f" Kept filters: {'; '.join(kept)}."
    return why, None, []


def _member_facts(names, ir) -> list[dict]:
    info, out, used = names.info, [], []
    measures = [*ir.measures, *([ir.rank.by] if ir.rank and "." in str(ir.rank.by) else [])]
    for mid in measures:
        name = names.of(ir.view, mid)
        if name is None:
            continue
        entry = info.field(mid) or {}
        out += [_fact("Metric", name), _fact("Definition", entry.get("description") or name)]
        sql = (entry.get("expression") or {}).get("sql")
        if sql:
            out.append(_fact("Expression", sql, True))
        used.append(mid)
    for mid in [*ir.dimensions, *(flt.member for flt in filters_of(ir))]:
        name = names.of(ir.view, mid)
        if name is None:
            continue
        if mid in ir.dimensions:
            out.append(_fact("Split", name))
        out.append(_fact("Column", mid, True))
        used.append(mid)
    return out + _join_facts(names, ir.view, [info.dataset_of(m) for m in used])


def _join_facts(names, view: str, datasets: list[str]) -> list[dict]:
    """EVI-9: the tables and the join paths as the engine takes them: from the first dataset of the area. EVI-11: a join
    with a key column that is blocked for the user names only its two tables."""
    info = names.info
    if view not in info.views or not datasets:
        return []
    root = info.views[view].datasets[0]
    edges: dict[str, list] = {}
    for r in info._m.doc.get("relationships", []):
        edges.setdefault(r["from"], []).append(r)
    paths, todo = {root: []}, [root]
    while todo:
        at = todo.pop(0)
        for r in edges.get(at, []):
            if r["to"] not in paths:
                paths[r["to"]] = [*paths[at], r]
                todo.append(r["to"])
    wanted = list(dict.fromkeys([root, *datasets]))
    joins = [r for ds in wanted for r in paths.get(ds, [])]
    tables = list(dict.fromkeys([*wanted, *(r["to"] for r in joins)]))
    out = [_fact("Table", str(info.table(ds)), True) for ds in tables]
    for r in joins:
        pairs = [(f"{r['from']}.{a}", f"{r['to']}.{b}") for a, b in zip(r["from_columns"], r["to_columns"])]
        shown = not any(names.blocked(view, key) for pair in pairs for key in pair)
        out.append(_fact("Join", " and ".join(f"{a} = {b}" for a, b in pairs) if shown else
                         f"{r['from']} to {r['to']}", True))
    return out


def _scope(names, f):
    planned, irs, resolved = f["planned"], f["irs"], f["resolved"]
    facts, defaults = [], []
    notes = [n for per_plan in (f["plan_notes"] or {}).values() for n in per_plan.items()]
    for key, value in notes:
        if key == f"{disclosures.NOTE}default_filters" and irs:
            for member in value.split(","):
                name = names.of(irs[0].view, member.strip())
                text = disclosures.HIDDEN_DEFAULT_FILTER if name is None else f"Default filter on {name}"
                facts.append(_fact("Filter", text))
            defaults.append("default filters")
        elif key in (f"{disclosures.NOTE}default_time_range", f"{disclosures.NOTE}all_time_default"):
            defaults.append("the default time range")
    for ir in irs:
        facts += _member_facts(names, ir)
        for flt in filters_of(ir):
            text = names.filter(ir.view, flt)
            facts.append(_fact("Filter", disclosures.HIDDEN_DEFAULT_FILTER if text is None else text))
        for h in ir.having:
            name = names.of(ir.view, h.measure)
            if name is not None:
                facts.append(_fact("Filter", f"{name} {h.op} {', '.join(map(str, h.values))}"))
    for r in resolved:
        start, end = r.time.start, r.time.end
        dates = f"From {start.isoformat()} to before {end.isoformat()}" if start and end else time_words(r.ir.time)
        if dates:
            facts += [_fact("Dates", dates), _fact("Parameters", dates)]
    for plan in planned.query_plans:            # EVI-10: what the user asked for, never what the SQL was given
        for flt in filters_of(plan):
            text = names.filter(plan.view, flt)
            if text is not None:
                facts.append(_fact("Parameters", text))
    why = "The metrics, splits, filters and dates come from the plan of the question."
    if defaults:
        why += f" Used by default: {', '.join(dict.fromkeys(defaults))}."
    return why, names.selection(irs), _unique(facts)


def _calculate(names, f):
    runs = f["runs"]
    facts = [_fact("SQL", r.sql, True) for r in runs if r.sql]
    if any(r.cache_hit for r in runs):
        why = "From a stored result."
    elif any(r.status in ("ok", "empty") for r in runs):
        why = "The warehouse calculated the result."
    else:
        why = "The result could not be calculated."
    return why, names.selection([r.ir for r in runs if r.ir is not None]), _unique(facts)


def _chart(names, f):
    card = f["card"]
    visuals = [*card.charts, *card.kpi_cards]
    if not visuals:
        return "A table, because no chart fits this result.", "Table", []
    words, reason = _CHARTS.get(visuals[0].kind, (visuals[0].kind.replace("_", " ").capitalize() + " chart",
                                                  "it fits the form of the result"))
    return f"{words}, because {reason}.", words, []


def _write(names, f):
    narration = f["narration"]
    if not (narration.text or "").strip():
        return "No text was made for this result.", None, []
    how = "by the AI from the calculated values" if narration.llm_calls else "by code"
    return f"The text was written {how}.", None, []


def _check(names, f):
    if f["passed"]:
        return "Every number in the text was found in the result.", None, []
    return "A number in the text did not match the result, so the text is not shown.", None, []


def _summary(names, f):
    return "One summary was written for the answers of this question.", None, []


_BUILDERS = {"search": _search, "interpret": _interpret, "scope": _scope, "calculate": _calculate, "chart": _chart,
             "write": _write, "check": _check, "summary": _summary}


class TurnEvidence:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._turns: OrderedDict[str, list[dict]] = OrderedDict()

    def step(self, turn_id: str, card: str | None, kind: str, ms: int, facts: dict) -> None:
        if "ctx" not in facts:
            return
        why, selection, shown = _BUILDERS[kind](Names(facts["ctx"]), facts)
        made = {"card": card, "kind": kind, "ms": ms, "why": why, "selection": selection, "facts": shown}
        with self._lock:
            steps = self._turns.setdefault(turn_id, [])
            if len(steps) < MAX_STEPS:
                steps.append(made)
            while len(self._turns) > MAX_TURNS:
                self._turns.popitem(last=False)

    def build(self, turn_id: str, response, calls) -> dict:
        with self._lock:
            made = self._turns.pop(turn_id, [])
        if response is None or not made:
            return {}

        def step_of(s: dict) -> dict:
            own = [c for c in calls if c.step == _AI_STEP.get(s["kind"]) and c.card == s["card"]]
            return {"kind": s["kind"], "title": _TITLES[s["kind"]], "selection": s["selection"],
                    "time_text": time_text(s["ms"]), "cost_text": cost_text(total_cost(own)),
                    "model": (own[-1].model or None) if own else None, "ai": bool(own), "why": s["why"],
                    "facts": s["facts"]}

        groups = []
        for card, title in [(None, TURN_TITLE), *((a.sub_question_id, a.question_span) for a in response.answers)]:
            steps = sorted((s for s in made if s["card"] == card), key=lambda s: _ORDER.index(s["kind"]))
            if steps:
                groups.append({"sub_question_id": card, "title": title, "steps": [step_of(s) for s in steps]})
        return {"total_time_text": time_text(response.metrics.latency_ms),
                "total_cost_text": cost_text(total_cost(calls)),          # EVI-5: every call, also without a step
                "parallel": len({s["card"] for s in made if s["kind"] == "calculate"}) > 1, "groups": groups}
