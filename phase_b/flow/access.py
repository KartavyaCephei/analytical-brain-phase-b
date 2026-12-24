"""Step 14 (spec block EF 5.4, CNV-9): who may still see a stored answer.

`record` keeps, for a whole turn, what the user could see when the answer was made:
- areas: the areas that the cards used;
- rows: per area and table a fingerprint of the row rules of this user (not for a catalog card: it has no rows);
- members: the members used, each with its area (none: any area) and its protection level;
- any_of: for an explained word, the linked members of which at least one must be visible.
`allowed` compares this with the model and the rights of today. The model version, role names and unrelated rules are
not part of it, so a publish alone hides nothing (CNV-10).

Fail closed: when the members of a shown card are not known, the record is empty; an empty, unknown, damaged or
other-version record is hidden. Refused, error and acknowledge cards add nothing: a turn with only these has a valid
record."""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Literal

from pydantic import ValidationError, model_validator

from phase_b.contracts.base import Contract
from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import TERM_PREFIX
from phase_b.engine import calculated_rules
from phase_b.flow import b7_validate, benchmarks, notes
from phase_b.flow.b5_clarify import merge_patch
from phase_b.index import policy

log = logging.getLogger(__name__)
VERSION = 1
NO_LIMIT = "all"                       # the fingerprint of a table without any row rule for this user
_LEVELS = ("allow", "mask_first_letter", "mask", "allow_aggregate_only", "hide")       # from open to closed
_SHOWN = ("ok", "partial", "empty", "clarify")
_RAN = ("ok", "empty")


class _Member(Contract):
    member: str
    area: str | None                   # None: visible in any area
    column: bool                       # a filter on a plain column of a table, no member of the area
    level: Literal["allow", "mask_first_letter", "mask", "allow_aggregate_only", "hide"]


class _Record(Contract):
    version: Literal[1]
    areas: list[str]
    rows: dict[str, dict[str, str]]
    members: list[_Member]
    any_of: list[list[str]]

    @model_validator(mode="after")
    def _complete(self):
        if not set(self.rows) <= set(self.areas) or not all(self.rows.values()) \
                or any(m.area is not None and m.area not in self.rows for m in self.members) or not all(self.any_of):
            raise ValueError("incomplete record")
        return self


class _NotKnown(Exception):
    """The areas or members of a shown card cannot be told."""


# ================================================================ the rights of one user on one model
def _rule(column: str, op: str, values) -> list:
    """A row rule without the name of its role. Two ways to write the same rule give the same list."""
    op = {"eq": "in", "neq": "not_in"}.get(op, op)
    return [column, op, list(values) if op == "between" else sorted(set(values))]


class _Rights:
    def __init__(self, ctx):
        self.info, self.user = policy.get_model(ctx.manifest), ctx.user
        self.areas = policy.allowed_views(self.info, self.user)
        self._views = policy.member_views(self.info, self.user)

    def rows(self, area: str, table: str) -> str:
        """The fingerprint of the row rules of this user on one table, with the values of the user attributes."""
        acc = policy.resolve(self.info, self.user, area, table)
        denies = [_rule(g.column, g.op, policy.grant_values(g, self.user)) for g in acc.denies]
        if acc.kind in ("UNRESTRICTED", "ALL_ROWS") and not denies:
            return NO_LIMIT
        kind = "none" if acc.kind == "DENIED" else "some" if acc.kind == "GRANTS" else NO_LIMIT
        grants = [_rule(p.key, p.op, p.ordered_values) for p in acc.predicates if p.values] if kind == "some" else []
        doc = [self.user.tenant_id, self.user.user_id, table, kind, _unique(grants), _unique(denies)]
        return hashlib.sha256(json.dumps(doc).encode()).hexdigest()

    def tables(self, area: str) -> dict[str, str]:
        return {table: self.rows(area, table) for table in self.info.views[area].datasets}

    def is_column(self, member: str) -> bool:
        return b7_validate._is_plain_field(self.info, member)

    def sees(self, member: str, area: str | None, column: bool) -> bool:
        if area is None:
            return member in self._views
        if area not in self.areas or column != self.is_column(member):
            return False
        ref = b7_validate._Ref(member, "filter" if column else "other", None)
        return b7_validate._ok_in_view(self.info, self.user, self._views, ref, area)

    def level(self, member: str) -> str:
        kind = self.info.personal.kind(member)
        return "mask_first_letter" if kind == "mask" and self.info.personal.first_letter(member) else kind


def _unique(rules: list[list]) -> list[list]:
    return [json.loads(r) for r in sorted({json.dumps(r) for r in rules})]


# ================================================================ what the cards used
class _Used:
    def __init__(self, rights: _Rights):
        self._rights = rights
        self.areas: set[str] = set()
        self.with_rows: set[str] = set()
        self.members: dict[tuple, _Member] = {}
        self.any_of: list[list[str]] = []

    def area(self, name: str, shown: bool) -> None:
        if name in self._rights.areas:
            self.areas.add(name)
            self.with_rows.add(name)
        elif shown:
            raise _NotKnown

    def member(self, member: str, area: str | None) -> None:
        """Only a member that the user can see: a hidden default filter is in the fingerprint of its table."""
        column = area is not None and self._rights.is_column(member)
        if self._rights.sees(member, area, column):
            self.members[(member, area)] = _Member(member=member, area=area, column=column,
                                                   level=self._rights.level(member))

    def plan(self, ir: IRv1, shown: bool, named: set[str] | None = None) -> None:
        """The area and the members of one query plan. `named`: the filter members of the planned card; a run also has
        the default filters, whose plain columns the user never picked."""
        info = self._rights.info
        self.area(ir.view, shown)
        view = info.views.get(ir.view)
        added = {d.filter.member for d in view.ext.default_filters} - named if view and named is not None else set()
        for ref in b7_validate._plan_refs(info, ir, None):
            if not (ref.member in added and self._rights.is_column(ref.member)):
                self.member(ref.member, ir.view)
        for measure in ir.measures:
            ext = info.metric_ext(measure)
            if ext is not None and ext.date is not None:
                self.member(ext.date, ir.view)
            chosen = benchmarks.choose(info, self._rights.user, measure, ir.benchmark) if ir.benchmark else None
            for m in benchmarks.members(info, measure, chosen) if chosen else ():
                self.member(m, None)
        for use in ir.rules:
            rule = calculated_rules.find(info, use.name)
            for m in calculated_rules.members(info, rule, ir.view) if rule else ():
                self.member(m, None)

    def explained(self, asked: str) -> None:
        if not asked.startswith(TERM_PREFIX):
            return self.member(asked, None)
        word = asked.removeprefix(TERM_PREFIX).strip().casefold()
        for term in self._rights.info.visible_terms(self._rights.user):
            if word in (w.casefold() for w in (term.term, *term.other_words)):
                if term.linked:
                    self.any_of.append(sorted(m for m in term.linked if self._rights.sees(m, None, False)))
                return None
        raise _NotKnown

    def card(self, card, runs: list, planned) -> None:
        shown = card.status in _SHOWN
        if card.route == "acknowledge" or (card.status in ("policy_denied", "error")
                                           and not any(r.status in _RAN for r in runs)):
            return
        if card.route in ("explain", "distinct_values", "catalog_overview"):
            if shown and card.status != "clarify":
                return self._text_card(card, planned)
        plans = list(planned.query_plans) if planned is not None else []
        for ir in plans:
            self.plan(ir, shown)
        named = {f.member for ir in plans for f in ir.filters}
        ran = [ir for r in runs if r.ir is not None for ir in (r.ir, *notes.side_irs(r.derived_labels))]
        for ir in ran:
            self.plan(ir, shown, named)
        for option in card.clarify_options:          # a complete plan, or a change of the plan of a data card
            whole = card.route == "clarify"
            if not whole and not plans:
                raise _NotKnown
            base = {} if whole else plans[0].model_dump(mode="json")
            self.plan(IRv1.model_validate(merge_patch(base, option.ir_patch)), shown)
        if shown and card.route in ("data", "why") and not plans and not ran:
            raise _NotKnown

    def _text_card(self, card, planned) -> None:
        if card.route == "catalog_overview":
            self.areas |= self._rights.areas         # the list of the card (flow/routes.catalog_overview)
        elif planned is None:
            raise _NotKnown
        elif card.route == "explain":
            for m in planned.explain_members:
                self.explained(m)
            if not planned.explain_members:
                raise _NotKnown
        elif planned.distinct_values is None:
            raise _NotKnown
        else:
            asked = planned.distinct_values
            self.area(asked.view, True)
            for m in (asked.dimension, *(f.member for f in asked.filters)):
                self.member(m, asked.view)


class ModelAccess:
    def record(self, ctx, response, runs_by_card: dict, planned: dict | None = None) -> dict:
        """`planned`: card id -> the PlannedSubQuestion of the card."""
        rights = _Rights(ctx)
        used = _Used(rights)
        try:
            for card in response.answers:
                used.card(card, runs_by_card.get(card.sub_question_id, []), (planned or {}).get(card.sub_question_id))
        except (_NotKnown, ValidationError) as e:
            log.warning("access record not made: %s", type(e).__name__)
            return {}
        return _Record(version=VERSION, areas=sorted(used.areas),
                       rows={a: rights.tables(a) for a in sorted(used.with_rows)},
                       members=[used.members[k] for k in sorted(used.members, key=lambda k: (k[0], k[1] or ""))],
                       any_of=used.any_of).model_dump(mode="json")

    def allowed(self, ctx, record: dict) -> bool:
        try:
            rec = _Record.model_validate(record)
        except ValidationError:
            return False
        try:
            return self._allowed(_Rights(ctx), rec)
        except Exception as e:      # noqa: BLE001 - fail closed
            log.warning("access check failed: %s", type(e).__name__)
            return False

    @staticmethod
    def _allowed(rights: _Rights, rec: _Record) -> bool:
        if not set(rec.areas) <= rights.areas:
            return False
        for area, then in rec.rows.items():
            now = rights.tables(area)
            # a table with a limit that joined or left the area counts too; a table without a limit does not
            if any(now.get(table, NO_LIMIT) != then.get(table, NO_LIMIT) for table in then.keys() | now.keys()):
                return False
        return all(rights.sees(m.member, m.area, m.column)
                   and _LEVELS.index(rights.level(m.member)) <= _LEVELS.index(m.level) for m in rec.members) \
            and all(any(rights.sees(m, None, False) for m in group) for group in rec.any_of)
