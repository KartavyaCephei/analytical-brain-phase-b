"""Requests and replies of step 16 (spec block EF 6.2): dashboards and the watchlist. The user never sends a tenant or a
user id: an unknown key is refused (UI-8)."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from phase_b.config import LIMITS
from phase_b.contracts.base import Contract
from phase_b.contracts.run import VisualSpec

_NO_NUL = r"^[^\x00]*$"                      # Postgres stores no NUL character
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LIMITS.board_title_max_chars,
                                         pattern=_NO_NUL)]
Id = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=_NO_NUL)]


# ---------- dashboards ----------
class Tile(Contract):
    """DSH-3. An empty `tile_id` in a request: the server makes one."""
    tile_id: Annotated[str, StringConstraints(max_length=200, pattern=_NO_NUL)] = ""
    view_id: Id
    chart_kind: VisualSpec.model_fields["kind"].annotation | None = None
    wide: bool = False


class BoardCreate(Contract):
    title: Title
    tiles: list[Tile] = []

    @model_validator(mode="after")
    def _one_tile_per_id(self):
        ids = [t.tile_id for t in self.tiles if t.tile_id]
        if len(ids) != len(set(ids)):
            raise ValueError("a tile_id is repeated")
        return self


class BoardSave(BoardCreate):
    tiles: list[Tile]
    revision: int


class Board(Contract):
    board_id: str
    title: str
    revision: int
    pinned: bool
    start_page: bool
    tiles: list[Tile]


class PreviewTile(Contract):
    view_id: str
    title: str                                  # "" when the view is gone


class BoardSummary(Contract):
    board_id: str
    title: str
    block_count: int
    edited_text: str
    pinned: bool
    start_page: bool
    preview: list[PreviewTile]


class BoardKind(Contract):
    kind: str                                   # `standard` of POST /views
    label: str


class BoardFilter(Contract):
    dimension: str                              # its values: GET /values
    label: str


class BoardArea(Contract):
    area: str
    label: str
    kinds: list[BoardKind]
    filters: list[BoardFilter]


class BoardOptions(Contract):
    """What this user may add to a dashboard or filter it by."""
    areas: list[BoardArea]


class BoardList(Contract):
    boards: list[BoardSummary]
    options: BoardOptions


class Pinned(Contract):
    """Body and reply of PUT /boards/{id}/pin."""
    pinned: bool


class StartPage(Contract):
    """Body and reply of PUT /preferences/start-page; null: no start page."""
    board_id: Id | None


# ---------- watchlist ----------
class WatchRuleBody(Contract):
    area: Id
    measure: Id
    scope_value: str | None = None
    above: bool
    limit: float = Field(allow_inf_nan=False)   # in the unit of the measure: 12 for 12 %
    enabled: bool


class WatchRule(Contract):
    """All but the id and the two switches are null when the user may not see the rule's measure, area or value now."""
    rule_id: str
    area: str | None
    measure: str | None
    measure_label: str | None
    scope_value: str | None
    scope_label: str | None
    above: bool
    limit: float | None
    limit_text: str | None
    unit_label: str | None
    enabled: bool


class WatchMeasure(Contract):
    area: str
    measure: str
    label: str
    unit_label: str


class WatchScope(Contract):
    value: str
    label: str


class WatchArea(Contract):
    area: str
    scope_label: str | None                     # null: the area has no ranking dimension
    scopes: list[WatchScope]


class WatchOptions(Contract):
    measures: list[WatchMeasure]
    areas: list[WatchArea]


class WatchRules(Contract):
    rules: list[WatchRule]
    options: WatchOptions


class WatchResult(Contract):
    rule_id: str
    state: Literal["within", "triggered", "paused", "no_data", "unavailable"]
    value_text: str | None = None
    difference_text: str | None = None
    value_position: float | None = None         # fractions of the bar, 0 to 1
    limit_position: float | None = None
    message: str | None = None


class WatchCheck(Contract):
    period_text: str
    outside_count: int
    rules: list[WatchResult]
