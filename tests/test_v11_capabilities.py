"""v1.1 Task 12 (CAP-1 to CAP-5, PLN-6, REQ-2): one table says what the product can do. The tests loop over the table
and over the contract, so a new contract value, refusal code or capability without its entry fails here. No database,
no Cube process, no LLM. Synthetic fixture F-beta only (its fiscal year does not start in January)."""
from __future__ import annotations

import ast
import asyncio
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import get_args

import pytest

from phase_b import config
from phase_b.contracts.ir import BenchmarkUse, Compare, Filter, Having, IRv1, Rank, RuleUse, Share
from phase_b.contracts.plan import CrossFactCombine, NotCoveredReason
from phase_b.contracts.s1_ext import CalendarConfig, DimensionExt, MeasureExt
from phase_b.engine import capabilities as cap
from phase_b.engine import unit_guard
from phase_b.engine.crossview import run_crossview
from phase_b.engine.cube.engine import CubeEngine
from phase_b.flow import b4_plan, disclosures
from tests.step3b_common import ctx, doc, user
from tests.test_step4a_b4_plan import _fixture_names
from tests.test_v11_no_dropped_request import ALL, CHANNEL, EK_B, MD, NoStatement, sides
from tests.test_v1_b4_lookup_units import _dummy_ctx
from tests.test_v1_engine import FakeProcess

RUN = asyncio.run
ROOT = Path(cap.__file__).resolve().parents[1]
RATIO, STOCK, STOCK_KEY, TIME = "flows_b.ratio_b", "snap_b.measure_h", "snap_b.entity_key", "flows_b.date_b"
ROWS = [*cap.TABLE.items(), *cap.CONFLICTS.items()]
MODEL_OPS = {"measures:not_one_query", "order_by:not_selected", "time_grain:fiscal_bucket", "rank.partition_by:not_grouped",
             "filters.values:several_dates", "filters.values:unclear"}              # added by cap.refusal
OTHER_OPS = {"having.measure:not_selected", "having.values:unclear", "rank.by:not_selected", "rank.by:derived", "order_by:derived", "combine.ops:many_sides",
             "rules:several"}


# ================================================================ every contract value has a cell (CAP-3)
def contract_operations() -> set[str]:
    out = set()
    for cls, prefix in ((IRv1, ""), (Filter, "filters."), (Having, "having."), (Compare, "compare."),
                        (Rank, "rank."), (Share, "share."), (CrossFactCombine, "combine.")):
        for name, f in cls.model_fields.items():
            op = prefix + name
            out.add(op)
            if op != "rank.by":             # each fixed name of rank.by is the one operation rank.by:derived
                out |= {f"{op}:{v}" for v in cap.literals(f.annotation)}
    return out


def test_every_contract_value_has_a_cell():
    ops = contract_operations()
    assert {"having.op:between", "order_by:desc", "combine.ops:sum", "time_grain:week"} <= ops      # it reads deep
    assert set(cap.TABLE) == ops | {"combine"} | MODEL_OPS | OTHER_OPS          # none missing, none left over
    for op, cells in ROWS:
        assert set(cells) == set(cap.PATHS), op
        for cell in cells.values():
            assert not isinstance(cell, dict) or set(cell) <= {*cap.MEASURE_TYPES, *cap.DIALECTS}, op
    for pair in cap.CONFLICTS:
        assert pair <= set(cap.TABLE)


def test_an_operation_without_an_entry_is_never_taken_as_built():
    with pytest.raises(KeyError):
        cap.decide("rank.new_field", "additive", "single", "postgres")


def test_every_model_setting_has_an_entry():
    for cls, field, name in ((CalendarConfig, "type", "calendar"),
                             (MeasureExt, "semi_additive_rule", "semi_additive_rule")):
        for value in cap.literals(cls.model_fields[field].annotation):
            assert f"{name}:{value}" in cap.MODEL_SETTINGS
    assert "mask" in cap.literals(DimensionExt.model_fields["pii"].annotation) and "pii:mask" in cap.MODEL_SETTINGS


# ================================================================ every refusal code has a sentence (REQ-2)
def _codes_in_source() -> set[str]:
    """Refusal codes written in the product code: `deferred_feature:<x>`, `<x>_v1_1`, the first argument of a refusal,
    and the text next to the status "not_covered". The codes of a value lookup get their prefix in turn.py."""
    raisers = {"CrossViewRefusal", "MergeRefusal", "DeferredFeature", "_not_covered"}
    found = set()

    def text(node):
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None

    for path in ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        in_f = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
        for n in ast.walk(tree):
            t = text(n)
            if t and id(n) not in in_f and re.fullmatch(r"deferred_feature:\w+|[a-z]\w*_v1_1", t):
                found.add(t)
            args = n.args if isinstance(n, ast.Call) else n.elts if isinstance(n, ast.Tuple) else []
            name = getattr(n.func, "id", getattr(n.func, "attr", None)) if isinstance(n, ast.Call) else None
            if args and text(args[0]):
                if name in raisers or (name == "_refuse" and path.name == "b3_retrieve.py"):
                    found.add(text(args[0]))
                elif name == "LookupRefused":
                    found.add(f"{cap.PREFIX}value_resolution_{text(args[0])}")
            found |= {text(b) for a, b in zip(args, args[1:]) if text(a) == "not_covered" and text(b)}
    # not codes: a route next to a status, and a status list
    return found - {"not_covered", "schema_drift", "error", "policy_denied", "ok", "empty", "partial", "clarify"}


def test_every_refusal_code_has_one_plain_sentence():
    in_source = _codes_in_source()
    assert {"no_allowed_members", "merge_key_repeated", "deferred_feature:target_baseline",
            "deferred_feature:value_resolution_dimension_excluded"} <= in_source
    in_table = {c for _, cells in ROWS for cell in cells.values() for c in cap._codes_in(cell)}
    in_table |= set(cap._codes_in(cap.MODEL_SETTINGS))
    needed = in_source | in_table | set(get_args(NotCoveredReason)) | unit_guard.CODES
    assert needed - set(cap.REFUSALS) == set()
    internal = re.compile(r"[_{}:/]|\b(IR|SQL|Cube|B\d+|having|engine|path|dispatch|semi|additive|grain|plan)\b")
    for code, says in cap.SENTENCES.items():
        assert re.fullmatch(r"[A-Z][^.]+\.", says) and not internal.search(says), (code, says)
    assert disclosures.NOT_SUPPORTED is cap.SENTENCES


# ================================================================ refused cells: the code, and no statement (CAP-4)
D = [date(2025, 1, 5), date(2025, 1, 9)]
# operation or pair -> the part of a question that asks for it. A new refused entry needs its example here.
EXAMPLES = {
    "time_grain:fiscal_bucket": dict(time_grain="quarter"),
    "filters.values:unclear": dict(filters=[Filter(member=TIME, op="gt", values=D)]),
    "having": dict(having=[Having(measure=MD, op="gt", values=[1.0])]),
    **{f"having.measure:{op}": dict(having=[Having(measure=op, op="gt", values=[1.0])])
       for op in ("diff", "abs_diff", "pct_diff", "ratio")},
    "having.measure:not_selected": dict(having=[Having(measure="flows_b.measure_e", op="gt", values=[1.0])]),
    "having.values:unclear": dict(having=[Having(measure=MD, op="gt", values=[1.0, 2.0])]),
    "compare": dict(compare=Compare(kind="previous_period")),
    "rank": dict(rank=Rank(by=MD, n=3)),
    "rank.by:not_selected": dict(rank=Rank(by="flows_b.measure_e", n=3)),
    "rank.by:derived": dict(rank=Rank(by="diff", n=3)),
    "rank.partition_by": dict(rank=Rank(by=MD, n=3, partition_by=[CHANNEL])),
    "measures:not_one_query": dict(measures=[MD, STOCK]),
    "rank.partition_by:not_grouped": dict(rank=Rank(by=MD, n=3, partition_by=[CHANNEL])),
    "share": dict(share=Share(measure=MD, by=EK_B)),
    "order_by:derived": dict(order_by=[("diff", "desc")]),
    "order_by:not_selected": dict(order_by=[("flows_b.measure_e", "desc")], limit=5),
    "rules:several": dict(rules=[RuleUse(name="a"), RuleUse(name="b")]),
    "benchmark": dict(benchmark=BenchmarkUse()),
    frozenset({"rules", "share"}): dict(rules=[RuleUse(name="a")], share=Share(measure=MD, by=EK_B)),
    frozenset({"benchmark", "rank"}): dict(benchmark=BenchmarkUse(), rank=Rank(by=MD, n=3)),
    frozenset({"benchmark", "share"}): dict(benchmark=BenchmarkUse(), share=Share(measure=MD, by=EK_B)),
    frozenset({"compare", "time_grain"}): dict(compare=Compare(kind="previous_period"), time_grain="month"),
    frozenset({"compare", "rank.by:not_selected"}): dict(rank=Rank(by="flows_b.measure_e", n=3)),
    frozenset({"rank.partition_by", "share"}): dict(rank=Rank(by=MD, n=3, partition_by=[EK_B]), share=Share(measure=MD, by=EK_B)),
    frozenset({"rank", "time_grain", "share"}): dict(rank=Rank(by=MD, n=3), time_grain="month",
                                                     share=Share(measure=MD, by=EK_B)),
    frozenset({"rank", "time_grain"}): dict(rank=Rank(by=MD, n=3), time_grain="month"),
    frozenset({"limit", "dimensions"}): dict(limit=3),
    frozenset({"limit", "time_grain"}): dict(limit=3, time_grain="month"),
    frozenset({"order_by", "dimensions"}): dict(order_by=[(MD, "desc")]),
    frozenset({"order_by", "time_grain"}): dict(order_by=[(MD, "desc")], time_grain="month"),
}


def _joined(op, path: str) -> tuple[list[IRv1], CrossFactCombine]:
    """The compared query plans that ask for `op` on this path."""
    part = "rows" if path == "cross_rows" else "totals"
    if op == "measures":
        return [sides(part)[0], IRv1(view="view_d", measures=[STOCK], dimensions=[STOCK_KEY], time=ALL)], \
            CrossFactCombine(side_indices=[0, 1])
    if op == "combine.ops:sum":
        side = IRv1(view="view_b", measures=[RATIO], dimensions=[EK_B] if part == "rows" else [], time=ALL)
        return [side, side], CrossFactCombine(side_indices=[0, 1], ops=["sum"])
    if op == "combine.ops:many_sides":
        return [sides(part)[0]] * 3, CrossFactCombine(side_indices=[0, 1, 2], ops=["diff"])
    return sides(part, **EXAMPLES[op]), CrossFactCombine(side_indices=[0, 1])


def _single(ir: IRv1, warehouse: str):
    process = FakeProcess()
    process.engine = warehouse
    eng = CubeEngine(process, lambda: (_ for _ in ()).throw(AssertionError("no gateway call expected")))
    eng.register("t1", 1, doc("beta"))
    res = RUN(eng.run(ir, user("t1", "role_b2"), ctx("t1")))
    assert eng.client.requests == []
    return res


def test_a_refused_cell_gives_its_code_and_runs_nothing():
    seen = 0
    for op, cells in ROWS:
        for path, cell in cells.items():
            codes = {cap._read(cell, m, d) for m in cap.MEASURE_TYPES for d in cap.DIALECTS} - {None}
            if not codes:
                continue
            assert len(codes) == 1, (op, path)
            if path in cap.CROSS_PATHS:
                irs, combine = _joined(op, path)
                for dialect in cap.DIALECTS:
                    eng = NoStatement()                 # any compile or run fails
                    eng.dialect = dialect
                    res = RUN(run_crossview(eng, irs, combine, user("t1", "role_b2"), ctx("t1"), card=True))
                    assert (res.status, {res.error_code}, res.statements) == ("not_covered", codes, 0), (op, path)
                seen += 1
            elif not str(op).startswith("combine"):     # a plan on its own has no sides
                ir = IRv1(**{**dict(view="view_b", measures=[MD], dimensions=[EK_B], time=ALL), **EXAMPLES[op]})
                if path == "same_view_compare":
                    ir = ir.model_copy(update={"compare": Compare(kind="previous_period")})
                for warehouse in ("postgres", "mssql"):
                    res = _single(ir, warehouse)
                    assert (res.status, {res.error_code}, res.rows) == ("not_covered", codes, []), (op, path)
                seen += 1
    assert seen >= len(EXAMPLES)


def test_several_refused_parts_give_the_same_first_code_as_v1_0():
    parts = [("having.measure:diff", cap.HAVING_DERIVED), ("filters.values:unclear", cap.VALUES_UNCLEAR),
             ("rank.by:derived", cap.RANK_BY_DERIVED), ("order_by:derived", cap.ORDER_BY_DERIVED)]
    for i, (_, code) in enumerate(parts):
        asked = {k: v for op, _ in parts[i:] for k, v in EXAMPLES[op].items()}
        ir = IRv1(view="view_b", measures=[MD], dimensions=[EK_B], time=ALL, **asked)
        assert cap.refusal(ir, None, doc("beta"), "postgres") == code


def test_an_order_by_a_shown_column_is_not_refused():
    """Only an order that the engine would drop is refused: a value or group that is not in the answer."""
    def code(**kw):
        return cap.refusal(IRv1(**{**dict(view="view_b", measures=[MD], dimensions=[EK_B], time=ALL, limit=5), **kw}), None,
                           doc("beta"), "postgres")
    assert code(order_by=[(MD, "desc"), (EK_B, "asc")]) is None
    assert code(order_by=[(CHANNEL, "asc")]) == code(order_by=[(TIME, "asc")]) == cap.ORDER_BY_NOT_SELECTED
    assert code(order_by=[(TIME, "asc")], time_grain="month", dimensions=[]) is None
    assert code(order_by=[("flows_b.measure_e", "desc")], dimensions=[], limit=None) is None     # one row has no order


def test_measure_types_come_from_the_model():
    def kind(sql, additivity):
        info = SimpleNamespace(metric_ext=lambda m: SimpleNamespace(additivity=additivity),
                               field=lambda m: {"expression": {"sql": sql}})
        return cap.measure_type(info, "x.m", "postgres")

    for sql, additivity, want in (("SUM(a)", "additive", "additive"), ("SUM(a)", "semi_additive", "stock"),
                                  ("AVG(a)", "non_additive", "average"), ("(MIN(a))", "non_additive", "min_max"),
                                  ("MAX(a)", "non_additive", "min_max"),
                                  ("COUNT(DISTINCT a)", "non_additive", "distinct"),
                                  ("SUM(a) / NULLIF(SUM(b), 0)", "non_additive", "ratio")):
        assert kind(sql, additivity) == want, sql


# ================================================================ switches and the planner prompt (CAP-5, PLN-6)
def _prompt() -> str:
    return b4_plan._system_prompt(_dummy_ctx())


def test_a_feature_turned_off_refuses_with_its_code_and_enters_the_prompt(monkeypatch):
    on = {(op, path, cell.code) for op, cells in cap.TABLE.items() for path, cell in cells.items()
          if isinstance(cell, cap.On)}
    assert {code for *_, code in on} >= {cap.RANK, cap.SHARE, cap.CROSS_VIEW}
    for op, path, code in on:
        line = f"  - {cap.REFUSALS[code].planner}\n"
        monkeypatch.setattr(config, "FEATURES_OFF", frozenset())
        assert cap.decide(op, "additive", path, "postgres") is None and line not in _prompt() + "\n"
        monkeypatch.setattr(config, "FEATURES_OFF", frozenset({code.removeprefix(cap.PREFIX)}))
        assert cap.decide(op, "additive", path, "postgres") == code and line in _prompt() + "\n"
    ir = IRv1(view="view_b", measures=[MD], dimensions=[EK_B], time=ALL, **EXAMPLES["share"])
    monkeypatch.setattr(config, "FEATURES_OFF", frozenset({"share"}))
    assert _single(ir, "postgres").error_code == cap.SHARE
    monkeypatch.setattr(config, "FEATURES_OFF", frozenset({"shares"}))
    with pytest.raises(ValueError, match="shares"):
        _prompt()


def test_one_entry_switches_a_capability_on(monkeypatch):
    ir = IRv1(view="view_b", measures=[MD], dimensions=[EK_B], time=ALL, **EXAMPLES["having.measure:not_selected"])
    text = cap.REFUSALS[cap.HAVING_NOT_SELECTED].planner
    assert cap.refusal(ir, None, doc("beta"), "postgres") == cap.HAVING_NOT_SELECTED and text in _prompt()
    monkeypatch.setitem(cap.TABLE, "having.measure:not_selected", cap._all(cap.On(cap.HAVING_NOT_SELECTED)))
    assert cap.refusal(ir, None, doc("beta"), "postgres") is None and text not in _prompt()
    name = "min_group_size"
    code = cap.setting(name)
    monkeypatch.setitem(cap.MODEL_SETTINGS, name, cap.On(code))
    assert cap.setting(name) is None
    monkeypatch.setattr(config, "FEATURES_OFF", frozenset({"k_anonymity"}))
    assert cap.setting(name) == code


def test_the_prompt_limits_come_from_the_table_only():
    assert "{limits}" in b4_plan.SYSTEM_PROMPT_TEMPLATE
    assert not re.search(r"forecast|detail list|unmodelled", b4_plan.SYSTEM_PROMPT_TEMPLATE)        # the old list
    rules = cap.prompt_rules()
    assert rules in _prompt()
    for code in cap.refused_codes():
        assert cap.REFUSALS[code].planner in rules, code
    assert set(re.findall(r"^  - (\w+): ", rules, re.M)) <= set(get_args(NotCoveredReason))
    for name in _fixture_names():
        assert not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", rules), name
