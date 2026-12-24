"""Step 17 (spec block EF 6.3): the reply of GET /home."""
from __future__ import annotations

from phase_b.contracts.base import Contract


class HomeMain(Contract):
    view_id: str
    split_label: str = ""              # empty: the main number has no split chart


class HomeCard(Contract):
    """A block that is run with POST /views/{view_id}/run."""
    view_id: str


class HomeRanking(Contract):
    view_id: str
    detail_view_id: str
    label: str
    filter_dimension: str | None = None
    filter_label: str | None = None


class HomeSections(Contract):
    """A part without its page setting, or with a member this user may not see, is not there."""
    main: HomeMain | None = None
    kpis: list[HomeCard] = []
    focus: HomeCard | None = None
    ranking: HomeRanking | None = None


class HomeReply(Contract):
    date_text: str
    client_name: str | None = None
    area_label: str
    periods: list[int]
    sections: HomeSections
