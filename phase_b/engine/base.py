"""The semantic engine interface (B8). An engine compiles an IR to SQL (with the user's row policy inside) and
runs it through the gateway. Cube is the first engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from phase_b.contracts.ir import IRv1
from phase_b.contracts.user import UserContext
from phase_b.engine.personal_rows import RowPlan
from phase_b.engine.unit_guard import GuardPlan, Units
from phase_b.gateway.gateway import GatewayContext

Status = Literal["ok", "empty", "policy_denied", "schema_drift", "not_covered", "error"]


@dataclass(frozen=True)
class SemiMeta:
    """A semi-additive query (semi_additive.py): the SQL ends with `tail` hidden columns that `execute` strips.
    The first one is the row count of the inner Cube query (refused when it reaches `cap`: Cube cut the rows), the
    second (only for latest_snapshot) is the snapshot day used, disclosed as a note for each measure in `notes_for`.
    `avg` has instead one column for each measure in `days_for`: the number of snapshot days with a value."""
    cap: int
    notes_for: tuple[str, ...] = ()
    tail: int = 1
    days_for: tuple[str, ...] = ()


class RuleNote(str):
    """A text for the card about a calculated rule (RUL-T1 to RUL-T5), in EngineResult.notes beside the other notes."""


@dataclass(frozen=True)
class RuleMeta:
    """A query with a calculated rule (calculated_rules.py). After its `width` columns the SQL has hidden ones, which
    `execute` checks and removes: a mark, the row counts of both inner queries (refused at `cap`), the rows without an
    entity, and three guard columns of the rule for each of `guards`."""
    cap: int
    width: int
    entity: str                                 # its business name
    notes: tuple[RuleNote, ...] = ()
    guards: tuple[Literal["currency", "unit"], ...] = ()


@dataclass(frozen=True)
class CompiledQuery:
    sql: str                        # in the gateway's form (Postgres %s | T-SQL ?), policy checked
    params: list
    dialect: Literal["postgres", "tsql"]
    views: list[str]
    columns: tuple[str, ...] = ()   # IR member id of each output column, in SELECT order
    cube_sql: str = ""              # what Cube returned (for audit and tests)
    cube_params: list = field(default_factory=list)
    semi: SemiMeta | None = None
    rule: RuleMeta | None = None
    guard: GuardPlan | None = None  # hidden currency / unit columns: checked and removed by `execute`
    personal: RowPlan | None = None     # personal data in the rows: `execute` protects them before anything reads them


@dataclass(frozen=True)
class EngineResult:
    rows: list[tuple]
    columns: list[str]
    status: Status
    error_code: str | None = None
    sql: str | None = None
    params: list | None = None
    from_cache: bool = False
    notes: list[str] = field(default_factory=list)    # disclosures, e.g. "snap_b.measure_h: latest snapshot 2024-12-31"
    truncated: bool = False         # more rows exist than were returned (the run asked one row more and cut it)
    # currency (or unit) of each row, by measure id; only for measures with a guard column
    row_units: dict[str, tuple[str | None, ...]] = field(default_factory=dict)
    guard_units: Units = field(default_factory=dict)    # all currencies / units of the result (a joined result compares them)
    notice: str | None = None       # the full text of a refusal, when it names something of the model


class SemanticEngine(Protocol):
    def compile(self, ir: IRv1, user: UserContext, ctx: GatewayContext) -> CompiledQuery: ...

    async def run(self, ir: IRv1, user: UserContext, ctx: GatewayContext) -> EngineResult: ...
